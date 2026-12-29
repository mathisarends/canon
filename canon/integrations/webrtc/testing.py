import asyncio
from collections.abc import AsyncIterator

from .peer import Answer, IceCandidate, IceComplete, Offer, PeerEvent, Signal

__all__ = ["MemoryPeer"]


class MemoryPeer:
    def __init__(self) -> None:
        self.received = asyncio.Queue[Signal]()
        self.outgoing = asyncio.Queue[PeerEvent]()

    async def set_remote_description(self, description: Offer | Answer) -> None:
        await self.received.put(description)

    async def add_ice_candidate(self, candidate: IceCandidate | None) -> None:
        signal = candidate if candidate is not None else IceComplete()
        await self.received.put(signal)

    async def events(self) -> AsyncIterator[PeerEvent]:
        while True:
            yield await self.outgoing.get()
