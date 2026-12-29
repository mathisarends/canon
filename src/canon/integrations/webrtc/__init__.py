from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import ClassVar

from dishka import Scope

from canon.declarations import Binding, Kind
from canon.di import Boundary, Graph
from canon.injection import Reference
from canon.integrations.webrtc.peer import (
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
from canon.integrations.ws import Connection
from canon.lifecycle import Integration
from canon.model import DefinitionError, signature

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

    def validate(self, graph: Graph) -> None:
        if self.connection_timeout <= timedelta(0):
            raise DefinitionError("WebRTC requires a positive connection timeout")
        if callable(self.ice_servers):
            for param in signature(self.ice_servers).parameters.values():
                if not isinstance(param.default, Reference):
                    raise DefinitionError(
                        f"Use inject() for ICE parameter {param.name}"
                    )
                graph.require(
                    param.annotation,
                    Boundary("WebRTC.ice_servers", Scope.REQUEST, graph.contextual),
                )


@dataclass(frozen=True, slots=True)
class VideoBinding(Binding):
    path: str
    audio: Direction
    video: Direction
    offerer: Offerer
    context: ClassVar[tuple[type, ...]] = (Connection,)

    def route(self, name: str, inputs: tuple[str, ...]) -> str:
        if not self.path.startswith("/") or "?" in self.path:
            raise DefinitionError(f"Invalid WebRTC path {self.path}")
        for part in self.path.split("/"):
            if part.startswith("{") and part[1:-1] not in inputs:
                raise DefinitionError(f"Unknown path parameter {part} on {name}")
        return f"ws {self.path}"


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
