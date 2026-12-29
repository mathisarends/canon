from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from inspect import Parameter
from typing import ClassVar, override

from dishka import AsyncContainer, Provider, Scope
from pydantic import TypeAdapter

from canon.declarations import Binding, Kind
from canon.di import Boundary, Graph
from canon.di.resolve import Resolver
from canon.injection import Reference, source_of
from canon.integrations.paths import template
from canon.integrations.ws import Connection
from canon.lifecycle import Integration
from canon.model import DefinitionError, signature

from .peer import (
    Answer,
    ConnectionState,
    IceCandidate,
    IceComplete,
    IceServer,
    InvalidCandidate,
    InvalidOffer,
    Offer,
    Offerer,
    Peer,
    PeerEvent,
    Signal,
)

__all__ = [
    "Answer",
    "ConnectionState",
    "Duplex",
    "IceCandidate",
    "IceComplete",
    "IceServer",
    "InvalidCandidate",
    "InvalidOffer",
    "Offer",
    "Offerer",
    "Peer",
    "PeerEvent",
    "Receive",
    "Send",
    "Signal",
    "WebRTC",
    "connect",
]

SUBPROTOCOL = "canon.webrtc.v1"


class Direction(StrEnum):
    SEND = "sendonly"
    RECEIVE = "recvonly"
    BOTH = "sendrecv"
    INACTIVE = "inactive"


@dataclass(frozen=True, slots=True)
class Send:
    direction: ClassVar[Direction] = Direction.SEND


@dataclass(frozen=True, slots=True)
class Receive:
    direction: ClassVar[Direction] = Direction.RECEIVE


@dataclass(frozen=True, slots=True)
class Duplex:
    direction: ClassVar[Direction] = Direction.BOTH


type Media = Send | Receive | Duplex
type IceFactory = Callable[..., Sequence[IceServer] | Awaitable[Sequence[IceServer]]]


@dataclass(frozen=True, slots=True, kw_only=True)
class WebRTC(Integration):
    connection_timeout: timedelta = timedelta(seconds=10)
    ice_servers: Sequence[IceServer] | IceFactory = ()

    def providers(self) -> tuple[Provider, ...]:
        provider = Provider(scope=Scope.APP)
        provider.provide(Signaling)
        return (provider,)

    def validate(self, graph: Graph) -> None:
        if isinstance(self.connection_timeout, Reference):
            graph.require(
                source_of(self.connection_timeout),
                Boundary("WebRTC.connection_timeout", Scope.APP),
            )
        elif self.connection_timeout <= timedelta(0):
            raise DefinitionError("WebRTC requires a positive connection timeout")
        if isinstance(self.ice_servers, Reference):
            graph.require(
                source_of(self.ice_servers), Boundary("WebRTC.ice_servers", Scope.APP)
            )

    def validate_admission(self, graph: Graph, kind: Kind, boundary: Boundary) -> None:
        if kind != Kind.PEER or not callable(self.ice_servers):
            return
        for param in signature(self.ice_servers).parameters.values():
            if (
                not isinstance(param.default, Reference)
                or source_of(param.default) is not None
                or param.annotation is Parameter.empty
                or param.kind is Parameter.POSITIONAL_ONLY
            ):
                raise DefinitionError(
                    f"Use {param.name}: Type = inject() for ICE parameters"
                )
            graph.require(param.annotation, boundary)

    @override
    async def start(self, container: AsyncContainer, stack: AsyncExitStack) -> None:
        resolver = Resolver(container, {})
        timeout = await resolver.value(self.connection_timeout)
        if timeout <= timedelta(0):
            raise DefinitionError("WebRTC requires a positive connection timeout")
        servers = await resolver.value(self.ice_servers)
        if not callable(servers):
            adapter = TypeAdapter(tuple[IceServer, ...])
            servers = adapter.validate_python(servers)
        signaling = await container.get(Signaling)
        signaling.config = WebRTC(connection_timeout=timeout, ice_servers=servers)


class Signaling:
    config: WebRTC


@dataclass(frozen=True, slots=True)
class VideoBinding(Binding):
    path: str
    audio: Direction
    video: Direction
    offerer: Offerer
    context: ClassVar[tuple[type, ...]] = (Connection,)

    def route(self, name: str, inputs: tuple[str, ...]) -> str:
        normalized = template(self.path, inputs, name)
        return f"ws {normalized}"


def connect(
    path: str,
    *,
    video: Media | None = None,
    audio: Media | None = None,
    offerer: Offerer = Offerer.BROWSER,
) -> VideoBinding:
    if video is None and audio is None:
        raise DefinitionError("WebRTC needs video or audio")
    inputs = audio.direction if audio is not None else Direction.INACTIVE
    outputs = video.direction if video is not None else Direction.INACTIVE
    return VideoBinding("webrtc", Kind.PEER, path, inputs, outputs, offerer)
