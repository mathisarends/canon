import json
from io import StringIO

import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from canon import Application, Feature, public
from canon.integrations import http
from canon.integrations.database import Database
from canon.integrations.httpx import HttpClient
from canon.integrations.logging import Logging
from canon.integrations.telemetry import Telemetry
from tests.fixtures.live import serve


class Health(Feature, requires=public):
    @http.get("/ok")
    def ready(self) -> int:
        return 42


@pytest.fixture
def exporter() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def telemetry(exporter: InMemorySpanExporter) -> Telemetry:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return Telemetry(tracer_provider=provider)


async def test_database_spans_are_local_and_private(
    telemetry: Telemetry, exporter: InMemorySpanExporter
) -> None:
    database = Database("sqlite+aiosqlite://")
    async with Application(telemetry, database).open() as runtime:
        engine = await runtime.container.get(AsyncEngine)
        async with engine.connect() as connection:
            rows = await connection.execute(text("select 'private-sql'"))
            assert rows.scalar_one() == "private-sql"
            with pytest.raises(OperationalError):
                await connection.execute(text("select * from private_missing_table"))
    spans = exporter.get_finished_spans()
    database_spans = [span for span in spans if span.name == "database.query"]
    assert len(database_spans) == 2
    assert database_spans[0].status.is_ok
    assert not database_spans[-1].status.is_ok
    assert all("private" not in span.to_json() for span in spans)
    assert (
        spans[0].name == "application.startup"
        and spans[-1].name == "application.shutdown"
    )


async def test_injected_http_client_owned_by_runtime(
    telemetry: Telemetry, exporter: InMemorySpanExporter
) -> None:
    stream = StringIO()
    async with serve(Application(Health, Logging(stream=stream))) as url:
        async with Application(telemetry, HttpClient(base_url=url)).open() as runtime:
            client = await runtime.container.get(httpx.AsyncClient)
            response = await client.get(
                "/ok?secret=private", headers={"x-request-id": "abc"}
            )
            assert response.json() == 42
        assert client.is_closed
    spans = exporter.get_finished_spans()
    assert [item.name for item in spans] == [
        "application.startup",
        "http.client",
        "application.shutdown",
    ]
    assert all("private" not in span.to_json() for span in spans)
    record = json.loads(stream.getvalue())
    assert record["request_id"] == "abc"
    assert record["operation"] == "health.ready"
