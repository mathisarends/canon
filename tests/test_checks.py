import json
from pathlib import Path
from typing import Protocol

import pytest

from canon import Application, Feature, contract, inject
from canon.checks import analyze
from canon.cli import main
from canon.errors import NotFound
from canon.testing import instance


class Missing(Exception):
    pass


class Repository(Protocol):
    def load(self) -> str: ...


class Data:
    def load(self) -> str:
        raise Missing


class Queries(Feature):
    data = inject(Data)

    @contract()
    def read(self) -> str:
        return self.data.load()

    @contract(raises=[NotFound(Missing)])
    def declared(self) -> str:
        return self.data.load()

    @contract()
    def caught(self) -> str:
        try:
            return self.data.load()
        except Missing:
            return ""


class AbstractQueries(Feature):
    repo = inject(Repository)

    @contract()
    def read(self) -> str:
        return self.repo.load()


def test_follows_concrete_calls_and_respects_caught_errors() -> None:
    findings = analyze(Application(Queries))
    assert len(findings) == 1
    assert findings[0].operation == "queries.read"
    assert findings[0].code == "CAN001"
    assert "Missing" in findings[0].message


def test_reports_dynamic_dispatch_separately() -> None:
    app = Application(AbstractQueries, instance(Repository, Data()))
    findings = analyze(app)
    assert [item.code for item in findings] == ["CAN003"]


def test_cli_suppressions_have_reasons_and_safe_fixes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "suppressed_case.py"
    source.write_text(
        """
from canon import Application, Feature, contract

class Demo(Feature):
    @contract()
    def submit(self) -> str:
        # canon: ignore[CAN001] -- Unused directive to remove.
        value = "example"
        if value:
            # canon: ignore[CAN001] -- Local failure.
            raise LookupError
        return value

app = Application(Demo)
""",
        encoding="utf-8",
    )
    args = ["check", "--app", "suppressed_case:app", "--format", "json"]
    assert main(args) == 1
    output = json.loads(capsys.readouterr().out)
    assert [item["code"] for item in output["errors"]] == ["CAN004"]
    assert main([*args, "--fix"]) == 0
    code = source.read_text(encoding="utf-8")
    assert "Unused directive" not in code
    assert "Local failure." in code
