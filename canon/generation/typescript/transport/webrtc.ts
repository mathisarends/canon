import type { ClientConfig, Params, RequestOptions } from "./http.js";
import { Connection } from "./sockets.js";
import {
  InterruptedStreamError,
  type DecodeError,
  type Problem,
} from "./values.js";

interface Welcome {
  type: "session";
  offerer: "browser" | "peer";
  audio: RTCRtpTransceiverDirection;
  video: RTCRtpTransceiverDirection;
  iceServers: RTCIceServer[];
}

type Signal =
  | { type: "answer" | "offer"; sdp: string }
  | ({ type: "candidate" } & RTCIceCandidateInit)
  | { type: "ice_complete" }
  | { type: "state"; state: RTCPeerConnectionState }
  | { error: Problem };

export interface ViewerOptions extends RequestOptions {
  localStream?: MediaStream;
  createPeerConnection?: (config: RTCConfiguration) => RTCPeerConnection;
}

export interface ViewerSession {
  readonly stream: MediaStream;
  readonly streams: readonly MediaStream[];
  readonly state: RTCPeerConnectionState;
  readonly closed: Promise<void>;
  waitForFirstFrame(signal?: AbortSignal): Promise<void>;
  getStats(): Promise<RTCStatsReport>;
  close(): void;
}

const reverse: Record<RTCRtpTransceiverDirection, RTCRtpTransceiverDirection> =
  {
    sendonly: "recvonly",
    recvonly: "sendonly",
    sendrecv: "sendrecv",
    inactive: "inactive",
    stopped: "stopped",
  };

export async function connectViewer(
  config: ClientConfig,
  path: string,
  params: Params,
  options: ViewerOptions,
  error: DecodeError,
): Promise<ViewerSession> {
  const connection = await Connection.open(
    config,
    path,
    params,
    options,
    "canon.webrtc.v1",
  );
  let session: Viewer | undefined;
  try {
    const next = await connection.next();
    if (next.done) throw new InterruptedStreamError("WebRTC session missing");
    const welcome = next.value as Welcome | { error: Problem };
    if ("error" in welcome) throw error(welcome.error);
    if (welcome.type !== "session")
      throw new InterruptedStreamError("Expected WebRTC session");
    connection.signal?.throwIfAborted();
    session = new Viewer(connection, welcome.iceServers, options);
    await session.start(welcome, options, error);
    return session;
  } catch (failure) {
    if (session) session.close();
    else connection.close();
    throw failure;
  }
}

class Viewer implements ViewerSession {
  readonly stream = new MediaStream();
  readonly streams: MediaStream[] = [];
  closed: Promise<void> = Promise.resolve();
  private readonly connection: Connection;
  private readonly peer: RTCPeerConnection;
  private readonly listeners = new AbortController();
  private readonly candidates: Signal[] = [];
  private sent = false;

  constructor(
    connection: Connection,
    iceServers: RTCIceServer[],
    options: ViewerOptions,
  ) {
    this.connection = connection;
    const config = { iceServers };
    this.peer = options.createPeerConnection
      ? options.createPeerConnection(config)
      : new RTCPeerConnection(config);
  }

  private listen(): void {
    const options = { signal: this.listeners.signal };
    this.peer.addEventListener(
      "track",
      (event) => {
        this.stream.addTrack(event.track);
        for (const stream of event.streams.length
          ? event.streams
          : [this.stream]) {
          if (!this.streams.includes(stream)) this.streams.push(stream);
        }
      },
      options,
    );
    this.peer.addEventListener(
      "icecandidate",
      (event) => {
        const signal: Signal = event.candidate?.candidate
          ? { type: "candidate", ...event.candidate.toJSON() }
          : { type: "ice_complete" };
        if (this.sent) this.connection.send(signal);
        else this.candidates.push(signal);
      },
      options,
    );
  }

  get state(): RTCPeerConnectionState {
    return this.peer.connectionState;
  }

  async start(
    welcome: Welcome,
    options: ViewerOptions,
    error: DecodeError,
  ): Promise<void> {
    const { signal } = this.connection;
    signal?.throwIfAborted();
    this.listen();
    const aborted = new Promise<never>((_, reject) => {
      signal?.addEventListener("abort", () => reject(signal.reason), {
        signal: this.listeners.signal,
      });
    });
    if (welcome.offerer === "browser") {
      for (const kind of ["audio", "video"] as const) {
        const direction = reverse[welcome[kind]];
        if (direction === "inactive") continue;
        const track = options.localStream
          ?.getTracks()
          .find((item) => item.kind === kind);
        this.peer.addTransceiver(
          direction === "recvonly" ? kind : (track ?? kind),
          { direction },
        );
      }
      await Promise.race([this.offer(), aborted]);
    } else {
      for (const track of options.localStream?.getTracks() ?? [])
        this.peer.addTrack(track);
    }
    this.closed = Promise.race([this.receive(error), aborted]).finally(() =>
      this.close(),
    );
    void this.closed.catch(() => undefined);
  }

  private async offer(): Promise<void> {
    await this.describe(await this.peer.createOffer());
  }

  private async describe(
    description: RTCSessionDescriptionInit,
  ): Promise<void> {
    await this.peer.setLocalDescription(description);
    this.connection.send({ type: description.type, sdp: description.sdp });
    this.sent = true;
    for (const item of this.candidates.splice(0)) this.connection.send(item);
  }

  private async receive(error: DecodeError): Promise<void> {
    for await (const message of this.connection) {
      const signal = message as Signal;
      if ("error" in signal) throw error(signal.error);
      switch (signal.type) {
        case "offer":
          await this.peer.setRemoteDescription(signal);
          await this.describe(await this.peer.createAnswer());
          break;
        case "answer":
          await this.peer.setRemoteDescription(signal);
          break;
        case "candidate":
          await this.peer.addIceCandidate(signal);
          break;
        case "ice_complete":
          await this.peer.addIceCandidate();
          break;
        case "state":
          if (signal.state === "failed")
            throw new InterruptedStreamError("Media connection failed");
          if (signal.state === "closed") return;
          break;
      }
    }
  }

  async waitForFirstFrame(signal?: AbortSignal): Promise<void> {
    while (this.peer.signalingState !== "closed") {
      signal?.throwIfAborted();
      const report = await this.getStats();
      let ready = false;
      report.forEach((value: RTCInboundRtpStreamStats) => {
        if (value.type === "inbound-rtp" && (value.framesDecoded ?? 0) > 0)
          ready = true;
      });
      if (ready) return;
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    throw new InterruptedStreamError("Video closed before the first frame");
  }

  getStats(): Promise<RTCStatsReport> {
    return this.peer.getStats();
  }

  close(): void {
    if (this.listeners.signal.aborted) return;
    this.listeners.abort();
    this.peer.close();
    this.connection.close();
  }
}
