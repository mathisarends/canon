from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from starlette.websockets import WebSocketDisconnect

from canon import (
    Application,
    BearerToken,
    Channel,
    Feature,
    authenticated,
    contract,
    gate,
    inject,
    public,
)
from canon.integrations import http, ws
from canon.integrations.fastapi import create_app
from canon.testing import instance


@dataclass(frozen=True, slots=True)
class User:
    name: str


@dataclass(frozen=True, slots=True)
class Audit:
    events: list[str]


class Auth(Feature):
    audit = inject(Audit)

    @authenticated()
    async def signed_in(self, token: BearerToken = inject()) -> User:
        self.audit.events.append("auth")
        return User(token.value)


class Access(Feature, requires=Auth.signed_in):
    @gate()
    async def allowed(self, id: int, audit: Audit = inject()) -> bool:
        audit.events.append(str(id))
        return id > 0


class Jobs(Feature):
    @http.get("/jobs/{id}")
    @ws.method()
    @contract(requires=Access.allowed)
    def get(self, id: int, user: User = inject()) -> str:
        return f"{user.name}:{id}"

    @ws.stream()
    @contract(requires=Access.allowed)
    async def progress(self, user: User = inject()) -> AsyncIterator[str]:
        yield user.name

    @ws.method()
    @contract(requires=Auth.signed_in)
    async def leave(self, connection: ws.Connection = inject()) -> None:
        await connection.revoke()


class Command(BaseModel):
    value: int


class Result(BaseModel):
    squared: int


class Terminal(Feature, requires=public):
    @ws.connect("/terminal/{offset}")
    async def connect(self, offset: int, channel: Channel[Command, Result]) -> None:
        async for message in channel:
            await channel.send(Result(squared=(message.value + offset) ** 2))


def test_independent_websocket_methods_and_streams() -> None:
    audit = Audit([])
    app = Application(Jobs, instance(Audit, audit))
    headers = {"Authorization": "Bearer alice"}
    with (
        TestClient(create_app(app)) as client,
        client.websocket_connect("/ws", headers=headers) as socket,
    ):
        socket.send_json(
            {"jsonrpc": "2.0", "id": 1, "method": "jobs.get", "params": {"id": 42}}
        )
        assert socket.receive_json() == {
            "jsonrpc": "2.0",
            "id": 1,
            "result": "alice:42",
        }
        socket.send_json(
            {"jsonrpc": "2.0", "id": 2, "method": "jobs.get", "params": {"id": 0}}
        )
        assert socket.receive_json()["error"]["data"]["status"] == 403
        socket.send_json(
            {"jsonrpc": "2.0", "id": 3, "method": "jobs.progress", "params": {"id": 7}}
        )
        assert socket.receive_json() == {
            "jsonrpc": "2.0",
            "method": "$/event",
            "params": {"id": 3, "event": "message", "data": "alice"},
        }
        assert socket.receive_json()["result"] is None
        assert audit.events == ["auth", "42", "0", "7"]


def test_rejected_frame_does_not_close_connection() -> None:
    app = Application(Jobs, instance(Audit, Audit([])))
    with (
        TestClient(create_app(app)) as client,
        client.websocket_connect("/ws") as socket,
    ):
        socket.send_text("{")
        assert socket.receive_json()["error"]["code"] == -32600
        socket.send_json({"jsonrpc": "2.0", "id": "a", "method": "jobs.missing"})
        assert socket.receive_json()["error"]["code"] == -32601
        socket.send_json(
            {"jsonrpc": "2.0", "id": "b", "method": "jobs.get", "params": {"wrong": 1}}
        )
        assert socket.receive_json()["error"]["data"]["status"] == 422
        socket.send_json(
            {"jsonrpc": "2.0", "id": "c", "method": "jobs.get", "params": {"id": 2}}
        )
        assert socket.receive_json()["error"]["data"]["status"] == 401


def test_connection_revocation() -> None:
    app = Application(Jobs, instance(Audit, Audit([])))
    headers = {"authorization": "Bearer alice"}
    with (
        TestClient(create_app(app)) as client,
        client.websocket_connect("/ws", headers=headers) as socket,
    ):
        socket.send_json({"jsonrpc": "2.0", "id": "c", "method": "jobs.leave"})
        with pytest.raises(WebSocketDisconnect) as failure:
            socket.receive_json()
        assert failure.value.code == 4401


def test_channel_has_typed_input_and_output() -> None:
    app = Application(Terminal)
    with (
        TestClient(create_app(app)) as client,
        client.websocket_connect("/terminal/2") as socket,
    ):
        socket.send_json({"value": 3})
        assert socket.receive_json() == {"squared": 25}
        socket.send_json({"value": "invalid"})
        assert socket.receive_json()["error"]["code"] == "invalid_argument"
        with pytest.raises(WebSocketDisconnect) as failure:
            socket.receive_json()
        assert failure.value.code == 4422
