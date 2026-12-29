import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from canon.contracts import export
from canon.generation import generate
from tests.fixtures.sdk import app

_USAGE = """
from typing import assert_type
from uuid import UUID
from browserplane_client import BrowserplaneClient, ProjectLimitReached, models

async def use(client: BrowserplaneClient, project_id: UUID) -> None:
    projects = client.workspace.projects
    try:
        project = await projects.create(project_id=project_id, display_name="Test")
        assert_type(project, models.Project)
        assert_type(project.project_id, UUID)
        assert_type(project.status, models.Status)
        assert_type(await projects.list(), list[models.Project])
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


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        check_python(Path(folder) / "python")


if __name__ == "__main__":
    main()
