"""Measure a finished app in a disposable Mac account with no other copy running.

python3 bench/rest.py /path/to/Hypergravity.app
Use an empty folder for the test session. Only the app process is counted.
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def seconds(value: str) -> float:
    result = 0.0
    for part in value.strip().split(":"):
        result = result * 60 + float(part)
    return result


def cpu(pid: int) -> float:
    return seconds(subprocess.check_output(["/bin/ps", "-p", str(pid), "-o", "time="], text=True))


def measure(app: subprocess.Popen[bytes], label: str, instruction: str, marker: Path | None = None) -> None:
    input(f"{instruction}\nPress Return and arrange the windows within ten seconds. ")
    time.sleep(10)
    if app.poll() is not None:
        raise SystemExit("The test app closed.")
    if marker and not marker.exists():
        raise SystemExit("The stand-in session has not started.")
    start = time.monotonic()
    before = cpu(app.pid)
    time.sleep(60)
    used = cpu(app.pid) - before
    elapsed = time.monotonic() - start
    if marker and time.time() - marker.stat().st_mtime > 2:
        raise SystemExit("The stand-in stopped during measurement.")
    print(f"{label}: {used:.2f} CPU seconds in {elapsed:.2f} s, {100 * used / elapsed:.2f}% of one core")


def run(bundle: Path, folder: Path) -> None:
    fixture = Path(__file__).resolve().parents[1] / "server/tests/support/fake_agents.py"
    agent = folder / "claude"
    agent.write_text(f"#!{sys.executable}\n" + fixture.read_text())
    agent.chmod(0o700)
    (folder / "measure").touch()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("HYPERGRAVITY_")}
    env.update(HOME=str(folder), HYPERGRAVITY_PORT=str(port), HYPERGRAVITY_AGENTS_IN=str(folder),
               HYPERGRAVITY_KEEP_PATH="1", HYPERGRAVITY_LM_STUDIO_URL="http://127.0.0.1:9")
    with subprocess.Popen([bundle / "Contents/MacOS/Hypergravity"], env=env) as app:
        try:
            measure(app, "Rest", "Finish setup. Put the start page in front and leave it alone.")
            measure(app, "Covered", "Cover the entire app window with another window.")
            measure(app, "Working", "Send measure to the test Claude Code and put This Mac in front.",
                    folder / "streaming")
        finally:
            if app.poll() is None:
                input("Stop the test session, quit the test app and press Return. ")
                app.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    with tempfile.TemporaryDirectory() as folder:
        run(parser.parse_args().bundle, Path(folder))
