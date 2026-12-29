from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class Activity:
    operation: str
    transport: str
    target: Callable[..., Any] | None = None


class Observer(Protocol):
    def span(self, activity: Activity) -> AbstractContextManager[None]: ...

    def resolved(self, value: object) -> None: ...


_active: ContextVar[tuple[Observer, ...]] = ContextVar("canon_observers", default=())


@contextmanager
def activate(observers: tuple[Observer, ...]) -> Generator[None, None, None]:
    token = _active.set(observers)
    try:
        yield
    finally:
        _active.reset(token)


@contextmanager
def observe(activity: Activity) -> Generator[None, None, None]:
    with ExitStack() as stack:
        for observer in _active.get():
            stack.enter_context(observer.span(activity))
        yield


def observers() -> tuple[Observer, ...]:
    return _active.get()


def resolved[T](value: T) -> T:
    for observer in _active.get():
        observer.resolved(value)
    return value
