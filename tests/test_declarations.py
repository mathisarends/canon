from dataclasses import dataclass
from datetime import timedelta
from typing import assert_type

import pytest

from canon import DefinitionError, Feature, contract, gate, inject, permission
from canon.errors import Conflict, NotFound
from canon.injection import Reference, read
from canon.methods import methods


@dataclass(frozen=True, slots=True)
class Settings:
    interval: timedelta


class JobAccess(Feature):
    @gate()
    def member(self, job_id: int) -> bool:
        return job_id > 0

    @permission(requires=member)
    def can(self, action: str) -> bool:
        return action == "run"


class JobDetails(Feature):
    settings = inject(Settings)

    @contract(requires=JobAccess.can("run"), timeout=settings.interval)
    def run(self, value: Settings = inject()) -> timedelta:
        assert_type(value, Settings)
        return assert_type(self.settings.interval, timedelta)


class LimitReached(Exception):
    def __init__(self, limit: int, secret: str) -> None:
        super().__init__(secret)
        self.limit = limit


@dataclass(frozen=True, slots=True)
class Limit:
    limit: int

    @classmethod
    def from_error(cls, exc: LimitReached) -> "Limit":
        return cls(exc.limit + 1)


def test_reference_is_deferred() -> None:
    reference = inject(Settings)
    assert_type(reference, Settings)
    assert_type(reference.interval, timedelta)
    assert isinstance(reference.interval, Reference)
    assert read(reference.interval, Settings(timedelta(minutes=2))) == timedelta(
        seconds=120
    )
    assert JobDetails.namespace == "job_details"


def test_internal_contract_preserves_signature() -> None:
    (declaration,) = methods([JobDetails])
    assert not declaration.bindings
    assert declaration.name == "job_details.run"
    assert [item.name for item in declaration.parameters] == ["job_id"]
    assert declaration.output is timedelta


def test_public_details_are_projected() -> None:
    error = Conflict(LimitReached, data=Limit)
    problem = error.render(LimitReached(7, "credentials"))
    assert problem.code == "limit_reached"
    assert problem.title == "Limit reached"
    assert problem.status == 409
    assert problem.data == {"limit": 7}


def test_converter_controls_details() -> None:
    error = Conflict(LimitReached, data=Limit.from_error)
    assert error.render(LimitReached(7, "credentials")).data == {"limit": 8}


def test_grouped_errors_have_separate_codes() -> None:
    error = NotFound(KeyError, LookupError)
    assert error.render(KeyError("private")).code == "key"
    assert error.render(LookupError()).code == "lookup"


def test_ambiguous_code_is_rejected() -> None:
    with pytest.raises(DefinitionError, match="code"):
        NotFound(KeyError, IndexError, code="missing")
