// Settings, Pair a phone, Welcome and About.
import * as samples from "../samples.js";
import { given as ofPanels } from "./panels.js";
import { toolsQuestion } from "./pc-tools.js";
import { given as ofProject } from "./project.js";
import { operations as ofRules } from "./rules.js";

const settings = {
  version: "0.1.0", pid: 4242, started_by: "app", port: 8765, default_workspace: "C:\\Users\\Sam\\Projects", default_model: "default",
  lm_studio_url: "http://127.0.0.1:1234", relay_enabled: true, relay_connected: true, check_finished_work: "free",
  config_path: "C:\\Users\\Sam\\.hypergravity\\config.json", db_path: "C:\\Users\\Sam\\.hypergravity\\hypergravity.db",
};

const grants = [
  { owner: "1", project: "C:\\Projects\\Harbor", title: "Prepare the customs export", allowed: { what: "app excel", kind: "app", name: "Excel", line: "Excel", until: "session" } },
  { owner: "C:\\Projects\\Windward", project: "C:\\Projects\\Windward", title: "", allowed: { what: "app figma", kind: "app", name: "Figma", line: "Figma", until: "project" } },
];

const inDays = (days) => new Date(Date.now() + days * 86_400_000 + 60_000).toISOString();
const places = [
  { id: "local", name: "Sam’s computer", kind: "local", state: "ready", models: [], agents: [], missing: [] },
  { id: "workstation", name: "Workstation", kind: "mac", state: "ready", route: "lan", os: "windows", arch: "x86_64", helper_version: "0.1.0", missing: [], agents: [], models: [{ id: "qwen", name: "Qwen3 Coder 32B (RTX 4090)", loaded: true }] },
  { id: "buildbox", name: "Buildbox", kind: "ssh", state: "ready", host: "buildbox", os: "linux", arch: "x86_64", helper_version: "0.1.0", missing: [], models: [], agents: [], preflight: { python_version: "3.12.4", git_version: "2.45.1", free_disk_gb: 412.4, has_engine: false }, projects: [{ path: "/home/sam/Projects/Harbor" }] },
  { id: "field", name: "Field MacBook", kind: "mac", state: "offline", route: "relay", os: "darwin", missing: [], models: [], agents: [] },
];
const devices = [
  { id: "ada", name: "Ada iPhone", kind: "phone", model: "iPhone 17", app: "0.1.0", connected: true, route: "lan", rights: "all", allow_terminal: false },
  { id: "ipad", name: "Harbor iPad", kind: "phone", model: "iPad", app: "0.1.0", connected: false, route: null, rights: "answer", last_seen: inDays(-1) },
];
const guests = [
  { id: "g1", session_id: "1", session_title: "Delivery dates across time zones", expires_at: inDays(7), waiting_suggestions: 0 },
  { id: "g2", session_id: "2", session_title: "Prepare the customs export", expires_at: inDays(0.2), waiting_suggestions: 2 },
];

// ?agents=setup: each way an agent may not be ready.
const notReady = [
  { id: "claude", name: "Claude Code", kind: "builtin", state: "signed_out", sign_in_on: ["mac", "phone"], detail: "Claude Code isn’t signed in on this computer.", models: [] },
  { id: "codex", name: "Codex", kind: "builtin", state: "signed_out", sign_in_on: ["mac"], sign_in: { state: "waiting", on: "mac", link: "https://auth.example.com/device", code: "HRBR-4821", line: "Type this code on the page that has opened." }, models: [] },
  { id: "kiro", name: "Kiro", kind: "builtin", state: "signed_out", sign_in_on: [], sign_in_asks: true, models: [] },
  { id: "opencode", name: "OpenCode", kind: "builtin", state: "missing", detail: "OpenCode isn’t installed on this computer.", install: { page: "https://opencode.ai", command: "curl -fsSL https://opencode.ai/v2/install | bash" }, models: [] },
  { id: "copilot", name: "GitHub Copilot", kind: "builtin", state: "too_old", version: "0.2.1", detail: "GitHub Copilot is too old for Hypergravity.", command: "npm install -g @github/copilot", models: [] },
  { id: "pi", name: "Pi", kind: "builtin", state: "ready", version: "0.61.0", can_check_update: true, notes: ["2 providers"], models: [] },
];
const external = (enabled) => ({ enabled, port: enabled ? 8791 : null, connected_clients: enabled ? 1 : 0, tools: Array.from({ length: 14 }, (_, index) => `tool-${index}`) });

const undone = { required: true, tasks: [], checks: null, afterwards: null, warning: null, undo: "You can add it again later.", reversible: true, destructive: false, code: "sample" };
const questions = {
  "DELETE /api/agents/accounts/claude%3Aharbor": ["Remove account “Claude Code, Harbor Logistics”?", "Remove account", "Sessions stay, and its sign-in folder stays on disk."],
  "DELETE /api/devices/ada": ["Remove device “Ada iPhone”?", "Remove device", "iPhone 17", { undo: "You can pair it again." }],
  "PATCH /api/devices/ipad": ["Change access “Harbor iPad”?", "Change access", "Everything", { undo: "You can change this setting back." }],
};
// The last scene file decides, so what the others ask is passed on.
export const operations = {
  check_sure(request, ...rest) {
    const [title, action, fact, more] = questions[`${request.method} ${request.path}`] ?? [];
    if (title) return { ...undone, title, action, facts: [fact], ...more };
    return request.path.startsWith("/api/tools") ? toolsQuestion(request) : ofRules.check_sure(request, ...rest);
  },
};

let looks = 0;
let keys = [];
const keymap = () => ({ version: 1, path: "C:\\Users\\ada\\.hypergravity\\keybindings.json", overrides: keys, issues: [], error: null });

const binding = {
  host_kind: "github", host_account: "ada-harbor", tracker_kind: "linear", tracker_project: "HAR", tracker_account: "ada@example.org", tracker_url: "https://linear.app",
};

export const given = {
  "GET /api/project": (request, more) => ({ ...ofProject["GET /api/project"](request, more), ...(more.query.get("page") === "trackers" && binding) }),
  "GET /api/keys": (_, { query }) => {
    if (query.get("keys") === "changed" && !keys.length) keys = [{ command: "findFile", key: "g", modifiers: ["command", "option", "shift"], when: "files" }, { command: "pin", key: null, modifiers: [], when: "everywhere" }];
    return keymap();
  },
  "PUT /api/keys": ({ payload }) => {
    if (payload.bindings.some(({ key }) => key === "w")) throw "Ctrl+W belongs to macOS and can’t be changed.";
    keys = payload.bindings;
    return keymap();
  },
  "GET /api/agents": (_, { query }) => ({ supports_management: true, agents: query.get("agents") === "setup" ? notReady : samples.agents }),
  "GET /api/agents/mcp": external(false),
  "PATCH /api/agents/mcp": ({ enabled }) => ({ ...external(enabled), config_snippet: JSON.stringify({ mcpServers: { hypergravity: { command: "hyg", args: ["mcp"] } } }, null, 2) }),
  "POST /api/agents/mcp/rotate": { rotated: true },
  "GET /api/settings": settings,
  "GET /api/widgets": { widgets: [] },
  "GET /api/computer": (_, { query }) => ({ is_there: query.get("hands") === "1", is_on: true, asks: "each", text: "", permissions: [] }),
  "GET /api/computer/grants": (_, { query }) => ({ grants: query.get("hands") === "1" ? grants : [] }),
  "GET /api/computer/learned": { learned: [] },
  "GET /api/storage": {
    conversations: 48_200_000, kept: 100_000_000,
    projects: [{
      path: "C:\\Users\\Sam\\Projects\\Harbor", checkpoints: 300_000_000,
      copies: { copy_count: 3, total_bytes: 6_400_000_000, clearable_bytes: 2_100_000_000, folders: [{ copy: "harbor-1", path: "node_modules", bytes: 1_400_000_000, safe: true }, { copy: "harbor-2", path: "web/dist", bytes: 700_000_000, safe: true }] },
    }],
  },
  "POST /api/storage": { done: true },
  "GET /api/doctor": [
    { part: "helper", result: "fine", text: "Hypergravity runs" },
    { part: "disk", result: "low", text: "12 GB free on this disk", folder: "C:\\Users\\Sam" },
    { part: "processes", result: "left", text: "2 commands of finished sessions still run", action: "processes" },
  ],
  "GET /api/diagnostics": { checks: [{ part: "helper", result: "fine" }], helper: [0, 1, 0], python: [3, 12, 4], macos: [], utc: 1767052800, errors: [], programs: [{ tool: "node", pid: 812, seconds: 300, memory_bytes: 210_000_000, cpu: 1.4 }], memory: [{ utc: 1767052800, used_gib: 21.4, total_gib: 63.8 }], secret: "never shown" },
  "GET /api/models/settings": { idle_minutes: 30, folder: "D:\\Models", folder_for_new: "D:\\Models", keep_read_gb: 20, run_with: "lmstudio", use_helper_models: true },
  "PATCH /api/models/settings": (body) => ({ idle_minutes: 30, folder: "D:\\Models", folder_for_new: "D:\\Models", keep_read_gb: 20, run_with: "lmstudio", use_helper_models: true, ...body }),
  "GET /api/places": (_, { query }) => ({ places: query.get("alone") === "1" ? places.slice(0, 1) : places }),
  "GET /api/places/buildbox": places[2],
  // `?window=pair` waits for a phone, and `&arrives=1` lets one in after the first look.
  "GET /api/devices": (_, { query }) => {
    const kind = query.get("window");
    looks += 1;
    if (kind === "pair") return { devices: query.has("arrives") && looks > 2 ? [{ id: "new", name: "iPhone", connected: true, route: "direct", rights: "all" }] : [], paired_before: false, old_phone_here: false };
    if (kind !== "settings") return kind === "welcome" ? { devices: [] } : ofPanels["GET /api/devices"];
    return { devices: query.get("alone") === "1" ? [] : devices, paired_before: true, old_phone_here: false };
  },
  "POST /api/pairing": ({ kind, rights }) => ({ pairing_uri: "hypergravity://pair?v=3&n=Harbor&k=Zm9yLXRoZS1nYWxsZXJ5LW9ubHk&u=192.168.1.20%3A8765", seconds: 600, kind, rights }),
  "DELETE /api/pairing": { status: "canceled" },
  "GET /api/guests": (_, { query }) => ({ links: query.get("alone") === "1" ? [] : guests }),
};
