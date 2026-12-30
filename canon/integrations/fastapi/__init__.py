from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from inspect import Parameter, Signature
from types import MappingProxyType
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from canon.application import Application, Runtime
from canon.declarations import Kind
from canon.errors import Failure
from canon.execution import Call
from canon.execution.wire import credentials, internal_error, invalid_input
from canon.integrations.http import Endpoint
from canon.integrations.webrtc.server import register_peers
from canon.integrations.ws.server import register_sockets
from canon.logging import log_context
from canon.methods import Method
from canon.model import DefinitionError

from .events import Events
from .openapi import API
from .problems import response, responses

__all__ = ["create_app"]

_EMPTY: Mapping[str, str] = MappingProxyType({})


def create_app(
    app: Application,
    *,
    workers: bool = True,
    cookie_names: Mapping[str, str] = _EMPTY,
) -> FastAPI:
    plan = app.plan

    @asynccontextmanager
    async def lifespan(api: FastAPI) -> AsyncGenerator[None, None]:
        async with app.open() as runtime, AsyncExitStack() as stack:
            if workers:
                await stack.enter_async_context(
                    runtime.workers(stop_on_completion=False)
                )
            api.state.canon = runtime
            try:
                yield
            finally:
                del api.state.canon

    api = API(title=plan.info.name, version=plan.info.version or "1", lifespan=lifespan)
    api.endpoints = plan.methods
    api.cookie_names = dict(cookie_names)
    api.add_exception_handler(RequestValidationError, _validation_error)
    register_sockets(api, plan.methods)
    register_peers(api, plan)
    for method in plan.methods:
        for binding in method.bindings:
            if isinstance(binding, Endpoint):
                _register(api, method, binding)
    return api


async def _validation_error(_request: Request, _exc: Exception) -> JSONResponse:
    return response(invalid_input())


def _register(api: FastAPI, method: Method, binding: Endpoint) -> None:
    result = method.output
    stream = method.kind == Kind.STREAM
    raw = isinstance(result, type) and issubclass(result, Response)
    if binding.media_type and not raw:
        raise DefinitionError(f"Expected a Response for media_type on {method.name}")
    if stream or raw:
        result = None
    if binding.status_code in {204, 304}:
        if result is not type(None):
            raise DefinitionError(
                f"Expected None for {binding.status_code}: {method.name}"
            )
        result = None
    api.add_api_route(
        binding.path,
        _endpoint(method, binding),
        methods=[binding.verb],
        response_model=result,
        status_code=binding.status_code,
        operation_id=method.name,
        responses=responses(method),
        include_in_schema=binding.include_in_schema,
        deprecated=method.contract.deprecated,
        name=method.name,
    )


def _endpoint(method: Method, binding: Endpoint) -> Callable[..., Any]:
    async def dispatch(
        *, _canon_request: Request, _canon_response: Response, **values: Any
    ) -> Any:
        request = _canon_request
        outgoing = _canon_response
        runtime: Runtime = request.app.state.canon
        context: dict[type, object] = dict(
            credentials(request.headers.get("authorization"))
        )
        context.update({Request: request, Response: outgoing})
        call = Call(
            runtime, method, values, context=context, transport=binding.transport
        )
        request_id = request.headers.get("x-request-id")
        if not request_id or len(request_id) > 128:
            request_id = uuid4().hex
        if binding.kind == Kind.STREAM:
            return Events(call, request_id)
        with log_context(request_id=request_id):
            return await _result(call)

    extra = (
        Parameter("_canon_request", Parameter.KEYWORD_ONLY, annotation=Request),
        Parameter("_canon_response", Parameter.KEYWORD_ONLY, annotation=Response),
    )
    vars(dispatch)["__signature__"] = Signature((*method.parameters, *extra))
    return dispatch


async def _result(call: Call) -> Any:
    try:
        if isinstance(call.method.output, type) and issubclass(
            call.method.output, Response
        ):
            async with call.open() as value:
                return value
        return await call.result()
    except Failure as failure:
        return response(failure.problem, call.method)
    except Exception:  # noqa: BLE001 -- Unexpected application failures expose no private details.
        return response(internal_error())
