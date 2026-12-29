from collections.abc import Callable, Coroutine, Mapping
from typing import Any

from fastapi import FastAPI, WebSocket

from canon.declarations import Kind
from canon.execution.codec import Codec, Inputs
from canon.methods import Method

from . import SessionOperation, Socket
from .channel import channel
from .dispatch import Dispatcher, Opening, Route

type _Endpoint = Callable[[WebSocket], Coroutine[Any, Any, None]]


def register_sockets(api: FastAPI, methods: tuple[Method, ...]) -> None:
    groups: dict[str, dict[str, Route]] = {}
    channels: dict[str, Method] = {}
    for method in methods:
        for binding in method.bindings:
            if isinstance(binding, Socket | SessionOperation):
                if binding.kind == Kind.CHANNEL:
                    channels[binding.path] = method
                else:
                    groups.setdefault(binding.path, {})[method.name] = Route(
                        method, Codec(method)
                    )
    for path, group in groups.items():
        api.add_api_websocket_route(path, _endpoint(group))
    for path, target in channels.items():
        api.add_api_websocket_route(path, _channel(target))


def _endpoint(group: Mapping[str, Route]) -> _Endpoint:
    handshake = next(iter(group.values())).method.session
    opening = Opening(handshake, Inputs(handshake)) if handshake else None

    async def dispatch(socket: WebSocket) -> None:
        dispatcher = Dispatcher(socket, group, opening)
        await dispatcher.serve()

    return dispatch


def _channel(method: Method) -> _Endpoint:
    codec = Codec(method)

    async def dispatch(socket: WebSocket) -> None:
        await channel(socket, method, codec)

    return dispatch
