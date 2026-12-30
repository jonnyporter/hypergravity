// Stands in for the native shell. Every answer is synthetic; nothing here reaches a helper.
import { answers, routes } from "virtual:book";
import * as samples from "./samples.js";

const query = new URLSearchParams(location.search);
const scene = query.get("scene") ?? "home";
const unanswered = (window.__bookUnanswered = new Set());
const calls = (window.__bookCalls = []);

// The start page of the Mac picture book has its own nine sessions.
const homeSessions = [
  ["Harbor", "Delivery dates across time zones", "needs_you", "checks_failed", "One check failed"],
  ["Harbor", "Track returned parcels", "working", "writing", "Editing Returns.swift"],
  ["Windward", "Fix the chart legend on compact screens", "ready", "checked", "32 checks passed"],
  ["Field Notes", "Import historic station records", "needs_you", "clash", "Changes overlap in Import.swift"],
  ["Windward", "Forecast accuracy by region", "done", "in_main", "Merged into main"],
  ["Field Notes", "Compare hourly measurements", "working", "checking", "Running tests"],
  ["Harbor", "Export a customs manifest", "ready", "changed", "3 files changed"],
  ["Windward", "Rename weather stations", "done", "answered", "Answered"],
  ["Field Notes", "Redraw the map when zooming", "ready", "unchecked", "Not checked yet"],
].map(([project, title, state, why, line], index) => ({
  ...samples.sessions[0], id: String(index), title, workspace_path: `/example/${project}`, project_path: `/example/${project}`, copy_of: null,
  agent_id: "codex", updated_at: "2026-12-25T19:00:00Z", created_at: "2026-12-25T12:00:00Z",
  plan_steps: index ? [] : [{ title: "Find the local cutoff", status: "done" }, { title: "Adjust the calculation", status: "done" }, { title: "Verify weekend delivery", status: "pending" }],
  work: index ? { state, why, line } : { state, why, line, checks: { state: "failed", name: "DeliveryTests", passed: 83, failed: 1, first_failure: "Expected Friday in Boise, got Saturday" }, next: { do: "fix_checks", title: "Fix the failed check" } },
}));
const sessions = ["home", "conversation", "team-active", "team-review", "team-complete", "agents", "swarm", "small", "narrow"].includes(scene) ? homeSessions : samples.sessions;

const given = {
  "GET /api/status": answers.statusPC,
  "GET /api/agents": { supports_management: true, agents: samples.agents },
  "GET /api/models": { models: samples.pcModels, places: [{ path: "C:\\Models", name: "Models", kind: "own", state: "there", models: 3 }, { path: "D:\\Weights", name: "NVMe Weights", kind: "added", state: "there", models: 1 }], engines: { llama_cpp: { there: true } }, looking: false },
  "GET /api/models/suggested": { models: samples.offers },
  "GET /api/models/search": { models: samples.offers },
  "GET /api/workers": samples.workers,
  "GET /api/races/race-1": samples.race,
  "GET /api/sessions": { sessions, archived_count: 0 },
  "GET /api/sessions/archived": { sessions: [] },
  "GET /api/pending": { approvals: [], questions: [] },
  "GET /api/sessions/0/changes": samples.changes,
  "GET /api/sessions/0/checks": samples.checks,
  "GET /api/voices": samples.voices,
  "GET /api/snippets": {},
  "GET /api/keys": {},
  "GET /api/groups": { groups: [] },
  "GET /api/overview": { sessions, pending: { approvals: [], questions: [] }, archived_count: 2 },
  "GET /api/workspaces/suggested": { folders: [
    { path: "/example/Harbor", name: "Harbor", short_path: "~/Harbor", has_git: true, open_files: 2, kind: "swift" },
    { path: "/example/Windward", name: "Windward", short_path: "~/Windward", has_git: true, open_files: 0, kind: "node" },
    { path: "/example/FieldNotes", name: "FieldNotes", short_path: "~/FieldNotes", has_git: true, open_files: 0, kind: "swift" },
  ], looking: false },
};

// Each part of the app brings its samples: `given` by "GET /api/…", `operations` by the name of the
// call (a value, or a function of the request) and `native` by the name of the command.
const parts = Object.values(import.meta.glob("./scenes/*.js", { eager: true }));
const operations = Object.assign({}, ...parts.map((part) => part.operations));
const native = Object.assign({}, ...parts.map((part) => part.native));
Object.assign(given, ...parts.map((part) => part.given));
const valueOf = (one, ...args) => structuredClone(typeof one === "function" ? one(...args) : one);

function detail(id) {
  const session = sessions.find((one) => one.id === id) ?? sessions[0];
  let messages = scene === "conversation" ? samples.longConversation : samples.conversation;
  if (scene.startsWith("team") || scene === "agents") {
    const calls = scene === "agents" ? samples.together : samples.team(scene === "team-review", scene !== "team-active");
    messages = [{ ...samples.conversation[0], content: "Split this work between three agents." }, { ...samples.conversation[1], content: "", tool_calls: calls }];
  }
  return { session, messages, pending_approvals: [], pending_questions: [], queued_steers: [], is_active: scene === "team-active", active_state: scene === "team-active" ? "running_tool" : "idle" };
}

function answer(request) {
  if (request.operation in operations) return valueOf(operations[request.operation], request, { scene, query, sessions });
  const route = routes[request.operation];
  if (!route) return null;
  const path = route.path.replace(/\{(\w+)\}/g, (_, field) => String(request[field] ?? request.id ?? request.session_id ?? field)).split("?")[0];
  const key = `${route.method} ${path}`;
  calls.push(key);
  const one = path.match(/^\/api\/sessions\/([^/]+)$/);
  if (route.method === "GET" && one && one[1] !== "search") return detail(one[1]);
  const value = given[key] ?? answers[key];
  if (value !== undefined && value !== null) return valueOf(value, request, { scene, query, sessions });
  unanswered.add(`${request.operation}: ${key}`);
  if (route.method === "GET") throw JSON.stringify({ status: 404, detail: "This has no sample." });
  return {};
}

let nextCallback = 1;
const callbacks = new Map();
window.__TAURI_INTERNALS__ = {
  metadata: { currentWindow: { label: "main" }, currentWebview: { windowLabel: "main", label: "main" } },
  transformCallback(callback, once) {
    const id = nextCallback++;
    callbacks.set(id, (value) => {
      if (once) callbacks.delete(id);
      callback?.(value);
    });
    window[`_${id}`] = callbacks.get(id);
    return id;
  },
  unregisterCallback: (id) => callbacks.delete(id),
  runCallback: (id, value) => callbacks.get(id)?.(value),
  convertFileSrc: (path) => path,
  async invoke(command, args = {}) {
    if (command === "server_status" || command === "ensure_server_started") return { online: true, managedByApp: true, lastError: null };
    if (command === "api_call") return answer(args.request);
    if (command === "stream_open") return `stream-${nextCallback++}`;
    if (command === "plugin:event|listen") return nextCallback++;
    if (command === "plugin:window|is_maximized") return false;
    if (command in native) return valueOf(native[command], args, { scene, query });
    if (command === "set_global_keys") return [];
    if (command === "get_open_at_login") return { isOn: true, isBlocked: false };
    if (command === "get_idle_state") return { idleSeconds: 0, isLocked: false };
    window.__bookNative?.(command, args);
    return null;
  },
};
window.__TAURI_EVENT_PLUGIN_INTERNALS__ = { unregisterListener() {} };

// `?window=settings&page=voice` draws another window of the app, `?open=1` opens that session.
const kind = query.get("window") ?? "main";
window.__HG_WINDOW__ = { kind, path: query.get("page") ?? undefined, id: query.get("id") ?? undefined };
if (scene !== "welcome") localStorage.setItem("hypergravity.welcomed.v1", "1");
for (const [key, value] of query) if (key.startsWith("ls.")) localStorage.setItem(key.slice(3), value);
const chosen = JSON.parse(localStorage.getItem("hypergravity.prefs.v1") ?? "{}");
localStorage.setItem("hypergravity.prefs.v1", JSON.stringify({ ...chosen, listOrder: "project", ...Object.fromEntries([...query].filter(([key]) => key.startsWith("pref.")).map(([key, value]) => [key.slice(5), JSON.parse(value)])) }));
await import("/src/main.tsx");
const open = query.get("open") ?? (["conversation", "team-active", "team-review", "team-complete", "agents"].includes(scene) ? "0" : null);
if (open !== null && kind === "main") (await import("/src/state/window.ts")).showSession(open, { side: query.get("side") ?? undefined });
