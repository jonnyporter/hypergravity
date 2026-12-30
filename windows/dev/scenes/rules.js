// Rules, Night shift, Week, decisions, search and the one confirmation of the app.
export const sure = {
  delete: {
    required: true, code: "sure-1", title: "Delete the project copy?", action: "Delete", undo: "This cannot be undone.", reversible: false, destructive: true,
    facts: ["Harbor", "Reconcile delivery windows across every regional carrier and prepare the final audit", "Uncommitted edits will be lost."],
  },
  discard: {
    required: true, code: "sure-2", title: "Discard these changes?", action: "Discard", undo: "This cannot be undone.", reversible: false, destructive: true,
    warning: "One check failed.", facts: ["Three files will return to their last checkpoint."],
    checks: { state: "failed", text: "Failed", at: "2026-12-28T17:40:00Z" },
  },
  merge: {
    required: true, code: "sure-3", title: "Merge into main?", action: "Merge", undo: "You can undo this merge.", reversible: true, destructive: false,
    facts: ["Harbor", "Delivery dates across time zones", "2 files, 13 additions and 4 deletions"],
    tasks: [{ id: "0", title: "Delivery dates across time zones", project: "Harbor", branch: "hg/delivery-cutoff-0", files: 2, added: 13, removed: 4, summary: "2 files, 13 additions and 4 deletions" }],
    checks: { state: "passed", text: "Passed", at: "2026-12-28T17:40:00Z" }, afterwards: "The project copy stays.",
  },
  tests: {
    required: true, code: "sure-4", title: "Merge into main?", action: "Merge", undo: "You can undo this merge.", reversible: true, destructive: false,
    warning: "This change reverses a test. Review it before continuing.", changed_tests: true, facts: ["Harbor"],
    tasks: [{ id: "0", title: "Delivery dates across time zones", project: "Harbor", files: 2, added: 13, removed: 4, summary: "2 files", tests: ["t-1"] }],
    comparison: [
      { id: "t-1", path: "Tests/DeliveryTests.swift", name: "testFridayCutoffInBoise", kind: "reversed", clear: false, before: "XCTAssertEqual(day.weekday, .friday)", after: "XCTAssertEqual(day.weekday, .saturday)", fact: "" },
      { id: "t-2", path: "Tests/DeliveryTests.swift", name: "testFridayCutoffInBoise", kind: "removed", clear: true, before: "XCTAssertTrue(day.isWorkday)", after: "", fact: "" },
    ],
  },
};

const morning = {
  schema: 1, id: "morning-delivery", name: "Morning delivery check",
  sentence: "Every weekday at 8:00, run the delivery tests and tell me what failed.",
  when: { kind: "schedule", days: ["mon", "tue", "wed", "thu", "fri"], time: "08:00", zone: "UTC", missed_policy: "once" },
  where: { project_rel: ".", session: "new", copy: true },
  who: { agent: "claude-code", model: "sonnet", effort: null },
  may_do: { mode: "ask", commands: ["swift test DeliveryTests"], paths: [] },
  stop: { max_minutes: 45, max_tokens: 200000, max_runs_per_day: 4, max_consecutive_failures: 3 },
  steps: [
    { id: "check", kind: "command", effect: "read_only", command: "swift test DeliveryTests" },
    { id: "summary", kind: "agent", effect: "local_copy", prompt: "Say which tests failed and why." },
    { id: "tell", kind: "notify", effect: "external_once", action: "Post the summary to Slack" },
  ],
};
const steps = (state) => [
  { step_run_id: "s-1", step_id: "check", kind: "command", effect: "read_only", state: "succeeded", action: "swift test DeliveryTests", result: "84 passed, 2 failed" },
  { step_run_id: "s-2", step_id: "summary", kind: "agent", effect: "local_copy", state: "succeeded", action: "Say which tests failed and why." },
  { step_run_id: "s-3", step_id: "tell", kind: "notify", effect: "external_once", state, action: "Post the summary to Slack", payload_preview: "2 delivery tests fail in Boise", payload_sha256: "abc" },
];
const runs = [
  { id: "r-3", state: "held", started_at: "2026-12-28T08:00:00Z", summary: "2 delivery tests fail", has_result: true, steps: steps("held") },
  { id: "r-2", state: "succeeded", started_at: "2026-12-25T08:00:00Z", ended_at: "2026-12-25T08:03:00Z", summary: "All delivery tests passed", has_result: true, steps: steps("succeeded") },
  { id: "r-1", state: "failed", started_at: "2026-12-24T08:00:00Z", ended_at: "2026-12-24T08:09:00Z", summary: "The build failed", has_result: true, steps: [{ ...steps("failed")[0], state: "failed", error: "No such module Harbor" }] },
  { id: "r-0", state: "succeeded", started_at: "2026-12-23T08:00:00Z", ended_at: "2026-12-23T08:02:00Z", summary: null, has_result: false, steps: [] },
];

export const operations = {
  get_rule: ({ id }) => ({
    id, spec: { ...morning, id }, project_path: "/example/Harbor", file_path: "/example/Harbor/.hypergravity/rules/morning-delivery.toml",
    enabled: true, enabled_hash: "h-1", current_hash: "h-1", active_run: runs[0], held_steps: [runs[0].steps[2]],
  }),
  get_rule_runs: ({ offset = 0 }) => ({ runs: offset ? [] : runs, total: runs.length }),
  preview_rule: ({ sentence }) => ({ parts: { ...morning, sentence }, last_three_runs: ["2026-12-28T08:00:00Z", "2026-12-25T08:00:00Z", "2026-12-24T08:00:00Z"], dst_note: null, parse_note: null }),
  list_project_issues: () => ({
    issues: [
      { number: 48, title: "Friday cutoff is wrong in Boise", state: "open", labels: [], url: "https://github.com/example/harbor/issues/48", body_excerpt: "Parcels after 17:00 skip Saturday." },
      { number: 51, title: "Customs manifest misses the carrier code", state: "open", labels: [], url: "https://github.com/example/harbor/issues/51", body_excerpt: "" },
    ],
  }),
  get_week_items: ({ metric }) => ({
    metric,
    items: [
      { session_id: "0", title: "Delivery dates across time zones", detail: "2 files, 13 additions and 4 deletions" },
      { session_id: null, title: "", detail: null, deleted: true },
      { session_id: "1", title: "Export customs manifest", detail: "84 checks passed" },
    ],
  }),
  search_file_names: ({ query }) => {
    const files = ["src/dates.py", "src/importer.py", "tests/test_dates.py", ".env", ".env.example", ".gitignore", "README.md", "assets/logo.png", "docs/notes.md", "node_modules/stripe/index.js", "package.json", "pyproject.toml", "src/billing.ts"];
    const letters = [...query.toLowerCase()];
    return {
      files: files.sort().flatMap((path) => {
        const at = [];
        for (let index = 0; index < path.length && at.length < letters.length; index++) if (path[index].toLowerCase() === letters[at.length]) at.push(index);
        return at.length === letters.length ? [{ path, at, kind: "text", is_changed: /src.(dates|importer)/.test(path) }] : [];
      }),
      more: false,
    };
  },
  search_file_words: ({ query }) => {
    const lines = [
      ["src/dates.py", 11, "def parse(text: str, default: date | None = None) -> date:"],
      ["src/importer.py", 1, "from .dates import parse"],
      ["src/importer.py", 5, "    return [(parse(row[0]), row[1]) for row in rows]"],
      ["tests/test_dates.py", 5, "from src.dates import UnknownDate, parse"],
      ["tests/test_dates.py", 10, "    assert parse(text) == date(2026, 12, 25)"],
      ["tests/test_dates.py", 15, "        parse(\"yesterday\")"],
    ];
    return { places: lines.filter(([, , text]) => text.includes(query)).map(([path, line, text]) => ({ path, line, text, at: [text.indexOf(query), query.length] })), more: false };
  },
  search_sessions: ({ q }, { sessions }) => {
    const [first, second] = sessions;
    const found = (session, place, text, message_id) => ({ session, match: { in: place, text, at: [text.indexOf(q), q.length], message_id } });
    const all = [
      found(first, "message", "One weekend rollover assertion is still open on line 57, so the Friday cutoff in Boise lands on Saturday", "m-1"),
      found(second, "branch", "hg/weekend-manifest"),
      found({ ...second, id: "archived-1", title: "Weekend carrier rates", archived_at: "2026-11-02T10:00:00Z" }, "file", "Shipping/weekend.swift"),
    ];
    return { results: all.filter((one) => one.match.at[0] >= 0), has_more: q.length < 4, is_indexing: false };
  },
  list_imports: ({ q, source, offset }) => {
    const item = (id, source, source_id, title, updated_at, message_count, resume_kind) => ({ id, source, source_id, title, updated_at, message_count, resume_kind, summary: `${title}.`, existing_session_id: null });
    const groups = [
      { project: "/example/Harbor", name: "Harbor", items: [
        item("i-1", "claude", "conv_harbor_91a", "Refactor carrier zone cutoffs for international parcels", "2026-12-29T09:40:00", 18, "native"),
        item("i-2", "codex", "c-2", "Generate harmonized customs manifest CSV headers", "2026-12-27T10:00:00", 11, "native"),
        item("i-3", "pi", "p-3", "Compare SQLite WAL checkpoint intervals under batch import", "2026-12-26T10:00:00", 9, "summary"),
      ] },
      { project: "/example/Windward", name: "Windward", items: [item("i-4", "claude", "w-4", "Fix barometer sparkline clipping on narrow widths", "2026-12-25T10:00:00", 14, "native")] },
    ].map((group) => ({ ...group, items: offset ? [] : group.items.filter((one) => (!source || one.source === source) && (!q || one.title.toLowerCase().includes(q.toLowerCase()))) })).filter((group) => group.items.length);
    const total = groups.flatMap((group) => group.items).length;
    return { total, scanned_at: "2026-12-29T09:41:00Z", is_scanning: false, sources: [{ id: "claude", count: 2 }, { id: "codex", count: 1 }, { id: "pi", count: 1 }], groups };
  },
  scan_imports: () => ({ total: 4 }),
  continue_import: ({ id }, { sessions }) => {
    if (id === "i-3") throw JSON.stringify({ __hg_api_error__: true, status: 404, detail: "The original file was removed.", body: { code: "source_file_missing", can_start_with_summary: true } });
    return { session: { ...sessions[0], id: "0" }, already_existed: false, resume_kind: "native", imported_from: "claude" };
  },
  check_sure: ({ method, path }) => {
    if (path.startsWith("/api/rules/") && method === "DELETE") {
      return { ...sure.delete, title: "Delete rule?", action: "Delete rule", facts: ["Morning delivery check", "Harbor"], undo: "This can’t be undone." };
    }
    if (path === "/api/night/start") {
      return { ...sure.merge, title: "Start night?", action: "Start night", facts: ["3 tasks", "Harbor", "Each task runs in its own copy."], tasks: [], checks: null, afterwards: null, undo: "You can stop at any time." };
    }
    if (path === "/api/imports/index") {
      return { ...sure.delete, title: "Clear scanned conversation list?", action: "Clear list", facts: ["4 conversations", "The original files stay."], undo: "You can scan again at any time." };
    }
    return { required: false };
  },
  clear_import_index: () => ({ cleared: true, removed: 4 }),
};

export const given = {};
