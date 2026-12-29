from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from enum import Enum
from typing import Any
from urllib.parse import quote

from pydantic import TypeAdapter

__all__ = [
    "UNSET",
    "ApiError",
    "DecodeError",
    "Fields",
    "InterruptedStreamError",
    "Params",
    "RequestOptions",
    "Unset",
    "encode",
    "fields",
]


_JSON_ADAPTER = TypeAdapter[Any](Any)


class Unset(Enum):
    VALUE = 0


UNSET = Unset.VALUE


class ApiError(Exception):
    def __init__(self, code: str, title: str, status: int, *, data: Any = None) -> None:
        super().__init__(title)
        self.code = code
        self.status = status
        self.data = data


class InterruptedStreamError(Exception):
    pass


type DecodeError = Callable[[Mapping[str, Any]], ApiError]


# smelt: open-mapping -- A generated signature specifies the public input names and types.
type Fields = Mapping[str, object]

# smelt: open-mapping -- Values follow the generated HTTP parameter types.
type Values = dict[str, Any]


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestOptions:
    timeout: timedelta | None = None
    headers: Mapping[str, str] = field(default_factory=dict[str, str])
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Params:
    path: Fields = field(default_factory=dict[str, object])
    query: Fields = field(default_factory=dict[str, object])
    headers: Fields = field(default_factory=dict[str, object])
    cookies: Fields = field(default_factory=dict[str, object])
    body: object = UNSET
    files: Mapping[str, bytes] = field(default_factory=dict[str, bytes])

    def format(self, route: str) -> str:
        for name, value in self.path.items():
            escaped = quote(str(encode(value)), safe="")
            route = route.replace("{" + name + "}", escaped)
        return route


def fields(items: Fields) -> Values:
    return {key: encode(value) for key, value in items.items() if value is not UNSET}


def encode(value: object) -> Any:
    return _JSON_ADAPTER.dump_python(
        value, mode="json", by_alias=True, exclude_unset=True
    )
