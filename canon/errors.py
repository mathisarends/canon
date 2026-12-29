from collections.abc import Callable, Iterable
from dataclasses import dataclass, fields, is_dataclass
from http import HTTPStatus
from typing import Any, ClassVar, get_type_hints

from pydantic import BaseModel, TypeAdapter

from .model import CanonError, DefinitionError, snake_case

__all__ = [
    "Conflict",
    "Error",
    "Failure",
    "Forbidden",
    "InvalidArgument",
    "NotFound",
    "Problem",
    "RateLimited",
    "Unauthenticated",
    "Unavailable",
]


@dataclass(frozen=True, slots=True)
class Problem:
    code: str
    title: str
    status: int
    data: Any = None


class Failure(CanonError):
    def __init__(self, problem: Problem) -> None:
        super().__init__(problem.title)
        self.problem = problem


class Error:
    default_status: ClassVar[int] = HTTPStatus.INTERNAL_SERVER_ERROR

    def __init__(
        self,
        *exceptions: type[Exception],
        code: str | None = None,
        title: str | None = None,
        status: int | None = None,
        data: type | Callable[..., Any] | None = None,
    ) -> None:
        _validate(exceptions, code)
        self.exceptions = exceptions
        self.code = code
        self.title = title
        self.status = status if status is not None else self.default_status
        self.data = data
        self.detail_type = _details(data)

    def render(self, exception: Exception) -> Problem:
        match = next(cls for cls in type(exception).__mro__ if cls in self.exceptions)
        description = self.describe(match)
        if self.data is None or self.detail_type is None:
            return description
        details = self.data
        if isinstance(details, type):
            values = {name: getattr(exception, name) for name in _fields(details)}
        else:
            values = details(exception)
        adapter = TypeAdapter[Any](self.detail_type)
        validated = adapter.validate_python(values, from_attributes=True)
        return Problem(
            description.code,
            description.title,
            self.status,
            adapter.dump_python(validated, mode="json", by_alias=True),
        )

    def describe(self, exception: type) -> Problem:
        name = snake_case(exception.__name__).removesuffix("_error")
        code = self.code if self.code is not None else name
        title = (
            self.title
            if self.title is not None
            else code.replace("_", " ").capitalize()
        )
        return Problem(code, title, self.status)


class InvalidArgument(Error):
    default_status = HTTPStatus.UNPROCESSABLE_ENTITY


class Unauthenticated(Error):
    default_status = HTTPStatus.UNAUTHORIZED


class Forbidden(Error):
    default_status = HTTPStatus.FORBIDDEN


class NotFound(Error):
    default_status = HTTPStatus.NOT_FOUND


class Conflict(Error):
    default_status = HTTPStatus.CONFLICT


class RateLimited(Error):
    default_status = HTTPStatus.TOO_MANY_REQUESTS


class Unavailable(Error):
    default_status = HTTPStatus.SERVICE_UNAVAILABLE


def _validate(exceptions: tuple[type, ...], code: str | None) -> None:
    if not exceptions or not all(issubclass(cls, Exception) for cls in exceptions):
        raise DefinitionError("Declare at least one exception type")
    if len(exceptions) > 1 and code is not None:
        raise DefinitionError("A custom error code needs one exception")


def _details(data: type | Callable[..., Any] | None) -> type | None:
    if data is None:
        return None
    details = data if isinstance(data, type) else get_type_hints(data).get("return")
    if not isinstance(details, type):
        raise DefinitionError("A converter needs a typed return value")
    _fields(details)
    return details


def _fields(details: type) -> Iterable[str]:
    if is_dataclass(details):
        return (field.name for field in fields(details))
    if issubclass(details, BaseModel):
        return details.model_fields
    raise DefinitionError("Error details must be a dataclass or a Pydantic model")
