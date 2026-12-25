# Hypergravity Wormhole v2: Zero-Knowledge E2EE Tunnel Protocol

Wormhole lets Hypergravity iOS connect to your Mac from anywhere (LTE, 5G, remote Wi-Fi) with **zero sign-in and zero extra apps**. Your Mac daemon and iPhone both make outbound `wss://` connections to the Cloudflare Workers + Durable Objects relay (`https://oovra-relay.pages.dev`). All traffic is end-to-end encrypted with AES-256-GCM using per-connection negotiated session keys before leaving your devices.

The relay itself is the Worker in `relay/`. Its public address belongs to a small Pages project (`relay/address/`) that hands every request to that Worker. Once the DNS of oovra.net is at Cloudflare, `relay.oovra.net` can be added to the same project. The Worker's own address still works, and all of them lead to the same rooms.

## 1. Pairing Parameters
Added to the local Mac CLI pairing URI (`hypergravity://pair?...`) only (never exported over network `/api/pairing` or `/api/pairing/qr.png`):
- `wormhole`: Canonical relay HTTPS origin (e.g., `https://oovra-relay.pages.dev`; cleartext `http://` is only permitted for explicit loopback test hosts `127.0.0.1`, `localhost`, `::1`).
- `room`: 16-64 char URL-safe random `wormhole_room_id`.
- `ekey`: 32-byte random `master_key`, base64url-encoded without `=` padding.

The Mac also persists a separate 32-byte random `wormhole_host_secret` (base64url without padding) on disk only. It is never included in QR codes, pairing URIs, or API responses. Whenever any of `wormhole_room_id`, `wormhole_key_b64`, or `wormhole_host_secret` is missing or rotated, all three are regenerated atomically together.

## 2. Cryptographic Key Derivation (HKDF-SHA256, RFC 5869)

### Root Keys
- `master_key`: 32-byte raw key decoded from `ekey`.
- `host_secret`: 32-byte raw key decoded from `wormhole_host_secret` (Mac only).
- Derived values (32 bytes each, salt `b""`):
  - `client_proof = base64url_nopad(HKDF-SHA256(master_key, salt=b"", info=f"hypergravity-wormhole-auth-v1:{room}".encode("utf-8"), length=32))`
  - `handshake_key = HKDF-SHA256(master_key, salt=b"", info=f"hypergravity-wormhole-hs-v2:{room}".encode("utf-8"), length=32)`
  - `host_proof = base64url_nopad(HKDF-SHA256(host_secret, salt=b"", info=f"hypergravity-wormhole-host-v1:{room}".encode("utf-8"), length=32))`

### Per-Peer v2 Session Keys
After exchanging fresh 16-byte random nonces `cn` (client) and `hn` (host):
- `salt = base64url_decode(cn) || base64url_decode(hn)` (32 bytes)
- `m2i_key = HKDF-SHA256(master_key, salt=salt, info=f"hypergravity-wormhole-m2i-v2:{room}".encode("utf-8"), length=32)` (Mac -> iOS AES-256-GCM)
- `i2m_key = HKDF-SHA256(master_key, salt=salt, info=f"hypergravity-wormhole-i2m-v2:{room}".encode("utf-8"), length=32)` (iOS -> Mac AES-256-GCM)

## 3. WebSocket Relay Endpoint & Room Authentication
- Connect to: `wss://<relay_host>/v1/wormhole/<room>` (HTTP redirects are refused so room credentials never cross origins).
- **Host (Mac) headers:**
  - `X-Wormhole-Role: host`
  - `X-Wormhole-Host-Auth: <host_proof>`
  - `X-Wormhole-Client-Auth: <client_proof>`
- **Client (iOS) headers:**
  - `X-Wormhole-Role: client`
  - `X-Wormhole-Auth: <client_proof>`
- **Room binding & lifecycle:**
  - On first host attach, the Durable Object persists `{ hostHash: SHA-256(host_proof), clientHash: SHA-256(client_proof), currentHostId }`.
  - Subsequent host replacements require both `hostHash` and `clientHash` to match (HTTP `403` otherwise). Previous host sockets are closed with `4009` ("Host superseded"), and all existing client sockets are closed with `1012` ("Host reconnected") so clients reconnect and run a fresh v2 handshake.
  - Client connections require an initialized room (HTTP `503` otherwise) and matching `clientHash` (HTTP `403` otherwise). Up to 4 concurrent clients are allowed; a 5th client evicts the least-recently-active open client with `1012`.
  - Rooms schedule a 30-day expiry alarm refreshed on host attach; if no host is connected when the alarm fires, all room storage is deleted.
- **Relay control frames (cleartext metadata only):**
  - Keepalive: client/host sends `{"type":"wormhole_ping"}`, relay auto-responds `{"type":"wormhole_pong"}` without waking the Durable Object from hibernation.
  - Peer presence: relay sends `{"type":"wormhole_peer","role":"host"|"client","online":true|false,"peer_id":"..."}`.
- **Relay routed frames (unicast only, max 16 MiB UTF-8 byte length in both directions):**
  - Client -> Relay: sends the handshake or E2EE envelope JSON string directly.
  - Relay -> Host: wraps as `{"type":"wormhole_frame","peer_id":"<uuid>","envelope":"<json_str>"}`.
  - Host -> Relay: sends `{"type":"wormhole_frame","peer_id":"<uuid>","envelope":"<json_str>"}`. Sender must be `currentHostId` and `peer_id` must be a valid canonical UUID; missing or invalid `peer_id` is dropped (never broadcast).
  - Relay -> Client: forwards `<json_str>` directly to the single open client matching `peer_id`.

## 4. Per-Peer v2 Handshake
Every client connection MUST complete a v2 handshake before any encrypted application data frame is accepted:

1. **Client -> Mac (`wormhole_hello`):**
   ```json
   {
     "v": 2,
     "type": "wormhole_hello",
     "cn": "<16-byte random client nonce, base64url no padding>"
   }
   ```
2. **Mac -> Client (`wormhole_welcome`):**
   Mac generates a 16-byte random `hn` (base64url no padding), computes:
   `sig = base64url_nopad(HMAC-SHA256(handshake_key, f"v2:{room}:{cn}:{hn}".encode("utf-8")))`
   derives `m2i_key` and `i2m_key`, resets per-peer sequence counters to `0`, and sends:
   ```json
   {
     "v": 2,
     "type": "wormhole_welcome",
     "cn": "<client nonce echoed>",
     "hn": "<16-byte random host nonce, base64url no padding>",
     "sig": "<32-byte HMAC-SHA256 tag, base64url no padding>"
   }
   ```
3. **Client verification:**
   Client verifies `v == 2`, `cn` matches its sent nonce, `hn` decodes to 16 bytes, and `sig` matches `HMAC-SHA256(handshake_key, f"v2:{room}:{cn}:{hn}")` using constant-time comparison before deriving `m2i_key`/`i2m_key` and enabling data traffic.

## 5. E2EE Data Envelope Format (v2)
```json
{
  "v": 2,
  "s": 1,
  "n": "<12-byte random nonce, base64url no padding>",
  "c": "<AES-256-GCM ciphertext || 16-byte tag, base64url no padding>"
}
```
- `v`: Must be integer `2`.
- `s`: Strictly increasing positive integer per negotiated peer session (`1, 2, 3, ...`). Receiver rejects any frame with `s <= last_recv_seq` or any data frame received before the v2 handshake completes.
- `AAD`: `f"{room}:{direction}:{cn}:{hn}:{s}".encode("utf-8")` where `direction` is `"m2i"` (Mac -> iOS) or `"i2m"` (iOS -> Mac).

## 6. Multiplexed Inner Plaintext Messages
### REST RPC
- iOS -> Mac:
  ```json
  {
    "kind": "http_req",
    "req_id": "uuid",
    "method": "GET",
    "path": "/api/status",
    "headers": {"Authorization": "Bearer ...", "Content-Type": "application/json"},
    "body_b64": ""
  }
  ```
- Mac -> iOS (body <= 256 KiB):
  ```json
  {
    "kind": "http_resp",
    "req_id": "uuid",
    "status": 200,
    "content_type": "application/json",
    "body_b64": "..."
  }
  ```
- Mac -> iOS (chunked response for body > 256 KiB, up to 32 MiB cap; larger responses return bounded encrypted HTTP `413`):
  ```json
  {
    "kind": "http_resp_chunk",
    "req_id": "uuid",
    "status": 200,
    "content_type": "application/json",
    "idx": 0,
    "total": 4,
    "body_b64": "<base64 of up to 256 KiB raw bytes>"
  }
  ```
  Chunks are sent in index order `0 .. total-1`, releasing the Mac send lock between chunks so live chat and approvals are never starved.

### Session WebSocket Tunnel
- iOS -> Mac: `{"kind": "ws_open", "channel_id": "uuid", "session_id": "uuid", "auth": "Bearer <token>"}`
- Mac -> iOS: `{"kind": "ws_opened", "channel_id": "uuid", "session_id": "uuid"}` or `{"kind": "ws_closed", "channel_id": "uuid", "code": 4401, "reason": "..."}` (unknown/not-open channels close with `1012` so clients retry cleanly).
- iOS -> Mac: `{"kind": "ws_send", "channel_id": "uuid", "payload": { ...ClientEvent... }}`
- Mac -> iOS: `{"kind": "ws_event", "channel_id": "uuid", "payload": { ...ServerEvent... }}`
- Either direction: `{"kind": "ws_close", "channel_id": "uuid"}`
