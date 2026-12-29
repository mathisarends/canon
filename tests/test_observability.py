import asyncio
import json
import logging
import re
from io import StringIO

import pytest
import structlog
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import BaseModel, SecretBytes, SecretStr

from canon import Application, Feature, Worker, contract, inject
from canon.errors import Failure, NotFound
from canon.execution import Call
from canon.integrations.logging import Logging, Redaction
from canon.integrations.telemetry import Telemetry
from canon.logging import log_context, register_secrets
from canon.testing import instance


class Secrets(BaseModel):
    connection: SecretStr


class Probe(Feature):
    @contract(raises=[NotFound(LookupError)])
    def check(self, key: str) -> str:
        if key == "missing":
            raise LookupError("invisible")
        return key


class Agent(Worker):
    config = inject(Secrets)

    async def run(self) -> None:
        logging.getLogger("agent").info(
            "using %s", self.config.connection.get_secret_value()
        )


def test_standalone_redaction_and_cleanup() -> None:
    stream = StringIO()
    redaction = Redaction(
        secret_source=lambda: [SecretStr("dynamic")],
        patterns=[re.compile("custom-[0-9]+")],
    )
    logs = Logging(redaction=redaction, stream=stream)
    root = logging.getLogger()
    before = tuple(root.handlers)
    with logs.activate("migration"), log_context(run_id=123):
        register_secrets(SecretBytes(b"hidden"))
        root.info(
            "dynamic hidden custom-431 Bearer xyz",
            extra={"nested": {"access_token": "sensitive"}},
        )
    assert tuple(root.handlers) == before
    line = json.loads(stream.getvalue())
    assert line["event"] == "[REDACTED] [REDACTED] [REDACTED] Bearer [REDACTED]"
    assert line["run_id"] == 123
    assert line["service"] == "migration"
    assert line["nested"]["access_token"] == "[REDACTED]"


def test_structlog_uses_same_redaction_and_context() -> None:
    stream = StringIO()
    logs = Logging(stream=stream)
    before = structlog.is_configured()
    with logs.activate("test"), log_context(request_id=123):
        structlog.get_logger("client").info("sent", password="secret", count=3)
    record = json.loads(stream.getvalue())
    assert record["event"] == "sent"
    assert record["request_id"] == 123
    assert record["password"] == "[REDACTED]"
    assert record["count"] == 3
    assert structlog.is_configured() is before


def test_secret_source_fails_closed() -> None:
    def unavailable() -> list[SecretStr]:
        raise LookupError("no vault")

    stream = StringIO()
    logs = Logging(stream=stream, redaction=Redaction(secret_source=unavailable))
    with logs.activate("admin"):
        logging.getLogger("admin").error("private")
    assert json.loads(stream.getvalue()) == {"event": "[REDACTED]"}


async def test_worker_traces_and_removes_injected_secrets() -> None:
    stream = StringIO()
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    app = Application(
        Logging(level=logging.DEBUG, stream=stream),
        Telemetry(tracer_provider=provider),
        instance(Secrets, Secrets(connection=SecretStr("postgres://private"))),
        Agent,
        name="runner",
    )
    await app.run()
    assert "private" not in stream.getvalue()
    records = [json.loads(line) for line in stream.getvalue().splitlines()]
    records = [row for row in records if row["logger"] in {"agent", "canon"}]
    assert records[0]["event"] == "using [REDACTED]"
    assert records[-1]["outcome"] == "success"
    assert records[-1]["trace_id"] == records[0]["trace_id"]
    startup, span, shutdown = exporter.get_finished_spans()
    assert startup.name == "application.startup"
    assert shutdown.name == "application.shutdown"
    assert records[-1]["worker"] == "Agent"
    assert records[-1]["job"] == "run"
    assert span.name == "Agent.run"
    assert span.attributes is not None
    assert span.attributes["canon.outcome"] == "success"


async def test_exclude_success_keeps_failures_without_arguments() -> None:
    stream = StringIO()
    app = Application(Logging(exclude_success=[Probe.check], stream=stream), Probe)
    async with app.open() as runtime:
        (method,) = app.plan.methods
        ok = Call(runtime, method, {"key": "private"})
        assert await ok.result() == "private"
        assert not stream.getvalue()
        fail = Call(runtime, method, {"key": "missing"})
        with pytest.raises(Failure):
            await fail.result()
    record = json.loads(stream.getvalue())
    assert record["outcome"] == "lookup"
    assert record["level"] == "warning"
    assert "invisible" not in stream.getvalue()


async def test_concurrent_contexts_are_isolated() -> None:
    async def log(index: int) -> str:
        stream = StringIO()
        logs = Logging(stream=stream)
        with logs.activate(str(index)), log_context(worker=index):
            await asyncio.sleep(0)
            logging.getLogger("test").info("ready")
        return stream.getvalue()

    first, second = await asyncio.gather(log(1), log(2))
    assert json.loads(first)["worker"] == 1
    assert json.loads(second)["worker"] == 2
