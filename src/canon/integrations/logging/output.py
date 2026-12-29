import json
import logging
import sys
import threading
from collections.abc import Generator, Mapping
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, TextIO, cast

from canon.integrations.logging.redaction import Mask
from canon.integrations.logging.structured import configure
from canon.logging import context_fields
from canon.observation import observers

_RESERVED = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime"}
_LOCK = threading.RLock()


class LogFormat(StrEnum):
    JSON = "json"
    CONSOLE = "console"


class Output:
    def __init__(
        self,
        service: str,
        mask: Mask,
        *,
        level: int,
        style: LogFormat,
        stream: TextIO | None,
    ) -> None:
        self._service = service
        self._mask = mask
        self.level = level
        self._style = style
        self._stream = sys.stderr if stream is None else stream

    def register(self, value: object) -> None:
        self._mask.register(value)

    def write(self, record: logging.LogRecord) -> None:
        if record.levelno < self.level:
            return
        try:
            self._mask.refresh()
            data = self._event(record)
            content = json.dumps(data, ensure_ascii=False, default=str)
            if self._style == LogFormat.CONSOLE:
                content = f"{record.levelname} {content}"
        except Exception:  # noqa: BLE001 -- Untrusted records and secret sources must fail closed.
            content = '{"event":"[REDACTED]"}'
        self._stream.write(content + "\n")
        self._stream.flush()

    def _event(self, record: logging.LogRecord) -> object:
        event = dict(context_fields())
        extra = {k: v for k, v in vars(record).items() if k not in _RESERVED}
        event.update(extra)
        message: object = record.msg
        if isinstance(message, Mapping):
            event.update(cast(Mapping[str, Any], message))
        else:
            event["event"] = record.getMessage()
        event.update(
            service=self._service,
            level=record.levelname.lower(),
            logger=record.name,
            timestamp=datetime.fromtimestamp(record.created, UTC).isoformat(),
        )
        if record.exc_info and record.exc_info[1] is not None:
            event["exception"] = str(record.exc_info[1])
        return self._mask.clean(event)


class _Router(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        root = logging.getLogger()
        self.previous = tuple(root.handlers)
        self.level_before = root.level
        self.outputs: set[Output] = set()
        self.stack = ExitStack()
        configure(self.stack)

    def emit(self, record: logging.LogRecord) -> None:
        for item in observers():
            output = getattr(item, "output", None)
            if isinstance(output, Output):
                output.write(record)
                return
        for handler in self.previous:
            if record.levelno >= handler.level:
                handler.handle(record)


@contextmanager
def route(output: Output) -> Generator[None, None, None]:
    root = logging.getLogger()
    with _LOCK:
        router = next((h for h in root.handlers if isinstance(h, _Router)), None)
        if router is None:
            router = _Router()
            root.handlers = [router]
        router.outputs.add(output)
        level = min(item.level for item in router.outputs)
        root.setLevel(level)
    try:
        yield
    finally:
        with _LOCK:
            router.outputs.remove(output)
            if router.outputs:
                level = min(item.level for item in router.outputs)
                root.setLevel(level)
            else:
                root.handlers = list(router.previous)
                root.setLevel(router.level_before)
                router.stack.close()
                router.close()
