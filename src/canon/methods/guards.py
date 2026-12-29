from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from inspect import Signature
from typing import Any

from canon.access import Access, Bound, Gate, Junction, Mode, public
from canon.declarations import Feature
from canon.model import DefinitionError

from .handlers import Handler, handler


@dataclass(frozen=True, slots=True)
class Check:
    gate: Gate
    target: Handler
    arguments: tuple[object, ...]


@dataclass(frozen=True, slots=True)
class Branch:
    mode: Mode
    left: Rule
    right: Rule


type Rule = Check | Branch | None


def rules(requirements: tuple[Access, ...], trail: tuple[Gate, ...] = ()) -> Rule:
    rule: Rule = None
    for item in requirements:
        rule = _and(rule, _rule(item, trail))
    return rule


def checks(rule: Rule) -> Iterator[Check]:
    match rule:
        case Check():
            yield rule
        case Branch():
            yield from checks(rule.left)
            yield from checks(rule.right)
        case None:
            return


def _gate(gate: Gate, arguments: tuple[object, ...], trail: tuple[Gate, ...]) -> Rule:
    if gate in trail:
        raise DefinitionError(f"Cyclic gate dependency at {gate.fn}")
    owner = gate.owner
    if not issubclass(owner, Feature):
        raise DefinitionError(f"{owner} must be a Feature")
    requires = owner.requirements
    if gate.requires is not None:
        requires = (*requires, gate.requires)
    before = rules(requires, (*trail, gate))
    target = handler(owner, gate.fn)
    if target.output in (Signature.empty, type(None), Any):
        raise DefinitionError(f"Gate must return bool or a resource: {gate.fn}")
    if len(arguments) > len(target.inputs):
        raise DefinitionError(f"Missing permission argument on {gate.fn}")
    try:
        hash(arguments)
    except TypeError as error:
        raise DefinitionError(
            f"Permission argument must be hashable: {gate.fn}"
        ) from error
    return _and(before, Check(gate, target, arguments))


def _and(left: Rule, right: Rule) -> Rule:
    if left is None:
        return right
    if right is None:
        return left
    return Branch(Mode.ALL, left, right)


def _rule(item: Access, trail: tuple[Gate, ...]) -> Rule:
    if item is public:
        return None
    if isinstance(item, Junction):
        return Branch(item.mode, _rule(item.left, trail), _rule(item.right, trail))
    match item:
        case Bound(gate, argument):
            return _gate(gate, (argument,), trail)
        case Gate() as gate:
            return _gate(gate, (), trail)
        case _:
            raise DefinitionError(f"Expected a gate or public: {item!r}")
