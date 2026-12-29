from dataclasses import dataclass
from datetime import timedelta

import pytest
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings

from canon import Application, Feature, contract, inject
from canon.execution import Call
from canon.testing import instance


class Credentials(BaseSettings):
    canon_demo_secret: SecretStr


class Service:
    def __init__(self, config: Credentials) -> None:
        self.config = config


class Jobs(Feature):
    service = inject(Service)

    @contract()
    def ready(self) -> bool:
        return bool(self.service.config.canon_demo_secret.get_secret_value())


@dataclass(frozen=True, slots=True)
class Paths:
    path: str
    target: str
    read: timedelta


class PathsFeature(Feature):
    source = inject(Paths)
    current = source.path
    destination = source.target

    @contract(timeout=source.read)
    async def copy(self) -> str:
        return f"{self.current} -> {self.destination}"


async def test_nested_settings_resolve_before_first_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CANON_DEMO_SECRET", raising=False)
    app = Application(Jobs)
    (method,) = app.plan.methods
    with pytest.raises(ValidationError, match="canon_demo_secret"):
        async with app.open():
            pytest.fail("The missing setting must be caught before accepting traffic")
    monkeypatch.setenv("CANON_DEMO_SECRET", "available")
    async with app.open() as runtime:
        monkeypatch.delenv("CANON_DEMO_SECRET")
        call = Call(runtime, method, {})
        assert await call.result() is True


async def test_declarative_references_support_ordinary_field_names() -> None:
    paths = Paths("old", "new", timedelta(seconds=5))
    app = Application(PathsFeature, instance(Paths, paths))
    async with app.open() as runtime:
        call = Call(runtime, app.plan.methods[0], {})
        assert await call.result() == "old -> new"
