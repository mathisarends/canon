import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from canon.contracts import export
from canon.generation import generate
from tests.fixtures.live import serve
from tests.fixtures.sdk import app

_USAGE = """
from typing import assert_type
import httpx
from uuid import UUID
from browserplane_client import BrowserplaneClient, BrowserSession, ProjectLimitReached, models

async def use(client: BrowserplaneClient, project_id: UUID) -> None:
    async with client.browser.connect(browser_id=3) as browser:
        assert_type(browser, BrowserSession)
        assert_type(await browser.keyboard.target(), int)
        assert_type(await browser.identify(seq=0), str)
        async with browser.events() as events:
            assert_type(await anext(events), int)
    projects = client.workspace.projects
    try:
        project = await projects.create(project_id=project_id, display_name="Test")
        assert_type(project, models.Project)
        assert_type(project.project_id, UUID)
        assert_type(project.status, models.Status)
        assert_type(await projects.list(), list[models.Project])
        layout = models.Layout.model_validate({"panels": [], "schemaVersion": 2, "extension": True})
        assert_type(layout.schemaVersion, int)
        assert_type(await projects.save_layout(layout=layout), models.Layout)
        async with projects.stream_file() as response:
            assert_type(response, httpx.Response)
        async for message in projects.messages():
            assert_type(message, str)
        async with projects.terminal() as channel:
            await channel.send(10)
            async for text in channel:
                assert_type(text, str)
    except ProjectLimitReached as error:
        assert_type(error.data.limit, int)
"""


def check_python(target: Path) -> None:
    generate(export(app), target, language="python", standalone=True)
    (target / "src" / "usage.py").write_text(_USAGE, encoding="utf-8")
    config = {
        "venvPath": str(Path(sys.prefix).parent),
        "venv": Path(sys.prefix).name,
        "typeCheckingMode": "strict",
        "pythonVersion": "3.12",
        "include": ["src"],
    }
    (target / "pyrightconfig.json").write_text(json.dumps(config), encoding="utf-8")
    ty = shutil.which("ty")
    pyright = shutil.which("pyright")
    if not ty or not pyright:
        raise RuntimeError("Install the development dependencies")
    subprocess.run(
        [ty, "check", "--python", sys.prefix, "--error-on-warning"],
        cwd=target,
        check=True,
    )
    subprocess.run([pyright, "--project", "."], cwd=target, check=True)


def check_typescript(target: Path) -> None:
    generate(export(app), target, language="typescript", standalone=True)
    source = Path(__file__).parent / "typescript" / "consumer.ts"
    shutil.copyfile(source, target / "src" / source.name)
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node is required for the browser SDK test")
    compiler = Path("node_modules/typescript/bin/tsc").resolve()
    subprocess.run([node, str(compiler), "--project", str(target)], check=True)
    asyncio.run(_live_client(target, node))


async def _live_client(target: Path, node: str) -> None:
    async with serve(app) as base_url:
        client = await asyncio.create_subprocess_exec(
            node, str(target / "dist" / "consumer.js"), base_url
        )
        try:
            async with asyncio.timeout(30):
                assert await client.wait() == 0
        finally:
            if client.returncode is None:
                client.kill()
                await client.wait()


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        check_python(Path(folder) / "python")
        check_typescript(Path(folder) / "typescript")


if __name__ == "__main__":
    main()
