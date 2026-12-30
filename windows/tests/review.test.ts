import assert from "node:assert/strict";
import test from "node:test";

const waiting: ((value: unknown) => void)[] = [];
/** Answers the oldest question to the helper, also when it's still on its way. */
const answer = async (value: unknown) => {
  while (!waiting.length) await new Promise((resolve) => setTimeout(resolve, 1));
  waiting.shift()!(value);
};
Object.assign(globalThis, {
  window: Object.assign(globalThis.window ?? new EventTarget(), {
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    location: new URL("http://localhost/"),
    __TAURI_INTERNALS__: { invoke: () => new Promise((resolve) => waiting.push(resolve)) },
  }),
});
const { changesOf } = await import("../src/components/side/changesWork.ts");
const { wholeAnswer } = await import("../src/components/side/diff.ts");

const running = { state: "running", agent_id: "codex", summary: "", notes: [] };
const done = { state: "done", agent_id: "codex", summary: "Looks right.", notes: [{ path: "a.py", line: 3, kind: "question", text: "Why?" }] };
const start = (id: string) => {
  const work = changesOf(id);
  work.set({ changes: wholeAnswer({ is_git_repo: true, files: [] }) });
  return work;
};

test("a running review ends when the helper says so", async () => {
  const work = start("s1");
  const asked = work.review("codex");
  await answer(running);
  await asked;
  assert.equal(work.get().changes?.review?.state, "running");
  work.hearReview(done as never);
  assert.equal(work.get().changes?.review?.state, "done");
  assert.equal(work.get().changes?.review?.notes.length, 1);
});

test("a review that ended before its start was answered stays ended", async () => {
  const work = start("s2");
  const asked = work.review("codex");
  work.hearReview(done as never);
  await answer(running);
  await asked;
  assert.equal(work.get().changes?.review?.state, "done");
  assert.equal(work.get().isReviewBusy, false);
});
