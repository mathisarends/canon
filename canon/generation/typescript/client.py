import json

from canon.declarations import Kind
from canon.generation.names import camel
from canon.generation.plan import SDK, Action, Namespace

from .models import annotation, conversion
from .params import parameters, signature


def client(sdk: SDK) -> str:
    tree = _namespace(sdk.root, 1)
    body = "\n".join(tree)
    imports = ['import type { ClientConfig } from "./transport/http.js";']
    init: list[str] = []
    if "M." in body:
        imports.append('import type * as M from "./models.js";')
    if "codec." in body:
        imports.append('import { codec } from "./codec.js";')
    if "RequestOptions" in body:
        imports.append('import type { RequestOptions } from "./transport/http.js";')
    if sdk.transports.intersection({"http", "sse"}):
        imports.append('import { Http } from "./transport/http.js";')
        init.append("  const http = new Http(config, decodeError);")
    if "ws" in sdk.transports:
        imports.append('import { Sockets } from "./transport/sockets.js";')
        init.append("  const sockets = new Sockets(config, decodeError);")
    if "webrtc" in sdk.transports:
        imports.append(
            'import { connectViewer, type ViewerOptions } from "./transport/webrtc.js";'
        )
    if init or "webrtc" in sdk.transports:
        imports.append('import { decodeError } from "./errors.js";')
    else:
        init.append("  void config;")
    lines = [
        *imports,
        "",
        "export function createClient(config: ClientConfig) {",
        *init,
        "  return " + body + ";",
        "}",
        "",
        f"export type {sdk.name} = ReturnType<typeof createClient>;",
        *(
            f"export type {session.symbol} = Awaited<ReturnType<"
            f'{sdk.name}["{camel(key)}"]["connect"]>>;'
            for key, session in sdk.sessions.items()
        ),
    ]
    return "\n".join(lines) + "\n"


def _namespace(namespace: Namespace, depth: int, *, session: bool = False) -> list[str]:
    lines = ["{"]
    indent = "  " * (depth + 1)
    if session:
        lines.append(indent + "close: () => session.close(),")
        lines.append(indent + "[Symbol.asyncDispose]: () => session.close(),")
    if namespace.connection:
        opening = namespace.connection.opening
        path = json.dumps(opening.binding.path)
        params = parameters(opening, connect=True)
        members = "\n".join(
            _namespace(namespace.connection.members, depth + 2, session=True)
        )
        lines.append(indent + "async " + signature(opening, connect=True) + " {")
        lines.append(
            indent
            + f"  const session = await sockets.connect({path}, {params}, options);"
        )
        lines.append(indent + "  return " + members + ";")
        lines.append(indent + "},")
    for key, child in namespace.children.items():
        nested = "\n".join(_namespace(child, depth + 1))
        lines.append(indent + camel(key) + ": " + nested + ",")
    for action in namespace.actions.values():
        if action.method.deprecated:
            lines.append(indent + "/** @deprecated */")
        lines.append(indent + signature(action) + " {")
        lines.append(indent + "  return " + _invoke(action) + ";")
        lines.append(indent + "},")
    lines.append("  " * depth + "}")
    return lines


def _invoke(action: Action) -> str:
    method = action.method
    result = annotation(method.output)
    shape = conversion(method.output)
    if method.kind == Kind.METHOD and result == "null":
        result = "void"
    decoder = f"(data) => codec.decode<{result}>(data, {shape})"
    path = json.dumps(action.binding.path)
    params = parameters(action)
    if method.kind == Kind.PEER:
        return f"connectViewer(config, {path}, {params}, options, decodeError)"
    if method.kind == Kind.CHANNEL:
        incoming = method.incoming or {}
        value = annotation(incoming)
        encode = f"(data: {value}) => codec.encode(data, {conversion(incoming)})"
        return f"sockets.channel({path}, {params}, options, {encode}, {decoder})"
    if action.binding.transport == "ws":
        target = "stream" if method.kind == Kind.STREAM else "request"
        name = json.dumps(method.name)
        receiver = "session" if action.binding.session else "sockets"
        args = name if action.binding.session else f"{path}, {name}"
        return f"{receiver}.{target}({args}, {params}, options, {decoder})"
    if method.kind == Kind.STREAM:
        return f"http.events({path}, {params}, options, {decoder})"
    verb = json.dumps(action.binding.verb)
    if action.stream_download:
        return f"http.stream({verb}, {path}, {params}, options)"
    binary = ", true" if action.binary_download else ""
    return f"http.request({verb}, {path}, {params}, options, {decoder}{binary})"
