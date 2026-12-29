import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .domain import (
    AgentRunConflictError,
    AgentRunNotFoundError,
    RunStatus,
    SubmitRunCommand,
    UnknownAgentError,
)
from .settings import RunSettings
from .storage import Change, Run


class AgentRunService:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], settings: RunSettings
    ) -> None:
        self._sessions = sessions
        self._interval = settings.poll_interval

    async def submit(self, command: SubmitRunCommand) -> Run:
        if command.agent not in {"echo", "browser"}:
            raise UnknownAgentError
        run = Run(
            run_id=command.run_id,
            owner_id=command.owner_id,
            agent=command.agent,
            instruction=command.instruction,
            start_url=command.start_url,
            status=RunStatus.QUEUED,
            created_at=datetime.now(UTC),
        )
        try:
            async with self._sessions.begin() as session:
                session.add(run)
                session.add(Change(run_id=run.run_id, status=run.status))
        except IntegrityError as error:
            raise AgentRunConflictError from error
        return run

    async def get(self, run_id: UUID, owner_id: UUID) -> Run:
        async with self._sessions() as session:
            return await _owned(session, run_id, owner_id)

    async def cancel(self, run_id: UUID, owner_id: UUID) -> Run:
        statement = (
            update(Run)
            .where(
                Run.run_id == run_id,
                Run.owner_id == owner_id,
                Run.status.in_([RunStatus.QUEUED, RunStatus.RUNNING]),
            )
            .values(status=RunStatus.CANCELLED, claim_id=None, lease_until=None)
            .returning(Run)
        )
        async with self._sessions.begin() as session:
            run = await session.scalar(statement)
            if run is None:
                return await _owned(session, run_id, owner_id)
            session.add(Change(run_id=run_id, status=RunStatus.CANCELLED))
            return run

    async def events(
        self, run_id: UUID, owner_id: UUID, after: int
    ) -> AsyncIterator[Change]:
        cursor = after
        while True:
            async with self._sessions() as session:
                run = await _owned(session, run_id, owner_id)
                statement = (
                    select(Change)
                    .where(Change.run_id == run_id, Change.event_id > cursor)
                    .order_by(Change.event_id)
                )
                changes = await session.scalars(statement)
                batch = changes.all()
            for item in batch:
                cursor = item.event_id
                yield item
                if item.status.finished:
                    return
            if run.status.finished:
                return
            await asyncio.sleep(self._interval.total_seconds())


async def _owned(session: AsyncSession, run_id: UUID, owner_id: UUID) -> Run:
    run = await session.get(Run, run_id)
    if run is None or run.owner_id != owner_id:
        raise AgentRunNotFoundError
    return run
