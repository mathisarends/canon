import asyncio
from datetime import timedelta

import httpx
from pydantic import AnyHttpUrl, ValidationError

from canon import Application, Worker, inject
from canon.integrations.background import consume
from canon.integrations.logging import Logging
from canon.integrations.telemetry import Telemetry

from .commands import BrowserResult, BrowserTask
from .providers import QueueProvider
from .queue import ClaimedRun, RunQueue
from .settings import RunSettings
from .storage import database, prepare


class RunExecution:
    def __init__(self, queue: RunQueue, settings: RunSettings) -> None:
        self._queue = queue
        self._browser_url = settings.browser_url
        self._renewal = settings.lease_duration / 3

    async def execute(self, run: ClaimedRun) -> None:
        work = asyncio.create_task(self._perform(run))
        try:
            while not work.done():
                await asyncio.wait({work}, timeout=self._renewal.total_seconds())
                if not work.done() and not await self._queue.renew(run):
                    return
            try:
                output = work.result()
            except (httpx.HTTPError, ValidationError):
                output = None
            await self._queue.finish(run, output)
        finally:
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)

    async def _perform(self, run: ClaimedRun) -> str:
        if run.agent == "echo":
            return run.instruction
        task = BrowserTask(
            instruction=run.instruction,
            start_url=AnyHttpUrl(run.start_url) if run.start_url is not None else None,
        )
        async with httpx.AsyncClient(
            base_url=self._browser_url, timeout=timedelta(seconds=30).total_seconds()
        ) as client:
            response = await client.post("/inspect", json=task.model_dump(mode="json"))
            response.raise_for_status()
        result = BrowserResult.model_validate_json(response.content)
        return result.output


class AgentRunner(Worker):
    settings = inject(RunSettings)
    grace = settings.drain_timeout

    async def claim(self, queue: RunQueue = inject()) -> ClaimedRun | None:
        return await queue.claim()

    @consume(
        claim, concurrency=settings.max_concurrent_runs, poll=settings.poll_interval
    )
    async def execute(
        self, run: ClaimedRun, execution: RunExecution = inject()
    ) -> None:
        await execution.execute(run)


app = Application(
    database,
    Logging(),
    Telemetry(),
    QueueProvider(),
    prepare,
    AgentRunner,
    name="browser-agent-runner",
)
