import asyncio
from collections.abc import Generator
from contextlib import AsyncExitStack, contextmanager, nullcontext
from dataclasses import dataclass
from time import perf_counter

from opentelemetry import metrics, trace

from canon.errors import Failure
from canon.lifecycle import ApplicationInfo, Integration
from canon.logging import log_context
from canon.observation import Activity, Observer

__all__ = ["Telemetry"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Telemetry(Integration):
    priority = -1

    tracer_provider: trace.TracerProvider | None = None
    meter_provider: metrics.MeterProvider | None = None

    def install(self, info: ApplicationInfo, _stack: AsyncExitStack, /) -> Observer:
        tracer = trace.get_tracer(
            info.name, info.version, tracer_provider=self.tracer_provider
        )
        meter = metrics.get_meter(
            info.name,
            info.version if info.version is not None else "",
            meter_provider=self.meter_provider,
        )
        return _Spans(info.name, tracer, meter)


class _Spans:
    def __init__(
        self, service: str, tracer: trace.Tracer, meter: metrics.Meter
    ) -> None:
        self._service = service
        self._tracer = tracer
        self._calls = meter.create_counter("canon.operations")
        self._duration = meter.create_histogram("canon.duration", unit="s")

    def resolved(self, value: object) -> None:
        pass

    @contextmanager
    def span(self, activity: Activity) -> Generator[None, None, None]:
        tags = {
            "service.name": self._service,
            "canon.transport": activity.transport,
            "canon.operation": activity.operation,
        }
        start = perf_counter()
        with self._tracer.start_as_current_span(
            activity.operation,
            attributes=tags,
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            context = span.get_span_context()
            identifiers = (
                log_context(
                    trace_id=trace.format_trace_id(context.trace_id),
                    span_id=trace.format_span_id(context.span_id),
                )
                if context.is_valid
                else nullcontext()
            )
            with identifiers:
                outcome = "success"
                try:
                    yield
                except Failure as exc:
                    outcome = exc.problem.code
                    span.set_status(trace.StatusCode.ERROR)
                    raise
                except asyncio.CancelledError:
                    outcome = "cancelled"
                    raise
                except Exception:
                    outcome = "internal_error"
                    span.set_status(trace.StatusCode.ERROR)
                    raise
                finally:
                    span.set_attribute("canon.outcome", outcome)
                    tags["canon.outcome"] = outcome
                    self._calls.add(1, tags)
                    self._duration.record(perf_counter() - start, tags)
