# Generate OpenAPI and OpenRPC

Add a document target next to your [SDK targets](clients.md) in `canon.toml`.

```toml
[applications]
api = "examples.browserplane.api:app"

[generate.contracts]
app = "api"
formats = ["canon", "openapi", "openrpc"]
output = "schema"
```

Run `canon generate` for all targets or `canon generate contracts` for just these
documents. Commit the JSON files and `schema/.canon-files.json`. Use
`canon generate --check` in CI to report missing, changed and obsolete files
without writing. `canon check` reports the same drift as `CAN006`.

Give each target a separate directory. When replacing an existing exporter,
generate into an empty directory first and compare the results. Canon refuses
to overwrite unrelated files. The formats `webrtc` and `mcp` are also available.
For a single file, use `canon export api --format openrpc -o schema/openrpc.json`.

OpenAPI uses the FastAPI adapter and requires the application and the `fastapi`
extra. Generation never opens a runtime. Other formats can be generated offline
from a saved manifest with `canon generate contracts --contract canon.json`
when the selected target omits `openapi`.

## HTTP

Declare the wire format alongside the handler. For example, a PDF endpoint can
describe a download with a filename.

```python
from canon import Feature, public
from canon.integrations import http


class Reports(Feature, requires=public):
    @http.get("/report", media_type="application/pdf", headers=("Content-Disposition",))
    def report(self) -> http.Download:
        return http.Download(
            "report.pdf", media_type="application/pdf", filename="report.pdf"
        )
```

`media_type` documents a raw response. The handler sets its actual media type
and headers. Canon describes a `RedirectResponse` with a `Location` header and
no body. Set the route's `status_code` to match the redirect. Use
`include_in_schema=False` on a callback to keep the route live while excluding
it from OpenAPI. These options work on prefixed routes too.

A gate that injects `BearerToken` declares bearer security. For a gate that
checks a cookie, use
`@authenticated(cookie=http.Cookie("access", "access_token"))`.
The first argument names the security scheme and the second names the cookie.
The gate still reads and verifies the cookie. If a deployment changes the cookie
name, pass `cookie_names={"access": "local_access"}` to `create_app` so its
OpenAPI matches the gate. CLI exports use the declared defaults. Combined
gates preserve required and alternative credentials.

Canon sends HTTP problems as `application/problem+json`, including validation
failures and unexpected errors. A cookie-only gate omits the bearer challenge.

## WebSocket methods

OpenRPC lists the WebSocket servers and associates methods with their paths.
Session path parameters belong to the handshake. `x-canon-handshake-errors`
lists the session gate's declared problems. `x-canon-errors` lists the error
codes associated with an operation.

For a stream, `x-canon-event` describes the data in each `$/event` notification.
The terminal result is `null`. `x-canon-streams` lists the stream methods and
the `$/cancel` notification. Only the session streams in `openMethods` send
`$/open`. A regular method keeps its declared result schema.
