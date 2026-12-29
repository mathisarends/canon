from dataclasses import dataclass, field
from typing import ClassVar
from uuid import uuid4

from starlette.websockets import WebSocket

from canon.access import Access
from canon.declarations import Binding, Kind, SessionBinding
from canon.integrations.paths import normalized, template
from canon.model import DefinitionError

__all__ = ["Connection", "Session", "connect", "method", "stream"]


class Connection:
    def __init__(self, socket: WebSocket) -> None:
        self.id = uuid4().hex
        self.headers = socket.headers
        self.cookies = socket.cookies
        self.query = socket.query_params
        self._socket = socket
        self.revoked = False

    async def revoke(self) -> None:
        if not self.revoked:
            self.revoked = True
            await self._socket.close(4401, "credentials_revoked")


@dataclass(frozen=True, slots=True)
class Socket(Binding):
    path: str
    context: ClassVar[tuple[type, ...]] = (Connection,)

    def route(self, name: str, inputs: tuple[str, ...]) -> str:
        normalized = template(self.path, inputs, name)
        if self.kind == Kind.CHANNEL:
            return f"ws {normalized}"
        if "{" in self.path:
            raise DefinitionError("WebSocket method inputs belong to the message")
        return f"ws {self.path} {name}"

    def group(self) -> str | None:
        return None if self.kind == Kind.CHANNEL else f"ws {self.path}"


@dataclass(frozen=True, slots=True)
class Session:
    path: str
    requires: Access | None = field(default=None, kw_only=True)

    def method(self) -> SessionBinding:
        return SessionOperation("ws", Kind.METHOD, self.path, self.requires)

    def stream(self) -> SessionBinding:
        return SessionOperation("ws", Kind.STREAM, self.path, self.requires)


@dataclass(frozen=True, slots=True)
class SessionOperation(SessionBinding):
    context: ClassVar[tuple[type, ...]] = (Connection,)

    def route(self, name: str, inputs: tuple[str, ...]) -> str:
        return f"ws {template(self.path, inputs, name)} {name}"

    def group(self) -> str:
        return f"ws {normalized(self.path)}"


def method(path: str = "/ws") -> Socket:
    return Socket("ws", Kind.METHOD, path)


def stream(path: str = "/ws") -> Socket:
    return Socket("ws", Kind.STREAM, path)


def connect(path: str) -> Socket:
    return Socket("ws", Kind.CHANNEL, path)
