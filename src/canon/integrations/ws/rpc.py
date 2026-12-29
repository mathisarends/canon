import asyncio
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from functools import partial
from typing import Literal

from dishka import AsyncContainer, Scope
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError
from starlette.websockets import WebSocket, WebSocketDisconnect

from canon.application import Runtime
from canon.channels import event_name
from canon.declarations import Kind
from canon.errors import Failure, Problem
from canon.execution import Call
from canon.execution.access import Identities
from canon.execution.codec import Codec
from canon.execution.wire import credentials, internal_error
from canon.logging import log_context
from canon.methods import Method

from . import Connection


class _Request(BaseModel):
    model_config = ConfigDict(strict=True)
    jsonrpc: Literal["2.0"]
    id: str | int | None = None
    method: str
    params: dict[str, JsonValue] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Route:
    method: Method
    codec: Codec


class RPC:
    def __init__(self, socket: WebSocket, routes: Mapping[str, Route]) -> None:
        self._socket = socket
        self._connection = Connection(socket)
        self._routes = routes
        self._runtime: Runtime = socket.app.state.canon
        self._active: dict[int | str, asyncio.Task[None]] = {}
        self._identities = Identities()
        self._writer = asyncio.Lock()

    async def serve(self) -> None:
        await self._socket.accept()
        session = self._runtime.container(
            scope=Scope.SESSION, lock_factory=asyncio.Lock
        )
        with log_context(connection_id=self._connection.id):
            async with session, asyncio.TaskGroup() as group:
                try:
                    async for message in self._socket.iter_text():
                        await self._receive(message, session, group)
                        if self._connection.revoked:
                            break
                finally:
                    for task in self._active.values():
                        task.cancel()

    async def _receive(
        self, raw: str, session: AsyncContainer, group: asyncio.TaskGroup
    ) -> None:
        try:
            request = _Request.model_validate_json(raw)
        except ValidationError:
            await self._error(None, -32600, "Invalid Request")
            return
        if request.method == "$/cancel":
            active_id = request.params.get("id")
            if not isinstance(active_id, (str, int)) or isinstance(active_id, bool):
                await self._error(request.id, -32602, "Invalid cancellation")
                return
            task = self._active.pop(active_id, None)
            if task is not None:
                task.cancel()
            return
        if request.id is None or self._busy(request.id):
            await self._error(request.id, -32600, "Invalid Request")
            return
        route = self._routes.get(request.method)
        if route is None:
            await self._error(request.id, -32601, "Method not found")
            return
        task = group.create_task(self._respond(request, session, route))
        self._active[request.id] = task
        task.add_done_callback(partial(self._finished, request.id))

    def _busy(self, request_id: int | str) -> bool:
        task = self._active.get(request_id)
        return task is not None and not task.done()

    def _finished(self, request_id: int | str, task: asyncio.Task[None]) -> None:
        if self._active.get(request_id) is task:
            del self._active[request_id]

    async def _respond(
        self, request: _Request, session: AsyncContainer, route: Route
    ) -> None:
        assert request.id is not None
        try:
            with log_context(request_id=request.id):
                await self._invoke(request, session, route)
        except Failure as error:
            await self._error(
                request.id, -32000, error.problem.title, problem=error.problem
            )
        except WebSocketDisconnect:
            return
        except Exception:  # noqa: BLE001 -- Send a sanitized JSON-RPC error to this caller only.
            await self._error(
                request.id, -32603, "Internal error", problem=internal_error()
            )

    async def _invoke(
        self, request: _Request, session: AsyncContainer, route: Route
    ) -> None:
        connection = self._connection
        context: dict[type, object] = dict(
            credentials(connection.headers.get("authorization"))
        )
        context[Connection] = self._connection
        values = route.codec.parse(request.params)
        call = Call(
            self._runtime,
            route.method,
            values,
            context=context,
            session=session,
            transport="ws",
            identities=self._identities,
        )
        async with call.open() as value:
            if route.method.kind == Kind.STREAM:
                async for event in value:
                    payload = {
                        "id": request.id,
                        "event": event_name(event),
                        "data": route.codec.serialize(event),
                    }
                    await self._send({"method": "$/event", "params": payload})
                result = None
            else:
                result = route.codec.serialize(value)
        await self._send({"id": request.id, "result": result})

    async def _error(
        self,
        request_id: int | str | None,
        code: int,
        message: str,
        *,
        problem: Problem | None = None,
    ) -> None:
        error: dict[str, object] = {"code": code, "message": message}
        if problem is not None:
            error["data"] = asdict(problem)
        await self._send({"id": request_id, "error": error})

    async def _send(self, payload: Mapping[str, object]) -> None:
        async with self._writer:
            if not self._connection.revoked:
                await self._socket.send_json({"jsonrpc": "2.0", **payload})
