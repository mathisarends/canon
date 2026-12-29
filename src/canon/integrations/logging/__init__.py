import asyncio
import logging
from collections.abc import Callable, Generator, Sequence
from contextlib import AsyncExitStack, ExitStack, contextmanager
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, TextIO

from canon.errors import Failure
from canon.integrations.logging.output import LogFormat, Output, route
from canon.integrations.logging.redaction import Mask, Redaction
from canon.lifecycle import ApplicationInfo, Integration
from canon.logging import log_context
from canon.observation import Activity, Observer, activate

__all__ = ["LogFormat", "Logging", "Redaction"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Logging(Integration):
    level: int = logging.INFO
    format: LogFormat = LogFormat.JSON
    redaction: Redaction = field(default_factory=Redaction)
    exclude_success: Sequence[Callable[..., Any]] = ()
    stream: TextIO | None = None

    @contextmanager
    def activate(self, service: str) -> Generator[None, None, None]:
        with ExitStack() as stack:
            observer = self._install(service, stack)
            with activate((observer,)):
                yield

    def install(self, info: ApplicationInfo, stack: AsyncExitStack) -> Observer:
        return self._install(info.name, stack)

    def _install(self, service: str, stack: AsyncExitStack | ExitStack) -> Observer:
        mask = Mask(self.redaction)
        output = Output(
            service, mask, level=self.level, style=self.format, stream=self.stream
        )
        stack.enter_context(route(output))
        return _Logs(output, self.exclude_success)


@dataclass(frozen=True, slots=True)
class _Logs:
    output: Output
    exclude: Sequence[Callable[..., Any]]

    def resolved(self, value: object) -> None:
        self.output.register(value)

    @contextmanager
    def span(self, activity: Activity) -> Generator[None, None, None]:
        start = perf_counter()
        with log_context(operation=activity.operation, transport=activity.transport):
            try:
                yield
            except Failure as error:
                level = logging.WARNING if error.problem.status < 500 else logging.ERROR
                _record(start, level, error.problem.code)
                raise
            except asyncio.CancelledError:
                _record(start, logging.DEBUG, "cancelled")
                raise
            except Exception:
                _record(start, logging.ERROR, "internal_error")
                raise
            else:
                if activity.target not in self.exclude:
                    level = (
                        logging.DEBUG
                        if activity.transport == "worker"
                        else logging.INFO
                    )
                    _record(start, level, "success")


def _record(start: float, level: int, outcome: str) -> None:
    with log_context(
        outcome=outcome, duration_ms=round((perf_counter() - start) * 1000, 3)
    ):
        logging.getLogger("canon").log(level, "operation.completed")
