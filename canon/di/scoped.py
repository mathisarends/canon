from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from dishka import AsyncContainer, Scope

from canon.observation import resolved


@dataclass(frozen=True, slots=True)
class Scoped[T]:
    container: AsyncContainer
    target: type[T]

    @asynccontextmanager
    async def open(self) -> AsyncGenerator[T, None]:
        async with self.container(scope=Scope.REQUEST) as request:
            value = await request.get(self.target)
            yield resolved(value)


def scoped_factory(target: type) -> Callable[[AsyncContainer], Scoped[Any]]:
    def create(container: AsyncContainer) -> Scoped[Any]:
        return Scoped[Any](container, target)

    return create
