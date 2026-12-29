import asyncio
import inspect
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import asdict
from typing import Any

from dishka import Scope
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter
from starlette.websockets import WebSocketState

from canon.application import Plan, Runtime
from canon.errors import Failure
from canon.execution import Call
from canon.execution.codec import Inputs
from canon.execution.wire import credentials
from canon.integrations.ws import Connection
from canon.methods import Method
from canon.model import signature

from . import SUBPROTOCOL, Signaling, VideoBinding, WebRTC
from .negotiation import Negotiation
from .peer import IceServer, InvalidCandidate, InvalidOffer


def register_peers(api: FastAPI, plan: Plan) -> None:
    configured = any(isinstance(item, WebRTC) for item in plan.integrations)
    for method in plan.methods:
        for binding in method.bindings:
            if isinstance(binding, VideoBinding):
                api.add_api_websocket_route(
                    binding.path, _endpoint(method, binding, configured=configured)
                )


def _endpoint(
    method: Method, binding: VideoBinding, *, configured: bool
) -> Callable[[WebSocket], Coroutine[Any, Any, None]]:
    inputs = Inputs(method)

    async def connect(socket: WebSocket) -> None:
        protocols = socket.scope.get("subprotocols", ())
        selected = SUBPROTOCOL if SUBPROTOCOL in protocols else None
        await socket.accept(subprotocol=selected)
        try:
            params = inputs.handshake(socket.query_params, socket.path_params)
            runtime: Runtime = socket.app.state.canon
            config = (
                (await runtime.container.get(Signaling)).config
                if configured
                else WebRTC()
            )
            context: dict[type, object] = dict(
                credentials(socket.headers.get("authorization"))
            )
            context[Connection] = Connection(socket)
            call = Call(runtime, method, params, context=context, transport="webrtc")
            await _negotiate(call, socket, binding, config=config, runtime=runtime)
        except WebSocketDisconnect:
            return
        except Failure as error:
            await socket.send_json({"error": asdict(error.problem)})
            await socket.close(4000 + error.problem.status, error.problem.code)
        except InvalidOffer:
            await socket.close(1002, "invalid_offer")
        except InvalidCandidate:
            await socket.close(1002, "invalid_candidate")
        except TimeoutError:
            await socket.close(1013, "connection_timeout")
        except Exception:  # noqa: BLE001 -- Protocol error frames never carry private media engine details.
            await socket.close(1011, "internal_error")
        else:
            if socket.client_state == WebSocketState.CONNECTED:
                await socket.close()

    return connect


async def _negotiate(
    call: Call,
    socket: WebSocket,
    binding: VideoBinding,
    *,
    config: WebRTC,
    runtime: Runtime,
) -> None:
    async with (
        asyncio.timeout(config.connection_timeout.total_seconds()) as deadline,
        call.open() as peers,
    ):
        servers = await _servers(config, runtime, call)
        peer = await anext(peers)
        negotiation = Negotiation(socket, peer, binding)
        await negotiation.exchange(servers, deadline)


async def _servers(config: WebRTC, runtime: Runtime, call: Call) -> Sequence[IceServer]:
    source = config.ice_servers
    if not callable(source):
        return source
    context = dict(call.admitted)
    async with runtime.container(scope=Scope.REQUEST, context=context) as request:
        parameters = signature(source).parameters.values()
        values = {
            param.name: await request.get(param.annotation) for param in parameters
        }
        result = source(**values)
        if inspect.isawaitable(result):
            result = await result
        adapter = TypeAdapter(list[IceServer])
        return adapter.validate_python(result)
