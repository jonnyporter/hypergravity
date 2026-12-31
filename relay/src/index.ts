/**
 * Hypergravity Wormhole v2 — Zero-Knowledge E2EE WebSocket Relay
 *
 * Uses Cloudflare Durable Objects with WebSocket Hibernation to bridge
 * one Mac host daemon and paired iOS clients across NAT / LTE / 5G.
 *
 * Security model:
 * - End-to-end encryption (AES-256-GCM with per-connection v2 session keys
 *   derived via HKDF-SHA256 from master_key and client/host random nonces)
 *   happens strictly between Mac and iOS; this relay only forwards opaque
 *   ciphertext frames and never sees prompts, code, diffs, or Bearer tokens.
 * - Each room binds separately to SHA-256(X-Wormhole-Host-Auth) and
 *   SHA-256(X-Wormhole-Client-Auth). Clients cannot impersonate or evict
 *   the Mac host, and superseded hosts are closed with 4009.
 * - Keepalive pings are answered via WebSocket auto-response without waking
 *   the Durable Object from hibernation.
 */

import {
  HOOKS_PATH_RE,
  base64Encode,
  checkHookQueueSpace,
  checkHookQuota,
  consumeHookQuota,
  enqueueHookEnvelope,
  extractAllowlistedHeaders,
  extractDeliveryMeta,
  flushHookQueue,
  parseHostPublicKey,
  parseWormholeHooksControl,
  readHookBody,
  readHooksState,
  refundHookQuota,
  sealHookEnvelope,
  updateHooksConfig,
  updateHostPub,
  validateHmacTimestamp,
  validateHostPublicKey,
} from "./hooks.ts";
import type { HookFrame } from "./hooks.ts";
import {
  GUEST_AUTH_TIMEOUT_MS,
  GUEST_PATH_REGISTER_RE,
  GUEST_PATH_REVOKE_RE,
  GUEST_PROOF_HASH_RE,
  GUEST_PROOF_HASH_STORAGE_KEY,
  GUEST_RATE_STORAGE_KEY,
  GUEST_TAG,
  GUEST_VIEWER_PATH,
  MAX_GUEST_AUTH_FRAME_BYTES,
  MAX_GUEST_FRAME_BYTES,
  MAX_GUEST_PROOFS_PER_ROOM,
  MAX_GUESTS_PER_ROOM,
  MAX_PENDING_GUESTS_PER_ROOM,
  consumeGuestRateEntry,
  findMatchingGuestProof,
  hasGuestAuthHeaders,
  isGuestAuthEnvelope,
  isGuestQueryAllowed,
  parseGuestAuthFrame,
  pruneExpiredProofs,
  pruneGuestRateMap,
  readGuestRegisterRequest,
  removeGuestProof,
  serveGuestViewer,
  utf8ByteLength,
} from "./guest.ts";
import type { GuestProofMap, GuestRateMap, GuestSocketAttachment } from "./guest.ts";
import {
  isApnsConfigured,
  readPushRequest,
  selectApnsSink,
} from "./push.ts";
import type { ApnsEnv, ApnsSink } from "./push.ts";

import { closeForPause, paused, relayMode } from "./mode.ts";

export interface Env extends ApnsEnv {
  RELAY_MODE?: string;
  WORMHOLE_ROOM: DurableObjectNamespace;
}

const ROOM_ID_RE = /^[A-Za-z0-9_-]{16,64}$/;
const PUSH_PATH_RE = /^\/v1\/push\/([A-Za-z0-9_-]{16,64})$/;
const AUTH_PROOF_RE = /^[A-Za-z0-9_-]{32,128}$/;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const MAX_CLIENTS_PER_ROOM = 16;
const MAX_FRAME_BYTES = 16 * 1024 * 1024; // 16 MiB
const MAX_HOST_FRAME_BYTES = 163_840; // Must stay within host WebSocket max_size (relay.py MAX_MESSAGE)
const ROOM_EXPIRY_MS = 30 * 86400_000; // 30 days
const PUSH_RATE_LIMIT_PER_MIN = 60;
const PUSH_RATE_WINDOW_MS = 60_000;

const ROOM_STATE_STORAGE_KEY = "room_state_v2";
const LEGACY_AUTH_HASH_STORAGE_KEY = "room_auth_hash";
const PUSH_RATE_STORAGE_KEY = "push_rate_v1";

const HOST_TAG = "role:host";
const CLIENT_TAG = "role:client";

const textEncoder = new TextEncoder();

function peerTag(peerId: string): string {
  return `peer:${peerId}`;
}

interface RoomAuthState {
  hostHash: string;
  clientHash: string;
  currentHostId: string;
  roomExpiresAtMs?: number;
}

type SocketAttachment =
  | {
      role: "host" | "client";
      peerId: string;
      connectedAt: number;
      notifiedOffline?: boolean;
    }
  | (GuestSocketAttachment & { notifiedOffline?: boolean });

async function sha256Hex(input: string): Promise<string> {
  const bytes = textEncoder.encode(input);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function timingSafeEqualHex(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    const mode = relayMode(env);
    if (url.pathname === "/health") {
      return Response.json({
        status: mode === "disabled" ? "disabled" : "ok",
        mode,
        service: "hypergravity-wormhole",
        version: "0.1.0",
        apns_configured: isApnsConfigured(env),
      }, { headers: { "Cache-Control": "no-store" } });
    }
    if (mode === "disabled") return paused();

    if (url.pathname === GUEST_VIEWER_PATH) {
      return serveGuestViewer(request, url);
    }

    // Route: /v1/push/{roomId}
    const pushMatch = url.pathname.match(PUSH_PATH_RE);
    if (pushMatch) {
      if (request.method !== "POST") {
        return new Response("Method Not Allowed", {
          status: 405,
          headers: { Allow: "POST" },
        });
      }
      const roomId = pushMatch[1];
      if (!ROOM_ID_RE.test(roomId)) {
        return new Response("Invalid room ID", { status: 400 });
      }
      const hostAuth = request.headers.get("X-Wormhole-Host-Auth");
      if (!hostAuth || !AUTH_PROOF_RE.test(hostAuth)) {
        return Response.json({ status: "unauthorized" }, { status: 401 });
      }
      const id = env.WORMHOLE_ROOM.idFromName(roomId);
      const stub = env.WORMHOLE_ROOM.get(id);
      return stub.fetch(request);
    }

    // Route: /v1/hooks/{roomId}/{hookId}
    const hooksMatch = url.pathname.match(HOOKS_PATH_RE);
    if (hooksMatch) {
      if (request.method !== "POST") {
        return new Response("Method Not Allowed", {
          status: 405,
          headers: { Allow: "POST" },
        });
      }
      const roomId = hooksMatch[1];
      const id = env.WORMHOLE_ROOM.idFromName(roomId);
      const stub = env.WORMHOLE_ROOM.get(id);
      return stub.fetch(request);
    }

    // Route: /v1/guests/{roomId} (register proof hash) and /v1/guests/{roomId}/{proofHash} (revoke)
    const guestRegisterMatch = url.pathname.match(GUEST_PATH_REGISTER_RE);
    if (guestRegisterMatch) {
      if (request.method !== "POST") {
        return new Response("Method Not Allowed", {
          status: 405,
          headers: { Allow: "POST" },
        });
      }
      const roomId = guestRegisterMatch[1];
      if (!ROOM_ID_RE.test(roomId)) {
        return new Response("Invalid room ID", { status: 400 });
      }
      const hostAuth = request.headers.get("X-Wormhole-Host-Auth");
      if (!hostAuth || !AUTH_PROOF_RE.test(hostAuth)) {
        return Response.json({ status: "unauthorized" }, { status: 401 });
      }
      const id = env.WORMHOLE_ROOM.idFromName(roomId);
      const stub = env.WORMHOLE_ROOM.get(id);
      return stub.fetch(request);
    }

    const guestRevokeMatch = url.pathname.match(GUEST_PATH_REVOKE_RE);
    if (guestRevokeMatch) {
      if (request.method !== "DELETE") {
        return new Response("Method Not Allowed", {
          status: 405,
          headers: { Allow: "DELETE" },
        });
      }
      const roomId = guestRevokeMatch[1];
      if (!ROOM_ID_RE.test(roomId)) {
        return new Response("Invalid room ID", { status: 400 });
      }
      const hostAuth = request.headers.get("X-Wormhole-Host-Auth");
      if (!hostAuth || !AUTH_PROOF_RE.test(hostAuth)) {
        return Response.json({ status: "unauthorized" }, { status: 401 });
      }
      const id = env.WORMHOLE_ROOM.idFromName(roomId);
      const stub = env.WORMHOLE_ROOM.get(id);
      return stub.fetch(request);
    }

    // Route: /v1/wormhole/{roomId}
    const match = url.pathname.match(/^\/v1\/wormhole\/([A-Za-z0-9_-]{16,64})$/);
    if (!match) {
      return new Response("Not Found", { status: 404 });
    }

    const roomId = match[1];
    if (!ROOM_ID_RE.test(roomId)) {
      return new Response("Invalid room ID", { status: 400 });
    }

    if (request.headers.get("Upgrade")?.toLowerCase() !== "websocket") {
      return new Response("Expected WebSocket upgrade", { status: 426 });
    }

    const role = request.headers.get("X-Wormhole-Role") ?? url.searchParams.get("role");
    if (role !== "host" && role !== "client" && role !== "guest") {
      return new Response("Invalid role", { status: 400 });
    }

    if (role === "host") {
      const hostAuth = request.headers.get("X-Wormhole-Host-Auth");
      const clientAuth = request.headers.get("X-Wormhole-Client-Auth");
      if (!hostAuth || !AUTH_PROOF_RE.test(hostAuth)) {
        return new Response("Missing or invalid X-Wormhole-Host-Auth", { status: 401 });
      }
      if (!clientAuth || !AUTH_PROOF_RE.test(clientAuth)) {
        return new Response("Missing or invalid X-Wormhole-Client-Auth", { status: 401 });
      }
      if (hostAuth === clientAuth) {
        return new Response("Host and client proofs must be distinct", { status: 401 });
      }
      const hostPub = parseHostPublicKey(request.headers.get("X-Wormhole-Host-Pub"));
      if (!hostPub.ok) {
        return new Response("Invalid X-Wormhole-Host-Pub", { status: 400 });
      }

    } else if (role === "guest") {
      const queryCheck = isGuestQueryAllowed(url);
      if (!queryCheck.ok) {
        return new Response(queryCheck.reason, { status: 400 });
      }
      if (hasGuestAuthHeaders(request.headers)) {
        return new Response("Guest auth must be sent in the first frame", { status: 400 });
      }
    } else {
      const clientAuth = request.headers.get("X-Wormhole-Auth");
      if (!clientAuth || !AUTH_PROOF_RE.test(clientAuth)) {
        return new Response("Missing or invalid X-Wormhole-Auth", { status: 401 });
      }
    }

    const id = env.WORMHOLE_ROOM.idFromName(roomId);
    const stub = env.WORMHOLE_ROOM.get(id);
    return stub.fetch(request);
  },
};

export class WormholeRoom implements DurableObject {
  private readonly state: DurableObjectState;
  private readonly env: Env;
  private roomStateCache: RoomAuthState | null = null;
  private guestProofsCache: GuestProofMap | null = null;
  private guestRateCache: GuestRateMap | null = null;
  private scheduledAlarmMs: number | null = null;
  private readonly lastActivity = new Map<string, number>();
  private sinkSnapshot: {
    keyP8: string | undefined;
    keyId: string | undefined;
    teamId: string | undefined;
    bundleId: string | undefined;
    mockUrl: string | undefined;
    sink: ApnsSink | null;
  } | null = null;

  constructor(state: DurableObjectState, env: Env) {
    this.state = state;
    this.env = env;
    if (relayMode(env) === "disabled") {
      this.state.setWebSocketAutoResponse();
      for (const socket of state.getWebSockets()) closeForPause(socket);
      return;
    }
    // Answer 25s keepalive pings without waking the Durable Object from hibernation.
    this.state.setWebSocketAutoResponse(
      new WebSocketRequestResponsePair(
        '{"type":"wormhole_ping"}',
        '{"type":"wormhole_pong"}'
      )
    );
  }

  async fetch(request: Request): Promise<Response> {
    if (relayMode(this.env) === "disabled") return paused();
    const url = new URL(request.url);
    if (PUSH_PATH_RE.test(url.pathname)) {
      if (request.method !== "POST") {
        return new Response("Method Not Allowed", {
          status: 405,
          headers: { Allow: "POST" },
        });
      }
      return this.handlePush(request);
    }

    const hooksMatch = url.pathname.match(HOOKS_PATH_RE);
    if (hooksMatch) {
      if (request.method !== "POST") {
        return new Response("Method Not Allowed", {
          status: 405,
          headers: { Allow: "POST" },
        });
      }
      return this.handleHook(request, hooksMatch[2]);
    }

    if (GUEST_PATH_REGISTER_RE.test(url.pathname)) {
      if (request.method !== "POST") {
        return new Response("Method Not Allowed", {
          status: 405,
          headers: { Allow: "POST" },
        });
      }
      return this.handleGuestRegister(request);
    }

    const guestRevokeMatch = url.pathname.match(GUEST_PATH_REVOKE_RE);
    if (guestRevokeMatch) {
      if (request.method !== "DELETE") {
        return new Response("Method Not Allowed", {
          status: 405,
          headers: { Allow: "DELETE" },
        });
      }
      return this.handleGuestRevoke(request, guestRevokeMatch[2]);
    }

    const role = (request.headers.get("X-Wormhole-Role") ??
      url.searchParams.get("role")) as "host" | "client" | "guest";

    if (role === "host") {
      return this.handleHostConnect(request);
    }
    if (role === "guest") {
      return this.handleGuestConnect(request);
    }
    return this.handleClientConnect(request);
  }

  private async handlePush(request: Request): Promise<Response> {
    const hostAuth = request.headers.get("X-Wormhole-Host-Auth") ?? "";
    if (!AUTH_PROOF_RE.test(hostAuth)) {
      return Response.json({ status: "unauthorized" }, { status: 401 });
    }

    const existing = await this.getRoomState();
    if (!existing) {
      return Response.json({ status: "room_not_ready" }, { status: 404 });
    }

    const providedHostHash = await sha256Hex(hostAuth);
    if (!timingSafeEqualHex(existing.hostHash, providedHostHash)) {
      return Response.json({ status: "forbidden" }, { status: 403 });
    }

    const parsed = await readPushRequest(request);
    if (!parsed.ok) {
      return Response.json({ status: parsed.error }, { status: parsed.status });
    }

    const sink = this.getApnsSink();
    if (!sink) {
      return Response.json({ status: "not_configured" }, { status: 503 });
    }

    const retryAfterSeconds = await this.consumePushQuota(Date.now());
    if (retryAfterSeconds !== null) {
      return Response.json(
        { status: "rate_limited" },
        { status: 429, headers: { "Retry-After": String(retryAfterSeconds) } }
      );
    }

    const result = await sink.send(parsed.value);
    return Response.json(result.body, { status: result.status });
  }

  private async consumePushQuota(nowMs: number): Promise<number | null> {
    const windowStart = nowMs - PUSH_RATE_WINDOW_MS;
    const stored = (await this.state.storage.get<number[]>(PUSH_RATE_STORAGE_KEY)) ?? [];
    const active = stored.filter((ts) => ts > windowStart);
    if (active.length >= PUSH_RATE_LIMIT_PER_MIN) {
      let oldest = active[0];
      for (let i = 1; i < active.length; i++) {
        if (active[i] < oldest) oldest = active[i];
      }
      const waitMs = oldest + PUSH_RATE_WINDOW_MS - nowMs;
      return Math.max(1, Math.ceil(waitMs / 1000));
    }
    active.push(nowMs);
    await this.state.storage.put(PUSH_RATE_STORAGE_KEY, active);
    return null;
  }

  private getApnsSink(): ApnsSink | null {
    const snap = this.sinkSnapshot;
    if (
      snap &&
      snap.keyP8 === this.env.APNS_KEY_P8 &&
      snap.keyId === this.env.APNS_KEY_ID &&
      snap.teamId === this.env.APNS_TEAM_ID &&
      snap.bundleId === this.env.APNS_BUNDLE_ID &&
      snap.mockUrl === this.env.APNS_MOCK_URL
    ) {
      return snap.sink;
    }
    const sink = selectApnsSink(this.env);
    this.sinkSnapshot = {
      keyP8: this.env.APNS_KEY_P8,
      keyId: this.env.APNS_KEY_ID,
      teamId: this.env.APNS_TEAM_ID,
      bundleId: this.env.APNS_BUNDLE_ID,
      mockUrl: this.env.APNS_MOCK_URL,
      sink,
    };
    return sink;
  }

  private async resolveActiveHook(
    hookId: string
  ): Promise<
    | { ok: true; currentHostId: string; keyB64: string; keyBytes: Uint8Array<ArrayBuffer> }
    | { ok: false; response: Response }
  > {
    const existing = await this.getRoomState();
    if (!existing) {
      return { ok: false, response: Response.json({ status: "hook_not_found" }, { status: 404 }) };
    }
    const hookState = await readHooksState(this.state.storage);
    if (!hookState.hookIds.includes(hookId)) {
      return { ok: false, response: Response.json({ status: "hook_not_found" }, { status: 404 }) };
    }
    if (hookState.paused) {
      return { ok: false, response: Response.json({ status: "rules_paused" }, { status: 503 }) };
    }
    const hostPub = parseHostPublicKey(hookState.hostPub);
    if (!hostPub.ok || !hostPub.keyB64 || !hostPub.bytes) {
      return {
        ok: false,
        response: Response.json({ status: "host_key_missing" }, { status: 503 }),
      };
    }
    return {
      ok: true,
      currentHostId: existing.currentHostId,
      keyB64: hostPub.keyB64,
      keyBytes: hostPub.bytes,
    };
  }

  private async handleHook(request: Request, hookId: string): Promise<Response> {
    const initial = await this.resolveActiveHook(hookId);
    if (!initial.ok) {
      return initial.response;
    }

    const arrivalNowMs = Date.now();
    const delivery = extractDeliveryMeta(request.headers);
    if (!delivery.ok) {
      return Response.json({ status: delivery.error }, { status: delivery.status });
    }
    if (delivery.value.mode === "hmac_v1") {
      const ts = validateHmacTimestamp(request.headers, arrivalNowMs);
      if (!ts.ok) {
        return Response.json({ status: ts.error }, { status: ts.status });
      }
    }

    const allowlisted = extractAllowlistedHeaders(request.headers.entries());
    if (!allowlisted.ok) {
      return Response.json({ status: allowlisted.error }, { status: allowlisted.status });
    }

    const body = await readHookBody(request);
    if (!body.ok) {
      return Response.json({ status: body.error }, { status: body.status });
    }

    const acceptNowMs = Date.now();
    const bodyB64 = base64Encode(body.value);
    const receivedAt = new Date(acceptNowMs).toISOString();

    for (let attempt = 0; attempt < 2; attempt++) {
      // Re-read after streaming or crypto yields so reconnect, pause, removal, or key rotation wins.
      const beforeSeal = await this.resolveActiveHook(hookId);
      if (!beforeSeal.ok) {
        return beforeSeal.response;
      }

      const preRate = await checkHookQuota(this.state.storage, hookId, acceptNowMs);
      if (preRate !== null) {
        return Response.json(
          { status: "rate_limited" },
          { status: 429, headers: { "Retry-After": String(preRate) } }
        );
      }

      if (!this.getCurrentOpenHost(beforeSeal.currentHostId)) {
        const queueRetryAfter = await checkHookQueueSpace(this.state.storage, acceptNowMs);
        if (queueRetryAfter !== null) {
          return Response.json(
            { status: "queue_full" },
            { status: 429, headers: { "Retry-After": String(queueRetryAfter) } }
          );
        }
      }

      let box: string;
      try {
        box = await sealHookEnvelope(
          {
            hook_id: hookId,
            delivery_id: delivery.value.deliveryId,
            received_at: receivedAt,
            headers: allowlisted.value,
            body_b64: bodyB64,
          },
          beforeSeal.keyBytes
        );
      } catch {
        return Response.json({ status: "host_key_missing" }, { status: 503 });
      }

      const afterSeal = await this.resolveActiveHook(hookId);
      if (!afterSeal.ok) {
        return afterSeal.response;
      }
      if (afterSeal.keyB64 !== beforeSeal.keyB64) {
        if (attempt === 0) {
          continue;
        }
        return Response.json({ status: "host_key_changed" }, { status: 503 });
      }

      if (!this.getCurrentOpenHost(afterSeal.currentHostId)) {
        const queueRetryAfter = await checkHookQueueSpace(this.state.storage, acceptNowMs);
        if (queueRetryAfter !== null) {
          return Response.json(
            { status: "queue_full" },
            { status: 429, headers: { "Retry-After": String(queueRetryAfter) } }
          );
        }
      }

      const rateRetryAfter = await consumeHookQuota(this.state.storage, hookId, acceptNowMs);
      if (rateRetryAfter !== null) {
        return Response.json(
          { status: "rate_limited" },
          { status: 429, headers: { "Retry-After": String(rateRetryAfter) } }
        );
      }

      const latestRoom = await this.getRoomState();
      const currentHost = latestRoom ? this.getCurrentOpenHost(latestRoom.currentHostId) : null;
      if (currentHost) {
        const frame: HookFrame = {
          type: "wormhole_hook",
          delivery_id: delivery.value.deliveryId,
          box,
        };
        if (this.trySend(currentHost, JSON.stringify(frame))) {
          return Response.json(
            { status: "forwarded", delivery_id: delivery.value.deliveryId },
            { status: 200 }
          );
        }
      }

      const enqueued = await enqueueHookEnvelope(
        this.state.storage,
        {
          hookId,
          deliveryId: delivery.value.deliveryId,
          box,
          hostPub: beforeSeal.keyB64,
        },
        acceptNowMs
      );
      if (enqueued.ok) {
        return Response.json(
          { status: "queued", delivery_id: delivery.value.deliveryId },
          { status: 202 }
        );
      }
      await refundHookQuota(this.state.storage, hookId, acceptNowMs);
      if (enqueued.error === "host_key_changed" && attempt === 0) {
        continue;
      }
      const headers =
        enqueued.retryAfter !== undefined
          ? { "Retry-After": String(enqueued.retryAfter) }
          : undefined;
      return Response.json({ status: enqueued.error }, { status: enqueued.status, headers });
    }

    return Response.json({ status: "host_key_changed" }, { status: 503 });
  }

  private async flushQueuedHooks(
    hostWs: WebSocket,
    hostPub: string,
    hookIds: string[],
    paused: boolean
  ): Promise<void> {
    if (paused || hookIds.length === 0) {
      return;
    }
    await flushHookQueue(
      this.state.storage,
      hostPub,
      new Set(hookIds),
      (frame) => this.trySend(hostWs, frame)
    );
  }

  private async handleHostConnect(request: Request): Promise<Response> {
    const hostAuth = request.headers.get("X-Wormhole-Host-Auth") ?? "";
    const clientAuth = request.headers.get("X-Wormhole-Client-Auth") ?? "";
    if (!AUTH_PROOF_RE.test(hostAuth) || !AUTH_PROOF_RE.test(clientAuth) || hostAuth === clientAuth) {
      return new Response("Missing or invalid host auth headers", { status: 401 });
    }
    const hostPub = await validateHostPublicKey(request.headers.get("X-Wormhole-Host-Pub"));
    if (!hostPub.ok) {
      return new Response("Invalid X-Wormhole-Host-Pub", { status: 400 });
    }

    const [providedHostHash, providedClientHash] = await Promise.all([
      sha256Hex(hostAuth),
      sha256Hex(clientAuth),
    ]);

    const existing = await this.getRoomState();
    if (existing) {
      const hostOk = timingSafeEqualHex(existing.hostHash, providedHostHash);
      const clientOk = timingSafeEqualHex(existing.clientHash, providedClientHash);
      if (!hostOk || !clientOk) {
        return new Response("Unauthorized for room", { status: 403 });
      }
    } else {
      // Existing rooms must still match both proofs. Never enroll a new
      // computer or write its room metadata while registration is closed.
      // 403 is reserved for bad credentials. A paused registration can retry.
      if (relayMode(this.env) !== "public") return paused("registration_closed");
      const legacyHash = await this.state.storage.get<string>(LEGACY_AUTH_HASH_STORAGE_KEY);
      if (legacyHash) {
        return new Response("Legacy room requires rotation for Wormhole v2", { status: 403 });
      }
    }

    const peerId = crypto.randomUUID();
    const now = Date.now();

    // Persist host/client hashes and active host ID atomically before accepting socket.
    const roomExpiresAtMs = now + ROOM_EXPIRY_MS;
    await this.putRoomState({
      hostHash: providedHostHash,
      clientHash: providedClientHash,
      currentHostId: peerId,
      roomExpiresAtMs,
    });
    await this.scheduleNextAlarm(now, roomExpiresAtMs);

    // Supersede any previous host connection with dedicated code 4009.
    for (const oldHost of this.state.getWebSockets(HOST_TAG)) {
      try {
        oldHost.close(4009, "Host superseded");
      } catch {
        // ignore
      }
    }

    // Close all existing client and guest sockets with 1012 so they run a fresh handshake.
    for (const existingClient of this.state.getWebSockets(CLIENT_TAG)) {
      try {
        existingClient.close(1012, "Host reconnected");
      } catch {
        // ignore
      }
    }
    for (const existingGuest of this.state.getWebSockets(GUEST_TAG)) {
      try {
        existingGuest.close(1012, "Host reconnected");
      } catch {
        // ignore
      }
    }
    this.lastActivity.clear();

    const pair = new WebSocketPair();
    const clientSide = pair[0];
    const serverSide = pair[1];

    const attachment: SocketAttachment = { role: "host", peerId, connectedAt: now };
    serverSide.serializeAttachment(attachment);
    this.state.acceptWebSocket(serverSide, [HOST_TAG, peerTag(peerId)]);

    // Wait for wormhole_hooks on this connection before flushing queued envelopes.
    await updateHostPub(this.state.storage, hostPub.keyB64);

    return new Response(null, { status: 101, webSocket: clientSide });
  }

  private async handleClientConnect(request: Request): Promise<Response> {
    const clientAuth = request.headers.get("X-Wormhole-Auth") ?? "";
    if (!AUTH_PROOF_RE.test(clientAuth)) {
      return new Response("Missing or invalid X-Wormhole-Auth", { status: 401 });
    }

    const existing = await this.getRoomState();
    if (!existing) {
      return new Response("Host offline", { status: 503 });
    }

    const providedClientHash = await sha256Hex(clientAuth);
    if (!timingSafeEqualHex(existing.clientHash, providedClientHash)) {
      return new Response("Unauthorized for room", { status: 403 });
    }

    const currentHost = this.getCurrentOpenHost(existing.currentHostId);

    // Evict least-recently-active open client(s) instead of returning 429 when full.
    const openClients = this.getOpenSockets(CLIENT_TAG);
    while (openClients.length >= MAX_CLIENTS_PER_ROOM) {
      let oldestIdx = 0;
      let oldestTs = this.getSocketActivityMs(openClients[0]);
      for (let i = 1; i < openClients.length; i++) {
        const ts = this.getSocketActivityMs(openClients[i]);
        if (ts < oldestTs) {
          oldestTs = ts;
          oldestIdx = i;
        }
      }
      const [evicted] = openClients.splice(oldestIdx, 1);
      const evictedMeta = evicted.deserializeAttachment() as SocketAttachment | null;
      if (evictedMeta && evictedMeta.role === "client") {
        try {
          evicted.serializeAttachment({ ...evictedMeta, notifiedOffline: true });
        } catch {
          // ignore
        }
      }
      try {
        evicted.close(1012, "Evicted by newer client");
      } catch {
        // ignore
      }
      if (evictedMeta) {
        this.lastActivity.delete(evictedMeta.peerId);
        if (currentHost) {
          this.safeSend(
            currentHost,
            JSON.stringify({
              type: "wormhole_peer",
              role: "client",
              online: false,
              peer_id: evictedMeta.peerId,
            })
          );
        }
      }
    }

    const peerId = crypto.randomUUID();
    const now = Date.now();

    const pair = new WebSocketPair();
    const clientSide = pair[0];
    const serverSide = pair[1];

    const attachment: SocketAttachment = { role: "client", peerId, connectedAt: now };
    serverSide.serializeAttachment(attachment);
    this.state.acceptWebSocket(serverSide, [CLIENT_TAG, peerTag(peerId)]);
    this.lastActivity.set(peerId, now);

    // Inform client of current host presence and notify active host of new client.
    this.safeSend(
      serverSide,
      JSON.stringify({
        type: "wormhole_peer",
        role: "host",
        online: currentHost !== null,
      })
    );
    if (currentHost) {
      this.safeSend(
        currentHost,
        JSON.stringify({
          type: "wormhole_peer",
          role: "client",
          online: true,
          peer_id: peerId,
        })
      );
    }

    return new Response(null, { status: 101, webSocket: clientSide });
  }

  private async authorizeHostHttp(
    request: Request
  ): Promise<{ ok: true; roomState: RoomAuthState } | { ok: false; response: Response }> {
    const hostAuth = request.headers.get("X-Wormhole-Host-Auth") ?? "";
    if (!AUTH_PROOF_RE.test(hostAuth)) {
      return {
        ok: false,
        response: Response.json({ status: "unauthorized" }, { status: 401 }),
      };
    }

    const existing = await this.getRoomState();
    if (!existing) {
      return {
        ok: false,
        response: Response.json({ status: "room_not_ready" }, { status: 404 }),
      };
    }

    const providedHostHash = await sha256Hex(hostAuth);
    if (!timingSafeEqualHex(existing.hostHash, providedHostHash)) {
      return {
        ok: false,
        response: Response.json({ status: "forbidden" }, { status: 403 }),
      };
    }

    return { ok: true, roomState: existing };
  }

  private async handleGuestRegister(request: Request): Promise<Response> {
    const auth = await this.authorizeHostHttp(request);
    if (!auth.ok) {
      return auth.response;
    }

    const nowMs = Date.now();
    const parsed = await readGuestRegisterRequest(request, nowMs);
    if (!parsed.ok) {
      return Response.json({ status: parsed.error }, { status: parsed.status });
    }

    const active = await this.getGuestProofs(nowMs);
    const currentHost = this.getCurrentOpenHost(auth.roomState.currentHostId);
    this.sweepGuestSockets(nowMs, active, currentHost);

    const { proofHash, expiresAt, expiresAtMs } = parsed.value;
    const isExisting = Object.prototype.hasOwnProperty.call(active, proofHash);
    if (!isExisting && Object.keys(active).length >= MAX_GUEST_PROOFS_PER_ROOM) {
      return Response.json({ status: "too_many_guests" }, { status: 429 });
    }

    const next: GuestProofMap = { ...active, [proofHash]: expiresAtMs };
    await this.putGuestProofs(next);
    return Response.json({
      status: "registered",
      proof_hash: proofHash,
      expires_at: expiresAt,
    });
  }

  private async handleGuestRevoke(request: Request, rawProofHash: string): Promise<Response> {
    const auth = await this.authorizeHostHttp(request);
    if (!auth.ok) {
      return auth.response;
    }

    if (!GUEST_PROOF_HASH_RE.test(rawProofHash)) {
      return Response.json({ status: "invalid_proof_hash" }, { status: 400 });
    }

    const nowMs = Date.now();
    const normalizedHash = rawProofHash.toLowerCase();
    const active = await this.getGuestProofs(nowMs);
    const { next, removed } = removeGuestProof(active, normalizedHash, timingSafeEqualHex);
    if (removed) {
      await this.putGuestProofs(next);
    }

    const currentRates = await this.loadGuestRates();
    const prunedRates = pruneGuestRateMap(currentRates, next, nowMs);
    this.guestRateCache = prunedRates.active;
    if (prunedRates.changed) {
      await this.state.storage.put(GUEST_RATE_STORAGE_KEY, prunedRates.active);
    }

    const currentHost = this.getCurrentOpenHost(auth.roomState.currentHostId);
    const disconnected = this.closeGuestSocketsByHash(normalizedHash, currentHost);
    this.sweepGuestSockets(nowMs, next, currentHost);

    return Response.json({
      status: "revoked",
      proof_hash: normalizedHash,
      revoked: removed,
      disconnected,
    });
  }

  private async handleGuestConnect(request: Request): Promise<Response> {
    const url = new URL(request.url);
    const queryCheck = isGuestQueryAllowed(url);
    if (!queryCheck.ok) {
      return new Response(queryCheck.reason, { status: 400 });
    }
    if (hasGuestAuthHeaders(request.headers)) {
      return new Response("Guest auth must be sent in the first frame", { status: 400 });
    }

    const existing = await this.getRoomState();
    if (!existing) {
      return new Response("Host offline", { status: 503 });
    }

    const now = Date.now();
    let roomExpiresAtMs = existing.roomExpiresAtMs;
    if (roomExpiresAtMs === undefined) {
      // Legacy rooms created before roomExpiresAtMs must not expire on the short auth sweep alarm.
      roomExpiresAtMs = now + ROOM_EXPIRY_MS;
      await this.putRoomState({ ...existing, roomExpiresAtMs });
    }
    const activeProofs = await this.getGuestProofs(now);
    const currentHost = this.getCurrentOpenHost(existing.currentHostId);
    const openGuests = this.sweepGuestSockets(now, activeProofs, currentHost);
    const authenticatedGuests: WebSocket[] = [];
    const pendingGuests: Array<{ ws: WebSocket; connectedAt: number }> = [];
    for (const sock of openGuests) {
      const meta = sock.deserializeAttachment() as SocketAttachment | null;
      if (!meta || meta.role !== "guest") continue;
      if (meta.authenticated) {
        authenticatedGuests.push(sock);
      } else {
        pendingGuests.push({ ws: sock, connectedAt: meta.connectedAt });
      }
    }
    // Count MAX_GUESTS_PER_ROOM on authenticated guests only so unauthenticated sockets cannot lock them out.
    if (authenticatedGuests.length >= MAX_GUESTS_PER_ROOM) {
      return new Response("Guest pool full", { status: 429 });
    }
    // Keep pending unauthenticated sockets in a separate bounded pool, evicting oldest first.
    if (pendingGuests.length >= MAX_PENDING_GUESTS_PER_ROOM) {
      pendingGuests.sort((a, b) => a.connectedAt - b.connectedAt);
      const evictCount = pendingGuests.length - MAX_PENDING_GUESTS_PER_ROOM + 1;
      for (let i = 0; i < evictCount; i++) {
        try {
          pendingGuests[i].ws.close(1012, "Evicted by newer pending guest");
        } catch {
          // ignore
        }
      }
    }

    const peerId = crypto.randomUUID();
    const pair = new WebSocketPair();
    const clientSide = pair[0];
    const serverSide = pair[1];

    const attachment: GuestSocketAttachment = {
      role: "guest",
      peerId,
      connectedAt: now,
      authenticated: false,
      proofHash: null,
    };
    serverSide.serializeAttachment(attachment);
    this.state.acceptWebSocket(serverSide, [GUEST_TAG, peerTag(peerId)]);
    await this.scheduleNextAlarm(now, roomExpiresAtMs);

    return new Response(null, { status: 101, webSocket: clientSide });
  }

  private async handleGuestMessage(
    ws: WebSocket,
    meta: GuestSocketAttachment,
    message: string | ArrayBuffer,
    roomState: RoomAuthState | null
  ): Promise<void> {
    const maxBytes = meta.authenticated ? MAX_GUEST_FRAME_BYTES : MAX_GUEST_AUTH_FRAME_BYTES;
    if (typeof message === "string" && message.length > maxBytes) {
      ws.close(1009, "Frame too large");
      return;
    }
    const incomingBytes =
      typeof message === "string" ? utf8ByteLength(message) : message.byteLength;
    if (incomingBytes > maxBytes) {
      ws.close(1009, "Frame too large");
      return;
    }
    if (typeof message !== "string") {
      ws.close(1003, "Expected JSON envelope");
      return;
    }

    const now = Date.now();
    if (!meta.authenticated) {
      if (now - meta.connectedAt >= GUEST_AUTH_TIMEOUT_MS) {
        ws.close(4401, "Guest auth timeout");
        return;
      }
      const parsedAuth = parseGuestAuthFrame(message);
      if (!parsedAuth.ok) {
        if (parsedAuth.error === "too_large") {
          ws.close(1009, "Frame too large");
          return;
        }
        this.safeSend(ws, JSON.stringify({ type: "wormhole_error", error: "unauthorized" }));
        ws.close(4401, "Unauthorized");
        return;
      }
      const candidateHash = await sha256Hex(parsedAuth.guestProof);
      const proofs = await this.getGuestProofs(now);
      const latestRoomState = await this.getRoomState();
      if (ws.readyState !== WebSocket.OPEN) {
        return;
      }
      // Re-read attachment after awaits so concurrent guest_auth frames cannot double-auth or close as pool_full.
      const latestMeta = ws.deserializeAttachment() as SocketAttachment | null;
      if (!latestMeta || latestMeta.role !== "guest") {
        return;
      }
      if (latestMeta.authenticated) {
        ws.close(1008, "Unexpected auth frame");
        return;
      }
      const matched = findMatchingGuestProof(
        proofs,
        candidateHash,
        Date.now(),
        timingSafeEqualHex
      );
      if (!matched) {
        this.safeSend(ws, JSON.stringify({ type: "wormhole_error", error: "unauthorized" }));
        ws.close(4401, "Unauthorized");
        return;
      }
      if (this.getOpenAuthenticatedGuests().length >= MAX_GUESTS_PER_ROOM) {
        this.safeSend(ws, JSON.stringify({ type: "wormhole_error", error: "pool_full" }));
        ws.close(1013, "Guest pool full");
        return;
      }
      const nextMeta: GuestSocketAttachment = {
        role: "guest",
        peerId: meta.peerId,
        connectedAt: meta.connectedAt,
        authenticated: true,
        proofHash: matched.proofHash,
      };
      ws.serializeAttachment(nextMeta);
      const currentHost = latestRoomState
        ? this.getCurrentOpenHost(latestRoomState.currentHostId)
        : null;
      this.safeSend(
        ws,
        JSON.stringify({
          type: "wormhole_auth",
          status: "ok",
          peer_id: meta.peerId,
          host_online: currentHost !== null,
        })
      );
      this.safeSend(
        ws,
        JSON.stringify({
          type: "wormhole_peer",
          role: "host",
          online: currentHost !== null,
        })
      );
      if (currentHost) {
        this.safeSend(
          currentHost,
          JSON.stringify({
            type: "wormhole_peer",
            role: "guest",
            online: true,
            peer_id: meta.peerId,
          })
        );
      }
      return;
    }

    if (message === '{"type":"wormhole_ping"}') {
      this.safeSend(ws, '{"type":"wormhole_pong"}');
      return;
    }

    // Never forward an auth frame to the host, so guest_proof stays off the host wire.
    if (isGuestAuthEnvelope(message)) {
      ws.close(1008, "Unexpected auth frame");
      return;
    }

    // Reject before stringifying when even the unescaped wrapper exceeds the guest frame cap.
    // Wrapper: {"type":"wormhole_frame","role":"guest","peer_id":"","envelope":""} (68 bytes).
    if (68 + meta.peerId.length + incomingBytes > MAX_GUEST_FRAME_BYTES) {
      ws.close(1009, "Frame too large");
      return;
    }
    // Check wrapped size before charging rate limit so framing or escaping never spends quota.
    const routed = JSON.stringify({
      type: "wormhole_frame",
      role: "guest",
      peer_id: meta.peerId,
      envelope: message,
    });
    if (utf8ByteLength(routed) > MAX_GUEST_FRAME_BYTES) {
      ws.close(1009, "Frame too large");
      return;
    }

    const proofs = await this.getGuestProofs(now);
    if (ws.readyState !== WebSocket.OPEN) {
      return;
    }
    const stillValid =
      meta.proofHash !== null &&
      findMatchingGuestProof(proofs, meta.proofHash, Date.now(), timingSafeEqualHex) !== null;
    if (!stillValid || meta.proofHash === null) {
      const currentHost = roomState ? this.getCurrentOpenHost(roomState.currentHostId) : null;
      this.closeGuestSocket(ws, meta, 4401, "Guest revoked", currentHost);
      return;
    }

    if (!(await this.consumeGuestQuota(meta.proofHash, proofs, Date.now()))) {
      this.safeSend(ws, JSON.stringify({ type: "wormhole_error", error: "rate_limited" }));
      ws.close(1008, "Rate limited");
      return;
    }

    const host = roomState ? this.getCurrentOpenHost(roomState.currentHostId) : null;
    if (!host) {
      this.safeSend(
        ws,
        JSON.stringify({ type: "wormhole_peer", role: "host", online: false })
      );
      return;
    }

    this.safeSend(host, routed);
  }

  async webSocketMessage(ws: WebSocket, message: string | ArrayBuffer): Promise<void> {
    if (relayMode(this.env) === "disabled") return closeForPause(ws);
    const meta = ws.deserializeAttachment() as SocketAttachment | null;
    if (!meta) {
      ws.close(1008, "Missing session metadata");
      return;
    }

    if (meta.role === "guest") {
      const roomState = await this.getRoomState();
      await this.handleGuestMessage(ws, meta, message, roomState);
      return;
    }

    if (typeof message === "string" && message.length > MAX_FRAME_BYTES) {
      ws.close(1009, "Frame too large");
      return;
    }
    const incomingBytes =
      typeof message === "string" ? utf8ByteLength(message) : message.byteLength;
    if (incomingBytes > MAX_FRAME_BYTES) {
      ws.close(1009, "Frame too large");
      return;
    }

    // Fallback ping handler (normal pings are answered via auto-response without waking DO).
    if (typeof message === "string" && message === '{"type":"wormhole_ping"}') {
      this.safeSend(ws, '{"type":"wormhole_pong"}');
      return;
    }

    if (typeof message !== "string") {
      ws.close(1003, "Expected JSON envelope");
      return;
    }

    const roomState = await this.getRoomState();

    if (meta.role === "client") {
      this.lastActivity.set(meta.peerId, Date.now());
      const host = roomState ? this.getCurrentOpenHost(roomState.currentHostId) : null;
      if (!host) {
        this.safeSend(
          ws,
          JSON.stringify({ type: "wormhole_peer", role: "host", online: false })
        );
        return;
      }

      // Reject before stringifying when even the unescaped wrapper exceeds the host's max_size.
      // Wrapper: {"type":"wormhole_frame","peer_id":"","envelope":""} (53 bytes).
      if (53 + meta.peerId.length + incomingBytes > MAX_HOST_FRAME_BYTES) {
        ws.close(1009, "Frame too large");
        return;
      }
      const routed = JSON.stringify({
        type: "wormhole_frame",
        peer_id: meta.peerId,
        envelope: message,
      });
      if (utf8ByteLength(routed) > MAX_HOST_FRAME_BYTES) {
        ws.close(1009, "Frame too large");
        return;
      }
      this.safeSend(host, routed);
      return;
    }

    // Host -> Client unicast routing: verify sender is the active currentHostId.
    if (!roomState || meta.peerId !== roomState.currentHostId) {
      try {
        ws.close(4009, "Host superseded");
      } catch {
        // ignore
      }
      return;
    }

    let parsed: { type?: unknown; peer_id?: unknown; envelope?: unknown; hook_ids?: unknown; paused?: unknown };
    try {
      parsed = JSON.parse(message);
    } catch {
      return;
    }
    if (!parsed || typeof parsed !== "object") {
      return;
    }
    if (parsed.type === "wormhole_hooks") {
      const control = parseWormholeHooksControl(parsed);
      if (!control) {
        return;
      }
      const hookState = await updateHooksConfig(
        this.state.storage,
        control.hookIds,
        control.paused
      );
      if (hookState.hostPub) {
        await this.flushQueuedHooks(
          ws,
          hookState.hostPub,
          hookState.hookIds,
          hookState.paused
        );
      }
      return;
    }
    if (parsed.type !== "wormhole_frame" || typeof parsed.envelope !== "string") {
      return;
    }

    // Require a non-empty canonical UUID target; NEVER broadcast on missing/empty peer_id.
    if (typeof parsed.peer_id !== "string" || !UUID_RE.test(parsed.peer_id)) {
      return;
    }

    if (parsed.envelope.length > MAX_FRAME_BYTES || utf8ByteLength(parsed.envelope) > MAX_FRAME_BYTES) {
      ws.close(1009, "Frame too large");
      return;
    }

    const targetPeerId = parsed.peer_id;
    const targets = this.getOpenSockets(peerTag(targetPeerId)).filter((candidate) => {
      const candidateMeta = candidate.deserializeAttachment() as SocketAttachment | null;
      if (!candidateMeta || candidateMeta.peerId !== targetPeerId) {
        return false;
      }
      if (candidateMeta.role === "client") {
        return true;
      }
      return candidateMeta.role === "guest" && candidateMeta.authenticated;
    });
    if (targets.length === 1) {
      const target = targets[0];
      const targetMeta = target.deserializeAttachment() as SocketAttachment | null;
      if (targetMeta?.role === "guest") {
        if (parsed.envelope.length > MAX_GUEST_FRAME_BYTES || utf8ByteLength(parsed.envelope) > MAX_GUEST_FRAME_BYTES) {
          this.closeGuestSocket(target, targetMeta, 1009, "Frame too large", ws);
          return;
        }
        const proofs = await this.getGuestProofs(Date.now());
        if (target.readyState !== WebSocket.OPEN) {
          return;
        }
        const stillValid =
          targetMeta.proofHash !== null &&
          findMatchingGuestProof(proofs, targetMeta.proofHash, Date.now(), timingSafeEqualHex) !==
            null;
        if (!stillValid) {
          this.closeGuestSocket(target, targetMeta, 4401, "Guest revoked", ws);
          return;
        }
      }
      this.safeSend(target, parsed.envelope);
    }
  }

  async webSocketClose(ws: WebSocket): Promise<void> {
    // Explicitly acknowledge a peer close even on runtimes without an auto-reply.
    try {
      ws.close(1000, "Closed");
    } finally {
      await this.handleDisconnect(ws);
    }
  }

  async webSocketError(ws: WebSocket): Promise<void> {
    await this.handleDisconnect(ws);
  }

  async alarm(): Promise<void> {
    this.scheduledAlarmMs = null;
    const now = Date.now();
    const roomState = await this.getRoomState();
    const activeProofs = await this.getGuestProofs(now);
    const currentHost = roomState ? this.getCurrentOpenHost(roomState.currentHostId) : null;
    this.sweepGuestSockets(now, activeProofs, currentHost);

    const openHosts = this.getOpenSockets(HOST_TAG);
    if (openHosts.length > 0) {
      // Room is still actively hosted; slide expiry only when halfway elapsed to avoid churn on guest sweeps.
      let roomExpiresAtMs = roomState?.roomExpiresAtMs;
      if (
        roomState &&
        (roomExpiresAtMs === undefined || now >= roomExpiresAtMs - ROOM_EXPIRY_MS / 2)
      ) {
        roomExpiresAtMs = now + ROOM_EXPIRY_MS;
        await this.putRoomState({ ...roomState, roomExpiresAtMs });
      }
      await this.scheduleNextAlarm(now, roomExpiresAtMs ?? now + ROOM_EXPIRY_MS);
      return;
    }

    const roomExpiresAtMs = roomState?.roomExpiresAtMs ?? 0;
    if (roomState && now < roomExpiresAtMs) {
      // Early wakeup for a guest auth timeout sweep; keep the existing room expiry deadline.
      await this.scheduleNextAlarm(now, roomExpiresAtMs);
      return;
    }

    for (const client of this.state.getWebSockets(CLIENT_TAG)) {
      try {
        client.close(1001, "Room expired");
      } catch {
        // ignore
      }
    }
    for (const guest of this.state.getWebSockets(GUEST_TAG)) {
      try {
        guest.close(1001, "Room expired");
      } catch {
        // ignore
      }
    }
    this.roomStateCache = null;
    this.guestProofsCache = null;
    this.guestRateCache = null;
    this.scheduledAlarmMs = null;
    this.lastActivity.clear();
    await this.state.storage.deleteAll();
  }

  private async handleDisconnect(ws: WebSocket): Promise<void> {
    const meta = ws.deserializeAttachment() as SocketAttachment | null;
    if (!meta) return;

    const roomState = await this.getRoomState();
    if (meta.role === "host") {
      // Only announce offline when the current active host disconnects.
      if (roomState && roomState.currentHostId === meta.peerId) {
        const otherCurrentHosts = this.getOpenSockets(HOST_TAG).filter((candidate) => {
          if (candidate === ws) return false;
          const candidateMeta = candidate.deserializeAttachment() as SocketAttachment | null;
          return candidateMeta?.peerId === roomState.currentHostId;
        });
        if (otherCurrentHosts.length === 0) {
          // Slide room expiry on host disconnect so long-running rooms don't get wiped during brief sleep.
          const now = Date.now();
          const roomExpiresAtMs = now + ROOM_EXPIRY_MS;
          await this.putRoomState({ ...roomState, roomExpiresAtMs });
          await this.scheduleNextAlarm(now, roomExpiresAtMs);
          this.broadcastControl(CLIENT_TAG, {
            type: "wormhole_peer",
            role: "host",
            online: false,
          });
          this.broadcastAuthenticatedGuests({
            type: "wormhole_peer",
            role: "host",
            online: false,
          });
        }
      }
    } else if (meta.role === "guest") {
      if (meta.authenticated && !meta.notifiedOffline) {
        const currentHost = roomState ? this.getCurrentOpenHost(roomState.currentHostId) : null;
        if (currentHost) {
          this.safeSend(
            currentHost,
            JSON.stringify({
              type: "wormhole_peer",
              role: "guest",
              online: false,
              peer_id: meta.peerId,
            })
          );
        }
      }
    } else {
      this.lastActivity.delete(meta.peerId);
      if (!meta.notifiedOffline) {
        const currentHost = roomState ? this.getCurrentOpenHost(roomState.currentHostId) : null;
        if (currentHost) {
          this.safeSend(
            currentHost,
            JSON.stringify({
              type: "wormhole_peer",
              role: "client",
              online: false,
              peer_id: meta.peerId,
            })
          );
        }
      }
    }
  }

  private async getRoomState(): Promise<RoomAuthState | null> {
    if (this.roomStateCache !== null) {
      return this.roomStateCache;
    }
    const stored = await this.state.storage.get<RoomAuthState>(ROOM_STATE_STORAGE_KEY);
    if (stored) {
      this.roomStateCache = stored;
      return stored;
    }
    return null;
  }

  private async putRoomState(next: RoomAuthState): Promise<void> {
    await this.state.storage.put(ROOM_STATE_STORAGE_KEY, next);
    this.roomStateCache = next;
  }

  private async getGuestProofs(nowMs: number): Promise<GuestProofMap> {
    const stored =
      this.guestProofsCache ??
      (await this.state.storage.get<GuestProofMap>(GUEST_PROOF_HASH_STORAGE_KEY)) ??
      {};
    const { active, changed } = pruneExpiredProofs(stored, nowMs);
    this.guestProofsCache = active;
    if (changed) {
      await this.state.storage.put(GUEST_PROOF_HASH_STORAGE_KEY, active);
      const currentRates = await this.loadGuestRates();
      const prunedRates = pruneGuestRateMap(currentRates, active, nowMs);
      this.guestRateCache = prunedRates.active;
      if (prunedRates.changed) {
        await this.state.storage.put(GUEST_RATE_STORAGE_KEY, prunedRates.active);
      }
    }
    return active;
  }

  private async putGuestProofs(next: GuestProofMap): Promise<void> {
    await this.state.storage.put(GUEST_PROOF_HASH_STORAGE_KEY, next);
    this.guestProofsCache = next;
  }

  private async loadGuestRates(): Promise<GuestRateMap> {
    if (this.guestRateCache !== null) {
      return this.guestRateCache;
    }
    const loaded = (await this.state.storage.get<GuestRateMap>(GUEST_RATE_STORAGE_KEY)) ?? {};
    if (this.guestRateCache === null) {
      this.guestRateCache = loaded;
    }
    return this.guestRateCache;
  }

  private async consumeGuestQuota(
    proofHash: string,
    activeProofs: GuestProofMap,
    nowMs: number
  ): Promise<boolean> {
    const current = await this.loadGuestRates();
    const { allowed, next, changed } = consumeGuestRateEntry(
      current,
      proofHash,
      activeProofs,
      nowMs
    );
    this.guestRateCache = next;
    if (changed) {
      await this.state.storage.put(GUEST_RATE_STORAGE_KEY, next);
    }
    return allowed;
  }

  private async scheduleNextAlarm(nowMs: number, roomExpiresAtMs: number): Promise<void> {
    let nextAlarmMs = roomExpiresAtMs;
    for (const sock of this.getOpenSockets(GUEST_TAG)) {
      const meta = sock.deserializeAttachment() as SocketAttachment | null;
      if (meta && meta.role === "guest" && !meta.authenticated) {
        const authDeadline = Math.max(nowMs, meta.connectedAt + GUEST_AUTH_TIMEOUT_MS);
        if (authDeadline < nextAlarmMs) {
          nextAlarmMs = authDeadline;
        }
      }
    }
    if (this.scheduledAlarmMs !== null && this.scheduledAlarmMs <= nextAlarmMs) {
      return;
    }
    await this.state.storage.setAlarm(nextAlarmMs);
    this.scheduledAlarmMs = nextAlarmMs;
  }

  private getOpenAuthenticatedGuests(): WebSocket[] {
    return this.getOpenSockets(GUEST_TAG).filter((sock) => {
      const meta = sock.deserializeAttachment() as SocketAttachment | null;
      return meta !== null && meta.role === "guest" && meta.authenticated;
    });
  }

  private broadcastAuthenticatedGuests(payload: Record<string, unknown>): void {
    const raw = JSON.stringify(payload);
    for (const sock of this.getOpenAuthenticatedGuests()) {
      this.safeSend(sock, raw);
    }
  }

  private sweepGuestSockets(
    nowMs: number,
    activeProofs: GuestProofMap,
    currentHost: WebSocket | null
  ): WebSocket[] {
    const remaining: WebSocket[] = [];
    for (const sock of this.getOpenSockets(GUEST_TAG)) {
      const meta = sock.deserializeAttachment() as SocketAttachment | null;
      if (!meta || meta.role !== "guest") {
        continue;
      }
      if (!meta.authenticated) {
        if (nowMs - meta.connectedAt >= GUEST_AUTH_TIMEOUT_MS) {
          this.closeGuestSocket(sock, meta, 4401, "Guest auth timeout", currentHost);
          continue;
        }
        remaining.push(sock);
        continue;
      }
      const valid =
        meta.proofHash !== null &&
        findMatchingGuestProof(activeProofs, meta.proofHash, nowMs, timingSafeEqualHex) !== null;
      if (!valid) {
        this.closeGuestSocket(sock, meta, 4401, "Guest revoked", currentHost);
        continue;
      }
      remaining.push(sock);
    }
    return remaining;
  }

  private closeGuestSocketsByHash(proofHash: string, currentHost: WebSocket | null): number {
    let closed = 0;
    for (const sock of this.getOpenSockets(GUEST_TAG)) {
      const meta = sock.deserializeAttachment() as SocketAttachment | null;
      if (
        meta &&
        meta.role === "guest" &&
        meta.proofHash !== null &&
        timingSafeEqualHex(meta.proofHash, proofHash)
      ) {
        this.closeGuestSocket(sock, meta, 4401, "Guest revoked", currentHost);
        closed += 1;
      }
    }
    return closed;
  }

  private closeGuestSocket(
    ws: WebSocket,
    meta: GuestSocketAttachment,
    code: number,
    reason: string,
    currentHost: WebSocket | null
  ): void {
    try {
      ws.serializeAttachment({ ...meta, notifiedOffline: true });
    } catch {
      // ignore
    }
    try {
      ws.close(code, reason);
    } catch {
      // ignore
    }
    if (meta.authenticated && currentHost) {
      this.safeSend(
        currentHost,
        JSON.stringify({
          type: "wormhole_peer",
          role: "guest",
          online: false,
          peer_id: meta.peerId,
        })
      );
    }
  }

  private getOpenSockets(tag: string): WebSocket[] {
    return this.state
      .getWebSockets(tag)
      .filter((sock) => sock.readyState === WebSocket.OPEN);
  }

  private getCurrentOpenHost(currentHostId: string): WebSocket | null {
    const matches = this.getOpenSockets(peerTag(currentHostId)).filter((candidate) => {
      const candidateMeta = candidate.deserializeAttachment() as SocketAttachment | null;
      return (
        candidateMeta !== null &&
        candidateMeta.role === "host" &&
        candidateMeta.peerId === currentHostId
      );
    });
    return matches.length === 1 ? matches[0] : null;
  }

  private getSocketActivityMs(ws: WebSocket): number {
    const meta = ws.deserializeAttachment() as SocketAttachment | null;
    const autoRespMs = this.state.getWebSocketAutoResponseTimestamp(ws)?.getTime() ?? 0;
    const inMemMs = meta ? (this.lastActivity.get(meta.peerId) ?? 0) : 0;
    const connectedAt = meta?.connectedAt ?? 0;
    return Math.max(autoRespMs, inMemMs, connectedAt);
  }

  private broadcastControl(tag: string, payload: Record<string, unknown>): void {
    const raw = JSON.stringify(payload);
    for (const sock of this.getOpenSockets(tag)) {
      this.safeSend(sock, raw);
    }
  }

  private safeSend(ws: WebSocket, payload: string): void {
    this.trySend(ws, payload);
  }

  private trySend(ws: WebSocket, payload: string): boolean {
    try {
      ws.send(payload);
      return true;
    } catch {
      try {
        ws.close(1011, "Send failed");
      } catch {
        // ignore
      }
      return false;
    }
  }
}
