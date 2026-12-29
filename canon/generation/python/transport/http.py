import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import JsonValue, TypeAdapter, ValidationError

from .auth import BearerAuth
from .data import (
    UNSET,
    DecodeError,
    InterruptedStreamError,
    Params,
    RequestOptions,
    encode,
    fields,
)

__all__ = ["Transport"]

_JSON_ADAPTER = TypeAdapter(JsonValue)
_PROBLEM_ADAPTER = TypeAdapter(dict[str, JsonValue])


@dataclass(frozen=True, slots=True)
class _Request:
    verb: str
    path: str
    params: Params
    options: RequestOptions


class Transport:
    def __init__(
        self,
        base_url: str,
        error: DecodeError,
        *,
        auth: BearerAuth | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.auth = auth
        self.error = error
        self._http = httpx.AsyncClient(
            base_url=self.base_url, transport=transport, timeout=None
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def request(
        self,
        verb: str,
        path: str,
        params: Params,
        *,
        options: RequestOptions,
        binary: bool = False,
    ) -> Any:
        async with self.stream(verb, path, params, options=options) as response:
            data = await response.aread()
            if binary:
                return data
            return response.json() if data else None

    async def events(
        self, path: str, params: Params, *, options: RequestOptions
    ) -> AsyncIterator[JsonValue]:
        async with self.stream("GET", path, params, options=options) as response:
            event = "message"
            lines: list[str] = []
            async for line in response.aiter_lines():
                if line.startswith("data:"):
                    lines.append(line[5:].lstrip(" "))
                elif line.startswith("event:"):
                    event = line[6:].strip()
                elif not line and lines:
                    data = "\n".join(lines)
                    if event == "end":
                        return
                    if event == "error":
                        raise self.error(_PROBLEM_ADAPTER.validate_json(data))
                    yield _JSON_ADAPTER.validate_json(data)
                    event = "message"
                    lines.clear()
        raise InterruptedStreamError("Stream closed without a terminal event")

    @asynccontextmanager
    async def stream(
        self, verb: str, path: str, params: Params, *, options: RequestOptions
    ) -> AsyncGenerator[httpx.Response, None]:
        request = _Request(verb, path, params, options)
        duration = options.timeout
        seconds = duration.total_seconds() if duration is not None else None
        async with asyncio.timeout(seconds), self._response(request) as response:
            yield response

    @asynccontextmanager
    async def _response(
        self, request: _Request
    ) -> AsyncGenerator[httpx.Response, None]:
        for attempt in range(2):
            headers = dict(request.options.headers)
            version = 0
            if self.auth is not None:
                token, version = await self.auth.current()
                headers["Authorization"] = f"Bearer {token}"
            message = self._build(request, headers)
            response = await self._http.send(message, stream=True)
            try:
                if response.is_success:
                    yield response
                    return
                if attempt == 0 and await self._retry(response, request, version):
                    continue
                await response.aread()
                try:
                    problem = _PROBLEM_ADAPTER.validate_json(response.content)
                except ValidationError:
                    response.raise_for_status()
                    raise
                raise self.error(problem)
            finally:
                await response.aclose()

    async def _retry(
        self, response: httpx.Response, request: _Request, version: int
    ) -> bool:
        if (
            self.auth is None
            or response.status_code != 401
            or request.verb not in {"GET", "HEAD"}
        ):
            return False
        return await self.auth.renew(version)

    def _build(self, request: _Request, headers: dict[str, str]) -> httpx.Request:
        params = request.params
        options = request.options
        if options.idempotency_key is not None:
            headers["Idempotency-Key"] = options.idempotency_key
        extra = {name: str(value) for name, value in fields(params.headers).items()}
        headers.update(extra)
        timeout = (
            options.timeout.total_seconds() if options.timeout is not None else None
        )
        content = None
        if params.body is not UNSET:
            headers.setdefault("Content-Type", "application/json")
            content = json.dumps(encode(params.body), allow_nan=False).encode()
        files = dict(params.files) if params.files else None
        return self._http.build_request(
            request.verb,
            params.format(request.path),
            params=fields(params.query),
            headers=headers,
            cookies=fields(params.cookies),
            timeout=timeout,
            files=files,
            content=content,
        )
