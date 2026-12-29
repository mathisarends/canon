import re
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import asdict, dataclass
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.dependencies import get_context, get_http_headers
from fastmcp.tools import Tool, ToolResult
from pydantic import PrivateAttr

from canon.application import Application, Runtime
from canon.declarations import Binding, Kind
from canon.errors import Failure
from canon.execution import Call
from canon.execution.codec import Codec
from canon.execution.wire import credentials, internal_error
from canon.methods import Method
from canon.model import DefinitionError

__all__ = ["create_server", "tool"]


@dataclass(frozen=True, slots=True)
class ToolBinding(Binding):
    name: str | None
    description: str | None

    def route(self, name: str, _inputs: tuple[str, ...], /) -> str:
        value = self.tool_name(name)
        if not re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", value):
            raise DefinitionError(f"Invalid tool name {value}")
        return f"mcp {value}"

    def tool_name(self, operation: str) -> str:
        return self.name if self.name is not None else operation


def tool(*, name: str | None = None, description: str | None = None) -> ToolBinding:
    return ToolBinding("mcp", Kind.METHOD, name, description)


def create_server(app: Application, *, workers: bool = True) -> FastMCP[Any]:
    plan = app.plan

    @asynccontextmanager
    async def lifespan(
        _server: FastMCP[Any],
    ) -> AsyncGenerator[dict[str, Runtime], None]:
        async with app.open() as runtime, AsyncExitStack() as stack:
            if workers:
                await stack.enter_async_context(
                    runtime.workers(stop_on_completion=False)
                )
            yield {"canon": runtime}

    server = FastMCP[Any](
        name=plan.info.name,
        version=plan.info.version,
        lifespan=lifespan,
        mask_error_details=True,
    )
    for method in plan.methods:
        for binding in method.bindings:
            if isinstance(binding, ToolBinding):
                server.add_tool(_Operation(method, binding))
    return server


class _Operation(Tool):
    _method: Method = PrivateAttr()
    _codec: Codec = PrivateAttr()
    _wrap: bool = PrivateAttr()

    def __init__(self, method: Method, binding: ToolBinding) -> None:
        codec = Codec(method)
        schema = codec.output.json_schema(mode="serialization")
        wrap = schema.get("type") != "object"
        if wrap:
            definitions = schema.pop("$defs", {})
            schema = {
                "type": "object",
                "properties": {"result": schema},
                "required": ["result"],
                "$defs": definitions,
            }
        super().__init__(
            name=binding.tool_name(method.name),
            description=binding.description,
            parameters=codec.inputs.model_json_schema(),
            output_schema=schema,
        )
        self._method = method
        self._codec = codec
        self._wrap = wrap

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        context = get_context()
        runtime: Runtime = context.lifespan_context["canon"]
        headers = get_http_headers(include={"authorization"})
        try:
            values = self._codec.parse(arguments)
            call = Call(
                runtime,
                self._method,
                values,
                context=credentials(headers.get("authorization")),
                transport="mcp",
            )
            async with call.open() as value:
                result = self._codec.serialize(value)
        except Failure as error:
            return ToolResult(content=asdict(error.problem), is_error=True)
        except Exception:  # noqa: BLE001 -- Return only a public, structured MCP error.
            return ToolResult(content=asdict(internal_error()), is_error=True)
        content = {"result": result} if self._wrap else result
        return ToolResult(structured_content=content)
