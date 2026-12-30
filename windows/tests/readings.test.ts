import assert from "node:assert/strict";
import { test } from "node:test";
import { isOverviewOld, nextRead } from "../src/model/readings.ts";
import type { AgentInfo, ServerStatus, SessionSummary } from "../src/types/hypergravity";

const known = (session: Partial<SessionSummary> = {}, state = "ready", doing: string | null = null) => ({
  sessions: [session as SessionSummary],
  agents: [{ state } as AgentInfo],
  status: { model: { doing } } as unknown as ServerStatus,
});

test("sessions are read as often as on the Mac", () => {
  assert.equal(nextRead(known(), true), 3000);
  assert.equal(nextRead(known({ is_active: true }), true), 1500);
  assert.equal(nextRead(known({ has_pending_question: true }), true), 1500);
  assert.equal(nextRead(known({}, "checking"), false), 1500);
  assert.equal(nextRead(known({ is_active: true }), false), 15_000);
});

test("models and agents are read less often", () => {
  assert.equal(isOverviewOld(known(), 9_000), false);
  assert.equal(isOverviewOld(known(), 10_000), true);
  assert.equal(isOverviewOld(known({}, "ready", "writing"), 2_000), true);
  assert.equal(isOverviewOld(known({}, "checking"), 100), true);
});
