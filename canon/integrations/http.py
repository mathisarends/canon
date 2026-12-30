from __future__ import annotations

from dataclasses import dataclass, field
from http import HTTPMethod, HTTPStatus
from typing import ClassVar, TypedDict, Unpack

from fastapi import Request, Response, UploadFile as Upload
from starlette.responses import FileResponse as Download

from canon.access import Cookie
from canon.declarations import Binding, Kind
from canon.model import DefinitionError

from .paths import template

__all__ = [
    "Cookie",
    "Download",
    "Request",
    "Response",
    "Upload",
    "delete",
    "get",
    "patch",
    "post",
    "prefix",
    "put",
    "sse",
]


class _Options(TypedDict, total=False):
    status_code: int
    media_type: str
    headers: tuple[str, ...]
    include_in_schema: bool


@dataclass(frozen=True, slots=True)
class Endpoint(Binding):
    path: str
    verb: HTTPMethod
    status_code: int = HTTPStatus.OK
    media_type: str | None = field(default=None, kw_only=True)
    headers: tuple[str, ...] | None = field(default=None, kw_only=True)
    include_in_schema: bool = field(default=True, kw_only=True)
    context: ClassVar[tuple[type, ...]] = (Request, Response)

    def route(self, name: str, inputs: tuple[str, ...]) -> str:
        normalized = template(self.path, inputs, name)
        return f"{self.verb} {normalized}"


def get(path: str, **options: Unpack[_Options]) -> Endpoint:
    return Endpoint("http", Kind.METHOD, path, HTTPMethod.GET, **options)


def post(path: str, **options: Unpack[_Options]) -> Endpoint:
    return Endpoint("http", Kind.METHOD, path, HTTPMethod.POST, **options)


def put(path: str, **options: Unpack[_Options]) -> Endpoint:
    return Endpoint("http", Kind.METHOD, path, HTTPMethod.PUT, **options)


def patch(path: str, **options: Unpack[_Options]) -> Endpoint:
    return Endpoint("http", Kind.METHOD, path, HTTPMethod.PATCH, **options)


def delete(path: str, **options: Unpack[_Options]) -> Endpoint:
    return Endpoint("http", Kind.METHOD, path, HTTPMethod.DELETE, **options)


def sse(path: str, *, include_in_schema: bool = True) -> Endpoint:
    return Endpoint(
        "sse",
        Kind.STREAM,
        path,
        HTTPMethod.GET,
        include_in_schema=include_in_schema,
    )


@dataclass(frozen=True, slots=True)
class Prefix:
    path: str

    def prefix(self, path: str) -> Prefix:
        return Prefix(_join(self.path, path))

    def get(self, path: str = "", **options: Unpack[_Options]) -> Endpoint:
        return get(self._path(path), **options)

    def post(self, path: str = "", **options: Unpack[_Options]) -> Endpoint:
        return post(self._path(path), **options)

    def put(self, path: str = "", **options: Unpack[_Options]) -> Endpoint:
        return put(self._path(path), **options)

    def patch(self, path: str = "", **options: Unpack[_Options]) -> Endpoint:
        return patch(self._path(path), **options)

    def delete(self, path: str = "", **options: Unpack[_Options]) -> Endpoint:
        return delete(self._path(path), **options)

    def sse(self, path: str = "", *, include_in_schema: bool = True) -> Endpoint:
        return sse(self._path(path), include_in_schema=include_in_schema)

    def _path(self, path: str) -> str:
        return _join(self.path, path) if path else self.path


def prefix(path: str) -> Prefix:
    return Prefix(_join("", path))


def _join(base: str, path: str) -> str:
    if not path.startswith("/") or "//" in path:
        raise DefinitionError(f"Invalid HTTP path: {path}")
    return base.removesuffix("/") + path
