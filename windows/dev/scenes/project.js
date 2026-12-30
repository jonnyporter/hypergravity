// The page of a project, the Harbor of the Mac's picture book. `?project=lost` shows it in another state.
const today = (hours, minutes = 0) => new Date(new Date().setHours(hours, minutes, 0, 0)).toISOString();
const before = (hours) => new Date(Date.now() - hours * 3_600_000).toISOString();
const refuse = (status, detail) => {
  throw JSON.stringify({ __hg_api_error__: true, status, detail });
};

const piece = (id, title, note, stage, more = {}) => ({ id, kind: "folder", title, note, stage, session: null, branch: null, folder: null, ...more });
const delivery = piece("piece-0", "Delivery dates across time zones", "2 commits ahead of main · 1 check failed", "working", {
  session: "0", branch: "hg/delivery-cutoff-0", folder: "/example/Harbor-copies/delivery-cutoff", open_files: 2,
});
const customs = piece("piece-4", "Export customs manifest", "Ready to merge · 84 checks passed", "committed", {
  session: "4", branch: "hg/customs-manifest", folder: "/example/Harbor-copies/customs-manifest",
});
const eligible = [
  { session_id: "4", title: "Export customs manifest", tip: "b82d41e", tree: "f190c2a" },
  { session_id: "2", title: "Validate weekend carrier rates", tip: "c91e52f", tree: "d482a1b" },
];
const queue = {
  batch_id: "batch-1", auto_resolve: true, eligible,
  items: [
    { session_id: "4", title: "Export customs manifest", place: 1, step: "check", line: "Running DeliveryTests on rebased tree" },
    { session_id: "2", title: "Validate weekend carrier rates", place: 2, step: "wait", line: "Waiting for Export customs manifest" },
  ],
};
const check = (id, name, command, more = {}) => ({ id, name, command, is_chosen: true, result: { state: "passed", passed: 42, failed: 0, seconds: 1.6 }, ...more });
const program = { pid: 48210, started_at: "2026-12-28T18:10:00Z", seconds: 2100, name: "harbor-dev", command: "swift run harbor-server 8080", ports: [8080] };

const harbor = {
  path: "/example/Harbor", name: "Harbor", has_git: true, target: "main",
  headline: "2 branches ready to merge, 1 session running checks", detail: "main is clean at commit a4f91c2",
  checks_by_itself: true, lands_by: "merge", takes_requests: true, auto_trash_hours: 24, strip_agent_names: true, fetch_before_merge: true,
  host: { kind: "github", cli: "gh", signed_in: true, account: "ada-harbor", accounts: ["ada-harbor"] },
  last_merge: { commit: "a4f91c2", title: "Normalize customs manifest weights", author: "Ada", at: before(5), added: 42, removed: 11 },
  pieces: [delivery, customs], programs: [program],
  checks: [
    check("delivery", "DeliveryTests", "swift test DeliveryTests", { result: { state: "passed", passed: 84, failed: 0, seconds: 8.4 } }),
    check("lint", "SwiftFormat", "swift format lint"),
  ],
  merge_queue: queue,
};

const landed = [
  piece("landed-1", "Normalize customs manifest weights", "Merged by Ada", "landed", { tip: "a4f91c2", landed_at: before(5) }),
  piece("landed-2", "Round parcel volumes up", "Merged by Ben", "landed", { landed_at: before(60), lies_around: true, session: "1", auto_trash_at: before(-7), folder: "/example/Harbor-copies/volumes" }),
  piece("landed-3", "Rename the carrier table", "Merged by Ada", "landed", { landed_at: before(90) }),
];
const mixed = [
  piece("lost-1", "Weekend surcharge for express parcels", "12 lines are missing from main", "lost", { kind: "branch", branch: "hg/weekend-surcharge", lost_lines: 12 }),
  delivery,
  { ...customs, main_clash: ["Customs/Manifest.swift", "Customs/Tariff.swift"] },
  piece("peer-1", "Track returned parcels", "1 commit ahead of main", "committed", { session: "1", branch: "hg/returns", clash: { piece: "piece-0", title: "Delivery dates across time zones", files: ["Shipping/Delivery.swift"] } }),
  piece("unclear-1", "Import of 2025 rates", "Some of its lines have changed since", "unclear", { kind: "branch", branch: "rates-2025" }),
  ...landed,
];
const many = Array.from({ length: 26 }, (_, index) => piece(`many-${index}`, `Carrier ${index + 1} label layout`, `${index + 2} commits ahead of main`, "committed", { branch: `hg/carrier-${index + 1}` }));

/** What differs from the project of the pictures. */
const states = {
  quiet: { merge_queue: null },
  waiting: { merge_queue: { ...queue, batch_id: null, items: [] }, pieces: mixed.filter((one) => one.stage !== "lost") },
  lost: { headline: "12 lines are missing from main", pieces: mixed, more_landed: 128 },
  many: { pieces: [...many, ...landed, ...Array.from({ length: 5 }, (_, index) => piece(`old-${index}`, `Older change ${index + 1}`, "Merged by Ada", "landed", { landed_at: before(200 + index * 30) }))], more_landed: 40 },
  nogit: { has_git: false, target: null, headline: "Harbor has no Git", detail: "Start Git to follow what sessions change.", pieces: [], checks: [], merge_queue: null, web_pages: ["index.html", "docs/rates.html"], programs: [{ ...program, ports: [8080, 8081], is_left_over: true, note: "Left over from a session that has ended" }] },
  looking: { is_looking: true, target: null, headline: "Scanning project", detail: null, pieces: [], checks: [], programs: [], merge_queue: null },
  rules: {
    always_allowed: ["swift test DeliveryTests", "git fetch origin main --prune --tags --recurse-submodules=on-demand"], allowed_since: { "swift test DeliveryTests": 1_766_900_000 },
    copy_folders: ["node_modules", ".build"], checkpoint_ignored: [".env.sample"], auto_trash_hours: 72, saved_views: [{ scope: "mine", query: "customs" }],
    host: { kind: "github", cli: "gh", signed_in: false, account: null, accounts: [] },
    checks: [...harbor.checks, check("more", "Integration", "swift test IntegrationTests", { is_chosen: false, result: null })],
  },
  repos: {
    repos: [
      { id: "r1", name: "Harbor", rel_path: ".", kind: "git", target: "main", remote: "git@github.com:harbor-example/harbor.git" },
      { id: "r2", name: "rates", rel_path: "vendor/rates", kind: "submodule", target: "", remote: "git@github.com:harbor-example/rates.git", parent_repo_id: "r1" },
    ],
    discovered_repos: [{ id: "r3", name: "rates", rel_path: "archive/rates", kind: "git", remote: null }, { id: "r4", name: "notes", rel_path: "notes", kind: "plain", read_only: true }],
  },
};

const folders = [
  { copy: "Harbor", path: ".build", bytes: 3_500_000_000, safe: true },
  { copy: "Reconcile delivery windows for international orders across time zones and holiday calendars", path: "Sources/International/Delivery", bytes: 2_200_000_000, safe: false },
];

const pieces = {
  "piece-0": {
    id: "piece-0", state: "open", branch: "hg/delivery-cutoff-0", folder: "/example/Harbor-copies/delivery-cutoff", added: 18, removed: 5, open_files: 2, behind: 1, clash: [],
    commits: [
      { commit: "e4a91c2", title: "Evaluate delivery cutoff in destination calendar", author: "Ada", at: today(11, 30), added: 14, removed: 4 },
      { commit: "b19d04a", title: "Add Boise, London, and Sydney cutoff fixtures", author: "Ada", at: today(10, 55), added: 4, removed: 1 },
    ],
  },
  "piece-4": { id: "piece-4", state: "open", branch: "hg/customs-manifest", folder: "/example/Harbor-copies/customs-manifest", added: 96, removed: 12, clash: ["Customs/Manifest.swift", "Customs/Tariff.swift"], commits: [{ commit: "b82d41e", title: "Write the customs manifest as CSV", author: "Ada", at: today(9, 5), added: 96, removed: 12 }] },
  "lost-1": {
    id: "lost-1", state: "lost", branch: "hg/weekend-surcharge", commits: [],
    lost: [
      { path: "Shipping/Rates/Surcharge.swift", line: 41, lines: ["    guard parcel.isExpress, calendar.isDateInWeekend(date) else { return base }", "    return base * Rates.weekendSurcharge", "}"], more_lines: 9, lost_in: { commit: "77aa01c", title: "Tidy the rate table", author: "Ben", at: before(30) } },
      { path: "Shipping/Rates/Legacy.swift", line: 7, lines: ["let legacySurcharge = 1.2"], is_back: true },
    ],
  },
  "landed-2": { id: "landed-2", state: "arrived", folder: "/example/Harbor-copies/volumes", commits: [], landed_by: { commit: "55bb11d", title: "Round parcel volumes up", author: "Ben", at: before(60) } },
};

/** What the helper says before a change is made, by a part of its address. */
const SURE = [
  ["merge-all", { title: "Merge 2 sessions into main?", action: "Merge all", facts: ["Export customs manifest", "Validate weekend carrier rates", "Each one is checked again before it is merged."] }],
  ["/restore", { title: "Restore files?", action: "Restore files", undo: "You can undo this in Checkpoints.", facts: ["4 files change in Harbor."] }],
  ["space/clear", { title: "Delete 1 folder?", action: "Delete folders", destructive: true, facts: ["Harbor/.build, 2.8 GB"] }],
  ["running/stop", { title: "Stop harbor-dev?", action: "Stop program", destructive: true, facts: ["swift run harbor-server 8080"] }],
];

export const given = {
  "GET /api/project": (_, { query }) => {
    const state = query.get("project");
    if (state === "missing") refuse(404, "This folder was moved or deleted.");
    if (state === "old") refuse(404, "Not Found");
    if (state === "error") refuse(500, "Git didn’t answer in time. Try again.");
    return { ...harbor, ...states[state] };
  },
  "GET /api/project/checkpoints": {
    checkpoints: [
      { id: "cp-1", title: "Before destination cutoff refactor", kind: "by_hand", at: today(9, 20), branch: "main", files: 4 },
      { id: "cp-2", title: "Automatic snapshot before batch merge", kind: "by_itself", at: today(7, 5), branch: "main", files: 2 },
    ],
  },
  "GET /api/project/space": (_, { query }) =>
    query.get("project") === "space" ? { copy_count: 4, total_bytes: 9_200_000_000, clearable_bytes: 3_500_000_000, folders } : { copy_count: 3, total_bytes: 6_420_000_000, clearable_bytes: 2_840_000_000, folders: [{ copy: "Harbor", path: ".build", bytes: 2_840_000_000, safe: true }, { copy: "Delivery dates", path: "Sources/Shipping", bytes: 840_000_000, safe: false }] },
  "GET /api/project/icon": { image: "" },
  "POST /api/sure": ({ path }) => {
    const said = SURE.find(([part]) => path.includes(part))?.[1];
    return said ? { required: true, code: "sample", ...said } : { required: false };
  },
};

const issue = (number, title, labels) => ({ key: `HAR-${number}`, number, title, state: "open", labels, url: `https://linear.app/harbor-example/issue/HAR-${number}` });
const issues = [
  issue(142, "Friday orders after 17:00 local time slip past Monday dispatch", ["shipping", "timezone"]),
  issue(138, "Include customs harmonized code on consolidated pallet labels", ["customs"]),
];

export const operations = {
  restore_project_checkpoint: ({ payload }) => ({
    files: ["Shipping/Delivery.swift", "Shipping/CutoffMath.swift", "Tests/DeliveryTests.swift"], moved_aside: payload?.is_undo ? [] : ["Shipping/LegacyZoneTable.json"], moved_to: "/example/.hypergravity/kept/Harbor",
    before: { id: "cp-3", title: "Before restore", kind: "before", at: new Date().toISOString(), branch: "main", files: 4 },
  }),
  list_project_issues: ({ q }) => ({ tracker: "linear", issues_enabled: true, issues: issues.filter((one) => one.title.toLowerCase().includes((q ?? "").toLowerCase())), page: 1, has_more: false }),
  get_project_piece: ({ id }) => pieces[id] ?? refuse(404, "This branch was deleted."),
};
