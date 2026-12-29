/**
 * Guest pool validation, proof storage helpers, rate limiting, and static viewer.
 *
 * Guest links carry their secrets only in the URL fragment (`#`). The relay
 * stores only SHA-256 hashes of per-guest proofs and forwards opaque frames
 * between authenticated guest sockets and the room host.
 */

export const GUEST_TAG = "role:guest";
export const GUEST_VIEWER_PATH = "/guest";
export const GUEST_PROOF_HASH_STORAGE_KEY = "guest_proofs_v1";
export const GUEST_RATE_STORAGE_KEY = "guest_rate_v1";

export const MAX_GUESTS_PER_ROOM = 8;
export const MAX_PENDING_GUESTS_PER_ROOM = 16;
export const MAX_GUEST_PROOFS_PER_ROOM = 64;
export const MAX_GUEST_AUTH_FRAME_BYTES = 4096;
export const MAX_GUEST_REGISTER_BYTES = 4096;
// Stays within relay.py MAX_MESSAGE (90_000) so wrapped guest frames never drop the host socket.
export const MAX_GUEST_FRAME_BYTES = 90_000;
export const GUEST_AUTH_TIMEOUT_MS = 10_000;
export const GUEST_MSG_RATE_LIMIT_PER_MIN = 120;
export const GUEST_MSG_RATE_WINDOW_MS = 60_000;
export const DEFAULT_GUEST_TTL_SECONDS = 7 * 86400;
export const MAX_GUEST_TTL_SECONDS = 30 * 86400;

export const GUEST_PATH_REGISTER_RE = /^\/v1\/guests\/([A-Za-z0-9_-]{16,64})$/;
export const GUEST_PATH_REVOKE_RE = /^\/v1\/guests\/([A-Za-z0-9_-]{16,64})\/([^/]+)$/;
export const GUEST_PROOF_HASH_RE = /^[0-9a-fA-F]{64}$/;

const AUTH_PROOF_RE = /^[A-Za-z0-9_-]{32,128}$/;
const DIGITS_RE = /^\d+$/;
const SAFE_HOST_RE = /^[A-Za-z0-9.\-:\[\]]+$/;

const FORBIDDEN_VIEWER_QUERY_PARAMS = new Set<string>([
  "guest_proof",
  "proof",
  "proof_hash",
  "auth",
  "token",
  "psk",
  "noise_psk",
  "mac_pub",
  "guest_id",
  "secret",
  "key",
]);

const ALLOWED_REGISTER_KEYS = new Set<string>(["proof_hash", "expires_at"]);

const textEncoder = new TextEncoder();
const textDecoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: false });

export type GuestProofMap = Record<string, number>;
export type GuestRateMap = Record<string, number[]>;

export interface GuestSocketAttachment {
  role: "guest";
  peerId: string;
  connectedAt: number;
  authenticated: boolean;
  proofHash: string | null;
}

export interface GuestRegisterRequest {
  proofHash: string;
  expiresAt: number;
  expiresAtMs: number;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return Object.prototype.toString.call(value) === "[object Object]";
}

function hasOwn(obj: Record<string, unknown>, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(obj, key);
}

export function utf8ByteLength(input: string): number {
  let bytes = 0;
  for (let i = 0; i < input.length; i++) {
    const code = input.charCodeAt(i);
    if (code <= 0x7f) {
      bytes += 1;
    } else if (code <= 0x7ff) {
      bytes += 2;
    } else if (code >= 0xd800 && code <= 0xdbff) {
      if (i + 1 < input.length) {
        const next = input.charCodeAt(i + 1);
        if (next >= 0xdc00 && next <= 0xdfff) {
          bytes += 4;
          i += 1;
        } else {
          // Lone high surrogate encodes as U+FFFD (3 bytes).
          bytes += 3;
        }
      } else {
        bytes += 3;
      }
    } else {
      // Covers U+0800..U+FFFF, including lone low surrogates encoded as U+FFFD.
      bytes += 3;
    }
  }
  return bytes;
}

async function sha256Base64(input: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", textEncoder.encode(input));
  const bytes = new Uint8Array(digest);
  let binary = "";
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

export function isGuestQueryAllowed(url: URL): { ok: true } | { ok: false; reason: string } {
  if (url.searchParams.getAll("role").length > 1) {
    return { ok: false, reason: "Invalid role" };
  }
  for (const key of url.searchParams.keys()) {
    if (key !== "role") {
      return { ok: false, reason: "Guest secrets must not be sent in URL query parameters" };
    }
  }
  return { ok: true };
}

export function hasGuestAuthHeaders(headers: Headers): boolean {
  return (
    headers.has("X-Wormhole-Auth") ||
    headers.has("X-Wormhole-Host-Auth") ||
    headers.has("X-Wormhole-Client-Auth")
  );
}

export function pruneExpiredProofs(
  proofs: GuestProofMap,
  nowMs: number
): { active: GuestProofMap; changed: boolean } {
  const active: GuestProofMap = {};
  let changed = false;
  for (const [storedHash, expiresAtMs] of Object.entries(proofs)) {
    const validKey = GUEST_PROOF_HASH_RE.test(storedHash);
    const normalized = storedHash.toLowerCase();
    const validExpiry =
      typeof expiresAtMs === "number" && Number.isFinite(expiresAtMs) && expiresAtMs > nowMs;
    if (validKey && validExpiry) {
      if (hasOwn(active, normalized)) {
        active[normalized] = Math.max(active[normalized], expiresAtMs);
        changed = true;
      } else {
        active[normalized] = expiresAtMs;
        if (normalized !== storedHash) {
          changed = true;
        }
      }
    } else {
      changed = true;
    }
  }
  return { active, changed };
}

export function findMatchingGuestProof(
  proofs: GuestProofMap,
  candidateHash: string,
  nowMs: number,
  equalHex: (a: string, b: string) => boolean
): { proofHash: string; expiresAtMs: number } | null {
  const normalizedCandidate = candidateHash.toLowerCase();
  let matchedHash: string | null = null;
  let matchedExpiry = 0;
  // Scan all entries without early return so lookup timing does not leak matches.
  for (const [storedHash, expiresAtMs] of Object.entries(proofs)) {
    const hashMatch = equalHex(storedHash, normalizedCandidate);
    const active = typeof expiresAtMs === "number" && expiresAtMs > nowMs;
    if (hashMatch && active) {
      matchedHash = storedHash;
      matchedExpiry = expiresAtMs;
    }
  }
  if (matchedHash === null) {
    return null;
  }
  return { proofHash: matchedHash, expiresAtMs: matchedExpiry };
}

export function removeGuestProof(
  proofs: GuestProofMap,
  targetHash: string,
  equalHex: (a: string, b: string) => boolean
): { next: GuestProofMap; removed: boolean } {
  const normalizedTarget = targetHash.toLowerCase();
  const next: GuestProofMap = {};
  let removed = false;
  for (const [storedHash, expiresAtMs] of Object.entries(proofs)) {
    if (equalHex(storedHash, normalizedTarget)) {
      removed = true;
    } else {
      next[storedHash] = expiresAtMs;
    }
  }
  return { next, removed };
}

export function parseGuestRegisterRequest(
  raw: unknown,
  nowMs: number = Date.now()
): { ok: true; value: GuestRegisterRequest } | { ok: false; error: string } {
  if (!isPlainObject(raw)) {
    return { ok: false, error: "invalid_request" };
  }
  for (const key of Object.keys(raw)) {
    if (!ALLOWED_REGISTER_KEYS.has(key)) {
      return { ok: false, error: "invalid_request" };
    }
  }
  if (typeof raw.proof_hash !== "string" || !GUEST_PROOF_HASH_RE.test(raw.proof_hash)) {
    return { ok: false, error: "invalid_proof_hash" };
  }

  const nowSeconds = Math.floor(nowMs / 1000);
  let expiresAt = nowSeconds + DEFAULT_GUEST_TTL_SECONDS;
  if (hasOwn(raw, "expires_at") && raw.expires_at !== undefined && raw.expires_at !== null) {
    if (
      typeof raw.expires_at !== "number" ||
      !Number.isSafeInteger(raw.expires_at) ||
      raw.expires_at <= nowSeconds ||
      raw.expires_at > nowSeconds + MAX_GUEST_TTL_SECONDS
    ) {
      return { ok: false, error: "invalid_expiry" };
    }
    expiresAt = raw.expires_at;
  }

  return {
    ok: true,
    value: {
      proofHash: raw.proof_hash.toLowerCase(),
      expiresAt,
      expiresAtMs: expiresAt * 1000,
    },
  };
}

export async function readGuestRegisterRequest(
  request: Request,
  nowMs: number = Date.now()
): Promise<{ ok: true; value: GuestRegisterRequest } | { ok: false; status: number; error: string }> {
  const contentLength = request.headers.get("Content-Length");
  if (contentLength !== null) {
    const trimmed = contentLength.trim();
    if (DIGITS_RE.test(trimmed) && Number(trimmed) > MAX_GUEST_REGISTER_BYTES) {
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
      if (totalBytes > MAX_GUEST_REGISTER_BYTES) {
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

  const parsed = parseGuestRegisterRequest(parsedJson, nowMs);
  if (!parsed.ok) {
    return { ok: false, status: 400, error: parsed.error };
  }
  return { ok: true, value: parsed.value };
}

export function parseGuestAuthFrame(
  message: string
): { ok: true; guestProof: string } | { ok: false; error: "too_large" | "invalid_auth" } {
  if (utf8ByteLength(message) > MAX_GUEST_AUTH_FRAME_BYTES) {
    return { ok: false, error: "too_large" };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(message);
  } catch {
    return { ok: false, error: "invalid_auth" };
  }
  if (!isPlainObject(parsed)) {
    return { ok: false, error: "invalid_auth" };
  }
  const keys = Object.keys(parsed);
  if (keys.length !== 2 || !hasOwn(parsed, "type") || !hasOwn(parsed, "guest_proof")) {
    return { ok: false, error: "invalid_auth" };
  }
  if (parsed.type !== "guest_auth") {
    return { ok: false, error: "invalid_auth" };
  }
  if (typeof parsed.guest_proof !== "string" || !AUTH_PROOF_RE.test(parsed.guest_proof)) {
    return { ok: false, error: "invalid_auth" };
  }
  return { ok: true, guestProof: parsed.guest_proof };
}

export function isGuestAuthEnvelope(message: string): boolean {
  if (!message.trimStart().startsWith("{")) {
    return false;
  }
  try {
    const parsed: unknown = JSON.parse(message);
    return isPlainObject(parsed) && parsed.type === "guest_auth";
  } catch {
    return false;
  }
}

export function pruneGuestRateMap(
  rates: GuestRateMap,
  activeProofs: GuestProofMap,
  nowMs: number,
  windowMs: number = GUEST_MSG_RATE_WINDOW_MS
): { active: GuestRateMap; changed: boolean } {
  const windowStart = nowMs - windowMs;
  const active: GuestRateMap = {};
  let changed = false;
  for (const [storedHash, timestamps] of Object.entries(rates)) {
    const normalized = storedHash.toLowerCase();
    const validKey = GUEST_PROOF_HASH_RE.test(storedHash) && hasOwn(activeProofs, normalized);
    if (!validKey || !Array.isArray(timestamps)) {
      changed = true;
      continue;
    }
    const kept = timestamps.filter(
      (ts) => typeof ts === "number" && Number.isFinite(ts) && ts > windowStart
    );
    if (kept.length !== timestamps.length || normalized !== storedHash) {
      changed = true;
    }
    if (kept.length > 0) {
      active[normalized] = hasOwn(active, normalized) ? active[normalized].concat(kept) : kept;
    } else {
      changed = true;
    }
  }
  return { active, changed };
}

export function consumeGuestRateEntry(
  rates: GuestRateMap,
  proofHash: string,
  activeProofs: GuestProofMap,
  nowMs: number,
  limit: number = GUEST_MSG_RATE_LIMIT_PER_MIN,
  windowMs: number = GUEST_MSG_RATE_WINDOW_MS
): { allowed: boolean; next: GuestRateMap; changed: boolean } {
  const normalized = proofHash.toLowerCase();
  const { active, changed } = pruneGuestRateMap(rates, activeProofs, nowMs, windowMs);
  const prev = hasOwn(active, normalized) ? active[normalized] : [];
  if (prev.length >= limit) {
    return { allowed: false, next: active, changed };
  }
  active[normalized] = [...prev, nowMs];
  return { allowed: true, next: active, changed: true };
}

const GUEST_VIEWER_STYLE = String.raw`:root{color-scheme:dark;--bg:#0b0b0c;--fg:#ececef;--muted:#92929b;--rule:#232329;--accent:#7c6af7;--bad:#e06c75}*{box-sizing:border-box}body{margin:0;min-height:100vh;background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;display:flex;justify-content:center;padding:48px 20px}main{width:100%;max-width:560px}h1{margin:0 0 16px;font:400 28px/1.2 Georgia,"Times New Roman",serif;letter-spacing:-0.01em}hr{border:0;border-top:1px solid var(--rule);margin:0 0 24px}.status{margin:0 0 8px;font-size:16px;font-weight:500;display:flex;align-items:center;gap:10px}.status::before{content:"";width:8px;height:8px;border-radius:999px;background:var(--accent);flex:0 0 auto}.status.error::before{background:var(--bad)}.note{margin:0;color:var(--muted)}.open-app{display:inline-block;margin-top:24px;padding:10px 18px;border-radius:999px;background:var(--accent);color:#fff;font-size:14px;font-weight:500;text-decoration:none}[hidden]{display:none}`;

// words: draft
const GUEST_VIEWER_SCRIPT = String.raw`(function(){
"use strict";
var statusEl=document.getElementById("status");
var noteEl=document.getElementById("note");
var openEl=document.getElementById("open-app");
function setState(label,note,isError){
  statusEl.textContent=label;
  statusEl.className=isError?"status error":"status";
  noteEl.textContent=note;
}
function parseFragment(fragment){
  if(!fragment)return null;
  var parts=fragment.split(".");
  if(parts.length!==5)return null;
  var roomId=parts[0];
  var guestProof=parts[1];
  var macPub=parts[2];
  var guestId=parts[3];
  var noisePsk=parts[4];
  if(!/^[A-Za-z0-9_-]{16,64}$/.test(roomId))return null;
  if(!/^[A-Za-z0-9_-]{32,128}$/.test(guestProof))return null;
  if(!/^[A-Za-z0-9_-]{43}$/.test(macPub))return null;
  if(!/^[A-Za-z0-9_-]{1,64}$/.test(guestId))return null;
  if(!/^[A-Za-z0-9_-]{43}$/.test(noisePsk))return null;
  return{roomId:roomId,guestProof:guestProof,macPub:macPub,guestId:guestId,noisePsk:noisePsk};
}
var rawHash=window.location.hash?window.location.hash.slice(1):"";
if(window.location.hash&&window.history&&window.history.replaceState){
  window.history.replaceState(null,"",window.location.pathname);
}
var link=parseFragment(rawHash);
rawHash="";
if(!link){
  setState("Invalid guest link","Ask for a new link and open it again.",true);
  return;
}
if(typeof WebSocket!=="function"){
  setState("Browser not supported","Open this link in a newer browser or in Hypergravity.",true);
  return;
}
var appUrl="hypergravity://guest#"+link.roomId+"."+link.guestProof+"."+link.macPub+"."+link.guestId+"."+link.noisePsk;
var scheme=window.location.protocol==="https:"?"wss:":"ws:";
var wsUrl=scheme+"//"+window.location.host+"/v1/wormhole/"+encodeURIComponent(link.roomId)+"?role=guest";
var authenticated=false;
var terminalError=false;
var pingTimer=null;
var ws;
function showOpenLink(show){
  if(!openEl)return;
  if(show&&appUrl){
    openEl.setAttribute("href",appUrl);
    openEl.hidden=false;
  }else{
    openEl.removeAttribute("href");
    openEl.hidden=true;
  }
}
function clearSecrets(){
  link.guestProof="";
  link.macPub="";
  link.noisePsk="";
  appUrl="";
  showOpenLink(false);
}
function stopPing(){
  if(pingTimer!==null){
    clearInterval(pingTimer);
    pingTimer=null;
  }
}
function showHostPresence(online){
  showOpenLink(true);
  if(online){
    setState("Connected","Link verified. Open this link in Hypergravity to view encrypted session updates.",false);
  }else{
    setState("Waiting for Mac","Link verified. The Mac isn’t online right now.",false);
  }
}
setState("Connecting","Checking your link.",false);
ws=new WebSocket(wsUrl);
window.addEventListener("beforeunload",function(){
  stopPing();
  clearSecrets();
});
ws.addEventListener("open",function(){
  ws.send(JSON.stringify({type:"guest_auth",guest_proof:link.guestProof}));
  link.guestProof="";
  pingTimer=setInterval(function(){
    if(ws.readyState===1){
      ws.send('{"type":"wormhole_ping"}');
    }
  },25000);
});
ws.addEventListener("message",function(event){
  if(typeof event.data!=="string"||event.data.length>90000)return;
  var msg;
  try{msg=JSON.parse(event.data);}catch(_){return;}
  if(!msg||typeof msg!=="object")return;
  if(msg.type==="wormhole_pong")return;
  if(msg.type==="wormhole_auth"&&msg.status==="ok"){
    authenticated=true;
    showHostPresence(Boolean(msg.host_online));
    return;
  }
  if(msg.type==="wormhole_peer"&&msg.role==="host"&&authenticated){
    showHostPresence(Boolean(msg.online));
    return;
  }
  if(msg.type==="wormhole_error"){
    terminalError=true;
    clearSecrets();
    if(msg.error==="rate_limited"){
      setState("Too many requests","Wait a moment and reopen the original link.",true);
    }else if(msg.error==="pool_full"){
      setState("Session link is full","Too many guests are viewing right now. Wait a moment and reopen the original link.",true);
    }else if(msg.error==="unauthorized"){
      setState("Link unavailable","This guest link expired or was revoked.",true);
    }else{
      setState("Connection problem","Couldn’t verify this guest link. Reopen the original link to try again.",true);
    }
  }
});
ws.addEventListener("close",function(event){
  stopPing();
  clearSecrets();
  if(terminalError)return;
  if(event.code===4401){
    setState("Link unavailable","This guest link expired or was revoked.",true);
  }else if(event.code===1012){
    setState("Connection closed","The Mac reconnected. Reopen the original link to try again.",true);
  }else{
    setState("Connection closed","Reopen the original link to try again.",true);
  }
});
ws.addEventListener("error",function(){
  stopPing();
  clearSecrets();
  if(!terminalError){
    setState("Connection closed","Reopen the original link to try again.",true);
  }
});
})();`;

// words: draft
const GUEST_VIEWER_HTML =
  `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer"><title>Hypergravity</title><style>${GUEST_VIEWER_STYLE}</style></head><body><main><h1>Hypergravity</h1><hr><p id="status" class="status">Checking link</p><p id="note" class="note">Reading the link locally in this browser.</p><a id="open-app" class="open-app" hidden>Open in Hypergravity</a><noscript><p class="note">Enable JavaScript to open this guest link.</p></noscript></main><script>${GUEST_VIEWER_SCRIPT}</script></body></html>`;

let cachedAssetHashes: Promise<{ styleHash: string; scriptHash: string }> | null = null;

function getAssetHashes(): Promise<{ styleHash: string; scriptHash: string }> {
  if (!cachedAssetHashes) {
    cachedAssetHashes = Promise.all([
      sha256Base64(GUEST_VIEWER_STYLE),
      sha256Base64(GUEST_VIEWER_SCRIPT),
    ]).then(([styleHash, scriptHash]) => ({ styleHash, scriptHash }));
  }
  return cachedAssetHashes;
}

function guestConnectSrc(url: URL): string {
  if (SAFE_HOST_RE.test(url.host)) {
    const scheme = url.protocol === "https:" ? "wss:" : "ws:";
    return `${scheme}//${url.host}`;
  }
  return "'self'";
}

function hasForbiddenViewerQuery(url: URL): boolean {
  for (const key of url.searchParams.keys()) {
    if (FORBIDDEN_VIEWER_QUERY_PARAMS.has(key.toLowerCase())) {
      return true;
    }
  }
  return false;
}

export async function serveGuestViewer(request: Request, url: URL): Promise<Response> {
  if (request.method !== "GET" && request.method !== "HEAD") {
    return new Response("Method Not Allowed", {
      status: 405,
      headers: { Allow: "GET, HEAD" },
    });
  }

  if (hasForbiddenViewerQuery(url)) {
    return new Response("Secrets must stay in the URL fragment", {
      status: 400,
      headers: {
        "cache-control": "no-store",
        "referrer-policy": "no-referrer",
        "x-content-type-options": "nosniff",
      },
    });
  }

  const { styleHash, scriptHash } = await getAssetHashes();
  const headers = new Headers({
    "content-type": "text/html; charset=utf-8",
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "cross-origin-resource-policy": "same-origin",
    "content-security-policy":
      `default-src 'none'; script-src 'sha256-${scriptHash}'; style-src 'sha256-${styleHash}'; ` +
      `connect-src ${guestConnectSrc(url)}; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; img-src 'none'`,
  });

  return new Response(request.method === "HEAD" ? null : GUEST_VIEWER_HTML, {
    status: 200,
    headers,
  });
}
