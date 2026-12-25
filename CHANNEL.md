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
  first message of 115 bytes. Anything else, such as HTTP from an older app, gets one `426 Upgrade Required`.
- **Relay**: each packet is one text in base64. An empty text says that the Mac has ended this line. Texts that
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
| `W` | new | phone | A path, opens a session. The Mac answers with `W` |
| `M`, `T` | same | both | A piece of a text, and its last piece. A text is UTF-8 and at most 16 MB |
| `G` | same | both | 4 bytes: so many more bytes may be sent |
| `X` | same | both | 2 bytes of a code as for a WebSocket, then a reason: this stream is over |
| `X` | 0 | Mac | 4401: not known after all. The line ends |

- The phone numbers its streams from 1 upward and never uses a number twice. A number that was never
  opened ends the line. Frames for a stream that has ended are ignored, they may still have been on their way.
- **Room**: in each stream and direction 1 MB of `D`, `E`, `M` and `T` may be on its way. The reader allows
  more with `G` as it takes them. So one slow reader holds up nobody else, and nothing piles up in memory.
- An answer may end before its request was sent. The phone stops sending then.
- The phone asks `P` after 20 quiet seconds and gives the Mac 5 to answer. The Mac ends a line after 75
  quiet seconds, or when 64 MB wait for a phone that never reads. At most 128 streams are open at once, more
  are refused with `X` 1013.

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
