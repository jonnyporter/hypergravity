#!/bin/zsh
# Start only with S/nobody-here.sh W/hands/live.sh <file>.
# Leave the complete output, including each ✘ and ↳, in that file as it happens.
set -eu
umask 077
[[ $# == 1 ]] || { print -u2 'Usage: live.sh <file>'; exit 64; }
exec "${PY:-${0:A:h:h}/server/.venv/bin/python}" - "${0:A:h}" "$1" <<'PY'
import os
import re
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

hands = Path(sys.argv[1])
server = hands.parent / "server"
scratch = next((p for p in hands.parents if (p / "nobody-here.sh").is_file()), None)
if scratch is None:
    sys.exit("Start this from nobody-here.sh in the build tree.")
quiet = scratch / ".heavy/quiet"
log = Path(sys.argv[2]).open("a+", encoding="utf-8", errors="replace", buffering=1)
free = (hands / "Tests/Presence/FreeMac.swift").read_text()
state = """
import AppKit
let front = NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? "unknown"
print("front", front, "pointer", NSEvent.mouseLocation, "changeCount", NSPasteboard.general.changeCount)
"""
failed = False


def note(text: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), text, file=log, flush=True)


def wait_for_quiet() -> None:
    while True:
        try:
            pid = int(quiet.read_text().split()[0])
            if pid <= 1:
                return
            os.kill(pid, 0)
        except (FileNotFoundError, ProcessLookupError, IndexError, ValueError, OverflowError):
            return
        except PermissionError:
            pass
        time.sleep(2)


def stop(pid: int) -> None:
    # Foundation and the helper can give a child its own process group.
    children = subprocess.run(["/usr/bin/pgrep", "-P", str(pid), "."], capture_output=True).stdout
    for child in children.split():
        stop(int(child))
    with suppress(ProcessLookupError):
        os.kill(pid, signal.SIGKILL)


def run(args: list[str], *, cwd: Path = hands, timeout: int = 300, **env: str) -> int:
    with subprocess.Popen(args, cwd=cwd, env=os.environ | env, start_new_session=True,
                          stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT) as task:
        try:
            return task.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            note(f"✘ No result after {timeout} seconds")
            return 124
        finally:
            if task.poll() is None:
                stop(task.pid)
            with suppress(ProcessLookupError):
                os.killpg(task.pid, signal.SIGKILL)


def ready() -> None:
    wait_for_quiet()
    if run(["swift", "-e", free + "\nif !FreeMac.isFree { print(FreeMac.reason); exit(75) }"]):
        note("Stopped before the next test.")
        sys.exit(75)


def test(name: str, args: list[str], *, cwd: Path = hands, **env: str) -> None:
    global failed
    ready()
    note(f"Begin {name}")
    start = log.tell()
    code = run(args, cwd=cwd, **env)
    log.seek(start)
    report = log.read()
    if cwd == hands:
        ran = re.search(r"Test run with [1-9]\d* tests?\b", report)
    else:
        ran = re.search(r"\b[1-9]\d* passed\b", report)
    if code or not ran or "skipped" in report or ("-k" not in args and "deselected" in report):
        failed = True
        note(f"✘ {name} exited {code}" + (" with missing or skipped tests" if not code else ""))
    else:
        note(f"✔ {name}")


def interrupted(number: int, _frame: object) -> None:
    raise SystemExit(128 + number)


for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
    signal.signal(sig, interrupted)

ready()
note("Before")
if run(["swift", "-e", state]):
    sys.exit(1)
try:
    build = ["--disable-sandbox", "--build-system", "native", "-j", "3"]
    if run(["swift", "build", "--build-tests", *build]):
        note("✘ The build failed")
        sys.exit(1)
    swift = ["swift", "test", *build, "--skip-build", "--disable-xctest", "--no-parallel", "--filter"]
    test("Menus and clipboard", [*swift, "MenuTests"])
    test("dropsACard", [*swift, "dropsACard"])
    test("Sites", [*swift, "readsTheSiteOfAPageAndItsFrame"])
    for suite in ("OddTests", "TableTests"):
        test(suite, [*swift, suite])
    for path in sorted((hands / "Tests/LiveTests").glob("*Tests.swift")):
        if path.stem not in {"MenuTests", "OddTests", "TableTests"}:
            test(path.stem, [*swift, path.stem, "--skip", "dropsACard|readsTheSiteOfAPageAndItsFrame"])

    pytest = [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider"]
    env = dict(HANDS_LIVE="1", PYTHONPATH=os.pathsep.join((str(server), str(server / "tests"))))
    if not all((hands / ".build/debug" / file).is_file() for file in ("hypergravity-hands", "HandsTestApp")):
        note("✘ The trial needs both built programs")
        sys.exit(1)
    test("Script sandbox", [*pytest, "tests/test_computer_record.py", "-k", "a_script"], cwd=server, **env)
    test("Form in the test app", [*pytest, "tests/test_computer_trial.py"], cwd=server, **env)
finally:
    note("After")
    if run(["swift", "-e", state]):
        failed = True
    log.close()
sys.exit(int(failed))
PY
