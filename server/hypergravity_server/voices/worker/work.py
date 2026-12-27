"""What the program does: it waits for orders, one JSON object in each line, and answers each with one.

- `{"do": "speak", "id": 1, "text": "...", "voice": "af_heart", "speed": 1.0}` makes the sound file `1.wav` in the
  folder that the program was started in, and is answered with `{"id": 1, "seconds": 3.9}`.
- `{"do": "pack", "id": 2, "files": {"model": "/where/it/is"}}` makes the smaller files that are kept, under the names
  before each one, and is answered with `{"id": 2}`.

When something goes wrong the answer is `{"id": 1, "error": "..."}`, for the log and not for people. It says where
that was, and nothing of the text.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
import wave
from pathlib import Path
from typing import Any

import mlx.core as mx

from .speaking import Speaker
from .voice import RATE, pack

# What it keeps ready for the next sentence. Without a limit these are several gigabytes.
_KEPT = 200_000_000


def main(options: dict[str, Any]) -> None:
    # What a library prints must not get between the answers.
    answers = os.fdopen(os.dup(1), "w", encoding="ascii")
    os.dup2(2, 1)
    mx.set_cache_limit(_KEPT)
    speaker: Speaker | None = None
    for line in sys.stdin:
        order = json.loads(line)
        answer: dict[str, Any] = {"id": order["id"]}
        try:
            if order["do"] == "pack":
                _pack(order["files"])
            else:
                speaker = speaker or Speaker(Path(options["voices"]))
                samples = speaker.speak(order["text"], order["voice"], order.get("speed", 1.0))
                _write(Path(f"{order['id']}.wav"), samples)
                answer["seconds"] = round(samples.shape[0] / RATE, 3)
        except Exception as exc:
            place = traceback.extract_tb(exc.__traceback__)[-1]
            answer["error"] = f"{type(exc).__name__} in {Path(place.filename).name}:{place.lineno}"
        answers.write(json.dumps(answer) + "\n")
        answers.flush()


def _pack(files: dict[str, str]) -> None:
    for name, source in files.items():
        raw = mx.load(source, format="safetensors")
        small = pack(raw) if name == "model" else {"voice": raw["voice"].astype(mx.float16)}
        mx.save_safetensors(f"{name}.safetensors", small)
        os.replace(f"{name}.safetensors", name)


def _write(file: Path, samples: mx.array) -> None:
    whole = mx.clip(samples * 32767, -32767, 32767).astype(mx.int16)
    with wave.open(str(file), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(bytes(memoryview(whole)) if whole.shape[0] else b"")
