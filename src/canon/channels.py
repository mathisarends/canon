from collections.abc import AsyncIterator, Callable
from typing import Protocol

_EVENT_NAME = "__canon_event__"


class Channel[Input, Output](Protocol):
    def __aiter__(self) -> AsyncIterator[Input]: ...

    async def send(self, message: Output) -> None: ...


def event[T](name: str) -> Callable[[type[T]], type[T]]:
    def decorate(cls: type[T]) -> type[T]:
        setattr(cls, _EVENT_NAME, name)
        return cls

    return decorate
