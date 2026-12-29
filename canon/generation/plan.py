from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace

from pydantic.json_schema import JsonSchemaValue

from canon.contracts.models import ErrorSpec, Input, Manifest, Operation, Transport
from canon.declarations import Kind
from canon.model import DefinitionError

from .names import camel, pascal, python_name


@dataclass(frozen=True, slots=True)
class Field:
    name: str
    wire: str
    value: JsonSchemaValue
    required: bool
    location: str
    group: str | None = None


@dataclass(frozen=True, slots=True)
class Action:
    method: Operation
    binding: Transport
    fields: tuple[Field, ...]
    stream_download: bool = False

    @property
    def name(self) -> str:
        name = self.method.name.rsplit(".", 1)[-1]
        return f"stream_{name}" if self.stream_download else name

    @property
    def binary_download(self) -> bool:
        return (
            self.binding.transport == "http"
            and self.method.kind == Kind.METHOD
            and self.method.output.get("format") == "binary"
        )

    @property
    def body_key(self) -> str | None:
        body = [item for item in self.method.inputs if item.location == "body"]
        if len(body) == 1 and body[0].embedded:
            return body[0].wire_name
        return None


class Namespace:
    def __init__(self, path: str) -> None:
        self.path = path
        self.children: dict[str, Namespace] = {}
        self.actions: dict[str, Action] = {}

    def add(self, action: Action) -> None:
        parts = action.method.name.split(".")
        if len(parts) < 2:
            raise DefinitionError("A method needs a namespace")
        current = self
        for part in parts[:-1]:
            key = python_name(part)
            if key in current.actions:
                raise DefinitionError(f"Ambiguous namespace {key}")
            if key not in current.children:
                current.children[key] = Namespace(f"{current.path}.{part}")
            current = current.children[key]
        key = python_name(action.name)
        if key in current.children or key in current.actions:
            raise DefinitionError(
                f"Duplicate SDK name {current.path.lstrip('.')}.{key}"
            )
        current.actions[key] = action

    def walk(self) -> Iterator[Namespace]:
        for child in self.children.values():
            yield from child.walk()
            yield child

    @property
    def symbol(self) -> str:
        return pascal(self.path.strip(".")) + "Namespace"


class SDK:
    def __init__(self, manifest: Manifest) -> None:
        self.name = pascal(manifest.application.name) + "Client"
        self.package = python_name(manifest.application.name) + "_client"
        self.schemas = manifest.schemas
        self.root = Namespace("")
        self.errors: dict[str, ErrorSpec] = {}
        self.transports: set[str] = set()
        self._collect(manifest)

    @property
    def sockets(self) -> bool:
        return bool(self.transports.intersection({"ws", "webrtc"}))

    def _collect(self, manifest: Manifest) -> None:
        for operation in manifest.methods:
            binding = _select(operation)
            if binding is None:
                continue
            self.transports.add(binding.transport)
            action = Action(operation, binding, _fields(operation, manifest))
            self.root.add(action)
            if action.binary_download:
                self.root.add(replace(action, stream_download=True))
            for error in operation.errors:
                self.errors[error.code] = error


def allows_extra_fields(shape: JsonSchemaValue) -> bool:
    extra = shape.get("additionalProperties")
    return extra is True or isinstance(extra, dict)


def _select(method: Operation) -> Transport | None:
    for binding in method.bindings:
        if binding.transport in ("http", "sse"):
            return binding
    return next(
        (item for item in method.bindings if item.transport in {"ws", "webrtc"}), None
    )


def _fields(method: Operation, manifest: Manifest) -> tuple[Field, ...]:
    bodies = [item for item in method.inputs if item.location == "body"]
    fields: list[Field] = []
    for param in method.inputs:
        if len(bodies) == 1 and param is bodies[0] and param.required:
            flat = _flatten(param, manifest)
            others = [item.name for item in method.inputs if item is not param]
            if flat and all(item.name not in others for item in flat):
                fields.extend(flat)
                continue
        fields.append(
            Field(
                param.name, param.wire_name, param.value, param.required, param.location
            )
        )
    names = {camel(item.name) for item in fields}
    if len(names) != len(fields):
        raise DefinitionError(f"Ambiguous parameter names in {method.name}")
    return tuple(fields)


def _flatten(param: Input, manifest: Manifest) -> tuple[Field, ...]:
    ref = param.value.get("$ref", "").removeprefix("#/schemas/")
    if ref not in manifest.schemas:
        return ()
    shape = manifest.schemas[ref]
    if allows_extra_fields(shape):
        return ()
    required = shape.get("required", ())
    fields: list[Field] = []
    for name, value in shape.get("properties", {}).items():
        fields.append(Field(name, name, value, name in required, "body", param.name))
    return tuple(fields)
