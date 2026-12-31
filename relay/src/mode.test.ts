import test from "node:test";
import assert from "node:assert/strict";
import worker, { WormholeRoom } from "./index.ts";
import type { Env } from "./index.ts";
import { relayMode } from "./mode.ts";

const room = "a".repeat(32);
const url = "https://relay.example/";
const namespace = {} as DurableObjectNamespace; // No room lookup may occur.

test("the service stays off with an invalid or missing mode", async () => {
  assert.equal(relayMode({ RELAY_MODE: " Public " }), "public");
  assert.equal(relayMode({ RELAY_MODE: "RESTRICTED" }), "restricted");
  for (const setting of [undefined, "", "pubic", "closed", "disabled"]) {
    const env = { RELAY_MODE: setting, WORMHOLE_ROOM: namespace };
    const status = await worker.fetch(new Request(url + "health"), env);
    assert.equal(status.headers.get("Cache-Control"), "no-store");
    assert.equal((await status.json() as {mode:string}).mode, "disabled");
    for (const path of ["guest", "v1/push/" + room, "v1/hooks/" + room + "/hook",
      "v1/guests/" + room, "v1/guests/" + room + "/" + "c".repeat(64),
      "v1/wormhole/" + room + "?mode=public"]) {
      const res = await worker.fetch(new Request(url + path, {
        headers: { "X-Relay-Mode": "public" },
      }), env);
      assert.equal(res.status, 503);
      assert.equal(res.headers.get("Retry-After"), "300");
    }
  }
});

test("disabled rooms close restored sockets, refuse direct calls and stop frame delivery", async () => {
  const codes: number[] = [];
  const socket = { close(code: number) { codes.push(code); } } as WebSocket;
  const state = {
    setWebSocketAutoResponse(pair: unknown) { assert.equal(pair, undefined); },
    getWebSockets() { return [{close() { throw Error("gone"); }}, socket]; },
  } as unknown as DurableObjectState;
  const env: Env = { RELAY_MODE: "disabled", WORMHOLE_ROOM: namespace };
  const object = new WormholeRoom(state, env);
  assert.equal((await object.fetch(new Request(url))).status, 503);
  await object.webSocketMessage(socket, "ignored");
  assert.deepEqual(codes, [1013, 1013]);
});
