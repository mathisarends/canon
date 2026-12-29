# Contracts, generated SDKs and checks

Use `canon.toml` for process aliases and generation targets. A single configured
application can be selected implicitly. For multiple applications pass an alias
to `serve`, `run` or `export`. The file is optional when using `module:attribute`.

```toml
[applications]
api = "examples.browserplane.api:app"
runner = "examples.browserplane.runner:app"

[generate.frontend]
app = "api"
language = "typescript"
output = "frontend/src/generated"

[generate.client]
app = "api"
language = "python"
output = "clients/backend"
standalone = true
```

```console
canon check --app api --select errors,access
canon export api
canon export api --format openapi --output openapi.json
canon generate
canon generate frontend
canon generate --check
```

`canon.json` contains the versioned public model, typed inputs, outputs, errors
and bindings. Export `openapi`, `openrpc`, `webrtc` or `mcp` for transport-specific
documents. Export compiles declarations and never starts workers or opens pools.
Generate offline from a saved contract without the backend package.

```console
canon generate --contract canon.json --language python -o client --standalone
canon generate --contract canon.json --language typescript -o web
```

Source mode emits files in the requested directory. Standalone mode includes
installable package metadata. For Python, install the resulting directory with
`uv add ./client`. For TypeScript, run `npm install` and `npm run build` in
the package directory. The generated clients have no Canon runtime dependency.

## Python

```python
from uuid import uuid4

from browser_backend_client import AgentRunNotFound, BrowserBackendClient


async def run() -> None:
    async with BrowserBackendClient("http://127.0.0.1:8000") as client:
        owner_id = uuid4()
        item = await client.agent_runs.submit(
            owner_id=owner_id,
            agent="echo",
            instruction="hello",
        )
        try:
            async for event in client.agent_runs.events(
                run_id=item.run_id, owner_id=owner_id
            ):
                print(event.status)
        except AgentRunNotFound as error:
            print(error.code, error.status)
```

Use `RequestOptions(timeout=timedelta(seconds=5), idempotency_key="submit-1")`
as the separate `options=` parameter. Omitted values use `UNSET`. Pass `None`
for an explicit JSON null. Models use native Pydantic types. Channels and
signaling peers are async context managers.

## TypeScript

```typescript
import { createClient } from "./generated/index.js";

const client = createClient({
  baseUrl: "http://127.0.0.1:8000",
  credentials: "include",
});
const ownerId = crypto.randomUUID();
const run = await client.agentRuns.submit(
  { ownerId, agent: "echo", instruction: "hello" },
  { timeoutMs: 5000 },
);
for await (const event of client.agentRuns.events({ runId: run.runId, ownerId })) {
  console.log(event.status);
}
```

The client converts field names on fixed models and preserves dictionary keys.
Use `undefined` for omission and `null` for an explicit null. Pass an
`AbortSignal` via `{ signal }`. A `ViewerSession` exposes `stream`, `streams`,
`waitForFirstFrame()`, `getStats()` and `close()`.

For the [WebRTC example](transports.md#webrtc), pass `createPeerConnection`
to force TURN for one viewer. Canon calls the factory once after the session
greeting and before negotiation. Spread the supplied `RTCConfiguration` to
keep the server's ICE credentials.

```typescript
const viewer = await client.sessions.video(
  { sessionId: 42 },
  {
    createPeerConnection(config) {
      const peer = new RTCPeerConnection({ ...config, iceTransportPolicy: "relay" });
      peer.addEventListener("track", ({ receiver, track }) => {
        if (track.kind === "video" && "jitterBufferTarget" in receiver) {
          receiver.jitterBufferTarget = 0;
        }
      });
      return peer;
    },
  },
);
```

Other viewers use the browser defaults unless they supply their own factory.
Canon collects tracks alongside your listeners and closes the returned peer
and signaling socket when you call `viewer.close()` or abort the request.

## WebSocket sessions

Use [`connect()`](transports.md#sessions) to share a dedicated WebSocket across typed methods and streams.

## Extensible JSON bodies

Models that explicitly allow extra properties (`additionalProperties: true`
or a value schema) keep unknown keys, including inside nested objects.
Both SDKs keep the spelling of JSON fields on extensible models so that
`panel_id` and an extension named `panelId` can coexist. Python uses aliases
for names that cannot be used as attributes. After regeneration, update
field access and pass these bodies under the handler parameter name.
For `save_layout(layout: Layout)`, use `save_layout(layout=layout)` in Python
and `saveLayout({ layout })` in TypeScript. Only the layout itself goes on
the wire unless the endpoint requests an envelope. Fixed models retain
their existing argument shape.

## Binary downloads

A binary HTTP method such as `download_recording` still returns `bytes` or
a `Blob`. Its streaming companion accepts the same arguments and options.
Both use the same credentials, deadlines and typed errors.

```python
async with recordings.stream_download_recording(recording_id=key) as response:
    async for chunk in response.aiter_bytes(chunk_size=65536):
        await sink.write(chunk)
```

The Python context closes the HTTPX response even on early exit. In
TypeScript, consume or cancel the returned Fetch response body.

```typescript
const response = await recordings.streamDownloadRecording({ recordingId: key });
if (response.body) await response.body.pipeTo(destination);
```

## Bindings and credentials

Each method uses a declared transport. A dual binding selects HTTP for ordinary
methods and SSE for streams. WebSocket connections open on demand. MCP-only tools
stay outside the client. A disconnected stream must be opened explicitly.

Pass `auth=BearerAuth(source)` in Python or `auth: source` in TypeScript. The
source can be a token, callback or provider with `token()` and `refresh()`.
Concurrent safe reads coordinate renewal on HTTP 401 and retry once. Writes and
403 responses skip renewal. Use cookies or `webSocketTicket` for browser sockets.
The application must verify issued tickets.

## Validation

```console
canon check
canon check --select sdk --format json
canon check --require-complete
canon check --fix
```

| Code | Finding |
| --- | --- |
| `CAN001` | Undeclared exception |
| `CAN002` | Application definition or wiring error |
| `CAN003` | Incomplete static analysis |
| `CAN004` | Unused local ignore |
| `CAN005` | Invalid ignore |
| `CAN006` | Stale SDK |

Use `# canon: ignore[CAN003] -- Agent selected at runtime.` directly above a
dynamic call. Incomplete paths fail only under `--require-complete`. `--fix`
removes unused directives. Regenerate stale targets explicitly. Commit
`.canon-files.json` with generated code to track ownership across regenerations.
