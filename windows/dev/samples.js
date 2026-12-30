// Synthetic data that the Mac tests build in Swift instead of as JSON.
const soon = (hours) => Date.now() / 1000 + hours * 3600;
const five = ["low", "medium", "high", "xhigh", "max"];

export const agents = [
  {
    id: "claude", name: "Claude Code", version: "1.4.2", state: "ready", available: true, signed_in: true, kind: "builtin",
    default_model: "default", plan: "Max",
    models: [
      { id: "default", name: "Its default", efforts: five, stands_for: "Opus 5.6" },
      { id: "sonnet", name: "Sonnet 5.6", efforts: five, purpose: "Best for everyday coding" },
      { id: "haiku", name: "Haiku 5.5", efforts: [], purpose: "Fastest for quick answers" },
    ],
    usage: [{ name: "5 hours", used: 0.18, resets_at: soon(3.2) }, { name: "Week", used: 0.41, resets_at: soon(70) }],
  },
  {
    id: "claude:harbor", name: "Claude Code", state: "ready", available: true, signed_in: true, kind: "account", parent_id: "claude",
    label: "Harbor Logistics", default_model: "sonnet", plan: "Team",
    models: [{ id: "default", name: "Its default", efforts: five, stands_for: "Opus 5.6" }, { id: "sonnet", name: "Sonnet 5.6", efforts: five }],
    usage: [{ name: "Week", used: 0.24, resets_at: soon(82) }],
  },
  {
    id: "codex", name: "Codex", version: "0.48.0", state: "ready", available: true, signed_in: true, kind: "builtin",
    default_model: "gpt-6.3-astra", plan: "Pro",
    models: [
      { id: "gpt-6.3-astra", name: "GPT-6.3-Astra", efforts: five, default_effort: "medium" },
      { id: "gpt-6.3-astra-mini", name: "GPT-6.3-Astra-Mini", efforts: five },
    ],
    usage: [{ name: "5 hours", used: 0.26, resets_at: soon(2) }, { name: "Week", used: 0.56, resets_at: soon(96) }],
  },
  {
    id: "antigravity", name: "Antigravity", state: "ready", available: true, signed_in: true, kind: "builtin", default_model: "neon",
    models: [
      { id: "neon", name: "Gemini 4 Neon", efforts: ["low", "medium", "high"] },
      { id: "helium", name: "Gemini 4 Helium", efforts: ["low", "medium", "high"] },
    ],
    usage: [{ name: "Week", used: 0.64, resets_at: soon(54) }],
  },
  { id: "acp:harbor-bot", name: "Harbor Reviewer", state: "ready", available: true, command: "harbor-acp serve", kind: "acp", models: [] },
  {
    id: "endpoint:workstation", name: "Workstation vLLM", state: "ready", available: true, kind: "api", default_model: "qwen3-coder-32b",
    models: [{ id: "qwen3-coder-32b", name: "Qwen3 Coder 32B" }], endpoint_protocol: "openai",
    base_url: "https://llm.harbor.example.org/v1", has_key: true,
  },
];

const model = (id, name, architecture, params, quant, size, more = {}) => ({
  id, display_name: name, architecture, params_label: params, quant_format: quant, size_bytes: size, loaded: false,
  is_abliterated: false, is_vision: false, fits_in_memory: true, state: "ready", engine: "llama_cpp", fit: "yes", ...more,
});

export const pcModels = [
  model("pc-m1", "Qwen3 Coder 32B", "qwen3", "32B", "GGUF Q4_K_M", 14.8e9, {
    loaded: true, state: "loaded", context_max: 131072, context_auto: 65536, context_possible: 131072, uses_tools: true, thinks: true,
    context_length: 65536, memory_bytes: 14.8e9, folder: "C:\\Models\\Qwen3-Coder-32B-Q4_K_M.gguf", publisher: "Qwen",
    context_memory: [{ tokens: 32768, bytes: 12e9 }, { tokens: 65536, bytes: 14.8e9 }, { tokens: 131072, bytes: 20.4e9 }],
  }),
  model("pc-m2", "Gemma 4 Vision 27B", "gemma4", "27B", "GGUF Q4_K_M", 16.2e9, { is_vision: true }),
  model("pc-m3", "Devstral 2 24B", "mistral", "24B", "GGUF Q4_K_M", 14.1e9),
  model("pc-m4", "Llama 4 Maverick 120B", "llama4", "120B", "GGUF Q4_K_M", 68e9, {
    fits_in_memory: false, state: "too_large", line: "Exceeds 24 GB VRAM (runs partially on CPU RAM)", fit: "no",
  }),
];

const offer = (repo, name, publisher, architecture, params, size, more) => ({
  repo, display_name: name, publisher, architecture, params_label: params, engine: "llama_cpp", variant: "Q4_K_M",
  quant_format: "GGUF Q4_K_M", size_bytes: size, fit: "yes", uses_tools: true, thinks: true, licence: "Apache 2.0", have: "no", ...more,
});

export const offers = [
  offer("Qwen/Qwen3-Coder-32B-GGUF", "Qwen3 Coder 32B", "Qwen", "qwen3", "32B", 14.8e9, {
    have: "yes", model_id: "pc-m1", context_auto: 65536, note: "Strongest local coding model that fits in 24 GB of graphics memory.",
  }),
  offer("Qwen/Qwen3.5-Coder-14B-GGUF", "Qwen3.5 Coder 14B", "Qwen", "qwen3", "14B", 8.6e9, {
    context_auto: 131072, note: "Fast agent loop with tool calling and speculative draft support.",
  }),
  offer("meta-llama/Llama-4-Scout-GGUF", "Llama 4 Scout 17B", "Meta", "llama4", "17B MoE", 24.8e9, {
    fit: "tight", is_vision: true, thinks: false, licence: "Llama 4 Community", context_auto: 131072,
    note: "Multimodal coding and UI screenshot inspection with long context.",
  }),
  offer("deepseek-ai/DeepSeek-R1-Distill-14B-GGUF", "DeepSeek R1 Distill 14B", "DeepSeek", "qwen2", "14B", 8.9e9, {
    licence: "MIT", context_auto: 65536, note: "Deep step-by-step reasoning for tricky algorithm and concurrency bugs.",
  }),
];

export const workers = {
  agents: agents.slice(0, 4).map((agent, index) => ({
    id: agent.id, name: agent.name, kind: agent.kind, parent_id: agent.parent_id ?? null, label: agent.label ?? null, state: "ready",
    plan: agent.plan ?? null, usage: agent.usage,
    outlook: [{ left: 0.59, to_come: 0.65, resets_at: soon(70), seen_at: soon(-0.03) }, null, { left: 0.44, to_come: 0.55, resets_at: soon(96), seen_at: soon(-0.02) }, null][index],
    record: [{ sessions: 28, landed: 24, median_minutes: 4.2, median_rounds: 1.3, undone: 0 }, null, { sessions: 19, landed: 17, median_minutes: 3.1, median_rounds: 1.1, undone: 0 }, null][index],
    cost: [{ tokens: 4820000, estimated_usd: 18.4, sessions: 28 }, null, { tokens: 3150000, estimated_usd: 12.1, sessions: 19 }, null][index],
  })),
  advice: { worker: null, others: [], because: "", plan: null, until: null, line: null },
  settings: {
    hand_over_auto: true, auto_route: true, suggest_local_when_low: true, fallback_order: ["claude", "codex", "local"],
    guards: { same_error_limit: 3, emptied_min_lines: 40, emptied_min_bytes: 1024, min_free_disk_gb: 5 },
  },
};

const plan = [
  { title: "Find the local cutoff", status: "done" },
  { title: "Use destination calendar", status: "done" },
  { title: "Verify Friday evening parcels", status: "in_progress" },
];

const session = (id, project, title, agent, work) => ({
  id, title, workspace_path: `/example/${project}`, copy_of: `/example/${project}`, branch: `hg/delivery-cutoff-${id}`, agent_id: agent,
  model_id: "default", created_at: "2026-12-28T14:00:00Z", updated_at: "2026-12-28T18:45:00Z", message_count: 8, agent_mode: "agent",
  sandbox_policy: "workspace", auto_approve: false, bypass: false, reasoning_effort: "medium", context_length: 65536, plan_steps: plan,
  current_focus: null, has_pending_approval: false, has_pending_question: false, work, project_path: `/example/${project}`,
});
const land = { do: "land", title: "Merge into main" };

export const sessions = [
  session("0", "Harbor", "Delivery dates across time zones", "claude", {
    state: "needs_you", why: "checks_failed", line: "One check failed in `DeliveryTests`",
    checks: { state: "failed", name: "DeliveryTests", passed: 83, failed: 1, first_failure: "Expected Friday in Boise, got Saturday" },
    changes: { files: 2, added: 18, removed: 5, open_files: 2, commits: 2 },
    main: { state: "open", branch: "main", ahead: 2, behind: 1, lines: 23, piece: "piece-0" },
    request: { number: 48, url: "https://github.com/harbor-example/harbor/pull/48", state: "open", failed: 0 },
    race: { id: "race-1", state: "ready" }, next: { do: "fix_checks", title: "Fix failed check" }, also: [land],
  }),
  session("1", "Harbor", "Track returned parcels", "codex", { state: "working", why: "writing", line: "Editing Shipping/Returns.swift", next: null }),
  session("2", "Windward", "Fix chart legend on compact screens", "claude", { state: "ready", why: "checked", line: "32 checks passed", next: land }),
  session("3", "FieldNotes", "Import historic station records", "codex", {
    state: "needs_you", why: "clash", line: "Changes overlap with `main` in `Shipping/Delivery.swift`",
    clash: { state: "lines", with: [{ title: "main", files: ["Shipping/Delivery.swift", "Shipping/Cutoff.swift"], kind: "lines", is_main: true }] },
    main: { state: "open", branch: "main", ahead: 1, behind: 2, piece: "piece-3" }, next: { do: "fix_clash", title: "Resolve overlap" },
  }),
  session("4", "Harbor", "Export customs manifest", "claude", { state: "ready", why: "changed", line: "3 files changed", next: land }),
  session("5", "Windward", "Compare hourly barometer readings", "codex", { state: "working", why: "checking", line: "Running WindwardTests", next: null }),
];

const message = (id, role, content, more = {}) => ({ id, session_id: "0", role, content, created_at: "2026-12-28T18:40:00Z", ...more });

export const conversation = [
  message("m1", "user", "Use the destination time zone when computing Friday delivery cutoffs, and verify Boise, London, and Sydney."),
  message("m2", "assistant", [
    "I updated `Shipping/Delivery.swift` so `deliveryDay` evaluates the 17:00 cutoff in the destination calendar instead of the host system time zone.",
    "", "| Destination | Before | After |", "| --- | --- | --- |", "| Boise | Saturday | Friday |", "| London | Friday | Friday |",
    "| Sydney | Monday | Monday |", "", "`DeliveryTests` caught one remaining weekend rollover assertion on line 57.",
  ].join("\n")),
];

const answer = `I compared three destinations for an order placed just before midnight.

| Destination | Before | After |
| --- | --- | --- |
| Boise | Saturday | Friday |
| London | Friday | Friday |
| Sydney | Monday | Monday |

The cutoff now follows the **destination's calendar**.

\`\`\`swift
var local = Calendar.current
local.timeZone = destination
let day = local.startOfDay(for: date)
\`\`\`

One weekend case still fails in DeliveryTests.`;

export const longConversation = [
  ["Where do we calculate arrival dates?", "Shipping/Delivery.swift calculates dates in deliveryDay."],
  ["What happens near midnight?", "The cutoff uses the Mac's time zone."],
  ["Test all three cities.", "Boise is a day late. London and Sydney pass."],
  ["Show me the local cutoff.", "The cutoff is 5 PM in the destination city."],
  ["Compare the weekend cases.", "A parcel shipped on Friday can slip to Saturday."],
  ["Change it and run the checks.", answer],
].flatMap(([question, reply], index) => [message(`q${index}`, "user", question), message(`a${index}`, "assistant", reply)]);

const helper = (id, given, status, more = {}) => ({ id, name: "helper", arguments_json: JSON.stringify(given), status, ...more });

/** Three members of one team, as `teamSample` in the Mac picture book builds them. */
export function team(readOnly, done) {
  const assignments = readOnly
    ? ["Trace how the receipt calculates sales tax.", "Check how the tests cover half cents.", "Compare the receipt and export totals."]
    : ["Reject negative distances in fare.py.", "Verify the fare at zero and at both sides of the boundary.", "Check the command output after the tests pass."];
  const results = readOnly
    ? ["Each receipt rounds at the end.", "One line can round down by a cent.", "The export rounds each line."]
    : ["Negative trips now raise ValueError.", "All 9 fare checks passed.", "The receipt still shows $5 at zero miles."];
  const texts = readOnly
    ? ["The export rounds before adding tax.", "That can change the total by one cent."]
    : ["Negative fractions now raise ValueError.", "I’ll check both sides of zero."];
  const messages = [
    { seq: 1, from: 1, to: 2, kind: "note", text: texts[0] },
    { seq: 2, from: 2, to: 1, kind: readOnly ? "challenge" : "note", text: texts[1] },
  ];
  return [1, 2, 3].map((owner) => {
    const phase = done ? "Reviewed" : ["Ready", "Working", "Waiting"][owner - 1];
    const row = {
      team_id: "receipt", team_size: 3, owner, role: ["Implementation", "Tests", "Integration"][owner - 1], provider: "codex", agent: "Codex",
      model_name: "GPT-6.3-Astra", effort: "max", read_only: readOnly || done, separate_copy: !readOnly, phase,
      after: readOnly || owner === 1 ? [] : [owner - 1], assignment: assignments[owner - 1], messages: owner === 3 ? [] : messages,
    };
    if (phase !== "Waiting") row.session = `seat-${owner}`;
    if (done || owner === 1) {
      Object.assign(row, { contribution: results[owner - 1], reported: ["gpt-6.3-astra"], tokens_in: 7540, tokens_out: 430 });
      if (!readOnly && owner < 3) row.files = [owner === 1 ? "fare.py" : "test_fare.py"];
    }
    if (done) {
      row.review = readOnly ? texts[1] : "Confirmed the original fares are unchanged for valid trips.";
      row.decision = readOnly ? "The agents disagree. Check how each total is rounded." : "Combined for review. Original unchanged.";
      if (!readOnly) row.combined = "review";
    }
    return helper(`member-${owner}`, row, done ? "completed" : "running");
  });
}

export const together = [
  helper("swarm", {
    kind: "swarm", swarm_action: "add", agent: "tests", provider: "codex", swarm_title: "Weekend delivery",
    swarm_workers: [
      { name: "tests-1", task: "Test parcels that leave on a Friday evening" },
      { name: "tests-2", task: "Test the public holidays of every country" },
    ],
  }, "running"),
  helper("look", { agent: "Claude Code", provider: "claude", model: "sonnet", model_name: "Sonnet 5.6", task: "Find every place that counts delivery days and say which calendar it uses." }, "completed", { output: "Three places. Two of them use the calendar of the Mac." }),
  helper("more", { agent: "Claude Code", model_name: "Sonnet 5.6", task: "Check the order confirmation emails too." }, "completed", { parent_call_id: "look", output: "They use the same delivery calendar." }),
  helper("words", { agent: "Words", provider: "antigravity", task: "Write the note for customers." }, "running"),
];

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

export const changes = {
  is_git_repo: true, branch: "hg/delivery-cutoff-0", can_tick: true, can_undo: true,
  files: [
    { path: "Shipping/Delivery.swift", status: "M", added: 4, removed: 2, diff },
    {
      path: "Tests/DeliveryTests.swift", status: "M", added: 1, removed: 1,
      diff: "@@ -54,4 +54,4 @@\n func testBoiseFridayCutoff() {\n-    XCTAssertEqual(day, .saturday)\n+    XCTAssertEqual(day, .friday)\n }\n",
    },
  ],
};

export const voices = {
  state: "ready", voice: "af_heart", speed: 1, progress: 1, download_bytes: 331293712, kept_bytes: 167408264,
  voices: [["af_heart", "Heart", "american", "woman"], ["af_bella", "Bella", "american", "woman"], ["af_nova", "Nova", "american", "woman"], ["am_michael", "Michael", "american", "man"], ["am_fenrir", "Fenrir", "american", "man"], ["bf_emma", "Emma", "british", "woman"], ["bm_george", "George", "british", "man"]]
    .map(([id, name, english, person]) => ({ id, name, english, person })),
};

export const checks = {
  path: "/example/Harbor", by_itself: true, rounds: 2,
  checks: [{ id: "delivery", name: "DeliveryTests", command: "swift test --filter DeliveryTests", state: "failed", passed: 83, failed: 1, seconds: 12, first_failure: "Expected Friday in Boise, got Saturday" }],
};
export const race = {
  id: "race-1", project: "/example/Harbor", prompt: "Use the destination time zone", base_commit: "a4f91c2", recommended_session_id: "0",
  why_recommended: "Codex passed all 84 checks with a smaller diff in Shipping/Delivery.swift.",
  entries: [
    { session_id: "0", agent_id: "codex", model_id: "gpt-6.3-astra", checks_passed: 84, checks_failed: 0, files: 2, added: 14, removed: 4, seconds: 95, estimated_usd: 0.38, copy_removed: false },
    { session_id: "1", agent_id: "claude", model_id: "sonnet", checks_passed: 83, checks_failed: 1, files: 3, added: 29, removed: 11, seconds: 128, estimated_usd: 0.54, copy_removed: false },
  ],
};
