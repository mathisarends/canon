from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from dishka import AsyncContainer, Scope


@dataclass(frozen=True, slots=True)
class Scoped[T]:
    container: AsyncContainer
    target: type[T]

    @asynccontextmanager
    async def open(self) -> AsyncGenerator[T, None]:
        async with self.container(scope=Scope.REQUEST) as request:
            yield await request.get(self.target)


def scoped_factory(target: type) -> Callable[[AsyncContainer], Scoped[Any]]:
    def create(container: AsyncContainer) -> Scoped[Any]:
        return Scoped[Any](container, target)

    return create
