import json
from pathlib import Path

from canon import Application, Feature, public
from canon.cli import main
from canon.contracts import export
from canon.generation import generate
from canon.integrations import http
from tests.fixtures.sdk import app


def test_offline_browser_package(tmp_path: Path) -> None:
    source = tmp_path / "canon.json"
    source.write_text(export(app).render(), encoding="utf-8")
    target = tmp_path / "client"
    args = [
        "generate",
        "--contract",
        str(source),
        "--language",
        "typescript",
        "--output",
        str(target),
        "--standalone",
    ]
    assert main(args) == 0
    assert main([*args, "--check"]) == 0
    meta = json.loads((target / "package.json").read_text(encoding="utf-8"))
    assert meta["name"] == "browserplane-client"
    assert "dependencies" not in meta
    client = (target / "src/client.ts").read_text(encoding="utf-8")
    assert "secretTool" not in client
    assert "displayName: string" in client
    assert '"display_name": input.displayName' in client
    assert "description?: string | null | undefined" in client
    assert "sockets.channel(" in client
    assert "connectViewer(" in client


class Health(Feature, requires=public):
    @http.get("/ready")
    def ready(self) -> bool:
        return True


def test_source_generation_without_socket_bindings(tmp_path: Path) -> None:
    manifest = export(Application(Health))
    result = generate(manifest, tmp_path, language="typescript")
    assert result.changed
    assert (tmp_path / "index.ts").exists()
    assert not (tmp_path / "package.json").exists()
    assert not (tmp_path / "transport/sockets.ts").exists()
    assert not generate(manifest, tmp_path, language="typescript", check=True).changed
