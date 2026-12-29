from dataclasses import dataclass
from typing import ClassVar
from uuid import uuid4

from starlette.websockets import WebSocket

from canon.declarations import Binding, Kind
from canon.integrations.paths import template
from canon.model import DefinitionError

__all__ = ["Connection", "connect", "method", "stream"]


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


def method(path: str = "/ws") -> Socket:
    return Socket("ws", Kind.METHOD, path)


def stream(path: str = "/ws") -> Socket:
    return Socket("ws", Kind.STREAM, path)


def connect(path: str) -> Socket:
    return Socket("ws", Kind.CHANNEL, path)
