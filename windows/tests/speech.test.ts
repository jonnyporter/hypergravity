import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { setTimeout as wait } from "node:timers/promises";
import { listen, speechProblem, speechSupport } from "../src/api/speech";

afterEach(() => {
  Reflect.deleteProperty(globalThis, "window");
});

/** Stands in for the shell and tells what it was asked. */
function openShell() {
  const calls: [string, Record<string, unknown>][] = [];
  const shell = { calls, tell: (_event: object) => {} };
  let count = 0;
  const internals = {
    transformCallback: (callback: (message: object) => void) => {
      shell.tell = (event) => callback({ message: event, index: count++ });
      return 1;
    },
    unregisterCallback: () => {},
    invoke: async (command: string, given: Record<string, unknown>) => {
      calls.push([command, given]);
      return 7;
    },
  };
  Object.assign(globalThis, { window: { __TAURI_INTERNALS__: internals } });
  return shell;
}

test("nothing listens outside the app", async () => {
  assert.equal((await speechSupport()).isThere, false);
  const heard: string[] = [];
  const listening = listen({ language: "en-US", onError: (reason) => heard.push(reason), onEnd: () => heard.push("end") });
  listening.finishSegment();
  listening.stop();
  await wait(20);
  assert.deepEqual(heard, ["unavailable"]);
});

test("events reach the listener until it is over", async () => {
  const shell = openShell();
  const heard: unknown[] = [];
  const listening = listen({
    language: "en-US",
    words: ["checkout"],
    onReady: () => heard.push("ready"),
    onSegment: (words, isFinal) => heard.push([words, isFinal]),
    onLevel: (rms) => heard.push(rms),
    onEnd: () => heard.push("end"),
    onError: (reason) => heard.push(reason),
  });
  // Stopped before the shell has answered.
  listening.stop();
  await wait(50);
  assert.deepEqual(shell.calls.map(([command]) => command), ["speech_start", "speech_stop"]);
  assert.deepEqual([shell.calls[0][1].language, shell.calls[0][1].words], ["en-US", ["checkout"]]);
  assert.deepEqual(shell.calls[1][1], { id: 7 });
  shell.tell({ kind: "ready" });
  shell.tell({ kind: "level", rms: 0.5 });
  shell.tell({ kind: "segment", words: "open notes", final: true });
  shell.tell({ kind: "ended" });
  shell.tell({ kind: "level", rms: 0.5 });
  assert.deepEqual(heard, ["ready", 0.5, ["open notes", true], "end"]);
});

test("a problem says what helps", () => {
  assert.equal(speechProblem("notAllowed", "en-US").recovery, "openSettings");
  assert.equal(speechProblem("missingLanguage", "de").message, "Speech recognition for German isn’t installed.");
});
