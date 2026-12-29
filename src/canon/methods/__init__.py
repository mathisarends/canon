from collections.abc import (
    AsyncGenerator,
    AsyncIterable,
    AsyncIterator,
    Callable,
    Iterable,
    Iterator,
)
from dataclasses import dataclass
from inspect import Parameter, Signature
from typing import Any, cast, get_args, get_origin

from canon.declarations import (
    Binding,
    Contract,
    Feature,
    Kind,
    bindings,
    contract,
    declared,
)
from canon.errors import Error
from canon.model import DefinitionError

from .guards import Check, Rule, checks, rules
from .handlers import Handler, functions, handler

__all__ = ["Method", "methods"]

_NAME = "__name__"


@dataclass(frozen=True, slots=True)
class Method:
    name: str
    target: Handler
    contract: Contract
    bindings: tuple[Binding, ...]
    kind: Kind
    access: Rule
    parameters: tuple[Parameter, ...]
    errors: tuple[Error, ...]

    @property
    def output(self) -> Any:
        if self.kind in (Kind.STREAM, Kind.PEER):
            return get_args(self.target.output)[0]
        return self.target.output

    @property
    def checks(self) -> Iterator[Check]:
        return checks(self.access)


def methods(features: Iterable[type[Feature]]) -> tuple[Method, ...]:
    found: dict[str, Method] = {}
    routes: set[str] = set()
    groups: set[str] = set()
    for feature in features:
        for fn in functions(feature):
            spec = declared(fn)
            endpoints = bindings(fn)
            if spec is None and not endpoints:
                continue
            if spec is None:
                spec = contract()
            method = _compile(handler(feature, fn), spec, endpoints)
            if method.name in found:
                raise DefinitionError(f"Duplicate method {method.name}")
            inputs = tuple(param.name for param in method.parameters)
            for binding in method.bindings:
                route = binding.route(method.name, inputs)
                if route in routes:
                    raise DefinitionError(f"Duplicate binding {route}")
                routes.add(route)
                group = binding.group()
                if group is not None:
                    groups.add(group)
            found[method.name] = method
    conflict = routes & groups
    if conflict:
        raise DefinitionError(f"Duplicate binding {min(conflict)}")
    return tuple(found.values())


def _compile(target: Handler, spec: Contract, endpoints: tuple[Binding, ...]) -> Method:
    owner = cast(type[Feature], target.owner)
    name = _name(owner, spec, target.fn)
    requirements = owner.requirements
    if spec.requires is not None:
        requirements = (*requirements, spec.requires)
    if endpoints and not requirements:
        raise DefinitionError(f"{name} needs an access rule or requires=public")
    access = rules(requirements)
    kind = _kind(target, endpoints)
    errors = _errors(access, (*owner.errors, *spec.raises))
    params = _inputs(target, access)
    return Method(name, target, spec, endpoints, kind, access, params, errors)


def _name(owner: type[Feature], spec: Contract, fn: Callable[..., Any]) -> str:
    local = spec.name if spec.name is not None else getattr(fn, _NAME)
    name = f"{owner.namespace}.{local}"
    if not all(part.isidentifier() for part in name.split(".")):
        raise DefinitionError(f"Invalid operation name {name!r}")
    return name


def _kind(target: Handler, endpoints: tuple[Binding, ...]) -> Kind:
    if target.output is Signature.empty:
        raise DefinitionError(f"Missing return annotation on {target.fn}")
    kind = endpoints[0].kind if endpoints else Kind.METHOD
    if any(item.kind != kind for item in endpoints):
        raise DefinitionError(f"Incompatible bindings on {target.fn}")
    if (kind == Kind.CHANNEL) != (target.channel is not None):
        raise DefinitionError(f"Expected a matching Channel binding on {target.fn}")
    if kind == Kind.CHANNEL and target.output is not type(None):
        raise DefinitionError(f"Channel handler must return None: {target.fn}")
    stream = get_origin(target.output) in (AsyncIterator, AsyncGenerator, AsyncIterable)
    if stream != (kind in (Kind.STREAM, Kind.PEER)):
        raise DefinitionError(f"Expected a matching stream binding on {target.fn}")
    return kind


def _inputs(target: Handler, access: Rule) -> tuple[Parameter, ...]:
    inputs: dict[str, Parameter] = {}
    for check in checks(access):
        for param in check.target.inputs[len(check.arguments) :]:
            _merge(inputs, param)
    for param in target.inputs:
        _merge(inputs, param)
    return tuple(inputs.values())


def _merge(inputs: dict[str, Parameter], param: Parameter) -> None:
    if inputs.setdefault(param.name, param) != param:
        raise DefinitionError(f"Conflicting declarations for {param.name}")


def _errors(access: Rule, declared_errors: tuple[Error, ...]) -> tuple[Error, ...]:
    catalog: dict[type[Exception], Error] = {}
    codes: dict[str, type[Exception]] = {}
    items = list(declared_errors)
    for check in checks(access):
        items.extend(check.gate.raises)
        owner = cast(type[Feature], check.gate.owner)
        items.extend(owner.errors)
        if check.gate.denied is not None:
            items.append(check.gate.denied)
    for error in items:
        for cls in error.exceptions:
            code = error.describe(cls).code
            if (
                catalog.setdefault(cls, error) is not error
                or codes.setdefault(code, cls) != cls
            ):
                raise DefinitionError(f"Conflicting error contract {code}")
    return tuple(dict.fromkeys(items))
