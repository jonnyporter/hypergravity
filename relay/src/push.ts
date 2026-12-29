/**
 * APNs push validation, JWT signing, and delivery sinks for the relay.
 *
 * Alert and background pushes forward only opaque E2EE ciphertext (`box`) with
 * fixed fallback alert text. Live Activity pushes carry numeric counts and a
 * fixed phase identifier only, so the relay never handles session text.
 */

export interface ApnsEnv {
  APNS_KEY_P8?: string;
  APNS_KEY_ID?: string;
  APNS_TEAM_ID?: string;
  APNS_BUNDLE_ID?: string;
  APNS_MOCK_URL?: string;
}

export type PushEnvironment = "production" | "sandbox";
export type PushType = "alert" | "background" | "liveactivity";
export type LiveEvent = "start" | "update" | "end";
export type LivePhase = "needs_you" | "working" | "ready" | "done" | "idle";

export interface LiveState {
  needs_you: number;
  working: number;
  ready: number;
  phase: LivePhase;
  updated_at?: number;
  started_at?: number | null;
}

export interface PushRequest {
  apns_token: string;
  environment: PushEnvironment;
  push_type: PushType;
  live_event: LiveEvent | null;
  priority: 10 | 5;
  collapse_id: string | null;
  expiration: number | null;
  box: string | null;
  live_state: LiveState | null;
}

export interface ApnsDeliveryResult {
  status: number;
  body: Record<string, unknown>;
}

export interface ApnsSink {
  send(push: PushRequest): Promise<ApnsDeliveryResult>;
}

export interface SinkOptions {
  fetcher?: typeof fetch;
  now?: () => number;
}

const APNS_PRODUCTION_ORIGIN = "https://api.push.apple.com";
const APNS_SANDBOX_ORIGIN = "https://api.sandbox.push.apple.com";
const DEFAULT_MOCK_BUNDLE_ID = "net.oovra.hypergravity";
const LIVE_ACTIVITY_TOPIC_SUFFIX = ".push-type.liveactivity";
const LIVE_ACTIVITY_ATTRIBUTES_TYPE = "HypergravityActivityAttributes";
const ALERT_FALLBACK_TITLE = "Hypergravity";
const ALERT_FALLBACK_BODY = "Open to view update.";

const MAX_PUSH_REQUEST_BYTES = 16 * 1024;
const MAX_APNS_PAYLOAD_BYTES = 4096;
const APNS_TIMEOUT_MS = 10_000;
const JWT_CACHE_TTL_MS = 45 * 60 * 1000;

const APNS_TOKEN_RE = /^[0-9a-fA-F]{64,256}$/;
const COLLAPSE_ID_RE = /^[0-9a-fA-F]{16}$/;
const BASE64URL_RE = /^[A-Za-z0-9_-]+$/;
const DIGITS_RE = /^\d+$/;

const ALLOWED_ENVIRONMENTS = new Set<string>(["production", "sandbox"]);
const ALLOWED_PUSH_TYPES = new Set<string>(["alert", "background", "liveactivity"]);
const ALLOWED_LIVE_EVENTS = new Set<string>(["start", "update", "end"]);
const ALLOWED_LIVE_PHASES = new Set<string>(["needs_you", "working", "ready", "done", "idle"]);
const ALLOWED_LIVE_STATE_KEYS = new Set<string>([
  "needs_you",
  "working",
  "ready",
  "phase",
  "updated_at",
  "started_at",
]);

const textEncoder = new TextEncoder();
const textDecoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: false });

function nonEmpty(value: string | undefined): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function parseHttpOrigin(raw: string | undefined): string | null {
  const value = nonEmpty(raw);
  if (!value) return null;
  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return null;
  }
  if (parsed.username || parsed.password || parsed.search || parsed.hash) {
    return null;
  }
  return `${parsed.origin}${parsed.pathname.replace(/\/+$/, "")}`;
}

function hasRealApnsConfig(env: ApnsEnv): boolean {
  return (
    nonEmpty(env.APNS_KEY_P8) !== null &&
    nonEmpty(env.APNS_KEY_ID) !== null &&
    nonEmpty(env.APNS_TEAM_ID) !== null &&
    nonEmpty(env.APNS_BUNDLE_ID) !== null
  );
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return Object.prototype.toString.call(value) === "[object Object]";
}

function isNonNegativeInt(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function hasOwn(obj: Record<string, unknown>, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(obj, key);
}

function utf8ByteLength(input: string): number {
  return textEncoder.encode(input).byteLength;
}

function base64UrlEncode(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function decodePemPkcs8(pem: string): ArrayBuffer {
  const normalized = pem
    .replace(/\\n/g, "\n")
    .replace(/-----BEGIN PRIVATE KEY-----/g, "")
    .replace(/-----END PRIVATE KEY-----/g, "")
    .replace(/\s+/g, "");
  if (normalized.length === 0) {
    throw new Error("Empty APNs private key");
  }
  const binary = atob(normalized);
  const buffer = new ArrayBuffer(binary.length);
  const bytes = new Uint8Array(buffer);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return buffer;
}

export function isApnsConfigured(env: ApnsEnv): boolean {
  return hasRealApnsConfig(env) || parseHttpOrigin(env.APNS_MOCK_URL) !== null;
}

export function apnsTopic(bundleId: string, pushType: PushType): string {
  return pushType === "liveactivity" ? `${bundleId}${LIVE_ACTIVITY_TOPIC_SUFFIX}` : bundleId;
}

export function buildApnsHeaders(
  push: PushRequest,
  bundleId: string,
  jwt?: string
): Record<string, string> {
  const headers: Record<string, string> = {
    "content-type": "application/json",
    "apns-push-type": push.push_type,
    "apns-priority": String(push.priority),
    "apns-topic": apnsTopic(bundleId, push.push_type),
  };
  if (push.collapse_id !== null) {
    headers["apns-collapse-id"] = push.collapse_id;
  }
  if (push.expiration !== null) {
    headers["apns-expiration"] = String(push.expiration);
  }
  if (jwt) {
    headers.authorization = `bearer ${jwt}`;
  }
  return headers;
}

export function buildApnsPayload(
  push: PushRequest,
  nowSeconds: number = Math.floor(Date.now() / 1000)
): Record<string, unknown> {
  if (push.push_type === "alert") {
    return {
      aps: {
        "mutable-content": 1,
        alert: {
          title: ALERT_FALLBACK_TITLE,
          body: ALERT_FALLBACK_BODY,
        },
        sound: "default",
      },
      box: push.box,
    };
  }
  if (push.push_type === "background") {
    return {
      aps: {
        "content-available": 1,
      },
      box: push.box,
    };
  }
  const liveState = push.live_state as LiveState;
  const timestamp =
    typeof liveState.updated_at === "number" ? liveState.updated_at : nowSeconds;
  const body: Record<string, unknown> = {
    aps: {
      timestamp,
      event: push.live_event,
      ...(push.live_event === "end" ? {} : { "stale-date": timestamp + 15 * 60 }),
      "content-state": liveState,
    },
  };
  if (push.live_event === "start") {
    body["attributes-type"] = LIVE_ACTIVITY_ATTRIBUTES_TYPE;
    body.attributes = {};
  }
  return body;
}

function parseLiveState(
  raw: unknown
): { ok: true; value: LiveState } | { ok: false; error: string } {
  if (!isPlainObject(raw)) {
    return { ok: false, error: "invalid_live_state" };
  }
  for (const key of Object.keys(raw)) {
    if (!ALLOWED_LIVE_STATE_KEYS.has(key)) {
      return { ok: false, error: "invalid_live_state" };
    }
    if (key !== "phase" && typeof raw[key] === "string") {
      return { ok: false, error: "invalid_live_state" };
    }
  }
  if (
    !isNonNegativeInt(raw.needs_you) ||
    !isNonNegativeInt(raw.working) ||
    !isNonNegativeInt(raw.ready)
  ) {
    return { ok: false, error: "invalid_live_state" };
  }
  if (typeof raw.phase !== "string" || !ALLOWED_LIVE_PHASES.has(raw.phase)) {
    return { ok: false, error: "invalid_live_state" };
  }

  const state: LiveState = {
    needs_you: raw.needs_you,
    working: raw.working,
    ready: raw.ready,
    phase: raw.phase as LivePhase,
  };
  if (hasOwn(raw, "updated_at") && raw.updated_at !== undefined && raw.updated_at !== null) {
    if (!isNonNegativeInt(raw.updated_at)) {
      return { ok: false, error: "invalid_live_state" };
    }
    state.updated_at = raw.updated_at;
  }
  if (hasOwn(raw, "started_at") && raw.started_at !== undefined) {
    if (raw.started_at !== null && !isNonNegativeInt(raw.started_at)) {
      return { ok: false, error: "invalid_live_state" };
    }
    state.started_at = raw.started_at;
  }
  return { ok: true, value: state };
}

export function parsePushRequest(
  raw: unknown
): { ok: true; value: PushRequest } | { ok: false; error: string } {
  if (!isPlainObject(raw)) {
    return { ok: false, error: "invalid_request" };
  }
  if (typeof raw.apns_token !== "string" || !APNS_TOKEN_RE.test(raw.apns_token)) {
    return { ok: false, error: "invalid_token" };
  }
  if (typeof raw.environment !== "string" || !ALLOWED_ENVIRONMENTS.has(raw.environment)) {
    return { ok: false, error: "invalid_environment" };
  }
  if (typeof raw.push_type !== "string" || !ALLOWED_PUSH_TYPES.has(raw.push_type)) {
    return { ok: false, error: "invalid_push_type" };
  }
  const pushType = raw.push_type as PushType;
  if (raw.priority !== 10 && raw.priority !== 5) {
    return { ok: false, error: "invalid_priority" };
  }
  if (pushType === "background" && raw.priority !== 5) {
    return { ok: false, error: "invalid_priority" };
  }

  let collapseId: string | null = null;
  if (hasOwn(raw, "collapse_id") && raw.collapse_id !== null && raw.collapse_id !== undefined) {
    if (typeof raw.collapse_id !== "string" || !COLLAPSE_ID_RE.test(raw.collapse_id)) {
      return { ok: false, error: "invalid_collapse_id" };
    }
    collapseId = raw.collapse_id;
  }

  let expiration: number | null = null;
  if (hasOwn(raw, "expiration") && raw.expiration !== null && raw.expiration !== undefined) {
    if (!isNonNegativeInt(raw.expiration)) {
      return { ok: false, error: "invalid_expiration" };
    }
    expiration = raw.expiration;
  }

  let liveEvent: LiveEvent | null = null;
  let box: string | null = null;
  let liveState: LiveState | null = null;

  if (pushType === "liveactivity") {
    if (typeof raw.live_event !== "string" || !ALLOWED_LIVE_EVENTS.has(raw.live_event)) {
      return { ok: false, error: "invalid_live_event" };
    }
    if (hasOwn(raw, "box") && raw.box !== null && raw.box !== undefined) {
      return { ok: false, error: "invalid_box" };
    }
    const parsedState = parseLiveState(raw.live_state);
    if (!parsedState.ok) {
      return parsedState;
    }
    liveEvent = raw.live_event as LiveEvent;
    liveState = parsedState.value;
  } else {
    if (hasOwn(raw, "live_event") && raw.live_event !== null && raw.live_event !== undefined) {
      return { ok: false, error: "invalid_live_event" };
    }
    if (hasOwn(raw, "live_state") && raw.live_state !== null && raw.live_state !== undefined) {
      return { ok: false, error: "invalid_live_state" };
    }
    if (typeof raw.box !== "string" || !BASE64URL_RE.test(raw.box)) {
      return { ok: false, error: "invalid_box" };
    }
    box = raw.box;
  }

  return {
    ok: true,
    value: {
      apns_token: raw.apns_token,
      environment: raw.environment as PushEnvironment,
      push_type: pushType,
      live_event: liveEvent,
      priority: raw.priority,
      collapse_id: collapseId,
      expiration,
      box,
      live_state: liveState,
    },
  };
}

export async function readPushRequest(
  request: Request
): Promise<{ ok: true; value: PushRequest } | { ok: false; status: number; error: string }> {
  const contentLength = request.headers.get("Content-Length");
  if (contentLength !== null) {
    const trimmed = contentLength.trim();
    if (DIGITS_RE.test(trimmed) && Number(trimmed) > MAX_PUSH_REQUEST_BYTES) {
      await request.body?.cancel();
      return { ok: false, status: 413, error: "payload_too_large" };
    }
  }

  const body = request.body;
  if (!body) {
    return { ok: false, status: 400, error: "invalid_json" };
  }

  const reader = body.getReader();
  const chunks: Uint8Array[] = [];
  let totalBytes = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      totalBytes += value.byteLength;
      if (totalBytes > MAX_PUSH_REQUEST_BYTES) {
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

  let parsedJson: unknown;
  try {
    parsedJson = JSON.parse(textDecoder.decode(combined));
  } catch {
    return { ok: false, status: 400, error: "invalid_json" };
  }

  const parsed = parsePushRequest(parsedJson);
  if (!parsed.ok) {
    return { ok: false, status: 400, error: parsed.error };
  }

  const apnsBytes = utf8ByteLength(JSON.stringify(buildApnsPayload(parsed.value)));
  if (apnsBytes > MAX_APNS_PAYLOAD_BYTES) {
    return { ok: false, status: 413, error: "payload_too_large" };
  }

  return { ok: true, value: parsed.value };
}

async function mapApnsResponse(
  response: Response
): Promise<{ result: ApnsDeliveryResult; reason: string | null }> {
  if (response.ok) {
    await response.body?.cancel();
    return { result: { status: 200, body: { status: "sent" } }, reason: null };
  }

  let reason: string | null = null;
  try {
    const data = (await response.json()) as { reason?: unknown };
    if (data && typeof data.reason === "string") {
      reason = data.reason;
    }
  } catch {
    // Non-JSON error response from APNs or stand-in.
  }

  if (response.status === 410 || reason === "BadDeviceToken" || reason === "Unregistered") {
    return { result: { status: 410, body: { status: "unregistered" } }, reason };
  }

  const body: Record<string, unknown> = {
    status: "apns_error",
    apns_status: response.status,
  };
  if (reason) {
    body.reason = reason;
  }
  return { result: { status: 502, body }, reason };
}

export interface RealApnsSinkConfig extends SinkOptions {
  keyP8: string;
  keyId: string;
  teamId: string;
  bundleId: string;
}

export class RealApnsSink implements ApnsSink {
  private readonly keyP8: string;
  private readonly keyId: string;
  private readonly teamId: string;
  private readonly bundleId: string;
  private readonly fetcher: typeof fetch;
  private readonly now: () => number;
  private cachedKey: Promise<CryptoKey> | null = null;
  private cachedJwt: { token: string; expiresAtMs: number } | null = null;

  constructor(config: RealApnsSinkConfig) {
    this.keyP8 = config.keyP8;
    this.keyId = config.keyId;
    this.teamId = config.teamId;
    this.bundleId = config.bundleId;
    this.fetcher = config.fetcher ?? ((input, init) => fetch(input, init));
    this.now = config.now ?? (() => Date.now());
  }

  async send(push: PushRequest): Promise<ApnsDeliveryResult> {
    let jwt: string;
    try {
      jwt = await this.getJwt();
    } catch {
      this.cachedKey = null;
      this.cachedJwt = null;
      return { status: 502, body: { status: "apns_key_invalid" } };
    }

    const origin =
      push.environment === "sandbox" ? APNS_SANDBOX_ORIGIN : APNS_PRODUCTION_ORIGIN;
    const url = `${origin}/3/device/${push.apns_token}`;
    const payload = JSON.stringify(buildApnsPayload(push, Math.floor(this.now() / 1000)));
    const headers = buildApnsHeaders(push, this.bundleId, jwt);

    let response: Response;
    try {
      response = await this.fetcher(url, {
        method: "POST",
        headers,
        body: payload,
        redirect: "manual",
        signal: AbortSignal.timeout(APNS_TIMEOUT_MS),
      });
    } catch {
      return { status: 502, body: { status: "apns_unreachable" } };
    }

    const { result, reason } = await mapApnsResponse(response);
    // Drop only the failed token so a delayed 403 cannot evict a newer JWT.
    if (
      response.status === 403 &&
      reason === "ExpiredProviderToken" &&
      this.cachedJwt?.token === jwt
    ) {
      this.cachedJwt = null;
    }
    return result;
  }

  private async getJwt(): Promise<string> {
    const nowMs = this.now();
    if (this.cachedJwt && nowMs < this.cachedJwt.expiresAtMs) {
      return this.cachedJwt.token;
    }

    const key = await this.getSigningKey();
    const header = base64UrlEncode(
      textEncoder.encode(JSON.stringify({ alg: "ES256", kid: this.keyId }))
    );
    const claims = base64UrlEncode(
      textEncoder.encode(
        JSON.stringify({ iss: this.teamId, iat: Math.floor(nowMs / 1000) })
      )
    );
    const signingInput = `${header}.${claims}`;
    const signature = await crypto.subtle.sign(
      { name: "ECDSA", hash: "SHA-256" },
      key,
      textEncoder.encode(signingInput)
    );
    const token = `${signingInput}.${base64UrlEncode(new Uint8Array(signature))}`;
    this.cachedJwt = { token, expiresAtMs: nowMs + JWT_CACHE_TTL_MS };
    return token;
  }

  private getSigningKey(): Promise<CryptoKey> {
    if (!this.cachedKey) {
      this.cachedKey = Promise.resolve().then(() =>
        crypto.subtle.importKey(
          "pkcs8",
          decodePemPkcs8(this.keyP8),
          { name: "ECDSA", namedCurve: "P-256" },
          false,
          ["sign"]
        )
      );
    }
    return this.cachedKey;
  }
}

export interface MockApnsSinkConfig extends SinkOptions {
  baseUrl: string;
  bundleId: string;
}

export class MockApnsSink implements ApnsSink {
  private readonly baseUrl: string;
  private readonly bundleId: string;
  private readonly fetcher: typeof fetch;
  private readonly now: () => number;

  constructor(config: MockApnsSinkConfig) {
    this.baseUrl = config.baseUrl.replace(/\/+$/, "");
    this.bundleId = config.bundleId;
    this.fetcher = config.fetcher ?? ((input, init) => fetch(input, init));
    this.now = config.now ?? (() => Date.now());
  }

  async send(push: PushRequest): Promise<ApnsDeliveryResult> {
    const url = `${this.baseUrl}/3/device/${push.apns_token}`;
    const payload = JSON.stringify(buildApnsPayload(push, Math.floor(this.now() / 1000)));
    const headers = buildApnsHeaders(push, this.bundleId);

    let response: Response;
    try {
      response = await this.fetcher(url, {
        method: "POST",
        headers,
        body: payload,
        redirect: "manual",
        signal: AbortSignal.timeout(APNS_TIMEOUT_MS),
      });
    } catch {
      return { status: 502, body: { status: "apns_unreachable" } };
    }

    const { result } = await mapApnsResponse(response);
    return result;
  }
}

export function selectApnsSink(env: ApnsEnv, options?: SinkOptions): ApnsSink | null {
  const keyP8 = nonEmpty(env.APNS_KEY_P8);
  const keyId = nonEmpty(env.APNS_KEY_ID);
  const teamId = nonEmpty(env.APNS_TEAM_ID);
  const bundleId = nonEmpty(env.APNS_BUNDLE_ID);
  if (keyP8 && keyId && teamId && bundleId) {
    return new RealApnsSink({
      keyP8,
      keyId,
      teamId,
      bundleId,
      fetcher: options?.fetcher,
      now: options?.now,
    });
  }

  const mockUrl = parseHttpOrigin(env.APNS_MOCK_URL);
  if (mockUrl) {
    return new MockApnsSink({
      baseUrl: mockUrl,
      bundleId: bundleId ?? DEFAULT_MOCK_BUNDLE_ID,
      fetcher: options?.fetcher,
      now: options?.now,
    });
  }

  return null;
}
