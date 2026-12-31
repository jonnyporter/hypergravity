import assert from "node:assert/strict";
import http from "node:http";
import type { IncomingMessage, ServerResponse } from "node:http";
import test, { after, before, describe } from "node:test";

import worker, { WormholeRoom } from "./index.ts";
import type { Env } from "./index.ts";
import { MockApnsSink, RealApnsSink, readPushRequest, selectApnsSink } from "./push.ts";
import type { PushRequest } from "./push.ts";

const ROOM_A = "room_alpha_0123456789abcdef";
const ROOM_B = "room_bravo_0123456789abcdef";
const HOST_AUTH = "host_proof_0123456789abcdef0123456789abcdef";
const WRONG_AUTH = "wrong_proof_0123456789abcdef0123456789abcdef";
const CLIENT_AUTH = "client_proof_0123456789abcdef0123456789abcdef";
const DEVICE_TOKEN = "a1b2c3d4".repeat(8);
const LIVE_TOKEN = "f0e1d2c3".repeat(16);
const COLLAPSE_ID = "0123456789abcdef";
const SAMPLE_BOX = "AQIDBAUGBwgJCgsMDQ4PEA";
const DEFAULT_BUNDLE = "net.oovra.hypergravity";
const CUSTOM_BUNDLE = "org.example.phone";

interface CapturedApnsCall {
  method: string;
  path: string;
  headers: http.IncomingHttpHeaders;
  body: Record<string, unknown>;
}

class FakeWebSocket {
  static OPEN = 1;
  readyState = 1;
  private attachment: unknown = null;

  serializeAttachment(value: unknown): void {
    this.attachment = value;
  }

  deserializeAttachment(): unknown {
    return this.attachment;
  }

  send(_data: string): void {}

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

class FakeStorage {
  private readonly data = new Map<string, unknown>();

  async get<T>(key: string): Promise<T | undefined> {
    return this.data.get(key) as T | undefined;
  }

  async put(key: string, value: unknown): Promise<void> {
    this.data.set(key, value);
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

function makeEnv(overrides: Partial<Env> = {}): Env {
  let env!: Env;
  const { namespace } = makeRoomNamespace(() => env);
  env = {
    RELAY_MODE: "public",
    WORMHOLE_ROOM: namespace,
    ...overrides,
  };
  return env;
}

async function bindRoom(
  env: Env,
  roomId: string,
  hostAuth: string = HOST_AUTH,
  clientAuth: string = CLIENT_AUTH
): Promise<void> {
  const res = await worker.fetch(
    new Request(`https://relay.example/v1/wormhole/${roomId}`, {
      headers: {
        Upgrade: "websocket",
        "X-Wormhole-Role": "host",
        "X-Wormhole-Host-Auth": hostAuth,
        "X-Wormhole-Client-Auth": clientAuth,
      },
    }),
    env
  );
  assert.equal(res.status, 101);
}

function postPush(
  env: Env,
  roomId: string,
  body: unknown,
  hostAuth: string | null = HOST_AUTH
): Promise<Response> {
  const headers: Record<string, string> = { "content-type": "application/json" };
  if (hostAuth !== null) {
    headers["X-Wormhole-Host-Auth"] = hostAuth;
  }
  return worker.fetch(
    new Request(`https://relay.example/v1/push/${roomId}`, {
      method: "POST",
      headers,
      body: typeof body === "string" ? body : JSON.stringify(body),
    }),
    env
  );
}

function alertPayload(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    apns_token: DEVICE_TOKEN,
    environment: "production",
    push_type: "alert",
    live_event: null,
    priority: 10,
    collapse_id: COLLAPSE_ID,
    expiration: 1766706000,
    box: SAMPLE_BOX,
    live_state: null,
    ...overrides,
  };
}

function livePayload(
  liveEvent: "start" | "update" | "end",
  liveState: Record<string, unknown> = {
    needs_you: 2,
    working: 1,
    ready: 0,
    phase: "needs_you",
    updated_at: 1766706000,
    started_at: 1766705952,
  }
): Record<string, unknown> {
  return {
    apns_token: LIVE_TOKEN,
    environment: "sandbox",
    push_type: "liveactivity",
    live_event: liveEvent,
    priority: 10,
    collapse_id: COLLAPSE_ID,
    expiration: 1766706000,
    box: null,
    live_state: liveState,
  };
}

function toBase64UrlDecode(input: string): Uint8Array {
  const padded = input.replace(/-/g, "+").replace(/_/g, "/").padEnd(
    Math.ceil(input.length / 4) * 4,
    "="
  );
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

function toPkcs8Pem(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  const b64 = btoa(binary).match(/.{1,64}/g)?.join("\n") ?? "";
  return `-----BEGIN PRIVATE KEY-----\n${b64}\n-----END PRIVATE KEY-----`;
}

describe("relay push endpoint", () => {
  const globals = globalThis as Record<string, unknown>;
  const origWebSocket = globals.WebSocket;
  const origWebSocketPair = globals.WebSocketPair;
  const origPair = globals.WebSocketRequestResponsePair;
  const origResponse = globalThis.Response;

  let apnsServer: http.Server;
  let apnsUrl = "";
  let apnsCalls: CapturedApnsCall[] = [];
  let nextApnsStatus = 200;
  let nextApnsBody: Record<string, unknown> | null = null;

  before(async () => {
    if (origWebSocket === undefined) {
      globals.WebSocket = FakeWebSocket;
    }
    globals.WebSocketPair = FakeWebSocketPair;
    globals.WebSocketRequestResponsePair = FakeWebSocketRequestResponsePair;

    // Node's Response rejects status 101, which Workers uses for WebSocket upgrades.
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

    apnsServer = http.createServer((req: IncomingMessage, res: ServerResponse) => {
      const chunks: Buffer[] = [];
      req.on("data", (chunk: Buffer) => chunks.push(chunk));
      req.on("end", () => {
        const raw = Buffer.concat(chunks).toString("utf8");
        apnsCalls.push({
          method: req.method ?? "",
          path: req.url ?? "",
          headers: req.headers,
          body: raw ? (JSON.parse(raw) as Record<string, unknown>) : {},
        });
        res.statusCode = nextApnsStatus;
        res.setHeader("content-type", "application/json");
        res.end(nextApnsBody ? JSON.stringify(nextApnsBody) : "");
      });
    });

    await new Promise<void>((resolve) => {
      apnsServer.listen(0, "127.0.0.1", () => resolve());
    });
    const addr = apnsServer.address();
    assert.ok(addr && typeof addr !== "string");
    apnsUrl = `http://127.0.0.1:${addr.port}`;
  });

  after(async () => {
    globals.WebSocket = origWebSocket;
    globals.WebSocketPair = origWebSocketPair;
    globals.WebSocketRequestResponsePair = origPair;
    globals.Response = origResponse;
    apnsServer.closeAllConnections();
    await new Promise<void>((resolve, reject) => {
      apnsServer.close((err) => (err ? reject(err) : resolve()));
    });
  });

  test("GET /health reports apns_configured accurately", async () => {
    const emptyRes = await worker.fetch(new Request("https://relay.example/health"), makeEnv());
    assert.equal(emptyRes.status, 200);
    assert.equal(((await emptyRes.json()) as { apns_configured: boolean }).apns_configured, false);

    const partialRes = await worker.fetch(
      new Request("https://relay.example/health"),
      makeEnv({
        APNS_KEY_P8: "key",
        APNS_KEY_ID: "ABC1234567",
        APNS_BUNDLE_ID: DEFAULT_BUNDLE,
      })
    );
    assert.equal(
      ((await partialRes.json()) as { apns_configured: boolean }).apns_configured,
      false
    );

    const mockRes = await worker.fetch(
      new Request("https://relay.example/health"),
      makeEnv({ APNS_MOCK_URL: apnsUrl })
    );
    assert.equal(((await mockRes.json()) as { apns_configured: boolean }).apns_configured, true);

    const realRes = await worker.fetch(
      new Request("https://relay.example/health"),
      makeEnv({
        APNS_KEY_P8: "key",
        APNS_KEY_ID: "ABC1234567",
        APNS_TEAM_ID: "DEF1234567",
        APNS_BUNDLE_ID: DEFAULT_BUNDLE,
      })
    );
    assert.equal(((await realRes.json()) as { apns_configured: boolean }).apns_configured, true);

    for (const badMockUrl of [
      `${apnsUrl}/mock?debug=1`,
      `${apnsUrl}/#frag`,
      `http://user:pass@127.0.0.1:8787`,
    ]) {
      const badRes = await worker.fetch(
        new Request("https://relay.example/health"),
        makeEnv({ APNS_MOCK_URL: badMockUrl })
      );
      assert.equal(
        ((await badRes.json()) as { apns_configured: boolean }).apns_configured,
        false,
        badMockUrl
      );
    }
  });

  test("unbound room returns 404 room_not_ready and host auth is enforced", async () => {
    const env = makeEnv({ APNS_MOCK_URL: apnsUrl, APNS_BUNDLE_ID: DEFAULT_BUNDLE });

    const getRes = await worker.fetch(
      new Request(`https://relay.example/v1/push/${ROOM_A}`, { method: "GET" }),
      env
    );
    assert.equal(getRes.status, 405);
    assert.equal(getRes.headers.get("Allow"), "POST");

    const noAuth = await postPush(env, ROOM_A, alertPayload(), null);
    assert.equal(noAuth.status, 401);

    const unbound = await postPush(env, ROOM_A, alertPayload(), HOST_AUTH);
    assert.equal(unbound.status, 404);
    assert.deepEqual(await unbound.json(), { status: "room_not_ready" });

    // Direct call to WormholeRoom without going through worker.fetch.
    const directRoom = new WormholeRoom(
      new FakeDurableObjectState() as unknown as DurableObjectState,
      env
    );
    const directNoAuth = await directRoom.fetch(
      new Request(`https://relay.example/v1/push/${ROOM_A}`, {
        method: "POST",
        body: JSON.stringify(alertPayload()),
      })
    );
    assert.equal(directNoAuth.status, 401);

    await bindRoom(env, ROOM_A);

    const wrongRes = await postPush(env, ROOM_A, alertPayload(), WRONG_AUTH);
    assert.equal(wrongRes.status, 403);

    const clientAsHost = await postPush(env, ROOM_A, alertPayload(), CLIENT_AUTH);
    assert.equal(clientAsHost.status, 403);
  });

  test("delivers alert, background, and liveactivity payloads with required apns-topic headers", async () => {
    apnsCalls = [];
    nextApnsStatus = 200;
    nextApnsBody = null;

    const env = makeEnv({ APNS_MOCK_URL: apnsUrl, APNS_BUNDLE_ID: CUSTOM_BUNDLE });
    await bindRoom(env, ROOM_A);

    const alertRes = await postPush(env, ROOM_A, alertPayload());
    assert.equal(alertRes.status, 200);
    assert.deepEqual(await alertRes.json(), { status: "sent" });

    const bgRes = await postPush(
      env,
      ROOM_A,
      alertPayload({ push_type: "background", priority: 5 })
    );
    assert.equal(bgRes.status, 200);

    const startRes = await postPush(env, ROOM_A, livePayload("start"));
    assert.equal(startRes.status, 200);

    const updateRes = await postPush(
      env,
      ROOM_A,
      livePayload("update", {
        needs_you: 0,
        working: 2,
        ready: 1,
        phase: "working",
        updated_at: 1766706020,
        started_at: 1766705952,
      })
    );
    assert.equal(updateRes.status, 200);

    const endRes = await postPush(
      env,
      ROOM_A,
      livePayload("end", {
        needs_you: 0,
        working: 0,
        ready: 0,
        phase: "idle",
        updated_at: 1766706040,
        started_at: null,
      })
    );
    assert.equal(endRes.status, 200);

    const nullUpdatedRes = await postPush(
      env,
      ROOM_A,
      livePayload("update", {
        needs_you: 1,
        working: 0,
        ready: 0,
        phase: "needs_you",
        updated_at: null,
        started_at: null,
      })
    );
    assert.equal(nullUpdatedRes.status, 200);

    assert.equal(apnsCalls.length, 6);

    const [alertCall, bgCall, startCall, updateCall, endCall, nullUpdatedCall] = apnsCalls;

    assert.equal(alertCall.method, "POST");
    assert.equal(alertCall.path, `/3/device/${DEVICE_TOKEN}`);
    assert.equal(alertCall.headers["apns-push-type"], "alert");
    assert.equal(alertCall.headers["apns-topic"], CUSTOM_BUNDLE);
    assert.equal(alertCall.headers["apns-priority"], "10");
    assert.equal(alertCall.headers["apns-collapse-id"], COLLAPSE_ID);
    assert.equal(alertCall.headers["apns-expiration"], "1766706000");
    assert.deepEqual(alertCall.body, {
      aps: {
        "mutable-content": 1,
        alert: { title: "Hypergravity", body: "Open to view update." },
        sound: "default",
      },
      box: SAMPLE_BOX,
    });

    assert.equal(bgCall.headers["apns-push-type"], "background");
    assert.equal(bgCall.headers["apns-topic"], CUSTOM_BUNDLE);
    assert.equal(bgCall.headers["apns-priority"], "5");
    assert.deepEqual(bgCall.body, {
      aps: { "content-available": 1 },
      box: SAMPLE_BOX,
    });

    assert.equal(startCall.path, `/3/device/${LIVE_TOKEN}`);
    assert.equal(startCall.headers["apns-push-type"], "liveactivity");
    assert.equal(startCall.headers["apns-topic"], `${CUSTOM_BUNDLE}.push-type.liveactivity`);
    assert.deepEqual(startCall.body, {
      aps: {
        timestamp: 1766706000,
        "stale-date": 1766706900,
        event: "start",
        "content-state": {
          needs_you: 2,
          working: 1,
          ready: 0,
          phase: "needs_you",
          updated_at: 1766706000,
          started_at: 1766705952,
        },
      },
      "attributes-type": "HypergravityActivityAttributes",
      attributes: {},
    });

    assert.equal(updateCall.headers["apns-topic"], `${CUSTOM_BUNDLE}.push-type.liveactivity`);
    assert.equal("attributes-type" in updateCall.body, false);
    assert.equal("attributes" in updateCall.body, false);
    assert.equal((updateCall.body.aps as Record<string, unknown>).event, "update");
    const update = updateCall.body.aps as Record<string, number>;
    assert.equal(update["stale-date"], update.timestamp + 900);

    assert.equal(endCall.headers["apns-topic"], `${CUSTOM_BUNDLE}.push-type.liveactivity`);
    assert.equal("attributes-type" in endCall.body, false);
    assert.equal((endCall.body.aps as Record<string, unknown>).event, "end");
    assert.equal("stale-date" in (endCall.body.aps as object), false);

    const nullUpdatedAps = nullUpdatedCall.body.aps as Record<string, unknown>;
    assert.equal(typeof nullUpdatedAps.timestamp, "number");
    const nullUpdatedState = nullUpdatedAps["content-state"] as Record<string, unknown>;
    assert.equal("updated_at" in nullUpdatedState, false);
    assert.equal(nullUpdatedState.started_at, null);
  });

  test("rejects plaintext fields in live_state and malformed push payloads", async () => {
    apnsCalls = [];
    const env = makeEnv({ APNS_MOCK_URL: apnsUrl, APNS_BUNDLE_ID: DEFAULT_BUNDLE });
    await bindRoom(env, ROOM_A);

    const rejected: Array<{ label: string; payload: unknown }> = [
      {
        label: "title in live_state",
        payload: livePayload("update", {
          needs_you: 1,
          working: 0,
          ready: 0,
          phase: "needs_you",
          title: "Fix router clash",
        }),
      },
      {
        label: "arbitrary phase string",
        payload: livePayload("update", {
          needs_you: 1,
          working: 0,
          ready: 0,
          phase: "Deletes 14 files in dist",
        }),
      },
      {
        label: "string count in live_state",
        payload: livePayload("update", {
          needs_you: "1",
          working: 0,
          ready: 0,
          phase: "needs_you",
        }),
      },
      {
        label: "string started_at in live_state",
        payload: livePayload("update", {
          needs_you: 1,
          working: 0,
          ready: 0,
          phase: "needs_you",
          started_at: "2026-12-25T21:13:12Z",
        }),
      },
      {
        label: "box on liveactivity",
        payload: { ...livePayload("update"), box: SAMPLE_BOX },
      },
      {
        label: "live_state on alert",
        payload: alertPayload({ live_state: { needs_you: 1, working: 0, ready: 0, phase: "needs_you" } }),
      },
      {
        label: "non-hex collapse_id",
        payload: alertPayload({ collapse_id: "approval:7f3a1c" }),
      },
      {
        label: "invalid token path",
        payload: alertPayload({ apns_token: "../secret" }),
      },
      {
        label: "padded base64 box",
        payload: alertPayload({ box: "AQID=" }),
      },
      {
        label: "background with priority 10",
        payload: alertPayload({ push_type: "background", priority: 10 }),
      },
      {
        label: "invalid json",
        payload: "{not json",
      },
    ];

    for (const item of rejected) {
      const res = await postPush(env, ROOM_A, item.payload);
      assert.equal(res.status, 400, item.label);
      if (item.label === "background with priority 10") {
        assert.deepEqual(await res.json(), { status: "invalid_priority" });
      }
    }

    const oversized = await postPush(env, ROOM_A, alertPayload({ box: "A".repeat(4200) }));
    assert.equal(oversized.status, 413);

    assert.equal(apnsCalls.length, 0);
  });

  test("readPushRequest aborts oversized streams before buffering full body", async () => {
    for (const contentLength of [null, "10", "not-a-number"]) {
      let pulled = 0;
      let canceled = false;
      const chunk = new Uint8Array(1024).fill(65);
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
      const headers = new Headers({ "content-type": "application/json" });
      if (contentLength !== null) {
        headers.set("Content-Length", contentLength);
      }
      const fakeReq = { headers, body: stream } as unknown as Request;
      const result = await readPushRequest(fakeReq);
      assert.deepEqual(result, { ok: false, status: 413, error: "payload_too_large" });
      assert.equal(canceled, true);
      assert.ok(pulled <= 20, `expected early abort, pulled ${pulled} chunks`);
    }
  });

  test("returns 503 when unconfigured and 410 on APNs 410 or BadDeviceToken", async () => {
    const unconfiguredEnv = makeEnv({ APNS_BUNDLE_ID: DEFAULT_BUNDLE });
    await bindRoom(unconfiguredEnv, ROOM_A);
    for (let i = 0; i < 61; i++) {
      const unconfiguredRes = await postPush(unconfiguredEnv, ROOM_A, alertPayload());
      assert.equal(unconfiguredRes.status, 503, `unconfigured push ${i + 1}`);
      assert.deepEqual(await unconfiguredRes.json(), { status: "not_configured" });
    }

    const mockEnv = makeEnv({ APNS_MOCK_URL: apnsUrl, APNS_BUNDLE_ID: DEFAULT_BUNDLE });
    await bindRoom(mockEnv, ROOM_A);

    nextApnsStatus = 410;
    nextApnsBody = { reason: "Unregistered" };
    const goneRes = await postPush(mockEnv, ROOM_A, alertPayload());
    assert.equal(goneRes.status, 410);
    assert.deepEqual(await goneRes.json(), { status: "unregistered" });

    nextApnsStatus = 400;
    nextApnsBody = { reason: "BadDeviceToken" };
    const badTokenRes = await postPush(mockEnv, ROOM_A, alertPayload());
    assert.equal(badTokenRes.status, 410);
    assert.deepEqual(await badTokenRes.json(), { status: "unregistered" });

    nextApnsStatus = 500;
    nextApnsBody = { reason: "InternalServerError" };
    const serverErrRes = await postPush(mockEnv, ROOM_A, alertPayload());
    assert.equal(serverErrRes.status, 502);
  });

  test("MockApnsSink honors subpath, cancels ok body, refuses redirects, and handles timeout", async () => {
    apnsCalls = [];
    nextApnsStatus = 200;
    nextApnsBody = null;

    const subpathSink = selectApnsSink({
      APNS_MOCK_URL: `${apnsUrl}/apns/`,
      APNS_BUNDLE_ID: DEFAULT_BUNDLE,
    });
    assert.ok(subpathSink instanceof MockApnsSink);

    const push: PushRequest = {
      apns_token: DEVICE_TOKEN,
      environment: "production",
      push_type: "alert",
      live_event: null,
      priority: 10,
      collapse_id: COLLAPSE_ID,
      expiration: 1766706000,
      box: SAMPLE_BOX,
      live_state: null,
    };
    const subRes = await subpathSink.send(push);
    assert.equal(subRes.status, 200);
    assert.equal(apnsCalls.length, 1);
    assert.equal(apnsCalls[0].path, `/apns/3/device/${DEVICE_TOKEN}`);

    let bodyCanceled = false;
    let capturedInit: RequestInit | undefined;
    const redirectSink = new MockApnsSink({
      baseUrl: apnsUrl,
      bundleId: DEFAULT_BUNDLE,
      fetcher: async (_input, init) => {
        capturedInit = init;
        return new Response(
          new ReadableStream<Uint8Array>({
            cancel() {
              bodyCanceled = true;
            },
          }),
          { status: 200 }
        );
      },
    });
    const okRes = await redirectSink.send(push);
    assert.equal(okRes.status, 200);
    assert.equal(capturedInit?.redirect, "manual");
    assert.ok(capturedInit?.signal instanceof AbortSignal);
    assert.equal(bodyCanceled, true);

    const noFollowSink = new MockApnsSink({
      baseUrl: apnsUrl,
      bundleId: DEFAULT_BUNDLE,
      fetcher: async (_input, init) => {
        assert.equal(init?.redirect, "manual");
        return new Response("", {
          status: 302,
          headers: { location: "https://other.example/steal" },
        });
      },
    });
    const redirRes = await noFollowSink.send(push);
    assert.deepEqual(redirRes, {
      status: 502,
      body: { status: "apns_error", apns_status: 302 },
    });

    const timeoutSink = new MockApnsSink({
      baseUrl: apnsUrl,
      bundleId: DEFAULT_BUNDLE,
      fetcher: async () => {
        throw new Error("timeout");
      },
    });
    const timeoutRes = await timeoutSink.send(push);
    assert.deepEqual(timeoutRes, {
      status: 502,
      body: { status: "apns_unreachable" },
    });
  });

  test("enforces 60 pushes per minute per room across invalid requests and DO restarts", async () => {
    nextApnsStatus = 200;
    nextApnsBody = null;
    let env!: Env;
    const { namespace, states } = makeRoomNamespace(() => env);
    env = {
      RELAY_MODE: "public",
      WORMHOLE_ROOM: namespace,
      APNS_MOCK_URL: apnsUrl,
      APNS_BUNDLE_ID: DEFAULT_BUNDLE,
    };
    await bindRoom(env, ROOM_A);
    await bindRoom(env, ROOM_B);

    // Rejected auth attempts and invalid payloads should not consume send quota.
    for (let i = 0; i < 5; i++) {
      const denied = await postPush(env, ROOM_A, alertPayload(), WRONG_AUTH);
      assert.equal(denied.status, 403);
    }
    for (let i = 0; i < 60; i++) {
      const bad = await postPush(env, ROOM_A, alertPayload({ collapse_id: "bad" }));
      assert.equal(bad.status, 400);
    }

    for (let i = 0; i < 60; i++) {
      const res = await postPush(env, ROOM_A, alertPayload());
      assert.equal(res.status, 200, `push ${i + 1}`);
    }

    const throttled = await postPush(env, ROOM_A, alertPayload());
    assert.equal(throttled.status, 429);
    assert.ok(Number(throttled.headers.get("Retry-After")) >= 1);

    // Fresh WormholeRoom instance over the same storage retains the rate window.
    const stateA = states.get(ROOM_A);
    assert.ok(stateA);
    const restartedRoom = new WormholeRoom(stateA as unknown as DurableObjectState, env);
    const afterRestart = await restartedRoom.fetch(
      new Request(`https://relay.example/v1/push/${ROOM_A}`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "X-Wormhole-Host-Auth": HOST_AUTH,
        },
        body: JSON.stringify(alertPayload()),
      })
    );
    assert.equal(afterRestart.status, 429);
    assert.ok(Number(afterRestart.headers.get("Retry-After")) >= 1);

    const otherRoom = await postPush(env, ROOM_B, alertPayload());
    assert.equal(otherRoom.status, 200);
  });

  test("RealApnsSink signs ES256 JWT, caches for 45 minutes, and resets on ExpiredProviderToken", async () => {
    const pair = (await crypto.subtle.generateKey(
      { name: "ECDSA", namedCurve: "P-256" },
      true,
      ["sign", "verify"]
    )) as CryptoKeyPair;
    const pkcs8 = new Uint8Array((await crypto.subtle.exportKey("pkcs8", pair.privateKey)) as ArrayBuffer);
    const pem = toPkcs8Pem(pkcs8);

    const seen: Array<{ url: string; headers: Record<string, string> }> = [];
    let currentTimeMs = 1_766_706_000_000;
    let replyStatus = 200;
    let replyBody = "";

    const sink = selectApnsSink(
      {
        APNS_KEY_P8: pem,
        APNS_KEY_ID: "KEY1234567",
        APNS_TEAM_ID: "TEAM123456",
        APNS_BUNDLE_ID: DEFAULT_BUNDLE,
        APNS_MOCK_URL: apnsUrl,
      },
      {
        now: () => currentTimeMs,
        fetcher: async (input, init) => {
          seen.push({
            url: String(input),
            headers: (init?.headers ?? {}) as Record<string, string>,
          });
          return new Response(replyBody, { status: replyStatus });
        },
      }
    );
    assert.ok(sink instanceof RealApnsSink);

    const basePush: PushRequest = {
      apns_token: DEVICE_TOKEN,
      environment: "production",
      push_type: "alert",
      live_event: null,
      priority: 10,
      collapse_id: COLLAPSE_ID,
      expiration: 1766706000,
      box: SAMPLE_BOX,
      live_state: null,
    };

    const first = await sink.send(basePush);
    assert.equal(first.status, 200);
    assert.equal(seen[0].url, `https://api.push.apple.com/3/device/${DEVICE_TOKEN}`);
    const authHeader = seen[0].headers.authorization;
    assert.ok(authHeader.startsWith("bearer "));
    const firstJwt = authHeader.slice("bearer ".length);

    const [headerB64, claimsB64, sigB64] = firstJwt.split(".");
    const header = JSON.parse(new TextDecoder().decode(toBase64UrlDecode(headerB64))) as {
      alg: string;
      kid: string;
    };
    const claims = JSON.parse(new TextDecoder().decode(toBase64UrlDecode(claimsB64))) as {
      iss: string;
      iat: number;
    };
    assert.deepEqual(header, { alg: "ES256", kid: "KEY1234567" });
    assert.deepEqual(claims, { iss: "TEAM123456", iat: 1_766_706_000 });

    const validSig = await crypto.subtle.verify(
      { name: "ECDSA", hash: "SHA-256" },
      pair.publicKey,
      toBase64UrlDecode(sigB64),
      new TextEncoder().encode(`${headerB64}.${claimsB64}`)
    );
    assert.equal(validSig, true);

    // 44 minutes later: cached JWT reused, sandbox origin selected.
    currentTimeMs += 44 * 60 * 1000;
    const second = await sink.send({ ...basePush, environment: "sandbox" });
    assert.equal(second.status, 200);
    assert.equal(seen[1].url, `https://api.sandbox.push.apple.com/3/device/${DEVICE_TOKEN}`);
    assert.equal(seen[1].headers.authorization, authHeader);

    // 2 more minutes (46 min total): cache expired, new JWT signed.
    currentTimeMs += 2 * 60 * 1000;
    const third = await sink.send(basePush);
    assert.equal(third.status, 200);
    const thirdAuth = seen[2].headers.authorization;
    assert.notEqual(thirdAuth, authHeader);

    // ExpiredProviderToken evicts cached JWT immediately.
    replyStatus = 403;
    replyBody = JSON.stringify({ reason: "ExpiredProviderToken" });
    currentTimeMs += 1000;
    const fourth = await sink.send(basePush);
    assert.equal(fourth.status, 502);
    assert.equal(seen[3].headers.authorization, thirdAuth);

    replyStatus = 200;
    replyBody = "";
    currentTimeMs += 1000;
    const fifth = await sink.send(basePush);
    assert.equal(fifth.status, 200);
    assert.notEqual(seen[4].headers.authorization, thirdAuth);
  });

  test("RealApnsSink delayed ExpiredProviderToken does not evict a newer cached JWT", async () => {
    const pair = (await crypto.subtle.generateKey(
      { name: "ECDSA", namedCurve: "P-256" },
      true,
      ["sign", "verify"]
    )) as CryptoKeyPair;
    const pkcs8 = new Uint8Array((await crypto.subtle.exportKey("pkcs8", pair.privateKey)) as ArrayBuffer);
    const pem = toPkcs8Pem(pkcs8);

    let currentTimeMs = 1_766_706_000_000;
    let markFirstStarted!: () => void;
    const firstStarted = new Promise<void>((resolve) => {
      markFirstStarted = resolve;
    });
    let releaseFirst!: (res: Response) => void;
    const authHeaders: string[] = [];
    let callIndex = 0;

    const sink = new RealApnsSink({
      keyP8: pem,
      keyId: "KEY1234567",
      teamId: "TEAM123456",
      bundleId: DEFAULT_BUNDLE,
      now: () => currentTimeMs,
      fetcher: (_input, init) => {
        callIndex += 1;
        assert.equal(init?.redirect, "manual");
        assert.ok(init?.signal instanceof AbortSignal);
        const headers = (init?.headers ?? {}) as Record<string, string>;
        authHeaders.push(headers.authorization);
        if (callIndex === 1) {
          markFirstStarted();
          return new Promise<Response>((resolve) => {
            releaseFirst = resolve;
          });
        }
        return Promise.resolve(new Response("", { status: 200 }));
      },
    });

    const push: PushRequest = {
      apns_token: DEVICE_TOKEN,
      environment: "production",
      push_type: "alert",
      live_event: null,
      priority: 10,
      collapse_id: COLLAPSE_ID,
      expiration: 1766706000,
      box: SAMPLE_BOX,
      live_state: null,
    };

    const reqA = sink.send(push);
    await firstStarted;

    // Advance past 45 min so request B signs and caches JWT 2 before request A returns 403.
    currentTimeMs += 46 * 60 * 1000;
    const resB = await sink.send(push);
    assert.equal(resB.status, 200);
    assert.notEqual(authHeaders[1], authHeaders[0]);

    releaseFirst(new Response(JSON.stringify({ reason: "ExpiredProviderToken" }), { status: 403 }));
    const resA = await reqA;
    assert.equal(resA.status, 502);

    const resC = await sink.send(push);
    assert.equal(resC.status, 200);
    assert.equal(authHeaders[2], authHeaders[1]);
  });
});
