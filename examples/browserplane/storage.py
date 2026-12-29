from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from canon import inject, startup
from canon.integrations.database import Database

from .domain import RunStatus
from .settings import RunSettings


class Schema(DeclarativeBase):
    pass


class Run(Schema):
    __tablename__ = "agent_runs"

    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(index=True)
    agent: Mapped[str]
    instruction: Mapped[str]
    start_url: Mapped[str | None]
    status: Mapped[RunStatus] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    output: Mapped[str | None]
    claim_id: Mapped[UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Change(Schema):
    __tablename__ = "run_changes"

    event_id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(index=True)
    status: Mapped[RunStatus]


database = Database(url=inject(RunSettings).database_url)


@startup
async def prepare(engine: AsyncEngine = inject()) -> None:
    async with engine.begin() as connection:
        if engine.dialect.name == "sqlite":
            await connection.exec_driver_sql("BEGIN IMMEDIATE")
        await connection.run_sync(Schema.metadata.create_all)
