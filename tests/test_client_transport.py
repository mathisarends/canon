import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from contextlib import aclosing
from datetime import timedelta
from typing import Any

import httpx
import pytest

from canon.generation.python.transport.auth import BearerAuth
from canon.generation.python.transport.data import (
    UNSET,
    ApiError,
    InterruptedStreamError,
    Params,
    RequestOptions,
    fields,
)
from canon.generation.python.transport.http import Transport


class Credentials:
    def __init__(self) -> None:
        self.version = 0

    def token(self) -> str:
        return f"token-{self.version}"

    async def refresh(self) -> None:
        await asyncio.sleep(0)
        self.version += 1


def decode(problem: Mapping[str, Any]) -> ApiError:
    return ApiError(problem["code"], problem["title"], problem["status"])


class RotatingCredentials:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.count = 0

    def token(self) -> str:
        return "old"

    async def refresh(self) -> str:
        self.count += 1
        self.started.set()
        await self.release.wait()
        return "new"


async def test_refresh_survives_caller_cancellation() -> None:
    provider = RotatingCredentials()
    auth = BearerAuth(provider)
    async with asyncio.timeout(3):
        first = asyncio.create_task(auth.renew(0))
        await provider.started.wait()
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        waiting = asyncio.create_task(auth.current())
        provider.release.set()
        assert await waiting == ("new", 1)
        assert await auth.renew(0)
        assert provider.count == 1


async def test_request_deadline_includes_transport_wait() -> None:
    async def waiting(_: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        raise AssertionError

    client = Transport("https://test", decode, transport=httpx.MockTransport(waiting))
    async with aclosing(client):
        with pytest.raises(TimeoutError):
            await client.request(
                "GET", "/health", Params(), options=RequestOptions(timeout=timedelta(0))
            )


def test_omission_preserves_explicit_null() -> None:
    assert fields({"description": None, "optional": UNSET, "priority": 0}) == {
        "description": None,
        "priority": 0,
    }


async def test_concurrent_reads_share_one_refresh() -> None:
    credentials = Credentials()

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["authorization"] == "Bearer token-0":
            await asyncio.sleep(0)
            return httpx.Response(401)
        return httpx.Response(200, json={"ok": True})

    api = Transport(
        "https://app.example",
        decode,
        auth=BearerAuth(credentials),
        transport=httpx.MockTransport(handler),
    )
    async with aclosing(api):
        calls = [
            api.request("GET", "/health", Params(), options=RequestOptions())
            for _ in range(10)
        ]
        results = await asyncio.gather(*calls)
    assert results == [{"ok": True}] * 10
    assert credentials.version == 1


@pytest.mark.parametrize(("verb", "status"), [("POST", 401), ("GET", 403)])
async def test_skips_writes_and_forbidden_requests(verb: str, status: int) -> None:
    credentials = Credentials()
    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            status, json={"code": "denied", "status": status, "title": "Denied"}
        )

    api = Transport(
        "https://app.example",
        decode,
        auth=BearerAuth(credentials),
        transport=httpx.MockTransport(handler),
    )
    params = Params(path={"name": "a/b"}, body=fields({"a": None, "b": UNSET}))
    async with aclosing(api):
        with pytest.raises(ApiError, match="Denied"):
            await api.request(
                verb,
                "/items/{name}",
                params,
                options=RequestOptions(idempotency_key="request-1"),
            )
    assert credentials.version == 0
    assert len(seen) == 1
    assert seen[0].url.raw_path == b"/items/a%2Fb"
    assert seen[0].headers["idempotency-key"] == "request-1"
    assert json.loads(seen[0].content) == {"a": None}


class Download(httpx.AsyncByteStream):
    def __init__(self) -> None:
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"first"
        raise AssertionError("Unexpected read past the first chunk")

    async def aclose(self) -> None:
        self.closed = True


async def test_download_stops_reading_on_early_exit() -> None:
    download = Download()
    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=download))
    api = Transport("https://app.example", decode, transport=transport)
    async with aclosing(api):
        async with api.stream(
            "GET", "/file", Params(), options=RequestOptions()
        ) as response:
            assert not response.is_stream_consumed
            assert await anext(response.aiter_bytes()) == b"first"
        assert download.closed


async def test_unterminated_stream_is_not_a_success() -> None:
    api = Transport(
        "https://app.example",
        decode,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, text="data: 7\n\n")
        ),
    )
    iterator = api.events("/stream", Params(), options=RequestOptions())
    async with aclosing(api):
        assert await anext(iterator) == 7
        with pytest.raises(InterruptedStreamError):
            await anext(iterator)
