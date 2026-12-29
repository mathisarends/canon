from collections.abc import Iterable
from typing import Any

from dishka import Scope

from canon.access import BearerToken, Gate, Mode, Override
from canon.declarations import Kind
from canon.injection import Reference, source_of
from canon.lifecycle import Integration
from canon.methods import Method
from canon.methods.guards import Branch, Check, Rule, checks
from canon.model import DefinitionError

from . import Boundary, Graph


def context_types(methods: Iterable[Method]) -> dict[Any, Scope]:
    keys: dict[Any, Scope] = {BearerToken: Scope.REQUEST}
    for method in methods:
        for binding in method.bindings:
            for key in binding.context:
                keys[key] = Scope.REQUEST
        for item in method.checks:
            if item.target.output is not bool:
                keys.setdefault(item.target.output, Scope.REQUEST)
        for item in checks(method.handshake):
            if item.target.output is not bool:
                keys[item.target.output] = Scope.SESSION
    return keys


def validate_methods(
    graph: Graph,
    methods: tuple[Method, ...],
    overrides: tuple[Override, ...],
    *,
    integrations: tuple[Integration, ...],
) -> None:
    replaced = {item.gate for item in overrides}
    known: set[Gate] = set()
    for method in methods:
        known.update(item.gate for item in method.checks)
        admitted = _validate(graph, method, replaced)
        for integration in integrations:
            integration.validate_admission(graph, method.kind, admitted)
    if replaced - known:
        raise DefinitionError("A gate override does not belong to this application")


def _validate(graph: Graph, method: Method, replaced: set[Gate]) -> Boundary:
    available: frozenset[Any] = frozenset({BearerToken})
    if method.bindings:
        common = set(method.bindings[0].context)
        for binding in method.bindings[1:]:
            common.intersection_update(binding.context)
        available |= common
    boundary = Boundary(method.name, Scope.REQUEST, available, session=frozenset())
    _resources(Branch(Mode.ALL, method.handshake, method.access), method.name)
    admitted = _path(graph, method.handshake, boundary, replaced=replaced)
    boundary = Boundary(method.name, Scope.REQUEST, admitted, session=admitted)
    guaranteed = _path(graph, method.access, boundary, replaced=replaced)
    scope = Scope.REQUEST if method.kind == Kind.METHOD else Scope.SESSION
    for key in method.target.dependencies:
        if key in guaranteed:
            continue
        graph.require(key, Boundary(method.name, scope, guaranteed, session=admitted))
    timeout = method.contract.timeout
    if isinstance(timeout, Reference):
        graph.require(source_of(timeout), Boundary(method.name, Scope.APP))
    return Boundary(method.name, Scope.REQUEST, guaranteed, session=admitted)


type _Producer = tuple[Gate, tuple[object, ...]]


def _resources(rule: Rule, method: str) -> dict[Any, set[_Producer]]:
    match rule:
        case None:
            return {}
        case Check():
            if rule.target.output is bool:
                return {}
            return {rule.target.output: {(rule.gate, rule.arguments)}}
        case Branch():
            left = _resources(rule.left, method)
            right = _resources(rule.right, method)
            for key, sources in right.items():
                if rule.mode == Mode.ALL and key in left and left[key] != sources:
                    raise DefinitionError(f"Ambiguous gate resource {key} on {method}")
                left.setdefault(key, set()).update(sources)
            return left


def _path(
    graph: Graph, rule: Rule, boundary: Boundary, *, replaced: set[Gate]
) -> frozenset[Any]:
    match rule:
        case None:
            return boundary.available
        case Check():
            target = rule.target
            if rule.gate not in replaced:
                for key in target.dependencies:
                    graph.require(key, boundary)
            if target.output is bool:
                return boundary.available
            return boundary.available | {target.output}
        case Branch():
            left = _path(graph, rule.left, boundary, replaced=replaced)
            if rule.mode == Mode.ANY:
                return left & _path(graph, rule.right, boundary, replaced=replaced)
            more = Boundary(
                boundary.name, boundary.scope, left, session=boundary.session
            )
            return _path(graph, rule.right, more, replaced=replaced)
