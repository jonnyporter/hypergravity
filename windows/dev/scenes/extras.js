// Pages of tools, pictures in answers and what else stands around the message box.
// `?extra=` takes `previews`, `many`, `pictures`, `app` and `window` for a message with a captured one, with a comma between several.
// `?cloud=` offers Claude’s cloud for the project and chooses it: `ready`, `away` for a branch that is only here, `lost` for a start without an answer.
// `?helper=` lets the helper fail: `failed`, `stopping`, or `lmstudio` for one that waits for LM Studio.
// `?begin=` prepares a start: `queued` and `paused` wait for a model, `repos` offers three repositories, `phone` makes the sessions ones from an iPhone.
// `?box=` puts things into the message box, here or on the start page: `windows`, `clip`, and `hears` for a model that can hear.
const query = new URLSearchParams(location.search);
const wanted = (query.get("extra") ?? "").split(",").filter(Boolean);
const at = "2026-12-29T10:00:00Z";
const answer = (id, content) => ({ id, session_id: "0", role: "assistant", content, created_at: at, tool_calls: [] });
const fence = (kind, text) => `\`\`\`${kind}\n${text}\n\`\`\``;

const page = `<!doctype html><html><head><style>body{font:15px system-ui;margin:20px}td,th{padding:6px 14px;border-bottom:1px solid #ddd;text-align:left}button{padding:6px 12px}</style></head><body><h2>Delivery dates</h2><table><tr><th>City</th><th>Before</th><th>After</th></tr><tr><td>Boise</td><td>Saturday</td><td>Friday</td></tr><tr><td>Sydney</td><td>Sunday</td><td>Monday</td></tr></table><p><button>Compare again</button></p></body></html>`;
const drawing = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 120" width="400"><rect x="10" y="40" width="110" height="40" rx="8" fill="#9297ff"/><rect x="280" y="40" width="110" height="40" rx="8" fill="#6fd394"/><path d="M125 60h145" stroke="#888" stroke-width="3"/></svg>`;
const dot = "data:image/svg+xml;base64," + btoa(drawing);

const says = {
  previews: () => [answer("x1", `Here is how the dates change.\n\n${fence("html-preview", page)}\n\nThe order goes this way:\n\n${fence("svg", drawing)}\n\nThis one is still being written:\n\n\`\`\`html-preview\n<p>Not yet`)],
  many: () => [answer("x2", Array.from({ length: 8 }, (_, index) => `Drawing ${index + 1}\n\n${fence("svg", drawing)}`).join("\n\n"))],
  pictures: () => [answer("x3", `The map before the change:\n\n![The map of Boise](shots/map.png)\n\nOne that is gone ![](shots/gone.png) and one from the web ![Badge](https://img.example.com/badge.svg).\n\n![A drawing](${dot})\n\n![](C:\\elsewhere\\a.png)`)],
  app: () => [answer("x4", `${fence("mcp-app", JSON.stringify({ server: "maps", uri: "ui://maps/route", title: "Route planner" }))}\n\n${fence("mcp-app", JSON.stringify({ server: "gone", uri: "ui://gone" }))}`)],
  window: () => [{ ...answer("x5", "Does this cutoff fit?"), role: "user", attachments: [{ kind: "window", title: "Harbor notes", source: "window:Notepad", text: "The cutoff is at five.\nFriday in Boise, Monday in Sydney." }] }],
};

async function connect() {
  const { liveOf } = await import("/src/components/conversation/live.ts");
  const { sessionOf, win } = await import("/src/state/window.ts");
  const id = sessionOf(win.get());
  if (!id) return;
  const live = liveOf(id);
  live.set({ connection: "connected", forks: [] });
  const more = wanted.flatMap((name) => says[name]?.() ?? []);
  if (more.length) live.set({ messages: [...live.get().messages, ...more] });
}
if (wanted.length) {
  const look = setInterval(() => {
    if (!document.querySelector(".talk-page")) return;
    clearInterval(look);
    setTimeout(connect, 250);
  }, 50);
}

function picture() {
  const canvas = Object.assign(document.createElement("canvas"), { width: 900, height: 500 });
  const pen = canvas.getContext("2d");
  pen.fillStyle = "#1f2040";
  pen.fillRect(0, 0, 900, 500);
  pen.fillStyle = "#9297ff";
  pen.fillRect(120, 90, 300, 220);
  return canvas.toDataURL("image/png").split(",")[1];
}
const boxed = (query.get("box") ?? "").split(",").filter(Boolean);
async function fill() {
  const { app } = await import("/src/state/app.ts");
  const { putClipOf, putPicturesOf, putWindowsOf } = await import("/src/state/drafts.ts");
  const { start } = await import("/src/state/start.ts");
  const { sessionOf, win } = await import("/src/state/window.ts");
  const id = sessionOf(win.get());
  if (boxed.includes("hears")) app.set((now) => ({ agents: now.agents.map((agent) => ({ ...agent, models: agent.models?.map((model) => ({ ...model, accepts_audio: true })) })) }));
  if (boxed.includes("windows")) {
    const windows = [
      { kind: "window", id: "w1", title: "Harbor notes", source: "window:Notepad", text: "The cutoff is at five.\nFriday in Boise" },
      { kind: "window", id: "w2", title: "Rates and delivery days of every city that we ship to, all of them", source: "window:A program with quite a long name of its own", text: "" },
    ];
    const pictures = [`data:image/png;base64,${picture()}`];
    if (id) [putWindowsOf(id, windows), putPicturesOf(id, pictures)];
    else start.set({ windows, pictures });
  }
  if (boxed.includes("clip")) {
    const clip = { id: "c1", mime: "audio/mp4", data: "", duration_seconds: 83, size_bytes: 996_000 };
    if (id) putClipOf(id, clip);
    else start.set({ clip });
  }
}
if (boxed.length) {
  const look = setInterval(() => {
    if (!document.querySelector("[data-message-field]")) return;
    clearInterval(look);
    setTimeout(fill, 400);
  }, 50);
}
const cloud = query.get("cloud");
async function offerCloud() {
  const { api, ApiError } = await import("/src/api/client.ts");
  const { cloudStart } = await import("/src/components/composer/cloudStart.ts");
  const isAway = cloud === "away";
  api.listCloudSessions = async (_, inspect) => ({
    repository: "harbor/harbor", branch: "delivery-dates", available: true, agreed: false, warning: isAway, sessions: [],
    ...(inspect ? { pushed: !isAway, commits: isAway ? 2 : 0, files: 3 } : {}),
  });
  api.startCloud = async ({ text }) => {
    if (cloud === "lost") throw new ApiError("The connection was lost.", { status: 502 });
    return { id: "c9", remote: "session_example9", messages: [text], local: null, candidates: [] };
  };
  await cloudStart.look();
  cloudStart.choose();
}
if (cloud) {
  const look = setInterval(() => {
    if (!document.querySelector(".start-box")) return;
    clearInterval(look);
    setTimeout(offerCloud, 300);
  }, 50);
}
const helper = query.get("helper");
async function breakHelper() {
  const { app } = await import("/src/state/app.ts");
  const { store } = await import("/src/components/pc/models/store.ts");
  if (helper === "failed") app.set({ isConnected: false, connection: { online: false, managedByApp: false, lastError: "The Hypergravity helper is missing. Install the app again." } });
  if (helper === "stopping") app.set({ isConnected: false, stops: 3 });
  if (helper === "lmstudio") {
    const { start } = await import("/src/state/start.ts");
    store.set({ settings: { ...store.get().settings, run_with: "lmstudio" } });
    app.set((now) => ({ status: { ...now.status, lm_studio_online: false }, sessions: now.sessions.map((one) => ({ ...one, agent_id: "local" })) }));
    start.set({ worker: app.get().models.models[0].id });
  }
}
if (helper) {
  const look = setInterval(async () => {
    const { app } = await import("/src/state/app.ts");
    if (!app.get().hasLoaded) return;
    clearInterval(look);
    setTimeout(breakHelper, 500);
  }, 100);
}
const begin = query.get("begin");
async function prepare() {
  const { api } = await import("/src/api/client.ts");
  const { app } = await import("/src/state/app.ts");
  const { projectDraft, putDraftOf } = await import("/src/state/drafts.ts");
  const { start, startPlace } = await import("/src/state/start.ts");
  if (begin === "phone") return app.set(({ sessions }) => ({ sessions: sessions.map((one) => ({ ...one, agent_id: "phone" })) }));
  if (begin === "repos") {
    const { win } = await import("/src/state/window.ts");
    api.getWorkspaceStarters = async (path) => ({ path, has_git: true, starters: [] });
    api.getProject = async () => ({ repos: ["Shop", "Server", "Labels"].map((name) => ({ id: name, name, rel_path: name.toLowerCase(), kind: "git" })), discovered_repos: [] });
    return win.set({ folder: "C:\\Work\\Harbor" });
  }
  api.listModelDownloads = async () => [{ id: "d1", repo: "qwen", display_name: "Qwen3 Coder 32B", state: begin === "paused" ? "paused" : "running", progress: 0.4 }];
  app.set(({ models }) => ({ models: { ...models, models: [...models.models, { ...models.models[0], id: "qwen3-coder-32b-new", display_name: "Qwen3 Coder 32B", state: "downloading", loaded: false, download_id: "d1" }] } }));
  putDraftOf(projectDraft(startPlace()), "Check the delivery dates in Boise");
  start.set({ worker: "download:d1" });
  setTimeout(() => document.querySelector("[aria-label^='Start when ready']")?.click(), 300);
}
if (begin) {
  const look = setInterval(async () => {
    const { app } = await import("/src/state/app.ts");
    if (!app.get().hasLoaded) return;
    clearInterval(look);
    setTimeout(prepare, 400);
  }, 100);
}
const refuse = (status, detail) => {
  throw JSON.stringify({ status, detail });
};

export const native = {
  capture_arm: ({ onEvent }) => void (window.__bookCapture = (event) => onEvent.onmessage(event)),
  clip_start: ({ onEvent }) => (setTimeout(() => onEvent.onmessage({ kind: "ready" }), 50), 1),
  speech_start: ({ onEvent }) => {
    window.__bookSpeech = (event) => onEvent.onmessage(event);
    setTimeout(() => window.__bookSpeech({ kind: "ready" }), 50);
    return 1;
  },
  sandbox_put: ({ html }) => ({ id: "1", address: URL.createObjectURL(new Blob([html], { type: "text/html" })) }),
};
export const operations = {
  get_raw_file: ({ path }) => (path.includes("gone") ? refuse(404, "This file is gone.") : { data_base64: picture(), mime_type: "image/png" }),
  get_mcp_app: ({ server }) => (server === "gone" ? refuse(404, "There is no such server.") : { html: page, csp: null, title: "Route planner", server_id: "maps", allowed_tools: ["route"] }),
};
