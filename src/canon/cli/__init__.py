import argparse
import asyncio
import importlib
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from canon.cli.config import Config, load
from canon.contracts import export, project
from canon.model import CanonError

__all__ = ["main"]


def main(args: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(args)
    try:
        config = Config.load(options.config)
        return _dispatch(config, options)
    except (CanonError, ImportError, OSError, ValueError) as error:
        print(f"canon: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="canon", description="Run and check Canon applications."
    )
    parser.add_argument("--config", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Serve HTTP, streams and WebSockets")
    serve.add_argument("target", nargs="?")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")
    run = commands.add_parser("run", help="Run headless workers")
    run.add_argument("target", nargs="?")
    dump = commands.add_parser("export", help="Export a public application document")
    dump.add_argument("target", nargs="?")
    dump.add_argument(
        "--format",
        choices=("canon", "openapi", "openrpc", "webrtc", "mcp"),
        default="canon",
    )
    dump.add_argument("--output", "-o", type=Path)
    check = commands.add_parser("check", help="Check applications without startup")
    check.add_argument("--app", action="append")
    check.add_argument("--format", choices=("text", "json"), default="text")
    return parser


def _dispatch(config: Config, options: argparse.Namespace) -> int:
    if options.command == "check":
        return _check(config, options)
    target = config.resolve(options.target)
    if options.command == "serve":
        server = importlib.import_module("canon.cli.server")
        server.serve(
            target, host=options.host, port=options.port, reload=options.reload
        )
    elif options.command == "run":
        asyncio.run(load(target).run())
    else:
        _write(target, options)
    return 0


def _write(target: str, options: argparse.Namespace) -> None:
    app = load(target)
    if options.format == "openapi":
        fastapi = importlib.import_module("canon.integrations.fastapi")
        api = fastapi.create_app(app)
        content = json.dumps(api.openapi(), indent=2) + "\n"
    else:
        document = export(app)
        content = project(document, options.format)
    output: Path = (
        options.output if options.output is not None else Path(f"{options.format}.json")
    )
    if str(output) == "-":
        sys.stdout.write(content)
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(content, encoding="utf-8", newline="\n")


def _check(config: Config, options: argparse.Namespace) -> int:
    targets = options.app if options.app is not None else list(config.applications)
    if not targets:
        targets = [config.resolve(None)]
    failures: list[str] = []
    for alias in targets:
        try:
            app = load(config.resolve(alias))
            export(app)
        except (CanonError, ImportError, ValueError) as error:
            failures.append(f"{alias}: {error}")
    if options.format == "json":
        print(json.dumps({"applications": targets, "errors": failures}))
    elif failures:
        print("\n".join(failures), file=sys.stderr)
    else:
        print(f"Checked {len(targets)} applications")
    return int(bool(failures))
