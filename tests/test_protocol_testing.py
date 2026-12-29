import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import closing
from typing import assert_type

import pytest
from fastapi.testclient import TestClient
from websockets.asyncio.client import connect
from websockets.typing import Subprotocol

from canon import Application, Feature, authenticated, contract, gate, inject, public
from canon.errors import Failure, NotFound
from canon.integrations import webrtc, ws
from canon.integrations.fastapi import create_app
from canon.integrations.webrtc import Answer, ConnectionState, IceComplete, Offer, Peer
from canon.integrations.webrtc.testing import MemoryPeer
from canon.integrations.ws.testing import WebSocketClient
from canon.testing import instance
from tests.fixtures.live import serve


class UnknownJob(Exception):
    pass


class Live(Feature, requires=public):
    @ws.method()
    @contract(raises=[NotFound(UnknownJob)])
    async def get(self, job_id: int) -> str:
        if job_id < 0:
            raise UnknownJob
        return str(job_id)

    @ws.method()
    def count(self) -> int:
        return 2

    @ws.stream()
    async def changes(self) -> AsyncIterator[int]:
        yield 1
        await asyncio.Event().wait()


class Video(Feature, requires=public):
    peer = inject(MemoryPeer)
    released = inject(asyncio.Event)

    @webrtc.connect("/view", video=webrtc.Send())
    async def watch(self) -> AsyncIterator[Peer]:
        try:
            yield self.peer
        finally:
            await asyncio.sleep(0)
            self.released.set()


class Directory(Feature):
    @gate()
    def tenant(self, tenant_id: int) -> str:
        return str(tenant_id)


class Identity(Feature, requires=Directory.tenant):
    @authenticated()
    def user(self, tenant: str = inject()) -> int:
        return int(tenant)


class Accounts(Feature, requires=Identity.user):
    @ws.method()
    def current(self, user: int = inject()) -> int:
        return user


def test_tenant_dependent_identity_is_not_cached_on_socket() -> None:
    app = Application(Accounts)
    with (
        TestClient(create_app(app)) as client,
        client.websocket_connect("/ws") as socket,
    ):
        client_ws = WebSocketClient(app, socket)
        assert client_ws.call(Accounts.current, tenant_id=1) == 1
        assert client_ws.call(Accounts.current, tenant_id=2) == 2


def test_sequential_rpc_helper_uses_method_references() -> None:
    app = Application(Live)
    with (
        TestClient(create_app(app)) as client,
        client.websocket_connect("/ws") as socket,
    ):
        client_ws = WebSocketClient(app, socket)
        assert assert_type(client_ws.call(Live.get, job_id=3), str) == "3"
        assert assert_type(client_ws.call(Live.count), int) == 2
        with closing(client_ws.stream(Live.changes)) as events:
            assert assert_type(next(events), int) == 1
        with pytest.raises(Failure) as failure:
            client_ws.call(Live.get, job_id=-1)
        assert failure.value.problem.code == "unknown_job"


async def test_memory_peer_with_live_signaling() -> None:
    peer = MemoryPeer()
    released = asyncio.Event()
    app = Application(
        Video, instance(MemoryPeer, peer), instance(asyncio.Event, released)
    )
    async with serve(app) as base_url:
        url = base_url.replace("http://", "ws://") + "/view?ticket=demo"
        async with (
            asyncio.timeout(10),
            connect(url, subprotocols=[Subprotocol("canon.webrtc.v1")]) as socket,
        ):
            assert json.loads(await socket.recv())["type"] == "session"
            await socket.send(json.dumps({"type": "offer", "sdp": "client"}))
            assert await peer.received.get() == Offer(sdp="client")
            await peer.outgoing.put(Answer(sdp="server"))
            assert json.loads(await socket.recv())["sdp"] == "server"
            await socket.send(json.dumps({"type": "ice_complete"}))
            assert isinstance(await peer.received.get(), IceComplete)
            await peer.outgoing.put(ConnectionState.CLOSED)
            assert json.loads(await socket.recv())["state"] == "closed"
            await released.wait()


async def test_disconnect_while_waiting_for_offer_releases_peer() -> None:
    released = asyncio.Event()
    app = Application(
        Video, instance(MemoryPeer, MemoryPeer()), instance(asyncio.Event, released)
    )
    async with serve(app) as base_url, asyncio.timeout(10):
        async with connect(base_url.replace("http://", "ws://") + "/view") as socket:
            assert json.loads(await socket.recv())["type"] == "session"
        await released.wait()
