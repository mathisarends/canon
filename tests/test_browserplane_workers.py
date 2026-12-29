import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from canon.testing import instance
from examples.browserplane import api, browser, runner, scheduler
from examples.browserplane.domain import RunStatus, SubmitRunCommand
from examples.browserplane.queue import RunQueue
from examples.browserplane.service import AgentRunService
from examples.browserplane.settings import RunSettings
from examples.browserplane.storage import Run
from tests.fixtures.live import serve


@pytest.fixture
def settings(tmp_path: Path) -> RunSettings:
    return RunSettings(
        database_url=f"sqlite+aiosqlite:///{tmp_path.as_posix()}/queue.db",
        poll_interval=timedelta(milliseconds=40),
        reap_interval=timedelta(milliseconds=100),
        drain_timeout=timedelta(seconds=1),
    )


@pytest.fixture
def command() -> SubmitRunCommand:
    return SubmitRunCommand(
        owner_id=UUID(int=1),
        run_id=UUID(int=2),
        agent="echo",
        instruction="demo",
        start_url=None,
    )


async def test_two_processes_contend_then_cancellation_wins(
    settings: RunSettings, command: SubmitRunCommand
) -> None:
    config = instance(RunSettings, settings)
    async with (
        api.app.override(config).open() as backend,
        runner.app.override(config).open() as first,
        runner.app.override(config).open() as second,
    ):
        service = await backend.container.get(AgentRunService)
        await service.submit(command)
        left = await first.container.get(RunQueue)
        right = await second.container.get(RunQueue)
        attempts = await asyncio.gather(left.claim(), right.claim())
        claimed = [item for item in attempts if item is not None]
        assert len(claimed) == 1
        assert await left.renew(claimed[0])
        await service.cancel(command.run_id, command.owner_id)
        assert not await left.renew(claimed[0])
        assert not await left.finish(claimed[0], "late")
        result = await service.get(command.run_id, command.owner_id)
        assert result.status == RunStatus.CANCELLED
        assert result.output is None


async def test_recover_expired_lease_after_restart(
    settings: RunSettings, command: SubmitRunCommand
) -> None:
    config = instance(RunSettings, settings)
    async with api.app.override(config).open() as backend:
        service = await backend.container.get(AgentRunService)
        await service.submit(command)
    async with runner.app.override(config).open() as first:
        queue = await first.container.get(RunQueue)
        old = await queue.claim()
        assert old is not None
    async with scheduler.app.override(config).open() as coordinator:
        sessions = await coordinator.container.get(async_sessionmaker[AsyncSession])
        async with sessions.begin() as session:
            await session.execute(
                update(Run).values(lease_until=datetime(2020, 1, 1, tzinfo=UTC))
            )
        reaper = await coordinator.container.get(RunQueue)
        assert await reaper.reap() == 1
        assert await reaper.reap() == 0
    async with runner.app.override(config).open() as second:
        queue = await second.container.get(RunQueue)
        recovered = await queue.claim()
        assert recovered is not None
        assert old.claim_id != recovered.claim_id
        assert not await queue.finish(old, "stale")
        assert await queue.finish(recovered, "hello")
    async with api.app.override(config).open() as backend:
        service = await backend.container.get(AgentRunService)
        run = await service.get(command.run_id, command.owner_id)
        assert run.output == "hello"
        changes = service.events(command.run_id, command.owner_id, after=0)
        assert [change.status async for change in changes] == [
            RunStatus.QUEUED,
            RunStatus.RUNNING,
            RunStatus.QUEUED,
            RunStatus.RUNNING,
            RunStatus.SUCCEEDED,
        ]


async def test_four_independent_applications(settings: RunSettings) -> None:
    async with serve(browser.app) as browser_url:
        config = instance(
            RunSettings, settings.model_copy(update={"browser_url": browser_url})
        )
        owner = str(UUID(int=1))
        async with (
            serve(api.app.override(config)) as url,
            httpx.AsyncClient(base_url=url, timeout=10) as client,
            scheduler.app.override(config).open() as coordinator,
            coordinator.workers(),
        ):
            submission = await client.post(
                "/agent-runs",
                json={
                    "owner_id": owner,
                    "agent": "browser",
                    "instruction": "title",
                    "start_url": "https://example.org",
                },
            )
            assert submission.status_code == 202
            path = "/agent-runs/" + submission.json()["run_id"]
            async with runner.app.override(config).open() as process, process.workers():
                events = await client.get(path + "/events", params={"owner_id": owner})
                assert events.text.count("event: status") == 3
                assert '"status":"succeeded"' in events.text
            result = await client.get(path, params={"owner_id": owner})
            assert result.json()["output"] == "example.org: title"
