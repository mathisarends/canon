from collections.abc import Callable, Iterator
from dataclasses import dataclass
from inspect import Parameter, isfunction
from typing import Any, get_origin

from canon.channels import Channel
from canon.injection import Reference, source_of
from canon.model import DefinitionError, signature


@dataclass(frozen=True, slots=True)
class Field:
    name: str
    source: Reference


@dataclass(frozen=True, slots=True)
class Handler:
    owner: type[Any]
    fn: Callable[..., Any]
    fields: tuple[Field, ...]
    injected: tuple[Field, ...]
    inputs: tuple[Parameter, ...]
    output: Any
    channel: Parameter | None

    @property
    def dependencies(self) -> Iterator[Any]:
        for field in (*self.fields, *self.injected):
            yield source_of(field.source)


def functions(owner: type) -> Iterator[Callable[..., Any]]:
    for name, value in _attributes(owner):
        if not name.startswith("_") and isfunction(value):
            yield value


def handler(owner: type, fn: Callable[..., Any]) -> Handler:
    sig = signature(fn)
    params = list(sig.parameters.values())
    if not params or params[0].name != "self":
        raise DefinitionError(f"Expected an instance method: {fn}")
    injected: list[Field] = []
    inputs: list[Parameter] = []
    channel = None
    for param in params[1:]:
        _validate(param, fn)
        if isinstance(param.default, Reference):
            injected.append(Field(param.name, Reference(param.annotation)))
        elif get_origin(param.annotation) is Channel:
            if channel is not None:
                raise DefinitionError(f"Multiple channels on {fn}")
            channel = param
        else:
            inputs.append(param.replace(kind=Parameter.KEYWORD_ONLY))
    fields = _fields(owner)
    return Handler(
        owner,
        fn,
        fields,
        tuple(injected),
        tuple(inputs),
        sig.return_annotation,
        channel,
    )


def _fields(owner: type) -> tuple[Field, ...]:
    fields: list[Field] = []
    for name, value in _attributes(owner):
        if isinstance(value, Reference):
            if source_of(value) is None:
                raise DefinitionError(f"Use inject(Type) for {owner.__name__}.{name}")
            fields.append(Field(name, value))
    return tuple(fields)


def _attributes(owner: type) -> Iterator[tuple[str, object]]:
    values: dict[str, object] = {}
    for cls in reversed(owner.__mro__):
        values.update(vars(cls))
    yield from values.items()


def _validate(param: Parameter, fn: Callable[..., Any]) -> None:
    if param.annotation is Parameter.empty:
        raise DefinitionError(f"Missing annotation on {fn}: {param.name}")
    if param.kind not in (Parameter.POSITIONAL_OR_KEYWORD, Parameter.KEYWORD_ONLY):
        raise DefinitionError(f"Expected named parameters on {fn}")
    if isinstance(param.default, Reference) and source_of(param.default) is not None:
        raise DefinitionError(f"Use {param.name}: Type = inject() on {fn}")
