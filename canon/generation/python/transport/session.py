import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager, suppress
from itertools import count
from typing import Any

from pydantic import TypeAdapter
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed

from .data import (
    DecodeError,
    Fields,
    InterruptedStreamError,
    RequestOptions,
    Values,
    fields,
)


class _Pending:
    def __init__(self, options: RequestOptions) -> None:
        self._queue = asyncio.Queue[Values | Exception](128)
        self.deadline = (
            None
            if options.timeout is None
            else asyncio.get_running_loop().time() + options.timeout.total_seconds()
        )

    def fail(self, error: Exception) -> None:
        while not self._queue.empty():
            self._queue.get_nowait()
        self.deliver(error)

    def deliver(self, item: Values | Exception) -> None:
        self._queue.put_nowait(item)

    async def receive(self) -> Values:
        async with asyncio.timeout_at(self.deadline):
            item = await self._queue.get()
        if isinstance(item, Exception):
            raise item
        return item


class Session:
    def __init__(self, socket: ClientConnection, error: DecodeError) -> None:
        self._socket = socket
        self._error = error
        self._ids = count(1)
        self._pending: dict[int, _Pending] = {}
        self._closed = False
        self._reader = asyncio.create_task(self._read())

    async def request(
        self, method: str, values: Fields, *, options: RequestOptions
    ) -> Any:
        async with self._operation(method, values, options) as operation:
            response = await operation.receive()
            return response["result"]

    @asynccontextmanager
    async def stream[T](
        self,
        method: str,
        values: Fields,
        decoder: TypeAdapter[T],
        *,
        options: RequestOptions,
    ) -> AsyncGenerator[AsyncIterator[T], None]:
        async with self._operation(method, values, options) as operation:
            opened = await operation.receive()
            if opened.get("method") != "$/open":
                raise InterruptedStreamError("Missing WebSocket stream confirmation")
            events = _events(operation, decoder)
            try:
                yield events
            finally:
                await events.aclose()

    async def aclose(self) -> None:
        self._finish()
        await self._socket.close()
        await self._reader

    @asynccontextmanager
    async def _operation(
        self, method: str, values: Fields, options: RequestOptions
    ) -> AsyncGenerator[_Pending, None]:
        if self._closed:
            raise InterruptedStreamError("WebSocket session is closed")
        request_id = next(self._ids)
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": fields(values),
            }
        )
        operation = _Pending(options)
        self._pending[request_id] = operation
        try:
            try:
                async with asyncio.timeout_at(operation.deadline):
                    await self._socket.send(payload)
            except ConnectionClosed as error:
                raise InterruptedStreamError("WebSocket disconnected") from error
            yield operation
        finally:
            if self._pending.pop(request_id, None) is not None:
                await self._cancel(request_id)

    async def _read(self) -> None:
        try:
            async for message in self._socket:
                packet: Values = json.loads(message)
                await self._dispatch(packet)
        except (ConnectionClosed, ValueError, TypeError, KeyError, AttributeError):
            pass
        finally:
            self._finish()
            await self._socket.close()

    async def _dispatch(self, packet: Values) -> None:
        request_id = packet["params"]["id"] if "method" in packet else packet["id"]
        operation = self._pending.get(request_id)
        if operation is None:
            return
        try:
            if "error" in packet:
                error = packet["error"]
                operation.deliver(self._error(error.get("data", error)))
            else:
                operation.deliver(packet)
        except asyncio.QueueFull:
            operation.fail(InterruptedStreamError("WebSocket stream queue full"))
            del self._pending[request_id]
            await self._cancel(request_id)
            return
        if "result" in packet or "error" in packet:
            del self._pending[request_id]

    async def _cancel(self, request_id: int) -> None:
        with suppress(ConnectionClosed):
            await self._socket.send(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "method": "$/cancel",
                        "params": {"id": request_id},
                    }
                )
            )

    def _finish(self) -> None:
        self._closed = True
        for operation in self._pending.values():
            operation.fail(InterruptedStreamError("WebSocket session closed"))
        self._pending.clear()


async def _events[T](
    operation: _Pending, decoder: TypeAdapter[T]
) -> AsyncGenerator[T, None]:
    while True:
        packet = await operation.receive()
        if "result" in packet:
            return
        yield decoder.validate_python(packet["params"]["data"])
