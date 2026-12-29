import json
from importlib.resources import files

from canon.generation.plan import SDK

from .client import client
from .errors import errors
from .models import codec, models

__all__ = ["typescript_files"]


def typescript_files(sdk: SDK, *, standalone: bool) -> dict[str, str]:
    assets = {
        "client.ts": client(sdk),
        "models.ts": models(sdk),
        "errors.ts": errors(sdk),
        "codec.ts": codec(sdk),
    }
    source = files("canon.generation.typescript").joinpath("transport")
    runtime = ["auth", "values", "http"]
    public = [
        'export * from "./client.js";',
        'export * from "./models.js";',
        'export * from "./errors.js";',
        'export { BearerAuth, type TokenProvider } from "./transport/auth.js";',
        'export type { ClientConfig, RequestOptions } from "./transport/http.js";',
        'export { ApiError, InterruptedStreamError } from "./transport/values.js";',
    ]
    if sdk.sockets:
        runtime.extend(("sockets", "session"))
        public.append('export type { MessageStream } from "./transport/session.js";')
        public.append('export type { Channel } from "./transport/sockets.js";')
    if "webrtc" in sdk.transports:
        runtime.append("webrtc")
        public.append(
            'export type { ViewerSession, ViewerOptions } from "./transport/webrtc.js";'
        )
    assets["index.ts"] = "\n".join(public) + "\n"
    for module in runtime:
        filename = module + ".ts"
        assets["transport/" + filename] = source.joinpath(filename).read_text(
            encoding="utf-8"
        )
    if standalone:
        assets = {f"src/{name}": text for name, text in assets.items()}
        assets["package.json"] = _packaging(sdk)
        assets["tsconfig.json"] = _config()
    return assets


def _packaging(sdk: SDK) -> str:
    metadata = {
        "name": sdk.package.replace("_", "-"),
        "version": "1.0.0",
        "type": "module",
        "files": ["dist"],
        "main": "./dist/index.js",
        "types": "./dist/index.d.ts",
        "exports": {".": {"types": "./dist/index.d.ts", "default": "./dist/index.js"}},
        "scripts": {"build": "tsc --project tsconfig.json", "prepack": "npm run build"},
        "devDependencies": {"typescript": "^6.0.3"},
    }
    return json.dumps(metadata, indent=2) + "\n"


def _config() -> str:
    options = {
        "target": "ES2022",
        "module": "NodeNext",
        "moduleResolution": "NodeNext",
        "lib": ["ES2022", "DOM", "DOM.Iterable", "ESNext.Disposable"],
        "strict": True,
        "noUncheckedIndexedAccess": True,
        "noUnusedLocals": True,
        "noUnusedParameters": True,
        "exactOptionalPropertyTypes": True,
        "declaration": True,
        "verbatimModuleSyntax": True,
        "rootDir": "src",
        "outDir": "dist",
    }
    return json.dumps({"compilerOptions": options, "include": ["src"]}, indent=2) + "\n"
