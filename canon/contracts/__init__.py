from dataclasses import asdict

from pydantic.json_schema import JsonSchemaValue

from canon.application import Application
from canon.declarations import Binding, Kind, SessionBinding
from canon.methods import Method
from canon.model import DefinitionError

from .inputs import inputs
from .models import ErrorSpec, Manifest, Operation, Transport
from .projections import project
from .shapes import Shapes

__all__ = ["Manifest", "export", "project"]


def export(app: Application) -> Manifest:
    plan = app.plan
    public = tuple(method for method in plan.methods if method.bindings)
    shapes = Shapes(public)
    methods = tuple(_operation(method, shapes) for method in public)
    _validate(methods)
    return Manifest(
        format_version=1,
        application=plan.info,
        methods=methods,
        schemas=shapes.definitions,
    )


def _operation(method: Method, shapes: Shapes) -> Operation:
    bindings = tuple(_transport(binding, method) for binding in method.bindings)
    incoming = None
    if method.kind == Kind.CHANNEL:
        incoming = shapes.get(f"{method.name}:channel", "validation")
    return Operation(
        name=method.name,
        kind=method.kind,
        inputs=inputs(method, bindings, shapes),
        output=_output(method, shapes),
        incoming=incoming,
        bindings=bindings,
        errors=_errors(method, shapes),
        protected=method.access is not None or method.handshake is not None,
        idempotent=method.contract.idempotent,
        deprecated=method.contract.deprecated,
    )


def _transport(binding: Binding, method: Method) -> Transport:
    if isinstance(binding, SessionBinding):
        assert method.session is not None
        errors: list[str] = []
        for mapping in method.session.errors:
            errors.extend(mapping.describe(exc).code for exc in mapping.exceptions)
        return Transport(
            transport=binding.transport,
            path=binding.path,
            session=method.session.name,
            handshake_errors=tuple(errors),
        )
    data = asdict(binding)
    del data["kind"]
    if data.get("include_in_schema") is True:
        del data["include_in_schema"]
    if binding.transport == "mcp" and data.get("name") is None:
        data["name"] = method.name
    return Transport.model_validate(data)


def _output(method: Method, shapes: Shapes) -> JsonSchemaValue:
    if method.kind == Kind.PEER:
        return {"type": "object", "format": "webrtc"}
    try:
        return shapes.get(method.name)
    except KeyError:
        return {"type": "string", "format": "binary"}


def _errors(method: Method, shapes: Shapes) -> tuple[ErrorSpec, ...]:
    errors: list[ErrorSpec] = []
    for mapping in method.errors:
        for exception in mapping.exceptions:
            info = mapping.describe(exception)
            data = None
            if mapping.detail_type is not None:
                data = shapes.get(f"{method.name}:error:{info.code}")
            errors.append(
                ErrorSpec(
                    code=info.code, title=info.title, status=info.status, data=data
                )
            )
    return tuple(errors)


def _validate(methods: tuple[Operation, ...]) -> None:
    seen: dict[str, ErrorSpec] = {}
    for method in methods:
        for error in method.errors:
            if seen.setdefault(error.code, error) != error:
                raise DefinitionError(f"Conflicting error contract {error.code}")
