import asyncio
from datetime import timedelta
from types import TracebackType
from typing import Self

from dishka import AsyncContainer

from canon.declarations import Worker
from canon.di.resolve import Resolver
from canon.lifecycle import Shutdown

from .jobs import Job
from .runner import Runner

__all__ = ["Workloads"]


class Workloads:
    def __init__(
        self,
        container: AsyncContainer,
        shutdown: Shutdown,
        jobs: tuple[Job, ...],
        *,
        stop_on_completion: bool,
    ) -> None:
        self._resolver = Resolver(container, {})
        self._shutdown = shutdown
        self._jobs = jobs
        self._stop_on_completion = stop_on_completion
        self._tasks: dict[asyncio.Task[None], timedelta] = {}

    async def __aenter__(self) -> Self:
        instances: dict[type[Worker], Worker] = {}
        runners: list[Runner] = []
        for job in self._jobs:
            if job.worker not in instances:
                instances[job.worker] = await self._resolver.create(
                    job.worker, job.execute.fields
                )
            instance = instances[job.worker]
            runner = await Runner.prepare(
                job, instance, self._resolver, shutdown=self._shutdown
            )
            runners.append(runner)
        for runner in runners:
            for _ in range(runner.concurrency):
                task = asyncio.create_task(runner.run(), name=runner.job.name)
                self._tasks[task] = runner.instance.grace
                task.add_done_callback(self._completed)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._shutdown.request()
        drains = [_drain(task, grace) for task, grace in self._tasks.items()]
        await asyncio.gather(*drains)
        for task in self._tasks:
            if not task.cancelled():
                task.result()

    def _completed(self, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            self._shutdown.request()
        elif (failure := task.exception()) is not None:
            self._shutdown.request(failure)
        elif self._stop_on_completion and all(item.done() for item in self._tasks):
            self._shutdown.request()


async def _drain(task: asyncio.Task[None], grace: timedelta) -> None:
    if not task.done():
        await asyncio.wait({task}, timeout=grace.total_seconds())
    if not task.done():
        task.cancel()
    await asyncio.gather(task, return_exceptions=True)
