from collections.abc import Iterator
from copy import copy
from dataclasses import dataclass
from typing import Any

from dishka import BaseScope, Provider, Scope


@dataclass(frozen=True, slots=True)
class Source:
    target: Any
    scope: BaseScope | None
    dependencies: tuple[Any, ...]


def constant[T](key: type[T], value: T) -> Provider:
    provider = Provider(scope=Scope.APP)
    provider.provide(lambda: value, provides=key)
    return provider


def combine(
    providers: tuple[Provider, ...], overrides: tuple[Provider, ...]
) -> tuple[Provider, ...]:
    if not overrides:
        return providers
    keys: set[Any] = set()
    for provider in overrides:
        keys.update(item.target for item in sources(provider))
    return (*(_without(provider, keys) for provider in providers), *overrides)


def sources(provider: Provider) -> Iterator[Source]:
    for factory in provider.factories:
        params = (*factory.dependencies, *factory.kw_dependencies.values())
        dependencies = tuple(param.type_hint for param in params)
        yield Source(factory.provides.type_hint, factory.scope, dependencies)
    for context in provider.context_vars:
        yield Source(context.provides.type_hint, context.scope, ())
    for alias in provider.aliases:
        yield Source(alias.provides.type_hint, None, (alias.source.type_hint,))


def _without(provider: Provider, keys: set[Any]) -> Provider:
    updated = copy(provider)
    updated.factories = [
        item for item in provider.factories if item.provides.type_hint not in keys
    ]
    updated.context_vars = [
        item for item in provider.context_vars if item.provides.type_hint not in keys
    ]
    updated.aliases = [
        item for item in provider.aliases if item.provides.type_hint not in keys
    ]
    return updated
