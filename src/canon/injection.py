from __future__ import annotations

from dataclasses import dataclass
from typing import Any, overload


@dataclass(frozen=True, slots=True)
class Reference:
    target: Any
    path: tuple[str, ...] = ()

    def __getattr__(self, name: str) -> Reference:
        if name.startswith("_"):
            raise AttributeError(name)
        return Reference(self.target, (*self.path, name))

    def read(self, value: Any) -> Any:
        for name in self.path:
            value = getattr(value, name)
        return value


@overload
def inject[T](target: type[T], /) -> T: ...


@overload
def inject() -> Any: ...


def inject(target: Any = None, /) -> Any:
    return Reference(target)
