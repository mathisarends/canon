from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from pydantic import SecretBytes, SecretStr

from canon.observation import resolved

__all__ = ["log_context", "register_secrets"]


_fields: ContextVar[tuple[tuple[str, Any], ...]] = ContextVar(
    "canon_log_fields", default=()
)


@contextmanager
def log_context(**fields: object) -> Generator[None, None, None]:
    token = _fields.set((*_fields.get(), *fields.items()))
    try:
        yield
    finally:
        _fields.reset(token)


def context_fields() -> tuple[tuple[str, Any], ...]:
    return _fields.get()


def register_secrets(*values: SecretStr | SecretBytes) -> None:
    for secret in values:
        resolved(secret)
