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
        self.connection: Connection | None = None

    def add(self, action: Action) -> None:
        if "." not in action.method.name:
            raise DefinitionError("A method needs a namespace")
        root = action.binding.session
        if root is None:
            self._insert(action.method.name.split("."), action)
            return
        parts = action.method.name.split(".")
        if parts[0] != root or len(parts) < 2:
            raise DefinitionError(f"Invalid WebSocket session {root}")
        namespace = self._child(root)
        variables = sorted(
            (item for item in action.fields if item.location == "path"),
            key=lambda item: item.name,
        )
        path = tuple(variables)
        values = tuple(item for item in action.fields if item.location != "path")
        opening = Action(action.method, action.binding, path)
        if namespace.connection is None:
            namespace.connection = Connection(opening, Namespace(root))
        session = namespace.connection
        if session.opening.binding != action.binding or session.opening.fields != path:
            raise DefinitionError(f"Conflicting WebSocket sessions for {root}")
        if python_name(parts[1]) in {"close", "aclose", "connect"}:
            raise DefinitionError(f"Reserved session name {parts[1]}")
        session.members._insert(
            parts[1:], Action(action.method, action.binding, values)
        )

    def walk(self) -> Iterator[Namespace]:
        for child in self.children.values():
            yield from child.walk()
            yield child

    @property
    def symbol(self) -> str:
        return pascal(self.path.strip(".")) + "Namespace"

    def _child(self, part: str) -> Namespace:
        key = python_name(part)
        if key in self.actions:
            raise DefinitionError(f"Ambiguous namespace {key}")
        if key not in self.children:
            self.children[key] = Namespace(f"{self.path}.{part}")
        return self.children[key]

    def _insert(self, parts: list[str], action: Action) -> None:
        current = self
        for part in parts[:-1]:
            current = current._child(part)
        key = python_name(action.name)
        if key in current.children or key in current.actions:
            raise DefinitionError(
                f"Duplicate SDK name {current.path.lstrip('.')}.{key}"
            )
        current.actions[key] = action


@dataclass(frozen=True, slots=True)
class Connection:
    opening: Action
    members: Namespace

    @property
    def symbol(self) -> str:
        return pascal(self.members.path) + "Session"


class SDK:
    def __init__(self, manifest: Manifest) -> None:
        self.name = pascal(manifest.application.name) + "Client"
        self.package = python_name(manifest.application.name) + "_client"
        self.schemas = manifest.schemas
        self.root = Namespace("")
        self.errors: dict[str, ErrorSpec] = {}
        self.transports: set[str] = set()
        self._collect(manifest)
        self.sessions = _sessions(self.root)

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


def _sessions(root: Namespace) -> dict[str, Connection]:
    result: dict[str, Connection] = {}
    for key, child in root.children.items():
        if child.connection is not None:
            if "connect" in child.actions or "connect" in child.children:
                raise DefinitionError(f"Reserved session name {key}.connect")
            result[key] = child.connection
    return result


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
