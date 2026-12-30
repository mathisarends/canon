import json
from pathlib import Path

import pytest

from canon import Application, DefinitionError
from canon.cli import main
from canon.contracts import export
from canon.generation import generate
from tests.fixtures.sdk import app


def test_generated_target_drifts_without_mutation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "canon.toml"
    config.write_text(
        """
[applications]
api = "tests.fixtures.sdk:app"

[generate.frontend]
app = "api"
language = "typescript"
output = "sdk"
""",
        encoding="utf-8",
    )
    cli = ["--config", str(config)]
    check = [*cli, "check", "--select", "sdk", "--format", "json"]
    assert main(check) == 1
    findings = json.loads(capsys.readouterr().out)["errors"]
    assert findings
    assert all(item["code"] == "CAN006" for item in findings)
    assert not (tmp_path / "sdk").exists()
    assert main([*cli, "generate", "frontend"]) == 0
    assert main(check) == 0
    capsys.readouterr()
    target = tmp_path / "sdk/client.ts"
    target.write_text("changed", encoding="utf-8")
    assert main([*check, "--fix"]) == 1
    errors = json.loads(capsys.readouterr().out)["errors"]
    assert len(errors) == 1 and errors[0]["path"] == str(target)
    assert target.read_text(encoding="utf-8") == "changed"
    assert main([*cli, "generate"]) == 0
    assert main(check) == 0


def test_prune_only_unmodified_obsolete_files(tmp_path: Path) -> None:
    document = export(app)
    empty = export(Application(name="empty"))
    generate(document, tmp_path, language="typescript")
    obsolete = tmp_path / "transport/sockets.ts"
    original = obsolete.read_bytes()
    readme = tmp_path / "README.md"
    readme.write_text("Mine", encoding="utf-8")
    obsolete.write_text("edited", encoding="utf-8")
    with pytest.raises(DefinitionError, match="local changes"):
        generate(empty, tmp_path, language="typescript")
    assert obsolete.read_text(encoding="utf-8") == "edited"
    obsolete.write_bytes(original)
    assert (
        obsolete in generate(empty, tmp_path, language="typescript", check=True).changed
    )
    assert obsolete.exists()
    generate(empty, tmp_path, language="typescript")
    assert not obsolete.exists()
    assert readme.read_text(encoding="utf-8") == "Mine"


def test_generate_and_check_contracts_alongside_clients(tmp_path: Path) -> None:
    config = tmp_path / "canon.toml"
    config.write_text(
        """
[applications]
api = "tests.fixtures.sdk:app"

[generate.web]
app = "api"
language = "typescript"
output = "sdk"

[generate.contracts]
app = "api"
formats = ["canon", "openapi", "openrpc"]
output = "schema"
""",
        encoding="utf-8",
    )
    cli = ["--config", str(config)]
    schema = tmp_path / "schema"
    assert main([*cli, "generate", "--check"]) == 1
    assert not schema.exists()
    assert main([*cli, "generate"]) == 0
    assert (tmp_path / "sdk/client.ts").is_file()
    assert main([*cli, "generate", "--check"]) == 0
    for name in ("canon", "openapi", "openrpc"):
        output = tmp_path / f"{name}.json"
        assert main([*cli, "export", "api", "--format", name, "-o", str(output)]) == 0
        assert (schema / output.name).read_bytes() == output.read_bytes()
    rpc = schema / "openrpc.json"
    rpc.write_text("changed", encoding="utf-8")
    assert main([*cli, "generate", "contracts", "--check"]) == 1
    assert main([*cli, "check", "--select", "sdk"]) == 1
    assert rpc.read_text(encoding="utf-8") == "changed"
    assert main([*cli, "generate", "contracts"]) == 0
    assert main([*cli, "check", "--select", "sdk"]) == 0


def test_offline_documents_need_no_application_until_openapi(tmp_path: Path) -> None:
    config = tmp_path / "canon.toml"
    contract = tmp_path / "source.json"
    contract.write_text(export(app).render(), encoding="utf-8")
    config.write_text(
        """
[generate.rpc]
app = "unavailable:app"
formats = ["openrpc"]
output = "schema"

[generate.http]
app = "unavailable:app"
formats = ["openapi"]
output = "http"
""",
        encoding="utf-8",
    )
    cli = ["--config", str(config), "generate", "--contract", str(contract)]
    assert main(cli) == 1
    assert not (tmp_path / "schema").exists()
    assert main([*cli, "rpc"]) == 0
    assert (tmp_path / "schema/openrpc.json").is_file()


def test_unrelated_or_escaping_paths_are_rejected(tmp_path: Path) -> None:
    target = tmp_path / "user"
    target.mkdir()
    existing = target / "package.json"
    existing.write_text("mine", encoding="utf-8")
    with pytest.raises(DefinitionError, match="unrelated"):
        generate(export(app), target, language="typescript", standalone=True)
    assert existing.read_text(encoding="utf-8") == "mine"
    assert not (target / "src").exists()
    (target / ".canon-files.json").write_text('{"../unrelated": "0"}', encoding="utf-8")
    with pytest.raises(DefinitionError, match="Unexpected generated"):
        generate(export(app), target, language="typescript")
