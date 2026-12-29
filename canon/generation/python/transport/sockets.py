import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator, Mapping
from contextlib import aclosing, asynccontextmanager
from typing import Any, cast
from urllib.parse import urlencode

from pydantic import JsonValue, TypeAdapter
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed
from websockets.typing import Subprotocol

from .data import (
    DecodeError,
    Fields,
    InterruptedStreamError,
    Params,
    RequestOptions,
    fields,
)
from .http import Transport
from .session import Session

__all__ = ["Channel", "SignalingPeer", "Sockets"]


class Channel[Input, Output]:
    def __init__(
        self,
        socket: ClientConnection,
        decoder: TypeAdapter[Output],
        error: DecodeError,
        *,
        encoder: TypeAdapter[Input],
    ) -> None:
        self._socket = socket
        self._decoder = decoder
        self._encoder = encoder
        self._error = error

    async def send(self, value: Input) -> None:
        message = self._encoder.dump_json(
            value, by_alias=True, exclude_unset=True
        ).decode()
        await self._socket.send(message)

    async def __aiter__(self) -> AsyncIterator[Output]:
        async for message in self._socket:
            data: Any = json.loads(message)
            if isinstance(data, dict) and "error" in data:
                problem = cast(dict[str, Any], data)
                raise self._error(problem["error"])
            yield self._decoder.validate_python(data)


class SignalingPeer:
    def __init__(self, socket: ClientConnection, session: dict[str, JsonValue]) -> None:
        self._socket = socket
        self.session = session

    async def set_remote_description(self, description: Mapping[str, str]) -> None:
        await self._socket.send(json.dumps(dict(description)))

    async def add_ice_candidate(
        self, candidate: Mapping[str, JsonValue] | None
    ) -> None:
        packet = (
            {"type": "ice_complete"}
            if candidate is None
            else {"type": "candidate", **candidate}
        )
        await self._socket.send(json.dumps(packet))

    async def events(self) -> AsyncIterator[dict[str, JsonValue]]:
        adapter = TypeAdapter(dict[str, JsonValue])
        async for message in self._socket:
            yield adapter.validate_json(message)


class Sockets:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    @asynccontextmanager
    async def connect(
        self, path: str, params: Params, *, options: RequestOptions
    ) -> AsyncGenerator[Session, None]:
        async with self._connect(path, params, options, persistent=True) as socket:
            session = Session(socket, self._transport.error)
            async with aclosing(session):
                yield session

    async def request(
        self, path: str, method: str, values: Fields, *, options: RequestOptions
    ) -> Any:
        session = self._exchange(path, method, values, options=options, stream=False)
        async with aclosing(session):
            async for item in session:
                return item
        raise InterruptedStreamError("No result in WebSocket response")

    async def stream(
        self, path: str, method: str, values: Fields, *, options: RequestOptions
    ) -> AsyncIterator[Any]:
        session = self._exchange(path, method, values, options=options, stream=True)
        async with aclosing(session):
            async for item in session:
                yield item

    @asynccontextmanager
    async def channel[Input, Output](
        self,
        path: str,
        params: Params,
        decoder: TypeAdapter[Output],
        *,
        options: RequestOptions,
        incoming: TypeAdapter[Input],
    ) -> AsyncGenerator[Channel[Input, Output], None]:
        async with self._connect(path, params, options) as socket:
            yield Channel[Input, Output](
                socket, decoder, self._transport.error, encoder=incoming
            )

    @asynccontextmanager
    async def peer(
        self, path: str, params: Params, *, options: RequestOptions
    ) -> AsyncGenerator[SignalingPeer, None]:
        async with self._connect(path, params, options, peer=True) as socket:
            hello = await socket.recv()
            packet: dict[str, Any] = json.loads(hello)
            if "error" in packet:
                raise self._transport.error(packet["error"])
            if packet.get("type") != "session":
                raise InterruptedStreamError("Missing WebRTC session")
            yield SignalingPeer(socket, packet)

    async def _exchange(
        self,
        path: str,
        method: str,
        values: Fields,
        *,
        options: RequestOptions,
        stream: bool,
    ) -> AsyncGenerator[Any, None]:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": fields(values),
        }
        params = Params()
        try:
            async with self._connect(path, params, options) as socket:
                await socket.send(json.dumps(payload))
                async for message in socket:
                    frame: dict[str, Any] = json.loads(message)
                    if "error" in frame:
                        error = frame["error"]
                        raise self._transport.error(error.get("data", error))
                    if frame.get("method") == "$/event":
                        yield frame["params"]["data"]
                    elif "result" in frame:
                        if not stream:
                            yield frame["result"]
                        return
        except ConnectionClosed as error:
            raise InterruptedStreamError("WebSocket disconnected") from error
        raise InterruptedStreamError("WebSocket closed before result")

    @asynccontextmanager
    async def _connect(
        self,
        path: str,
        params: Params,
        options: RequestOptions,
        *,
        peer: bool = False,
        persistent: bool = False,
    ) -> AsyncGenerator[ClientConnection, None]:
        url = self._transport.base_url.replace("https://", "wss://", 1).replace(
            "http://", "ws://", 1
        )
        url += params.format(path)
        query = urlencode(fields(params.query), doseq=True)
        if query:
            url += "?" + query
        headers = dict(options.headers)
        auth = self._transport.auth
        if auth is not None:
            token, _ = await auth.current()
            headers["Authorization"] = f"Bearer {token}"
        timeout = (
            options.timeout.total_seconds() if options.timeout is not None else None
        )
        protocols = [Subprotocol("canon.webrtc.v1")] if peer else None
        async with (
            asyncio.timeout(None if persistent else timeout),
            connect(
                url,
                additional_headers=headers,
                subprotocols=protocols,
                open_timeout=timeout if persistent and timeout is not None else 10,
            ) as socket,
        ):
            yield socket
