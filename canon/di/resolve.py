import inspect
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from dishka import AsyncContainer

from canon.access import BearerToken
from canon.errors import Failure, Problem
from canon.injection import Reference, read, source_of
from canon.methods.handlers import Field, Handler
from canon.observation import resolved

_gate_context: ContextVar[Mapping[type, object]] = ContextVar("canon_gate_context")


def gate_value(key: type) -> Callable[[], object]:
    def value() -> object:
        return _gate_context.get()[key]

    return value


@dataclass(frozen=True, slots=True)
class Resolver:
    container: AsyncContainer
    context: Mapping[type, object]

    async def value[T](self, value: T) -> T:
        if isinstance(value, Reference):
            return await self._resolve(value)
        return value

    async def create[T](self, owner: type[T], fields: tuple[Field, ...]) -> T:
        instance = owner()
        for field in fields:
            item = await self._resolve(field.source)
            setattr(instance, field.name, item)
        return instance

    async def call(
        self,
        target: Handler,
        values: Mapping[str, Any],
        *,
        arguments: tuple[object, ...] = (),
        instance: Any = None,
    ) -> Any:
        if instance is None:
            instance = await self.create(target.owner, target.fields)
        params = target.inputs[len(arguments) :]
        kwargs = {
            param.name: values[param.name] for param in params if param.name in values
        }
        if target.channel is not None:
            kwargs[target.channel.name] = values[target.channel.name]
        for field in target.injected:
            kwargs[field.name] = await self._resolve(field.source)
        result = target.fn(instance, *arguments, **kwargs)
        if inspect.isawaitable(result):
            return await result
        return result

    async def _resolve(self, ref: Reference) -> Any:
        key = source_of(ref)
        if key in self.context:
            return read(ref, self.context[key])
        if key is BearerToken:
            raise Failure(Problem("unauthenticated", "Authentication required", 401))
        token = _gate_context.set(self.context)
        try:
            value = await self.container.get(key)
        finally:
            _gate_context.reset(token)
        return read(ref, resolved(value))
