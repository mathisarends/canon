import json
import sys
from pathlib import Path

import pytest

from canon.cli import main


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    monkeypatch.delitem(sys.modules, "cli_app", raising=False)
    (tmp_path / "cli_app.py").write_text(
        """
from canon import Application, Feature, Worker, public
from canon.integrations import http

class Health(Feature, requires=public):
    @http.get("/health")
    def ready(self) -> bool:
        return True

class Once(Worker):
    async def run(self) -> None:
        print("worker ran")

api = Application(Health, name="service")
worker = Application(Once)
""",
        encoding="utf-8",
    )
    (tmp_path / "canon.toml").write_text(
        '[applications]\napi = "cli_app:api"\nworker = "cli_app:worker"\n',
        encoding="utf-8",
    )
    return tmp_path


def test_run_selected_process(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["run", "worker"]) == 0
    assert capsys.readouterr().out == "worker ran\n"


def test_reject_ambiguous_cli_target(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["serve"]) == 1
    assert "Select an application" in capsys.readouterr().err


def test_check_every_application(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["check", "--format", "json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["applications"] == ["api", "worker"]
    assert not result["errors"]


def test_export_contract_and_openapi(workspace: Path) -> None:
    assert main(["export", "api"]) == 0
    document = json.loads((workspace / "canon.json").read_text(encoding="utf-8"))
    assert document["methods"][0]["name"] == "health.ready"
    assert (
        main(["export", "cli_app:api", "--format", "openapi", "-o", "schema.json"]) == 0
    )
    schema = json.loads((workspace / "schema.json").read_text(encoding="utf-8"))
    assert "/health" in schema["paths"]


def test_sole_alias_is_implicit(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (workspace / "canon.toml").write_text(
        '[applications]\napi = "cli_app:api"\n', encoding="utf-8"
    )
    assert main(["export", "-o", "-"]) == 0
    assert json.loads(capsys.readouterr().out)["application"]["name"] == "service"
