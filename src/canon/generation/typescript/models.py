import json
from typing import Any, cast

from pydantic.json_schema import JsonSchemaValue

from canon.generation.names import camel, pascal
from canon.generation.plan import SDK
from canon.model import DefinitionError

_SCALARS = {
    "string": "string",
    "number": "number",
    "integer": "number",
    "boolean": "boolean",
    "null": "null",
}


def models(sdk: SDK) -> str:
    lines: list[str] = []
    names: set[str] = set()
    for key, schema in sdk.schemas.items():
        name = pascal(key)
        if name in names:
            raise DefinitionError(f"Duplicate SDK type {name}")
        names.add(name)
        if "properties" in schema:
            lines.append(f"export interface {name} {{")
            seen: set[str] = set()
            for field, shape in schema["properties"].items():
                local = camel(field)
                if local in seen:
                    raise DefinitionError(f"Duplicate field {name}.{local}")
                seen.add(local)
                required = field in schema.get("required", ())
                lines.append(
                    "  "
                    + property_type(local, shape, required=required, prefix="")
                    + ";"
                )
            lines.append("}")
        else:
            hint = annotation(schema, prefix="")
            lines.append(f"export type {name} = {hint};")
        lines.append("")
    return "\n".join(lines) if lines else "export {};\n"


def property_type(
    name: str, schema: JsonSchemaValue, *, required: bool, prefix: str = "M."
) -> str:
    value = annotation(schema, prefix=prefix)
    if required:
        return f"{name}: {value}"
    return f"{name}?: {value} | undefined"


def annotation(schema: JsonSchemaValue, *, prefix: str = "M.") -> str:
    if "$ref" in schema:
        return prefix + pascal(schema["$ref"].split("/")[-1])
    if "const" in schema:
        return json.dumps(schema["const"])
    if "enum" in schema:
        return " | ".join(json.dumps(value) for value in schema["enum"])
    if schema.get("format") == "binary":
        return "Blob"
    options = schema.get("anyOf", schema.get("oneOf"))
    if options:
        members = [annotation(item, prefix=prefix) for item in options]
        return " | ".join(dict.fromkeys(members))
    return _collection(schema, prefix)


def codec(sdk: SDK) -> str:
    mappings = {key: _shape(schema) for key, schema in sdk.schemas.items()}
    text = json.dumps(mappings, indent=2)
    return (
        'import { Codec } from "./transport/values.js";\n\n'
        f"export const codec = new Codec({text});\n"
    )


def conversion(schema: JsonSchemaValue) -> str:
    return json.dumps(_shape(schema))


def _collection(schema: JsonSchemaValue, prefix: str) -> str:
    kind = str(schema.get("type"))
    if kind == "array":
        return f"Array<{annotation(schema.get('items', {}), prefix=prefix)}>"
    if kind == "object":
        child = schema.get("additionalProperties")
        value = (
            annotation(cast(JsonSchemaValue, child), prefix=prefix)
            if isinstance(child, dict)
            else "unknown"
        )
        return f"Record<string, {value}>"
    return _SCALARS.get(kind, "unknown")


def _field(key: str, value: JsonSchemaValue) -> list[Any]:
    parts = [key, camel(key), _shape(value)]
    if "const" in value:
        parts.append(value["const"])
    return parts


def _shape(schema: JsonSchemaValue) -> Any:
    if "$ref" in schema:
        return schema["$ref"].split("/")[-1]
    if "properties" in schema:
        return {
            "fields": [
                _field(key, value) for key, value in schema["properties"].items()
            ]
        }
    if "items" in schema:
        return {"items": _shape(schema["items"])}
    child = schema.get("additionalProperties")
    if isinstance(child, dict):
        return {"values": _shape(cast(JsonSchemaValue, child))}
    choices = schema.get("anyOf", schema.get("oneOf"))
    if choices:
        items = [item for value in choices if (item := _shape(value)) is not None]
        if items:
            return items[0] if len(items) == 1 else {"variants": items}
    return None
