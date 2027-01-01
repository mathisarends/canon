import asyncio
import importlib
import re
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import httpx
import pytest

from canon.cli import main
from canon.contracts import Manifest, export
from canon.generation import generate
from canon.integrations.fastapi import create_app
from tests.fixtures.live import serve
from tests.fixtures.sdk import app


async def test_generated_client_against_asgi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = Manifest.model_validate_json(export(app).render())
    package = tmp_path / "example_client"
    generate(document, package, language="python")
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    sdk = importlib.import_module("example_client")
    api = create_app(app)
    transport = httpx.ASGITransport(app=api)
    project_id = UUID(int=1)
    async with (
        api.router.lifespan_context(api),
        sdk.BrowserplaneClient("http://test", transport=transport) as client,
    ):
        projects = client.workspace.projects
        first = await projects.create(project_id=project_id, display_name="Example")
        assert first.description == "default"
        assert first.project_id == project_id
        assert first.created_at == datetime(2026, 1, 1, tzinfo=UTC)
        assert first.price == Decimal("3.01")
        assert first.status is sdk.models.Status.OPEN
        second = await projects.create(
            project_id=project_id, display_name="Example", description=None
        )
        assert second.description is None
        assert (
            await projects.rename(display_name="New", trace_key="test", owner_id=3)
            == "New:test:3"
        )
        with pytest.raises(sdk.ProjectLimitReached) as failure:
            await projects.create(project_id=project_id, display_name="full")
        assert failure.value.data.limit == 3
        assert [event async for event in projects.events()] == [1, 2]
        start, finish = [item async for item in projects.changes()]
        assert start.worker_id == 42
        assert finish.item_count == 5
        assert finish.result_name == "final"
        payload = {
            "panels": [{"panel_id": 1, "zoom": 1.25, "future": None}],
            "schemaVersion": 2,
            "schema_version": "extension",
            "metadata": {"custom_key": [True, "value"]},
        }
        layout = sdk.models.Layout.model_validate(payload)
        saved = await projects.save_layout(layout=layout)
        assert saved.schemaVersion == 2
        assert saved.model_dump(mode="json", by_alias=True) == payload
        assert await projects.upload(file=b"\xff\x00") == 2
        assert await projects.file() == b"\xff\x00"
        async with projects.stream_file() as response:
            assert response.headers["content-type"] == "application/octet-stream"
            assert await response.aread() == b"\xff\x00"
        assert response.is_closed
        assert await projects.list() == []
        assert not hasattr(projects, "secret_tool")


async def test_live_sockets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    generate(export(app), tmp_path / "live_sdk", language="python")
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    sdk = importlib.import_module("live_sdk")
    async with serve(app) as base_url, sdk.BrowserplaneClient(base_url) as client:
        projects = client.workspace.projects
        assert await projects.count(limit=7) == 7
        assert await projects.count() == 2
        assert [event async for event in projects.messages()] == ["hello"]
        async with projects.terminal() as terminal:
            await terminal.send(32)
            assert await anext(aiter(terminal)) == "32"
        assert [event async for event in projects.events()] == [1, 2]


async def test_live_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    document = Manifest.model_validate_json(export(app).render())
    generate(document, tmp_path / "session_sdk", language="python")
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    sdk = importlib.import_module("session_sdk")
    async with (
        asyncio.timeout(10),
        serve(app) as base_url,
        sdk.BrowserplaneClient(base_url) as client,
        client.browser.connect(browser_id=7) as browser,
    ):
        assert not hasattr(client.browser, "identify")
        assert await browser.keyboard.target() == 7
        timeout = sdk.RequestOptions(timeout=timedelta(milliseconds=20))
        with pytest.raises(TimeoutError):
            await browser.identify(seq=1, options=timeout)
        async with browser.events() as events:
            assert await anext(events) == 7
            slow = asyncio.create_task(browser.identify(seq=1))
            fast = await browser.identify(seq=2)
            connection = fast.split(":")[0]
            assert fast == f"{connection}:2"
            assert await anext(events) == 42
            assert await slow == f"{connection}:1"
            with pytest.raises(sdk.ProjectLimitReached) as failure:
                await browser.fail()
            assert failure.value.data.limit == 3
        assert await browser.identify(seq=3) == f"{connection}:3"
        with pytest.raises(sdk.ApiError) as denied:
            await browser.identify(seq=-1)
        assert denied.value.status == 403
        async with client.browser.connect(browser_id=9) as other:
            assert await other.keyboard.target() == 9
            assert await other.identify(seq=0) != f"{connection}:0"
            async with other.events() as pending:
                assert await anext(pending) == 9
                result = asyncio.create_task(other.identify(seq=1))
                with pytest.raises(sdk.InterruptedStreamError):
                    await other.disconnect()
                with pytest.raises(sdk.InterruptedStreamError):
                    await result
                with pytest.raises(sdk.InterruptedStreamError):
                    await anext(pending)
        assert await browser.identify(seq=0) == f"{connection}:0"
    with pytest.raises(sdk.InterruptedStreamError):
        await browser.identify(seq=0)


def test_offline_generation_and_drift(tmp_path: Path) -> None:
    contract = tmp_path / "canon.json"
    contract.write_text(export(app).render(), encoding="utf-8")
    target = tmp_path / "sdk"
    args = [
        "generate",
        "--language",
        "python",
        "--output",
        str(target),
        "--contract",
        str(contract),
        "--standalone",
    ]
    assert main([*args, "--check"]) == 1
    assert not target.exists()
    assert main(args) == 0
    assert main([*args, "--check"]) == 0
    generated = target / "src" / "browserplane_client" / "client.py"
    for source in generated.parent.rglob("*.py"):
        assert not re.search(r"(from|import) canon\b", source.read_text("utf-8"))
    assert (target / "pyproject.toml").is_file()
    generated.write_text("changed", encoding="utf-8")
    assert main([*args, "--check"]) == 1
    assert generated.read_text(encoding="utf-8") == "changed"
