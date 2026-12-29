from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Any, ClassVar

from .access import Access
from .errors import Error
from .model import DefinitionError, snake_case


class Feature:
    namespace: ClassVar[str]
    requirements: ClassVar[tuple[Access, ...]] = ()
    errors: ClassVar[tuple[Error, ...]] = ()

    def __init_subclass__(
        cls,
        *,
        name: str | None = None,
        requires: Access | None = None,
        raises: Sequence[Error] = (),
    ) -> None:
        super().__init_subclass__()
        cls.namespace = name if name is not None else snake_case(cls.__name__)
        inherited: list[Access] = []
        errors: list[Error] = []
        for parent in cls.__bases__:
            if issubclass(parent, Feature):
                inherited.extend(parent.requirements)
                errors.extend(parent.errors)
        if requires is not None:
            inherited.append(requires)
        cls.requirements = tuple(inherited)
        cls.errors = (*errors, *raises)


class Worker:
    grace = timedelta(seconds=30)


class Kind(StrEnum):
    METHOD = "method"
    STREAM = "stream"
    CHANNEL = "channel"
    PEER = "peer"


@dataclass(frozen=True, slots=True)
class Binding:
    transport: str
    kind: Kind
    context: ClassVar[tuple[type, ...]] = ()

    def route(self, name: str, _inputs: tuple[str, ...], /) -> str:
        return f"{self.transport} {name}"

    def group(self) -> str | None:
        return None

    def __call__[F: Callable[..., Any]](self, fn: F) -> F:
        fn.__dict__["__canon_bindings__"] = (self, *bindings(fn))
        return fn


@dataclass(frozen=True, slots=True)
class SessionBinding(Binding):
    path: str
    requires: Access | None


@dataclass(frozen=True, slots=True)
class Contract:
    name: str | None
    requires: Access | None
    raises: tuple[Error, ...]
    idempotent: bool
    timeout: timedelta | None
    deprecated: bool

    def __call__[F: Callable[..., Any]](self, fn: F) -> F:
        if declared(fn) is not None:
            raise DefinitionError(f"Duplicate contract on {fn}")
        fn.__dict__["__canon_contract__"] = self
        return fn


def contract(
    *,
    name: str | None = None,
    requires: Access | None = None,
    raises: Sequence[Error] = (),
    idempotent: bool = False,
    timeout: timedelta | None = None,
    deprecated: bool = False,
) -> Contract:
    return Contract(name, requires, tuple(raises), idempotent, timeout, deprecated)


def bindings(fn: Callable[..., Any]) -> tuple[Binding, ...]:
    return vars(fn).get("__canon_bindings__", ())


def declared(fn: Callable[..., Any]) -> Contract | None:
    return vars(fn).get("__canon_contract__")
