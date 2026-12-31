import assert from "node:assert/strict";
import test, { after, before, describe } from "node:test";
import vm from "node:vm";

import {
  DEFAULT_GUEST_TTL_SECONDS,
  GUEST_AUTH_TIMEOUT_MS,
  GUEST_MSG_RATE_LIMIT_PER_MIN,
  MAX_GUEST_AUTH_FRAME_BYTES,
  MAX_GUEST_FRAME_BYTES,
  MAX_GUEST_PROOFS_PER_ROOM,
  MAX_GUEST_TTL_SECONDS,
  MAX_GUESTS_PER_ROOM,
  MAX_PENDING_GUESTS_PER_ROOM,
  readGuestRegisterRequest,
  utf8ByteLength,
} from "./guest.ts";
import worker, { WormholeRoom } from "./index.ts";
import type { Env } from "./index.ts";

const ROOM_A = "room_alpha_0123456789abcdef";
const HOST_AUTH = "host_proof_0123456789abcdef0123456789abcdef";
const WRONG_AUTH = "wrong_proof_0123456789abcdef0123456789abcdef";
const CLIENT_AUTH = "client_proof_0123456789abcdef0123456789abcdef";
const GUEST_PROOF_1 = "guest_proof_1_0123456789abcdef0123456789abcdef";
const GUEST_PROOF_2 = "guest_proof_2_0123456789abcdef0123456789abcdef";
const SAMPLE_PUB = "A".repeat(43);
const SAMPLE_PSK = "B".repeat(43);

class FakeWebSocket {
  static OPEN = 1;
  readyState = 1;
  sent: string[] = [];
  closeCode: number | null = null;
  closeReason: string | null = null;
  private attachment: unknown = null;

  serializeAttachment(value: unknown): void {
    this.attachment = value;
  }

  deserializeAttachment(): unknown {
    return this.attachment;
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(code?: number, reason?: string): void {
    this.readyState = 3;
    this.closeCode = code ?? null;
    this.closeReason = reason ?? null;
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

class FakeStorage {
  private readonly data = new Map<string, unknown>();
  lastAlarmMs: number | null = null;

  async get<T>(key: string): Promise<T | undefined> {
    return this.data.get(key) as T | undefined;
  }

  async put(key: string, value: unknown): Promise<void> {
    this.data.set(key, value);
  }

  async setAlarm(ms: number): Promise<void> {
    this.lastAlarmMs = ms;
  }

  async deleteAll(): Promise<void> {
    this.data.clear();
  }
}

class FakeDurableObjectState {
  readonly storage = new FakeStorage();
  readonly sockets: Array<{ ws: FakeWebSocket; tags: string[] }> = [];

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

interface TestHarness {
  env: Env;
  rooms: Map<string, WormholeRoom>;
  states: Map<string, FakeDurableObjectState>;
  lastAccepted(roomId: string, tag: string): FakeWebSocket;
}

function makeHarness(): TestHarness {
  const rooms = new Map<string, WormholeRoom>();
  const states = new Map<string, FakeDurableObjectState>();
  let env!: Env;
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
        room = new WormholeRoom(state as unknown as DurableObjectState, env);
        rooms.set(name, room);
      }
      return {
        fetch(request: Request) {
          return room!.fetch(request);
        },
      } as unknown as DurableObjectStub;
    },
  } as unknown as DurableObjectNamespace;

  env = { RELAY_MODE: "public", WORMHOLE_ROOM: namespace };

  return {
    env,
    rooms,
    states,
    lastAccepted(roomId: string, tag: string): FakeWebSocket {
      const state = states.get(roomId);
      assert.ok(state);
      const matches = state.getWebSockets(tag);
      assert.ok(matches.length > 0, `expected socket with tag ${tag}`);
      return matches[matches.length - 1];
    },
  };
}

async function sha256Hex(input: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(input));
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

async function sha256Base64(input: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(input));
  const bytes = new Uint8Array(digest);
  let binary = "";
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

async function bindHost(harness: TestHarness, roomId: string = ROOM_A): Promise<FakeWebSocket> {
  const res = await worker.fetch(
    new Request(`https://relay.example/v1/wormhole/${roomId}`, {
      headers: {
        Upgrade: "websocket",
        "X-Wormhole-Role": "host",
        "X-Wormhole-Host-Auth": HOST_AUTH,
        "X-Wormhole-Client-Auth": CLIENT_AUTH,
      },
    }),
    harness.env
  );
  assert.equal(res.status, 101);
  return harness.lastAccepted(roomId, "role:host");
}

async function connectClient(
  harness: TestHarness,
  roomId: string = ROOM_A,
  auth: string = CLIENT_AUTH
): Promise<{ status: number; ws?: FakeWebSocket }> {
  const res = await worker.fetch(
    new Request(`https://relay.example/v1/wormhole/${roomId}`, {
      headers: {
        Upgrade: "websocket",
        "X-Wormhole-Role": "client",
        "X-Wormhole-Auth": auth,
      },
    }),
    harness.env
  );
  if (res.status !== 101) {
    return { status: res.status };
  }
  return { status: 101, ws: harness.lastAccepted(roomId, "role:client") };
}

async function connectGuest(
  harness: TestHarness,
  roomId: string = ROOM_A,
  urlSuffix: string = "?role=guest",
  extraHeaders: Record<string, string> = {}
): Promise<{ status: number; ws?: FakeWebSocket; body?: string }> {
  const res = await worker.fetch(
    new Request(`https://relay.example/v1/wormhole/${roomId}${urlSuffix}`, {
      headers: {
        Upgrade: "websocket",
        ...extraHeaders,
      },
    }),
    harness.env
  );
  if (res.status !== 101) {
    return { status: res.status, body: await res.text() };
  }
  return { status: 101, ws: harness.lastAccepted(roomId, "role:guest") };
}

function registerGuestProof(
  harness: TestHarness,
  roomId: string,
  body: unknown,
  hostAuth: string | null = HOST_AUTH
): Promise<Response> {
  const headers: Record<string, string> = { "content-type": "application/json" };
  if (hostAuth !== null) {
    headers["X-Wormhole-Host-Auth"] = hostAuth;
  }
  return worker.fetch(
    new Request(`https://relay.example/v1/guests/${roomId}`, {
      method: "POST",
      headers,
      body: typeof body === "string" ? body : JSON.stringify(body),
    }),
    harness.env
  );
}

function revokeGuestProof(
  harness: TestHarness,
  roomId: string,
  proofHash: string,
  hostAuth: string | null = HOST_AUTH
): Promise<Response> {
  const headers: Record<string, string> = {};
  if (hostAuth !== null) {
    headers["X-Wormhole-Host-Auth"] = hostAuth;
  }
  return worker.fetch(
    new Request(`https://relay.example/v1/guests/${roomId}/${proofHash}`, {
      method: "DELETE",
      headers,
    }),
    harness.env
  );
}

function openSockets(harness: TestHarness, roomId: string, tag: string): FakeWebSocket[] {
  const state = harness.states.get(roomId);
  if (!state) return [];
  return state.getWebSockets(tag).filter((sock) => sock.readyState === FakeWebSocket.OPEN);
}

describe("relay guest pool, auth, and viewer", () => {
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

  test("allows 16 clients and evicts only the oldest client on the 17th", async () => {
    const harness = makeHarness();
    await bindHost(harness);

    const clients: FakeWebSocket[] = [];
    for (let i = 0; i < 16; i++) {
      const conn = await connectClient(harness);
      assert.equal(conn.status, 101, `client ${i + 1}`);
      clients.push(conn.ws!);
    }
    assert.equal(openSockets(harness, ROOM_A, "role:client").length, 16);

    const seventeenth = await connectClient(harness);
    assert.equal(seventeenth.status, 101);
    assert.equal(clients[0].readyState, 3);
    assert.equal(clients[0].closeCode, 1012);
    assert.equal(openSockets(harness, ROOM_A, "role:client").length, 16);
    for (let i = 1; i < 16; i++) {
      assert.equal(clients[i].readyState, FakeWebSocket.OPEN);
    }
  });

  test("guest pool holds 8 guests separately and never evicts or is evicted by clients", async () => {
    const harness = makeHarness();
    await bindHost(harness);
    const room = harness.rooms.get(ROOM_A)!;

    const hash = await sha256Hex(GUEST_PROOF_1);
    const reg = await registerGuestProof(harness, ROOM_A, { proof_hash: hash });
    assert.equal(reg.status, 200);

    const clients: FakeWebSocket[] = [];
    for (let i = 0; i < 16; i++) {
      const conn = await connectClient(harness);
      assert.equal(conn.status, 101);
      clients.push(conn.ws!);
    }

    const guests: FakeWebSocket[] = [];
    for (let i = 0; i < MAX_GUESTS_PER_ROOM; i++) {
      const conn = await connectGuest(harness);
      assert.equal(conn.status, 101, `guest ${i + 1}`);
      await room.webSocketMessage(
        conn.ws! as unknown as WebSocket,
        JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
      );
      assert.equal(conn.ws!.readyState, FakeWebSocket.OPEN);
      guests.push(conn.ws!);
    }

    assert.equal(openSockets(harness, ROOM_A, "role:client").length, 16);
    assert.equal(openSockets(harness, ROOM_A, "role:guest").length, 8);

    const ninth = await connectGuest(harness);
    assert.equal(ninth.status, 429);
    assert.equal(openSockets(harness, ROOM_A, "role:client").length, 16);
    assert.equal(openSockets(harness, ROOM_A, "role:guest").length, 8);

    // Connecting a 17th client evicts only client 0, never any guest socket.
    const seventeenth = await connectClient(harness);
    assert.equal(seventeenth.status, 101);
    assert.equal(clients[0].readyState, 3);
    assert.equal(openSockets(harness, ROOM_A, "role:client").length, 16);
    assert.equal(openSockets(harness, ROOM_A, "role:guest").length, 8);
    for (const guest of guests) {
      assert.equal(guest.readyState, FakeWebSocket.OPEN);
    }
  });

  test("host registration and revocation endpoints enforce auth, validation, and room binding", async () => {
    const harness = makeHarness();
    const hash = await sha256Hex(GUEST_PROOF_1);

    const wrongMethodReg = await worker.fetch(
      new Request(`https://relay.example/v1/guests/${ROOM_A}`, { method: "GET" }),
      harness.env
    );
    assert.equal(wrongMethodReg.status, 405);
    assert.equal(wrongMethodReg.headers.get("Allow"), "POST");

    const wrongMethodRev = await worker.fetch(
      new Request(`https://relay.example/v1/guests/${ROOM_A}/${hash}`, { method: "POST" }),
      harness.env
    );
    assert.equal(wrongMethodRev.status, 405);
    assert.equal(wrongMethodRev.headers.get("Allow"), "DELETE");

    assert.equal((await registerGuestProof(harness, ROOM_A, { proof_hash: hash }, null)).status, 401);
    const unbound = await registerGuestProof(harness, ROOM_A, { proof_hash: hash });
    assert.equal(unbound.status, 404);
    assert.deepEqual(await unbound.json(), { status: "room_not_ready" });

    // Direct call to WormholeRoom without worker.fetch still enforces host auth.
    const directRoom = new WormholeRoom(
      new FakeDurableObjectState() as unknown as DurableObjectState,
      harness.env
    );
    const directNoAuth = await directRoom.fetch(
      new Request(`https://relay.example/v1/guests/${ROOM_A}`, {
        method: "POST",
        body: JSON.stringify({ proof_hash: hash }),
      })
    );
    assert.equal(directNoAuth.status, 401);

    await bindHost(harness);

    assert.equal(
      (await registerGuestProof(harness, ROOM_A, { proof_hash: hash }, WRONG_AUTH)).status,
      403
    );
    assert.equal(
      (await registerGuestProof(harness, ROOM_A, { proof_hash: hash }, CLIENT_AUTH)).status,
      403
    );
    assert.equal(
      (await revokeGuestProof(harness, ROOM_A, hash, CLIENT_AUTH)).status,
      403
    );

    const nowSec = Math.floor(Date.now() / 1000);
    const rejected: Array<{ label: string; body: unknown; expected: string }> = [
      { label: "raw guest_proof key", body: { proof_hash: hash, guest_proof: GUEST_PROOF_1 }, expected: "invalid_request" },
      { label: "invalid hash", body: { proof_hash: GUEST_PROOF_1 }, expected: "invalid_proof_hash" },
      { label: "past expiry", body: { proof_hash: hash, expires_at: nowSec - 1 }, expected: "invalid_expiry" },
      { label: "too far expiry", body: { proof_hash: hash, expires_at: nowSec + MAX_GUEST_TTL_SECONDS + 10 }, expected: "invalid_expiry" },
      { label: "float expiry", body: { proof_hash: hash, expires_at: nowSec + 100.5 }, expected: "invalid_expiry" },
      { label: "bad json", body: "{nope", expected: "invalid_json" },
    ];
    for (const item of rejected) {
      const res = await registerGuestProof(harness, ROOM_A, item.body);
      assert.equal(res.status, 400, item.label);
      assert.deepEqual(await res.json(), { status: item.expected }, item.label);
    }

    const badRevoke = await revokeGuestProof(harness, ROOM_A, "not-a-sha256-hash");
    assert.equal(badRevoke.status, 400);
    assert.deepEqual(await badRevoke.json(), { status: "invalid_proof_hash" });

    const beforeReg = Math.floor(Date.now() / 1000);
    const okRes = await registerGuestProof(harness, ROOM_A, {
      proof_hash: hash.toUpperCase(),
    });
    assert.equal(okRes.status, 200);
    const okBody = (await okRes.json()) as {
      status: string;
      proof_hash: string;
      expires_at: number;
    };
    assert.equal(okBody.status, "registered");
    assert.equal(okBody.proof_hash, hash);
    assert.ok(okBody.expires_at >= beforeReg + DEFAULT_GUEST_TTL_SECONDS);

    // Proof cap rejects the 65th distinct proof hash.
    for (let i = 1; i < MAX_GUEST_PROOFS_PER_ROOM; i++) {
      const extraHash = await sha256Hex(`extra_guest_proof_${i}_${"0".repeat(24)}`);
      const res = await registerGuestProof(harness, ROOM_A, { proof_hash: extraHash });
      assert.equal(res.status, 200, `proof ${i + 1}`);
    }
    const overflowHash = await sha256Hex(`overflow_guest_proof_${"0".repeat(24)}`);
    const overflow = await registerGuestProof(harness, ROOM_A, { proof_hash: overflowHash });
    assert.equal(overflow.status, 429);
    assert.deepEqual(await overflow.json(), { status: "too_many_guests" });
  });

  test("readGuestRegisterRequest aborts oversized streams early", async () => {
    let pulled = 0;
    let canceled = false;
    const chunk = new Uint8Array(1024).fill(65);
    const stream = new ReadableStream<Uint8Array>({
      pull(controller) {
        pulled += 1;
        if (pulled > 32) {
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
      headers: new Headers({ "content-type": "application/json" }),
      body: stream,
    } as unknown as Request;
    const result = await readGuestRegisterRequest(fakeReq);
    assert.deepEqual(result, { ok: false, status: 413, error: "payload_too_large" });
    assert.equal(canceled, true);
    assert.ok(pulled <= 6, `expected early abort, pulled ${pulled} chunks`);
  });

  test("enforces first-frame guest_proof auth with no URL query secret or header auth", async () => {
    const harness = makeHarness();
    const guestOffline = await connectGuest(harness);
    assert.equal(guestOffline.status, 503);

    const host = await bindHost(harness);
    const room = harness.rooms.get(ROOM_A)!;
    const hash1 = await sha256Hex(GUEST_PROOF_1);
    assert.equal((await registerGuestProof(harness, ROOM_A, { proof_hash: hash1 })).status, 200);

    // Reject query secrets, duplicate roles, and HTTP auth headers.
    assert.equal((await connectGuest(harness, ROOM_A, `?role=guest&guest_proof=${GUEST_PROOF_1}`)).status, 400);
    assert.equal((await connectGuest(harness, ROOM_A, "?role=guest&token=abc")).status, 400);
    assert.equal((await connectGuest(harness, ROOM_A, "?role=guest&role=client")).status, 400);
    assert.equal((await connectGuest(harness, ROOM_A, "?role=guest", { "X-Wormhole-Auth": GUEST_PROOF_1 })).status, 400);
    assert.equal((await connectGuest(harness, ROOM_A, "?role=guest", { "X-Wormhole-Host-Auth": HOST_AUTH })).status, 400);

    // Guest proof cannot authenticate as role:client.
    assert.equal((await connectClient(harness, ROOM_A, GUEST_PROOF_1)).status, 403);

    // Direct DO call also refuses URL query secrets.
    const directRes = await room.fetch(
      new Request(`https://relay.example/v1/wormhole/${ROOM_A}?role=guest&proof=secret`, {
        headers: { Upgrade: "websocket" },
      })
    );
    assert.equal(directRes.status, 400);

    // Invalid first frames close before notifying the host.
    const badFrames: Array<{ msg: string | ArrayBuffer; expectedCode: number }> = [
      { msg: new ArrayBuffer(8), expectedCode: 1003 },
      { msg: "x".repeat(MAX_GUEST_AUTH_FRAME_BYTES + 1), expectedCode: 1009 },
      { msg: "{not json", expectedCode: 4401 },
      { msg: JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1, extra: true }), expectedCode: 4401 },
      { msg: JSON.stringify({ type: "guest_auth", guest_proof: hash1 }), expectedCode: 4401 },
      { msg: JSON.stringify({ type: "guest_auth", guest_proof: CLIENT_AUTH }), expectedCode: 4401 },
      { msg: JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_2 }), expectedCode: 4401 },
      { msg: '{"type":"wormhole_ping"}', expectedCode: 4401 },
    ];
    for (const item of badFrames) {
      const conn = await connectGuest(harness);
      assert.equal(conn.status, 101);
      await room.webSocketMessage(conn.ws! as unknown as WebSocket, item.msg);
      assert.equal(conn.ws!.closeCode, item.expectedCode);
      assert.equal(host.sent.length, 0);
    }

    // Valid first-frame auth announces presence and enables bidirectional unicast routing.
    const authed = await connectGuest(harness);
    assert.equal(authed.status, 101);
    const guestWs = authed.ws!;
    assert.equal(host.sent.length, 0);

    await room.webSocketMessage(
      guestWs as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
    );
    assert.equal(guestWs.readyState, FakeWebSocket.OPEN);
    assert.equal(guestWs.sent.length, 2);
    const authAck = JSON.parse(guestWs.sent[0]) as { type: string; status: string; peer_id: string; host_online: boolean };
    assert.equal(authAck.type, "wormhole_auth");
    assert.equal(authAck.status, "ok");
    assert.equal(authAck.host_online, true);
    assert.deepEqual(JSON.parse(guestWs.sent[1]), { type: "wormhole_peer", role: "host", online: true });
    assert.deepEqual(JSON.parse(host.sent[0]), {
      type: "wormhole_peer",
      role: "guest",
      online: true,
      peer_id: authAck.peer_id,
    });

    // Guest -> Host wraps frame with role: "guest".
    await room.webSocketMessage(guestWs as unknown as WebSocket, "opaque_from_guest");
    assert.deepEqual(JSON.parse(host.sent[1]), {
      type: "wormhole_frame",
      role: "guest",
      peer_id: authAck.peer_id,
      envelope: "opaque_from_guest",
    });

    // Host -> Guest delivers envelope back to the authenticated guest only.
    await room.webSocketMessage(
      host as unknown as WebSocket,
      JSON.stringify({
        type: "wormhole_frame",
        peer_id: authAck.peer_id,
        envelope: "opaque_from_host",
      })
    );
    assert.equal(guestWs.sent[2], "opaque_from_host");

    // Replayed guest_auth (plain or Unicode-escaped) closes without forwarding guest_proof to host.
    const hostCountBeforeReplay = host.sent.length;
    await room.webSocketMessage(
      guestWs as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
    );
    assert.equal(guestWs.closeCode, 1008);
    assert.equal(host.sent.length, hostCountBeforeReplay);

    const escapedGuest = (await connectGuest(harness)).ws!;
    await room.webSocketMessage(
      escapedGuest as unknown as WebSocket,
      `{"type":"\\u0067uest_auth","guest_proof":"${GUEST_PROOF_1}"}`
    );
    assert.equal(escapedGuest.readyState, FakeWebSocket.OPEN);
    const hostCountBeforeEscaped = host.sent.length;
    await room.webSocketMessage(
      escapedGuest as unknown as WebSocket,
      `{"\\u0074ype":"\\u0067uest_auth","guest_proof":"${GUEST_PROOF_1}"}`
    );
    assert.equal(escapedGuest.closeCode, 1008);
    assert.equal(host.sent.length, hostCountBeforeEscaped);
  });

  test("concurrent pipelined guest_auth frames authenticate once and close the second with 1008", async () => {
    const harness = makeHarness();
    const host = await bindHost(harness);
    const room = harness.rooms.get(ROOM_A)!;

    const hash = await sha256Hex(GUEST_PROOF_1);
    assert.equal((await registerGuestProof(harness, ROOM_A, { proof_hash: hash })).status, 200);

    // Fill 7 authenticated slots so Guest 8 hits the exact pool boundary on a race.
    for (let i = 0; i < MAX_GUESTS_PER_ROOM - 1; i++) {
      const ws = (await connectGuest(harness)).ws!;
      await room.webSocketMessage(
        ws as unknown as WebSocket,
        JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
      );
      assert.equal(ws.readyState, FakeWebSocket.OPEN);
    }

    const hostSentBefore = host.sent.length;
    const eighth = (await connectGuest(harness)).ws!;
    await Promise.all([
      room.webSocketMessage(
        eighth as unknown as WebSocket,
        JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
      ),
      room.webSocketMessage(
        eighth as unknown as WebSocket,
        JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
      ),
    ]);

    const authAcks = eighth.sent.filter((frame) => frame.includes('"wormhole_auth"'));
    const poolFulls = eighth.sent.filter((frame) => frame.includes('"pool_full"'));
    const hostOnlineEvents = host.sent
      .slice(hostSentBefore)
      .filter((frame) => frame.includes('"role":"guest"') && frame.includes('"online":true'));
    assert.equal(authAcks.length, 1);
    assert.equal(poolFulls.length, 0);
    assert.equal(hostOnlineEvents.length, 1);
    assert.equal(eighth.closeCode, 1008);

    // Also verify a concurrent invalid-proof second frame closes with 1008, not 4401.
    const ninth = (await connectGuest(harness)).ws!;
    await Promise.all([
      room.webSocketMessage(
        ninth as unknown as WebSocket,
        JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
      ),
      room.webSocketMessage(
        ninth as unknown as WebSocket,
        JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_2 })
      ),
    ]);
    assert.equal(
      ninth.sent.filter((frame) => frame.includes('"wormhole_auth"')).length,
      1
    );
    assert.equal(
      ninth.sent.filter((frame) => frame.includes('"unauthorized"')).length,
      0
    );
    assert.equal(ninth.closeCode, 1008);
  });

  test("revocation drops only matching guest sockets and persists across host reconnect and DO restart", async () => {
    const harness = makeHarness();
    let host = await bindHost(harness);
    const client = (await connectClient(harness)).ws!;
    const room = harness.rooms.get(ROOM_A)!;
    const state = harness.states.get(ROOM_A)!;

    const hash1 = await sha256Hex(GUEST_PROOF_1);
    const hash2 = await sha256Hex(GUEST_PROOF_2);
    assert.equal((await registerGuestProof(harness, ROOM_A, { proof_hash: hash1 })).status, 200);
    assert.equal((await registerGuestProof(harness, ROOM_A, { proof_hash: hash2 })).status, 200);

    const g1 = (await connectGuest(harness)).ws!;
    const g2 = (await connectGuest(harness)).ws!;
    await room.webSocketMessage(
      g1 as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
    );
    await room.webSocketMessage(
      g2 as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_2 })
    );

    // Revoking proof 1 closes g1 immediately while g2 and client stay open.
    const revokeRes = await revokeGuestProof(harness, ROOM_A, hash1);
    assert.equal(revokeRes.status, 200);
    assert.deepEqual(await revokeRes.json(), {
      status: "revoked",
      proof_hash: hash1,
      revoked: true,
      disconnected: 1,
    });
    assert.equal(g1.closeCode, 4401);
    assert.equal(g2.readyState, FakeWebSocket.OPEN);
    assert.equal(client.readyState, FakeWebSocket.OPEN);

    // Repeat revoke is idempotent.
    const repeatRevoke = await revokeGuestProof(harness, ROOM_A, hash1);
    assert.equal(repeatRevoke.status, 200);
    assert.deepEqual(await repeatRevoke.json(), {
      status: "revoked",
      proof_hash: hash1,
      revoked: false,
      disconnected: 0,
    });

    // Host reconnect closes live sockets with 1012 but keeps registered proof 2 valid.
    host = await bindHost(harness);
    assert.equal(g2.closeCode, 1012);
    assert.equal(client.closeCode, 1012);

    // Fresh WormholeRoom instance over the same storage keeps proof 2 valid and proof 1 revoked.
    const restarted = new WormholeRoom(state as unknown as DurableObjectState, harness.env);
    const revCheck = await restarted.fetch(
      new Request(`https://relay.example/v1/wormhole/${ROOM_A}?role=guest`, {
        headers: { Upgrade: "websocket" },
      })
    );
    assert.equal(revCheck.status, 101);
    const afterRestart1 = harness.lastAccepted(ROOM_A, "role:guest");
    await restarted.webSocketMessage(
      afterRestart1 as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
    );
    assert.equal(afterRestart1.closeCode, 4401);

    const okCheck = await restarted.fetch(
      new Request(`https://relay.example/v1/wormhole/${ROOM_A}?role=guest`, {
        headers: { Upgrade: "websocket" },
      })
    );
    assert.equal(okCheck.status, 101);
    const afterRestart2 = harness.lastAccepted(ROOM_A, "role:guest");
    await restarted.webSocketMessage(
      afterRestart2 as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_2 })
    );
    assert.equal(afterRestart2.readyState, FakeWebSocket.OPEN);
    assert.ok(host.sent.some((frame) => frame.includes('"role":"guest"')));
  });

  test("guest rate limit, frame cap, auth timeout sweep, and room expiry never disturb clients", async () => {
    const harness = makeHarness();
    const host = await bindHost(harness);
    const room = harness.rooms.get(ROOM_A)!;
    const client = (await connectClient(harness)).ws!;

    const hash = await sha256Hex(GUEST_PROOF_1);
    assert.equal((await registerGuestProof(harness, ROOM_A, { proof_hash: hash })).status, 200);

    // Pending socket older than GUEST_AUTH_TIMEOUT_MS is swept on next guest connect.
    const stale = (await connectGuest(harness)).ws!;
    const staleMeta = stale.deserializeAttachment() as { connectedAt: number };
    staleMeta.connectedAt = Date.now() - GUEST_AUTH_TIMEOUT_MS - 1000;
    stale.serializeAttachment(staleMeta);

    const fresh = (await connectGuest(harness)).ws!;
    assert.equal(stale.closeCode, 4401);
    assert.equal(fresh.readyState, FakeWebSocket.OPEN);

    // Unauthenticated guest does not receive host-offline broadcasts.
    host.close(1006, "Host disconnected");
    await room.webSocketClose(host as unknown as WebSocket);
    assert.equal(fresh.sent.length, 0);
    assert.ok(client.sent.some((frame) => frame.includes('"online":false')));

    await room.webSocketMessage(
      fresh as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
    );
    assert.equal(fresh.readyState, FakeWebSocket.OPEN);

    // Oversized post-auth guest frames (raw and wrapped past 90_000) close guest only without charging quota.
    assert.equal(MAX_GUEST_FRAME_BYTES, 90_000);
    const wrappedTooLarge = "a".repeat(MAX_GUEST_FRAME_BYTES - 50);
    await room.webSocketMessage(fresh as unknown as WebSocket, wrappedTooLarge);
    assert.equal(fresh.closeCode, 1009);
    assert.equal(client.readyState, FakeWebSocket.OPEN);

    const exactRawLimit = (await connectGuest(harness)).ws!;
    await room.webSocketMessage(
      exactRawLimit as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
    );
    await room.webSocketMessage(
      exactRawLimit as unknown as WebSocket,
      "z".repeat(MAX_GUEST_FRAME_BYTES)
    );
    assert.equal(exactRawLimit.closeCode, 1009);
    assert.equal(client.readyState, FakeWebSocket.OPEN);

    // None of the oversized rejected frames spent quota, so all 120 valid frames still pass.
    const flooder = (await connectGuest(harness)).ws!;
    await room.webSocketMessage(
      flooder as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
    );
    for (let i = 0; i < GUEST_MSG_RATE_LIMIT_PER_MIN; i++) {
      await room.webSocketMessage(flooder as unknown as WebSocket, `msg_${i}`);
      assert.equal(flooder.readyState, FakeWebSocket.OPEN, `guest frame ${i + 1}`);
    }
    await room.webSocketMessage(flooder as unknown as WebSocket, "msg_over_limit");
    assert.equal(flooder.closeCode, 1008);
    assert.ok(flooder.sent.some((frame) => frame.includes('"rate_limited"')));
    assert.equal(client.readyState, FakeWebSocket.OPEN);

    // Rate limit persists across Durable Object restart and host reconnect.
    const state = harness.states.get(ROOM_A)!;
    const restartedRoom = new WormholeRoom(state as unknown as DurableObjectState, harness.env);
    const afterRestartRes = await restartedRoom.fetch(
      new Request(`https://relay.example/v1/wormhole/${ROOM_A}?role=guest`, {
        headers: { Upgrade: "websocket" },
      })
    );
    assert.equal(afterRestartRes.status, 101);
    const afterRestart = harness.lastAccepted(ROOM_A, "role:guest");
    await restartedRoom.webSocketMessage(
      afterRestart as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
    );
    await restartedRoom.webSocketMessage(afterRestart as unknown as WebSocket, "still_limited");
    assert.equal(afterRestart.closeCode, 1008);
    assert.ok(afterRestart.sent.some((frame) => frame.includes('"rate_limited"')));

    await bindHost(harness);
    const clientAfterReconnect = (await connectClient(harness)).ws!;
    const afterHostReconnect = (await connectGuest(harness)).ws!;
    await room.webSocketMessage(
      afterHostReconnect as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
    );
    await room.webSocketMessage(afterHostReconnect as unknown as WebSocket, "still_limited_2");
    assert.equal(afterHostReconnect.closeCode, 1008);
    assert.ok(afterHostReconnect.sent.some((frame) => frame.includes('"rate_limited"')));

    // Alarm closes remaining guest and clears room storage once room expiry has elapsed and no host is open.
    const activeHost = harness.lastAccepted(ROOM_A, "role:host");
    activeHost.close(1006, "Host disconnected");
    const survivor = (await connectGuest(harness)).ws!;
    const storedRoom = await state.storage.get<Record<string, unknown>>("room_state_v2");
    assert.ok(storedRoom);
    await state.storage.put("room_state_v2", {
      ...storedRoom,
      roomExpiresAtMs: Date.now() - 1000,
    });
    const expiringRoom = new WormholeRoom(state as unknown as DurableObjectState, harness.env);
    await expiringRoom.alarm();
    assert.equal(survivor.closeCode, 1001);
    assert.equal(clientAfterReconnect.closeCode, 1001);
    assert.equal(await state.storage.get("guest_proofs_v1"), undefined);
    assert.equal(await state.storage.get("guest_rate_v1"), undefined);
  });

  test("unauthenticated guest schedules a short auth sweep alarm without expiring the room early", async () => {
    const harness = makeHarness();
    const host = await bindHost(harness);
    const room = harness.rooms.get(ROOM_A)!;
    const state = harness.states.get(ROOM_A)!;
    const client = (await connectClient(harness)).ws!;

    const beforeConnect = Date.now();
    const silentSockets: FakeWebSocket[] = [];
    for (let i = 0; i < MAX_GUESTS_PER_ROOM; i++) {
      const ws = (await connectGuest(harness)).ws!;
      silentSockets.push(ws);
    }
    assert.ok(state.storage.lastAlarmMs !== null);
    assert.ok(state.storage.lastAlarmMs <= beforeConnect + GUEST_AUTH_TIMEOUT_MS + 1000);

    // Host goes offline before room expiry; alarm sweeps all 8 silent guests without expiring the room.
    host.close(1006, "Host offline");
    for (const ws of silentSockets) {
      const meta = ws.deserializeAttachment() as { connectedAt: number };
      meta.connectedAt = Date.now() - GUEST_AUTH_TIMEOUT_MS - 1;
      ws.serializeAttachment(meta);
    }
    await room.alarm();
    for (const ws of silentSockets) {
      assert.equal(ws.closeCode, 4401);
    }
    assert.equal(client.readyState, FakeWebSocket.OPEN);
    assert.ok(await state.storage.get("room_state_v2"));
    assert.ok(
      state.storage.lastAlarmMs !== null && state.storage.lastAlarmMs > Date.now() + 86400_000
    );

    // Pool is immediately usable again after the alarm sweep.
    const nextGuest = await connectGuest(harness);
    assert.equal(nextGuest.status, 101);
  });

  test("expired guest proof is rejected on connect, closes live sockets, and prunes rate-limit state", async () => {
    const harness = makeHarness();
    const host = await bindHost(harness);
    const room = harness.rooms.get(ROOM_A)!;
    const state = harness.states.get(ROOM_A)!;

    const hash = await sha256Hex(GUEST_PROOF_1);
    const soonSec = Math.floor(Date.now() / 1000) + 60;
    assert.equal(
      (await registerGuestProof(harness, ROOM_A, { proof_hash: hash, expires_at: soonSec })).status,
      200
    );

    const guest = (await connectGuest(harness)).ws!;
    await room.webSocketMessage(
      guest as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
    );
    assert.equal(guest.readyState, FakeWebSocket.OPEN);
    await room.webSocketMessage(guest as unknown as WebSocket, "before_expiry");
    assert.ok((await state.storage.get<Record<string, number[]>>("guest_rate_v1"))?.[hash]?.length);

    // Expire stored proof via a fresh DO instance so cache reloads from storage.
    await state.storage.put("guest_proofs_v1", { [hash]: Date.now() - 1000 });
    const restarted = new WormholeRoom(state as unknown as DurableObjectState, harness.env);
    await restarted.webSocketMessage(guest as unknown as WebSocket, "after_expiry");
    assert.equal(guest.closeCode, 4401);
    assert.deepEqual(await state.storage.get("guest_rate_v1"), {});

    const reconnect = await restarted.fetch(
      new Request(`https://relay.example/v1/wormhole/${ROOM_A}?role=guest`, {
        headers: { Upgrade: "websocket" },
      })
    );
    assert.equal(reconnect.status, 101);
    const second = harness.lastAccepted(ROOM_A, "role:guest");
    await restarted.webSocketMessage(
      second as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
    );
    assert.equal(second.closeCode, 4401);
    assert.ok(host.sent.some((frame) => frame.includes('"online":false')));
  });

  test("serves minimal static guest viewer with strict CSP and no query secrets", async () => {
    const harness = makeHarness();

    const getRes = await worker.fetch(new Request("https://relay.example/guest"), harness.env);
    assert.equal(getRes.status, 200);
    assert.equal(getRes.headers.get("content-type"), "text/html; charset=utf-8");
    assert.equal(getRes.headers.get("cache-control"), "no-store");
    assert.equal(getRes.headers.get("referrer-policy"), "no-referrer");
    assert.equal(getRes.headers.get("x-content-type-options"), "nosniff");
    assert.equal(getRes.headers.get("x-frame-options"), "DENY");

    const html = await getRes.text();
    const styleMatch = html.match(/<style>([\s\S]*?)<\/style>/);
    const scriptMatch = html.match(/<script>([\s\S]*?)<\/script>/);
    assert.ok(styleMatch && scriptMatch);

    const csp = getRes.headers.get("content-security-policy") ?? "";
    const styleHash = await sha256Base64(styleMatch[1]);
    const scriptHash = await sha256Base64(scriptMatch[1]);
    assert.ok(csp.includes(`style-src 'sha256-${styleHash}'`));
    assert.ok(csp.includes(`script-src 'sha256-${scriptHash}'`));
    assert.ok(csp.includes("connect-src wss://relay.example"));
    assert.ok(csp.includes("default-src 'none'"));

    assert.equal(html.includes("innerHTML"), false);
    assert.equal(html.includes("https://"), false);
    assert.equal(html.includes("http://"), false);
    assert.equal(html.includes("replaceState"), true);
    assert.equal(html.includes('type:"guest_auth"'), true);
    assert.equal(html.includes("?role=guest"), true);
    assert.equal(html.includes(SAMPLE_PUB), false);
    assert.equal(html.includes(SAMPLE_PSK), false);

    const headRes = await worker.fetch(
      new Request("https://relay.example/guest", { method: "HEAD" }),
      harness.env
    );
    assert.equal(headRes.status, 200);
    assert.equal(await headRes.text(), "");
    assert.equal(headRes.headers.get("content-security-policy"), csp);

    const postRes = await worker.fetch(
      new Request("https://relay.example/guest", { method: "POST" }),
      harness.env
    );
    assert.equal(postRes.status, 405);
    assert.equal(postRes.headers.get("Allow"), "GET, HEAD");

    for (const badQuery of ["?guest_proof=abc", "?token=abc", "?psk=abc"]) {
      const badRes = await worker.fetch(
        new Request(`https://relay.example/guest${badQuery}`),
        harness.env
      );
      assert.equal(badRes.status, 400, badQuery);
    }

    // Regression guard: guest path regexes must not capture /v1/hooks/... (r7-2a hook routes live there).
    const hookRes = await worker.fetch(
      new Request(`https://relay.example/v1/hooks/${ROOM_A}/hook-1`, { method: "POST" }),
      harness.env
    );
    assert.equal(hookRes.status, 404);
  });

  test("static guest viewer script handles auth, deep link, pool_full, rate_limited, 4401, and 1012", async () => {
    const harness = makeHarness();
    const res = await worker.fetch(new Request("https://relay.example/guest"), harness.env);
    const html = await res.text();
    const scriptMatch = html.match(/<script>([\s\S]*?)<\/script>/);
    assert.ok(scriptMatch);
    const script = scriptMatch[1];

    interface StubElement {
      textContent: string;
      className: string;
      hidden: boolean;
      attrs: Map<string, string>;
      setAttribute(name: string, value: string): void;
      getAttribute(name: string): string | null;
      removeAttribute(name: string): void;
    }

    interface StubSocket {
      url: string;
      readyState: number;
      sent: string[];
      emit(type: string, event?: Record<string, unknown>): void;
    }

    function makeElement(hidden = false): StubElement {
      const attrs = new Map<string, string>();
      return {
        textContent: "",
        className: "",
        hidden,
        attrs,
        setAttribute(name, value) {
          attrs.set(name, value);
        },
        getAttribute(name) {
          return attrs.get(name) ?? null;
        },
        removeAttribute(name) {
          attrs.delete(name);
        },
      };
    }

    function runViewer(hash: string): {
      statusEl: StubElement;
      noteEl: StubElement;
      openEl: StubElement;
      replaceCalls: string[];
      socket: StubSocket | null;
      windowEmit(type: string): void;
    } {
      const statusEl = makeElement(false);
      const noteEl = makeElement(false);
      const openEl = makeElement(true);
      const replaceCalls: string[] = [];
      const windowListeners = new Map<string, Array<() => void>>();
      let socket: StubSocket | null = null;

      class StubWebSocket {
        url: string;
        readyState = 1;
        sent: string[] = [];
        private readonly listeners = new Map<string, Array<(ev: Record<string, unknown>) => void>>();

        constructor(url: string) {
          this.url = url;
          socket = this;
        }

        addEventListener(type: string, fn: (ev: Record<string, unknown>) => void): void {
          const list = this.listeners.get(type) ?? [];
          list.push(fn);
          this.listeners.set(type, list);
        }

        send(data: string): void {
          this.sent.push(data);
        }

        emit(type: string, event: Record<string, unknown> = {}): void {
          for (const fn of this.listeners.get(type) ?? []) {
            fn(event);
          }
        }
      }

      const location = {
        hash,
        pathname: "/guest",
        protocol: "https:",
        host: "relay.example",
      };
      const history = {
        replaceState(_s: unknown, _t: string, url: string) {
          replaceCalls.push(url);
          location.hash = "";
        },
      };
      const win = {
        location,
        history,
        addEventListener(type: string, fn: () => void) {
          const list = windowListeners.get(type) ?? [];
          list.push(fn);
          windowListeners.set(type, list);
        },
      };
      const doc = {
        getElementById(id: string) {
          if (id === "status") return statusEl;
          if (id === "note") return noteEl;
          if (id === "open-app") return openEl;
          return null;
        },
      };

      const context = vm.createContext({
        document: doc,
        window: win,
        WebSocket: StubWebSocket,
        setInterval: () => 1,
        clearInterval: () => {},
        encodeURIComponent,
      });
      vm.runInContext(script, context);

      return {
        statusEl,
        noteEl,
        openEl,
        replaceCalls,
        socket,
        windowEmit(type: string) {
          for (const fn of windowListeners.get(type) ?? []) {
            fn();
          }
        },
      };
    }

    const fragment = `#${ROOM_A}.${GUEST_PROOF_1}.${SAMPLE_PUB}.guest-1.${SAMPLE_PSK}`;
    const expectedAppUrl = `hypergravity://guest${fragment}`;

    // Invalid fragment opens no WebSocket.
    const invalid = runViewer("#bad");
    assert.equal(invalid.statusEl.textContent, "Invalid guest link");
    assert.equal(invalid.socket, null);
    assert.equal(invalid.openEl.hidden, true);

    // Valid fragment clears URL hash, authenticates via first frame, and exposes app deep link.
    const connected = runViewer(fragment);
    assert.deepEqual(connected.replaceCalls, ["/guest"]);
    assert.ok(connected.socket);
    assert.equal(connected.socket.url, `wss://relay.example/v1/wormhole/${ROOM_A}?role=guest`);
    connected.socket.emit("open");
    assert.deepEqual(JSON.parse(connected.socket.sent[0]), {
      type: "guest_auth",
      guest_proof: GUEST_PROOF_1,
    });
    connected.socket.emit("message", {
      data: JSON.stringify({ type: "wormhole_auth", status: "ok", host_online: true }),
    });
    assert.equal(connected.statusEl.textContent, "Connected");
    assert.equal(connected.openEl.hidden, false);
    assert.equal(connected.openEl.getAttribute("href"), expectedAppUrl);

    connected.socket.emit("message", {
      data: JSON.stringify({ type: "wormhole_peer", role: "host", online: false }),
    });
    assert.equal(connected.statusEl.textContent, "Waiting for Mac");
    assert.equal(connected.openEl.hidden, false);

    // Unload clears deep link secrets from DOM.
    connected.windowEmit("beforeunload");
    assert.equal(connected.openEl.hidden, true);
    assert.equal(connected.openEl.getAttribute("href"), null);

    // pool_full reports full room, not expired link.
    const poolFull = runViewer(fragment);
    poolFull.socket!.emit("open");
    poolFull.socket!.emit("message", {
      data: JSON.stringify({ type: "wormhole_error", error: "pool_full" }),
    });
    poolFull.socket!.emit("close", { code: 1013 });
    assert.equal(poolFull.statusEl.textContent, "Session link is full");
    assert.equal(poolFull.noteEl.textContent.includes("expired"), false);
    assert.equal(poolFull.openEl.hidden, true);

    // rate_limited reports throttling and references the original link.
    const limited = runViewer(fragment);
    limited.socket!.emit("open");
    limited.socket!.emit("message", {
      data: JSON.stringify({ type: "wormhole_error", error: "rate_limited" }),
    });
    limited.socket!.emit("close", { code: 1008 });
    assert.equal(limited.statusEl.textContent, "Too many requests");
    assert.ok(limited.noteEl.textContent.includes("original link"));

    // 4401 reports expired/revoked.
    const revoked = runViewer(fragment);
    revoked.socket!.emit("open");
    revoked.socket!.emit("close", { code: 4401 });
    assert.equal(revoked.statusEl.textContent, "Link unavailable");

    // 1012 reports Mac reconnection and tells the user to reopen the original link.
    const reconnected = runViewer(fragment);
    reconnected.socket!.emit("open");
    reconnected.socket!.emit("close", { code: 1012 });
    assert.equal(reconnected.statusEl.textContent, "Connection closed");
    assert.ok(reconnected.noteEl.textContent.includes("original link"));
    assert.ok(reconnected.noteEl.textContent.includes("reconnected"));
  });

  test("unauthenticated pending guest sockets cannot lock out legitimate guests", async () => {
    const harness = makeHarness();
    await bindHost(harness);
    const room = harness.rooms.get(ROOM_A)!;

    const hash = await sha256Hex(GUEST_PROOF_1);
    assert.equal((await registerGuestProof(harness, ROOM_A, { proof_hash: hash })).status, 200);

    const pending: FakeWebSocket[] = [];
    for (let i = 0; i < MAX_PENDING_GUESTS_PER_ROOM; i++) {
      const conn = await connectGuest(harness);
      assert.equal(conn.status, 101, `pending guest ${i + 1}`);
      pending.push(conn.ws!);
    }
    assert.equal(openSockets(harness, ROOM_A, "role:guest").length, MAX_PENDING_GUESTS_PER_ROOM);

    // One more pending connection evicts only the oldest unauthenticated socket.
    const legit = await connectGuest(harness);
    assert.equal(legit.status, 101);
    assert.equal(pending[0].closeCode, 1012);
    assert.equal(openSockets(harness, ROOM_A, "role:guest").length, MAX_PENDING_GUESTS_PER_ROOM);

    // Legitimate guest still authenticates cleanly because MAX_GUESTS_PER_ROOM counts authenticated guests only.
    await room.webSocketMessage(
      legit.ws! as unknown as WebSocket,
      JSON.stringify({ type: "guest_auth", guest_proof: GUEST_PROOF_1 })
    );
    assert.equal(legit.ws!.readyState, FakeWebSocket.OPEN);
    assert.ok(legit.ws!.sent.some((frame) => frame.includes('"wormhole_auth"')));
  });

  test("utf8ByteLength matches TextEncoder across ASCII, BMP, surrogate pairs, and lone surrogates", () => {
    const encoder = new TextEncoder();
    const samples = [
      "",
      "hello, world!",
      "café résumé naïve",
      "日本語テスト 中文 한국어",
      "€£¥₹",
      "🚀🎉👨‍👩‍👧‍👦🔥",
      "mix: a + é + 中 + 😀 + \u007f + \u0080 + \u07ff + \u0800 + \uffff",
      "lone high: \ud800",
      "lone high then ascii: \ud83da",
      "lone low: \udc00",
      "reversed pair: \udc00\ud800",
    ];
    for (const sample of samples) {
      assert.equal(
        utf8ByteLength(sample),
        encoder.encode(sample).byteLength,
        `mismatch for ${JSON.stringify(sample)}`
      );
    }
  });
});
