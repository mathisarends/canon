import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from canon import (
    Application,
    BearerToken,
    DefinitionError,
    Feature,
    authenticated,
    contract,
    gate,
    inject,
    permission,
    public,
)
from canon.errors import Failure, NotFound
from canon.execution import Call
from canon.testing import instance


class MissingProject(Exception):
    pass


@dataclass(frozen=True, slots=True)
class User:
    name: str
    expiry: datetime | None = None


@dataclass(frozen=True, slots=True)
class Membership:
    project_id: int
    name: str


@dataclass(frozen=True, slots=True)
class Audit:
    events: list[str]


class Auth(Feature):
    @authenticated(expires_at=lambda user: user.expiry)
    async def signed_in(self, token: BearerToken = inject()) -> User:
        return User(token.value)


class Access(Feature, requires=Auth.signed_in):
    user = inject(User)
    audit = inject(Audit)

    @gate(raises=[NotFound(MissingProject)])
    def member(self, project_id: int) -> Membership:
        self.audit.events.append(self.user.name)
        if project_id < 0:
            raise MissingProject("private")
        return Membership(project_id, self.user.name)

    @permission(requires=member)
    def can(self, action: str, member: Membership = inject()) -> bool:
        self.audit.events.append(action)
        return action == "read" and member.name == "alice"


class Service:
    def __init__(self, member: Membership) -> None:
        self.member = member


class Projects(Feature):
    service = inject(Service)

    @contract(requires=Access.member & (Access.can("write") | Access.can("read")))
    async def get(self) -> str:
        member = self.service.member
        return f"{member.name}:{member.project_id}"


class Broken(Feature):
    @contract(requires=Access.member | public)
    def get(self, member: Membership = inject()) -> int:
        return member.project_id


class Deadlines(Feature):
    @contract(timeout=timedelta(0))
    async def run(self) -> None:
        await asyncio.sleep(0)


async def test_gate_contributes_input_and_shares_resource() -> None:
    audit = Audit([])
    app = Application(Projects, instance(Audit, audit))
    (method,) = app.plan.methods
    assert [param.name for param in method.parameters] == ["project_id"]
    async with app.open() as runtime:
        call = Call(
            runtime,
            method,
            {"project_id": 5},
            context={BearerToken: BearerToken("alice")},
        )
        assert await call.result() == "alice:5"
    assert audit.events == ["alice", "write", "read"]


async def test_gate_override_retains_downstream_rules() -> None:
    audit = Audit([])
    app = Application(Projects, instance(Audit, audit)).override(
        Auth.signed_in.returning(User("bob"))
    )
    async with app.open() as runtime:
        call = Call(runtime, app.plan.methods[0], {"project_id": 7})
        with pytest.raises(Failure) as failure:
            await call.result()
        assert failure.value.problem.status == 403
    assert audit.events == ["bob", "write", "read"]


async def test_domain_failure_does_not_try_another_branch() -> None:
    audit = Audit([])
    app = Application(Projects, instance(Audit, audit)).override(
        Auth.signed_in.returning(User("alice"))
    )
    async with app.open() as runtime:
        call = Call(runtime, app.plan.methods[0], {"project_id": -1})
        with pytest.raises(Failure) as failure:
            await call.result()
        assert failure.value.problem.code == "missing_project"
        assert "private" not in str(failure.value)
    assert audit.events == ["alice"]


async def test_no_token_fails_closed() -> None:
    app = Application(Projects, instance(Audit, Audit([])))
    async with app.open() as runtime:
        call = Call(runtime, app.plan.methods[0], {"project_id": 3})
        with pytest.raises(Failure) as failure:
            await call.result()
        assert failure.value.problem.status == 401


async def test_expired_principal() -> None:
    expired = User("alice", datetime(2000, 1, 1, tzinfo=UTC))
    app = Application(Projects, instance(Audit, Audit([]))).override(
        Auth.signed_in.returning(expired)
    )
    async with app.open() as runtime:
        call = Call(runtime, app.plan.methods[0], {"project_id": 3})
        with pytest.raises(Failure) as failure:
            await call.result()
        assert failure.value.problem.code == "credentials_expired"


def test_rejects_conditional_dependencies() -> None:
    app = Application(Broken, instance(Audit, Audit([])))
    with pytest.raises(DefinitionError, match=r"Unavailable.*Membership"):
        _ = app.plan


async def test_contract_deadline() -> None:
    app = Application(Deadlines)
    async with app.open() as runtime:
        call = Call(runtime, app.plan.methods[0], {})
        with pytest.raises(Failure) as failure:
            await call.result()
        assert failure.value.problem.status == 504
