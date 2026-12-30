import assert from "node:assert/strict";
import test from "node:test";
import { NoticeState, shortTitle, type NoticeChoice } from "../src/model/notices.ts";
import type { PendingWork, SessionSummary } from "../src/types/hypergravity";

const session = (id: string, work: Record<string, unknown> | null, more: Record<string, unknown> = {}) =>
  ({ id, title: `Session ${id}`, workspace_path: "C:\\Work\\Plums", project_path: "C:\\Work\\Plums", work, ...more }) as unknown as SessionSummary;
const approval = (id: string, more: Record<string, unknown> = {}) => ({ id, session_id: "1", summary: "Run `npm test`", sandboxed: true, ...more });
const asks = (id: string, more: Record<string, unknown> = {}) => ({
  state: "needs_you", why: "approval", line: "Run `npm test`", asks: { kind: "approval", id, at_stake: false, fits_banner: true, ...more }, seen: false, event_id: `event-${id}`,
});
const pending = (approvals: unknown[] = [], questions: unknown[] = []) => ({ approvals, questions }) as unknown as PendingWork;
const seen = (sessions: SessionSummary[], waiting = pending(), more: { choice?: NoticeChoice; inFront?: string | null; now?: number } = {}) => ({
  sessions, pending: waiting, choice: more.choice ?? "all", inFront: more.inFront ?? null, now: more.now ?? 0,
});
const begun = () => {
  const state = new NoticeState();
  state.next(seen([]));
  return state;
};

test("what waited before the app started is no news", () => {
  const state = new NoticeState();
  const now = seen([session("1", asks("a"))], pending([approval("a")]));
  assert.deepEqual(state.next(now).show, []);
  assert.deepEqual(state.next(now).show, []);
});

test("a harmless command can be allowed from the notification, once", () => {
  const state = begun();
  const now = seen([session("1", asks("a"))], pending([approval("a")]));
  const [alert, ...others] = state.next(now).show;
  assert.equal(others.length, 0);
  assert.deepEqual(alert.actions.map((one) => one.title), ["Allow", "Deny"]);
  assert.equal(alert.body, "Run npm test");
  assert.equal(alert.subtitle, "Plums");
  assert.deepEqual(state.next(now).show, []);
});

test("what is at stake, does not fit or has no sandbox can only be looked at", () => {
  for (const [work, ask] of [
    [asks("a", { at_stake: true }), approval("a")],
    [asks("a", { fits_banner: false }), approval("a")],
    [asks("a"), approval("a", { sandboxed: false })],
  ] as const) {
    const [alert] = begun().next(seen([session("1", work)], pending([ask]))).show;
    assert.deepEqual(alert.actions.map((one) => one.title), ["Review", "Deny"]);
    assert.equal(alert.isSafe, false);
  }
});

test("an approval waits a moment for the words of the helper", () => {
  const state = begun();
  const bare = session("1", { state: "working", why: "running", line: "" });
  const first = state.next(seen([bare], pending([approval("a")]), { now: 1000 }));
  assert.deepEqual([first.show.length, first.waitsUntil], [0, 6000]);
  const [alert] = state.next(seen([bare], pending([approval("a")]), { now: 6000 })).show;
  assert.deepEqual(alert.actions.map((one) => one.title), ["Review", "Deny"]);
});

test("the choice of the person and the session in front decide what shows", () => {
  const finished = session("2", { state: "ready", why: "done", line: "3 files changed", seen: false, event_id: "done" });
  assert.equal(begun().next(seen([finished], pending(), { choice: "needs_you" })).show.length, 0);
  assert.equal(begun().next(seen([finished], pending(), { choice: "off" })).show.length, 0);
  assert.equal(begun().next(seen([finished], pending(), { inFront: "2" })).show.length, 0);
  const [alert] = begun().next(seen([finished])).show;
  assert.deepEqual([alert.needsYou, alert.hasSound, alert.actions.length], [false, false, 0]);
});

test("a notification goes away with its reason", () => {
  const state = begun();
  state.next(seen([session("1", asks("a"))], pending([approval("a")])));
  assert.equal(state.find("event-a")?.isCurrent, true);
  assert.deepEqual(state.next(seen([session("1", null)])).remove, ["event-a"]);
  assert.equal(state.find("event-a"), null);
});

test("a long title ends at a word", () => {
  assert.equal(shortTitle("Fix the port"), "Fix the port");
  assert.equal(shortTitle("  "), "Hypergravity");
  const cut = shortTitle("Validate the weekend carrier rates for every single port in Europe");
  assert.ok([...cut].length <= 48 && cut.endsWith("…") && !/\s…$/.test(cut));
  assert.equal(cut, "Validate the weekend carrier rates for every…");
});
