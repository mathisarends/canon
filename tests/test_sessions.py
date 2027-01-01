import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import pytest
from dishka import Provider, Scope
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse

from canon import Application, DefinitionError, Feature, contract, gate, inject, public
from canon.contracts import Manifest, export, project
from canon.integrations import ws
from canon.integrations.fastapi import create_app
from canon.integrations.ws.testing import WebSocketClient
from canon.testing import instance
from tests.fixtures.sdk import app


@dataclass(frozen=True, slots=True)
class Log:
    entries: list[str] = field(default_factory=list[str])


@dataclass(frozen=True, slots=True)
class Room:
    number: int


@dataclass(frozen=True, slots=True)
class Feed:
    room: Room


class Resources(Provider):
    def __init__(self) -> None:
        super().__init__(scope=Scope.SESSION)
        self.provide(self.subscribe)

    async def subscribe(self, room: Room, log: Log) -> AsyncIterator[Feed]:
        log.entries.append("open")
        try:
            yield Feed(room)
        finally:
            log.entries.append("closed")


class Access(Feature):
    log = inject(Log)

    @gate()
    def enter(self, number: int) -> Room:
        self.log.entries.append(f"enter {number}")
        return Room(number)

    @gate(requires=enter)
    def read(self, room: Room = inject()) -> bool:
        self.log.entries.append(f"read {room.number}")
        return room.number > 0


rooms = ws.Session("/rooms/{number}", requires=Access.enter)


class Rooms(Feature):
    feed = inject(Feed)

    @rooms.method()
    @contract(requires=Access.read)
    def current(self) -> int:
        return self.feed.room.number

    @rooms.stream()
    async def updates(self) -> AsyncIterator[int]:
        yield self.feed.room.number


class Lookup:
    def __init__(self, room: Room) -> None:
        self.room = room


class Ordinary(Feature, requires=Access.enter):
    @ws.method()
    def read(self, service: Lookup = inject()) -> int:
        return service.room.number


def test_gate_values_keep_their_own_lifetime_across_transports() -> None:
    service = Application(Rooms, Ordinary, Resources(), instance(Log, Log()))
    with (
        TestClient(create_app(service)) as client,
        client.websocket_connect("/ws") as socket,
    ):
        calls = WebSocketClient(service, socket)
        assert calls.call(Ordinary.read, number=7) == 7
        assert calls.call(Ordinary.read, number=8) == 8


class CapturesGateValue(Feature, requires=Access.enter):
    @ws.method()
    def unsafe(self, feed: Feed = inject()) -> int:
        return feed.room.number


def test_session_service_cannot_capture_a_per_call_gate_value() -> None:
    with pytest.raises(DefinitionError, match="Unavailable on this access path"):
        _ = Application(
            Rooms, CapturesGateValue, Resources(), instance(Log, Log())
        ).plan


def test_handshake_and_session_lifetimes() -> None:
    log = Log()
    service = Application(Rooms, Resources(), instance(Log, log))
    with TestClient(create_app(service)) as client:
        with client.websocket_connect("/rooms/4") as socket:
            assert log.entries == ["enter 4"]
            session = WebSocketClient(service, socket)
            assert session.call(Rooms.current) == 4
            assert list(session.stream(Rooms.updates)) == [4]
            assert session.call(Rooms.current) == 4
            assert log.entries == ["enter 4", "read 4", "open", "read 4"]
        assert log.entries[-1] == "closed"
        assert log.entries.count("closed") == 1


@pytest.mark.parametrize(("path", "status"), [("invalid", 422), ("0", 404)])
def test_session_rejects_bad_handshakes(path: str, status: int) -> None:
    with TestClient(create_app(app)) as client:
        with (
            pytest.raises(WebSocketDenialResponse) as rejected,
            client.websocket_connect(f"/browser/{path}"),
        ):
            pytest.fail("Unauthorized WebSocket accepted")
        assert rejected.value.status_code == status


def test_session_path_cannot_be_replaced_by_a_message() -> None:
    with (
        TestClient(create_app(app)) as client,
        client.websocket_connect("/browser/7") as socket,
    ):
        request = {"jsonrpc": "2.0", "id": 1, "method": "browser.keyboard.target"}
        socket.send_json({**request, "params": {"browser_id": 8}})
        assert socket.receive_json()["error"]["data"]["status"] == 422
        socket.send_json(request)
        assert socket.receive_json()["result"] == 7


def test_session_contract_separates_path_and_message_parameters() -> None:
    manifest = export(app)
    operations = {item.name: item for item in manifest.methods}
    action = operations["browser.keyboard.target"]
    assert action.protected
    assert action.bindings[0].session == "browser"
    document = json.loads(project(manifest, "openrpc"))
    methods = {item["name"]: item for item in document["methods"]}
    identify = methods["browser.identify"]
    assert identify["x-canon-session"] == "browser"
    assert identify["x-canon-path"] == "/browser/{browser_id}"
    assert identify["x-canon-path-params"]["browser_id"]["type"] == "integer"
    assert [item["name"] for item in identify["params"]] == ["seq"]


def test_session_rejects_mixed_access_on_same_path() -> None:
    other = ws.Session("/rooms/{number}", requires=public)

    class Unprotected(Feature, name="rooms"):
        @other.method()
        def unsafe(self, number: int) -> int:
            return number

    with pytest.raises(DefinitionError, match="Conflicting WebSocket session"):
        _ = Application(Rooms, Unprotected).plan


def test_openrpc_projects_handshakes_and_stream_frames_from_saved_manifest() -> None:
    manifest = export(app)
    original = manifest.render()
    document = json.loads(project(Manifest.model_validate_json(original), "openrpc"))
    assert project(manifest, "openrpc") == project(
        Manifest.model_validate_json(original), "openrpc"
    )
    assert manifest.render() == original
    servers = {item["url"]: item for item in document["servers"]}
    assert set(servers) == {"{baseUrl}/browser/{browser_id}", "{baseUrl}/ws"}
    browser = servers["{baseUrl}/browser/{browser_id}"]
    assert [error["code"] for error in browser["x-canon-handshake-errors"]] == [
        "unknown_target"
    ]
    methods = {item["name"]: item for item in document["methods"]}
    assert "project_limit_reached" in methods["browser.fail"]["x-canon-errors"]
    assert methods["browser.events"]["servers"] == [browser]
    assert methods["browser.events"]["result"]["schema"] == {"type": "null"}
    assert methods["browser.events"]["x-canon-event"] == {"type": "integer"}
    assert "x-canon-event" not in methods["browser.identify"]
    plain = methods["workspace.projects.messages"]
    assert plain["servers"] == [servers["{baseUrl}/ws"]]
    assert plain["x-canon-event"] == {"type": "string"}
    protocol = document["x-canon-streams"]
    assert protocol["open"] == "$/open"
    assert protocol["openMethods"] == ["browser.events"]
    assert protocol["event"] == "$/event"
    assert protocol["cancel"] == "$/cancel"
    assert set(protocol["methods"]) == {
        "browser.events",
        "workspace.projects.messages",
        "workspace.projects.events",
    }


def test_handshake_cannot_use_message_fields() -> None:
    missing = ws.Session("/rooms", requires=Access.enter)

    class Invalid(Feature):
        @missing.method()
        def unsafe(self) -> int:
            return 0

    with pytest.raises(DefinitionError, match="Missing session path parameter"):
        _ = Application(Invalid).plan
