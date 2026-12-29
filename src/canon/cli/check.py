import argparse
import json
import sys
from dataclasses import asdict

from canon.checks import Finding, analyze, fix
from canon.cli.config import Config, load
from canon.contracts import export
from canon.model import CanonError, DefinitionError

_CODES = {"CAN001", "CAN002", "CAN003", "CAN004", "CAN005"}
_GROUPS = {"all": _CODES, "access": {"CAN002"}, "errors": _CODES - {"CAN002"}}


def check_applications(config: Config, options: argparse.Namespace) -> int:
    targets = options.app if options.app is not None else list(config.applications)
    if not targets:
        targets = [config.resolve(None)]
    selected = _select(options.select)
    issues: list[Finding] = []
    for alias in targets:
        try:
            app = load(config.resolve(alias))
            export(app)
            issues.extend(analyze(app))
        except (CanonError, ImportError, ValueError) as error:
            issues.append(Finding("CAN002", alias, str(error)))
    active = [item for item in issues if item.code in selected]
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
        elif item in _CODES:
            codes.add(item)
        else:
            raise DefinitionError(f"Unknown check {item}")
    return codes
