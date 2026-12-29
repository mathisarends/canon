import asyncio
from collections.abc import AsyncIterator

import pytest
from fastapi.testclient import TestClient

from canon import Application, Channel, DefinitionError, Feature, gate, inject, public
from canon.integrations import webrtc, ws
from canon.integrations.fastapi import create_app
from canon.integrations.webrtc import Peer


class Ticket(Feature):
    @gate()
    def valid(self, connection: ws.Connection = inject()) -> bool:
        return connection.query.get("ticket") == "demo"


class Feed(Feature, requires=Ticket.valid):
    @ws.connect("/watch/{feed_id}")
    async def watch(self, feed_id: int, channel: Channel[int, str]) -> None:
        await channel.send(str(feed_id))


class Events(Feature, requires=public):
    @ws.stream()
    async def watch(self) -> AsyncIterator[str]:
        yield "start"
        await asyncio.Event().wait()

    @ws.method()
    def echo(self, value: str) -> str:
        return value


class Video(Feature, requires=public):
    @webrtc.connect("/ws", video=webrtc.Send())
    async def view(self) -> AsyncIterator[Peer]:
        raise AssertionError
        yield


class ChannelConflict(Feature, requires=public):
    @ws.connect("/watch/{value}")
    async def open(self, value: int, channel: Channel[str, str]) -> None:
        await channel.send(str(value))


def test_ticket_stays_out_of_channel_arguments() -> None:
    with TestClient(create_app(Application(Feed))) as client:
        with client.websocket_connect("/watch/17?ticket=demo") as accepted:
            assert accepted.receive_json() == "17"
        with client.websocket_connect("/watch/17?ticket=invalid") as denied:
            assert denied.receive_json()["error"]["status"] == 403


def test_stream_cancel_frees_id_on_same_connection() -> None:
    with (
        TestClient(create_app(Application(Events))) as client,
        client.websocket_connect("/ws") as socket,
    ):
        socket.send_json({"jsonrpc": "2.0", "method": "events.watch", "id": 1})
        assert socket.receive_json()["params"]["data"] == "start"
        socket.send_json({"jsonrpc": "2.0", "method": "$/cancel", "params": {"id": 1}})
        socket.send_json(
            {
                "jsonrpc": "2.0",
                "method": "events.echo",
                "id": 1,
                "params": {"value": "ok"},
            }
        )
        assert socket.receive_json()["result"] == "ok"


def test_webrtc_cannot_claim_shared_websocket_path() -> None:
    with pytest.raises(DefinitionError, match="Duplicate binding"):
        _ = Application(Video, Events).plan


def test_duplicate_channel_path_with_different_parameter_names() -> None:
    with pytest.raises(DefinitionError, match="Duplicate binding"):
        _ = Application(Feed, ChannelConflict).plan
