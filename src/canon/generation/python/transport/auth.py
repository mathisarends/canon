import asyncio
from collections.abc import Awaitable, Callable
from typing import Protocol, runtime_checkable

__all__ = ["BearerAuth", "TokenProvider"]


type Token = str | Awaitable[str]


@runtime_checkable
class TokenProvider(Protocol):
    def token(self) -> Token: ...

    def refresh(self) -> str | Awaitable[str | None] | None: ...


class BearerAuth:
    def __init__(self, source: str | Callable[[], Token] | TokenProvider) -> None:
        self._source = source
        self._version = 0
        self._replacement: str | None = None
        self._renewal: asyncio.Task[None] | None = None

    async def current(self) -> tuple[str, int]:
        while True:
            renewal = self._renewal
            if renewal is not None:
                await asyncio.shield(renewal)
            version = self._version
            token = await self._token()
            if self._version == version and self._renewal in (None, renewal):
                return token, version

    async def renew(self, version: int) -> bool:
        if not isinstance(self._source, TokenProvider):
            return False
        if version != self._version:
            return True
        if self._renewal is None or self._renewal.done():
            task = asyncio.create_task(self._refresh(self._source))
            self._renewal = task
            task.add_done_callback(self._finish)
        await asyncio.shield(self._renewal)
        return True

    async def _token(self) -> str:
        if self._replacement is not None:
            return self._replacement
        source = self._source
        if isinstance(source, str):
            return source
        token = source.token() if isinstance(source, TokenProvider) else source()
        return token if isinstance(token, str) else await token

    async def _refresh(self, provider: TokenProvider) -> None:
        result = provider.refresh()
        self._replacement = await result if isinstance(result, Awaitable) else result
        self._version += 1

    def _finish(self, task: asyncio.Task[None]) -> None:
        if self._renewal is task:
            self._renewal = None
        if not task.cancelled():
            task.exception()
