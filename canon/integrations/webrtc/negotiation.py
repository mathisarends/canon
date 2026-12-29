import asyncio
from collections.abc import Sequence

from pydantic import TypeAdapter, ValidationError
from starlette.websockets import WebSocket

from . import VideoBinding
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
    Signal,
)

_SIGNAL_ADAPTER = TypeAdapter(Signal)
_MAX_SIGNAL_BYTES = 131072
_MAX_CANDIDATES = 256


class Negotiation:
    def __init__(self, socket: WebSocket, peer: Peer, binding: VideoBinding) -> None:
        self._socket = socket
        self._peer = peer
        self._binding = binding
        self._remote = False
        self._local = False
        self._complete = False
        self._candidates = 0

    async def exchange(
        self, servers: Sequence[IceServer], deadline: asyncio.Timeout
    ) -> None:
        await self._socket.send_json(
            {
                "type": "session",
                "offerer": self._binding.offerer,
                "renegotiation": False,
                "audio": self._binding.audio,
                "video": self._binding.video,
                "iceServers": [
                    server.model_dump(by_alias=True, exclude_none=True)
                    for server in servers
                ],
            }
        )
        try:
            async with asyncio.TaskGroup() as group:
                tasks = [
                    group.create_task(self._receive()),
                    group.create_task(self._events(deadline)),
                ]
                _, pending = await asyncio.wait(
                    tasks, return_when=asyncio.FIRST_COMPLETED
                )
                for task in pending:
                    task.cancel()
        except ExceptionGroup as errors:
            if len(errors.exceptions) == 1:
                raise errors.exceptions[0] from errors
            raise

    async def _receive(self) -> None:
        async for message in self._socket.iter_text():
            if len(message.encode()) > _MAX_SIGNAL_BYTES:
                raise InvalidOffer
            try:
                packet = _SIGNAL_ADAPTER.validate_json(message)
            except ValidationError as error:
                raise InvalidOffer from error
            if isinstance(packet, (Offer, Answer)):
                self._description(packet, remote=True)
                await self._peer.set_remote_description(packet)
            else:
                await self._candidate(packet)

    async def _candidate(self, signal: IceCandidate | IceComplete) -> None:
        self._candidates += 1
        if not self._remote or self._complete or self._candidates > _MAX_CANDIDATES:
            raise InvalidCandidate
        if isinstance(signal, IceComplete):
            self._complete = True
            await self._peer.add_ice_candidate(None)
        else:
            await self._peer.add_ice_candidate(signal)

    async def _events(self, deadline: asyncio.Timeout) -> None:
        async for item in self._peer.events():
            if isinstance(item, ConnectionState):
                if item == ConnectionState.CONNECTED:
                    deadline.reschedule(None)
                await self._socket.send_json({"type": "state", "state": item})
                if item in {ConnectionState.FAILED, ConnectionState.CLOSED}:
                    return
            else:
                if isinstance(item, (Offer, Answer)):
                    self._description(item, remote=False)
                frame = item.model_dump_json(by_alias=True, exclude_none=True)
                await self._socket.send_text(frame)

    def _description(self, signal: Offer | Answer, *, remote: bool) -> None:
        expects_offer = (self._binding.offerer == Offerer.BROWSER) == remote
        if isinstance(signal, Offer) != expects_offer:
            raise InvalidOffer
        already_set = self._remote if remote else self._local
        if already_set:
            raise InvalidOffer
        if not expects_offer and not (self._local or self._remote):
            raise InvalidOffer
        if remote:
            self._remote = True
        else:
            self._local = True
