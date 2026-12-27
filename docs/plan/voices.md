# Better voices for reading aloud

Answers, summaries and the morning report are read by one of eight voices that sound like people. The Mac speaks for all devices of a person. What is read never leaves them. This belongs to the [design notes](../contracts.md) and to [speaking.md](speaking.md).

## What a person sees

- The page **Voice** in the settings of the Mac and the iPhone: four women, four men, the voice of the system, and four speeds. A tap chooses a voice and lets them hear it, also before anything was downloaded.
- One button, **Download voices**. It fetches 331 MB once, and 167 MB stay on the Mac. The iPhone keeps nothing.
- Until then, the voice of each device itself reads. Beside the speaker stands a quiet link, **Better voices**, only while something is read. Nothing asks by itself.
- Heart reads until somebody chooses. On a Mac set to British English it is Emma. (Both were picked by ear.)

## Rules

- **Nobody waits in silence.** A text is spoken in parts, the first one ends with the first sentence. When the Mac does not answer, is out of reach, or stops in the middle, the device reads the rest with the best voice of its system.
- **The Mac keeps the choice.** It holds for all devices. An empty choice means that each device uses its own voice.
- **English only.** A text in another language is read by the device, in a voice of that language.
- A conversation that stays on the iPhone is read by the iPhone.
- It speaks behind the same fence as the programs for models: no network, and only its own folder. It ends a minute after the last sentence, so it takes no memory in between. While it speaks it takes up to 800 MB.
- The files have fixed sizes and sums. Anything else is refused.

## How it is built

| Part | What it does |
| --- | --- |
| `server/hypergravity_server/voices/worker/` | The program that speaks. `figures.py` writes out numbers, prices, times and versions, `saying.py` and `guessing.py` turn words into sounds, `speaking.py` and `voice.py` make speech of them |
| `voices/service.py`, `known.py` | Download, choice, samples, and one order at a time |
| `voices/routes.py` | The calls below |
| `tools/voices/` | Makes the word lists, the small network for unknown words, and the samples |
| `shared/Speaking/SpeechScript.swift` | What is worth reading of an answer: no code, paths or tables, but the names in them |
| `shared/Speaking/SpeechParts.swift` | The parts, and which language a text is in |
| `shared/Speaking/SpeechOutput.swift` | Asks for the parts, plays them, and falls back to the voice of the device |
| `shared/Speaking/{MacVoices,VoicesPage}.swift` | The choice on the screen |

## On the wire

`GET /api/voices` and the answers of all changes:

```json
{"state": "none", "why": null, "voice": "af_heart", "speed": 1.0, "progress": 0.0, "line": null,
 "download_bytes": 331293712, "kept_bytes": 167408264,
 "voices": [{"id": "af_heart", "name": "Heart", "english": "american", "person": "woman"}]}
```

`state` is `none`, `coming`, `ready` or `unavailable`. `why` is a sentence when something went wrong or is not possible, `line` one while they come.

| Call | Right | What it does |
| --- | --- | --- |
| `GET /api/voices` | look | See above |
| `PUT /api/voices/choice` `{voice, speed}` | all | `voice` may be empty, `speed` is 0.6 to 1.8 |
| `POST`, `DELETE /api/voices/download` | all | Begins or goes on, and stops. 507 without room on the disk |
| `DELETE /api/voices` | all | Removes them. They can be downloaded again, so the app asks with a plain question |
| `GET /api/voices/{voice}/sample` | look | A few words, `audio/mp4`, part of the app |
| `POST /api/voices/speak` `{text, voice?, speed?, small?}` | look | At most 2,000 characters. `audio/wav`, or `audio/mp4` when `small`. 409 with a sentence when it can't |

An app that meets a helper without these calls gets 404 and reads with the voice of its device.

## Not yet

- Other languages than English.
- Reading goes on while the iPhone is locked.
