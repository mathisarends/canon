import asyncio
import inspect
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from types import TracebackType
from typing import Any

from dishka import AsyncContainer, Provider, Scope

from .declarations import Kind
from .di import Boundary, Graph
from .injection import Reference, source_of
from .model import DefinitionError, signature
from .observation import Activity, Observer, observe, resolved


class Resources(AsyncExitStack):
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool | None:
        with observe(Activity("application.shutdown", "application")):
            return await super().__aexit__(exc_type, exc, tb)


@dataclass(frozen=True, slots=True)
class ApplicationInfo:
    name: str
    version: str | None = None


class Shutdown:
    def __init__(self) -> None:
        self._event = asyncio.Event()
        self.failure: BaseException | None = None

    @property
    def requested(self) -> bool:
        return self._event.is_set()

    def request(self, error: BaseException | None = None) -> None:
        if self.failure is None:
            self.failure = error
        self._event.set()

    async def wait(self) -> None:
        await self._event.wait()


class Integration:
    priority = 0

    def install(
        self, info: ApplicationInfo, stack: AsyncExitStack, /
    ) -> Observer | None:
        pass

    def providers(self) -> tuple[Provider, ...]:
        return ()

    def validate(self, graph: Graph) -> None:
        pass

    def validate_admission(self, graph: Graph, kind: Kind, boundary: Boundary) -> None:
        pass

    async def start(self, container: AsyncContainer, stack: AsyncExitStack) -> None:
        pass


@dataclass(frozen=True, slots=True)
class Hook:
    fn: Callable[..., Any]
    dependencies: tuple[tuple[str, Any], ...]

    def validate(self, graph: Graph) -> None:
        for name, key in self.dependencies:
            graph.require(key, Boundary(f"{self.fn}.{name}", Scope.APP))

    async def start(self, container: AsyncContainer, stack: AsyncExitStack) -> None:
        kwargs: dict[str, Any] = {}
        for name, key in self.dependencies:
            value = await container.get(key)
            kwargs[name] = resolved(value)
        if inspect.isasyncgenfunction(self.fn):
            context = asynccontextmanager(self.fn)(**kwargs)
            await stack.enter_async_context(context)
        else:
            result = self.fn(**kwargs)
            if inspect.isawaitable(result):
                await result


def startup(fn: Callable[..., Any]) -> Hook:
    if inspect.isasyncgenfunction(fn) or inspect.isgeneratorfunction(fn):
        raise DefinitionError("Use @lifespan for an async generator")
    return _hook(fn)


def lifespan(fn: Callable[..., AsyncIterator[None]]) -> Hook:
    if not inspect.isasyncgenfunction(fn):
        raise DefinitionError("@lifespan needs an async generator")
    return _hook(fn)


def _hook(fn: Callable[..., Any]) -> Hook:
    params = signature(fn).parameters.values()
    dependencies: list[tuple[str, Any]] = []
    for param in params:
        if (
            not isinstance(param.default, Reference)
            or source_of(param.default) is not None
            or param.annotation is inspect.Parameter.empty
        ):
            raise DefinitionError(f"Hook {fn} needs {param.name}: Type = inject()")
        dependencies.append((param.name, param.annotation))
    return Hook(fn, tuple(dependencies))
