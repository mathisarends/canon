from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack
from dataclasses import dataclass

from dishka import AsyncContainer, Provider, Scope
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from canon.di import Boundary, Graph
from canon.di.resolve import Resolver
from canon.injection import Reference, source_of
from canon.lifecycle import Integration

from .sql import instrument

__all__ = ["Database"]


@dataclass(frozen=True, slots=True)
class Database(Integration):
    url: str | URL
    echo: bool = False
    pool_pre_ping: bool = True

    def providers(self) -> tuple[Provider, ...]:
        provider = Provider(scope=Scope.APP)
        provider.provide(_Pool)
        provider.provide(_engine)
        provider.provide(_sessions)
        provider.provide(_transaction, scope=Scope.REQUEST)
        return (provider,)

    def validate(self, graph: Graph) -> None:
        if isinstance(self.url, Reference):
            graph.require(source_of(self.url), Boundary("Database.url", Scope.APP))

    async def start(self, container: AsyncContainer, stack: AsyncExitStack) -> None:
        resolver = Resolver(container, {})
        url = await resolver.value(self.url)
        pool = await container.get(_Pool)
        pool.engine = create_async_engine(
            url, echo=self.echo, pool_pre_ping=self.pool_pre_ping
        )
        stack.push_async_callback(pool.engine.dispose)
        instrument(pool.engine, stack)


class _Pool:
    engine: AsyncEngine


def _engine(pool: _Pool) -> AsyncEngine:
    return pool.engine


def _sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def _transaction(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession, BaseException | None]:
    async with factory() as session:
        error = yield session
        if error is None:
            await session.commit()
        else:
            await session.rollback()
