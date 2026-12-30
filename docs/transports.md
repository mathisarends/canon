# Transport bindings

The FastAPI adapter serves HTTP, SSE, WebSocket and WebRTC bindings. Assemble
an ASGI application with `create_app(app)` or run `canon serve module:app`.
Create a separate FastMCP server for MCP tools.

```python
from canon import Application, Feature, public
from canon.integrations import http, mcp, ws
from canon.integrations.fastapi import create_app


class Projects(Feature, requires=public):
    @http.get("/projects/{project_id}")
    @ws.method()
    @mcp.tool(description="Get a project by ID.")
    async def get(self, project_id: int) -> int:
        return project_id


app = Application(Projects)
api = create_app(app)
server = mcp.create_server(app)
```

Use `server.run()` with the native FastMCP transport of your choice. Each
adapter instance enters its own runtime. Avoid registering the same worker
in several processes unless it is designed for concurrent execution.

## HTTP and events

FastAPI infers path parameters from braces, simple query values from annotations
and JSON bodies from Pydantic models. Use `Annotated` with `Query`, `Header`,
`Cookie` or `Body` for explicit placement. `http.Upload` and `http.Download`
cover file transfers. `response: http.Response = inject()` lets an HTTP-only
handler set [response headers](contracts.md#http).

### Path prefixes

Chain `http.prefix()` calls to share paths across HTTP and SSE handlers.
Each prefix is immutable.

```python
from collections.abc import AsyncIterator
from dataclasses import dataclass

from canon import event

v1 = http.prefix("/api/v1")
runs = v1.prefix("/runs")
run = runs.prefix("/{run_id}")


@event("progress")
@dataclass(frozen=True)
class Progress:
    completed: int


class Runs(Feature, requires=public):
    @runs.get()
    async def list_runs(self) -> list[int]:
        return [1, 2]

    @run.sse("/events")
    @ws.stream()
    async def events(self, run_id: int) -> AsyncIterator[Progress]:
        yield Progress(1)
        yield Progress(2)
```

Start subpaths with `/` or omit them. `@runs.get()` serves `/api/v1/runs`,
while `@runs.get("/")` serves `/api/v1/runs/`. Canon validates parameters
on the full path, including `run_id` in the prefix.

SSE emits JSON in `data:` lines. The default event name is `message`.
A normal stream emits `end`. A failure during streaming emits `error` with
the public problem. Closing a stream stops observation. Use an explicit
operation to cancel durable work.

## WebSockets

Send a JSON-RPC request to `/ws`. Each request has an independent scope.
Use distinct IDs for concurrent calls.

```json
{"jsonrpc":"2.0","id":1,"method":"projects.get","params":{"project_id":42}}
```

A response contains `result` or `error`. For streams, `$/event` notifications
carry `params.id`, `params.event` and `params.data`, followed by a terminal
result. Send `$/cancel` with `params.id` to cancel an active request.
Authentication may be cached on the connection. Permissions run on each call.
Inject `ws.Connection` for socket metadata and `await connection.revoke()`.

### Sessions

Group operations on a dedicated connection. A session gate runs once before
acceptance. Its typed path arguments belong to `connect()`. Messages cannot
override them. Feature and method gates still run per operation.

```python
from canon import gate, inject


class BrowserAccess(Feature):
    @gate()
    def allowed(self, browser_id: int) -> bool:
        return browser_id > 0


browser = ws.Session("/browser/{browser_id}", requires=BrowserAccess.allowed)


class Browser(Feature):
    @browser.method()
    def identify(self, connection: ws.Connection = inject()) -> str:
        return connection.id

    @browser.stream()
    async def events(self) -> AsyncIterator[int]:
        yield 1
```

Share the declaration with features named `browser.keyboard` or
`browser.tabs`. The first namespace names the session. Use one path and
access rule for the group. Declare session operations separately from other
bindings. Use `requires=public` for explicitly public access.

A gate can return a typed value for injection. Return plain data because the
gate's request scope closes before acceptance. A Dishka provider in
`Scope.SESSION` can depend on that value, open a resource on first use and
release it on disconnect. The session closes when its credentials expire.

Each `connect()` opens one socket. Methods and streams share that connection.

```python
async with client.browser.connect(browser_id=7) as browser:
    async with browser.events() as events:
        print(await browser.identify())
        async for event in events:
            print(event)
```

```typescript
await using browser = await client.browser.connect({ browserId: 7 });
await using events = await browser.events();
console.log(await browser.identify());
for await (const event of events) console.log(event);
```

TypeScript also supports explicit `events.close()` and `await browser.close()`.
Opening a stream waits for the server to admit it (`$/open`). If an external
subscription needs additional setup, have the handler yield a ready event
after setup. Closing a stream sends `$/cancel` for its ID. Other calls continue.
A disconnected session fails outstanding operations. Reconnect explicitly.
The client never replays commands.

### Channels

For an independent duplex protocol, bind a dedicated path. The channel's first
type is inbound and its second type is outbound from the server's perspective.

```python
from canon import Channel


class Terminal(Feature, requires=public):
    @ws.connect("/terminal")
    async def connect(self, channel: Channel[int, str]) -> None:
        async for message in channel:
            await channel.send(str(message))
```

## WebRTC

```python
from canon import inject
from canon.integrations import webrtc
from canon.integrations.webrtc import Peer


class Sessions(Feature, requires=SessionAccess.live):
    relay = inject(VideoRelay)

    @webrtc.connect("/sessions/{session_id}/video", video=webrtc.Send())
    async def video(self, session_id: int) -> AsyncIterator[Peer]:
        async with self.relay.connect(session_id) as peer:
            yield peer
```

The application owns the media engine and peer cleanup. Implement
`set_remote_description`, `add_ice_candidate` and `events`. The browser
offers by default. Use `offerer=webrtc.Offerer.PEER` to reverse negotiation.
Configure `webrtc.WebRTC` with a connection timeout and static or per-connection
ICE servers. Use `inject(Settings).connection_timeout` for a value supplied at
startup. Canon resolves an ICE factory after authorization. Any gate resources
it injects must be available on every peer connection.
The signaling subprotocol is `canon.webrtc.v1`.

## Protocol tests

Use the native FastAPI test client to open the connection. For sequential
requests, pass method references to the WebSocket test client. It checks response IDs,
decodes typed results and raises `canon.errors.Failure` for a public problem.

```python
from fastapi.testclient import TestClient

from canon.integrations.ws.testing import WebSocketClient

with TestClient(api) as client, client.websocket_connect("/ws") as socket:
    client_ws = WebSocketClient(app, socket)
    assert client_ws.call(Projects.get, project_id=42) == 42
```

For WebRTC, yield a `canon.integrations.webrtc.testing.MemoryPeer` in the
handler. Read `await peer.received.get()` and send a reply with
`await peer.outgoing.put(Answer(sdp="demo"))` on the same event loop.
See the [protocol tests](../tests/test_protocol_testing.py).
