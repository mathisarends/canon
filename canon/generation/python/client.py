from canon.declarations import Kind
from canon.generation.names import python_name
from canon.generation.plan import SDK, Action, Field, Namespace

from .models import annotation, imports

_CLIENT = """
from typing import Self
from types import TracebackType
from contextlib import AbstractAsyncContextManager
from collections.abc import AsyncIterator
import httpx
from . import models as m
from .errors import decode
from .transport.auth import BearerAuth
from .transport.data import Params,RequestOptions,fields,Unset,UNSET
from .transport.http import Transport

"""
_SOCKET = "from .transport.sockets import Channel, SignalingPeer, Sockets"
_CLOSE = """
    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None,
        tb: TracebackType | None
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._transport.aclose()
"""


def render_client(sdk: SDK) -> str:
    lines = [imports(), _CLIENT]
    if sdk.sockets:
        lines.append(_SOCKET)
    lines.append("_DEFAULT = RequestOptions()")
    for section in sdk.root.walk():
        lines.append(f"class {section.symbol}:")
        lines.append("    def __init__(self, transport: Transport) -> None:")
        lines.append("        self._transport = transport")
        if any(
            action.binding.transport in {"ws", "webrtc"}
            for action in section.actions.values()
        ):
            lines.append("        self._sockets = Sockets(transport)")
        lines.extend(_children(section))
        for action in section.actions.values():
            lines.extend(_method(action))
    lines.extend(
        [
            f"class {sdk.name}:",
            "    def __init__(self, base_url: str, *, "
            "auth: BearerAuth | None = None, "
            "transport: httpx.AsyncBaseTransport | None = None) -> None:",
            "        self._transport = Transport(base_url, decode, "
            "auth=auth,transport=transport)",
            *_children(sdk.root),
            _CLOSE,
        ]
    )
    return "\n".join(lines)


def _children(section: Namespace) -> list[str]:
    return [
        f"        self.{key} = {child.symbol}(self._transport)"
        for key, child in section.children.items()
    ]


def _method(action: Action) -> list[str]:
    name = python_name(action.name)
    fields = [_parameter(item) for item in action.fields]
    fields.append("options: RequestOptions = _DEFAULT")
    signature = f"{name}(self, *, {', '.join(fields)})"
    result = annotation(action.method.output)
    adapter = f"TypeAdapter[{result}]({result})"
    params = _params(action)
    route = action.binding
    path = repr(route.path)
    if action.stream_download:
        return [
            f"    def {signature} -> AbstractAsyncContextManager[httpx.Response]:",
            f"        return self._transport.stream({route.verb!r}, {path}, "
            f"{params}, options=options)",
        ]
    match action.method.kind:
        case Kind.STREAM:
            body = _stream(action, params)
            return [
                f"    async def {signature} -> AsyncIterator[{result}]:",
                f"        async for item in {body}:",
                f"            yield {adapter}.validate_python(item)",
            ]
        case Kind.CHANNEL:
            incoming = annotation(action.method.incoming or {})
            return [
                f"    def {signature} -> AbstractAsyncContextManager["
                f"Channel[{incoming}, {result}]]:",
                f"        return self._sockets.channel({path}, {params}, "
                f"{adapter}, options=options, "
                f"incoming=TypeAdapter[{incoming}]({incoming}))",
            ]
        case Kind.PEER:
            return [
                f"    def {signature} -> AbstractAsyncContextManager[SignalingPeer]:",
                f"        return self._sockets.peer({path}, {params}, options=options)",
            ]
        case Kind.METHOD:
            call = _request(action, params)
            header = f"    async def {signature} -> {result}:"
            if result == "None":
                return [header, f"        await {call}"]
            return [
                header,
                f"        value = await {call}",
                f"        return {adapter}.validate_python(value)",
            ]


def _parameter(field: Field) -> str:
    name = python_name(field.name)
    hint = annotation(field.value)
    if not field.required:
        hint += " | Unset = UNSET"
    return f"{name}: {hint}"


def _request(action: Action, params: str) -> str:
    route = action.binding
    if route.transport == "ws":
        return (
            f"self._sockets.request({route.path!r},"
            f"{action.method.name!r},{params},options=options)"
        )
    return (
        f"self._transport.request({route.verb!r}, {route.path!r}, "
        f"{params}, options=options, binary={action.binary_download})"
    )


def _stream(action: Action, params: str) -> str:
    path = action.binding.path
    if action.binding.transport == "ws":
        return (
            f"self._sockets.stream({path!r}, {action.method.name!r}, "
            f"{params}, options=options)"
        )
    return f"self._transport.events({path!r}, {params}, options=options)"


def _params(action: Action) -> str:
    if action.binding.transport == "ws" and action.method.kind != Kind.CHANNEL:
        return _payload(action.fields)
    args: list[str] = []
    for location, target in (
        ("path", "path"),
        ("query", "query"),
        ("header", "headers"),
        ("cookie", "cookies"),
        ("file", "files"),
    ):
        selected = [field for field in action.fields if field.location == location]
        if selected:
            args.append(f"{target}={_mapping(selected)}")
    body = [field for field in action.fields if field.location == "body"]
    if body:
        args.append(f"body={_body(body, action.body_key)}")
    return "Params(" + ", ".join(args) + ")"


def _body(body: list[Field], key: str | None) -> str:
    value = (
        python_name(body[0].name)
        if len(body) == 1 and body[0].group is None
        else f"fields({_mapping(body)})"
    )
    return value if key is None else f"fields({{{key!r}: {value}}})"


def _payload(fields: tuple[Field, ...]) -> str:
    body = [field for field in fields if field.group is not None]
    pairs = [
        f"{item.name!r}: {python_name(item.name)}"
        for item in fields
        if item.group is None
    ]
    if body:
        pairs.append(f"{body[0].group!r}: fields({_mapping(body)})")
    return "{" + ", ".join(pairs) + "}"


def _mapping(fields: list[Field]) -> str:
    pairs = [f"{field.wire!r}: {python_name(field.name)}" for field in fields]
    return "{" + ", ".join(pairs) + "}"
