from typing import Any, cast

from pydantic.json_schema import JsonSchemaValue

from canon.generation.names import identifier, pascal, python_name
from canon.generation.plan import SDK, allows_extra_fields
from canon.model import DefinitionError

_IMPORTS = """from __future__ import annotations
import builtins
import datetime as dt
import decimal
from enum import StrEnum, IntEnum
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
"""

_PRIMITIVES = {
    "string": "str",
    "number": "float",
    "integer": "int",
    "boolean": "bool",
    "null": "None",
}
_FORMATS = {
    "uuid": "uuid.UUID",
    "date": "dt.date",
    "time": "dt.time",
    "date-time": "dt.datetime",
    "duration": "dt.timedelta",
    "decimal": "decimal.Decimal",
    "binary": "builtins.bytes",
}


def render_models(sdk: SDK) -> str:
    lines = [_IMPORTS]
    names: set[str] = set()
    for key, shape in sdk.schemas.items():
        name = pascal(key)
        if name in names:
            raise DefinitionError(f"Duplicate Python type {name}")
        names.add(name)
        if "enum" in shape:
            lines.extend(_enum(name, shape["enum"]))
        elif shape.get("type") == "object" and "properties" in shape:
            lines.extend(_model(name, shape))
        else:
            lines.append(f"type {name} = {annotation(shape, prefix='')}")
    return "\n".join(lines)


def render_errors(sdk: SDK) -> str:
    lines = [
        _IMPORTS,
        "from collections.abc import Mapping",
        "from . import models as m",
        "from .transport.data import ApiError",
    ]
    cases: list[str] = []
    for code, error in sdk.errors.items():
        name = pascal(code)
        if name == "ApiError":
            raise DefinitionError("Reserved exception name ApiError")
        result = annotation(error.data) if error.data is not None else "None"
        lines.extend([f"class {name}(ApiError):", f"    data: {result}"])
        value = (
            f"TypeAdapter[{result}]({result}).validate_python(data)"
            if error.data is not None
            else "None"
        )
        cases.extend(
            [
                f"    if code == {code!r}:",
                f"        return {name}(code, title, status, data={value})",
            ]
        )
    lines.extend(
        [
            "def decode(problem: Mapping[str, Any]) -> ApiError:",
            "    code = str(problem.get('code', 'unknown_error'))",
            "    message = problem.get('message', 'Request failed')",
            "    title = str(problem.get('title',message))",
            "    status = int(problem.get('status', 500))",
            "    data = problem.get('data')",
            *cases,
            "    return ApiError(code, title, status, data=data)",
        ]
    )
    return "\n".join(lines)


def annotation(shape: JsonSchemaValue, *, prefix: str = "m.") -> str:
    if "$ref" in shape:
        return prefix + pascal(shape["$ref"].split("/")[-1])
    if "const" in shape:
        return f"Literal[{shape['const']!r}]"
    if "enum" in shape:
        literals = ", ".join(repr(item) for item in shape["enum"])
        return f"Literal[{literals}]"
    if shape.get("format") in _FORMATS:
        return _FORMATS[shape["format"]]
    options = shape.get("anyOf", shape.get("oneOf"))
    if options:
        members = [annotation(item, prefix=prefix) for item in options]
        return " | ".join(dict.fromkeys(members))
    return _collection(shape, prefix)


def imports() -> str:
    return _IMPORTS


def _collection(shape: JsonSchemaValue, prefix: str) -> str:
    kind = str(shape.get("type"))
    if kind == "array":
        return f"builtins.list[{annotation(shape.get('items', {}), prefix=prefix)}]"
    if kind == "object":
        child = shape.get("additionalProperties")
        value = (
            annotation(cast(JsonSchemaValue, child), prefix=prefix)
            if isinstance(child, dict)
            else "Any"
        )
        return f"builtins.dict[str, {value}]"
    value = _PRIMITIVES.get(kind, "Any")
    return value if value in ("Any", "None") else f"builtins.{value}"


def _model(name: str, shape: JsonSchemaValue) -> list[str]:
    extensible = allows_extra_fields(shape)
    extra = ', extra="allow"' if extensible else ""
    lines = [
        f"class {name}(BaseModel):",
        f"    model_config = ConfigDict(populate_by_name=True{extra})",
    ]
    for key, field in shape["properties"].items():
        python = identifier(key) if extensible else python_name(key)
        if python.startswith("model_") or hasattr(object, python):
            python += "_"
        hint = annotation(field, prefix="")
        if key in shape.get("required", ()):
            default = "..."
        elif "default" in field and isinstance(
            field["default"], (int, float, str, bool, type(None))
        ):
            default = repr(field["default"])
        else:
            hint += " | None"
            default = "None"
        aliases = ""
        if python != key:
            aliases = f", validation_alias={key!r}, serialization_alias={key!r}"
        lines.append(f"    {python}: {hint} = Field({default}{aliases})")
    return lines


def _enum(name: str, values: list[Any]) -> list[str]:
    base = "IntEnum" if all(isinstance(item, int) for item in values) else "StrEnum"
    lines = [f"class {name}({base}):"]
    for value in values:
        key = identifier(str(value)).upper()
        lines.append(f"    {key} = {value!r}")
    return lines
