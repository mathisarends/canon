from __future__ import annotations

from dataclasses import dataclass
from inspect import isabstract
from typing import Any, get_args, get_origin

from dishka import (
    STRICT_VALIDATION,
    AsyncContainer,
    BaseScope,
    Provider,
    Scope,
    make_async_container,
)
from dishka.exception_base import DishkaError

from canon.model import DefinitionError
from canon.observation import resolved

from .resolve import gate_value
from .scoped import Scoped, scoped_factory
from .sources import Source, sources

__all__ = ["Boundary", "Graph", "Scoped"]


@dataclass(frozen=True, slots=True)
class Boundary:
    name: str
    scope: BaseScope
    available: frozenset[Any] = frozenset()
    session: frozenset[Any] | None = None

    def nested(self, scope: BaseScope) -> Boundary:
        available = self.available
        if scope == Scope.SESSION and self.session is not None:
            available = self.session
        return Boundary(self.name, scope, available, session=self.session)


class Graph:
    def __init__(
        self,
        providers: tuple[Provider, ...],
        contextual: dict[Any, Scope],
    ) -> None:
        self.generated = _context_provider(contextual)
        self.providers = (*providers, self.generated)
        self.contextual = frozenset(contextual)
        self.entries: dict[Any, Source] = {}
        self.used: set[Any] = set()
        self._settings: tuple[Any, ...] = ()
        for provider in providers:
            self._register(provider)
        self._register(self.generated)

    def validate(self) -> None:
        required: list[Any] = []
        for key, entry in self.entries.items():
            if key in self.used and entry.scope == Scope.APP and _settings(key):
                required.append(key)
        self._settings = tuple(required)
        for item in tuple(self.entries.values()):
            boundary = Boundary(
                str(item.target), item.scope or Scope.REQUEST, self.contextual
            )
            self.require(item.target, boundary)
        self.container()

    async def prepare(self, container: AsyncContainer) -> None:
        for key in self._settings:
            value = await container.get(key)
            resolved(value)

    def container(self) -> AsyncContainer:
        try:
            return make_async_container(
                *self.providers, validation_settings=STRICT_VALIDATION
            )
        except DishkaError as error:
            raise DefinitionError(str(error)) from error

    def require(
        self, key: Any, boundary: Boundary, trail: tuple[Any, ...] = ()
    ) -> None:
        path = _path(boundary, (*trail, key))
        if key in trail:
            raise DefinitionError(f"Dependency cycle: {path}")
        if key in self.contextual and key not in boundary.available:
            raise DefinitionError(f"Unavailable on this access path: {path}")
        self.used.add(key)
        if key is AsyncContainer:
            return
        if key not in self.entries:
            self._provide(key, path)
        entry = self.entries[key]
        scope = entry.scope if entry.scope is not None else boundary.scope
        if scope > boundary.scope:
            raise DefinitionError(f"{boundary.scope} cannot hold {scope}: {path}")
        nested = boundary.nested(scope)
        for dependency in entry.dependencies:
            self.require(dependency, nested, (*trail, key))

    def _provide(self, key: Any, path: str) -> None:
        provider = Provider()
        if get_origin(key) is Scoped:
            target = get_args(key)[0]
            provider.provide(scoped_factory(target), provides=key, scope=Scope.APP)
        elif _settings(key):
            provider.provide(lambda: key(), provides=key, scope=Scope.APP)
        elif _concrete(key):
            try:
                provider.provide(key, scope=Scope.REQUEST)
            except (DishkaError, TypeError, ValueError) as error:
                raise DefinitionError(f"Cannot construct {path}: {error}") from error
        else:
            raise DefinitionError(f"Missing provider: {path}")
        self._register(provider)
        self.providers = (*self.providers, provider)
        if get_origin(key) is Scoped:
            self.require(get_args(key)[0], Boundary(path, Scope.REQUEST))

    def _register(self, provider: Provider) -> None:
        for source in sources(provider):
            if source.target in self.entries:
                raise DefinitionError(f"Ambiguous providers for {source.target}")
            self.entries[source.target] = source


def _context_provider(contextual: dict[Any, Scope]) -> Provider:
    provider = Provider()
    for key, scope in contextual.items():
        if scope == Scope.SESSION:
            provider.provide(gate_value(key), provides=key, scope=scope, cache=False)
        else:
            provider.from_context(key, scope=scope)
    return provider


def _settings(key: Any) -> bool:
    return isinstance(key, type) and any(
        cls.__module__ == "pydantic_settings.main" and cls.__name__ == "BaseSettings"
        for cls in key.__mro__
    )


def _concrete(key: Any) -> bool:
    return (
        isinstance(key, type)
        and key.__module__ != "builtins"
        and not isabstract(key)
        and not getattr(key, "_is_protocol", False)
    )


def _path(boundary: Boundary, trail: tuple[Any, ...]) -> str:
    names = (getattr(item, "__name__", str(item)) for item in trail)
    return " -> ".join((boundary.name, *names))
