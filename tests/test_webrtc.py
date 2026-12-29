import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from canon import Application, DefinitionError, Feature, contract, gate, inject, public
from canon.integrations import webrtc
from canon.integrations.fastapi import create_app
from canon.integrations.webrtc import (
    Answer,
    ConnectionState,
    IceCandidate,
    IceServer,
    InvalidOffer,
    Offer,
    Peer,
    PeerEvent,
    Send,
    WebRTC,
)
from canon.testing import instance


@dataclass(frozen=True, slots=True)
class Session:
    id: int


class Media:
    def __init__(self) -> None:
        self.signals = asyncio.Queue[PeerEvent]()
        self.events_seen: list[str] = []

    async def set_remote_description(self, description: Offer | Answer) -> None:
        self.events_seen.append(description.sdp)
        if description.sdp == "bad":
            raise InvalidOffer
        await self.signals.put(Answer(sdp="ready"))
        await self.signals.put(ConnectionState.CONNECTED)

    async def add_ice_candidate(self, candidate: IceCandidate | None) -> None:
        if candidate is None:
            await self.signals.put(ConnectionState.CLOSED)
        else:
            self.events_seen.append(candidate.candidate)

    async def events(self) -> AsyncIterator[PeerEvent]:
        while True:
            yield await self.signals.get()


class Access(Feature):
    @gate()
    async def live(self, session_id: int) -> Session:
        return Session(session_id)


class Video(Feature):
    media = inject(Media)

    @webrtc.connect("/sessions/{session_id}/video", video=Send())
    @contract(requires=Access.live)
    async def watch(self) -> AsyncIterator[Peer]:
        try:
            yield self.media
        finally:
            self.media.events_seen.append("release")


async def ice(session: Session = inject()) -> list[IceServer]:
    return [
        IceServer(
            urls="turn:server.example", username=str(session.id), credential="temporary"
        )
    ]


class Preview(Feature, requires=public):
    @webrtc.connect("/preview", video=Send())
    async def watch(self) -> AsyncIterator[Peer]:
        yield Media()


@dataclass(frozen=True, slots=True)
class Settings:
    timeout: timedelta
    servers: tuple[IceServer, ...] = ()


def test_ice_factory_requires_authorized_resources_on_every_peer() -> None:
    app = Application(Video, Preview, instance(Media, Media()), WebRTC(ice_servers=ice))
    with pytest.raises(DefinitionError, match=r"Unavailable.*preview.watch.*Session"):
        _ = app.plan


def test_ice_servers_and_timeout_injected_per_application() -> None:
    settings = inject(Settings)
    config = WebRTC(connection_timeout=settings.timeout, ice_servers=settings.servers)
    server = IceServer(urls="stun:server.example")
    values = Settings(timedelta(seconds=1), (server,))
    app = Application(config, Preview, instance(Settings, values))
    with (
        TestClient(create_app(app)) as client,
        client.websocket_connect("/preview") as socket,
    ):
        assert socket.receive_json()["iceServers"] == [{"urls": "stun:server.example"}]
    invalid = app.override(instance(Settings, Settings(timedelta(0))))
    with (
        pytest.raises(DefinitionError, match="positive connection timeout"),
        TestClient(create_app(invalid)),
    ):
        pytest.fail("The invalid timeout must fail during startup")


def test_exchange_and_cleanup() -> None:
    media = Media()
    app = Application(Video, instance(Media, media), WebRTC(ice_servers=ice))
    with (
        TestClient(create_app(app)) as client,
        client.websocket_connect(
            "/sessions/12/video", subprotocols=["canon.webrtc.v1"]
        ) as socket,
    ):
        assert socket.accepted_subprotocol == "canon.webrtc.v1"
        hello = socket.receive_json()
        assert hello["offerer"] == "browser"
        assert hello["video"] == "sendonly"
        assert hello["iceServers"][0]["username"] == "12"
        socket.send_json({"type": "offer", "sdp": "start"})
        assert socket.receive_json() == {"type": "answer", "sdp": "ready"}
        assert socket.receive_json() == {"type": "state", "state": "connected"}
        socket.send_json({"type": "candidate", "candidate": "ice", "sdpMLineIndex": 0})
        socket.send_json({"type": "ice_complete"})
        assert socket.receive_json() == {"type": "state", "state": "closed"}
        with pytest.raises(WebSocketDisconnect) as failure:
            socket.receive_json()
        assert failure.value.code == 1000
    assert media.events_seen == ["start", "ice", "release"]


@pytest.mark.parametrize(
    ("frame", "reason"),
    [
        ({"type": "offer", "sdp": "bad"}, "invalid_offer"),
        ({"type": "answer", "sdp": "bad"}, "invalid_offer"),
        ({"type": "ice_complete"}, "invalid_candidate"),
    ],
)
def test_bad_negotiation_closes_peer(frame: dict[str, str], reason: str) -> None:
    media = Media()
    app = Application(Video, instance(Media, media))
    with (
        TestClient(create_app(app)) as client,
        client.websocket_connect("/sessions/22/video") as socket,
    ):
        assert socket.receive_json()["iceServers"] == []
        socket.send_json(frame)
        with pytest.raises(WebSocketDisconnect) as failure:
            socket.receive_json()
        assert failure.value.code == 1002
        assert failure.value.reason == reason
    assert media.events_seen[-1] == "release"
