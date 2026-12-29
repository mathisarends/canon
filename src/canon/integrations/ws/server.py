from collections.abc import Callable, Coroutine, Mapping
from typing import Any

from fastapi import FastAPI, WebSocket

from canon.declarations import Kind
from canon.execution.codec import Codec
from canon.integrations.ws import Socket
from canon.integrations.ws.channel import channel
from canon.integrations.ws.rpc import RPC, Route
from canon.methods import Method
from canon.model import DefinitionError

type _Endpoint = Callable[[WebSocket], Coroutine[Any, Any, None]]


def register_sockets(api: FastAPI, methods: tuple[Method, ...]) -> None:
    groups: dict[str, dict[str, Route]] = {}
    channels: dict[str, Method] = {}
    for method in methods:
        for binding in method.bindings:
            if isinstance(binding, Socket):
                if binding.kind == Kind.CHANNEL:
                    channels[binding.path] = method
                else:
                    groups.setdefault(binding.path, {})[method.name] = Route(
                        method, Codec(method)
                    )
    if groups.keys() & channels.keys():
        raise DefinitionError("A channel needs its own path")
    for path, group in groups.items():
        api.add_api_websocket_route(path, _rpc(group))
    for path, target in channels.items():
        api.add_api_websocket_route(path, _channel(target))


def _rpc(group: Mapping[str, Route]) -> _Endpoint:
    async def dispatch(socket: WebSocket) -> None:
        rpc = RPC(socket, group)
        await rpc.serve()

    return dispatch


def _channel(method: Method) -> _Endpoint:
    codec = Codec(method)

    async def dispatch(socket: WebSocket) -> None:
        await channel(socket, method, codec)

    return dispatch
