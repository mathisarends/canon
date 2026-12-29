import asyncio
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Literal

from dishka import AsyncContainer, Scope
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError
from starlette.responses import JSONResponse
from starlette.websockets import WebSocket, WebSocketDisconnect

from canon.application import Runtime
from canon.channels import event_name
from canon.declarations import Kind
from canon.errors import Failure, Problem
from canon.execution import Call
from canon.execution.access import Admission, Identities
from canon.execution.codec import Arguments, Codec, Inputs
from canon.execution.wire import credentials, internal_error, invalid_input
from canon.logging import log_context
from canon.methods import Handshake, Method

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


@dataclass(frozen=True, slots=True)
class Opening:
    handshake: Handshake
    inputs: Inputs


class Dispatcher:
    def __init__(
        self, socket: WebSocket, routes: Mapping[str, Route], opening: Opening | None
    ) -> None:
        self._socket = socket
        self._connection = Connection(socket)
        self._routes = routes
        self._runtime: Runtime = socket.app.state.canon
        self._active: dict[int | str, asyncio.Task[None]] = {}
        self._identities = Identities()
        self._writer = asyncio.Lock()
        self._context: dict[type, object] = dict(
            credentials(socket.headers.get("authorization"))
        )
        self._context[Connection] = self._connection
        self._path: Arguments = {}
        self._opening = opening

    async def serve(self) -> None:
        try:
            expires = await self._admit()
        except Failure as error:
            await self._reject(error.problem)
            return
        except Exception as error:  # noqa: BLE001 -- Sanitize provider and gate failures before accepting the socket.
            problem = internal_error()
            assert self._opening is not None
            for mapping in self._opening.handshake.errors:
                if isinstance(error, mapping.exceptions):
                    problem = mapping.render(error)
                    break
            await self._reject(problem)
            return
        lifetime = (expires - datetime.now(UTC)).total_seconds() if expires else None
        await self._socket.accept()
        limit = asyncio.timeout(lifetime)
        try:
            async with limit:
                await self._dispatch()
        except TimeoutError:
            if not limit.expired():
                raise
            await self._socket.close(4401, "credentials_expired")

    async def _reject(self, problem: Problem) -> None:
        scope = self._socket.scope
        if "websocket.http.response" in scope.get("extensions", {}):
            await self._socket.send_denial_response(
                JSONResponse(asdict(problem), status_code=problem.status)
            )
        else:
            await self._socket.close(1008, problem.code)

    async def _admit(self) -> datetime | None:
        opening = self._opening
        if opening is None:
            return None
        self._path = opening.inputs.parse(self._socket.path_params)
        admission = Admission(self._path, self._context, self._runtime.plan.overrides)
        async with admission.request(opening.handshake.access, self._runtime.container):
            self._context.update(admission.context)
        admission.retain(self._identities)
        return admission.expires

    async def _dispatch(self) -> None:
        session = self._runtime.container(
            context=self._context, scope=Scope.SESSION, lock_factory=asyncio.Lock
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
        if request.params.keys() & self._path.keys():
            raise Failure(invalid_input())
        values = route.codec.parse({**request.params, **self._path})
        call = Call(
            self._runtime,
            route.method,
            values,
            context=self._context,
            session=session,
            transport="ws",
            identities=self._identities,
        )
        async with call.open() as value:
            if route.method.kind == Kind.STREAM:
                if self._opening:
                    await self._send({"method": "$/open", "params": {"id": request.id}})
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
