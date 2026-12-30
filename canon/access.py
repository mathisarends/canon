from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Concatenate

from .errors import Error


class Access:
    def __and__(self, other: Access) -> Access:
        return Junction(Mode.ALL, self, other)

    def __or__(self, other: Access) -> Access:
        return Junction(Mode.ANY, self, other)


class Mode(StrEnum):
    ALL = "all"
    ANY = "any"


@dataclass(frozen=True, slots=True)
class Junction(Access):
    mode: Mode
    left: Access
    right: Access


@dataclass(frozen=True, slots=True)
class BearerToken:
    value: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Cookie:
    scheme: str
    name: str


@dataclass(frozen=True, slots=True)
class Override:
    gate: Gate
    value: object


class Gate(Access):
    owner: type

    def __init__(
        self,
        fn: Callable[..., Any],
        *,
        requires: Access | None = None,
        raises: Sequence[Error] = (),
        denied: Error | None = None,
        authenticated: bool = False,
        cookie: Cookie | None = None,
        expires_at: Callable[[Any], datetime | None] | None = None,
    ) -> None:
        self.fn = fn
        self.requires = requires
        self.raises = tuple(raises)
        self.denied = denied
        self.authenticated = authenticated
        self.cookie = cookie
        self.expires_at = expires_at

    def __set_name__(self, owner: type, name: str) -> None:
        self.owner = owner

    def returning(self, value: object) -> Override:
        return Override(self, value)


@dataclass(frozen=True, slots=True)
class Bound(Access):
    gate: Gate
    argument: object


@dataclass(frozen=True, slots=True)
class Permission[T]:
    gate: Gate

    def __set_name__(self, owner: type, name: str) -> None:
        self.gate.__set_name__(owner, name)

    def __call__(self, action: T) -> Access:
        return Bound(self.gate, action)


public = Access()


def gate(
    *,
    requires: Access | None = None,
    raises: Sequence[Error] = (),
    denied: Error | None = None,
) -> Callable[[Callable[..., Any]], Gate]:
    def decorate(fn: Callable[..., Any]) -> Gate:
        return Gate(fn, requires=requires, raises=raises, denied=denied)

    return decorate


def authenticated(
    *,
    cookie: Cookie | None = None,
    expires_at: Callable[[Any], datetime | None] | None = None,
    raises: Sequence[Error] = (),
    denied: Error | None = None,
) -> Callable[[Callable[..., Any]], Gate]:
    def decorate(fn: Callable[..., Any]) -> Gate:
        return Gate(
            fn,
            authenticated=True,
            cookie=cookie,
            expires_at=expires_at,
            raises=raises,
            denied=denied,
        )

    return decorate


def permission(
    *,
    requires: Access | None = None,
    raises: Sequence[Error] = (),
    denied: Error | None = None,
) -> PermissionDecorator:
    return PermissionDecorator(requires, tuple(raises), denied)


@dataclass(frozen=True, slots=True)
class PermissionDecorator:
    requires: Access | None
    raises: tuple[Error, ...]
    denied: Error | None

    def __call__[T, **P](
        self, fn: Callable[Concatenate[Any, T, P], Any]
    ) -> Permission[T]:
        check = Gate(fn, requires=self.requires, raises=self.raises, denied=self.denied)
        return Permission(check)
