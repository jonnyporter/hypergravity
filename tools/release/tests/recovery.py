"""Test the two terminal confirmations and a full key rollover in the trial checkout."""

import base64
import json
import os
import pty
import secrets
import select
import signal
import subprocess
import sys
from pathlib import Path


def terminal(command: list, replies: list[tuple[bytes, bytes]], succeeds: bool = True) -> None:
    child, master = pty.fork()
    if not child:
        os.execv(command[0], command)
    output = b""
    try:
        pending = replies.copy()
        while True:
            if not select.select([master], [], [], 45)[0]:
                raise TimeoutError("No terminal response")
            block = os.read(master, 4096)
            if not block:
                break
            output += block
            if pending and pending[0][0] in output:
                _, data = pending.pop(0)
                os.write(master, data + b"\n")
        _, result = os.waitpid(child, 0)
        child = 0
        for _, data in replies:
            if len(data) > 12 and data in output:
                raise AssertionError("Passphrase echoed")
        assert not pending and (result == 0) == succeeds, output[-600:]
    finally:
        os.close(master)
        if child:
            os.kill(child, signal.SIGKILL)
            os.waitpid(child, 0)


def recovery(root: Path, check: Path, tools: Path) -> None:
    apple = tools / "apple.sh"
    public = tools / "public.json"
    releases = root / "build/releases"
    news = tools / "news.json"
    saved = releases / "Hypergravity-spare.json"
    os.environ["TRIAL_KEY"] = str(root / "spare.key")
    save = [apple, "key", "save", "spare", releases]
    password = secrets.token_hex(20).encode()
    prompts = [(b"New passphrase", password), (b"Repeat passphrase", password)]
    terminal(save, [prompts[0], (prompts[1][0], password + b"x")], False)
    assert (root / "spare.key").exists() and not saved.exists()
    terminal(save, prompts)
    assert not (root / "spare.key").exists() and saved.is_file()

    os.environ["TRIAL_KEY"] = str(root / "active.key")
    command = [sys.executable, "-E", "-s", "-B", "release.py"]

    def change(previous: int) -> None:
        news.write_text(json.dumps(dict(json.loads(news.read_bytes()), previous=previous)))
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=t@example.org",
                        "commit", "-qam", "Next"], check=True)

    def issue(version: str, minutes: int, extra: str = "") -> list:
        # Advance just the build clock in the test, so successive releases have different builds.
        return [sys.executable, "-E", "-s", "-B", "-c", f"""
import datetime, release
class Clock(datetime.datetime):
    @classmethod
    def now(cls, zone):
        return super().now(zone) + datetime.timedelta(minutes={minutes})
release.dt.datetime = Clock
release.main('{version}'{extra})
"""]

    change(1)
    subprocess.run(issue("2.1.1", 1), check=True)
    withdraw = [*command, "2.1.1", "--withdraw"]
    terminal(withdraw, [(b"confirm:", b"2.1.0")], False)
    assert not (releases / "withdraw-3").exists()
    terminal(withdraw, [(b"confirm:", b"2.1.1")])
    withdrawn = releases / "withdraw-3/updates.json"
    bad = releases / "2.1.1/updates.json"
    first = releases / "2.1.0/updates.json"
    build = subprocess.check_output([check, first, public, "0", "1", "14", "arm64"], text=True).split()[2]
    same = subprocess.run([check, withdrawn, public, "2", build, "14", "arm64"], capture_output=True)
    assert same.returncode == 3 and same.stdout.strip() == b"3 current"
    assert subprocess.run([check, bad, public, "3", build, "14", "arm64"]).returncode == 1

    old = releases / "old.json"
    old.write_bytes(public.read_bytes())
    (root / "active.key").rename(root / "lost.key")
    new = subprocess.check_output([apple, "key", "create", "active"], text=True).strip()
    public.write_text(json.dumps(dict(json.loads(old.read_bytes()), active=new)))
    change(3)
    terminal(issue("2.2.0", 2, ", spare=release.ARCHIVE / 'Hypergravity-spare.json'"), [(b"Passphrase:", password)])
    rotated = releases / "2.2.0/updates.json"
    for pair in (old, public):
        subprocess.run([check, rotated, pair, "3", build, "14", "arm64"], check=True)
    change(4)
    terminal(issue("2.3.0", 3), [(b"leave them behind:", b"no")], False)
    assert not (releases / "2.3.0").exists()
    terminal(issue("2.3.0", 3, ", spare=release.ARCHIVE / 'Hypergravity-spare.json'"), [(b"Passphrase:", password)])
    skipped = releases / "2.3.0/updates.json"
    subprocess.run([check, skipped, old, "1", build, "14", "arm64"], check=True)
    undo = [*command, "2.3.0", "--withdraw"]
    terminal(undo, [(b"confirm:", b"2.3.0")], False)
    terminal([*undo, "--spare", saved], [(b"confirm:", b"2.3.0"), (b"Passphrase:", password)])
    for path in (rotated, skipped, releases / "withdraw-6/updates.json"):
        assert {item["key"] for item in json.loads(path.read_bytes())["signatures"]} == {"active", "spare"}
        for role in ("active", "spare"):
            pair = releases / "single.json"
            pair.write_text(json.dumps({role: json.loads(public.read_bytes())[role]}))
            subprocess.run([check, path, pair, "0", build, "14", "arm64"], check=True)

    # A higher list signed with the retired key still fails on the new installation.

    later = json.loads(base64.b64decode(json.loads(rotated.read_bytes())["list"]))
    later["number"] = 7
    request, signed = releases / "test.json", releases / "lost.json"
    request.write_text(json.dumps(later))
    os.environ["TRIAL_KEY"] = str(root / "lost.key")
    subprocess.run([apple, "key", "sign", "active", old, request, signed], check=True)
    subprocess.run([check, signed, old, "6", build, "14", "arm64"], check=True)
    assert subprocess.run([check, signed, public, "6", build, "14", "arm64"]).returncode == 1
