# The channel between a phone and the Mac

Everything a phone and the Mac say to each other goes through one encrypted channel, at home, through
Tailscale and through the relay. Nothing else is open to the network: the web server of the helper listens
on 127.0.0.1 only, for the app, `hyg` and other programs on the same Mac.

| | Mac | Phone |
|---|---|---|
| Handshake | `server/hypergravity_server/noise.py` | `shared/Networking/Noise.swift` |
| Keys, who may come in | `devices.py` | `PhoneKeys.swift` |
| Requests and sessions | `channel.py` | `MacChannel.swift` |
| What carries the packets | `door.py` (network), `relay.py` | `MacLine.swift` |
| Phones from before version 3 | `before.py` | `MacBefore.swift` |
| Programs on the Mac itself | `callers.py` | |

## Keys

- **The Mac** has one X25519 key pair. The private half is in its settings file (`mac_key`).
- **A pairing code** holds the public key of the Mac, a random secret of 32 bytes, and the addresses. It is
  good for one phone and for ten minutes, and only until the window that shows it is closed.
- **A phone** makes its own X25519 key pair when it reads the code. The private half never leaves the
  phone: it is in its Keychain, not in a backup and not on the next phone.
- The Mac keeps the public key and the secret of each phone. So every phone can be taken back alone, and
  whoever reads the file of the Mac still cannot come in as a phone.

## Handshake

`Noise_IKpsk2_25519_AESGCM_SHA256`, revision 34 of the [Noise specification](https://noiseprotocol.org/noise.html).
It is the handshake of WireGuard with the ciphers that CryptoKit has. The prologue is `HG3`.

```
phone → Mac   "HG3"  e  encrypted(own public key)  encrypted(which secret)        115 bytes
Mac → phone          e  encrypted(public key of the Mac)                           80 bytes
```

- *Which secret* is the first 16 bytes of SHA-256(`HG3 secret` + secret). It does not give the secret away.
- The phone checks that the payload of the answer is the public key it knows from the code.
- A stranger, whose message was not made for this Mac, gets no answer at all. A phone that is not known
  here (taken back, code used or too old) gets the single byte `00`. This byte is not protected, so a phone
  shows it only when no way worked, and never deletes its keys because of it.
- The Mac writes nothing down after the first message, because anybody can send an old one again. A new
  phone is only added, and the code used up, when its next packet opens. That one needs the answer.

After it there is one key for each direction. Every packet is AES-256-GCM with the number of the packet as
the nonce, which is not sent. After 1024 packets in a direction its key is replaced (`REKEY`). A packet that is
missing, doubled, moved, changed or cut does not open, and then nothing opens any more: both sides end the
line and the phone greets again, with new keys.

## Lines

- **Network, TCP**: two bytes of length, high byte first, before each packet. The first packet has to be a
  first message of 115 bytes, and the second the short introduction (`N`). HTTP gets one answer, see below.
  Anything else gets none.
- **Relay** ([WORMHOLE.md](WORMHOLE.md)): each packet is one text in base64. An empty text says that the Mac has ended this line. Texts that
  begin with `{` are from the relay itself.

## Frames

A packet is at most 65535 bytes and holds one frame: kind (1 byte), stream (4 bytes, high byte first), data.

| Kind | Stream | From | Data |
|---|---|---|---|
| `N` | 0 | phone, first and once | JSON `{"name", "model", "app"}`, at most 1024 bytes |
| `P` / `Q` | 0 | phone / Mac | Nothing. Are you there? Yes |
| `H` | new | phone | JSON `{"method", "path", "headers", "body"}`, a request. `body` says that `D` and `E` follow |
| `H` | same | Mac | JSON `{"status", "headers"}`, the answer to it |
| `D` | same | both | A piece of the body |
| `E` | same | both | The last piece, perhaps empty. Only this makes a body whole |
| `W` | new | phone | The path `/ws/sessions/{id}` or `/ws/files`. The Mac answers with `W` |
| `M`, `T` | same | both | A piece of a text, and its last piece. A text is UTF-8 and at most 16 MB |
| `G` | same | both | 4 bytes: so many more bytes may be sent |
| `X` | same | both | 2 bytes of a code as for a WebSocket, then a reason: this stream is over |
| `X` | 0 | Mac | 4401: not known after all. The line ends |

- The phone numbers its streams from 1 upward and never uses a number twice. A number that was never
  opened ends the line. Frames for a stream that has ended are ignored, they may still have been on their way.
- **Room**: in each stream and direction 1 MB (1,048,576 bytes) of `D`, `E`, `M` and `T` may be on its way, where each
  of them counts 256 bytes more than it has. The reader allows more with `G` as it takes them. So one slow reader holds
  up nobody else, and nothing piles up in memory. A text that is longer than this is taken in pieces, but only once
  everything before it was taken.
- An answer may end before its request was sent. The phone stops sending then.
- The phone asks `P` after 20 quiet seconds and gives the Mac 5 to answer. The Mac ends a line after 75
  quiet seconds, or when 64 MB wait for a phone that never reads. At most 128 streams are open at once, more
  are refused with `X` 1013.

## The pairing code

`hypergravity://pair?lan=...&tailscale=...&name=...&server_id=...&mac=...&invite=...&token=0`, and with the relay
`&relay=...&place=...&proof=...`. `mac` is the public key of the Mac, `invite` the secret for one phone. `token=0` means
nothing. An older app reads the code because of it, asks the Mac, and shows what the Mac says then.

`POST /api/pairing` makes one, `DELETE /api/pairing` ends those that were not used, `POST /api/pairing/rotate` starts over
with new keys and without any phone. `GET /api/devices` lists the phones, `DELETE /api/devices/{id}` takes one back. All
of these are for this Mac only, but a phone may take itself off the list (`DELETE /api/devices/me`).

## Phones from before version 3

They had one key for everything, which went through the Wi-Fi as it is and could be read in the settings file by every
program. So it opens nothing any more, and nothing can bring such a phone over by itself: whoever has listened could do
the same. Its person scans the code once. All else stays: sessions, settings, addresses and the id of the Mac.

- **An old app, at home or through the relay** (`before.py`): `GET /health` says who this is, without which the app would
  only show that nobody answers. Every other request gets `426` with one sentence that the app shows.
- **A new app on such a phone** (`MacBefore.swift`) says why it needs the code. It calls at home with a hash of the
  old key in a header, so the Mac knows that it is there. A Mac that was not updated yet is told apart by its answer.
- **The app on the Mac** opens the window with the code once, when `old_phone_here` in `GET /api/devices` says that such
  a phone has called in the home network. Not when it called from far away, since nobody is there to scan it.
- The hash of the old key and the old room at the relay are forgotten with the first phone that is paired, or by *start
  over*. `before.py` and `MacBefore.swift` can go when nobody has such a phone any more.

## Programs on the Mac itself

They need no channel: plain HTTP on 127.0.0.1 with the token from the settings file (`0600`). Every program of the person
can read that file, also one that an agent has started, and with the token alone it could say yes to its own questions. So
the helper also asks macOS which program holds the other end of the connection (`callers.py`, with libproc). What the
helper has started, and everything that was started from there, also what has left its parent, gets `403`. That goes for
`hyg` in the hands of an agent too. The Mac app and what the person starts in Terminal come in as before.

Commands run by the helper's own shell tool and project checks get rules that deny access to the settings file,
even when they may write outside the project. If macOS cannot apply the rules, or the file has another hard link,
the helper does not start them. External agents run their own tools and have their own rules.

This stops an agent that tries what is near. It does not stop a program that is made to get around it:

- It can let somebody else work for it: Terminal (`open x.command`), launchd, Docker, or a proxy that runs already.
- When the helper was started in Terminal and not by the app, a program that has left its parent (a double `fork`) looks like
  one of the person, since macOS keeps both together with Terminal. So does one that has stayed behind from an earlier
  start of the app.
- It can read and change the database, the settings file and the app's own Python files, and it can end the helper and take
  its port. A phone that was written into the settings file by hand is let in after the next start. The list shows it.
- An agent that the person has started elsewhere, such as in Terminal, is a program of the person.

A key in the Keychain that only the app may read would hide the key of the Mac from the first two, but not stop them, since
the same program could still install itself to run forever. It would also keep every phone out when the helper runs from
Terminal, or when the app is signed by somebody else. Only a wall around the agent helps here: its sandbox, or an account
of its own.

## What it protects

| Somebody | Gets |
|---|---|
| in the same Wi-Fi, listening | Sizes and times. Not which phone it is |
| in the middle, changing things | A connection that ends. Never a wrong or half answer that looks right |
| who recorded everything for years and gets **all** keys later | Which phone called, and nothing that was said |
| who runs the relay | The same as in the middle, and the public address of both |
| with a stolen, unlocked phone | What the app shows, until the phone is taken back on the Mac |
| with a copy of the settings file of the Mac | Can pose as this Mac to its phones, if they also get between them. Cannot come in as a phone. *Start over* ends it |
| who sees a code before the phone has used it | Can come in instead. The phone is refused then, and the list shows the other one |

It does not hide that Hypergravity is used, how much, and when. It is as strong as X25519: a quantum computer
that breaks this could read recordings, except where the secret of the code stayed secret as well.

## Why this pattern

- `NNpsk0` (first draft): with the file of the Mac somebody could act as **every** phone, to the Mac as well.
- `KK`: needs both public keys before, so it could not pair a new phone.
- `XXpsk3`: hides a little more (an old recording and the key of the Mac do not tell which phone called), but the
  Mac has to answer every stranger, and it takes one more round trip.
- `IKpsk2`: one round trip, silent to strangers, and a stolen key of the Mac lets nobody act as a phone.
- TLS 1.3 with a pinned certificate would do at home, but the relay only passes on texts. There a channel of our
  own is needed anyway, and one is less code than two.

Both sides are tested against the public vector of this pattern (`tests/Channel/Tests/ChannelTests/vector.json`),
against each other, and with somebody in between who drops, repeats, swaps, cuts, changes, reflects and holds
back packets.
