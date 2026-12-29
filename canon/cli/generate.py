import argparse
from pathlib import Path

from canon.contracts import Manifest, export
from canon.generation import generate
from canon.model import DefinitionError

from .config import Config, Target, load


def generate_clients(config: Config, options: argparse.Namespace) -> int:
    targets = _targets(config, options)
    offline = None
    if options.contract is not None:
        applications = {config.resolve(item.app) for item in targets}
        if len(applications) > 1:
            raise DefinitionError("Select one application for offline generation")
        offline = Manifest.model_validate_json(options.contract.read_bytes())
    changed: list[Path] = []
    for target in targets:
        document = offline
        if document is None:
            app = load(config.resolve(target.app))
            document = export(app)
        result = generate(
            document,
            target.output,
            language=target.language,
            standalone=target.standalone,
            check=options.check,
        )
        changed.extend(result.changed)
    verb = "Out of date" if options.check else "Generated"
    for path in changed:
        print(f"{verb} {path}")
    return int(options.check and bool(changed))


def _targets(config: Config, options: argparse.Namespace) -> list[Target]:
    if options.language or options.output:
        if not (options.language and options.output):
            raise DefinitionError("Specify --language and --output together")
        app = "" if options.contract is not None else config.resolve(options.target)
        return [
            Target(
                app=app,
                language=options.language,
                output=options.output,
                standalone=options.standalone,
            )
        ]
    if not config.generate:
        raise DefinitionError("Define [generate.NAME] or use --language and --output")
    if options.target is None:
        return list(config.generate.values())
    if options.target not in config.generate:
        raise DefinitionError(f"Unknown generation target {options.target}")
    return [config.generate[options.target]]
