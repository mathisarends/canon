# Application lifetime and workers

A process owns an `Application`. Register the features, workers, providers and
integrations it needs. Share immutable declarations across applications. Each
`app.open()` builds its own container and tears it down on exit.

## A bounded consumer

The [runner](../examples/browserplane/runner.py) claims work through an application
service. It uses the actual settings object inside the worker. Decorator arguments
reference the same settings before startup.

```python
from canon import Worker, inject
from canon.integrations.background import consume


class AgentRunner(Worker):
    settings = inject(RunSettings)
    grace = settings.drain_timeout

    async def claim(self, queue: RunQueue = inject()) -> ClaimedRun | None:
        return await queue.claim()

    @consume(
        claim,
        concurrency=settings.max_concurrent_runs,
        poll=settings.poll_interval,
    )
    async def execute(
        self, run: ClaimedRun, execution: RunExecution = inject()
    ) -> None:
        await execution.execute(run)
```

```console
canon run runner
canon run scheduler
```

Each free slot may claim one item. The claim scope closes before execution.
When the queue returns `None` the consumer waits for its poll interval. For a
local wakeup, bind an `asyncio.Event` subclass at APP scope and pass its type
as `wakeup=QueueSignal`. A separate process needs a shared queue or external
signal source.

| Declaration | Execution |
| --- | --- |
| `async def run(self)` | One long-lived task |
| `@listener()` | An additional task with application dependencies |
| `@every(timedelta(...))` | Run once, then wait between invocations |
| `@consume(claim, ...)` | Separate request scopes for claim and execution |

Inject `Shutdown` into a listener to await `shutdown.wait()`. Calling
`shutdown.request()` stops new work. The supervisor waits up to `grace` per
worker, cancels remaining tasks and propagates unhandled failures. Put durable
claims, retries and election logic in application code.

## Resources

```python
from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncEngine

from canon import Application, inject, lifespan, startup
from canon.integrations.database import Database


@startup
async def check_database(engine: AsyncEngine = inject()) -> None:
    async with engine.connect() as connection:
        await connection.exec_driver_sql("SELECT 1")


@lifespan
async def resources(index: Index = inject()) -> AsyncIterator[None]:
    await index.open()
    try:
        yield
    finally:
        await index.close()


database = Database(url=inject(RunSettings).database_url)
app = Application(database, IndexProvider(), check_database, resources, AgentRunner)
```

Register every required provider, including the runner's queue. Startup hooks
receive APP resources. Lifespan generators yield once and clean up in reverse
registration order. `app.open()` opens resources for manual use. `app.run()`
also starts the workers. `create_app(app)` starts registered workers in each
server process unless called with `workers=False`.

## Database boundaries

| Inject | Scope | Use |
| --- | --- | --- |
| `AsyncEngine` | APP | Pool, disposed at shutdown |
| `async_sessionmaker[AsyncSession]` | APP | Independent transactions |
| `AsyncSession` | REQUEST | Shared transaction for access checks and a method |
| `Scoped[UseCase]` | APP | Open a short request scope from a long-lived service |

```python
from datetime import timedelta

from canon import Scoped
from canon.integrations.background import every


class Scheduler(Worker):
    sessions = inject(Scoped[SessionService])

    @every(timedelta(seconds=30))
    async def reap(self) -> None:
        async with self.sessions.open() as service:
            await service.reap()
```

Each request commits on success and rolls back on failure. Release transactions
before waiting on agents, browser connections or external APIs. Use separate
`factory.begin()` blocks to renew and finish work, as in
[RunQueue](../examples/browserplane/queue.py). Applications own migrations.
