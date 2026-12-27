"""Stands in for the program that speaks. A sound is as many samples long as its text has letters."""

import json
import os
import sys
import time
import wave
from pathlib import Path

if __name__ == "__main__":
    options = json.loads(sys.argv[1])
    for line in sys.stdin:
        order = json.loads(line)
        answer = {"id": order["id"]}
        if order["do"] == "pack":
            for name, source in order["files"].items():
                data = Path(source).read_bytes()
                if data == b"cannot be packed":
                    answer["error"] = "ValueError in voice.py:1"
                    break
                Path(name).write_bytes(data[: len(data) // 2])
        elif order["text"] == "wait":
            time.sleep(60)
        elif order["text"] == "fail":
            answer["error"] = "KeyError in saying.py:1"
        elif not (Path(options["voices"]) / order["voice"]).is_file():
            answer["error"] = "RuntimeError in speaking.py:1"
        else:
            with wave.open(f"{order['id']}.wav", "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(24000)
                out.writeframes(bytes(2 * int(len(order["text"]) * 1000 / order["speed"])))
        print(json.dumps(answer), flush=True)
    os._exit(0)
