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

from canon.access import Mode
from canon.declarations import (
    Binding,
    Contract,
    Feature,
    Kind,
    SessionBinding,
    bindings,
    contract,
    declared,
)
from canon.errors import Error
from canon.model import DefinitionError

from .guards import Branch, Check, Rule, checks, rules
from .handlers import Handler, functions, handler

__all__ = ["Handshake", "Method", "methods"]

_NAME = "__name__"


@dataclass(frozen=True, slots=True)
class Handshake:
    name: str
    path: str
    access: Rule
    parameters: tuple[Parameter, ...]
    errors: tuple[Error, ...]


@dataclass(frozen=True, slots=True)
class Method:
    name: str
    target: Handler
    contract: Contract
    bindings: tuple[Binding, ...]
    kind: Kind
    access: Rule
    session: Handshake | None
    parameters: tuple[Parameter, ...]
    errors: tuple[Error, ...]

    @property
    def output(self) -> Any:
        if self.kind in (Kind.STREAM, Kind.PEER):
            return get_args(self.target.output)[0]
        return self.target.output

    @property
    def handshake(self) -> Rule:
        return self.session.access if self.session else None

    @property
    def checks(self) -> Iterator[Check]:
        yield from checks(self.handshake)
        yield from checks(self.access)


def methods(features: Iterable[type[Feature]]) -> tuple[Method, ...]:
    found: dict[str, Method] = {}
    routes: set[str] = set()
    groups: dict[str, Handshake | None] = {}
    for feature in features:
        for fn in functions(feature):
            spec = declared(fn)
            endpoints = bindings(fn)
            if spec is None and not endpoints:
                continue
            method = _compile(handler(feature, fn), spec or contract(), endpoints)
            if method.name in found:
                raise DefinitionError(f"Duplicate method {method.name}")
            inputs = tuple(param.name for param in method.parameters)
            for binding in method.bindings:
                route = binding.route(method.name, inputs)
                if route in routes:
                    raise DefinitionError(f"Duplicate binding {route}")
                routes.add(route)
                group = binding.group()
                if (
                    group is not None
                    and groups.setdefault(group, method.session) != method.session
                ):
                    raise DefinitionError(f"Conflicting WebSocket session {group}")
            found[method.name] = method
    conflict = routes & groups.keys()
    if conflict:
        raise DefinitionError(f"Duplicate binding {min(conflict)}")
    return tuple(found.values())


def _compile(target: Handler, spec: Contract, endpoints: tuple[Binding, ...]) -> Method:
    owner = cast(type[Feature], target.owner)
    name = _name(owner, spec, target.fn)
    requirements = owner.requirements
    if spec.requires is not None:
        requirements = (*requirements, spec.requires)
    session = next((b for b in endpoints if isinstance(b, SessionBinding)), None)
    if session and len(endpoints) != 1:
        raise DefinitionError(
            f"{name} cannot share a session operation with another binding"
        )
    opening = (session.requires,) if session and session.requires is not None else ()
    if endpoints and not requirements and not opening:
        raise DefinitionError(f"{name} needs an access rule or requires=public")
    access = rules(requirements)
    kind = _kind(target, endpoints)
    handshake = rules(opening)
    combined = Branch(Mode.ALL, handshake, access)
    errors = _errors(combined, (*owner.errors, *spec.raises))
    params = _inputs(target, combined)
    connection = (
        _handshake(session, name, params, access=handshake) if session else None
    )
    return Method(
        name, target, spec, endpoints, kind, access, connection, params, errors
    )


def _handshake(
    binding: SessionBinding,
    name: str,
    parameters: tuple[Parameter, ...],
    *,
    access: Rule,
) -> Handshake:
    path = {p.name: p for p in parameters if "{" + p.name + "}" in binding.path}
    if any(p.default is not Parameter.empty for p in path.values()):
        raise DefinitionError(f"Optional session path parameter on {name}")
    for check in checks(access):
        for param in check.target.inputs[len(check.arguments) :]:
            if param.name not in path:
                raise DefinitionError(
                    f"Missing session path parameter {param.name} on {name}"
                )
    params = tuple(path[key] for key in sorted(path))
    return Handshake(
        name.split(".")[0], binding.path, access, params, _errors(access, ())
    )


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
