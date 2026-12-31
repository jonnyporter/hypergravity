import assert from "node:assert/strict";
import test, { after, before, describe } from "node:test";

import {
  HOOK_BOX_VERSION,
  HOOK_QUEUE_TTL_MS,
  HOOK_RATE_WINDOW_MS,
  MAX_HOOK_BODY_BYTES,
  MAX_HOOK_HEADER_BYTES,
  base64UrlEncode,
  consumeHookQuota,
  decodeBase64Url,
  enqueueHookEnvelope,
  extractAllowlistedHeaders,
  flushHookQueue,
  parseHostPublicKey,
  parseWormholeHooksControl,
  readHookBody,
  refundHookQuota,
  sealHookEnvelope,
  updateHooksConfig,
  updateHostPub,
  validateHmacTimestamp,
  validateHostPublicKey,
} from "./hooks.ts";
import type { HookEnvelopePlaintext, HookFrame, HookStorage } from "./hooks.ts";
import worker, { WormholeRoom } from "./index.ts";
import type { Env } from "./index.ts";

const ROOM_A = "room_hooks_alpha_0123456789abcdef";
const ROOM_B = "room_hooks_bravo_0123456789abcdef";
const HOST_AUTH = "host_proof_0123456789abcdef0123456789abcdef";
const CLIENT_AUTH = "client_proof_0123456789abcdef0123456789abcdef";
const HOOK_1 = "hook_alpha_1";
const HOOK_2 = "hook_bravo_2";
const HOOK_3 = "hook_charlie_3";

const textEncoder = new TextEncoder();
const textDecoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: false });

class FakeWebSocket {
  static OPEN = 1;
  readyState = 1;
  sent: string[] = [];
  failOnSend = false;
  private attachment: unknown = null;

  serializeAttachment(value: unknown): void {
    this.attachment = value;
  }

  deserializeAttachment(): unknown {
    return this.attachment;
  }

  send(data: string): void {
    if (this.failOnSend || this.readyState !== 1) {
      throw new Error("socket closed");
    }
    this.sent.push(data);
  }

  close(_code?: number, _reason?: string): void {
    this.readyState = 3;
  }
}

class FakeWebSocketPair {
  0: FakeWebSocket;
  1: FakeWebSocket;

  constructor() {
    this[0] = new FakeWebSocket();
    this[1] = new FakeWebSocket();
  }
}

class FakeWebSocketRequestResponsePair {
  request: string;
  response: string;

  constructor(request: string, response: string) {
    this.request = request;
    this.response = response;
  }
}

class FakeStorage implements HookStorage {
  readonly data = new Map<string, unknown>();

  async get<T>(key: string): Promise<T | undefined> {
    return this.data.get(key) as T | undefined;
  }

  async put(key: string, value: unknown): Promise<void> {
    this.data.set(key, value);
  }

  async delete(key: string): Promise<boolean> {
    return this.data.delete(key);
  }

  async setAlarm(_ms: number): Promise<void> {}

  async deleteAll(): Promise<void> {
    this.data.clear();
  }
}

class FakeDurableObjectState {
  readonly storage = new FakeStorage();
  private readonly sockets: Array<{ ws: FakeWebSocket; tags: string[] }> = [];

  setWebSocketAutoResponse(_pair: unknown): void {}

  acceptWebSocket(ws: FakeWebSocket, tags: string[] = []): void {
    this.sockets.push({ ws, tags });
  }

  getWebSockets(tag?: string): FakeWebSocket[] {
    if (!tag) return this.sockets.map((entry) => entry.ws);
    return this.sockets
      .filter((entry) => entry.tags.includes(tag))
      .map((entry) => entry.ws);
  }

  getWebSocketAutoResponseTimestamp(_ws: FakeWebSocket): Date | null {
    return null;
  }
}

function makeRoomNamespace(getEnv: () => Env): {
  namespace: DurableObjectNamespace;
  rooms: Map<string, WormholeRoom>;
  states: Map<string, FakeDurableObjectState>;
} {
  const rooms = new Map<string, WormholeRoom>();
  const states = new Map<string, FakeDurableObjectState>();
  const namespace = {
    idFromName(name: string) {
      return { name } as unknown as DurableObjectId;
    },
    get(id: DurableObjectId) {
      const name = (id as unknown as { name: string }).name;
      let room = rooms.get(name);
      if (!room) {
        let state = states.get(name);
        if (!state) {
          state = new FakeDurableObjectState();
          states.set(name, state);
        }
        room = new WormholeRoom(state as unknown as DurableObjectState, getEnv());
        rooms.set(name, room);
      }
      return {
        fetch(request: Request) {
          return room!.fetch(request);
        },
      } as unknown as DurableObjectStub;
    },
  } as unknown as DurableObjectNamespace;
  return { namespace, rooms, states };
}

function makeEnv(): {
  env: Env;
  rooms: Map<string, WormholeRoom>;
  states: Map<string, FakeDurableObjectState>;
} {
  let env!: Env;
  const created = makeRoomNamespace(() => env);
  env = { RELAY_MODE: "public", WORMHOLE_ROOM: created.namespace };
  return { env, rooms: created.rooms, states: created.states };
}

async function generateHostKeyPair(): Promise<{
  privateKey: CryptoKey;
  publicKey: CryptoKey;
  pubBytes: Uint8Array<ArrayBuffer>;
  pubB64: string;
}> {
  const pair = (await crypto.subtle.generateKey(
    { name: "X25519" },
    true,
    ["deriveBits"]
  )) as CryptoKeyPair;
  const pubBytes = new Uint8Array(
    (await crypto.subtle.exportKey("raw", pair.publicKey)) as ArrayBuffer
  );
  return {
    privateKey: pair.privateKey,
    publicKey: pair.publicKey,
    pubBytes,
    pubB64: base64UrlEncode(pubBytes),
  };
}

async function openHookBox(
  box: string,
  hostPriv: CryptoKey,
  hostPubBytes: Uint8Array<ArrayBuffer>
): Promise<HookEnvelopePlaintext> {
  const raw = decodeBase64Url(box);
  assert.ok(raw, "box must be canonical unpadded base64url");
  assert.equal(raw[0], HOOK_BOX_VERSION);
  assert.ok(raw.byteLength > 1 + 32 + 16);

  const epk = raw.slice(1, 33);
  const ciphertext = raw.slice(33);
  const epkKey = await crypto.subtle.importKey("raw", epk, { name: "X25519" }, false, []);
  const shared = new Uint8Array(
    (await crypto.subtle.deriveBits(
      { name: "X25519", public: epkKey },
      hostPriv,
      256
    )) as ArrayBuffer
  );
  const infoPrefix = textEncoder.encode("HG3 hook v1:");
  const info = new Uint8Array(infoPrefix.byteLength + hostPubBytes.byteLength);
  info.set(infoPrefix, 0);
  info.set(hostPubBytes, infoPrefix.byteLength);

  const hkdfKey = await crypto.subtle.importKey("raw", shared, "HKDF", false, ["deriveKey"]);
  const aesKey = await crypto.subtle.deriveKey(
    { name: "HKDF", hash: "SHA-256", salt: epk, info },
    hkdfKey,
    { name: "AES-GCM", length: 256 },
    false,
    ["decrypt"]
  );

  const aad = new Uint8Array(5 + epk.byteLength);
  aad.set([0x48, 0x47, 0x33, 0x48, 0x01], 0);
  aad.set(epk, 5);

  const plaintext = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: new Uint8Array(12), additionalData: aad },
    aesKey,
    ciphertext
  );
  return JSON.parse(textDecoder.decode(plaintext)) as HookEnvelopePlaintext;
}

async function connectHost(
  env: Env,
  states: Map<string, FakeDurableObjectState>,
  roomId: string,
  hostPubB64: string | null
): Promise<FakeWebSocket> {
  const headers: Record<string, string> = {
    Upgrade: "websocket",
    "X-Wormhole-Role": "host",
    "X-Wormhole-Host-Auth": HOST_AUTH,
    "X-Wormhole-Client-Auth": CLIENT_AUTH,
  };
  if (hostPubB64 !== null) {
    headers["X-Wormhole-Host-Pub"] = hostPubB64;
  }
  const res = await worker.fetch(
    new Request(`https://relay.example/v1/wormhole/${roomId}`, { headers }),
    env
  );
  assert.equal(res.status, 101);
  const state = states.get(roomId);
  assert.ok(state);
  const hosts = state.getWebSockets("role:host");
  assert.ok(hosts.length > 0);
  return hosts[hosts.length - 1];
}

function nowSeconds(): string {
  return String(Math.floor(Date.now() / 1000));
}

function queueItemKeys(storage: FakeStorage): string[] {
  return Array.from(storage.data.keys()).filter((key) => key.startsWith("hook_queue_item_v1:"));
}

function makeControlledBody(text: string): {
  stream: ReadableStream<Uint8Array>;
  started: Promise<void>;
  release: () => void;
} {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  let markStarted!: () => void;
  const started = new Promise<void>((resolve) => {
    markStarted = resolve;
  });
  // highWaterMark: 0 keeps pull() paused until readHookBody actually calls reader.read().
  const stream = new ReadableStream<Uint8Array>(
    {
      start(ctrl) {
        controller = ctrl;
      },
      pull() {
        markStarted();
      },
    },
    { highWaterMark: 0 }
  );
  return {
    stream,
    started,
    release() {
      controller.enqueue(textEncoder.encode(text));
      controller.close();
    },
  };
}

function postHook(
  env: Env,
  roomId: string,
  hookId: string,
  options: {
    body?: BodyInit | null;
    headers?: Record<string, string>;
    duplex?: "half";
  } = {}
): Promise<Response> {
  const body = "body" in options ? options.body : '{"event":"ping"}';
  const init: RequestInit & { duplex?: "half" } = {
    method: "POST",
    headers: options.headers ?? {},
    body,
  };
  if (options.duplex) {
    init.duplex = options.duplex;
  }
  return worker.fetch(new Request(`https://relay.example/v1/hooks/${roomId}/${hookId}`, init), env);
}

describe("relay hooks endpoint", () => {
  const globals = globalThis as Record<string, unknown>;
  const origWebSocket = globals.WebSocket;
  const origWebSocketPair = globals.WebSocketPair;
  const origPair = globals.WebSocketRequestResponsePair;
  const origResponse = globalThis.Response;

  before(() => {
    if (origWebSocket === undefined) {
      globals.WebSocket = FakeWebSocket;
    }
    globals.WebSocketPair = FakeWebSocketPair;
    globals.WebSocketRequestResponsePair = FakeWebSocketRequestResponsePair;

    const PatchedResponse = function (
      body?: BodyInit | null,
      init?: ResponseInit & { webSocket?: unknown }
    ) {
      if (init?.status === 101) {
        return {
          status: 101,
          ok: false,
          headers: new Headers(init.headers),
          webSocket: init.webSocket,
        };
      }
      return new origResponse(body, init);
    } as unknown as typeof Response;
    Object.setPrototypeOf(PatchedResponse, origResponse);
    PatchedResponse.prototype = origResponse.prototype;
    PatchedResponse.json = origResponse.json.bind(origResponse);
    PatchedResponse.redirect = origResponse.redirect.bind(origResponse);
    PatchedResponse.error = origResponse.error.bind(origResponse);
    globals.Response = PatchedResponse;
  });

  after(() => {
    globals.WebSocket = origWebSocket;
    globals.WebSocketPair = origWebSocketPair;
    globals.WebSocketRequestResponsePair = origPair;
    globals.Response = origResponse;
  });

  test("validates HTTP method, X-Wormhole-Host-Pub, and wormhole_hooks control frames", async () => {
    const { env, rooms, states } = makeEnv();

    const getRes = await worker.fetch(
      new Request(`https://relay.example/v1/hooks/${ROOM_A}/${HOOK_1}`, { method: "GET" }),
      env
    );
    assert.equal(getRes.status, 405);
    assert.equal(getRes.headers.get("Allow"), "POST");

    const badPubRes = await worker.fetch(
      new Request(`https://relay.example/v1/wormhole/${ROOM_A}`, {
        headers: {
          Upgrade: "websocket",
          "X-Wormhole-Role": "host",
          "X-Wormhole-Host-Auth": HOST_AUTH,
          "X-Wormhole-Client-Auth": CLIENT_AUTH,
          "X-Wormhole-Host-Pub": "not-a-valid-key",
        },
      }),
      env
    );
    assert.equal(badPubRes.status, 400);

    // Non-zero small-order X25519 points (u = 1 and u = p - 1) must be rejected with 400.
    const smallOrderOne = new Uint8Array(32);
    smallOrderOne[0] = 1;
    const smallOrderPMinus1 = new Uint8Array(32).fill(0xff);
    smallOrderPMinus1[0] = 0xec;
    smallOrderPMinus1[31] = 0x7f;
    for (const badBytes of [smallOrderOne, smallOrderPMinus1]) {
      const badB64 = base64UrlEncode(badBytes);
      assert.equal((await validateHostPublicKey(badB64)).ok, false);
      const smallRes = await worker.fetch(
        new Request(`https://relay.example/v1/wormhole/${ROOM_A}`, {
          headers: {
            Upgrade: "websocket",
            "X-Wormhole-Role": "host",
            "X-Wormhole-Host-Auth": HOST_AUTH,
            "X-Wormhole-Client-Auth": CLIENT_AUTH,
            "X-Wormhole-Host-Pub": badB64,
          },
        }),
        env
      );
      assert.equal(smallRes.status, 400);
    }

    assert.equal(parseHostPublicKey(base64UrlEncode(new Uint8Array(32))).ok, false);
    assert.equal(parseHostPublicKey(null).ok, true);

    // If a small-order key ever lands in storage, delivery returns 503 without charging quota.
    const hostKeys = await generateHostKeyPair();
    const okHost = await connectHost(env, states, ROOM_B, hostKeys.pubB64);
    const roomB = rooms.get(ROOM_B)!;
    await roomB.webSocketMessage(
      okHost as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );
    await states.get(ROOM_B)!.storage.put("hooks_state_v1", {
      hostPub: base64UrlEncode(smallOrderOne),
      hookIds: [HOOK_1],
      paused: false,
    });
    const smallDelivery = await postHook(env, ROOM_B, HOOK_1, {
      headers: { "X-GitHub-Delivery": "small-order-1" },
    });
    assert.equal(smallDelivery.status, 503);
    assert.deepEqual(await smallDelivery.json(), { status: "host_key_missing" });
    assert.equal(states.get(ROOM_B)!.storage.data.has("hook_rate_v1"), false);

    const tooManyIds = Array.from({ length: 101 }, (_, i) => `hook_${i}`);
    assert.equal(
      parseWormholeHooksControl({ type: "wormhole_hooks", hook_ids: tooManyIds, paused: false }),
      null
    );
    assert.equal(
      parseWormholeHooksControl({ type: "wormhole_hooks", hook_ids: ["bad/id"], paused: false }),
      null
    );
    assert.equal(
      parseWormholeHooksControl({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: "no" }),
      null
    );
    assert.deepEqual(
      parseWormholeHooksControl({
        type: "wormhole_hooks",
        hook_ids: [HOOK_1, HOOK_1, HOOK_2],
        paused: true,
      }),
      { hookIds: [HOOK_1, HOOK_2], paused: true }
    );

    // Unbound room returns 404.
    const unbound = await postHook(env, ROOM_A, HOOK_1);
    assert.equal(unbound.status, 404);
    assert.deepEqual(await unbound.json(), { status: "hook_not_found" });

    // Host without X-Wormhole-Host-Pub cannot receive sealed hooks (503).
    const noPubHost = await connectHost(env, states, ROOM_A, null);
    const noPubRoom = rooms.get(ROOM_A)!;
    await noPubRoom.webSocketMessage(
      noPubHost as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );
    const missingKeyRes = await postHook(env, ROOM_A, HOOK_1, {
      headers: {
        "X-Hypergravity-Delivery": "deliv-1",
        "X-Hypergravity-Timestamp": nowSeconds(),
      },
    });
    assert.equal(missingKeyRes.status, 503);
    assert.deepEqual(await missingKeyRes.json(), { status: "host_key_missing" });
  });

  test("seals hmac_v1 and github deliveries to X-Wormhole-Host-Pub and strips non-allowlisted headers", async () => {
    const { env, rooms, states } = makeEnv();
    const hostKeys = await generateHostKeyPair();
    const hostWs = await connectHost(env, states, ROOM_A, hostKeys.pubB64);
    const room = rooms.get(ROOM_A)!;

    await room.webSocketMessage(
      hostWs as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );

    const payloadText = '{"action":"opened","issue":{"number":42}}';
    const res = await postHook(env, ROOM_A, HOOK_1, {
      body: payloadText,
      headers: {
        "Content-Type": "application/json",
        "User-Agent": "Sender/1.0",
        "X-Hypergravity-Delivery": "hg-deliv-001",
        "X-Hypergravity-Timestamp": nowSeconds(),
        "X-Hypergravity-Signature": "sha256=deadbeef",
        Authorization: "Bearer must-not-leak",
        Cookie: "session=secret",
        "X-Custom-Drop": "drop-me",
      },
    });
    assert.equal(res.status, 200);
    assert.deepEqual(await res.json(), { status: "forwarded", delivery_id: "hg-deliv-001" });
    assert.equal(hostWs.sent.length, 1);

    const frame = JSON.parse(hostWs.sent[0]) as HookFrame;
    assert.equal(frame.type, "wormhole_hook");
    assert.equal(frame.delivery_id, "hg-deliv-001");
    assert.equal(frame.box.includes("="), false);
    assert.equal(frame.box.includes("must-not-leak"), false);
    assert.equal(frame.box.includes("opened"), false);

    const opened = await openHookBox(frame.box, hostKeys.privateKey, hostKeys.pubBytes);
    assert.equal(opened.hook_id, HOOK_1);
    assert.equal(opened.delivery_id, "hg-deliv-001");
    assert.ok(Number.isFinite(Date.parse(opened.received_at)));
    assert.equal(Buffer.from(opened.body_b64, "base64").toString("utf8"), payloadText);
    assert.equal(opened.headers["content-type"], "application/json");
    assert.equal(opened.headers["user-agent"], "Sender/1.0");
    assert.equal(opened.headers["x-hypergravity-delivery"], "hg-deliv-001");
    assert.equal(opened.headers["x-hypergravity-signature"], "sha256=deadbeef");
    assert.equal("authorization" in opened.headers, false);
    assert.equal("cookie" in opened.headers, false);
    assert.equal("x-custom-drop" in opened.headers, false);

    // GitHub deliveries do not require X-Hypergravity-Timestamp.
    const ghRes = await postHook(env, ROOM_A, HOOK_1, {
      body: '{"ref":"refs/heads/main"}',
      headers: {
        "Content-Type": "application/json",
        "X-GitHub-Delivery": "gh-deliv-002",
        "X-GitHub-Event": "push",
        "X-Hub-Signature-256": "sha256=cafebabe",
      },
    });
    assert.equal(ghRes.status, 200);
    assert.equal(hostWs.sent.length, 2);

    const ghFrame = JSON.parse(hostWs.sent[1]) as HookFrame;
    assert.equal(ghFrame.type, "wormhole_hook");
    assert.equal(ghFrame.delivery_id, "gh-deliv-002");
    const ghOpened = await openHookBox(ghFrame.box, hostKeys.privateKey, hostKeys.pubBytes);
    assert.equal(ghOpened.headers["x-github-delivery"], "gh-deliv-002");
    assert.equal(ghOpened.headers["x-github-event"], "push");
    assert.equal(ghOpened.headers["x-hub-signature-256"], "sha256=cafebabe");

    // Wrong private key cannot decrypt the sealed box.
    const otherKeys = await generateHostKeyPair();
    await assert.rejects(() => openHookBox(frame.box, otherKeys.privateKey, hostKeys.pubBytes));
  });

  test("enforces delivery_id, 300 s hmac_v1 timestamp cap, unregistered hook 404, and paused 503", async () => {
    const { env, rooms, states } = makeEnv();
    const hostKeys = await generateHostKeyPair();
    const hostWs = await connectHost(env, states, ROOM_A, hostKeys.pubB64);
    const room = rooms.get(ROOM_A)!;

    await room.webSocketMessage(
      hostWs as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );

    const unknownRes = await postHook(env, ROOM_A, HOOK_2, {
      headers: {
        "X-Hypergravity-Delivery": "deliv-x",
        "X-Hypergravity-Timestamp": nowSeconds(),
      },
    });
    assert.equal(unknownRes.status, 404);
    assert.deepEqual(await unknownRes.json(), { status: "hook_not_found" });

    // Missing, blank, non-ASCII, and over-128-char delivery_id values all return 400.
    const badHeaders: Record<string, string>[] = [
      { "X-Hypergravity-Timestamp": nowSeconds() },
      { "X-Hypergravity-Delivery": "   ", "X-Hypergravity-Timestamp": nowSeconds() },
      { "X-Hypergravity-Delivery": "a".repeat(129), "X-Hypergravity-Timestamp": nowSeconds() },
      { "X-GitHub-Delivery": "has space" },
      { "X-GitHub-Delivery": "caf\u00e9" },
    ];
    for (const headers of badHeaders) {
      const badDelivery = await postHook(env, ROOM_A, HOOK_1, { headers });
      assert.equal(badDelivery.status, 400);
      assert.deepEqual(await badDelivery.json(), { status: "missing_delivery_id" });
    }

    // Sending both delivery headers still enforces the hmac_v1 timestamp check.
    const bothHeaders = await postHook(env, ROOM_A, HOOK_1, {
      headers: {
        "X-Hypergravity-Delivery": "hg-both",
        "X-GitHub-Delivery": "gh-both",
      },
    });
    assert.equal(bothHeaders.status, 401);
    assert.deepEqual(await bothHeaders.json(), { status: "stale_timestamp" });

    // Exact +/-300 s timestamp boundaries pass while +/-301 s fail.
    const fixedNowMs = 1_766_706_000_000;
    const fixedNowSec = Math.floor(fixedNowMs / 1000);
    for (const validTs of [fixedNowSec - 300, fixedNowSec + 300]) {
      assert.deepEqual(
        validateHmacTimestamp(new Headers({ "X-Hypergravity-Timestamp": String(validTs) }), fixedNowMs),
        { ok: true, value: validTs }
      );
    }
    for (const invalidTs of [fixedNowSec - 301, fixedNowSec + 301]) {
      assert.deepEqual(
        validateHmacTimestamp(new Headers({ "X-Hypergravity-Timestamp": String(invalidTs) }), fixedNowMs),
        { ok: false, status: 401, error: "stale_timestamp" }
      );
    }

    // Missing, invalid, too-old (> 300 s), and too-future (> 300 s) timestamps return 401.
    const now = Math.floor(Date.now() / 1000);
    for (const ts of [null, "abc", String(now - 301), String(now + 301)]) {
      const headers: Record<string, string> = { "X-Hypergravity-Delivery": "deliv-ts" };
      if (ts !== null) headers["X-Hypergravity-Timestamp"] = ts;
      const stale = await postHook(env, ROOM_A, HOOK_1, { headers });
      assert.equal(stale.status, 401);
      assert.deepEqual(await stale.json(), { status: "stale_timestamp" });
    }

    // Paused room rejects registered hooks with 503 rules_paused and sends nothing.
    await room.webSocketMessage(
      hostWs as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: true })
    );
    const pausedRes = await postHook(env, ROOM_A, HOOK_1, {
      headers: {
        "X-Hypergravity-Delivery": "deliv-paused",
        "X-Hypergravity-Timestamp": nowSeconds(),
      },
    });
    assert.equal(pausedRes.status, 503);
    assert.deepEqual(await pausedRes.json(), { status: "rules_paused" });

    // Unregistered hook still returns 404 while paused.
    const pausedUnknown = await postHook(env, ROOM_A, HOOK_2, {
      headers: {
        "X-Hypergravity-Delivery": "deliv-paused-unknown",
        "X-Hypergravity-Timestamp": nowSeconds(),
      },
    });
    assert.equal(pausedUnknown.status, 404);
    assert.equal(hostWs.sent.length, 0);
  });

  test("enforces 64 KB body cap and 4 KB allowlisted header cap with control-char stripping", async () => {
    const { env, rooms, states } = makeEnv();
    const hostKeys = await generateHostKeyPair();
    const hostWs = await connectHost(env, states, ROOM_A, hostKeys.pubB64);
    const room = rooms.get(ROOM_A)!;

    await room.webSocketMessage(
      hostWs as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );

    const exactBody = new Uint8Array(MAX_HOOK_BODY_BYTES).fill(0x61);
    const okBodyRes = await postHook(env, ROOM_A, HOOK_1, {
      body: exactBody,
      headers: {
        "X-GitHub-Delivery": "deliv-64k",
        "X-Dropped-Huge": "z".repeat(10_000),
      },
    });
    assert.equal(okBodyRes.status, 200);

    const emptyBodyRes = await postHook(env, ROOM_A, HOOK_1, {
      body: null,
      headers: { "X-GitHub-Delivery": "deliv-empty" },
    });
    assert.equal(emptyBodyRes.status, 200);

    const bigBodyRes = await postHook(env, ROOM_A, HOOK_1, {
      body: new Uint8Array(MAX_HOOK_BODY_BYTES + 1).fill(0x62),
      headers: { "X-GitHub-Delivery": "deliv-64k-plus" },
    });
    assert.equal(bigBodyRes.status, 413);
    assert.deepEqual(await bigBodyRes.json(), { status: "payload_too_large" });

    const bigHeaderRes = await postHook(env, ROOM_A, HOOK_1, {
      body: "{}",
      headers: {
        "X-GitHub-Delivery": "deliv-big-hdr",
        "User-Agent": "u".repeat(MAX_HOOK_HEADER_BYTES + 1),
      },
    });
    assert.equal(bigHeaderRes.status, 413);
    assert.deepEqual(await bigHeaderRes.json(), { status: "headers_too_large" });

    // Multiple allowlisted headers each under 4 KB whose serialized JSON exceeds 4 KB return 413.
    const combinedHeaderRes = await postHook(env, ROOM_A, HOOK_1, {
      body: "{}",
      headers: {
        "X-GitHub-Delivery": "deliv-combined-hdr",
        "User-Agent": "u".repeat(2100),
        "X-GitHub-Event": "e".repeat(2100),
      },
    });
    assert.equal(combinedHeaderRes.status, 413);
    assert.deepEqual(await combinedHeaderRes.json(), { status: "headers_too_large" });

    // Streaming read aborts oversized body even without an honest Content-Length.
    let pulled = 0;
    let canceled = false;
    const chunk = new Uint8Array(4096).fill(65);
    const stream = new ReadableStream<Uint8Array>({
      pull(controller) {
        pulled += 1;
        if (pulled > 100) {
          controller.close();
          return;
        }
        controller.enqueue(chunk);
      },
      cancel() {
        canceled = true;
      },
    });
    const fakeReq = {
      headers: new Headers({ "Content-Length": "10" }),
      body: stream,
    } as unknown as Request;
    const streamRes = await readHookBody(fakeReq);
    assert.deepEqual(streamRes, { ok: false, status: 413, error: "payload_too_large" });
    assert.equal(canceled, true);
    assert.ok(pulled <= 20);

    // Control characters are stripped and non-allowlisted headers are ignored before capping.
    const clean = extractAllowlistedHeaders([
      ["X-GitHub-Event", "issues\r\n\x00\x07\x1bopened"],
      ["Authorization", "x".repeat(8000)],
    ]);
    assert.deepEqual(clean, { ok: true, value: { "x-github-event": "issuesopened" } });
  });

  test("enforces 30/min per hook and 60/min per room caps across DO restarts", async () => {
    const { env, rooms, states } = makeEnv();
    const hostKeys = await generateHostKeyPair();
    const hostWs = await connectHost(env, states, ROOM_A, hostKeys.pubB64);
    const roomA = rooms.get(ROOM_A)!;
    await roomA.webSocketMessage(
      hostWs as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1, HOOK_2, HOOK_3], paused: false })
    );

    const hostKeysB = await generateHostKeyPair();
    const hostWsB = await connectHost(env, states, ROOM_B, hostKeysB.pubB64);
    const roomB = rooms.get(ROOM_B)!;
    await roomB.webSocketMessage(
      hostWsB as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );

    // Rejected 400/401/413 requests must not consume delivery quota.
    assert.equal((await postHook(env, ROOM_A, HOOK_1)).status, 400);
    assert.equal(
      (
        await postHook(env, ROOM_A, HOOK_1, {
          headers: {
            "X-Hypergravity-Delivery": "bad-ts",
            "X-Hypergravity-Timestamp": "1",
          },
        })
      ).status,
      401
    );
    assert.equal(
      (
        await postHook(env, ROOM_A, HOOK_1, {
          body: new Uint8Array(MAX_HOOK_BODY_BYTES + 1),
          headers: { "X-GitHub-Delivery": "too-big" },
        })
      ).status,
      413
    );
    assert.equal(
      (
        await postHook(env, ROOM_A, HOOK_1, {
          headers: {
            "X-GitHub-Delivery": "hdr-too-big",
            "User-Agent": "u".repeat(2100),
            "X-GitHub-Event": "e".repeat(2100),
          },
        })
      ).status,
      413
    );

    for (let i = 0; i < 30; i++) {
      const res = await postHook(env, ROOM_A, HOOK_1, {
        headers: { "X-GitHub-Delivery": `h1-${i}` },
      });
      assert.equal(res.status, 200);
    }

    const hookLimited = await postHook(env, ROOM_A, HOOK_1, {
      headers: { "X-GitHub-Delivery": "h1-31" },
    });
    assert.equal(hookLimited.status, 429);
    assert.deepEqual(await hookLimited.json(), { status: "rate_limited" });
    assert.ok(Number(hookLimited.headers.get("Retry-After")) >= 1);

    // Second hook in same room can still deliver up to the 60/min room cap.
    for (let i = 0; i < 30; i++) {
      const res = await postHook(env, ROOM_A, HOOK_2, {
        headers: { "X-GitHub-Delivery": `h2-${i}` },
      });
      assert.equal(res.status, 200);
    }

    // Third hook hits the 60/min room cap.
    const roomLimited = await postHook(env, ROOM_A, HOOK_3, {
      headers: { "X-GitHub-Delivery": "h3-1" },
    });
    assert.equal(roomLimited.status, 429);
    assert.deepEqual(await roomLimited.json(), { status: "rate_limited" });
    assert.ok(Number(roomLimited.headers.get("Retry-After")) >= 1);

    // Fresh DO instance over the same storage retains the rate window.
    const restarted = new WormholeRoom(states.get(ROOM_A)! as unknown as DurableObjectState, env);
    const afterRestart = await restarted.fetch(
      new Request(`https://relay.example/v1/hooks/${ROOM_A}/${HOOK_3}`, {
        method: "POST",
        headers: { "X-GitHub-Delivery": "h3-after" },
        body: "{}",
      })
    );
    assert.equal(afterRestart.status, 429);

    // Separate room has its own independent quota.
    const otherRoomRes = await postHook(env, ROOM_B, HOOK_1, {
      headers: { "X-GitHub-Delivery": "b1-0" },
    });
    assert.equal(otherRoomRes.status, 200);

    // Window rolls over after 60 s and refundHookQuota restores one slot.
    const storage = new FakeStorage();
    const baseMs = 1_766_706_000_000;
    for (let i = 0; i < 30; i++) {
      assert.equal(await consumeHookQuota(storage, HOOK_1, baseMs), null);
    }
    assert.ok((await consumeHookQuota(storage, HOOK_1, baseMs + 1000)) !== null);
    await refundHookQuota(storage, HOOK_1, baseMs);
    assert.equal(await consumeHookQuota(storage, HOOK_1, baseMs + 1000), null);
    assert.equal(await consumeHookQuota(storage, HOOK_1, baseMs + HOOK_RATE_WINDOW_MS + 1), null);
  });

  test("handles prototype-property hook IDs without crashing", async () => {
    const { env, rooms, states } = makeEnv();
    const hostKeys = await generateHostKeyPair();
    const hostWs = await connectHost(env, states, ROOM_A, hostKeys.pubB64);
    const room = rooms.get(ROOM_A)!;

    await room.webSocketMessage(
      hostWs as unknown as WebSocket,
      JSON.stringify({
        type: "wormhole_hooks",
        hook_ids: ["toString", "__proto__", "constructor"],
        paused: false,
      })
    );

    for (const id of ["toString", "__proto__"]) {
      for (let i = 0; i < 30; i++) {
        const res = await postHook(env, ROOM_A, id, {
          headers: { "X-GitHub-Delivery": `${id}-${i}` },
        });
        assert.equal(res.status, 200);
      }
      const limited = await postHook(env, ROOM_A, id, {
        headers: { "X-GitHub-Delivery": `${id}-31` },
      });
      assert.equal(limited.status, 429);
    }

    const storage = new FakeStorage();
    const baseMs = 1_766_706_000_000;
    for (const id of ["toString", "constructor", "valueOf", "hasOwnProperty", "__proto__"]) {
      assert.equal(await consumeHookQuota(storage, id, baseMs), null);
      await refundHookQuota(storage, id, baseMs);
    }
  });

  test("queues up to 20 sealed envelopes offline for 24 h, rejects beyond 20, and flushes on reconnect", async () => {
    const { env, rooms, states } = makeEnv();
    const hostKeys = await generateHostKeyPair();
    const hostWs = await connectHost(env, states, ROOM_A, hostKeys.pubB64);
    const room = rooms.get(ROOM_A)!;

    await room.webSocketMessage(
      hostWs as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );

    // Host goes offline.
    hostWs.close();

    for (let i = 0; i < 20; i++) {
      const res = await postHook(env, ROOM_A, HOOK_1, {
        body: `{"seq":${i}}`,
        headers: { "X-GitHub-Delivery": `q-${i}` },
      });
      assert.equal(res.status, 202);
      assert.deepEqual(await res.json(), { status: "queued", delivery_id: `q-${i}` });
    }

    for (let i = 0; i < 30; i++) {
      const overflow = await postHook(env, ROOM_A, HOOK_1, {
        body: `{"seq":${20 + i}}`,
        headers: { "X-GitHub-Delivery": `q-${20 + i}` },
      });
      assert.equal(overflow.status, 429);
      assert.deepEqual(await overflow.json(), { status: "queue_full" });
      assert.ok(Number(overflow.headers.get("Retry-After")) >= 1);
    }

    // Confirm no plaintext body leaked into storage.
    const stateA = states.get(ROOM_A)!;
    const storedText = JSON.stringify(Array.from(stateA.storage.data.entries()));
    assert.equal(storedText.includes('"seq":0'), false);
    assert.equal(queueItemKeys(stateA.storage).length, 20);

    // Reconnect alone must not flush or delete queued deliveries before wormhole_hooks.
    const reconnectedWs = await connectHost(env, states, ROOM_A, hostKeys.pubB64);
    assert.equal(reconnectedWs.sent.length, 0);
    assert.equal(queueItemKeys(stateA.storage).length, 20);

    await room.webSocketMessage(
      reconnectedWs as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );
    assert.equal(reconnectedWs.sent.length, 20);
    for (let i = 0; i < 20; i++) {
      const frame = JSON.parse(reconnectedWs.sent[i]) as HookFrame;
      assert.equal(frame.delivery_id, `q-${i}`);
      const opened = await openHookBox(frame.box, hostKeys.privateKey, hostKeys.pubBytes);
      assert.equal(Buffer.from(opened.body_b64, "base64").toString("utf8"), `{"seq":${i}}`);
    }

    // Metadata and all per-item box keys are deleted after flush.
    assert.equal(stateA.storage.data.has("hook_queue_meta_v1"), false);
    assert.deepEqual(queueItemKeys(stateA.storage), []);

    // Offline queue_full rejections must not lock out deliveries after reconnect.
    const afterFlush = await postHook(env, ROOM_A, HOOK_1, {
      body: '{"after":true}',
      headers: { "X-GitHub-Delivery": "q-after-flush" },
    });
    assert.equal(afterFlush.status, 200);
  });

  test("expires queued envelopes after 24 h", async () => {
    const storage = new FakeStorage();
    const hostKeys = await generateHostKeyPair();
    const baseMs = 1_766_706_000_000;
    const box = await sealHookEnvelope(
      {
        hook_id: HOOK_1,
        delivery_id: "old-1",
        received_at: new Date(baseMs).toISOString(),
        headers: { "x-github-delivery": "old-1" },
        body_b64: Buffer.from("old").toString("base64"),
      },
      hostKeys.pubBytes
    );

    await updateHostPub(storage, hostKeys.pubB64);
    await updateHooksConfig(storage, [HOOK_1], false);

    assert.deepEqual(
      await enqueueHookEnvelope(
        storage,
        { hookId: HOOK_1, deliveryId: "old-1", box, hostPub: hostKeys.pubB64 },
        baseMs
      ),
      { ok: true }
    );

    const sent: string[] = [];
    const flushed = await flushHookQueue(
      storage,
      hostKeys.pubB64,
      new Set([HOOK_1]),
      (frame) => {
        sent.push(frame);
        return true;
      },
      baseMs + HOOK_QUEUE_TTL_MS + 1
    );
    assert.equal(flushed, 0);
    assert.equal(sent.length, 0);
    assert.equal(storage.data.has("hook_queue_meta_v1"), false);
    assert.deepEqual(queueItemKeys(storage), []);
  });

  test("host key rotation clears queued envelopes and removed hooks are pruned", async () => {
    const { env, rooms, states } = makeEnv();
    const firstKeys = await generateHostKeyPair();
    const secondKeys = await generateHostKeyPair();
    const hostWs = await connectHost(env, states, ROOM_A, firstKeys.pubB64);
    const room = rooms.get(ROOM_A)!;

    await room.webSocketMessage(
      hostWs as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1, HOOK_2], paused: false })
    );
    hostWs.close();

    const q1 = await postHook(env, ROOM_A, HOOK_1, {
      headers: { "X-GitHub-Delivery": "prune-1" },
    });
    assert.equal(q1.status, 202);
    const q2 = await postHook(env, ROOM_A, HOOK_2, {
      headers: { "X-GitHub-Delivery": "prune-2" },
    });
    assert.equal(q2.status, 202);

    // Simulate pause state while envelopes remain queued, then verify reconnect holds them.
    await updateHooksConfig(states.get(ROOM_A)!.storage, [HOOK_1, HOOK_2], true);

    const heldWs = await connectHost(env, states, ROOM_A, firstKeys.pubB64);
    assert.equal(heldWs.sent.length, 0);

    // Dropping HOOK_2 while unpausing prunes HOOK_2 and flushes only HOOK_1.
    await room.webSocketMessage(
      heldWs as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );
    assert.equal(heldWs.sent.length, 1);
    assert.equal((JSON.parse(heldWs.sent[0]) as HookFrame).delivery_id, "prune-1");
    assert.deepEqual(queueItemKeys(states.get(ROOM_A)!.storage), []);

    // Reconnecting with a different host public key clears any old queued envelopes.
    heldWs.close();
    const staleQueued = await postHook(env, ROOM_A, HOOK_1, {
      headers: { "X-GitHub-Delivery": "old-key-1" },
    });
    assert.equal(staleQueued.status, 202);
    const rotatedWs = await connectHost(env, states, ROOM_A, secondKeys.pubB64);
    assert.equal(rotatedWs.sent.length, 0);
    assert.equal(states.get(ROOM_A)!.storage.data.has("hook_queue_meta_v1"), false);
    assert.deepEqual(queueItemKeys(states.get(ROOM_A)!.storage), []);
  });

  test("handles interleaved reconnect, pause, removal, key rotation, and body arrival time", async () => {
    const { env, rooms, states } = makeEnv();
    const key1 = await generateHostKeyPair();
    const key2 = await generateHostKeyPair();
    const host1 = await connectHost(env, states, ROOM_A, key1.pubB64);
    const room = rooms.get(ROOM_A)!;

    await room.webSocketMessage(
      host1 as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );

    // Same-key reconnect during readHookBody delivers live to host2 instead of failing on host1.
    const bodyReconnect = makeControlledBody('{"live":true}');
    const reconnectReq = postHook(env, ROOM_A, HOOK_1, {
      body: bodyReconnect.stream,
      duplex: "half",
      headers: { "X-GitHub-Delivery": "interleave-reconnect" },
    });
    await bodyReconnect.started;
    const host2 = await connectHost(env, states, ROOM_A, key1.pubB64);
    await room.webSocketMessage(
      host2 as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );
    bodyReconnect.release();
    const reconnectRes = await reconnectReq;
    assert.equal(reconnectRes.status, 200);
    assert.equal(host2.sent.length, 1);
    assert.equal((JSON.parse(host2.sent[0]) as HookFrame).delivery_id, "interleave-reconnect");

    // Key rotation during readHookBody keeps newer K2 queued item and seals A to K2.
    const bodyRotate = makeControlledBody('{"from":"A"}');
    const reqA = postHook(env, ROOM_A, HOOK_1, {
      body: bodyRotate.stream,
      duplex: "half",
      headers: { "X-GitHub-Delivery": "interleave-A" },
    });
    await bodyRotate.started;
    const hostK2 = await connectHost(env, states, ROOM_A, key2.pubB64);
    hostK2.close();
    const resB = await postHook(env, ROOM_A, HOOK_1, {
      body: '{"from":"B"}',
      headers: { "X-GitHub-Delivery": "interleave-B" },
    });
    assert.equal(resB.status, 202);
    bodyRotate.release();
    const resA = await reqA;
    assert.equal(resA.status, 202);

    const k2Back = await connectHost(env, states, ROOM_A, key2.pubB64);
    await room.webSocketMessage(
      k2Back as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );
    assert.equal(k2Back.sent.length, 2);
    const seenIds = k2Back.sent.map((raw) => (JSON.parse(raw) as HookFrame).delivery_id);
    assert.deepEqual(seenIds, ["interleave-B", "interleave-A"]);
    for (const raw of k2Back.sent) {
      const frame = JSON.parse(raw) as HookFrame;
      await openHookBox(frame.box, key2.privateKey, key2.pubBytes);
    }

    // Direct stale enqueueHookEnvelope with K1 refuses and leaves K2 item untouched.
    const storage = new FakeStorage();
    await updateHostPub(storage, key2.pubB64);
    await updateHooksConfig(storage, [HOOK_1], false);
    const box2 = await sealHookEnvelope(
      {
        hook_id: HOOK_1,
        delivery_id: "keep-k2",
        received_at: new Date().toISOString(),
        headers: {},
        body_b64: Buffer.from("k2").toString("base64"),
      },
      key2.pubBytes
    );
    assert.deepEqual(
      await enqueueHookEnvelope(storage, {
        hookId: HOOK_1,
        deliveryId: "keep-k2",
        box: box2,
        hostPub: key2.pubB64,
      }),
      { ok: true }
    );
    const staleResult = await enqueueHookEnvelope(storage, {
      hookId: HOOK_1,
      deliveryId: "stale-k1",
      box: box2,
      hostPub: key1.pubB64,
    });
    assert.deepEqual(staleResult, { ok: false, status: 503, error: "host_key_changed" });
    assert.equal(queueItemKeys(storage).length, 1);

    // Pause during readHookBody returns 503 and sends nothing.
    const bodyPause = makeControlledBody('{"paused":true}');
    const pauseReq = postHook(env, ROOM_A, HOOK_1, {
      body: bodyPause.stream,
      duplex: "half",
      headers: { "X-GitHub-Delivery": "interleave-pause" },
    });
    await bodyPause.started;
    await room.webSocketMessage(
      k2Back as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: true })
    );
    bodyPause.release();
    const pauseRes = await pauseReq;
    assert.equal(pauseRes.status, 503);
    assert.deepEqual(await pauseRes.json(), { status: "rules_paused" });

    // Unpause before testing removal during readHookBody.
    await room.webSocketMessage(
      k2Back as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );

    // Removal during readHookBody returns 404 and sends nothing.
    const bodyRemove = makeControlledBody('{"removed":true}');
    const removeReq = postHook(env, ROOM_A, HOOK_1, {
      body: bodyRemove.stream,
      duplex: "half",
      headers: { "X-GitHub-Delivery": "interleave-remove" },
    });
    await bodyRemove.started;
    await room.webSocketMessage(
      k2Back as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [], paused: false })
    );
    bodyRemove.release();
    const removeRes = await removeReq;
    assert.equal(removeRes.status, 404);
    assert.deepEqual(await removeRes.json(), { status: "hook_not_found" });

    // received_at and queue TTL use the body-completion time, not header arrival.
    await room.webSocketMessage(
      k2Back as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );
    k2Back.close();
    const origDateNow = Date.now;
    const baseMs = 1_766_706_000_000;
    const finishMs = baseMs + 55_000;
    let k2Final!: FakeWebSocket;
    try {
      Date.now = () => baseMs;
      const bodyTime = makeControlledBody('{"timed":true}');
      const timeReq = postHook(env, ROOM_A, HOOK_1, {
        body: bodyTime.stream,
        duplex: "half",
        headers: {
          "X-Hypergravity-Delivery": "timed-1",
          "X-Hypergravity-Timestamp": String(Math.floor(baseMs / 1000)),
        },
      });
      await bodyTime.started;
      Date.now = () => finishMs;
      bodyTime.release();
      const timeRes = await timeReq;
      assert.equal(timeRes.status, 202);
      const meta = (await states.get(ROOM_A)!.storage.get<Array<{ received_at_ms: number; expires_at_ms: number }>>(
        "hook_queue_meta_v1"
      ))!;
      assert.equal(meta[0].received_at_ms, finishMs);
      assert.equal(meta[0].expires_at_ms, finishMs + HOOK_QUEUE_TTL_MS);
      // Keep the mocked clock active so flushHookQueue does not expire the 2025 item against real time.
      k2Final = await connectHost(env, states, ROOM_A, key2.pubB64);
      await room.webSocketMessage(
        k2Final as unknown as WebSocket,
        JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
      );
    } finally {
      Date.now = origDateNow;
    }
    assert.equal(k2Final.sent.length, 1);
    const openedTimed = await openHookBox(
      (JSON.parse(k2Final.sent[0]) as HookFrame).box,
      key2.privateKey,
      key2.pubBytes
    );
    assert.equal(openedTimed.received_at, new Date(finishMs).toISOString());
  });

  test("superseded host cannot overwrite hooks and send failure falls back to queue", async () => {
    const { env, rooms, states } = makeEnv();
    const hostKeys = await generateHostKeyPair();
    const firstHost = await connectHost(env, states, ROOM_A, hostKeys.pubB64);
    const room = rooms.get(ROOM_A)!;

    await room.webSocketMessage(
      firstHost as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );

    // Replace host; old host attempting to pause hooks is ignored.
    const secondHost = await connectHost(env, states, ROOM_A, hostKeys.pubB64);
    await room.webSocketMessage(
      firstHost as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [], paused: true })
    );

    // If send fails on active host, envelope is queued instead of dropped.
    secondHost.failOnSend = true;
    const res = await postHook(env, ROOM_A, HOOK_1, {
      body: '{"saved":true}',
      headers: { "X-GitHub-Delivery": "fallback-1" },
    });
    assert.equal(res.status, 202);
    assert.deepEqual(await res.json(), { status: "queued", delivery_id: "fallback-1" });

    const thirdHost = await connectHost(env, states, ROOM_A, hostKeys.pubB64);
    assert.equal(thirdHost.sent.length, 0);
    await room.webSocketMessage(
      thirdHost as unknown as WebSocket,
      JSON.stringify({ type: "wormhole_hooks", hook_ids: [HOOK_1], paused: false })
    );
    assert.equal(thirdHost.sent.length, 1);
    const frame = JSON.parse(thirdHost.sent[0]) as HookFrame;
    assert.equal(frame.delivery_id, "fallback-1");
  });
});
