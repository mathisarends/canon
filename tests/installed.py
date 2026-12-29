import asyncio
import json
import logging
import sys
from importlib.util import find_spec
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from canon import Application, Shutdown, Worker, inject
from canon.contracts import Manifest
from canon.generation import generate
from canon.integrations.logging import Logging


class Job(Worker):
    shutdown = inject(Shutdown)

    async def run(self) -> None:
        logging.getLogger("job").info("job.started")
        self.shutdown.request()


def check_core() -> None:
    for module in (
        "fastapi",
        "fastmcp",
        "httpx",
        "opentelemetry",
        "sqlalchemy",
        "structlog",
        "uvicorn",
        "websockets",
    ):
        assert find_spec(module) is None, module
    output = StringIO()
    logs = Logging(stream=output)
    with logs.activate("script"):
        logging.getLogger("demo").info("hello")
    asyncio.run(Application(logs, Job, name="worker").run())
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [(item["service"], item["event"]) for item in events] == [
        ("script", "hello"),
        ("worker", "job.started"),
    ]


def check_assets(contract: Path) -> None:
    manifest = Manifest.model_validate_json(contract.read_bytes())
    with TemporaryDirectory() as name:
        target = Path(name)
        generate(manifest, target, language="typescript", standalone=True)
        assert (target / "src/transport/http.ts").is_file()
        assert (target / "src/client.ts").is_file()
        assert (target / "package.json").is_file()


if __name__ == "__main__":
    check_core()
    check_assets(Path(sys.argv[1]))
    print("Installed core, standalone logging, worker and offline TypeScript passed")
