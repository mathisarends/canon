import argparse
import asyncio
import importlib
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from canon.contracts import export, project
from canon.model import CanonError

from .check import check_applications
from .config import Config, load
from .generate import generate_clients
from .headless import run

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
    check.add_argument("--select", default="all")
    check.add_argument("--require-complete", action="store_true")
    check.add_argument("--fix", action="store_true")
    generate = commands.add_parser(
        "generate", help="Generate clients from applications or an exported contract"
    )
    generate.add_argument("target", nargs="?")
    generate.add_argument("--contract", type=Path)
    generate.add_argument("--language", choices=("python", "typescript"))
    generate.add_argument("--output", "-o", type=Path)
    generate.add_argument("--standalone", action="store_true")
    generate.add_argument("--check", action="store_true")
    return parser


def _dispatch(config: Config, options: argparse.Namespace) -> int:
    if options.command == "generate":
        return generate_clients(config, options)
    if options.command == "check":
        return check_applications(config, options)
    target = config.resolve(options.target)
    if options.command == "serve":
        server = importlib.import_module("canon.cli.server")
        server.serve(
            target, host=options.host, port=options.port, reload=options.reload
        )
    elif options.command == "run":
        asyncio.run(run(load(target)))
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
