import pytest
from pydantic_settings import BaseSettings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from canon import (
    Application,
    DefinitionError,
    Feature,
    Worker,
    contract,
    gate,
    inject,
    public,
    startup,
)
from canon.errors import Conflict, Failure
from canon.execution import Call
from canon.integrations.database import Database


class Settings(BaseSettings):
    database_url: str


class NameTaken(Exception):
    pass


class Access(Feature):
    session = inject(AsyncSession)

    @gate()
    async def allowed(self) -> bool:
        await self.session.execute(text("insert into events values ('gate')"))
        return True

    @gate()
    async def rejected(self) -> bool:
        await self.session.execute(text("insert into events values ('rejected')"))
        return False


class Fallback(Feature, requires=Access.rejected | public):
    @contract()
    async def count(self, db: AsyncSession = inject()) -> int:
        return int(await db.scalar(text("select count(*) from events")))


class Events(Feature, requires=Access.allowed):
    @contract(raises=[Conflict(NameTaken)])
    async def add(self, name: str, db: AsyncSession = inject()) -> int:
        await db.execute(text("insert into events values (:name)"), {"name": name})
        if name == "duplicate":
            raise NameTaken
        count = await db.scalar(text("select count(*) from events"))
        return int(count)


class Invalid(Worker):
    session = inject(AsyncSession)

    async def run(self) -> None:
        pass


@startup
async def create_tables(engine: AsyncEngine = inject()) -> None:
    async with engine.begin() as conn:
        await conn.execute(text("create table events (name text not null)"))


async def test_transaction_contains_gate_and_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = inject(Settings)
    database = Database(url=settings.database_url)
    app = Application(database, create_tables, Events)
    (method,) = app.plan.methods
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite://")
    async with app.open() as runtime:
        first = Call(runtime, method, {"name": "first"})
        assert await first.result() == 2
        second = Call(runtime, method, {"name": "duplicate"})
        with pytest.raises(Failure) as failure:
            await second.result()
        assert failure.value.problem.status == 409
        factory = await runtime.container.get(async_sessionmaker[AsyncSession])
        async with factory.begin() as session:
            names = await session.scalars(
                text("select name from events order by rowid")
            )
            assert list(names) == ["gate", "first"]


async def test_shared_declaration_opens_independent_engines() -> None:
    database = Database("sqlite+aiosqlite://")
    app = Application(database, create_tables)
    async with app.open() as first, app.open() as second:
        engine = await first.container.get(AsyncEngine)
        assert engine is not await second.container.get(AsyncEngine)


async def test_rejected_branch_rolls_back_before_alternative() -> None:
    app = Application(Database("sqlite+aiosqlite://"), create_tables, Fallback)
    async with app.open() as runtime:
        assert await Call(runtime, app.plan.methods[0], {}).result() == 0


def test_no_long_lived_session_on_worker() -> None:
    app = Application(Database("sqlite+aiosqlite://"), Invalid)
    with pytest.raises(DefinitionError, match=r"APP.*REQUEST.*AsyncSession"):
        _ = app.plan
