from copy import deepcopy

from pydantic import JsonValue
from pydantic.json_schema import JsonSchemaValue

from canon.declarations import Kind
from canon.model import DefinitionError

from .models import Manifest, Operation, Transport


def _methods(
    document: Manifest, servers: dict[str, JsonSchemaValue]
) -> list[JsonSchemaValue]:
    methods: list[JsonSchemaValue] = []
    for operation in document.methods:
        if operation.kind not in (Kind.METHOD, Kind.STREAM):
            continue
        sockets = [item for item in operation.bindings if item.transport == "ws"]
        if not sockets:
            continue
        method = _method(operation, sockets[0])
        paths: list[str] = []
        for binding in sockets:
            if binding.path:
                paths.append(binding.path)
                if binding.path not in servers:
                    servers[binding.path] = _server(operation, binding)
        if paths:
            method["servers"] = [servers[path] for path in paths]
        methods.append(method)
    return methods


def openrpc(document: Manifest) -> JsonSchemaValue:
    servers: dict[str, JsonSchemaValue] = {}
    methods = _methods(document, servers)
    result: JsonSchemaValue = {
        "openrpc": "1.3.2",
        "info": {
            "title": document.application.name,
            "version": document.application.version or "1",
        },
        "methods": methods,
        "components": {"schemas": {}},
    }
    if servers:
        result["servers"] = [servers[path] for path in sorted(servers)]
        if len(servers) == 1:
            for method in methods:
                method.pop("servers", None)
    streams = [method for method in methods if method["x-stream"]]
    if streams:
        result["x-canon-streams"] = _streams(streams)
    return _references(result, document)


def _method(operation: Operation, binding: Transport) -> JsonSchemaValue:
    params = [
        {"name": item.name, "required": item.required, "schema": item.value}
        for item in operation.inputs
        if not binding.session or item.location != "path"
    ]
    stream = operation.kind == Kind.STREAM
    method: JsonSchemaValue = {
        "name": operation.name,
        "params": params,
        "paramStructure": "by-name",
        "result": {
            "name": "result",
            "schema": {"type": "null"} if stream else operation.output,
        },
        "x-stream": stream,
        "x-canon-errors": [error.code for error in operation.errors],
    }
    if stream:
        method["x-canon-event"] = operation.output
    if operation.deprecated:
        method["deprecated"] = True
    if binding.session:
        method["x-canon-session"] = binding.session
        method["x-canon-path"] = binding.path
        method["x-canon-path-params"] = {
            item.name: item.value
            for item in operation.inputs
            if item.location == "path"
        }
    return method


def _server(operation: Operation, binding: Transport) -> JsonSchemaValue:
    assert binding.path
    server: JsonSchemaValue = {
        "name": binding.session or binding.path.strip("/") or "ws",
        "url": f"{{baseUrl}}{binding.path}",
    }
    if binding.handshake_errors is not None:
        errors = {item.code: item for item in operation.errors}
        try:
            server["x-canon-handshake-errors"] = [
                errors[code].model_dump(mode="json")
                for code in binding.handshake_errors
            ]
        except KeyError as error:
            raise DefinitionError(
                f"Unknown handshake error {error} on {binding.path}"
            ) from error
    return server


def _streams(streams: list[JsonSchemaValue]) -> JsonSchemaValue:
    protocol: JsonSchemaValue = {
        "event": "$/event",
        "cancel": "$/cancel",
        "methods": [method["name"] for method in streams],
    }
    sessions = [item["name"] for item in streams if "x-canon-session" in item]
    if sessions:
        protocol["open"] = "$/open"
        protocol["openMethods"] = sessions
    return protocol


def _references(result: JsonSchemaValue, document: Manifest) -> JsonSchemaValue:
    result = deepcopy(result)
    schemas: dict[str, JsonSchemaValue] = result["components"]["schemas"]
    pending: list[JsonValue] = [result]
    while pending:
        node = pending.pop()
        match node:
            case list():
                pending.extend(node)
            case dict():
                pending.extend(node.values())
                for name in _relocate(node):
                    if name not in document.schemas:
                        raise DefinitionError(f"Missing schema {name}")
                    if name not in schemas:
                        schemas[name] = deepcopy(document.schemas[name])
                        pending.append(schemas[name])
            case _:
                continue
    return result


def _relocate(node: dict[str, JsonValue]) -> list[str]:
    names: list[str] = []
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/schemas/"):
        name = ref.removeprefix("#/schemas/")
        names.append(name)
        node["$ref"] = f"#/components/schemas/{name}"
    discriminator = node.get("discriminator")
    if not isinstance(discriminator, dict):
        return names
    mapping = discriminator.get("mapping")
    if not isinstance(mapping, dict):
        return names
    for tag, value in mapping.items():
        if isinstance(value, str) and value.startswith("#/schemas/"):
            name = value.removeprefix("#/schemas/")
            names.append(name)
            mapping[tag] = f"#/components/schemas/{name}"
    return names
