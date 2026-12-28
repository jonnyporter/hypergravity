# Lending a model to another computer

The host (for example a Windows PC) runs a model on loopback. The client
(a Mac) owns the session, files, tools, approvals and history. Its paired
iPhone talks only to this Mac. Only model inputs and outputs travel between
computers. The host never runs a requested tool. Do not expose a model API,
HTTP server or WebSocket listener on the network.

## Minimum implementation

Make one invitation on the host, with Everything selected. Paste it into
Places on the Mac. Implement a direct HG3 responder or a relay host, the three
reads below and one answer stream. No project, session, SSH, move, tunnel,
guest, push, load or agent API is required. Reject other paths (HTTP 404 with
`{}`, streams X 4404). The client may ask older computers for
`/api/places/this_mac` and `/api/projects`.

For a smoke test give the host a test model and make a separate disposable
invitation. Write just the link to a private UTF-8 file. Run
`python server/tools/other_computer.py LINK_FILE` from the checkout with
Python 3.12+, cryptography 44+ and websockets 14+. It pairs as Compatibility
test, asks the first available model to say hello and exits 0 on success.
Remove the test device and file afterwards. To test only relay, omit direct
addresses. Diagnostics give zero-based offsets or field names. An
authentication failure identifies the packet, since the cipher cannot tell
which byte was wrong.

[Fixed examples](computers/vectors.json) use public test inputs only. Never
use these keys outside a test. The eight 32-byte inputs are consecutive
blocks of bytes 0 through 255 in file order. The room uses the first 18 bytes
of its block. Hex strings are bytes in transmission order. Hello and answer
omit the TCP length. Each subsequent example includes plaintext, TCP bytes
and the equivalent relay envelope value. Continue with client P frames on
stream 0 up to packet 1025 inclusive. Compare packets 1023 to 1025 without
resetting the counter. Rebuild in server with
`PYTHONPATH=. python tests/test_other_computer.py`.

## Invitation

Use this template with UTF-8 percent-encoded query values.

```text
hypergravity://pair?lan=http%3A%2F%2F192.0.2.8%3A9421&name=Tower&server_id=box&mac=PUBLIC&invite=SECRET&token=0
```

* Keep a stable unique server_id (use a UUID), display name and X25519
  static key pair. mac is the raw 32-byte host public key. invite is a fresh
  random 32-byte secret. Encode both as unpadded base64url. token=0 is inert.
* lan and optional tailscale are address origins, without credentials,
  path or query. They select raw TCP host and port. Supply at least one
  address or the relay triple `relay=https%3A%2F%2Frelay.example&place=ROOM&proof=PROOF`.
  The client tries LAN, Tailscale, then relay.
* Bind the invitation to kind `mac` (the client) and rights on the host.
  Expire in 600 seconds or on dismissal. Consume atomically only after
  opening N. Store the client's public key, secret and rights privately for
  future handshakes. The client keeps its static private key with the host
  public key and secret. Never log links, headers, keys, prompts or errors
  containing them. Remove the pairing and close its lines on revocation.
  Close live lines on downgrade. Never take rights from the client.

## HG3

Use Noise_IKpsk2_25519_AESGCM_SHA256 revision 34, ASCII prologue HG3,
pre-message responder static, fresh ephemeral keys per connection.
All integers here are unsigned big endian. Concatenation adds no separator.

1. Client sends ASCII HG3 then Noise message 1 (e, es, s, ss, payload).
   The payload is the first 16 bytes of SHA-256(ASCII "HG3 secret" followed
   by the invitation bytes). Total 115 bytes, split 3, 32, 48, 32.
2. Decrypt, match the selector to an open invitation or the stored secret
   of this exact client public key. Silently close on malformed messages.
   For a valid greeting with unknown pairing send a single byte 00 and close.
   This unauthenticated hint never erases saved keys.
3. Host sends Noise message 2 (e, ee, se, psk, payload). The PSK is the
   full 32-byte secret. Payload must equal the pinned host public key.
   Total 80 bytes, split 32, 48. With a PSK, each e mixes both hash and key.
4. Split into client-to-host and host-to-client keys in that order. Each
   following packet is AES-256-GCM(frame), empty associated data, tag last
   (16 bytes). Nonce is four zero bytes and the direction's 64-bit packet
   index starting at zero. Before every positive multiple of 1024 apply
   Noise REKEY (first 32 ciphertext bytes for 32 zeros with nonce index
   2^64 minus 1). Keep counting. End the line on failed authentication.
   Never reuse channel state or replay a request on a new line.

## Transport

On TCP prefix every packet including greetings with its two-byte length
excluding the prefix (1 to 65535). Finish greeting and introduction in 5 s
(15 s at relay). No TLS or HTTP preamble on TCP.

For relay use a TLS WebSocket to `wss://relay.example/v1/wormhole/ROOM`,
without redirects. Use a random 18-byte room id, 32-byte host secret and
independent 32-byte client proof. Encode as unpadded base64url. The room
accepts 16 to 64 URL-safe characters. On upgrade send these headers.

| Side | Header | Value |
|---|---|---|
| Host | X-Wormhole-Role | host |
| Host | X-Wormhole-Host-Auth | base64url of 32 bytes HKDF-SHA256 over raw host secret, no salt, UTF-8 info `hypergravity-wormhole-host-v1:ROOM` using the encoded room id |
| Host | X-Wormhole-Client-Auth | proof from link |
| Client | X-Wormhole-Role | client |
| Client | X-Wormhole-Auth | proof from link |

The host connects first. A room binds both proofs. Stop on HTTP 403 or
close 4009 (host replaced). HTTP 503 can mean no host. Allow up to 16
clients with separate Noise state per peer_id. A client sends and receives
one standard padded base64 text per packet, without TCP length. The host
receives and sends that same text wrapped as below.

```json
{"type":"wormhole_frame","peer_id":"p1","envelope":"AA=="}
```

Use the incoming peer_id for replies. Only accept client peers. Empty
envelope ends a line. Handle control texts separately, including
`{"type":"wormhole_peer","role":"client","peer_id":"p1","online":false}`
to drop the line. Host may send `{"type":"wormhole_ping"}` every 25 s and
ignore wormhole_pong. Cap texts at 163840 bytes. Drop all peers on relay
disconnect. Connecting again never resumes an answer.

## Frames

One packet opens to one ASCII kind byte, four bytes of stream number and
up to 65514 bytes of data. JSON and text are UTF-8. Client starts streams
at 1 in increasing order, never reusing numbers. Up to 128 live streams
(X 1013 when busy). Ignore late frames for ended streams. End the line
on invalid frames, unknown future numbers or exceeded credit.

| Kind | Direction | Data |
|---|---|---|
| N | client first, stream 0 | Up to 1024 bytes, e.g. `{"name":"Studio","model":"Mac","app":"2.0.0"}`. No reply unless no longer invited (X 4401 on 0, then close) |
| P, Q | client ping, host pong on 0 | Empty. Client pings after 20 s quiet and allows 5 s. Host ends after 75 s quiet |
| H | client opens, host replies | Request or response head below. body=false means no request bytes follow |
| D, E | either | Body fragments, E last (can be empty). Even an empty response ends with E |
| W | client opens, host accepts | ASCII path then empty W in reply |
| M, T | either | Fragments of one text, T last. A single T suffices |
| G | either | Four bytes of added credit |
| X | either | Two-byte WebSocket close code and optional UTF-8 reason up to 123 bytes. End stream immediately |

Allow 1048576 bytes per stream per direction initially. Each D, E, M or T
costs data length plus 256. Replenish with G as consumed (at 262144 bytes,
also during a long message). Control frames cost nothing. Limit each text
and HTTP response body to 16777216 bytes and queued output to 64 MiB.
Binary WebSocket frames are unnecessary.

## Discovery

Each request uses an H like the first line. Reply with H like the second
and the JSON response in E. No bearer token. Check rights on every route.

```json
{"method":"GET","path":"/health","headers":{},"body":false}
{"status":200,"headers":{"content-type":"application/json"}}
{"server_id":"box","hostname":"Tower","version":"1.0","os":"windows","arch":"x86_64","model_stream":1}
```

Match server_id to the link. os is windows, darwin or linux. arch is
optional. version is for display. Only integer model_stream 1 advertises
this profile. If missing or unknown, keep ordinary pairing and skip
inference. Ignore extra object fields.

```json
{"method":"GET","path":"/api/devices/me","headers":{},"body":false}
{"id":"device1","kind":"mac","rights":"all","route":"lan"}
{"method":"GET","path":"/api/models","headers":{},"body":false}
{"models":[{"id":"m","display_name":"Coder","loaded":false,"state":"ready","uses_tools":true,"thinks":true,"efforts":["low","high"],"context_max":32768}]}
```

Both reads require at least look. Only rights is required for the first.
look and answer may read the list. Only all (Everything) may generate.
Guests get neither. Return only this host's models, never another computer's.
Use unique stable ids (1 to 512 characters), a display_name and a loaded
boolean. Optional state is ready, loading or loaded for usable models.
See [models](models.md) for optional metadata. No paths needed.

## One answer

Client opens W `/ws/models/answer`. Refuse before W acknowledgement with
X 4403 unless the caller has Everything. After W, one text starts one
answer. Version, model_id and nonempty messages are required. Defaults
are tools [], effort "", context_length 0 (automatic), temperature 0.7.

```json
{"version":1,"model_id":"m","messages":[{"role":"user","content":"What time is it?"}],"tools":[{"type":"function","function":{"name":"clock","description":"Read time","parameters":{"type":"object","properties":{}}}}],"effort":"low","context_length":8192,"temperature":0.2}
```

Messages follow Chat Completions roles system, user, assistant and tool.
Content is text or a list of text and inline image parts for vision models.
Never fetch URLs from the input. The Mac removes known secrets before
sending. Pass only the selected local id and validated inputs to loopback.
Do not persist a session. Send each event as a separate JSON text in order.

```json
{"kind":"loading","figures":{"progress":0.4}}
{"kind":"reasoning_delta","text":"I need the clock."}
{"kind":"tool_draft","tool_name":"clock","text":"{"}
{"kind":"tool_calls","tool_calls":[{"id":"c1","name":"clock","arguments_json":"{}"}]}
{"kind":"done","finish_reason":"tool_calls"}
```

Draft text is cumulative. Only complete calls followed by done may run
on the Mac. After local approval and execution a new request can continue.

```json
{"version":1,"model_id":"m","messages":[{"role":"user","content":"What time is it?"},{"role":"assistant","content":"","tool_calls":[{"id":"c1","type":"function","function":{"name":"clock","arguments":"{}"}}]},{"role":"tool","tool_call_id":"c1","content":"10:30"}]}
{"kind":"waiting"}
{"kind":"reading","figures":{"progress":0.5,"tokens":20,"total":40,"seconds_left":1}}
{"kind":"content_delta","text":"10:30"}
{"kind":"speed","figures":{"kept":10,"read":30,"written":4,"read_seconds":0.4,"write_seconds":0.2,"guessed":0}}
{"kind":"done","finish_reason":"stop"}
```

Send loading while loading (progress 0 to 1). Waiting, remembering,
reading (seconds_left may be null), thinking, drafts and speed are optional.
Speed counts tokens, including kept input separately from newly read input.
Send exactly one terminal event, done (stop, length or tool_calls) or
`{"kind":"error","code":"unavailable"}` (also invalid_request or failed).
Never forward raw errors. Close with X 1000. On client X, disconnect or
loss of rights cancel immediately, including while loading or waiting for
the first word. A break before done means an incomplete answer. Keep
partial words and wait for the person to send again.
