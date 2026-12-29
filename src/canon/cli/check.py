import argparse
import json
import sys
from dataclasses import asdict

from canon.checks import Finding, analyze, fix
from canon.contracts import Manifest, export
from canon.generation import generate
from canon.model import CanonError, DefinitionError

from .config import Config, load

_CODES = {"CAN001", "CAN002", "CAN003", "CAN004", "CAN005"}
_GROUPS = {
    "all": _CODES | {"CAN006"},
    "access": {"CAN002"},
    "errors": _CODES - {"CAN002"},
    "sdk": {"CAN006"},
}


def check_applications(config: Config, options: argparse.Namespace) -> int:
    targets = options.app if options.app is not None else list(config.applications)
    if options.app is None:
        for sdk in config.generate.values():
            if sdk.app not in targets:
                targets.append(sdk.app)
    if not targets:
        raise DefinitionError("Configure applications or pass --app module:attribute")
    selected = _select(options.select)
    issues: list[Finding] = []
    for alias in targets:
        try:
            app = load(config.resolve(alias))
            document = export(app)
            if selected.intersection(_CODES):
                issues.extend(analyze(app))
            if "CAN006" in selected:
                issues.extend(_drift(config, alias, document))
        except (CanonError, ImportError, ValueError) as error:
            issues.append(Finding("CAN002", alias, str(error)))
    return _report(targets, issues, selected, options=options)


def _drift(config: Config, alias: str, document: Manifest) -> list[Finding]:
    findings: list[Finding] = []
    for name, target in config.generate.items():
        if config.resolve(target.app) != config.resolve(alias):
            continue
        result = generate(
            document,
            target.output,
            language=target.language,
            standalone=target.standalone,
            check=True,
        )
        for path in result.changed:
            findings.append(
                Finding("CAN006", name, f"Run canon generate {name}", str(path))
            )
    return findings


def _report(
    targets: list[str],
    issues: list[Finding],
    selected: set[str],
    *,
    options: argparse.Namespace,
) -> int:
    active = [item for item in issues if item.code in selected or item.code == "CAN002"]
    if options.fix:
        removed = fix(active)
        active = [item for item in active if item not in removed]
    incomplete = [item for item in active if item.code == "CAN003"]
    errors = [item for item in active if item.code != "CAN003"]
    if options.format == "json":
        print(
            json.dumps(
                {
                    "applications": targets,
                    "errors": [asdict(item) for item in errors],
                    "incomplete": [asdict(item) for item in incomplete],
                }
            )
        )
    else:
        for item in active:
            print(
                f"{item.path}:{item.line} {item.code} {item.operation} {item.message}",
                file=sys.stderr,
            )
        print(
            f"Checked {len(targets)} applications, {len(errors)} errors, "
            f"{len(incomplete)} incomplete paths"
        )
    return int(bool(errors or (options.require_complete and incomplete)))


def _select(value: str) -> set[str]:
    codes: set[str] = set()
    for raw in value.split(","):
        item = raw.strip()
        if item in _GROUPS:
            codes.update(_GROUPS[item])
        elif item in _GROUPS["all"]:
            codes.add(item)
        else:
            raise DefinitionError(f"Unknown check {item}")
    return codes
