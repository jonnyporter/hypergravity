// Usage: node tests/modes.mjs /path/to/wrangler-dry-run/index.js
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { Miniflare, convertV4MiniflareOptions } from "miniflare";

const script = readFileSync(process.argv[2], "utf8");
const config = mode => convertV4MiniflareOptions({
  cf: false,
  modules: true, script,
  compatibilityDate: "2026-12-01",
  bindings: { RELAY_MODE: mode },
  durableObjects: { WORMHOLE_ROOM: { className: "WormholeRoom", useSQLite: true } },
});
const mf = new Miniflare(config("public"));
const url = "https://relay.example/v1/wormhole/";
const room = "a".repeat(32);
const other = "b".repeat(32);
const proof = "c".repeat(43);
const host = "h".repeat(43);
const socket = async (name, role, status, auth, reason = 'relay_disabled') => {
  const res = await mf.dispatchFetch(url + name, {headers: {
    Upgrade: "websocket", "X-Wormhole-Role": role,
    ...(role === "host" ? {"X-Wormhole-Host-Auth": auth ?? host, "X-Wormhole-Client-Auth": proof}
                        : {"X-Wormhole-Auth": auth ?? proof}),
  }});
  assert.equal(res.status, status, role + " in " + name);
  if (status === 503) {
    assert.equal(res.headers.get("Retry-After"), "300");
    assert.equal((await res.json()).status, reason);
  }
  res.webSocket?.accept();
  return res.webSocket;
};
const waitFrame = (ws, predicate) => new Promise((resolve,reject) => {
  const timeout = setTimeout(() => reject(Error("frame timed out")), 3000);
  const receive = ({data}) => {
    if (predicate(data)) {
      clearTimeout(timeout);
      ws.removeEventListener("message", receive);
      resolve(data);
    }
  };
  ws.addEventListener("message", receive);
});
async function roundTrip() {
  const computer = await socket(room, "host", 101);
  const phone = await socket(room, "client", 101);
  const receive = waitFrame(computer, text => JSON.parse(text).type === "wormhole_frame");
  phone.send("opaque");
  const frame = JSON.parse(await receive);
  assert.equal(frame.envelope, "opaque");
  const reply = waitFrame(phone, text => text === "return");
  computer.send(JSON.stringify({...frame, envelope: "return"}));
  await reply;
  phone.close();
  computer.close();
}
async function check(mode) {
  await mf.setOptions(config(mode));
  const response = await mf.dispatchFetch("https://relay.example/health");
  assert.equal((await response.json()).mode, mode);
}
try {
  await roundTrip();
  console.log("public: round trip OK");
  await check("restricted");
  await socket(other, "host", 503, undefined, "registration_closed");
  await socket(room, "host", 403, "x".repeat(43));
  await socket(room, "client", 403, "x".repeat(43));
  await roundTrip();
  console.log("restricted: only existing rooms with correct proofs OK");
  const open = await socket(room, "host", 101);
  const closed = new Promise(resolve => open.addEventListener("close", () => resolve(true)));
  await check("disabled");
  await socket(room, "host", 503);
  await socket(room, "client", 503);
  await socket(other, "host", 503);
  assert.equal(await Promise.race([closed, new Promise(r => setTimeout(() => r(false), 2000))]), true);
  console.log("disabled: old connection ended and new requests paused OK");
  await check("public");
  await roundTrip();
  const fresh = await socket(other, "host", 101, "n".repeat(43));
  fresh.close();
  console.log("reopened: original access and fresh registration OK");
} finally {
  await mf.dispose();
}
