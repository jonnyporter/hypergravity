"""Synthetic BGRA changes on a Hands pipe. No window, display or video hardware."""

import base64
import json
import sys
import time
import zlib

WIDTH, HEIGHT = 1280, 720
COLOR = bytes((40, 120, 230, 255))
PAPER = bytes((254, 254, 254, 255))


def main() -> None:
    assert sys.argv[1:] == ["--screen"]
    desktop = bytearray(PAPER * (WIDTH * HEIGHT))
    n = 0
    for line in sys.stdin:
        request = json.loads(line)
        if request["do"] == "start":
            result = {"done": True}
        elif request["do"] == "next":
            # Move a selection across a line on a still page.
            at = time.monotonic_ns()
            i = (180 * WIDTH + n * 24) * 4
            desktop[i - 96:i] = PAPER * 24
            desktop[i:i + 512] = COLOR * 128
            packet = at.to_bytes(8, "big") + zlib.compress(desktop, 1)
            result = {"frame": base64.b64encode(packet).decode()}
            n += 1
        else:
            return
        print(json.dumps({"id": request["id"], "ok": result}), flush=True)


if __name__ == "__main__":
    main()
