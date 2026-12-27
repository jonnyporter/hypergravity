"""Makes the few seconds of each voice that a person can hear before any voice is on the Mac.

python samples.py <the folder with the voices, as Hypergravity keeps them> <where the samples go>

It needs MLX, so run it with the packages of our engine for models.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

SERVER = Path(__file__).resolve().parents[2] / "server"
# Heard, not read: every voice says it, with its own name. About five seconds.
TEXT = "Hi, I’m {name}. I can read your answers to you, so you can do something else."  # words: draft

if __name__ == "__main__":
    voices, out = map(Path, sys.argv[1:3])
    sys.path.insert(0, str(SERVER))
    from hypergravity_server.voices.known import VOICES

    options = {"packages": [path for path in sys.path if path.endswith("site-packages")], "voices": str(voices.resolve())}
    orders = [
        {"do": "speak", "id": number, "text": TEXT.format(name=voice.name), "voice": voice.id}
        for number, voice in enumerate(VOICES)
    ]
    with tempfile.TemporaryDirectory() as folder:
        done = subprocess.run(
            [sys.executable, "-I", "-B", str(SERVER / "hypergravity_server/voices/worker/start.py"), json.dumps(options)],
            input="".join(json.dumps(order) + "\n" for order in orders), capture_output=True, text=True, cwd=folder, check=True,
        )
        for line, voice in zip(done.stdout.splitlines(), VOICES, strict=True):
            answer = json.loads(line)
            subprocess.run([
                "/usr/bin/afconvert", "-f", "m4af", "-d", "aac", "-b", "64000", f"{folder}/{answer['id']}.wav",
                str(out / f"{voice.id}.m4a"),
            ], check=True)
            print(voice.name, answer["seconds"], "s")
