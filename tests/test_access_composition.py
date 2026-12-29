from dataclasses import dataclass

import pytest

from canon import (
    Application,
    DefinitionError,
    Feature,
    contract,
    gate,
    inject,
    permission,
)
from canon.errors import Failure
from canon.execution import Call


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: int


class Guards(Feature):
    @gate()
    def left(self) -> Principal:
        return Principal(1)

    @gate()
    def right(self) -> Principal:
        return Principal(2)

    @gate()
    def never(self) -> bool:
        return False

    @permission()
    def action(self, names: list[str]) -> bool:
        return bool(names)


class Left(Feature, requires=Guards.left):
    pass


class Right(Feature, requires=Guards.never):
    pass


class Both(Left, Right):
    @contract()
    def access(self, principal: Principal = inject()) -> int:
        return principal.user_id


class Ambiguous(Feature, requires=Guards.left & Guards.right):
    @contract()
    def access(self, principal: Principal = inject()) -> int:
        return principal.user_id


class Alternative(Feature, requires=Guards.left | Guards.right):
    @contract()
    def access(self, principal: Principal = inject()) -> int:
        return principal.user_id


class Illegal(Feature, requires=Guards.action(["read"])):
    @contract()
    def access(self) -> bool:
        return True


async def test_multiple_parents_require_all_checks() -> None:
    app = Application(Both)
    async with app.open() as runtime:
        with pytest.raises(Failure) as denied:
            await Call(runtime, app.plan.methods[0], {}).result()
        assert denied.value.problem.status == 403


def test_two_resources_on_same_path_are_ambiguous() -> None:
    with pytest.raises(DefinitionError, match=r"Ambiguous.*Principal"):
        _ = Application(Ambiguous).plan


async def test_mutually_exclusive_resource_producers() -> None:
    app = Application(Alternative)
    async with app.open() as runtime:
        assert await Call(runtime, app.plan.methods[0], {}).result() == 1


def test_permission_values_must_be_cacheable() -> None:
    with pytest.raises(DefinitionError, match="hashable"):
        _ = Application(Illegal).plan
