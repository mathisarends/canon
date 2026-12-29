import json

from canon.declarations import Kind
from canon.generation.names import camel
from canon.generation.plan import Action, Field

from .models import conversion, property_type


def signature(action: Action, *, connect: bool = False) -> str:
    declarations = [
        property_type(camel(item.name), item.value, required=item.required)
        for item in action.fields
        if item.location != "cookie"
    ]
    options = "ViewerOptions" if action.method.kind == Kind.PEER else "RequestOptions"
    args: list[str] = []
    if declarations:
        fields = "; ".join(declarations)
        required = any(
            item.required and item.location != "cookie" for item in action.fields
        )
        args.append(f"input: {{ {fields} }}" + ("" if required else " = {}"))
    args.append("options: " + options + " = {}")
    name = "connect" if connect else camel(action.name)
    return f"{name}({', '.join(args)})"


def parameters(action: Action, *, connect: bool = False) -> str:
    fields = action.fields
    if connect:
        return (
            "{path: {"
            + ", ".join(f"{json.dumps(item.name)}: {_value(item)}" for item in fields)
            + "}}"
        )
    if action.binding.transport == "ws" and action.method.kind != Kind.CHANNEL:
        return _payload(fields)
    pairs: list[str] = []
    for location, key in (
        ("path", "path"),
        ("query", "query"),
        ("header", "headers"),
        ("file", "files"),
    ):
        values = [item for item in fields if item.location == location]
        if values:
            pairs.append(f"{key}: {_mapping(values)}")
    body = [item for item in fields if item.location == "body"]
    if body:
        value = (
            _value(body[0])
            if len(body) == 1 and body[0].group is None
            else _mapping(body)
        )
        if (key := action.body_key) is not None:
            value = "{" + json.dumps(key) + ": " + value + "}"
        pairs.append("body: " + value)
    return "{" + ", ".join(pairs) + "}"


def _payload(fields: tuple[Field, ...]) -> str:
    nested = [item for item in fields if item.group is not None]
    pairs = [
        f"{json.dumps(item.name)}: {_value(item)}"
        for item in fields
        if item.group is None
    ]
    if nested:
        pairs.append(f"{json.dumps(nested[0].group)}: {_mapping(nested)}")
    return "{" + ", ".join(pairs) + "}"


def _mapping(fields: list[Field]) -> str:
    pairs = [f"{json.dumps(item.wire)}: {_value(item)}" for item in fields]
    return "{" + ", ".join(pairs) + "}"


def _value(field: Field) -> str:
    name = "input." + camel(field.name)
    shape = conversion(field.value)
    return name if shape == "null" else f"codec.encode({name}, {shape})"
