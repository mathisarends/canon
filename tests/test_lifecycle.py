from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol

import pytest
from dishka import Provider, Scope
from pydantic_settings import BaseSettings

from canon import (
    Application,
    ApplicationInfo,
    DefinitionError,
    Feature,
    Scoped,
    Shutdown,
    contract,
    inject,
    lifespan,
    startup,
)
from canon.testing import instance


class Repository(Protocol):
    def get(self) -> str: ...


class Connection:
    pass


class SqlRepository:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    def get(self) -> str:
        return "sql"


class FakeRepository:
    def get(self) -> str:
        return "fake"


class Persistence(Provider):
    def __init__(self) -> None:
        super().__init__(scope=Scope.REQUEST)
        self.provide(SqlRepository, provides=Repository)


class Service:
    def __init__(self, repository: Repository) -> None:
        self.repository = repository


class Jobs(Feature):
    service = inject(Service)

    @contract()
    def get(self) -> str:
        return self.service.repository.get()


class Circular:
    def __init__(self, dependency: "Circular") -> None:
        self.dependency = dependency


class Invalid(Feature):
    @contract()
    def run(self, cycle: Circular = inject()) -> None:
        pass


class Config(BaseSettings):
    token: str


@dataclass(frozen=True, slots=True)
class EventLog:
    values: list[str]


@startup
async def announce(
    info: ApplicationInfo = inject(), events: EventLog = inject()
) -> None:
    events.values.append(info.name)


@lifespan
async def observe(events: EventLog = inject()) -> AsyncIterator[None]:
    events.values.append("enter")
    try:
        yield
    finally:
        events.values.append("exit")


@startup
async def fail() -> None:
    raise ValueError("hook failed")


@startup
async def invalid_scope(service: Service = inject()) -> None:
    pass


@startup
async def use_scoped(work: Scoped[Service] = inject()) -> None:
    async with work.open() as service:
        assert service.repository.get() == "sql"


@startup
def read_config(config: Config = inject(), events: EventLog = inject()) -> None:
    events.values.append(config.token)


def test_missing_interface_includes_path() -> None:
    with pytest.raises(DefinitionError, match=r"jobs\.get -> Service -> Repository"):
        _ = Application(Jobs).plan


def test_cycle_includes_origin() -> None:
    with pytest.raises(DefinitionError, match="Circular -> Circular"):
        _ = Application(Invalid).plan


def test_app_dependency_cannot_hold_request() -> None:
    with pytest.raises(DefinitionError, match=r"APP.*REQUEST.*Service"):
        _ = Application(Persistence(), invalid_scope).plan


def test_ambiguous_providers_fail_early() -> None:
    with pytest.raises(DefinitionError, match="Ambiguous providers"):
        _ = Application(Persistence(), Persistence(), Jobs).plan


async def test_nested_dependencies_and_scope_identity() -> None:
    app = Application(Persistence(), Jobs, use_scoped)
    async with app.open() as runtime:
        scoped = await runtime.container.get(Scoped[Service])
        async with scoped.open() as first:
            assert first.repository.get() == "sql"
        async with scoped.open() as second:
            assert first.repository is not second.repository
        assert not runtime.shutdown.requested
    assert runtime.shutdown.requested


async def test_reverse_cleanup_on_startup_failure() -> None:
    events = EventLog([])
    app = Application(
        instance(EventLog, events), observe, announce, fail, name="runner"
    )
    with pytest.raises(ValueError, match="hook failed"):
        async with app.open():
            pytest.fail("startup should have failed")
    assert events.values == ["enter", "runner", "exit"]


async def test_independent_lifetimes() -> None:
    app = Application(name="runner")
    async with app.open() as one, app.open() as two:
        assert await one.container.get(Shutdown) is one.shutdown
        one.shutdown.request()
        assert not two.shutdown.requested


async def test_override_does_not_change_original() -> None:
    app = Application(Persistence(), Jobs)
    other = app.override(instance(Repository, FakeRepository()))
    async with (
        app.open() as production,
        other.open() as fake,
        production.container() as a,
        fake.container() as b,
    ):
        original = await a.get(Service)
        replaced = await b.get(Service)
        assert original.repository.get() == "sql"
        assert replaced.repository.get() == "fake"


def test_rejects_unrelated_override() -> None:
    other = Application(Jobs, Persistence()).override(instance(int, 42))
    with pytest.raises(DefinitionError, match="Ineffective"):
        _ = other.plan


async def test_lazy_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    events = EventLog([])
    app = Application(instance(EventLog, events), read_config)
    assert app.plan.info.name == "application"
    monkeypatch.setenv("TOKEN", "fresh")
    async with app.open():
        assert events.values == ["fresh"]
