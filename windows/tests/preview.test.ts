import assert from "node:assert/strict";
import { test, mock } from "node:test";
import { added, consoleAnswer, consoleEntry, EMPTY, hiddenOlder, isFailure, networkAnswer, networkEntry, recent, scrubbed, seen, visible, type ConsoleEntry, type Entries } from "../src/components/side/previewEntries.ts";
import { FIND, previewKeys } from "../src/components/side/previewKeys.ts";
import { cropOf, pinFrom, pinParts, pinTitle, readPointed } from "../src/components/side/previewPins.ts";
import { localPort, normalOrigin, originOf, signedInSites } from "../src/components/side/previewPlaces.ts";
import { PreviewReloads } from "../src/components/side/previewReloads.ts";

test("keeps a thousand lines and shows the last two hundred", () => {
  const lines = Array.from({ length: 1050 }, (_, index) => consoleEntry({ level: "log", text: `line ${index + 1}` }));
  let all: Entries<ConsoleEntry> = lines.reduce((entries, line) => added(entries, [line]), EMPTY as Entries<ConsoleEntry>);
  assert.equal(all.all.length, 1000);
  assert.equal(seen(all).length, 200);
  assert.equal(seen(all)[0].text, "line 851");
  assert.equal(hiddenOlder(all), 800);
  all = { ...all, showsOlder: true };
  assert.equal(seen(all)[0].text, "line 51");
  assert.equal(recent(all).length, 200);
});

test("takes out what nobody can see", () => {
  assert.equal(visible("a\u200bb\u202ec\u0007\nd"), "abc\nd");
  assert.equal(visible("a\nb\tc", false), "abc");
  assert.equal(consoleEntry({ level: "LOUD", text: "x" }).level, "log");
  assert.equal(consoleEntry({ level: "Error", text: "x\u200b" }).text, "x");
});

test("knows what failed to load", () => {
  const entry = (raw: Record<string, unknown>) => networkEntry({ method: "get", url: "http://localhost:5173/a", ...raw })!;
  assert.equal(isFailure(entry({ status: 200, ok: true })), false);
  assert.equal(isFailure(entry({ status: 404, ok: false })), true);
  assert.equal(isFailure(entry({ error: "net::ERR_FAILED" })), true);
  assert.equal(networkEntry({ method: "GET" }), null);
  const { timestamp, ...answer } = networkAnswer(entry({ status: 200, ok: true, durationMs: 12.5 }));
  assert.ok(timestamp);
  assert.deepEqual(answer, { method: "GET", url: "http://localhost:5173/a", ok: true, status: 200, duration_ms: 12.5 });
  assert.deepEqual(Object.keys(consoleAnswer(consoleEntry({ level: "warn", text: "x" }))), ["level", "text", "timestamp"]);
});

test("gives an agent no cookies and no sign-ins", () => {
  assert.deepEqual(
    scrubbed({
      url: "http://localhost:5173",
      Cookie: "a=b",
      "set\u200b-cookie": "a=b",
      headers: [["Authorization", "Bearer x"], ["accept", "*/*"], { name: "Set-Cookie", value: "a" }, { key: "host", value: "h" }, "Cookie: a=b", "accept: text/html"],
      request_headers: { authorization: "x", "content-type": "text/html" },
      nested: [{ text: "GET /\r\nCookie: a=b\nAccept: text/html" }],
      count: 3,
      none: null,
    }),
    {
      url: "http://localhost:5173",
      headers: [["accept", "*/*"], { key: "host", value: "h" }, "accept: text/html"],
      request_headers: { "content-type": "text/html" },
      nested: [{ text: "GET /\nAccept: text/html" }],
      count: 3,
      none: null,
    },
  );
});

test("reads exact sites only", () => {
  assert.equal(normalOrigin(" https://App.Example.com/ "), "https://app.example.com");
  assert.equal(normalOrigin("https://app.example.com:443"), "https://app.example.com");
  assert.equal(normalOrigin("http://localhost:5173"), "http://localhost:5173");
  assert.equal(normalOrigin("http://[::1]:5173"), "http://[::1]:5173");
  for (const bad of ["http://example.com", "https://*.example.com", "https://a@example.com", "https://example.com/a", "https://example.com?x", "example.com", "ftp://example.com", "https://ex%61mple.com", "https://a.com:0", ""]) {
    assert.equal(normalOrigin(bad), null, bad);
  }
  assert.equal(originOf("http://127.0.0.1:3000/a?b#c"), "http://127.0.0.1:3000");
  assert.equal(originOf("https://me:secret@example.com/"), null);
  assert.equal(localPort("http://localhost/a"), 80);
  assert.equal(localPort("https://example.com"), null);
});

test("finds the sites of cookies", () => {
  const known = ["https://app.example.com", "http://localhost:9000"];
  assert.deepEqual(signedInSites([{ domain: "localhost", secure: false }], [3000, 5173], known), ["http://localhost:3000", "http://localhost:5173", "http://localhost:9000"]);
  assert.deepEqual(signedInSites([{ domain: ".example.com", secure: true }], [3000], known), ["https://app.example.com", "https://example.com"]);
  assert.deepEqual(signedInSites([{ domain: "*.example.com", secure: true }, { domain: "", secure: true }], [3000], known), []);
});

test("takes nothing of a pointed element as the page says it", () => {
  const raw = { kind: "pin", role: "button", text: "Save\u200b order", selector: "#save", rect: [10, 20, 100, 30], view: [800, 600], sourceFile: "src/Order.tsx", sourceLine: 41 };
  const pointed = readPointed(raw);
  assert.equal(pointed.text, "Save order");
  const pin = pinFrom(pointed, null);
  assert.match(pin.id, /^pin_[0-9a-f]{8}$/);
  assert.equal(pin.label, "The button Save order, Order.tsx:41");
  assert.deepEqual(pinParts(pin), { lead: "The button Save order", spot: "Order.tsx:41" });
  for (const sourceFile of ["/etc/passwd", "~/x", "..\\x", "a/../b", "C:/x"]) assert.equal(readPointed({ ...raw, sourceFile }).file, null, sourceFile);
  assert.equal(readPointed({ ...raw, rect: [1, 2, -3, 4] }).rect, null);
  assert.equal(readPointed({ ...raw, isSensitive: true }).text, "");
  const plain = pinFrom(readPointed({ ...raw, sourceFile: null, sourceLine: null }), "data:image/png;base64,x");
  assert.equal(plain.image_data_url, null);
  assert.equal(pinTitle(plain), "The button “Save order”, 100 by 30");
});

test("cuts the picture of an element at the edges of the page", () => {
  const at = (rect: number[]) => cropOf(readPointed({ rect, view: [800, 600] }));
  assert.deepEqual(at([10, 20, 100, 30]), [6, 16, 108, 38]);
  assert.deepEqual(at([-50, 590, 100, 30]), [0, 586, 54, 14]);
  assert.equal(at([900, 20, 100, 30]), null);
  assert.equal(at([10, 20, 0, 30]), null);
});

test("loads again once, and not when the server did it", () => {
  mock.timers.enable({ apis: ["setTimeout", "Date"] });
  let count = 0;
  const reloads = new PreviewReloads(() => (count += 1));
  reloads.noteChange("agent");
  reloads.noteChange("person");
  mock.timers.tick(499);
  assert.equal(count, 0);
  mock.timers.tick(1);
  assert.equal(count, 1);
  mock.timers.tick(20_000);
  assert.equal(count, 1);

  reloads.noteChange("person");
  mock.timers.tick(9_999);
  assert.equal(count, 1);
  mock.timers.tick(1);
  assert.equal(count, 2);

  reloads.noteChange("agent");
  mock.timers.tick(100);
  reloads.noteHot();
  mock.timers.tick(1_000);
  assert.equal(count, 2);

  // The server was faster than the word of the change.
  mock.timers.tick(5_000);
  reloads.noteHot();
  mock.timers.tick(300);
  reloads.noteChange("agent");
  mock.timers.tick(1_000);
  assert.equal(count, 2);
  mock.timers.tick(5_000);
  reloads.noteChange("agent");
  mock.timers.tick(500);
  assert.equal(count, 3);

  reloads.noteChange("agent");
  reloads.turn(false);
  mock.timers.tick(1_000);
  assert.equal(count, 3);
  mock.timers.reset();
});

test("hears the keys of the app in the page, and leaves the others to it", () => {
  const keys = previewKeys([
    { command: "search", key: "k", modifiers: ["command"], when: "everywhere" },
    { command: "terminal", key: "`", modifiers: ["command"], when: "everywhere" },
    { command: "nextSession", key: "down", modifiers: ["command", "option"], when: "everywhere" },
    { command: "delete", key: "delete", modifiers: ["command"], when: "everywhere" },
    { command: "send", key: "return", modifiers: [], when: "composer" },
    { command: "stop", key: "escape", modifiers: [], when: "everywhere" },
  ]);
  assert.deepEqual(keys.map(({ name, code }) => [name, code]), [["search", 0x4b], ["terminal", 0xc0], ["nextSession", 0x28], [FIND, 0x46]]);
});
