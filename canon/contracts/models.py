from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict
from pydantic.json_schema import JsonSchemaValue

from canon.declarations import Kind
from canon.lifecycle import ApplicationInfo


class _Document(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Transport(_Document):
    transport: str
    path: str | None = None
    session: str | None = None
    handshake_errors: tuple[str, ...] | None = None
    verb: str | None = None
    status_code: int | None = None
    media_type: str | None = None
    headers: tuple[str, ...] | None = None
    include_in_schema: bool | None = None
    name: str | None = None
    description: str | None = None
    offerer: str | None = None
    audio: str | None = None
    video: str | None = None


class Input(_Document):
    name: str
    wire_name: str
    required: bool
    location: str
    value: JsonSchemaValue
    embedded: bool = False


class ErrorSpec(_Document):
    code: str
    title: str
    status: int
    data: JsonSchemaValue | None = None


class Operation(_Document):
    name: str
    kind: Kind
    inputs: tuple[Input, ...]
    output: JsonSchemaValue
    incoming: JsonSchemaValue | None = None
    bindings: tuple[Transport, ...]
    errors: tuple[ErrorSpec, ...]
    protected: bool
    idempotent: bool
    deprecated: bool


class Manifest(_Document):
    format_version: Literal[1]
    application: ApplicationInfo
    methods: tuple[Operation, ...]
    schemas: Mapping[str, JsonSchemaValue]

    def render(self) -> str:
        return self.model_dump_json(indent=2, exclude_none=True) + "\n"
