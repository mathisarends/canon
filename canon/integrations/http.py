from __future__ import annotations

from dataclasses import dataclass
from http import HTTPMethod, HTTPStatus
from typing import ClassVar

from fastapi import Request, Response, UploadFile as Upload
from starlette.responses import FileResponse as Download

from canon.declarations import Binding, Kind
from canon.model import DefinitionError

from .paths import template

__all__ = [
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


@dataclass(frozen=True, slots=True)
class Endpoint(Binding):
    path: str
    verb: HTTPMethod
    status_code: int
    context: ClassVar[tuple[type, ...]] = (Request, Response)

    def route(self, name: str, inputs: tuple[str, ...]) -> str:
        normalized = template(self.path, inputs, name)
        return f"{self.verb} {normalized}"


def get(path: str, *, status_code: int = HTTPStatus.OK) -> Endpoint:
    return Endpoint("http", Kind.METHOD, path, HTTPMethod.GET, status_code)


def post(path: str, *, status_code: int = HTTPStatus.OK) -> Endpoint:
    return Endpoint("http", Kind.METHOD, path, HTTPMethod.POST, status_code)


def put(path: str, *, status_code: int = HTTPStatus.OK) -> Endpoint:
    return Endpoint("http", Kind.METHOD, path, HTTPMethod.PUT, status_code)


def patch(path: str, *, status_code: int = HTTPStatus.OK) -> Endpoint:
    return Endpoint("http", Kind.METHOD, path, HTTPMethod.PATCH, status_code)


def delete(path: str, *, status_code: int = HTTPStatus.OK) -> Endpoint:
    return Endpoint("http", Kind.METHOD, path, HTTPMethod.DELETE, status_code)


def sse(path: str) -> Endpoint:
    return Endpoint("sse", Kind.STREAM, path, HTTPMethod.GET, HTTPStatus.OK)


@dataclass(frozen=True, slots=True)
class Prefix:
    path: str

    def prefix(self, path: str) -> Prefix:
        return Prefix(_join(self.path, path))

    def get(self, path: str = "", *, status_code: int = HTTPStatus.OK) -> Endpoint:
        return get(self._path(path), status_code=status_code)

    def post(self, path: str = "", *, status_code: int = HTTPStatus.OK) -> Endpoint:
        return post(self._path(path), status_code=status_code)

    def put(self, path: str = "", *, status_code: int = HTTPStatus.OK) -> Endpoint:
        return put(self._path(path), status_code=status_code)

    def patch(self, path: str = "", *, status_code: int = HTTPStatus.OK) -> Endpoint:
        return patch(self._path(path), status_code=status_code)

    def delete(self, path: str = "", *, status_code: int = HTTPStatus.OK) -> Endpoint:
        return delete(self._path(path), status_code=status_code)

    def sse(self, path: str = "") -> Endpoint:
        return sse(self._path(path))

    def _path(self, path: str) -> str:
        return _join(self.path, path) if path else self.path


def prefix(path: str) -> Prefix:
    return Prefix(_join("", path))


def _join(base: str, path: str) -> str:
    if not path.startswith("/") or "//" in path:
        raise DefinitionError(f"Invalid HTTP path: {path}")
    return base.removesuffix("/") + path
