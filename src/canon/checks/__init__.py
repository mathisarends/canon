import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from canon.application import Application
from canon.checks.scan import Scan
from canon.checks.source import Finding, Source

__all__ = ["Finding", "analyze", "fix"]


_IGNORE = re.compile(r"^\s*# canon: ignore\[(CAN001|CAN003)\] -- (\S.*)$")


@dataclass(frozen=True, slots=True)
class _Ignore:
    path: str
    line: int
    code: str


def analyze(app: Application) -> tuple[Finding, ...]:
    found: list[Finding] = []
    directives: set[_Ignore] = set()
    for method in app.plan.methods:
        scan = Scan(method)
        scan.follow(method.target.owner, method.target.fn)
        for check in method.checks:
            scan.follow(check.target.owner, check.target.fn)
        found.extend(scan.findings)
        for source in scan.sources:
            _read_directives(source, directives, found)
    kept = _filter(found, directives)
    return tuple(dict.fromkeys(kept))


def fix(findings: Iterable[Finding]) -> set[Finding]:
    files: dict[Path, dict[int, Finding]] = {}
    for item in findings:
        source = Path(item.path)
        path = source.resolve()
        if item.code == "CAN004" and path.is_relative_to(Path.cwd()):
            files.setdefault(path, {})[item.line] = item
    removed: set[Finding] = set()
    for path, numbers in files.items():
        lines = path.read_bytes().decode("utf-8").splitlines(keepends=True)
        for number in sorted(numbers, reverse=True):
            if _IGNORE.fullmatch(lines[number - 1].rstrip()):
                del lines[number - 1]
                removed.add(numbers[number])
        path.write_bytes("".join(lines).encode("utf-8"))
    return removed


def _read_directives(
    source: Source, directives: set[_Ignore], findings: list[Finding]
) -> None:
    for number, line in enumerate(source.lines, start=source.start):
        if not line.lstrip().startswith("# canon: ignore"):
            continue
        match = _IGNORE.fullmatch(line.rstrip())
        if match:
            directives.add(_Ignore(source.file, number, match[1]))
        else:
            findings.append(
                Finding(
                    "CAN005",
                    "",
                    "An ignore needs one rule and a reason",
                    source.file,
                    number,
                )
            )


def _filter(findings: list[Finding], directives: set[_Ignore]) -> list[Finding]:
    used: set[_Ignore] = set()
    kept: list[Finding] = []
    for finding in findings:
        directive = _Ignore(finding.path, finding.line - 1, finding.code)
        if directive in directives:
            used.add(directive)
        else:
            kept.append(finding)
    for item in sorted(directives - used, key=lambda item: (item.path, item.line)):
        kept.append(
            Finding("CAN004", "", f"Unused {item.code} ignore", item.path, item.line)
        )
    return kept
