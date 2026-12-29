import re
from dataclasses import dataclass
from http import HTTPMethod, HTTPStatus
from typing import ClassVar

from fastapi import Request, Response, UploadFile as Upload
from starlette.responses import FileResponse as Download

from canon.declarations import Binding, Kind
from canon.model import DefinitionError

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

_PARAMETER = re.compile(r"\{([a-zA-Z_]\w*)\}")


@dataclass(frozen=True, slots=True)
class Endpoint(Binding):
    path: str
    verb: HTTPMethod
    status_code: int
    context: ClassVar[tuple[type, ...]] = (Request, Response)

    def route(self, name: str, inputs: tuple[str, ...]) -> str:
        if not self.path.startswith("/") or "?" in self.path or "#" in self.path:
            raise DefinitionError(f"Invalid path for {name}: {self.path}")
        for param in _PARAMETER.findall(self.path):
            if param not in inputs:
                raise DefinitionError(f"{name} has no input for path parameter {param}")
        normalized = _PARAMETER.sub(":", self.path)
        if "{" in normalized or "}" in normalized:
            raise DefinitionError(f"Invalid path parameter in {self.path}")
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
