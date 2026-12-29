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
