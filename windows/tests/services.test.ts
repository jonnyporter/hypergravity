import assert from "node:assert/strict";
import test from "node:test";

const kept = new Map<string, string>();
Object.assign(globalThis, {
  window: Object.assign(globalThis.window ?? new EventTarget(), {
    localStorage: {
      getItem: (key: string) => kept.get(key) ?? null,
      setItem: (key: string, value: string) => void kept.set(key, value),
      removeItem: (key: string) => void kept.delete(key),
    },
    location: new URL("http://localhost/"),
  }),
});
const { staysAwake } = await import("../src/model/awake.ts");
const { SLINGSHOT_KEY, showSlingshotIsOn } = await import("../src/state/slingshotKey.ts");

const quiet = { onPower: true, works: false, phoneMayCall: false, night: null };

test("on battery the computer sleeps whatever goes on", () => {
  assert.equal(staysAwake({ onPower: false, works: true, phoneMayCall: true, night: { wants: true, shift: "running" } }), false);
});

test("on power it stays awake for work and for a phone that may call", () => {
  assert.equal(staysAwake(quiet), false);
  assert.equal(staysAwake({ ...quiet, works: true }), true);
  assert.equal(staysAwake({ ...quiet, phoneMayCall: true }), true);
});

test("for the night until its shift is over", () => {
  assert.equal(staysAwake({ ...quiet, night: { wants: false, shift: null } }), false);
  assert.equal(staysAwake({ ...quiet, night: { wants: true, shift: null } }), true);
  assert.equal(staysAwake({ ...quiet, night: { wants: true, shift: "running" } }), true);
  assert.equal(staysAwake({ ...quiet, night: { wants: true, shift: "done" } }), false);
});

test("the mark of Slingshot goes with it", () => {
  showSlingshotIsOn(true);
  assert.equal(kept.has(SLINGSHOT_KEY), true);
  showSlingshotIsOn(false);
  assert.equal(kept.has(SLINGSHOT_KEY), false);
});
