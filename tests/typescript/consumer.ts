import {
  createClient,
  ProjectLimitReached,
  type Channel,
  type Project,
  type ViewerSession,
} from "./index.js";

declare const process: { argv: string[] };
const baseUrl = process.argv[2];
if (!baseUrl) throw new Error("Missing test server address");

function equal<T>(actual: T, expected: T): void {
  if (actual !== expected)
    throw new Error("Unexpected value " + String(actual));
}

const client = createClient({ baseUrl, credentials: "include" });
const projects = client.workspace.projects;
const projectId = "00000000-0000-0000-0000-000000000001";
const input = { projectId, displayName: "Demo" };
const project: Project = await projects.create(input);
equal(project.projectId, projectId);
equal(project.description, "default");
equal(project.status, "open");
equal(project.price, "3.01");
equal(project.displayName, "Demo");
equal(
  (await projects.create({ ...input, description: null })).description,
  null,
);
equal((await projects.list()).length, 0);
equal(
  await projects.rename({ displayName: "New", traceKey: "test", ownerId: 3 }),
  "New:test:3",
);
try {
  await projects.create({ ...input, displayName: "full" });
  throw new Error("Expected an error");
} catch (error) {
  if (!(error instanceof ProjectLimitReached)) throw error;
  const limit: number = error.data.limit;
  equal(limit, 3);
}

const events: number[] = [];
for await (const event of projects.events({ timeoutMs: 5000 }))
  events.push(event);
equal(events.join(","), "1,2");
let seen = 0;
for await (const event of projects.changes()) {
  if (event.kind === "started") equal(event.workerId, 42);
  if (event.kind === "finished") {
    equal(event.itemCount, 5);
    equal(event.resultName, "final");
  }
  seen++;
}
equal(seen, 2);
const layout = await projects.saveLayout({
  layout: {
    panels: [{ panel_id: 1, panelId: "extension", zoom: 1.25, future: null }],
    schemaVersion: 2,
    custom_key: "preserved",
  },
});
equal(layout.panels[0]?.panel_id, 1);
equal(layout.panels[0]?.panelId, "extension");
equal(layout.panels[0]?.zoom, 1.25);
equal(layout.panels[0]?.future, null);
equal(layout.schemaVersion, 2);
equal(layout.custom_key, "preserved");

const file = await projects.file();
equal(file.size, 2);
const response: Response = await projects.streamFile();
equal(response.bodyUsed, false);
equal(response.headers.get("content-type"), "application/octet-stream");
equal((await response.bytes()).join(","), "255,0");
equal(await projects.upload({ file }), 2);
equal(await projects.count(), 2);
equal(await projects.count({ limit: 7 }), 7);
const messages: string[] = [];
for await (const text of projects.messages()) messages.push(text);
equal(messages.join(""), "hello");

const channel: Channel<number, string> = await projects.terminal();
channel.send(42);
for await (const message of channel) {
  equal(message, "42");
  break;
}
channel.close();

const openViewer: () => Promise<ViewerSession> = projects.view;
equal(typeof openViewer, "function");
const cancelled = new Error("Viewer cancelled");
try {
  await projects.view({
    signal: AbortSignal.abort(cancelled),
    createPeerConnection(config) {
      return new RTCPeerConnection({ ...config, iceTransportPolicy: "relay" });
    },
  });
  throw new Error("Expected cancellation");
} catch (error) {
  equal(error, cancelled);
}
equal("secretTool" in projects, false);
console.log("TypeScript client passed against live Canon");
