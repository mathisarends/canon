from dataclasses import dataclass
from http import HTTPMethod, HTTPStatus
from typing import ClassVar

from fastapi import Request, Response, UploadFile as Upload
from starlette.responses import FileResponse as Download

from canon.declarations import Binding, Kind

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
