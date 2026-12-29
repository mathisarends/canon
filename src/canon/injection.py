from __future__ import annotations

from dataclasses import dataclass
from typing import Any, overload


@dataclass(frozen=True, slots=True)
class Reference:
    __canon_target__: Any
    __canon_steps__: tuple[str, ...] = ()

    def __getattr__(self, name: str) -> Reference:
        if name.startswith("_"):
            raise AttributeError(name)
        return Reference(self.__canon_target__, (*self.__canon_steps__, name))


def source_of(reference: Reference) -> Any:
    return reference.__canon_target__


def read(reference: Reference, value: Any) -> Any:
    for name in reference.__canon_steps__:
        value = getattr(value, name)
    return value


@overload
def inject[T](target: type[T], /) -> T: ...


@overload
def inject() -> Any: ...


def inject(target: Any = None, /) -> Any:
    return Reference(target)
