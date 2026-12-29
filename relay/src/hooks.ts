/**
 * Signed web message validation, sealing, rate limits, and offline queueing.
 *
 * External senders post raw payloads to /v1/hooks/{roomId}/{hookId}. The relay
 * enforces structural caps, seals each accepted message to the host's X25519
 * public key (HookBox v1), drops plaintext immediately, and either forwards the
 * frame over the room WebSocket or queues up to 20 sealed envelopes for 24 h.
 */

export const HOOKS_PATH_RE = /^\/v1\/hooks\/([A-Za-z0-9_-]{16,64})\/([A-Za-z0-9_-]{1,64})$/;
export const HOOK_ID_RE = /^[A-Za-z0-9_-]{1,64}$/;

export const MAX_HOOK_IDS = 100;
export const MAX_HOOK_BODY_BYTES = 64 * 1024;
export const MAX_HOOK_HEADER_BYTES = 4 * 1024;
export const MAX_DELIVERY_ID_CHARS = 128;
export const HMAC_MAX_AGE_SECONDS = 300;
export const HOOK_RATE_LIMIT_PER_HOOK = 30;
export const HOOK_RATE_LIMIT_PER_ROOM = 60;
export const HOOK_RATE_WINDOW_MS = 60_000;
export const MAX_HOOK_QUEUE_ITEMS = 20;
export const HOOK_QUEUE_TTL_MS = 24 * 60 * 60 * 1000;

export const HOOK_BOX_VERSION = 1;

const HOOK_BOX_AAD_PREFIX = new Uint8Array([0x48, 0x47, 0x33, 0x48, 0x01]); // "HG3H\x01"
const HOOK_BOX_INFO_PREFIX_TEXT = "HG3 hook v1:";
const X25519_KEY_BYTES = 32;
const ZERO_NONCE = new Uint8Array(12);
const BASE64_CHUNK_BYTES = 0x8000;

const BASE64URL_PUB_RE = /^[A-Za-z0-9_-]{43}$/;
const DELIVERY_ID_RE = new RegExp(`^[\\x21-\\x7e]{1,${MAX_DELIVERY_ID_CHARS}}$`);
const DIGITS_RE = /^\d+$/;
const TIMESTAMP_RE = /^\d{1,12}$/;
const CONTROL_CHARS_RE = /[\x00-\x1f\x7f-\x9f]/g;

const HOOK_STATE_STORAGE_KEY = "hooks_state_v1";
const HOOK_RATE_STORAGE_KEY = "hook_rate_v1";
const HOOK_QUEUE_META_KEY = "hook_queue_meta_v1";
const HOOK_QUEUE_ITEM_PREFIX = "hook_queue_item_v1:";

const ALLOWLISTED_HEADERS = new Set<string>([
  "content-type",
  "user-agent",
  "x-hypergravity-delivery",
  "x-hypergravity-timestamp",
  "x-hypergravity-signature",
  "x-hypergravity-signature-256",
  "x-hypergravity-event",
  "x-github-delivery",
  "x-github-event",
  "x-github-hook-id",
  "x-github-hook-installation-target-id",
  "x-github-hook-installation-target-type",
  "x-hub-signature",
  "x-hub-signature-256",
  "x-request-id",
]);

const textEncoder = new TextEncoder();
const HOOK_BOX_INFO_PREFIX = textEncoder.encode(HOOK_BOX_INFO_PREFIX_TEXT);

export type HookMode = "hmac_v1" | "github";

export interface HookEnvelopePlaintext {
  hook_id: string;
  delivery_id: string;
  received_at: string;
  headers: Record<string, string>;
  body_b64: string;
}

export interface HookFrame {
  type: "wormhole_hook";
  delivery_id: string;
  box: string;
}

export interface WormholeHooksControl {
  hookIds: string[];
  paused: boolean;
}

export interface RoomHooksState {
  hostPub: string | null;
  hookIds: string[];
  paused: boolean;
}

interface HookRateState {
  room: number[];
  hooks: Record<string, number[]>;
}

interface QueuedHookMeta {
  id: string;
  hook_id: string;
  delivery_id: string;
  host_pub: string;
  received_at_ms: number;
  expires_at_ms: number;
}

export interface HookStorage {
  get<T>(key: string): Promise<T | undefined>;
  put(key: string, value: unknown): Promise<void>;
  delete(key: string): Promise<boolean>;
}

export type HookResult<T> =
  | { ok: true; value: T }
  | { ok: false; status: number; error: string };

function utf8ByteLength(input: string): number {
  return textEncoder.encode(input).byteLength;
}

function concatBytes(...parts: Uint8Array[]): Uint8Array<ArrayBuffer> {
  let total = 0;
  for (const part of parts) {
    total += part.byteLength;
  }
  const out = new Uint8Array(total);
  let offset = 0;
  for (const part of parts) {
    out.set(part, offset);
    offset += part.byteLength;
  }
  return out;
}

function isAllZeroBytes(bytes: Uint8Array): boolean {
  let acc = 0;
  for (let i = 0; i < bytes.byteLength; i++) {
    acc |= bytes[i];
  }
  return acc === 0;
}

export function base64Encode(bytes: Uint8Array): string {
  const parts: string[] = [];
  for (let i = 0; i < bytes.length; i += BASE64_CHUNK_BYTES) {
    const slice = bytes.subarray(i, Math.min(i + BASE64_CHUNK_BYTES, bytes.length));
    parts.push(String.fromCharCode(...slice));
  }
  return btoa(parts.join(""));
}

export function base64UrlEncode(bytes: Uint8Array): string {
  return base64Encode(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

export function decodeBase64Url(input: string): Uint8Array<ArrayBuffer> | null {
  if (!input || input.includes("=") || !/^[A-Za-z0-9_-]+$/.test(input)) {
    return null;
  }
  const padded = input.replace(/-/g, "+").replace(/_/g, "/").padEnd(
    Math.ceil(input.length / 4) * 4,
    "="
  );
  let binary: string;
  try {
    binary = atob(padded);
  } catch {
    return null;
  }
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  // Reject non-canonical trailing bits that encode differently on round-trip.
  if (base64UrlEncode(bytes) !== input) {
    return null;
  }
  return bytes;
}

export function parseHostPublicKey(
  raw: string | null
): { ok: true; keyB64: string | null; bytes: Uint8Array<ArrayBuffer> | null } | { ok: false } {
  if (raw === null) {
    return { ok: true, keyB64: null, bytes: null };
  }
  const trimmed = raw.trim();
  if (!BASE64URL_PUB_RE.test(trimmed)) {
    return { ok: false };
  }
  const bytes = decodeBase64Url(trimmed);
  if (!bytes || bytes.byteLength !== X25519_KEY_BYTES || isAllZeroBytes(bytes)) {
    return { ok: false };
  }
  return { ok: true, keyB64: trimmed, bytes };
}

export async function validateHostPublicKey(
  raw: string | null
): Promise<
  { ok: true; keyB64: string | null; bytes: Uint8Array<ArrayBuffer> | null } | { ok: false }
> {
  const parsed = parseHostPublicKey(raw);
  if (!parsed.ok || !parsed.bytes) {
    return parsed;
  }
  // A clamped X25519 scalar multiplies every small-order curve or twist point to zero.
  try {
    const hostKey = await crypto.subtle.importKey(
      "raw",
      parsed.bytes,
      { name: "X25519" },
      false,
      []
    );
    const probe = (await crypto.subtle.generateKey(
      { name: "X25519" },
      true,
      ["deriveBits"]
    )) as CryptoKeyPair;
    const shared = new Uint8Array(
      (await crypto.subtle.deriveBits(
        { name: "X25519", public: hostKey },
        probe.privateKey,
        256
      )) as ArrayBuffer
    );
    if (isAllZeroBytes(shared)) {
      return { ok: false };
    }
  } catch {
    return { ok: false };
  }
  return parsed;
}

export function parseWormholeHooksControl(raw: unknown): WormholeHooksControl | null {
  if (!raw || typeof raw !== "object") {
    return null;
  }
  const record = raw as { type?: unknown; hook_ids?: unknown; paused?: unknown };
  if (record.type !== "wormhole_hooks") {
    return null;
  }
  if (!Array.isArray(record.hook_ids) || record.hook_ids.length > MAX_HOOK_IDS) {
    return null;
  }
  if (typeof record.paused !== "boolean") {
    return null;
  }
  const seen = new Set<string>();
  const hookIds: string[] = [];
  for (const item of record.hook_ids) {
    if (typeof item !== "string" || !HOOK_ID_RE.test(item)) {
      return null;
    }
    if (!seen.has(item)) {
      seen.add(item);
      hookIds.push(item);
    }
  }
  return { hookIds, paused: record.paused };
}

export function extractDeliveryMeta(
  headers: Headers
): HookResult<{ mode: HookMode; deliveryId: string }> {
  const hgRaw = headers.get("X-Hypergravity-Delivery");
  const ghRaw = headers.get("X-GitHub-Delivery");

  // Prefer hmac_v1 when both headers appear so a caller cannot skip the timestamp check.
  if (hgRaw !== null) {
    const trimmed = hgRaw.trim();
    if (!DELIVERY_ID_RE.test(trimmed)) {
      return { ok: false, status: 400, error: "missing_delivery_id" };
    }
    return { ok: true, value: { mode: "hmac_v1", deliveryId: trimmed } };
  }

  if (ghRaw !== null) {
    const trimmed = ghRaw.trim();
    if (!DELIVERY_ID_RE.test(trimmed)) {
      return { ok: false, status: 400, error: "missing_delivery_id" };
    }
    return { ok: true, value: { mode: "github", deliveryId: trimmed } };
  }

  return { ok: false, status: 400, error: "missing_delivery_id" };
}

export function validateHmacTimestamp(
  headers: Headers,
  nowMs: number = Date.now()
): HookResult<number> {
  const raw = headers.get("X-Hypergravity-Timestamp");
  if (raw === null) {
    return { ok: false, status: 401, error: "stale_timestamp" };
  }
  const trimmed = raw.trim();
  if (!TIMESTAMP_RE.test(trimmed)) {
    return { ok: false, status: 401, error: "stale_timestamp" };
  }
  const tsSeconds = Number(trimmed);
  if (!Number.isSafeInteger(tsSeconds)) {
    return { ok: false, status: 401, error: "stale_timestamp" };
  }
  const nowSeconds = Math.floor(nowMs / 1000);
  if (Math.abs(nowSeconds - tsSeconds) > HMAC_MAX_AGE_SECONDS) {
    return { ok: false, status: 401, error: "stale_timestamp" };
  }
  return { ok: true, value: tsSeconds };
}

export function extractAllowlistedHeaders(
  headerEntries: Iterable<[string, string]>
): HookResult<Record<string, string>> {
  const out: Record<string, string> = {};
  for (const [rawName, rawValue] of headerEntries) {
    const name = rawName.toLowerCase();
    if (!ALLOWLISTED_HEADERS.has(name)) {
      continue;
    }
    if (utf8ByteLength(rawValue) > MAX_HOOK_HEADER_BYTES) {
      return { ok: false, status: 413, error: "headers_too_large" };
    }
    const sanitized = rawValue.replace(CONTROL_CHARS_RE, "").trim();
    if (sanitized.length === 0) {
      continue;
    }
    out[name] = sanitized;
  }
  if (utf8ByteLength(JSON.stringify(out)) > MAX_HOOK_HEADER_BYTES) {
    return { ok: false, status: 413, error: "headers_too_large" };
  }
  return { ok: true, value: out };
}

export async function readHookBody(request: Request): Promise<HookResult<Uint8Array<ArrayBuffer>>> {
  const contentLength = request.headers.get("Content-Length");
  if (contentLength !== null) {
    const trimmed = contentLength.trim();
    if (DIGITS_RE.test(trimmed) && Number(trimmed) > MAX_HOOK_BODY_BYTES) {
      await request.body?.cancel();
      return { ok: false, status: 413, error: "payload_too_large" };
    }
  }

  const body = request.body;
  if (!body) {
    return { ok: true, value: new Uint8Array(0) };
  }

  const reader = body.getReader();
  const chunks: Uint8Array[] = [];
  let totalBytes = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      totalBytes += value.byteLength;
      if (totalBytes > MAX_HOOK_BODY_BYTES) {
        await reader.cancel();
        return { ok: false, status: 413, error: "payload_too_large" };
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }

  const combined = new Uint8Array(totalBytes);
  let offset = 0;
  for (const chunk of chunks) {
    combined.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return { ok: true, value: combined };
}

export async function sealHookEnvelope(
  envelope: HookEnvelopePlaintext,
  macPubBytes: Uint8Array<ArrayBuffer>
): Promise<string> {
  if (macPubBytes.byteLength !== X25519_KEY_BYTES || isAllZeroBytes(macPubBytes)) {
    throw new Error("Invalid host public key");
  }

  const hostKey = await crypto.subtle.importKey(
    "raw",
    macPubBytes,
    { name: "X25519" },
    false,
    []
  );
  const ephemeral = (await crypto.subtle.generateKey(
    { name: "X25519" },
    true,
    ["deriveBits"]
  )) as CryptoKeyPair;

  const epk = new Uint8Array(
    (await crypto.subtle.exportKey("raw", ephemeral.publicKey)) as ArrayBuffer
  );
  const sharedBits = new Uint8Array(
    (await crypto.subtle.deriveBits(
      { name: "X25519", public: hostKey },
      ephemeral.privateKey,
      256
    )) as ArrayBuffer
  );
  if (isAllZeroBytes(sharedBits)) {
    throw new Error("Invalid X25519 shared secret");
  }

  const hkdfKey = await crypto.subtle.importKey("raw", sharedBits, "HKDF", false, ["deriveKey"]);
  const info = concatBytes(HOOK_BOX_INFO_PREFIX, macPubBytes);
  const aesKey = await crypto.subtle.deriveKey(
    { name: "HKDF", hash: "SHA-256", salt: epk, info },
    hkdfKey,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt"]
  );

  // Zero nonce is safe because each envelope uses a fresh ephemeral key pair and derived key.
  const aad = concatBytes(HOOK_BOX_AAD_PREFIX, epk);
  const plaintext = textEncoder.encode(JSON.stringify(envelope));
  const ciphertext = new Uint8Array(
    (await crypto.subtle.encrypt(
      { name: "AES-GCM", iv: ZERO_NONCE, additionalData: aad },
      aesKey,
      plaintext
    )) as ArrayBuffer
  );

  const raw = concatBytes(new Uint8Array([HOOK_BOX_VERSION]), epk, ciphertext);
  return base64UrlEncode(raw);
}

export async function readHooksState(storage: HookStorage): Promise<RoomHooksState> {
  const stored = await storage.get<RoomHooksState>(HOOK_STATE_STORAGE_KEY);
  if (!stored) {
    return { hostPub: null, hookIds: [], paused: false };
  }
  return {
    hostPub: typeof stored.hostPub === "string" ? stored.hostPub : null,
    hookIds: Array.isArray(stored.hookIds) ? stored.hookIds : [],
    paused: Boolean(stored.paused),
  };
}

export async function updateHostPub(
  storage: HookStorage,
  hostPub: string | null
): Promise<RoomHooksState> {
  const stored = await storage.get<RoomHooksState>(HOOK_STATE_STORAGE_KEY);
  if (!stored && hostPub === null) {
    return { hostPub: null, hookIds: [], paused: false };
  }
  const current: RoomHooksState = stored
    ? {
        hostPub: typeof stored.hostPub === "string" ? stored.hostPub : null,
        hookIds: Array.isArray(stored.hookIds) ? stored.hookIds : [],
        paused: Boolean(stored.paused),
      }
    : { hostPub: null, hookIds: [], paused: false };
  const next: RoomHooksState = {
    hostPub,
    hookIds: current.hookIds,
    paused: current.paused,
  };
  await storage.put(HOOK_STATE_STORAGE_KEY, next);
  // Queued envelopes sealed to a different or absent key can never be opened by this host.
  if (current.hostPub !== hostPub) {
    await clearHookQueue(storage);
  }
  return next;
}

export async function updateHooksConfig(
  storage: HookStorage,
  hookIds: string[],
  paused: boolean
): Promise<RoomHooksState> {
  const current = await readHooksState(storage);
  const next: RoomHooksState = {
    hostPub: current.hostPub,
    hookIds,
    paused,
  };
  await storage.put(HOOK_STATE_STORAGE_KEY, next);
  await pruneRemovedHookQueueItems(storage, new Set(hookIds));
  return next;
}

function oldestRetryAfterSeconds(timestamps: number[], windowMs: number, nowMs: number): number {
  let oldest = timestamps[0];
  for (let i = 1; i < timestamps.length; i++) {
    if (timestamps[i] < oldest) {
      oldest = timestamps[i];
    }
  }
  return Math.max(1, Math.ceil((oldest + windowMs - nowMs) / 1000));
}

export type EnqueueHookResult =
  | { ok: true }
  | { ok: false; status: number; error: string; retryAfter?: number };

async function loadHookRateState(
  storage: HookStorage,
  nowMs: number
): Promise<{ room: number[]; hooks: Map<string, number[]> }> {
  const windowStart = nowMs - HOOK_RATE_WINDOW_MS;
  const stored = await storage.get<HookRateState>(HOOK_RATE_STORAGE_KEY);
  const room = (stored?.room ?? []).filter((ts) => ts > windowStart);
  const hooks = new Map<string, number[]>();
  if (stored?.hooks && typeof stored.hooks === "object") {
    for (const [id, list] of Object.entries(stored.hooks)) {
      if (!Array.isArray(list)) continue;
      const active = list.filter((ts) => ts > windowStart);
      if (active.length > 0) {
        hooks.set(id, active);
      }
    }
  }
  return { room, hooks };
}

function checkRateLimit(
  room: number[],
  hooks: Map<string, number[]>,
  hookId: string,
  nowMs: number
): number | null {
  const hookActive = hooks.get(hookId);
  if (hookActive && hookActive.length >= HOOK_RATE_LIMIT_PER_HOOK) {
    return oldestRetryAfterSeconds(hookActive, HOOK_RATE_WINDOW_MS, nowMs);
  }
  if (room.length >= HOOK_RATE_LIMIT_PER_ROOM) {
    return oldestRetryAfterSeconds(room, HOOK_RATE_WINDOW_MS, nowMs);
  }
  return null;
}

export async function checkHookQuota(
  storage: HookStorage,
  hookId: string,
  nowMs: number = Date.now()
): Promise<number | null> {
  const { room, hooks } = await loadHookRateState(storage, nowMs);
  return checkRateLimit(room, hooks, hookId, nowMs);
}

export async function consumeHookQuota(
  storage: HookStorage,
  hookId: string,
  nowMs: number = Date.now()
): Promise<number | null> {
  const { room, hooks } = await loadHookRateState(storage, nowMs);
  const retryAfter = checkRateLimit(room, hooks, hookId, nowMs);
  if (retryAfter !== null) {
    return retryAfter;
  }

  const hookActive = hooks.get(hookId) ?? [];
  hookActive.push(nowMs);
  hooks.set(hookId, hookActive);
  room.push(nowMs);
  await storage.put(HOOK_RATE_STORAGE_KEY, { room, hooks: Object.fromEntries(hooks) });
  return null;
}

export async function refundHookQuota(
  storage: HookStorage,
  hookId: string,
  timestampMs: number
): Promise<void> {
  const stored = await storage.get<HookRateState>(HOOK_RATE_STORAGE_KEY);
  if (!stored) return;
  const room = Array.isArray(stored.room) ? [...stored.room] : [];
  const hooks = new Map<string, number[]>();
  if (stored.hooks && typeof stored.hooks === "object") {
    for (const [id, list] of Object.entries(stored.hooks)) {
      if (Array.isArray(list) && list.length > 0) {
        hooks.set(id, [...list]);
      }
    }
  }
  let changed = false;
  const hookList = hooks.get(hookId);
  if (hookList) {
    const idx = hookList.indexOf(timestampMs);
    if (idx !== -1) {
      hookList.splice(idx, 1);
      changed = true;
      if (hookList.length === 0) {
        hooks.delete(hookId);
      }
    }
  }
  const roomIdx = room.indexOf(timestampMs);
  if (roomIdx !== -1) {
    room.splice(roomIdx, 1);
    changed = true;
  }
  if (changed) {
    await storage.put(HOOK_RATE_STORAGE_KEY, { room, hooks: Object.fromEntries(hooks) });
  }
}

async function loadActiveQueueMeta(
  storage: HookStorage,
  nowMs: number
): Promise<{ active: QueuedHookMeta[]; changed: boolean }> {
  const stored = (await storage.get<QueuedHookMeta[]>(HOOK_QUEUE_META_KEY)) ?? [];
  const active: QueuedHookMeta[] = [];
  const dropped: QueuedHookMeta[] = [];
  for (const item of stored) {
    if (item.expires_at_ms > nowMs) {
      active.push(item);
    } else {
      dropped.push(item);
    }
  }
  for (const item of dropped) {
    await storage.delete(`${HOOK_QUEUE_ITEM_PREFIX}${item.id}`);
  }
  return { active, changed: dropped.length > 0 };
}

async function saveQueueMeta(storage: HookStorage, items: QueuedHookMeta[]): Promise<void> {
  if (items.length === 0) {
    await storage.delete(HOOK_QUEUE_META_KEY);
  } else {
    await storage.put(HOOK_QUEUE_META_KEY, items);
  }
}

async function clearHookQueue(storage: HookStorage): Promise<void> {
  const stored = (await storage.get<QueuedHookMeta[]>(HOOK_QUEUE_META_KEY)) ?? [];
  for (const item of stored) {
    await storage.delete(`${HOOK_QUEUE_ITEM_PREFIX}${item.id}`);
  }
  await storage.delete(HOOK_QUEUE_META_KEY);
}

async function pruneRemovedHookQueueItems(
  storage: HookStorage,
  allowedHookIds: Set<string>
): Promise<void> {
  const stored = (await storage.get<QueuedHookMeta[]>(HOOK_QUEUE_META_KEY)) ?? [];
  if (stored.length === 0) return;
  const kept: QueuedHookMeta[] = [];
  let changed = false;
  for (const item of stored) {
    if (allowedHookIds.has(item.hook_id)) {
      kept.push(item);
    } else {
      changed = true;
      await storage.delete(`${HOOK_QUEUE_ITEM_PREFIX}${item.id}`);
    }
  }
  if (changed) {
    await saveQueueMeta(storage, kept);
  }
}

export async function checkHookQueueSpace(
  storage: HookStorage,
  nowMs: number = Date.now()
): Promise<number | null> {
  const { active, changed } = await loadActiveQueueMeta(storage, nowMs);
  if (changed) {
    await saveQueueMeta(storage, active);
  }
  if (active.length < MAX_HOOK_QUEUE_ITEMS) {
    return null;
  }
  return Math.min(
    300,
    oldestRetryAfterSeconds(
      active.map((item) => item.received_at_ms),
      HOOK_QUEUE_TTL_MS,
      nowMs
    )
  );
}

export async function enqueueHookEnvelope(
  storage: HookStorage,
  entry: { hookId: string; deliveryId: string; box: string; hostPub: string },
  nowMs: number = Date.now()
): Promise<EnqueueHookResult> {
  // Verify current room hook state before touching the queue so stale requests never drop newer keys.
  const state = await readHooksState(storage);
  if (!state.hookIds.includes(entry.hookId)) {
    return { ok: false, status: 404, error: "hook_not_found" };
  }
  if (state.paused) {
    return { ok: false, status: 503, error: "rules_paused" };
  }
  if (state.hostPub !== entry.hostPub) {
    return { ok: false, status: 503, error: "host_key_changed" };
  }

  const { active } = await loadActiveQueueMeta(storage, nowMs);
  if (active.length >= MAX_HOOK_QUEUE_ITEMS) {
    await saveQueueMeta(storage, active);
    return {
      ok: false,
      status: 429,
      error: "queue_full",
      retryAfter: Math.min(
        300,
        oldestRetryAfterSeconds(
          active.map((item) => item.received_at_ms),
          HOOK_QUEUE_TTL_MS,
          nowMs
        )
      ),
    };
  }
  const id = crypto.randomUUID();
  const meta: QueuedHookMeta = {
    id,
    hook_id: entry.hookId,
    delivery_id: entry.deliveryId,
    host_pub: entry.hostPub,
    received_at_ms: nowMs,
    expires_at_ms: nowMs + HOOK_QUEUE_TTL_MS,
  };
  // Store each sealed box under its own key to stay within Durable Object per-key value limits.
  await storage.put(`${HOOK_QUEUE_ITEM_PREFIX}${id}`, entry.box);
  active.push(meta);
  await saveQueueMeta(storage, active);
  return { ok: true };
}

export async function flushHookQueue(
  storage: HookStorage,
  hostPub: string,
  allowedHookIds: Set<string>,
  sendFrame: (frame: string) => boolean,
  nowMs: number = Date.now()
): Promise<number> {
  const { active, changed } = await loadActiveQueueMeta(storage, nowMs);
  if (active.length === 0) {
    if (changed) {
      await saveQueueMeta(storage, active);
    }
    return 0;
  }

  const remaining: QueuedHookMeta[] = [];
  const toDelete: string[] = [];
  let sentCount = 0;
  let stopped = false;

  for (const item of active) {
    if (!allowedHookIds.has(item.hook_id)) {
      toDelete.push(item.id);
      continue;
    }
    if (item.host_pub !== hostPub) {
      remaining.push(item);
      continue;
    }
    if (stopped) {
      remaining.push(item);
      continue;
    }
    const box = await storage.get<string>(`${HOOK_QUEUE_ITEM_PREFIX}${item.id}`);
    if (typeof box !== "string") {
      toDelete.push(item.id);
      continue;
    }
    const frame: HookFrame = {
      type: "wormhole_hook",
      delivery_id: item.delivery_id,
      box,
    };
    if (!sendFrame(JSON.stringify(frame))) {
      stopped = true;
      remaining.push(item);
      continue;
    }
    sentCount += 1;
    toDelete.push(item.id);
  }

  if (changed || toDelete.length > 0) {
    for (const id of toDelete) {
      await storage.delete(`${HOOK_QUEUE_ITEM_PREFIX}${id}`);
    }
    await saveQueueMeta(storage, remaining);
  }
  return sentCount;
}
