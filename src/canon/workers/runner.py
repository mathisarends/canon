import asyncio
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Self

from dishka import AsyncContainer, Scope

from canon.declarations import Worker
from canon.di.resolve import Resolver
from canon.lifecycle import Shutdown
from canon.methods.handlers import Handler
from canon.model import DefinitionError
from canon.observation import Activity, observe
from canon.workers.jobs import Job


@dataclass(frozen=True, slots=True)
class Runner:
    container: AsyncContainer
    shutdown: Shutdown
    job: Job
    instance: Worker
    interval: timedelta | None
    concurrency: int
    wakeup: asyncio.Event | None

    @classmethod
    async def prepare(
        cls, job: Job, worker: Worker, resolver: Resolver, *, shutdown: Shutdown
    ) -> Self:
        config = job.schedule
        concurrency = await resolver.value(config.concurrency)
        interval = await resolver.value(config.interval)
        if concurrency < 1:
            raise DefinitionError(f"{job.name} needs positive concurrency")
        if interval is not None and interval <= timedelta(0):
            raise DefinitionError(f"{job.name} needs a positive interval")
        if worker.grace < timedelta(0):
            raise DefinitionError(f"{job.name} needs nonnegative grace")
        wakeup = None
        if config.wakeup is not None:
            wakeup = await resolver.container.get(config.wakeup)
        return cls(
            resolver.container, shutdown, job, worker, interval, concurrency, wakeup
        )

    async def run(self) -> None:
        if self.interval is None:
            resolver = Resolver(self.container, {})
            with observe(Activity(self.job.name, "worker", self.job.execute.fn)):
                await resolver.call(self.job.execute, {}, instance=self.instance)
            return
        while not self.shutdown.requested:
            if self.job.claim is None:
                await self._invoke(self.job.execute)
            else:
                value = await self._invoke(self.job.claim)
                if value is not None:
                    field = self.job.execute.inputs[0]
                    await self._invoke(self.job.execute, **{field.name: value})
                    continue
            await self._pause(self.interval)

    async def _invoke(self, target: Handler, **values: Any) -> Any:
        name = self.job.name if target is self.job.execute else f"{self.job.name}.claim"
        with observe(Activity(name, "worker", target.fn)):
            async with self.container(scope=Scope.REQUEST) as request:
                resolver = Resolver(request, {})
                return await resolver.call(target, values, instance=self.instance)

    async def _pause(self, interval: timedelta) -> None:
        tasks: list[asyncio.Task[object]] = [asyncio.create_task(self.shutdown.wait())]
        if self.wakeup is not None:
            tasks.append(asyncio.create_task(self.wakeup.wait()))
        try:
            await asyncio.wait(
                tasks,
                return_when=asyncio.FIRST_COMPLETED,
                timeout=interval.total_seconds(),
            )
            if self.wakeup is not None:
                self.wakeup.clear()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
