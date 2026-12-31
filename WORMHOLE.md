# The relay

Away from home a phone and your computer meet at a relay. Both call it, so nothing has to be opened at home. It passes on
texts and can read none of them: what is in them is the same channel as at home, see [CHANNEL.md](CHANNEL.md).

The relay is the Worker in `relay/`. Its public address, `https://oovra-relay.pages.dev`, belongs to a small Pages
project (`relay/address/`) that hands every request to that Worker. Once the DNS of oovra.net is at Cloudflare,
`relay.oovra.net` can be added to the same project. The Worker's own address still works, and all of them lead to the
same rooms. In the code and in the relay's own words it is still called *wormhole*.

## A room

Each computer has one room, `wss://<relay>/v1/wormhole/<room>`. Its name is random (`wormhole_room_id` in the settings file).
Redirects are not followed, so what opens a room goes nowhere else.

| | Header | What it is |
|---|---|---|
| Host | `X-Wormhole-Role: host` | |
| | `X-Wormhole-Host-Auth` | HKDF-SHA256(`wormhole_host_secret`, info `hypergravity-wormhole-host-v1:<room>`), never leaves the host except for this |
| | `X-Wormhole-Client-Auth` | The proof that phones will show |
| Phone | `X-Wormhole-Role: client` | |
| | `X-Wormhole-Auth` | The same proof, `proof` in the pairing code |

- Proofs are 32 bytes in base64url without padding. The relay keeps their SHA-256 with the first call of the host. A
  host with other ones gets 403, a phone 403, and a phone in a room without a host 503.
- The proof only opens the room. It is worth nothing on the host, where every phone needs keys of its own.
- A second host with the right proofs takes the place of the first, which is told so with the code 4009 and does not
  try again. All phones are sent away with 1012 then, and come back.
- At most 16 phones are in a room. A seventeenth takes the place of the one that was quiet for longest.
- A room without a host for 30 days is forgotten.

## What goes through it

- **Phone to relay**: a packet of the channel in base64, one text for each.
- **Relay to Mac**: `{"type":"wormhole_frame","peer_id":"<which phone>","envelope":"<the text>"}`.
- **Mac to relay**: the same, for one phone.
- **Relay to phone**: the text alone. An empty one says that the Mac has ended this line.
- **From the relay itself**: `{"type":"wormhole_peer","role":"host"|"client","online":true|false,"peer_id":"..."}`, and
  `{"type":"wormhole_pong"}` for `{"type":"wormhole_ping"}`.

The relay sees which room, both public addresses, sizes and times. It can hold back everything or cut the line. It
cannot read, change, repeat, move or leave out anything without ending the connection.

## Before version 3

The relay had an encryption of its own (`v2`): AES-256-GCM with keys from the one key of the code (`ekey`) and two
random numbers for each connection. Repeating, turning around and mixing connections was refused. These were its
faults, each shown with the old code:

- The one key of the code was the same for every phone and for the Mac, and never changed by itself. Whoever had seen the
  code once was all of them.
- Nothing was secret for later: with that key every old recording could be opened, and inside of it was the token that
  opened everything at home as well.
- The numbers of the frames only had to go up. The relay could leave out one frame, such as the "deny" for a
  command, and nobody noticed.
- A greeting that the relay made up threw a working phone out.
- 100 kB of a body were 178 kB at the relay. Now they are 134 kB.

After the update the Mac keeps the old room open, but only to tell a phone from then what it has to do (`before.py`).
No request from there reaches the app. The room and its key go as soon as the first phone is paired anew.

## Run your own relay

In `relay/`, with Node and a Cloudflare account, run `npm ci` and `npx wrangler login`.
Enable workers.dev in your account. Keep the Worker name and Durable Object migration
in wrangler.jsonc. Account selection stays in your shell. Deploy from this folder
with the following command, replacing the placeholder with your dashboard account ID.

```sh
CLOUDFLARE_ACCOUNT_ID="your-account-id" npm run deploy -- --var RELAY_MODE:public
```

Use the HTTPS origin printed by Wrangler, without a path. The Pages proxy is optional.
Quit the Mac app and stop the helper. In the existing `~/.hypergravity/config.json`
set `"wormhole_url": "https://hypergravity-wormhole.your-subdomain.workers.dev"`.
Keep all other fields. For a standalone helper you can instead set
`HYPERGRAVITY_WORMHOLE_URL` in its environment. Start the Mac app again.
The Mac uses the helper's address. Pair the phone again using its new code,
which carries the address and room proof. Test away from Wi-Fi.

Notifications are optional. Set APNS_BUNDLE_ID in wrangler.jsonc to your phone
app's bundle ID. Use `npx wrangler secret put` once for each of APNS_KEY_P8
(the entire Apple key), APNS_KEY_ID and APNS_TEAM_ID. Keep them out of Git.

## Control relay access

Set the text variable `RELAY_MODE` on the Worker under Settings > Variables and Secrets.
Choose Deploy after editing it. Check `/health` for the active mode. This affects every
address connected to this Worker. Clients cannot change the setting.

| Value | Effect |
| --- | --- |
| `public` | Computers may register new rooms. Existing rooms still require their credentials. |
| `restricted` | Allow established rooms with matching proofs. New registrations get a temporary refusal. A phone may still pair with a registered computer. |
| `disabled` | Stop relaying, including new connections and restored sockets. The health endpoint stays available. |

Missing or invalid values disable service. Room expiry still applies. A change may
interrupt active connections as Cloudflare rolls it out. Direct LAN traffic is independent.
For later deployments, omit the initial `--var RELAY_MODE:public` override so the existing
mode is preserved. Local development can use `npm run dev -- --var RELAY_MODE:public`.
Service pauses do not stop incoming requests, retries or storage charges.
