from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import timedelta

from dishka import AsyncContainer, Provider, Scope
from httpx import AsyncBaseTransport, AsyncClient, AsyncHTTPTransport, Request, Response

from canon.di import Boundary, Graph
from canon.di.resolve import Resolver
from canon.injection import Reference, source_of
from canon.lifecycle import Integration
from canon.model import DefinitionError
from canon.observation import Activity, observe

__all__ = ["HttpClient"]


@dataclass(frozen=True, slots=True, kw_only=True)
class HttpClient(Integration):
    base_url: str = ""
    timeout: timedelta = timedelta(seconds=30)

    def providers(self) -> tuple[Provider, ...]:
        provider = Provider(scope=Scope.APP)
        provider.provide(_Client)
        provider.provide(_client)
        return (provider,)

    def validate(self, graph: Graph) -> None:
        for value in (self.base_url, self.timeout):
            if isinstance(value, Reference):
                graph.require(source_of(value), Boundary("HttpClient", Scope.APP))

    async def start(self, container: AsyncContainer, stack: AsyncExitStack) -> None:
        resolver = Resolver(container, {})
        url = await resolver.value(self.base_url)
        timeout = await resolver.value(self.timeout)
        if timeout <= timedelta(0):
            raise DefinitionError("HttpClient needs a positive timeout")
        client = AsyncClient(
            base_url=url,
            timeout=timeout.total_seconds(),
            transport=_ObservedTransport(),
        )
        holder = await container.get(_Client)
        holder.client = await stack.enter_async_context(client)


class _Client:
    client: AsyncClient


def _client(holder: _Client) -> AsyncClient:
    return holder.client


class _ObservedTransport(AsyncBaseTransport):
    def __init__(self) -> None:
        self._transport = AsyncHTTPTransport()

    async def handle_async_request(self, request: Request) -> Response:
        with observe(Activity("http.client", "httpx")):
            return await self._transport.handle_async_request(request)

    async def aclose(self) -> None:
        await self._transport.aclose()
