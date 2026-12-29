from typing import Any, NamedTuple, get_args

from pydantic import TypeAdapter
from pydantic.json_schema import GenerateJsonSchema, JsonSchemaMode, JsonSchemaValue

from canon.declarations import Kind
from canon.methods import Method


class _Schema(GenerateJsonSchema):
    def decimal_schema(self, schema: Any) -> JsonSchemaValue:
        result = super().decimal_schema(schema)
        result["format"] = "decimal"
        return result


class _Source(NamedTuple):
    name: str
    mode: JsonSchemaMode
    adapter: TypeAdapter[Any]


class Shapes:
    def __init__(self, methods: tuple[Method, ...]) -> None:
        self._types: list[_Source] = []
        for method in methods:
            self._add(method)
        self._shapes, result = TypeAdapter.json_schemas(
            self._types, ref_template="#/schemas/{model}", schema_generator=_Schema
        )
        self.definitions: dict[str, JsonSchemaValue] = result.get("$defs", {})

    def get(self, name: str, mode: JsonSchemaMode = "serialization") -> JsonSchemaValue:
        return self._shapes[name, mode]

    def _add(self, method: Method) -> None:
        key = method.name
        for param in method.parameters:
            adapter = TypeAdapter[Any](param.annotation)
            self._types.append(_Source(f"{key}:in:{param.name}", "validation", adapter))
        for error in method.errors:
            if error.detail_type is not None:
                for exception in error.exceptions:
                    code = error.describe(exception).code
                    adapter = TypeAdapter[Any](error.detail_type)
                    self._types.append(
                        _Source(f"{key}:error:{code}", "serialization", adapter)
                    )
        if method.kind == Kind.PEER:
            return
        channel = method.target.channel
        output = method.output
        if channel is not None:
            incoming, output = get_args(channel.annotation)
            self._types.append(
                _Source(f"{key}:channel", "validation", TypeAdapter[Any](incoming))
            )
        if not _download(output):
            self._types.append(_Source(key, "serialization", TypeAdapter[Any](output)))


def _download(output: Any) -> bool:
    return isinstance(output, type) and any(
        item.__module__ == "starlette.responses" and item.__name__ == "Response"
        for item in output.__mro__
    )
