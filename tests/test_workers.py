import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta

import pytest
from dishka import Provider, Scope

from canon import Application, DefinitionError, Shutdown, Worker, inject
from canon.integrations.background import consume, every, listener
from canon.testing import instance


@dataclass(frozen=True, slots=True)
class Settings:
    concurrency: int = 2
    interval: timedelta = timedelta(hours=1)
    drain: timedelta = timedelta(seconds=2)


class QueueSignal(asyncio.Event):
    pass


class State:
    def __init__(self) -> None:
        self.log: list[str] = []
        self.queue: list[int] = [1, 2, 3]
        self.active: set[int] = set()
        self.full = asyncio.Event()
        self.release = asyncio.Event()
        self.empty = asyncio.Event()
        self.started = asyncio.Event()


class Transaction:
    def __init__(self) -> None:
        self.open = True


@dataclass(frozen=True, slots=True)
class Claim:
    value: int
    transaction: Transaction


class Persistence(Provider):
    def __init__(self) -> None:
        super().__init__(scope=Scope.REQUEST)
        self.provide(self.transaction)

    async def transaction(self) -> AsyncIterator[Transaction]:
        marker = Transaction()
        try:
            yield marker
        finally:
            marker.open = False


class Runner(Worker):
    settings = inject(Settings)
    state = inject(State)
    shutdown = inject(Shutdown)
    grace = settings.drain

    @listener()
    async def listen(self) -> None:
        self.state.log.append("listening")
        await self.shutdown.wait()
        self.state.log.append("stopped")

    async def claim(self, tx: Transaction = inject()) -> Claim | None:
        if not self.state.queue:
            self.state.empty.set()
            return None
        return Claim(self.state.queue.pop(0), tx)

    @consume(
        claim,
        concurrency=settings.concurrency,
        poll=settings.interval,
        wakeup=QueueSignal,
    )
    async def execute(self, item: Claim, tx: Transaction = inject()) -> None:
        assert tx.open
        assert not item.transaction.open
        self.state.active.add(item.value)
        if len(self.state.active) == 2:
            self.state.full.set()
        await self.state.release.wait()
        self.state.active.remove(item.value)
        self.state.log.append(str(item.value))
        if item.value == 4:
            self.shutdown.request()


class Reaper(Worker):
    @every(timedelta(hours=1))
    async def reap(
        self, state: State = inject(), shutdown: Shutdown = inject()
    ) -> None:
        state.log.append("reaped")
        shutdown.request()


class Once(Worker):
    state = inject(State)

    async def run(self) -> None:
        self.state.log.append("ran")


class NeedsTransaction(Worker):
    tx = inject(Transaction)

    async def run(self) -> None:
        pass


class Failing(Worker):
    state = inject(State)

    async def run(self) -> None:
        await self.state.started.wait()
        raise ValueError("failed job")


class Hanging(Worker):
    state = inject(State)
    grace = timedelta(0)

    async def run(self) -> None:
        self.state.started.set()
        try:
            await asyncio.Event().wait()
        finally:
            self.state.log.append("cancelled")


def runner_app(state: State, signal: QueueSignal, config: Settings) -> Application:
    return Application(
        Runner,
        Persistence(),
        instance(Settings, config),
        instance(QueueSignal, signal),
        instance(State, state),
    )


async def test_consumer_backpressure_wakeup_and_separate_transactions() -> None:
    state = State()
    signal = QueueSignal()
    app = runner_app(state, signal, Settings())
    async with asyncio.timeout(5), app.open() as runtime, runtime.workers():
        await state.full.wait()
        assert state.active == {1, 2}
        assert state.queue == [3]
        state.release.set()
        await state.empty.wait()
        state.queue.append(4)
        signal.set()
        await runtime.shutdown.wait()
    assert sorted(state.log) == ["1", "2", "3", "4", "listening", "stopped"]


async def test_worker_stops_with_last_finite_job() -> None:
    state = State()
    app = Application(Once, instance(State, state))
    async with asyncio.timeout(5):
        await app.run()
    assert state.log == ["ran"]


async def test_periodic_shutdown_does_not_wait_for_interval() -> None:
    state = State()
    app = Application(Reaper, instance(State, state))
    async with asyncio.timeout(5):
        await app.run()
    assert state.log == ["reaped"]


async def test_failure_cancels_stuck_sibling() -> None:
    state = State()
    app = Application(Failing, Hanging, instance(State, state))
    async with asyncio.timeout(5):
        with pytest.raises(ValueError, match="failed job"):
            await app.run()
    assert state.log == ["cancelled"]


def test_rejects_captured_transaction() -> None:
    with pytest.raises(DefinitionError, match=r"APP.*REQUEST.*Transaction"):
        _ = Application(NeedsTransaction, Persistence()).plan


async def test_rejects_zero_concurrency_before_launch() -> None:
    state = State()
    app = runner_app(state, QueueSignal(), Settings(concurrency=0))
    with pytest.raises(DefinitionError, match="concurrency"):
        await app.run()
    assert not state.log
