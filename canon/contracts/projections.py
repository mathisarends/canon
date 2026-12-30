import json
from dataclasses import asdict

from pydantic.json_schema import JsonSchemaValue

from canon.model import DefinitionError

from .models import Manifest, Operation, Transport
from .openrpc import openrpc


def project(manifest: Manifest, format: str) -> str:
    match format:
        case "canon":
            return manifest.render()
        case "openrpc":
            return json.dumps(openrpc(manifest), indent=2) + "\n"
        case "mcp" | "webrtc":
            return _bindings(manifest, format)
        case _:
            raise DefinitionError(f"Unknown projection {format}")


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
