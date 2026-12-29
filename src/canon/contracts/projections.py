import json
from dataclasses import asdict

from pydantic.json_schema import JsonSchemaValue

from canon.contracts.models import Manifest, Operation, Transport
from canon.declarations import Kind
from canon.model import DefinitionError


def project(manifest: Manifest, format: str) -> str:
    match format:
        case "canon":
            return manifest.render()
        case "openrpc":
            return _rpc(manifest)
        case "mcp" | "webrtc":
            return _bindings(manifest, format)
        case _:
            raise DefinitionError(f"Unknown projection {format}")


def _rpc(document: Manifest) -> str:
    methods: list[JsonSchemaValue] = []
    for operation in document.methods:
        if operation.kind not in (Kind.METHOD, Kind.STREAM):
            continue
        if not any(item.transport == "ws" for item in operation.bindings):
            continue
        params = [
            {"name": item.name, "required": item.required, "schema": item.value}
            for item in operation.inputs
        ]
        methods.append(
            {
                "name": operation.name,
                "params": params,
                "paramStructure": "by-name",
                "result": {"name": "result", "schema": operation.output},
                "x-stream": operation.kind == Kind.STREAM,
            }
        )
    info = {
        "title": document.application.name,
        "version": document.application.version or "1",
    }
    result = {
        "openrpc": "1.3.2",
        "info": info,
        "methods": methods,
        "components": {"schemas": document.schemas},
    }
    encoded = json.dumps(result, indent=2)
    return encoded.replace("#/schemas/", "#/components/schemas/") + "\n"


def _bindings(document: Manifest, format: str) -> str:
    items: list[JsonSchemaValue] = []
    for method in document.methods:
        for binding in method.bindings:
            if binding.transport == format:
                items.append(_describe(method, binding))
    result = {
        "application": asdict(document.application),
        "schemas": document.schemas,
        "bindings": items,
    }
    return json.dumps(result, indent=2) + "\n"


def _describe(method: Operation, binding: Transport) -> JsonSchemaValue:
    inputs = {item.name: item.value for item in method.inputs}
    required = [item.name for item in method.inputs if item.required]
    return {
        **binding.model_dump(exclude_none=True),
        "operation": method.name,
        "inputSchema": {"type": "object", "properties": inputs, "required": required},
        "outputSchema": method.output,
    }
