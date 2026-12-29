from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Generator, Mapping
from contextlib import closing
from itertools import count
from typing import TYPE_CHECKING, Any, overload

from pydantic import TypeAdapter

from canon.application import Application
from canon.declarations import Kind
from canon.errors import Failure, Problem
from canon.methods import Method
from canon.model import CanonError, DefinitionError

if TYPE_CHECKING:
    from starlette.testclient import WebSocketTestSession

__all__ = ["WebSocketClient"]

_INPUT_ADAPTER = TypeAdapter[Any](Any)
_PROBLEM_ADAPTER = TypeAdapter(Problem)


class WebSocketClient:
    def __init__(self, app: Application, socket: WebSocketTestSession) -> None:
        self._socket = socket
        self._ids = count(1)
        self._methods = _routes(app)

    @overload
    def call[T](
        self, target: Callable[..., Awaitable[T]], /, **params: object
    ) -> T: ...

    @overload
    def call[T](self, target: Callable[..., T], /, **params: object) -> T: ...

    def call(self, target: Callable[..., Any], /, **params: object) -> Any:
        method = self._lookup(target, Kind.METHOD)
        with closing(self._frames(method, params)) as frames:
            return next(frames)

    def stream[T](
        self, target: Callable[..., AsyncIterator[T]], /, **params: object
    ) -> Generator[T, None, None]:
        method = self._lookup(target, Kind.STREAM)
        yield from self._frames(method, params)

    def _lookup(self, target: Callable[..., Any], kind: Kind) -> Method:
        method = self._methods.get(target)
        if method is None or method.kind != kind:
            raise DefinitionError(f"Expected a WebSocket {kind} binding for {target}")
        return method

    def _frames(
        self, method: Method, params: Mapping[str, object]
    ) -> Generator[Any, None, None]:
        request_id = next(self._ids)
        values = _INPUT_ADAPTER.dump_python(
            params, mode="json", by_alias=True, exclude_unset=True
        )
        self._socket.send_json(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method.name,
                "params": values,
            }
        )
        output = TypeAdapter[Any](method.output)
        while True:
            frame = self._socket.receive_json()
            if frame.get("method") in ("$/event", "$/open"):
                event = frame["params"]
                if event["id"] != request_id:
                    raise CanonError("Unexpected event on a sequential test connection")
                if frame["method"] == "$/open":
                    continue
                try:
                    yield output.validate_python(event["data"])
                except GeneratorExit:
                    self._socket.send_json(
                        {
                            "jsonrpc": "2.0",
                            "method": "$/cancel",
                            "params": {"id": request_id},
                        }
                    )
                    raise
                continue
            if frame.get("id") != request_id:
                raise CanonError("Unexpected response on a sequential test connection")
            if "error" in frame:
                error = frame["error"]
                if "data" in error:
                    raise Failure(_PROBLEM_ADAPTER.validate_python(error["data"]))
                raise CanonError(error["message"])
            if method.kind == Kind.METHOD:
                yield output.validate_python(frame["result"])
            return


def _routes(app: Application) -> dict[Callable[..., Any], Method]:
    methods: dict[Callable[..., Any], Method] = {}
    for method in app.plan.methods:
        if any(binding.transport == "ws" for binding in method.bindings):
            methods[method.target.fn] = method
    return methods
