import assert from "node:assert/strict";
import test from "node:test";
import { needsSandbox, readPicture } from "../src/components/conversation/sandbox/pictures.ts";
import { Gate, appended, clamped, cleaned, readAsked, readLink, readReference, type AppRights } from "../src/components/conversation/sandbox/policy.ts";

const rights: AppRights = { server: "maps", tools: ["route"], mode: "agent" };
const ask = (message: unknown, gate = new Gate(), now = 0, own = rights) => readAsked(typeof message === "string" ? message : JSON.stringify(message), own, gate, now);
const problemOf = (asked: ReturnType<typeof ask>) => (asked.do === "answer" ? (asked.reply?.error as { code: number; message: string } | undefined) : undefined);
const touched = (now = 0) => {
  const gate = new Gate();
  gate.touch(now);
  return gate;
};

test("a reference names a server and a page of it", () => {
  assert.deepEqual(readReference('{"server":" maps ","uri":"ui://maps/route"}'), { server: "maps", uri: "ui://maps/route", title: null });
  assert.deepEqual(readReference('{"server_id":"a","server":"a","resourceUri":"UI://x","title":" Map "}'), { server: "a", uri: "UI://x", title: "Map" });
  for (const refused of ['{"server_id":"a","server":"b","uri":"ui://x"}', '{"server":"a","uri":"https://x"}', '{"server":"a","uri":"ui://"}', '{"server":"a","uri":"ui://a b"}', '{"server":1,"uri":"ui://x"}', "[]", "no", `{"server":"a","uri":"ui://${"x".repeat(4096)}"}`]) {
    assert.equal(readReference(refused), null, refused.slice(0, 60));
  }
});

test("a page learns what it may do", () => {
  const hello = ask({ jsonrpc: "2.0", id: 1, method: "ui/initialize" });
  assert.deepEqual(hello, { do: "answer", reply: { jsonrpc: "2.0", id: 1, result: { host: "Hypergravity", bridge: "mcp-app", capabilities: { openLink: true, message: true, tools: true } } } });
  const inPlan = ask({ id: "a", method: "ui/initialize" }, new Gate(), 0, { ...rights, mode: "plan" });
  assert.equal(inPlan.do === "answer" && (inPlan.reply?.result as { capabilities: { tools: boolean } }).capabilities.tools, false);
});

test("what cannot be read is refused", () => {
  assert.equal(problemOf(ask({ id: 1, method: "ui/other" }))?.code, -32601);
  assert.equal(problemOf(ask({ id: 1 }))?.code, -32602);
  assert.equal(problemOf(ask({ id: 1, method: "tools/call", params: [] }))?.code, -32602);
  for (const silent of ["{", "[1]", JSON.stringify({ method: "ui/other" }), JSON.stringify({ id: 1, method: "ui/initialize", params: { text: "x".repeat(65_536) } }), `{"id":1,"method":"ui/initialize","params":${'{"a":'.repeat(40)}1${"}".repeat(41)}`]) {
    assert.deepEqual(ask(silent), { do: "answer", reply: null }, silent.slice(0, 40));
  }
});

test("a link and a draft need a click of their own", () => {
  const open = { id: 1, method: "ui/open-link", params: { url: "https://Example.com/a" } };
  assert.deepEqual(ask(open), { do: "answer", reply: null });
  const gate = touched();
  assert.deepEqual(ask(open, gate, 500), { do: "open", url: "https://example.com/a", host: "example.com" });
  assert.deepEqual(ask(open, gate, 600), { do: "answer", reply: null });
  gate.touch(700);
  assert.deepEqual(ask(open, gate, 800), { do: "answer", reply: null }, "one a second");
  gate.touch(1600);
  assert.equal(ask(open, gate, 1700).do, "open");
  assert.equal(ask(open, touched(), 1001).do, "answer", "a click from long ago");
  assert.deepEqual(ask({ method: "ui/message", params: { content: [{ type: "text", text: "a" }, { type: "image" }, { type: "text", text: "b\u200b" }] } }, touched()), { do: "draft", text: "a\nb" });
  assert.deepEqual(ask({ method: "ui/message", params: { text: " \u202e " } }, touched()), { do: "answer", reply: null });
});

test("only the tools of the page are called", () => {
  const call = (params: object, mode = "agent") => ask({ id: 7, method: "tools/call", params }, new Gate(), 0, { ...rights, mode });
  assert.deepEqual(call({ name: "route", arguments: { b: 1, a: { d: 1, c: [{ z: 1, y: 2 }] } } }), { do: "call", id: 7, server: "maps", tool: "route", arguments: '{"a":{"c":[{"y":2,"z":1}],"d":1},"b":1}' });
  assert.equal(problemOf(call({ name: "route", server_id: "files" }))?.message, "The MCP server doesn’t match this app.");
  assert.equal(problemOf(call({ name: "route", server_id: "maps", serverId: "files" }))?.message, "The MCP server doesn’t match this app.");
  assert.equal(problemOf(call({ name: "erase" }))?.message, "The tool isn’t allowed for this app.");
  assert.equal(problemOf(call({ name: "route", toolName: "erase" }))?.message, "The tool isn’t allowed for this app.");
  assert.equal(problemOf(call({ name: "route" }, "ask"))?.message, "Tool calls aren’t allowed in Ask mode.");
  assert.equal(problemOf(call({ name: "route", arguments: "x" }))?.code, -32602);
  const gate = new Gate();
  const times = Array.from({ length: 6 }, (_, at) => ask({ id: 1, method: "tools/call", params: { name: "route" } }, gate, at).do);
  assert.deepEqual(times, ["call", "call", "call", "call", "call", "answer"]);
  assert.equal(ask({ id: 1, method: "tools/call", params: { name: "route" } }, gate, 10_001).do, "call");
});

test("only plain https addresses can be opened", () => {
  assert.deepEqual(readLink("https://a.example:8443/x?y=1#z"), { url: "https://a.example:8443/x?y=1#z", host: "a.example:8443" });
  assert.equal(readLink("https://a.example:443/")?.host, "a.example");
  for (const refused of ["http://a.example", "https://user@a.example", "https://a%2eb.example", "https://", "https:a.example", "https://a.example/\\b", "https://a b.example", "https://a.example:0/", "https://a.example:99999/", "https://a\u200b.example", "javascript:alert(1)", `https://a.example/${"x".repeat(2048)}`]) {
    assert.equal(readLink(refused), null, refused.slice(0, 60));
  }
});

test("a draft is cleaned, cut and put behind what is there", () => {
  assert.equal(cleaned("a\u2066b\ufeffc"), "abc");
  assert.equal(clamped("ab👩‍👩‍👧", 5), "ab");
  assert.equal(appended("", "new"), "new");
  assert.equal(appended("old", "new"), "old\n\nnew");
  assert.equal(appended("old\n", "new"), "old\n\nnew");
});

test("a picture comes from the folder or from the text, never from the network", () => {
  assert.deepEqual(readPicture("docs/./a%20b.PNG"), { from: "file", path: "docs/a b.PNG", isDrawing: false });
  assert.deepEqual(readPicture("docs\\a.svg"), { from: "file", path: "docs/a.svg", isDrawing: true });
  assert.deepEqual(readPicture("c:\\Work\\plums\\shot.png", "C:\\work\\Plums\\"), { from: "file", path: "shot.png", isDrawing: false });
  assert.deepEqual(readPicture("/home/jo/plums/shot.png", "/home/jo/plums"), { from: "file", path: "shot.png", isDrawing: false });
  for (const refused of ["../a.png", "docs/../../a.png", "~/a.png", "a.exe", "a.png?x", "a%2fb.png", "file:///a.png", "C:\\other\\a.png", "C:\\work\\plums-2\\a.png", "", "a.png:stream.png"]) {
    assert.equal(readPicture(refused, "C:\\work\\plums").from, "nowhere", refused);
  }
  assert.deepEqual(readPicture("https://a.example/x.png"), { from: "web", link: { url: "https://a.example/x.png", host: "a.example" } });
  assert.deepEqual(readPicture("http://a.example/x.png"), { from: "web", link: null });
  assert.deepEqual(readPicture("//a.example/x.png"), { from: "web", link: null });
  assert.equal(readPicture("data:image/png;base64,iVBORw0KGgo=").from, "data");
  assert.equal(readPicture("data:image/png,abc").from, "nowhere");
  assert.equal(readPicture("data:text/html;base64,aGk=").from, "nowhere");
  assert.deepEqual(readPicture("data:image/svg+xml,%3Csvg%2F%3E"), { from: "drawing", svg: "<svg/>" });
  assert.deepEqual(readPicture(`data:image/svg+xml;base64,${btoa("<svg/>")}`), { from: "drawing", svg: "<svg/>" });
  assert.equal(readPicture("data:image/svg+xml,%zz").from, "nowhere");
  assert.equal(needsSandbox(readPicture("a.svg")), true);
  assert.equal(needsSandbox(readPicture("a.png")), false);
});
