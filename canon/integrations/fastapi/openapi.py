from collections.abc import Mapping

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic.json_schema import JsonSchemaValue

from canon.declarations import Kind
from canon.integrations.http import Endpoint
from canon.methods import Method
from canon.model import DefinitionError

from .problems import PROBLEM_TYPE
from .security import Security


class API(FastAPI):
    endpoints: tuple[Method, ...]
    cookie_names: Mapping[str, str]

    def openapi(self) -> JsonSchemaValue:
        if self.openapi_schema is not None:
            return self.openapi_schema
        document = super().openapi()
        self.openapi_schema = None
        self._describe(document)
        self.openapi_schema = document
        return document

    def _describe(self, document: JsonSchemaValue) -> None:
        security = Security(self.cookie_names)
        for method in self.endpoints:
            for binding in method.bindings:
                if not isinstance(binding, Endpoint) or not binding.include_in_schema:
                    continue
                path = document["paths"].get(binding.path, {})
                operation = path.get(binding.verb.lower())
                if operation and operation.get("operationId") == method.name:
                    security.describe(method, operation)
                    _responses(operation["responses"], method, binding)
        if security.schemes:
            schemes = document.setdefault("components", {}).setdefault(
                "securitySchemes", {}
            )
            for name, scheme in security.schemes.items():
                if schemes.setdefault(name, scheme) != scheme:
                    raise DefinitionError(f"Conflicting security scheme {name}")


def _responses(responses: JsonSchemaValue, method: Method, binding: Endpoint) -> None:
    for status, response in responses.items():
        if status.isdecimal() and int(status) >= 400:
            content = response.get("content", {})
            if "application/json" in content:
                content[PROBLEM_TYPE] = content.pop("application/json")
    success = responses[str(binding.status_code)]
    for name in binding.headers or ():
        success.setdefault("headers", {})[name] = {"schema": {"type": "string"}}
    output = method.output
    if method.kind == Kind.STREAM:
        success["content"] = {"text/event-stream": {"schema": {"type": "string"}}}
    elif isinstance(output, type) and issubclass(output, Response):
        if issubclass(output, RedirectResponse):
            success.pop("content", None)
            success.setdefault("headers", {})["Location"] = {
                "schema": {"type": "string", "format": "uri"}
            }
        else:
            media = (
                binding.media_type or output.media_type or "application/octet-stream"
            )
            schema: JsonSchemaValue = {"type": "string", "format": "binary"}
            if issubclass(output, JSONResponse):
                schema = {}
            elif media.startswith("text/"):
                schema = {"type": "string"}
            success["content"] = {media: {"schema": schema}}
