from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Any, get_args

from dishka import Scope
from pydantic import TypeAdapter, ValidationError
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

from canon.application import Runtime
from canon.channels import Channel
from canon.errors import Failure, Problem
from canon.execution import Call
from canon.execution.codec import Codec
from canon.execution.wire import credentials, internal_error, invalid_input
from canon.logging import log_context
from canon.methods import Method

from . import Connection


class Messages(Channel[Any, Any]):
    def __init__(self, socket: WebSocket, method: Method) -> None:
        self._socket = socket
        channel = method.target.channel
        assert channel is not None
        incoming, outgoing = get_args(channel.annotation)
        self._input = TypeAdapter[Any](incoming)
        self._output = TypeAdapter[Any](outgoing)

    async def __aiter__(self) -> AsyncIterator[Any]:
        async for message in self._socket.iter_text():
            try:
                yield self._input.validate_json(message)
            except ValidationError as error:
                raise Failure(invalid_input()) from error

    async def send(self, message: Any) -> None:
        value = self._output.validate_python(message)
        encoded = self._output.dump_json(value, by_alias=True)
        await self._socket.send_text(encoded.decode())


async def channel(socket: WebSocket, method: Method, codec: Codec) -> None:
    await socket.accept()
    connection = Connection(socket)
    try:
        with log_context(connection_id=connection.id):
            await _serve(connection, socket, method, codec=codec)
    except WebSocketDisconnect:
        return
    except Failure as error:
        await _close(socket, error.problem)
    except Exception:  # noqa: BLE001 -- Hide application exceptions on the socket.
        await _close(socket, internal_error())
    else:
        if not connection.revoked and socket.client_state == WebSocketState.CONNECTED:
            await socket.close()


async def _serve(
    connection: Connection, socket: WebSocket, method: Method, *, codec: Codec
) -> None:
    runtime: Runtime = socket.app.state.canon
    context: dict[type, object] = dict(credentials(socket.headers.get("authorization")))
    context[Connection] = connection
    values = codec.handshake(socket.query_params, socket.path_params)
    param = method.target.channel
    assert param is not None
    values[param.name] = Messages(socket, method)
    async with runtime.container(scope=Scope.SESSION) as session:
        call = Call(
            runtime, method, values, context=context, session=session, transport="ws"
        )
        async with call.open():
            pass


async def _close(socket: WebSocket, problem: Problem) -> None:
    await socket.send_json({"error": asdict(problem)})
    code = 4000 + problem.status if problem.status < 500 else 1011
    await socket.close(code, problem.code)
