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
          iceServers: [],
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

test("browser offer precedes ICE, viewer exposes tracks, frames, stats and cleanup", async (t) => {
  class Peer {
    static instance;
    constructor() {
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
      this.onicecandidate({
        candidate: {
          candidate: "candidate",
          toJSON: () => ({ candidate: "a", sdpMid: "0" }),
        },
      });
      this.onicecandidate({ candidate: null });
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
  const viewer = await connectViewer({ baseUrl }, "/view", {}, {}, decode);
  assert.equal(Socket.last.protocol, "canon.webrtc.v1");
  assert.deepEqual(Socket.last.frames, [
    { type: "offer", sdp: "sdp" },
    { type: "candidate", candidate: "a", sdpMid: "0" },
    { type: "ice_complete" },
  ]);
  Socket.last.receive({ type: "answer", sdp: "remote" });
  Peer.instance.ontrack({ track: "video", streams: [] });
  assert.deepEqual(viewer.stream.tracks, ["video"]);
  assert.deepEqual(viewer.streams, [viewer.stream]);
  await viewer.waitForFirstFrame();
  assert.equal(Peer.instance.answer.sdp, "remote");
  Socket.last.receive({ type: "state", state: "closed" });
  await viewer.closed;
  assert.equal(Socket.last.readyState, 3);
  assert.equal(Peer.instance.signalingState, "closed");
});
