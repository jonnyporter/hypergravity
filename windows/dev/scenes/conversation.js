// The start page and the conversation, from `PictureBookTests.swift` and `ParityBookTests.swift`.
// `?say=` adds what the connection of the open session would bring, with a comma between several:
// `working`, `approval`, `command`, `question`, `queue`, `failed`, `limit`, `first`, `blank`, `steps`, `computer`,
// `taint`, `secret`, `asked`, `forks`, `lost`, `answer`, `handover`, `kept`. `?said=` puts words into its message box.
const query = new URLSearchParams(location.search);
const at = "2026-12-29T10:00:00Z";
const call = (id, name, args, status = "completed", more = {}) => ({ id, name, arguments_json: JSON.stringify(args), status, diff_preview: null, output: null, ...more });
const message = (id, role, content, more = {}) => ({ id, session_id: "0", role, content, created_at: at, tool_calls: [], ...more });

const steps = [
  message("ask", "user", "Use the destination’s time zone for delivery dates. Test all three cities."),
  message("s1", "assistant", "I’ll look at how the cutoff is worked out.", {
    tool_calls: [
      call("t1", "search_files", { query: "cutoff", path: "Shipping" }, "completed", { output: "Shipping/Delivery.swift:24" }),
      call("t2", "read_file", { path: "Shipping/Delivery.swift" }, "completed", { output: "Calendar.current" }),
    ],
  }),
  message("s2", "assistant", "", {
    reasoning: "The calendar of the computer is used for every destination. That is why Boise is a day late near midnight.",
    tool_calls: [
      call("t3", "edit_file", { path: "Shipping/Delivery.swift" }, "completed", { diff_preview: "@@ -24,2 +24,3 @@\n-    let local = Calendar.current\n+    var local = Calendar.current\n+    local.timeZone = destination\n" }),
      call("t4", "helper", { agent: "Claude Code", provider: "claude", model_name: "Sonnet 5.6", task: "Find every place that counts delivery days and say which calendar it uses." }, "completed", { output: "Three places." }),
      call("t5", "run_command", { command: "swift test --filter DeliveryTests" }, "error", { output: "Expected Friday in Boise, got Saturday\nOne test failed" }),
    ],
  }),
];
const answered = message("s3", "assistant", "The cutoff now follows the destination’s calendar. One weekend case still fails in `DeliveryTests`.\n\n1. Boise now arrives on Friday.\n2. London did not change.\n\n> Sydney crosses the date line, so I left its test as it was.");
const pipe = "https://api.example.com/v1/rates?region=boise";

const approvals = {
  approval: {
    id: "a1", session_id: "0", tool_call_id: "w1", tool_name: "edit_file", summary: "Edit Shipping/Delivery.swift", created_at: at,
    arguments_json: JSON.stringify({ path: "Shipping/Delivery.swift" }),
    diff_preview: "@@ -56,3 +57,3 @@\n func cutoff() -> Int {\n-    return 18\n+    return 17\n }\n",
  },
  command: {
    id: "a2", session_id: "0", tool_call_id: "w1", tool_name: "run_command", summary: "Run a command", created_at: at, sandboxed: true,
    arguments_json: JSON.stringify({ command: `curl -s ${pipe} | tee rates.json` }), command: `curl -s ${pipe} | tee rates.json`,
  },
};
const row = (state, why, line, more = {}) => ({ state, why, line, order: 1, seen: true, ...more });

/** Each changes what the page knows of the session, in the order in which they are named. */
const says = {
  steps: () => ({ messages: [...steps, answered] }),
  working: () => ({
    state: "streaming", detail: "Editing Returns.swift", startedAt: Date.now() - 7000, lastRun: null,
    work: row("working", "writing", "Editing Returns.swift"),
  }),
  approval: () => ({
    state: "waiting_approval", approvals: [approvals.approval], work: row("needs_you", "approval", "Wants to edit Delivery.swift"),
    messages: [...steps, message("s4", "assistant", "", { tool_calls: [call("w1", "edit_file", { path: "Shipping/Delivery.swift" }, "pending_approval")] })],
  }),
  command: () => ({
    state: "waiting_approval", approvals: [approvals.command], work: row("needs_you", "approval", "Wants to run a command"),
    messages: [...steps, message("s4", "assistant", "", { tool_calls: [call("w1", "run_command", { command: approvals.command.command }, "pending_approval")] })],
  }),
  question: () => ({
    state: "waiting_answer", work: row("needs_you", "question", "Has a question"),
    questions: [{ id: "q1", session_id: "0", tool_call_id: "w1", created_at: at, question: "Should parcels that leave on a Friday evening arrive on Monday or on Saturday?", options: ["Monday", "Saturday where the carrier delivers", "Ask at checkout"], allow_custom: true }],
    messages: [...steps, message("s4", "assistant", "", { tool_calls: [call("w1", "ask_user", {}, "waiting_answer")] })],
  }),
  queue: () => ({
    steers: [
      { id: "l1", content: "Also check the holiday calendar.", mode: "queue", created_at: at, queue_group: "g", can_change: true },
      { id: "l2", content: "Then write the note for customers.", mode: "queue", created_at: at, queue_group: "g", can_change: true },
    ],
  }),
  failed: () => ({ lastRun: { outcome: "error", detail: "The connection to Codex ended." }, work: row("needs_you", "failed", "Stopped with an error", { note: "The connection to Codex ended.", next: { do: "retry", title: "Try again" } }) }),
  limit: () => ({ work: row("needs_you", "limit", "Codex used up its plan until 3 PM", { next: { do: "switch", title: "Continue with Claude Code", agent: "claude" }, also: [{ do: "wait", title: "Wait for 3 PM" }] }) }),
  first: () => ({ hasHistory: true, messages: [message("ask", "user", "Move the cutoff to 5 PM.")] }),
  blank: () => ({ hasHistory: true, messages: [], work: null, plan: [] }),
  taint: ({ work }) => ({ work: { ...work, outside_read: ["https://shipping.example.com/rates"] } }),
  secret: () => ({ secret: { id: "s1", session_id: "0", name: "RATES_API_KEY", reason: "Reads the delivery rates.", created_at: at } }),
  forks: () => ({ forks: [{ session_id: "4", message_id: null, target_id: null, title: "Delivery dates", parent: true, saved: true }, { session_id: "5", message_id: "s3", target_id: null, title: "With public holidays", parent: false, saved: true }] }),
  answer: () => ({ messages: [
    message("ask", "user", "Change it and run the checks."),
    message("s5", "assistant", "I compared three destinations for an order placed just before midnight.\n\n| Destination | Before | After |\n| --- | --- | --- |\n| Boise | Saturday | Friday |\n| London | Friday | Friday |\n| Sydney | Monday | Monday |\n\nThe cutoff now follows the **destination’s calendar**.\n\n```swift\nvar local = Calendar.current\nlocal.timeZone = destination\nlet day = local.startOfDay(for: date)\n```\n\nOne weekend case still fails in DeliveryTests."),
  ] }),
  handover: ({ messages, work }) => ({
    messages: [...messages, message("h1", "user", "", { asked: { do: "hand_over" } })],
    work: { ...work, handover: { from_agent: "claude", to_agent: "codex", kept_attempts: 2, at } },
  }),
  computer: () => ({ computer: { is_there: true, is_on: true, is_working: true, app: { id: "mail", name: "Mail" }, now: "Reading the order from Boise" } }),
  kept: () => {
    import("/src/state/outbox.ts").then(({ outbox, serverOf }) => {
      const row = { sessionId: "0", title: "Delivery dates across time zones", address: { server_id: serverOf(), stamp: "" }, lastId: null, afterId: null, writtenAt: 0, images: [], worker: null };
      outbox.set({ messages: [
        { ...row, id: "k1", text: "Also check the holiday calendar.", state: "old" },
        { ...row, id: "k2", text: "Then write the note for customers.\n\n~~~File-3F2504E0-4F89-41D3-9A0C-0305E82C3301\n48213 Holiday shipping rules 2027.pdf\n~~~End-3F2504E0-4F89-41D3-9A0C-0305E82C3301", state: "waiting" },
      ] });
    });
    return { delivery: { server_id: "", stamp: "" } };
  },
  lost: () => ({ connection: "reconnecting", needsRetry: true }),
};

async function connect() {
  const { liveOf } = await import("/src/components/conversation/live.ts");
  const { app } = await import("/src/state/app.ts");
  const sessionInList = (one) => app.get().sessions.find((session) => session.id === one);
  const { sessionOf, win } = await import("/src/state/window.ts");
  const id = sessionOf(win.get());
  if (!id) return;
  const live = liveOf(id);
  live.set({ connection: "connected", forks: [] });
  for (const one of (query.get("say") ?? "").split(/[+ ,]/).filter((name) => says[name])) {
    const next = says[one]({ ...live.get(), work: live.get().work ?? sessionInList(id)?.work ?? null });
    live.set(next);
    if (next.work) live.take(next.work);
  }
  if (query.has("said")) (await import("/src/state/drafts.ts")).putDraftOf(id, query.get("said"));
}
if (query.get("scene") === "conversation" || query.has("say")) {
  const look = setInterval(() => {
    if (!document.querySelector(".talk-page")) return;
    clearInterval(look);
    setTimeout(connect, 250);
  }, 50);
}

export const native = {
  speech_support: { isThere: true, languages: ["en-US"], note: null },
};
export const given = {
  "GET /api/workspaces/starters": { has_git: true, starters: [] },
};
const held = {
  asked: { state: "done", agent_name: "Claude Code", verdict: { kind: "missing", total: 2, missing: 1 }, points: [
    { id: "p1", quote: "Use the destination’s time zone", answer: "done", path: "Shipping/Delivery.swift", line: 25 },
    { id: "p2", quote: "Test all three cities, including the ones where a holiday falls on the weekend and the parcel leaves on the evening before it", answer: "partly", note: "Sydney has no test yet.", place: "DeliveryTests" },
  ], extra: [{ path: "Shipping/Calendar/HolidayCalendar.swift", text: "Renames two methods." }], open: ["p2"] },
};
export const operations = {
  get_session_agreed: { goal: null, checks: [] },
  get_session_asked: () => (query.get("say")?.includes("asked") ? held : { asked: null }),
  mark_session_seen: (request, { sessions }) => sessions.find((one) => one.id === request.id) ?? sessions[0],
  get_session_computer: { is_there: false, is_on: false, is_working: false, now: "" },
};
