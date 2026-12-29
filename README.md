# Canon

Build a Python application from **features** and **workers**. Put access checks,
typed errors and transport bindings beside the method they describe. Run an API,
a consumer and a scheduler in separate processes with their own dependencies.

`canon-app` installs the `canon` package and CLI. The core uses Dishka and Pydantic
on Python 3.12–3.15. Install a local checkout in another project with uv.

```console
uv add "../canon[fastapi]"
```

## A feature

Save this as `service.py`.

```python
from canon import Application, Feature, inject, public
from canon.integrations import http, ws


class Greeting:
    def for_user(self, name: str) -> str:
        return f"Hello, {name}!"


class Welcome(Feature, requires=public):
    greeting = inject(Greeting)

    @http.get("/hello/{name}")
    @ws.method()
    async def hello(self, name: str) -> str:
        return self.greeting.for_user(name)


app = Application(Welcome, name="demo")
```

```console
uv run canon check --app service:app
uv run canon serve service:app
```

Open [the greeting](http://127.0.0.1:8000/hello/Canon) or
[the interactive API](http://127.0.0.1:8000/docs). The same method is available
as `welcome.hello` at `/ws`. Remove either decorator to expose only one entry point.

## A headless worker

```python
from datetime import timedelta

from canon import Application, Worker
from canon.integrations.background import every
from canon.integrations.logging import Logging


class Scheduler(Worker):
    @every(timedelta(seconds=30))
    async def reap(self) -> None:
        print("Checking leases")


app = Application(Logging(), Scheduler, name="scheduler")
```

Save the worker as `jobs.py` and run `uv run canon run jobs:app`.

## Try a persistent application

```console
uv sync --locked --all-extras
uv run --frozen canon check --require-complete
uv run --frozen canon serve api
```

Start `uv run --frozen canon run runner` in another terminal. Follow the
[Browserplane walkthrough](examples/browserplane/README.md) to submit a run,
observe events, cancel work and recover abandoned leases.

## Guides

- [Features, dependency injection, access and errors](docs/features.md)
- [Process lifecycle, jobs and persistence](docs/workers.md)
- [HTTP, WebSockets, WebRTC and MCP](docs/transports.md)
- [Contracts, client generation and checks](docs/clients.md)
- [Logging and telemetry](docs/observability.md)
- [Architecture and local checks](docs/architecture.md)

| Extra | Install for |
| --- | --- |
| `fastapi` | FastAPI, Uvicorn, file uploads, SSE and WebSockets |
| `database` | Async SQLAlchemy. Install the database driver separately. |
| `httpx` | Application-scoped HTTPX client for outbound requests |
| `mcp` | FastMCP server |
| `logging` | Optional structlog support |
| `telemetry` | OpenTelemetry API |
| `codegen` | Ruff for Python SDK generation |

The core includes standard-library logging and TypeScript generation. A deployed
Python or TypeScript client uses its own generated transport code.
