import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, fields, is_dataclass
from typing import Any, cast

from pydantic import BaseModel, SecretBytes, SecretStr

_MASK = "[REDACTED]"
_SENSITIVE = re.compile(
    r"(?i)(?:^|[-_])(?:authorization|token|key|password|secret|cookie|credentials?|signature)$"
)
_INLINE = re.compile(
    r"(?i)\b(bearer\s+|(?:password|token|secret|signature|api_key)=)[^\s&]+"
)
_MAX_DEPTH = 10

type Secret = SecretStr | SecretBytes


@dataclass(frozen=True, slots=True)
class Redaction:
    secret_source: Callable[[], Iterable[Secret]] | None = None
    patterns: Sequence[re.Pattern[str]] = ()


class Mask:
    def __init__(self, config: Redaction) -> None:
        self._config = config
        self._values: set[str] = set()

    def refresh(self) -> None:
        source = self._config.secret_source
        if source is not None:
            for item in source():
                self.register(item)

    def register(self, value: object, depth: int = 0) -> None:
        if depth >= _MAX_DEPTH:
            return
        match value:
            case SecretStr() | SecretBytes():
                self._add(value)
            case BaseModel():
                self.register(vars(value), depth + 1)
            case Mapping():
                entries = cast(Mapping[Any, object], value)
                for child in entries.values():
                    self.register(child, depth + 1)
            case list() | tuple() | set() | frozenset():
                for child in cast(Iterable[object], value):
                    self.register(child, depth + 1)
            case _ if is_dataclass(value) and not isinstance(value, type):
                for field in fields(value):
                    self.register(getattr(value, field.name), depth + 1)

            case _:
                pass

    def clean(self, value: object, depth: int = 0) -> object:
        if depth >= _MAX_DEPTH:
            return _MASK
        match value:
            case SecretStr() | SecretBytes():
                return _MASK
            case Mapping():
                entries = cast(Mapping[object, object], value)
                return {
                    self._text(str(k)): self._item(str(k), v, depth)
                    for k, v in entries.items()
                }
            case list() | tuple():
                return [
                    self.clean(child, depth + 1)
                    for child in cast(Iterable[object], value)
                ]
            case None | bool() | int() | float():
                return value
            case _:
                return self._text(str(value))

    def _add(self, value: Secret) -> None:
        secret = _plaintext(value)
        if secret:
            self._values.add(secret)

    def _item(self, key: str, value: object, depth: int) -> object:
        if _SENSITIVE.search(key):
            return _MASK
        return self.clean(value, depth + 1)

    def _text(self, value: str) -> str:
        for secret in sorted(self._values, key=len, reverse=True):
            value = value.replace(secret, _MASK)
        for pattern in self._config.patterns:
            value = pattern.sub(_MASK, value)
        return _INLINE.sub(r"\1" + _MASK, value)


def _plaintext(secret: Secret) -> str:
    value = secret.get_secret_value()
    return value if isinstance(value, str) else value.decode("utf-8", errors="replace")
