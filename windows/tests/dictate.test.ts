import assert from "node:assert/strict";
import { test, type TestContext } from "node:test";
import { Dictation } from "../src/state/dictation";
import { TestMicrophone } from "./microphone";

/** Lets promises settle. */
const settle = async () => {
  for (let turn = 0; turn < 10; turn += 1) await Promise.resolve();
};

function setUp(t: TestContext) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const mic = new TestMicrophone();
  const dictation = new Dictation(mic.listen);
  const given: string[] = [];
  dictation.onWords = (words) => given.push(words);
  return { mic, dictation, given };
}

test("a tap starts, another one stops and gives the cleaned words", async (t) => {
  const { mic, dictation, given } = setUp(t);
  dictation.names = async () => ({ files: ["Checkout.tsx"] });
  dictation.hold();
  t.mock.timers.tick(100);
  dictation.release();
  assert.ok(dictation.isPreparing);
  await settle();
  assert.ok(dictation.isListening);
  assert.deepEqual(mic.options.words, ["checkout"]);
  mic.hear("um fix");
  assert.equal(dictation.partial, "um fix");
  mic.hear("um fix the the bug", true);
  mic.hear("in check");
  assert.equal(dictation.partial, "um fix the the bug in check");
  dictation.toggle();
  assert.ok(!dictation.isListening && !mic.isOpen);
  assert.deepEqual(given, []);
  mic.hear("in checkout", true);
  mic.options.onEnd?.();
  assert.deepEqual(given, ["fix the bug in `Checkout.tsx`"]);
  assert.equal(dictation.partial, "");
});

test("a longer press dictates until it is released", async (t) => {
  const { mic, dictation, given } = setUp(t);
  dictation.hold();
  t.mock.timers.tick(249);
  assert.ok(!dictation.isPreparing);
  t.mock.timers.tick(1);
  await settle();
  assert.ok(dictation.isListening);
  mic.hear("hello", true);
  dictation.release();
  assert.ok(!mic.isOpen);
  mic.options.onEnd?.();
  assert.deepEqual(given, ["hello"]);
  t.mock.timers.tick(5000);
  assert.equal(dictation.error, null);
});

test("a press while it listens stops on release", async (t) => {
  const { mic, dictation } = setUp(t);
  dictation.toggle();
  await settle();
  dictation.hold();
  t.mock.timers.tick(1000);
  assert.ok(dictation.isListening);
  dictation.release();
  assert.ok(!dictation.isListening);
  assert.equal(mic.starts, 1);
});

test("a release before the microphone opened gives nothing and leaves it closed", async (t) => {
  const { mic, dictation, given } = setUp(t);
  dictation.hold();
  t.mock.timers.tick(250);
  dictation.release();
  await settle();
  assert.equal(mic.starts, 0);
  assert.deepEqual(given, []);
});

test("words that never settle are given after three seconds, and silence is told", async (t) => {
  const { mic, dictation, given } = setUp(t);
  dictation.toggle();
  await settle();
  mic.hear("half a sentence");
  dictation.stop();
  t.mock.timers.tick(3000);
  assert.deepEqual(given, ["half a sentence"]);
  assert.equal(dictation.error?.message, undefined);

  dictation.toggle();
  await settle();
  dictation.stop();
  t.mock.timers.tick(3000);
  assert.equal(given.length, 1);
  assert.match(dictation.error?.message ?? "", /draft is unchanged/);
});

test("a problem keeps the words, and closing the page drops them", async (t) => {
  const { mic, dictation, given } = setUp(t);
  dictation.toggle();
  await settle();
  mic.hear("keep this", true);
  mic.options.onError?.("noMicrophone");
  assert.deepEqual(given, ["keep this"]);
  assert.match(dictation.error?.message ?? "", /No microphone/);

  mic.isOpen = false;
  dictation.toggle();
  await settle();
  assert.equal(dictation.error, null);
  mic.hear("not this", true);
  dictation.cancel();
  mic.options.onEnd?.();
  assert.equal(given.length, 1);
  assert.ok(!mic.isOpen);
});

test("slow names do not hold up the microphone", async (t) => {
  const { mic, dictation } = setUp(t);
  dictation.names = () => new Promise(() => {});
  dictation.toggle();
  await settle();
  assert.equal(mic.starts, 0);
  t.mock.timers.tick(500);
  await settle();
  assert.ok(dictation.isListening);
  dictation.cancel();
});
