from collections.abc import AsyncIterator
from enum import StrEnum
from typing import Annotated, Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from canon.model import CanonError


class InvalidOffer(CanonError):
    pass


class InvalidCandidate(CanonError):
    pass


class ConnectionState(StrEnum):
    NEW = "new"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    FAILED = "failed"
    DISCONNECTED = "disconnected"
    CLOSED = "closed"


class Offerer(StrEnum):
    BROWSER = "browser"
    PEER = "peer"


class _Kind(StrEnum):
    OFFER = "offer"
    ANSWER = "answer"
    CANDIDATE = "candidate"
    ICE_COMPLETE = "ice_complete"


class _Frame(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", populate_by_name=True, hide_input_in_errors=True
    )


class Offer(_Frame):
    type: Literal[_Kind.OFFER] = _Kind.OFFER
    sdp: str = Field(min_length=1, repr=False)


class Answer(_Frame):
    type: Literal[_Kind.ANSWER] = _Kind.ANSWER
    sdp: str = Field(min_length=1, repr=False)


class IceCandidate(_Frame):
    type: Literal[_Kind.CANDIDATE] = _Kind.CANDIDATE
    candidate: str = Field(min_length=1, repr=False)
    sdp_mid: str | None = Field(
        default=None, validation_alias="sdpMid", serialization_alias="sdpMid"
    )
    sdp_mline_index: int | None = Field(
        default=None,
        ge=0,
        le=65535,
        validation_alias="sdpMLineIndex",
        serialization_alias="sdpMLineIndex",
    )
    username_fragment: str | None = Field(
        default=None,
        validation_alias="usernameFragment",
        serialization_alias="usernameFragment",
    )

    @model_validator(mode="after")
    def target(self) -> Self:
        if self.sdp_mid is None and self.sdp_mline_index is None:
            raise ValueError("Missing ICE media target")
        return self


class IceComplete(_Frame):
    type: Literal[_Kind.ICE_COMPLETE] = _Kind.ICE_COMPLETE


class IceServer(_Frame):
    urls: str | tuple[str, ...] = Field(min_length=1)
    username: str | None = None
    credential: str | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def validate_urls(self) -> Self:
        urls = (self.urls,) if isinstance(self.urls, str) else self.urls
        for url in urls:
            scheme, _, host = url.partition(":")
            if not host or scheme not in {"stun", "stuns", "turn", "turns"}:
                raise ValueError("Expected a STUN or TURN address")
            if scheme in {"turn", "turns"} and not (self.username and self.credential):
                raise ValueError("TURN credentials required")
        return self


type Signal = Annotated[
    Offer | Answer | IceCandidate | IceComplete, Field(discriminator="type")
]
type PeerEvent = Signal | ConnectionState


class Peer(Protocol):
    async def set_remote_description(self, description: Offer | Answer) -> None: ...

    async def add_ice_candidate(self, candidate: IceCandidate | None) -> None: ...

    def events(self) -> AsyncIterator[PeerEvent]: ...
