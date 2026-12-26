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
  isApnsConfigured,
  readPushRequest,
  selectApnsSink,
} from "./push.ts";
import type { ApnsEnv, ApnsSink } from "./push.ts";

export interface Env extends ApnsEnv {
  WORMHOLE_ROOM: DurableObjectNamespace;
}

const ROOM_ID_RE = /^[A-Za-z0-9_-]{16,64}$/;
const PUSH_PATH_RE = /^\/v1\/push\/([A-Za-z0-9_-]{16,64})$/;
const AUTH_PROOF_RE = /^[A-Za-z0-9_-]{32,128}$/;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const MAX_CLIENTS_PER_ROOM = 4;
const MAX_FRAME_BYTES = 16 * 1024 * 1024; // 16 MiB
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

function utf8ByteLength(input: string): number {
  return textEncoder.encode(input).byteLength;
}

interface RoomAuthState {
  hostHash: string;
  clientHash: string;
  currentHostId: string;
}

interface SocketAttachment {
  role: "host" | "client";
  peerId: string;
  connectedAt: number;
}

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

    if (url.pathname === "/health") {
      return Response.json({
        status: "ok",
        service: "hypergravity-wormhole",
        version: "2.0.0",
        apns_configured: isApnsConfigured(env),
      });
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
    if (role !== "host" && role !== "client") {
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
    // Answer 25s keepalive pings without waking the Durable Object from hibernation.
    this.state.setWebSocketAutoResponse(
      new WebSocketRequestResponsePair(
        '{"type":"wormhole_ping"}',
        '{"type":"wormhole_pong"}'
      )
    );
  }

  async fetch(request: Request): Promise<Response> {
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

    const role = (request.headers.get("X-Wormhole-Role") ??
      url.searchParams.get("role")) as "host" | "client";

    if (role === "host") {
      return this.handleHostConnect(request);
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

  private async handleHostConnect(request: Request): Promise<Response> {
    const hostAuth = request.headers.get("X-Wormhole-Host-Auth") ?? "";
    const clientAuth = request.headers.get("X-Wormhole-Client-Auth") ?? "";
    if (!AUTH_PROOF_RE.test(hostAuth) || !AUTH_PROOF_RE.test(clientAuth) || hostAuth === clientAuth) {
      return new Response("Missing or invalid host auth headers", { status: 401 });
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
      const legacyHash = await this.state.storage.get<string>(LEGACY_AUTH_HASH_STORAGE_KEY);
      if (legacyHash) {
        return new Response("Legacy room requires rotation for Wormhole v2", { status: 403 });
      }
    }

    const peerId = crypto.randomUUID();
    const now = Date.now();

    // Persist host/client hashes and active host ID atomically before accepting socket.
    await this.putRoomState({
      hostHash: providedHostHash,
      clientHash: providedClientHash,
      currentHostId: peerId,
    });
    await this.state.storage.setAlarm(now + ROOM_EXPIRY_MS);

    // Supersede any previous host connection with dedicated code 4009.
    for (const oldHost of this.state.getWebSockets(HOST_TAG)) {
      try {
        oldHost.close(4009, "Host superseded");
      } catch {
        // ignore
      }
    }

    // Close all existing client sockets with 1012 so phones reconnect and run a fresh v2 handshake.
    for (const existingClient of this.state.getWebSockets(CLIENT_TAG)) {
      try {
        existingClient.close(1012, "Host reconnected");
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

  async webSocketMessage(ws: WebSocket, message: string | ArrayBuffer): Promise<void> {
    const meta = ws.deserializeAttachment() as SocketAttachment | null;
    if (!meta) {
      ws.close(1008, "Missing session metadata");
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

      const routed = JSON.stringify({
        type: "wormhole_frame",
        peer_id: meta.peerId,
        envelope: message,
      });
      if (utf8ByteLength(routed) > MAX_FRAME_BYTES) {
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

    let parsed: { type?: unknown; peer_id?: unknown; envelope?: unknown };
    try {
      parsed = JSON.parse(message);
    } catch {
      return;
    }
    if (
      !parsed ||
      typeof parsed !== "object" ||
      parsed.type !== "wormhole_frame" ||
      typeof parsed.envelope !== "string"
    ) {
      return;
    }

    // Require a non-empty canonical UUID target; NEVER broadcast on missing/empty peer_id.
    if (typeof parsed.peer_id !== "string" || !UUID_RE.test(parsed.peer_id)) {
      return;
    }

    if (utf8ByteLength(parsed.envelope) > MAX_FRAME_BYTES) {
      ws.close(1009, "Frame too large");
      return;
    }

    const targetPeerId = parsed.peer_id;
    const targets = this.getOpenSockets(peerTag(targetPeerId)).filter((candidate) => {
      const candidateMeta = candidate.deserializeAttachment() as SocketAttachment | null;
      return (
        candidateMeta !== null &&
        candidateMeta.role === "client" &&
        candidateMeta.peerId === targetPeerId
      );
    });
    if (targets.length === 1) {
      this.safeSend(targets[0], parsed.envelope);
    }
  }

  async webSocketClose(ws: WebSocket): Promise<void> {
    await this.handleDisconnect(ws);
  }

  async webSocketError(ws: WebSocket): Promise<void> {
    await this.handleDisconnect(ws);
  }

  async alarm(): Promise<void> {
    const openHosts = this.getOpenSockets(HOST_TAG);
    if (openHosts.length > 0) {
      // Room is still actively hosted; extend expiration by another 30 days.
      await this.state.storage.setAlarm(Date.now() + ROOM_EXPIRY_MS);
      return;
    }

    for (const client of this.state.getWebSockets(CLIENT_TAG)) {
      try {
        client.close(1001, "Room expired");
      } catch {
        // ignore
      }
    }
    this.roomStateCache = null;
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
          this.broadcastControl(CLIENT_TAG, {
            type: "wormhole_peer",
            role: "host",
            online: false,
          });
        }
      }
    } else {
      this.lastActivity.delete(meta.peerId);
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
    try {
      ws.send(payload);
    } catch {
      try {
        ws.close(1011, "Send failed");
      } catch {
        // ignore
      }
    }
  }
}
