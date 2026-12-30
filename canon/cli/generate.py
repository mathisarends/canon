import argparse
import importlib
import json
from pathlib import Path

from canon.application import Application
from canon.contracts import Manifest, export, project
from canon.generation import generate
from canon.generation.output import write_assets
from canon.model import DefinitionError

from .config import Client, Config, Documents, Target, load


def generate_targets(config: Config, options: argparse.Namespace) -> int:
    targets = _targets(config, options)
    offline = None
    if options.contract is not None:
        applications = {config.resolve(item.app) for item in targets}
        if len(applications) > 1:
            raise DefinitionError("Select one application for offline generation")
        if any(
            isinstance(item, Documents) and "openapi" in item.formats
            for item in targets
        ):
            raise DefinitionError("OpenAPI generation requires an application")
        offline = Manifest.model_validate_json(options.contract.read_bytes())
    changed: list[Path] = []
    sources: dict[str, tuple[Application, Manifest]] = {}
    for target in targets:
        if offline is None:
            source = config.resolve(target.app)
            if source not in sources:
                app = load(source)
                sources[source] = (app, export(app))
            app, document = sources[source]
        else:
            app, document = None, offline
        changed.extend(render(target, document, app, check=options.check))
    verb = "Out of date" if options.check else "Generated"
    for path in changed:
        print(f"{verb} {path}")
    return int(options.check and bool(changed))


def render(
    target: Target, document: Manifest, app: Application | None, *, check: bool
) -> tuple[Path, ...]:
    if isinstance(target, Documents):
        assets: dict[str, str] = {}
        for name in target.formats:
            data = openapi(app) if name == "openapi" else project(document, name)
            assets[f"{name}.json"] = data
        return write_assets(target.output, assets, check=check)
    return generate(
        document,
        target.output,
        language=target.language,
        standalone=target.standalone,
        check=check,
    ).changed


def openapi(app: Application | None) -> str:
    if app is None:
        raise DefinitionError("OpenAPI generation requires an application")
    fastapi = importlib.import_module("canon.integrations.fastapi")
    api = fastapi.create_app(app)
    return json.dumps(api.openapi(), indent=2) + "\n"


def _targets(config: Config, options: argparse.Namespace) -> list[Target]:
    if options.language or options.output:
        if not (options.language and options.output):
            raise DefinitionError("Specify --language and --output together")
        app = "" if options.contract is not None else config.resolve(options.target)
        return [
            Client(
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
