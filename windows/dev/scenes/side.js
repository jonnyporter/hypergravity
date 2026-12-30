// The panel at the right of a session, from `ParityBookTests.swift` and `MadeUpFiles.swift`.
// `?file=failed` shows a file that can't be read, `?preview=on` an app that is running.
const query = new URLSearchParams(location.search);
const refuse = (status, detail) => {
  throw JSON.stringify({ __hg_api_error__: true, status, detail });
};

const diff = `@@ -22,7 +22,9 @@
 struct DeliverySchedule {
     func deliveryDay(_ orderDate: Date, destination: TimeZone) -> Date {
-        let local = Calendar.current
-        let cutoffHour = 18
+        var local = Calendar(identifier: .gregorian)
+        local.timeZone = destination
+        let cutoffHour = local.isDateInWeekend(orderDate) ? 15 : 17
+        let day = local.startOfDay(for: orderDate)
         return CutoffMath.advance(from: day, hour: cutoffHour, in: local)
     }
 }
`;
const tests = `@@ -54,4 +54,5 @@
 func testBoiseFridayCutoff() {
-    XCTAssertEqual(day, .saturday)
+    XCTAssertEqual(day, .friday)
+    XCTAssertEqual(zone.identifier, "America/Boise")
 }
`;
const changes = {
  is_git_repo: true, branch: "hg/delivery-cutoff-0", tree: "tree-e4a91c2", can_tick: true, can_undo: true,
  files: [
    { path: "Shipping/Delivery.swift", status: "M", diff, is_own: true, content_hash: "hash-deliv-1", is_fine: false, parts: [{ id: "p1", header: "@@ -22,7 +22,9 @@", included: true, content_hash: "hunk-1" }] },
    { path: "Tests/DeliveryTests.swift", status: "M", diff: tests, is_own: true, content_hash: "hash-tests-1", is_fine: true, parts: [] },
  ],
  read_first: { total: 18, places: [{ path: "Shipping/Delivery.swift", first: 25, last: 28, reason: "Changes weekend cutoff hour from 18:00 to 15:00/17:00", weight: 10 }] },
  review: {
    state: "done", agent_id: "codex", tree: "tree-e4a91c2", is_stale: false,
    summary: "Destination calendar injection looks solid. Verify whether Saturday afternoon drop-offs should use 15:00 or roll straight to Monday.",
    notes: [{ path: "Shipping/Delivery.swift", line: 27, kind: "question", text: "Check if public holidays should share the 15:00 weekend cutoff." }],
  },
  comments: [
    { id: "c-1", path: "Shipping/Delivery.swift", line: 26, side: "new", excerpt: "local.timeZone = destination", body: "Keep Gregorian explicit here so user locale settings never shift ISO week numbers.", created_at: "2026-12-28T18:42:00Z" },
  ],
};
const key = (name, value, more = {}) => ({ name, value, ...more });
const env = {
  files: [
    {
      path: ".env", is_ignored: true, can_write: true, odd_lines: [],
      names: [
        key("STRIPE_KEY", null, { note: "Payments" }), key("STRIPE_WEBHOOK_SECRET", null), key("NEXT_PUBLIC_MAPS_TOKEN", null, { is_public: true }),
        key("DATABASE_URL", null, { note: "Where the orders are", differs_in: ["s2"] }), key("REDIS_URL", "redis://localhost:6379"), key("PORT", "3000"), key("DEBUG", "true"),
      ],
    },
  ],
  missing: [{ name: "MAIL_TOKEN", into: ".env", why: "code", path: "src/mail.ts", line: 4 }, { name: "MAIL_FROM", into: ".env", why: "example", path: ".env.example", line: 9 }],
  example: ".env.example", can_make: false, is_searching: false,
};
const kept = [{ id: "kept-1", at: "2026-12-25T14:02:00", session: "0", who: "Codex", names: ["PORT", "REDIS_URL"], is_gone: false }];

const dates = `from datetime import date, datetime

# Dates come from three systems, and each writes them in its own way.
FORMATS = ["%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y"]


class UnknownDate(ValueError):
    """The text is no date that we know."""


def parse(text: str, default: date | None = None) -> date:
    for form in FORMATS:
        try:
            return datetime.strptime(text.strip(), form).date()
        except ValueError:
            continue
    if default is not None:
        return default
    raise UnknownDate(f"{text!r} is no date")


def week(day: date) -> tuple[int, int]:
    year, number, _ = day.isocalendar()
    return year, number


def days_between(first: date, last: date) -> int:
    return abs((last - first).days) + 1
`;
const files = {
  "src/dates.py": { text: dates, marks: [{ kind: "changed", line: 10, count: 1 }, { kind: "new", line: 16, count: 2 }, { kind: "new", line: 24, count: 4 }] },
  "docs/notes.md": { text: "# Notes\n\nDates come from three systems. The oldest one writes `25.12.2026`, and nobody can change that any more, so we read all forms and write only one.\n" },
  "Shipping/Delivery.swift": { text: diff.split("\n").slice(1).filter((line) => !line.startsWith("-")).map((line) => line.slice(1)).join("\n") },
  "README.md": { text: "# Orders\n" },
  ".env": { kind: "env" },
  "server.pem": { kind: "secret" },
  "assets/logo.png": { kind: "picture", size: 820 },
  "data/carriers.csv": { kind: "table", size: 48_200, doc_meta: { can_edit_as_text: true, can_preview_table: true, sheets: ["Carriers", "Holidays"] } },
  "data/labels.zip": { kind: "archive", size: 5_820_000 },
  "data/briefing.mp3": { kind: "audio", size: 3_400_000, doc_meta: { duration_seconds: 212 } },
  "data/manifest.docx": { kind: "document", size: 24_000 },
};
const entry = (path, more = {}) => ({ name: path.split("/").pop(), path, is_folder: false, is_ignored: false, state: null, size: 120, ...more });
const folder = (path, more) => entry(path, { is_folder: true, ...more });
const folders = {
  "": [
    folder("assets"), folder("data"), folder("docs"), folder("node_modules", { is_ignored: true }), folder("src", { state: "changed" }), folder("tests"),
    entry(".env", { is_ignored: true }), entry(".env.example"), entry(".gitignore"), entry("README.md"), entry("package.json"), entry("pyproject.toml"), entry("server.pem"),
  ],
  assets: [entry("assets/logo.png")],
  data: [entry("data/briefing.mp3"), entry("data/carriers.csv"), entry("data/labels.zip"), entry("data/manifest.docx")],
  docs: [entry("docs/notes.md")],
  src: [entry("src/billing.ts"), entry("src/dates.py", { state: "changed" }), entry("src/importer.py", { state: "new" })],
  tests: [entry("tests/test_dates.py")],
};
const all = Object.values(folders).flat().filter((one) => !one.is_folder).map((one) => one.path);
const carriers = Array.from({ length: 420 }, (_, index) => [`CR-${1000 + index}`, ["Harbor Express", "Northline", "Boise Freight", "Coastal Post"][index % 4], ["Boise", "London", "Sydney"][index % 3], `${15 + (index % 4)}:00`, String(((index * 37) % 900) / 10)]);

const checks = {
  checks: [
    { id: "tests", name: "DeliveryTests", command: "swift test", is_chosen: true, result: { state: "failed", passed: 83, failed: 1, seconds: 12, first_failure: "Expected Friday in Boise, got Saturday", failures: ["testFridayCutoff"], where: "DeliveryTests", output: "Expected Friday in Boise, got Saturday" } },
    { id: "format", name: "Formatting", command: "swift format lint", is_chosen: true, result: { state: "passed", passed: 21, failed: 0, seconds: 2 } },
    { id: "types", name: "Types", command: "swift build", is_chosen: false, result: null },
  ],
  by_itself: true, rounds: 3,
};

export const given = {
  "GET /api/sessions/0/checks": checks,
  "GET /api/sessions/0/changes": changes,
  "GET /api/env/kept": kept,
  "GET /api/files/dropped": { dropped: [] },
  "GET /api/sessions/0/asked": {},
};
// `?asks=…` lets the first session wait for a yes: to a command, a change, a tool or work in another app.
const asks = {
  command: { tool_name: "run_command", command: "swift test --filter DeliveryTests && swift build -c release", sandboxed: true, arguments_json: JSON.stringify({ command: "swift test --filter DeliveryTests && swift build -c release" }) },
  change: { tool_name: "edit_file", arguments_json: JSON.stringify({ path: "Shipping/Delivery.swift" }), diff_preview: diff },
  tool: { tool_name: "use_tool", arguments_json: JSON.stringify({ tool: "tracker.create_issue", title: "Weekend cutoff", labels: ["delivery", "calendar"] }) },
};
asks.app = {
  tool_name: "app_press",
  arguments_json: JSON.stringify({
    kind: "step", title: "Press Send in Expenses?", window: "Expenses · April Manifest", text: "This submits the manifest report to accounting.",
    fields: [{ name: "To", value: "finance@example.org" }, { name: "Amount", value: "$48.00" }, { name: "Subject", value: "Harbor Friday Manifest" }],
    choices: [{ decision: "approve", words: "Go ahead" }, { decision: "reject", words: "Don’t" }],
  }),
};
const inExpenses = {
  live: true, is_there: true, is_on: true, is_working: true, now: "Filling customs total in Expenses", app: { id: "example.expenses", name: "Expenses" },
  work_list: { words: "1 done, 2 left", items: [
    { text: "Read Friday parcel totals from Harbor", state: "done" },
    { text: "Enter customs manifest amount in Expenses", state: "open" },
    { text: "Save PDF receipt into /example/Harbor/Receipts", state: "open" },
  ] },
  steps: [{ app: { id: "example.expenses", name: "Expenses" }, action: "fill", line: "Entered $48.00 in Customs Total", status: "done" }],
};
const asked = asks[query.get("asks")];
if (asked) {
  given["GET /api/pending"] = { approvals: [{ id: "ask-1", session_id: "0", session_title: "Delivery dates across time zones", tool_call_id: "call-1", created_at: "2026-12-25T19:00:00Z", ...asked }], questions: [] };
}

// `?several=1` lets the first session work in three repositories.
if (query.get("several")) {
  const repo = (id, more) => ({ id, name: id, rel_path: id, kind: "git", branch: "hg/delivery-cutoff-0", target: "main", remote: `git@example.com:harbor/${id}.git`, is_git_repo: true, files: [], tip: `${id}1`, tree: `${id}2`, target_tip: `${id}3`, ...more });
  const web = { path: "src/cutoff.ts", status: "M", diff: "--- a/src/cutoff.ts\n+++ b/src/cutoff.ts\n@@ -3,3 +3,3 @@\n export const cutoff = {\n-  weekend: 18,\n+  weekend: 15,\n };\n" };
  const repos = [
    repo("shipping", { files: changes.files, default_message: "Use the destination calendar for the Friday cutoff" }),
    repo("storefront", { files: [web], remote: null }),
    repo("carriers", { branch: "main" }),
  ];
  const main = (state, more) => ({ main: { state, branch: "main", ...more } });
  const totals = { added: 6, removed: 2, open_files: 1, commits: 0 };
  const isMerged = query.get("several") === "merged";
  const workRepos = [
    { ...repos[0], files: undefined, changes: { ...totals, files: 2 }, checks: { state: isMerged ? "passed" : "failed", passed: 83, failed: 1 }, ...main(isMerged ? "in_main" : "open", { ahead: 2 }), landing_state: isMerged ? "merged" : undefined },
    { ...repos[1], files: undefined, changes: { ...totals, files: 1 }, ...main(isMerged ? "in_main" : "open", { ahead: 1 }), landing_state: isMerged ? "merged" : undefined },
    { ...repos[2], files: undefined, ...main(isMerged ? "in_main" : "open", { ahead: 0 }) },
  ];
  given["GET /api/sessions/0/changes"] = { ...changes, repos };
  given["GET /api/sessions/0/checks"] = { ...checks, repos: [{ id: "shipping", name: "shipping", has_changes: true, checks: checks.checks.slice(0, 2) }, { id: "storefront", name: "storefront", has_changes: true, checks: [] }, { id: "carriers", name: "carriers", has_changes: false, checks: [] }] };
  given["GET /api/sessions"] = (_, { sessions }) => {
    Object.assign(sessions[0].work, { repos: workRepos, ...main(isMerged ? "in_main" : "open", { piece: "piece-1", lines: 9 }), landing_id: isMerged ? "land-1" : undefined, also: [{ do: isMerged ? "undo_merge" : "land", title: isMerged ? "Undo merge" : "Merge into main" }] });
    return { sessions, archived_count: 0 };
  };
}

const shell = (id, title, more = {}) => ({ id, session_id: "0", title, cwd: "C:\\example\\Harbor", status: "running", ...more });
const shells = query.get("shells") === "ended"
  ? Array.from({ length: Number(query.get("many") ?? 6) }, (_, index) => shell(`t${index + 1}`, `Tests ${index + 1}`, { status: "exited", exit_code: 0, is_history: true }))
  : query.get("shells") === "none" ? [] : [shell("t1", "Tests", { status: "exited", exit_code: 0, is_history: true }), shell("t2", "Harbor", { port: 5173 })];
const said = "PS C:\\example\\Harbor> swift test --filter DeliveryTests\r\n\x1b[32mTest Suite 'DeliveryTests' passed\x1b[0m\r\n  \x1b[31mBoise\x1b[0m expected Friday, see Shipping/Delivery.swift:27\r\n  \x1b[1mhttps://example.org/deliveries\x1b[0m\r\nPS C:\\example\\Harbor> ";
const send = (channel, event) => channel.onmessage(event);
const frame = (channel, value) => send(channel, { kind: "message", data: JSON.stringify(value) });

/** `?shells=ended|none|cut`: a terminal that answers, as `/ws/terminal/{id}` does. What was typed is in `__bookTyped`. */
const patch = setInterval(() => {
  const inside = window.__TAURI_INTERNALS__;
  if (!inside) return;
  clearInterval(patch);
  const { invoke } = inside;
  window.__bookTyped = [];
  inside.invoke = async (command, args) => {
    if (command === "stream_send" && args.streamId === "shell") window.__bookTyped.push(JSON.parse(args.data));
    if (command !== "stream_open" || args.kind.kind !== "terminal") return invoke(command, args);
    const tab = shells.find((one) => one.id === args.kind.id);
    setTimeout(() => {
      send(args.onEvent, { kind: "open" });
      if (query.get("shells") === "slow") return;
      if (query.get("shells") === "cut") return send(args.onEvent, { kind: "close", code: 1006, reason: "" });
      frame(args.onEvent, { type: "ready", is_history: Boolean(tab?.is_history) });
      frame(args.onEvent, { type: "output", data: btoa(said) });
      if (tab?.is_history) frame(args.onEvent, { type: "exit", code: 0 });
    }, 30);
    return "shell";
  };
}, 5);

const setup = { copy_path: "/example/Harbor-copies/delivery", session_id: "0", state: "failed", step: "npm install", line: "", missing: ["npm install"], terminal_id: "t1", updated_at: "" };
const ago = (minutes) => Date.now() / 1000 - minutes * 60 - 5;
const cloudSessions = [
  { id: "c1", remote: "session_example1", messages: ["Add tests for the date picker"], local: null, candidates: [{ name: "claude/date-picker", commit: "a1", timestamp: ago(5) }, { name: "calendar-format", commit: "b2", timestamp: ago(30) }] },
  { id: "c2", remote: "session_example2", messages: ["Look for slow queries in the report"], local: null, candidates: [] },
];
export const operations = {
  list_cloud_folders: () => ["/example/Harbor"],
  list_cloud_sessions: () => ({ sessions: cloudSessions }),
  get_session_setup: query.get("setup") === "failed" ? setup
    : query.get("setup") === "asks" ? { ...setup, state: "idle", missing: [], pending_commands: [{ command: "npm install && npm run seed", trust_hash: "a1", preview_url: "http://localhost:5173" }] }
    : { ...setup, state: "idle", missing: [], terminal_id: null },
  get_session_page: `<!doctype html><title>Page</title><style>body{margin:48px auto;max-width:900px;background:#0a0a0e;color:#eceae3;font:15px/1.5 sans-serif}</style><h1>Delivery dates across time zones</h1><p>2 files, 6 lines added and 3 removed.</p>`,
  list_terminals: { terminals: shells },
  create_terminal: () => shell("t9", "Harbor"),
  close_terminal: ({ id }) => ({ deleted: true, id, keep_log: false }),
  get_terminal_excerpt: ({ text }) => ({ text: text ?? "swift test --filter DeliveryTests" }),
  ...(query.get("asks") === "app" ? { get_session_computer: inExpenses } : {}),
  get_preview: () => {
    const port = query.get("preview") ? 1430 : null;
    return { port, url: port && `http://localhost:${port}/hole-fallback.png`, project_ports: port ? [port] : [], allowed_origins: [], simulator_udid: null, has_mac_view: false };
  },
  get_env: env,
  show_env_value: ({ name }) => ({ value: `made-up-${name.toLowerCase().replace(/_/g, "-")}` }),
  save_env: ({ set = {} }) => ({ saved: Object.keys(set ?? {}), odd_lines: [], would_change: [], also_in: [], env }),
  list_files: ({ path }) => ({ path: path ?? "", entries: folders[path ?? ""] ?? [] }),
  open_file: ({ path }) => {
    if (query.get("file") === "failed") refuse(500, "Couldn’t read this file.");
    const file = files[path] ?? { text: "" };
    return { path, kind: "text", version: "v1", can_write: true, why_not: null, is_in_copy: true, branch: "hg/delivery-cutoff-0", marks: [], size: 1200, ...file };
  },
  search_file_names: ({ query: words }) => ({ files: all.filter((path) => path.toLowerCase().includes(words.toLowerCase())).map((path) => ({ path, at: [...words].map((_, index) => path.toLowerCase().indexOf(words.toLowerCase()) + index), is_changed: false, kind: "file" })), more: false }),
  get_file_table: ({ offset = 0, limit = 200, sheet }) => ({
    sheet: sheet ?? "Carriers", sheets: ["Carriers", "Holidays"], headers: ["Code", "Carrier", "Destination", "Cutoff", "Rate"], offset, limit,
    rows: carriers.slice(offset, offset + limit), total_rows: carriers.length, total_cols: 5, is_complete: true,
  }),
  get_file_archive: {
    entries: [
      { path: "labels/", is_dir: true, is_safe: true, modified_at: "2026-12-20T09:00:00Z" },
      { path: "labels/boise.txt", size: 1840, compressed_size: 620, modified_at: "2026-12-20T09:00:00Z", is_dir: false, is_safe: true },
      { path: "../outside.sh", size: 90, compressed_size: 80, is_dir: false, is_safe: false, unsafe_reason: "path" },
    ],
    total_entries: 3, is_complete: true,
  },
  get_file_archive_entry: { content: "Boise, Friday 17:00\nLondon, Friday 17:00\nSydney, Monday 15:00\n", is_truncated: true, is_secret_masked: true },
};
