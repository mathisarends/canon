from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .domain import RunStatus
from .settings import RunSettings
from .storage import Change, Run


@dataclass(frozen=True, slots=True, kw_only=True)
class ClaimedRun:
    run_id: UUID
    claim_id: UUID
    agent: str
    instruction: str
    start_url: str | None


class RunQueue:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], settings: RunSettings
    ) -> None:
        self._sessions = sessions
        self._duration = settings.lease_duration

    async def claim(self) -> ClaimedRun | None:
        head = (
            select(Run.run_id)
            .where(Run.status == RunStatus.QUEUED)
            .order_by(Run.created_at, Run.run_id)
            .limit(1)
            .scalar_subquery()
        )
        claim_id = uuid4()
        statement = (
            update(Run)
            .where(Run.run_id == head, Run.status == RunStatus.QUEUED)
            .values(
                status=RunStatus.RUNNING,
                claim_id=claim_id,
                lease_until=datetime.now(UTC) + self._duration,
            )
            .returning(Run)
        )
        async with self._sessions.begin() as session:
            run = await session.scalar(statement)
            if run is None:
                return None
            session.add(Change(run_id=run.run_id, status=RunStatus.RUNNING))
            return ClaimedRun(
                run_id=run.run_id,
                claim_id=claim_id,
                agent=run.agent,
                instruction=run.instruction,
                start_url=run.start_url,
            )

    async def renew(self, claim: ClaimedRun) -> bool:
        now = datetime.now(UTC)
        statement = (
            update(Run)
            .where(
                Run.run_id == claim.run_id,
                Run.claim_id == claim.claim_id,
                Run.lease_until > now,
            )
            .values(lease_until=now + self._duration)
            .returning(Run.run_id)
        )
        async with self._sessions.begin() as session:
            updated = await session.scalar(statement)
            return updated is not None

    async def finish(self, claim: ClaimedRun, output: str | None) -> bool:
        status = RunStatus.SUCCEEDED if output is not None else RunStatus.FAILED
        statement = (
            update(Run)
            .where(
                Run.run_id == claim.run_id,
                Run.claim_id == claim.claim_id,
                Run.lease_until > datetime.now(UTC),
            )
            .values(status=status, output=output, claim_id=None, lease_until=None)
            .returning(Run.run_id)
        )
        async with self._sessions.begin() as session:
            updated = await session.scalar(statement)
            if updated is None:
                return False
            session.add(Change(run_id=claim.run_id, status=status))
            return True

    async def reap(self) -> int:
        statement = (
            update(Run)
            .where(
                Run.status == RunStatus.RUNNING, Run.lease_until <= datetime.now(UTC)
            )
            .values(status=RunStatus.QUEUED, claim_id=None, lease_until=None)
            .returning(Run.run_id)
        )
        async with self._sessions.begin() as session:
            result = await session.scalars(statement)
            returned = result.all()
            for run_id in returned:
                session.add(Change(run_id=run_id, status=RunStatus.QUEUED))
            return len(returned)
