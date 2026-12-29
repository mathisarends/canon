import asyncio
import inspect
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from typing import Any

from dishka import AsyncContainer, Scope
from pydantic import TypeAdapter

from canon.application import Runtime
from canon.declarations import Kind
from canon.di.resolve import Resolver
from canon.errors import Failure, Problem
from canon.methods import Method
from canon.observation import Activity, activate, observe

from .access import Admission, Identities, expired

__all__ = ["Call"]


_EMPTY: Mapping[type, object] = MappingProxyType({})


class Call:
    def __init__(
        self,
        runtime: Runtime,
        method: Method,
        values: Mapping[str, Any],
        *,
        context: Mapping[type, object] = _EMPTY,
        session: AsyncContainer | None = None,
        transport: str = "internal",
        identities: Identities | None = None,
    ) -> None:
        self.method = method
        self._shutdown = runtime.shutdown
        self._observers = runtime.observers
        self._activity = Activity(method.name, transport, method.target.fn)
        self._container = session if session is not None else runtime.container
        self._values = values
        self._admission = Admission(
            values, context, runtime.plan.overrides, identities=identities
        )

    @property
    def admitted(self) -> Mapping[type, object]:
        return self._admission.context

    async def result(self) -> Any:
        async with self.open() as value:
            adapter = TypeAdapter[Any](self.method.output)
            return adapter.validate_python(value)

    @asynccontextmanager
    async def open(self) -> AsyncGenerator[Any, None]:
        with activate(self._observers), observe(self._activity):
            if self._shutdown.failure is not None:
                raise Failure(Problem("unavailable", "Service unavailable", 503))
            async with self._timed() as value:
                yield value

    @asynccontextmanager
    async def _timed(self) -> AsyncGenerator[Any, None]:
        resolver = Resolver(self._container, {})
        duration = await resolver.value(self.method.contract.timeout)
        limit = asyncio.timeout(_seconds(duration))
        try:
            async with limit, self._invoke() as value:
                yield value
        except TimeoutError as error:
            if not limit.expired():
                raise
            raise Failure(
                Problem("deadline_exceeded", "Deadline exceeded", 504)
            ) from error
        except Failure:
            raise
        except Exception as error:
            for mapping in self.method.errors:
                if isinstance(error, mapping.exceptions):
                    raise Failure(mapping.render(error)) from error
            raise

    @asynccontextmanager
    async def _invoke(self) -> AsyncGenerator[Any, None]:
        context = self._admission.context
        if self.method.kind == Kind.METHOD:
            async with self._container(context=context, scope=Scope.REQUEST) as request:
                await self._admission.check(self.method.access, request)
                resolver = Resolver(request, context)
                yield await resolver.call(self.method.target, self._values)
        else:
            async with self._session() as session:
                async with session(context=context, scope=Scope.REQUEST) as request:
                    await self._admission.check(self.method.access, request)
                resolver = Resolver(session, context)
                async with _expiry(self._admission.expires):
                    result = await resolver.call(self.method.target, self._values)
                    try:
                        yield result
                    finally:
                        if inspect.isasyncgen(result):
                            await result.aclose()

    @asynccontextmanager
    async def _session(self) -> AsyncGenerator[AsyncContainer, None]:
        if self._container.scope is Scope.SESSION:
            yield self._container
        else:
            async with self._container(scope=Scope.SESSION) as session:
                yield session


@asynccontextmanager
async def _expiry(deadline: datetime | None) -> AsyncGenerator[None, None]:
    duration = None if deadline is None else deadline - datetime.now(UTC)
    limit = asyncio.timeout(_seconds(duration))
    try:
        async with limit:
            yield
    except TimeoutError as error:
        if limit.expired():
            raise expired() from error
        raise


def _seconds(duration: timedelta | None) -> float | None:
    return None if duration is None else duration.total_seconds()
