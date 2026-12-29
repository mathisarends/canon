from inspect import Parameter
from typing import Annotated, Any, get_args, get_origin

from pydantic.json_schema import JsonSchemaValue

from canon.methods import Method

from .models import Input, Transport
from .shapes import Shapes


def inputs(
    method: Method, bindings: tuple[Transport, ...], shapes: Shapes
) -> tuple[Input, ...]:
    path = next(
        (
            item.path
            for item in bindings
            if item.path and item.transport in {"http", "sse"}
        ),
        next((item.path for item in bindings if item.path), ""),
    )
    result: list[Input] = []
    for param in method.parameters:
        schema = shapes.get(f"{method.name}:in:{param.name}", "validation")
        hint = _metadata(param)
        location = _location(param, hint, path=path, schema=schema, shapes=shapes)
        alias = getattr(hint, "alias", None)
        if alias is None:
            alias = param.name
            if location == "header" and getattr(hint, "convert_underscores", True):
                alias = alias.replace("_", "-")
        result.append(
            Input(
                name=param.name,
                wire_name=alias,
                required=param.default is Parameter.empty,
                location=location,
                value=schema,
                embedded=getattr(hint, "embed", None) is True,
            )
        )
    return tuple(result)


def _metadata(param: Parameter) -> Any:
    if get_origin(param.annotation) is Annotated:
        for hint in get_args(param.annotation)[1:]:
            if type(hint).__module__.startswith("fastapi"):
                return hint
    return None


def _location(
    param: Parameter, hint: Any, *, path: str, schema: JsonSchemaValue, shapes: Shapes
) -> str:
    if "{" + param.name + "}" in path:
        return "path"
    if schema.get("format") == "binary":
        return "file"
    if hint is not None:
        source = getattr(hint, "in_", None)
        return source.value if source is not None else "body"
    for variant in schema.get("anyOf", [schema]):
        ref = variant.get("$ref", "").removeprefix("#/schemas/")
        shape = shapes.definitions.get(ref)
        if shape is None:
            shape = variant
        if shape.get("type") in ("array", "object"):
            return "body"
    return "query"
