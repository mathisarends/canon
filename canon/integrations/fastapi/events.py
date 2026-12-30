from typing import Any

from pydantic import TypeAdapter
from starlette.responses import StreamingResponse
from starlette.types import Send

from canon.channels import event_name
from canon.errors import Failure, Problem
from canon.execution import Call
from canon.execution.wire import internal_error
from canon.logging import log_context

from .problems import response


class Events(StreamingResponse):
    def __init__(self, call: Call, request_id: str) -> None:
        super().__init__(
            (),
            media_type="text/event-stream",
            headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
        )
        self.call = call
        self.request_id = request_id

    async def stream_response(self, send: Send) -> None:
        with log_context(request_id=self.request_id):
            await self._write(send)

    async def _write(self, send: Send) -> None:
        started = False
        try:
            async with self.call.open() as stream:
                adapter = TypeAdapter[Any](self.call.method.output)
                await send(
                    {
                        "type": "http.response.start",
                        "status": 200,
                        "headers": self.raw_headers,
                    }
                )
                started = True
                async for value in stream:
                    item = adapter.validate_python(value)
                    await _frame(
                        send, event_name(item), adapter.dump_json(item, by_alias=True)
                    )
        except Failure as error:
            await _failure(send, error.problem, self.call, started=started)
        except OSError:
            raise
        except Exception:  # noqa: BLE001 -- Unmapped domain errors must not cross the wire.
            await _failure(send, internal_error(), self.call, started=started)
        else:
            await _frame(send, "end", b"null", terminal=True)


async def _failure(send: Send, problem: Problem, call: Call, *, started: bool) -> None:
    if started:
        await _frame(
            send, "error", TypeAdapter(Problem).dump_json(problem), terminal=True
        )
    else:
        body = response(problem, call.method)
        await send(
            {
                "type": "http.response.start",
                "status": body.status_code,
                "headers": body.raw_headers,
            }
        )
        await send({"type": "http.response.body", "body": body.body})


async def _frame(send: Send, name: str, data: bytes, *, terminal: bool = False) -> None:
    body = b"event: " + name.encode() + b"\ndata: " + data + b"\n\n"
    await send({"type": "http.response.body", "body": body, "more_body": not terminal})
