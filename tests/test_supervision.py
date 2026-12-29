import asyncio
import signal
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from canon import Application, Feature, Shutdown, Worker, inject, public
from canon.cli.headless import run
from canon.integrations import http
from canon.integrations.fastapi import create_app
from canon.testing import instance
from tests.fixtures.failure import FailedWorker


class Health(Feature, requires=public):
    @http.get("/ready")
    def ready(self) -> bool:
        return True


class GracefulWorker(Worker):
    shutdown = inject(Shutdown)
    stopped = inject(asyncio.Event)

    async def run(self) -> None:
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        handler(signal.SIGTERM, None)
        await self.shutdown.wait()
        self.stopped.set()


async def test_cli_signals_drain_workers_and_restore_handlers() -> None:
    before = signal.getsignal(signal.SIGTERM)
    stopped = asyncio.Event()
    app = Application(GracefulWorker, instance(asyncio.Event, stopped))
    async with asyncio.timeout(3):
        await run(app)
    assert stopped.is_set()
    assert signal.getsignal(signal.SIGTERM) is before


async def test_worker_failure_blocks_more_requests_until_host_exits() -> None:
    api = create_app(Application(Health, FailedWorker))
    transport = httpx.ASGITransport(app=api)
    async with asyncio.timeout(3):
        with pytest.raises(ValueError, match="background crash"):
            async with (
                api.router.lifespan_context(api),
                httpx.AsyncClient(
                    base_url="http://test", transport=transport
                ) as client,
            ):
                await api.state.canon.shutdown.wait()
                response = await client.get("/ready")
                assert response.status_code == 503
                assert response.json()["code"] == "unavailable"
                assert "background crash" not in response.text


def test_cli_server_stops_after_background_failure() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "canon",
            "serve",
            "tests.fixtures.failure:app",
            "--port",
            "0",
        ],
        cwd=Path(__file__).parents[1],
        check=False,
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == 1
    assert b"Background worker failed" in result.stderr
