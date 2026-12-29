import asyncio
from collections.abc import Awaitable, Callable
from typing import Protocol, runtime_checkable

__all__ = ["BearerAuth", "TokenProvider"]


type Token = str | Awaitable[str]


@runtime_checkable
class TokenProvider(Protocol):
    def token(self) -> Token: ...

    def refresh(self) -> Token | Awaitable[None] | None: ...


class BearerAuth:
    def __init__(self, source: str | Callable[[], Token] | TokenProvider) -> None:
        self._source = source
        self._lock = asyncio.Lock()
        self._version = 0

    async def current(self) -> tuple[str, int]:
        async with self._lock:
            source = self._source
            if isinstance(source, str):
                return source, self._version
            token = source.token() if isinstance(source, TokenProvider) else source()
            if isinstance(token, str):
                return token, self._version
            value = await token
            return value, self._version

    async def renew(self, version: int) -> bool:
        if not isinstance(self._source, TokenProvider):
            return False
        async with self._lock:
            if version == self._version:
                result = self._source.refresh()
                if isinstance(result, Awaitable):
                    await result
                self._version += 1
        return True
