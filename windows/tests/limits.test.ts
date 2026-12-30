import assert from "node:assert/strict";
import test from "node:test";
import { columnOf, hasNoNumber, moment, notesOf, planLimits, withNumbers } from "../src/model/limits.ts";
import type { AgentInfo, WorkerAgentUsage } from "../src/types/hypergravity";

const NOW = new Date(2026, 11, 28, 14, 0).getTime() / 1000;
const HOUR = 3600;
const agent = (more: Record<string, unknown>) => ({ id: "claude", name: "Claude Code", kind: "builtin", state: "ready", ...more }) as unknown as AgentInfo;
const rowOf = (more: Record<string, unknown>, workers: unknown[] = []) => planLimits([agent(more)], workers as WorkerAgentUsage[], NOW)[0];

test("the longest span stands in the column and the others below", () => {
  const row = rowOf({ usage: [{ name: "5 hours", used: 0.12, resets_at: NOW + 2 * HOUR }, { name: "Week", used: 0.405, resets_at: NOW + 50 * HOUR }], usage_at: NOW });
  assert.equal(columnOf(row.main), "41%");
  assert.deepEqual(notesOf(row, NOW), ["5 hours: 12% used, resets today at 4:00 PM"]);
});

test("what is left is rounded down, and only an empty plan says so", () => {
  const used = (part: number) => columnOf(rowOf({ usage: [{ name: "Week", used: part, resets_at: NOW + HOUR }] }).main);
  assert.deepEqual([0, 0.001, 0.29, 0.995, 1, 1.2].map(used), ["0%", "1%", "29%", "99%", "Used up", "Used up"]);
});

test("a span that is not the week says its name", () => {
  assert.equal(columnOf(rowOf({ usage: [{ name: "5 hours", used: 0.2 }] }).main), "5 hours: 20%");
  assert.equal(columnOf(rowOf({ usage: [{ name: "seven day opus", used: 0.2 }] }).main), "Week, Opus: 20%");
});

test("numbers from before the reset count no more", () => {
  const row = rowOf({ usage: [{ name: "Week", used: 0.9, resets_at: NOW - 1 }] });
  assert.equal(columnOf(row.main), "Limit reset");
  assert.ok(hasNoNumber(row));
  assert.deepEqual(notesOf(row, NOW), ["Not checked since reset"]);
});

test("old numbers say when they were read, and a fast pace how long the plan lasts", () => {
  const usage = [{ name: "Week", used: 0.6, resets_at: NOW + 100 * HOUR }];
  assert.deepEqual(notesOf(rowOf({ usage, usage_at: NOW - HOUR }), NOW), ["Updated today, 1:00 PM"]);
  const outlook = { runs_out_at: NOW + 26 * HOUR, resets_at: NOW + 100 * HOUR, seen_at: NOW };
  assert.deepEqual(notesOf(rowOf({ usage }, [{ id: "claude", usage: [], outlook }]), NOW), ["At this pace, it lasts until tomorrow at 4:00 PM"]);
});

test("only agents with a plan on this computer have a row", () => {
  const all = planLimits([
    agent({ id: "local" }), agent({ id: "x", kind: "api" }), agent({ id: "claude", place_id: "ssh-1" }), agent({ id: "codex", state: "missing" }), agent({ id: "gemini" }), agent({ id: "codex" }),
  ], [], NOW);
  assert.deepEqual(all.map((row) => row.id), ["codex"]);
  assert.deepEqual(withNumbers(all), []);
});

test("a moment says the day only when it has to", () => {
  assert.equal(moment(NOW, "column", NOW), "Today, 2:00 PM");
  assert.equal(moment(NOW + 24 * HOUR, "sentence", NOW), "tomorrow at 2:00 PM");
  assert.equal(moment(NOW + 72 * HOUR, "column", NOW), "Thu, Dec 31, 2:00 PM");
});
