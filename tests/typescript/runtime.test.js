import test from "node:test";
import assert from "node:assert/strict";
import { Http } from "../../dist/transport/http.js";
import {
  Codec,
  ApiError,
  InterruptedStreamError,
} from "../../dist/transport/values.js";
import { connectViewer } from "../../dist/transport/webrtc.js";
import { Sockets } from "../../dist/transport/sockets.js";

const baseUrl = "https://example.test/api";
const decode = (problem) => new ApiError(problem, problem.data);
const identity = (x) => x;

test("map known fields without changing dictionary keys", () => {
  const codec = new Codec({
    User: { fields: [["display_name", "displayName", null]] },
    Group: { fields: [["by_id", "byId", { values: { items: "User" } }]] },
  });
  const raw = { by_id: { some_key: [{ display_name: "user" }] } };
  const api = { byId: { some_key: [{ displayName: "user" }] } };
  assert.deepEqual(codec.decode(raw, "Group"), api);
  assert.deepEqual(codec.encode(api, "Group"), raw);
});

test("coalesce concurrent 401 reads, keep request options on the retry", async () => {
  let renewals = 0;
  let requests = 0;
  const http = new Http(
    {
      baseUrl,
      credentials: "include",
      auth: {
        token: () => "old",
        async refresh() {
          renewals++;
          await new Promise((resolve) => setTimeout(resolve, 10));
          return "new";
        },
      },
      fetch: async (url, init) => {
        requests++;
        assert.equal(
          url.href,
          "https://example.test/api/project/a%2Fb?tag=a&tag=b",
        );
        assert.equal(init.credentials, "include");
        assert.equal(init.headers.get("Idempotency-Key"), "key");
        if (init.headers.get("Authorization") === "Bearer old")
          return Response.json({}, { status: 401 });
        return Response.json("ok");
      },
    },
    decode,
  );
  const call = () =>
    http.request(
      "GET",
      "/project/{id}",
      { path: { id: "a/b" }, query: { tag: ["a", "b"] } },
      { idempotencyKey: "key" },
      identity,
    );
  assert.deepEqual(
    await Promise.all(Array.from({ length: 10 }, call)),
    Array(10).fill("ok"),
  );
  assert.equal(renewals, 1);
  assert.equal(requests, 20);
});

test("no replay of writes, no refresh on forbidden, surface technical failures", async () => {
  let renewals = 0;
  let calls = 0;
  const http = new Http(
    {
      baseUrl,
      auth: {
        token: () => "bad",
        refresh: () => {
          renewals++;
          throw new Error("offline");
        },
      },
      fetch: async (url) => {
        calls++;
        return Response.json(
          { code: "denied" },
          { status: url.pathname.endsWith("/denied") ? 403 : 401 },
        );
      },
    },
    decode,
  );
  await assert.rejects(http.request("POST", "/write", {}, {}, identity), {
    status: 401,
    code: "denied",
  });
  await assert.rejects(http.request("GET", "/denied", {}, {}, identity), {
    status: 403,
  });
  assert.equal(renewals, 0);
  await assert.rejects(
    http.request("GET", "/data", {}, {}, identity),
    /offline/,
  );
  assert.equal(renewals, 1);
  assert.equal(calls, 3);
});

test("abort before sending and stream split across UTF-8 bytes", async () => {
  const text =
    ': heartbeat\r\n\r\nevent: result\r\ndata: "Grüße"\r\n\r\nevent: end\ndata: null\n\n';
  let requests = 0;
  const http = new Http(
    {
      baseUrl,
      fetch: async () => {
        requests++;
        return new Response(
          new ReadableStream({
            start(controller) {
              for (const byte of new TextEncoder().encode(text))
                controller.enqueue(Uint8Array.of(byte));
              controller.close();
            },
          }),
        );
      },
    },
    decode,
  );
  await assert.rejects(
    http.request("GET", "/test", {}, { signal: AbortSignal.abort() }, identity),
    { name: "AbortError" },
  );
  assert.equal(requests, 0);
  assert.deepEqual(
    await Array.fromAsync(http.events("/test", {}, {}, identity)),
    ["Grüße"],
  );
});

test("a stream must end explicitly", async () => {
  const http = new Http(
    { baseUrl, fetch: async () => new Response("data: 1\n\n") },
    decode,
  );
  await assert.rejects(
    Array.fromAsync(http.events("/test", {}, {}, identity)),
    InterruptedStreamError,
  );
  const failure = new Http(
    {
      baseUrl,
      fetch: async () =>
        new Response('event: error\ndata: {"code":"full","status":409}\n\n'),
    },
    decode,
  );
  await assert.rejects(
    Array.fromAsync(failure.events("/test", {}, {}, identity)),
    { code: "full", status: 409 },
  );
});

const iceServers = [
  { urls: "turn:relay.example.test", username: "viewer", credential: "ticket" },
];

class Socket extends EventTarget {
  static OPEN = 1;
  static last;
  frames = [];
  readyState = 1;
  constructor(url, protocol) {
    super();
    Socket.last = this;
    this.url = url;
    this.protocol = protocol;
    queueMicrotask(() => {
      this.dispatchEvent(new Event("open"));
      if (protocol)
        this.receive({
          type: "session",
          iceServers,
          offerer: "browser",
          video: "sendonly",
          audio: "inactive",
        });
    });
  }
  receive(data) {
    this.dispatchEvent(
      new MessageEvent("message", { data: JSON.stringify(data) }),
    );
  }
  send(text) {
    this.frames.push(JSON.parse(text));
  }
  close() {
    this.readyState = 3;
  }
}

test("abort a ticket-authenticated channel and close the socket", async (t) => {
  t.mock.property(globalThis, "WebSocket", Socket);
  const sockets = new Sockets(
    { baseUrl, webSocketTicket: async () => "short ticket" },
    decode,
  );
  const controller = new AbortController();
  const channel = await sockets.channel(
    "/test",
    {},
    { signal: controller.signal },
    identity,
    identity,
  );
  assert.equal(
    Socket.last.url.href,
    "wss://example.test/api/test?ticket=short+ticket",
  );
  const result = Array.fromAsync(channel);
  channel.send({ id: 42 });
  assert.deepEqual(Socket.last.frames, [{ id: 42 }]);
  controller.abort();
  await assert.rejects(result, { name: "AbortError" });
  assert.equal(Socket.last.readyState, 3);
});

test("one session isolates cancellation, late frames and close", async (t) => {
  t.mock.property(globalThis, "WebSocket", Socket);
  let tickets = 0;
  const sockets = new Sockets(
    { baseUrl, webSocketTicket: () => String(++tickets) },
    decode,
  );
  const session = await sockets.connect(
    "/browser/{id}",
    { path: { id: 4 } },
    {},
  );
  const socket = Socket.last;
  assert.equal(socket.url.href, "wss://example.test/api/browser/4?ticket=1");
  const controller = new AbortController();
  const opening = session.stream(
    "watch",
    {},
    { signal: controller.signal },
    identity,
  );
  const first = session.request("first", {}, {}, identity);
  const second = session.request("second", {}, {}, identity);
  assert.deepEqual(
    socket.frames.map((frame) => frame.id),
    [1, 2, 3],
  );
  socket.receive({ method: "$/open", params: { id: 1 } });
  const stream = await opening;
  socket.receive({ id: 3, result: "second" });
  socket.receive({ method: "$/event", params: { id: 1, data: 42 } });
  assert.equal(await second, "second");
  assert.equal((await stream.next()).value, 42);
  const event = stream.next();
  controller.abort();
  await assert.rejects(event, { name: "AbortError" });
  assert.deepEqual(socket.frames.at(-1), {
    jsonrpc: "2.0",
    method: "$/cancel",
    params: { id: 1 },
  });
  socket.receive({ method: "$/event", params: { id: 1, data: 50 } });
  socket.receive({ id: 2, result: "first" });
  assert.equal(await first, "first");
  const pending = session.request("last", {}, {}, identity);
  const result = assert.rejects(pending, InterruptedStreamError);
  await session.close();
  await result;
  await session.close();
  await assert.rejects(
    session.request("again", {}, {}, identity),
    InterruptedStreamError,
  );
  assert.equal(tickets, 1);
  assert.equal(socket.frames.length, 5);
  assert.equal(socket.readyState, 3);
});

function mockWebRTC(t) {
  class Peer extends EventTarget {
    static instance;
    constructor(config) {
      super();
      this.config = config;
      Peer.instance = this;
    }
    addTransceiver(kind, options) {
      assert.equal(kind, "video");
      assert.equal(options.direction, "recvonly");
    }
    async createOffer() {
      return { type: "offer", sdp: "sdp" };
    }
    async setLocalDescription() {
      this.dispatchEvent(
        Object.assign(new Event("icecandidate"), {
          candidate: {
            candidate: "candidate",
            toJSON: () => ({ candidate: "a", sdpMid: "0" }),
          },
        }),
      );
      this.dispatchEvent(
        Object.assign(new Event("icecandidate"), { candidate: null }),
      );
    }
    receiveTrack(track, receiver = {}) {
      this.dispatchEvent(
        Object.assign(new Event("track"), { track, receiver, streams: [] }),
      );
    }
    async setRemoteDescription(offer) {
      this.answer = offer;
    }
    async getStats() {
      return [{ type: "inbound-rtp", framesDecoded: 1 }];
    }
    close() {
      this.signalingState = "closed";
    }
  }
  t.mock.property(globalThis, "WebSocket", Socket);
  globalThis.MediaStream = class {
    tracks = [];
    addTrack(track) {
      this.tracks.push(track);
    }
  };
  globalThis.RTCPeerConnection = Peer;
  t.after(() => {
    delete globalThis.RTCPeerConnection;
    delete globalThis.MediaStream;
  });
  return Peer;
}

test("browser offer precedes ICE, viewer exposes tracks, frames, stats and cleanup", async (t) => {
  const Peer = mockWebRTC(t);
  const viewer = await connectViewer({ baseUrl }, "/view", {}, {}, decode);
  assert.equal(Socket.last.protocol, "canon.webrtc.v1");
  assert.deepEqual(Socket.last.frames, [
    { type: "offer", sdp: "sdp" },
    { type: "candidate", candidate: "a", sdpMid: "0" },
    { type: "ice_complete" },
  ]);
  Socket.last.receive({ type: "answer", sdp: "remote" });
  Peer.instance.receiveTrack("video");
  assert.deepEqual(viewer.stream.tracks, ["video"]);
  assert.deepEqual(viewer.streams, [viewer.stream]);
  await viewer.waitForFirstFrame();
  assert.equal(Peer.instance.answer.sdp, "remote");
  Socket.last.receive({ type: "state", state: "closed" });
  await viewer.closed;
  assert.equal(Socket.last.readyState, 3);
  assert.equal(Peer.instance.signalingState, "closed");
});

test("a relay viewer keeps its ICE credentials and listeners separate from a default viewer", async (t) => {
  const Peer = mockWebRTC(t);
  const controller = new AbortController();
  const createPeerConnection = t.mock.fn((config) => {
    const peer = new Peer({ ...config, iceTransportPolicy: "relay" });
    peer.addEventListener("track", ({ receiver }) => {
      receiver.jitterBufferTarget = 0;
    });
    return peer;
  });
  const relay = await connectViewer(
    { baseUrl },
    "/view",
    {},
    { createPeerConnection, signal: controller.signal },
    decode,
  );
  const relaySocket = Socket.last;
  const relayPeer = Peer.instance;
  const viewer = await connectViewer({ baseUrl }, "/view", {}, {}, decode);
  const defaultPeer = Peer.instance;
  assert.equal(createPeerConnection.mock.callCount(), 1);
  assert.deepEqual(relayPeer.config, {
    iceServers,
    iceTransportPolicy: "relay",
  });
  assert.deepEqual(defaultPeer.config, { iceServers });
  assert.deepEqual(relaySocket.frames, Socket.last.frames);
  const receiver = {};
  relayPeer.receiveTrack("video", receiver);
  assert.equal(receiver.jitterBufferTarget, 0);
  assert.deepEqual(relay.stream.tracks, ["video"]);
  assert.deepEqual(viewer.stream.tracks, []);

  controller.abort();
  await assert.rejects(relay.closed, { name: "AbortError" });
  assert.equal(relayPeer.signalingState, "closed");
  assert.equal(relaySocket.readyState, 3);
  assert.equal(Socket.last.readyState, Socket.OPEN);
  viewer.close();
  await viewer.closed;
  assert.equal(defaultPeer.signalingState, "closed");
  assert.equal(Socket.last.readyState, 3);
});

test(
  "abort releases a custom peer while its offer is pending",
  { timeout: 2000 },
  async (t) => {
    const Peer = mockWebRTC(t);
    const controller = new AbortController();
    const started = Promise.withResolvers();
    const options = {
      signal: controller.signal,
      createPeerConnection(config) {
        const peer = new Peer(config);
        peer.createOffer = () => {
          started.resolve();
          return new Promise(() => {});
        };
        return peer;
      },
    };
    const opening = connectViewer({ baseUrl }, "/view", {}, options, decode);
    await started.promise;
    controller.abort();
    await assert.rejects(opening, { name: "AbortError" });
    assert.equal(Peer.instance.signalingState, "closed");
    assert.equal(Socket.last.readyState, 3);
  },
);

test("a failed peer factory closes signaling and propagates the original error", async (t) => {
  mockWebRTC(t);
  const failure = new Error("Cannot create peer");
  const options = {
    createPeerConnection() {
      throw failure;
    },
  };
  await assert.rejects(
    connectViewer({ baseUrl }, "/view", {}, options, decode),
    (error) => error === failure,
  );
  assert.deepEqual(Socket.last.frames, []);
  assert.equal(Socket.last.readyState, 3);
});
