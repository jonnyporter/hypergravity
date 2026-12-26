"""Run with the helper's Python on a Mac. No simulator, paired device or live accounts."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"
PHONE = ROOT / "tests/Phone"
ENGINE = ROOT / "engine"
FLAGS = ["--jobs", "4", "--disable-sandbox", "--build-system", "native", "--manifest-cache", "local"]
sys.path.insert(0, str(SERVER))

from tests.contracts import hyg, key, mounted, report, swift  # noqa: E402


def run(folder: Path, *cmd: str) -> tuple[bool, str]:
    result = subprocess.run(cmd, cwd=folder, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    output = result.stdout
    if result.returncode == 0 and folder == PHONE:
        # List each extra key just once, for review.
        lines = output.splitlines()
        for line in sorted(set(line for line in lines if line.startswith("contract unmatched "))):
            print(line)
        print("\n".join(lines[-4:]), flush=True)
    else:
        print(output, end="", flush=True)
    return result.returncode == 0, output


def count(output: str, name: str) -> int:
    found = re.search(rf"contract {name} (\d+)", output)
    return int(found[1]) if found else 0


def fresh(product: Path, *folders: Path) -> bool:
    """Avoid two SwiftPM planning passes on repeat runs. Follow the phone's source links."""
    if not product.is_file():
        return False
    built = product.stat().st_mtime_ns
    for folder in folders:
        for base, _, files in os.walk(folder, followlinks=True):
            if Path(base).stat().st_mtime_ns > built:
                return False
            for name in files:
                if name.endswith(".swift") and (Path(base) / name).stat().st_mtime_ns > built:
                    return False
    return True


def phone_tests() -> tuple[bool, str]:
    engine = ENGINE / ".build/release/hypergravity-engine"
    core = ENGINE / "DeckelCore"
    if not fresh(engine, ENGINE / "Sources", core / "Sources") or any(
        f.stat().st_mtime_ns > engine.stat().st_mtime_ns for f in [ENGINE / "Package.swift", core / "Package.swift"]
    ):
        built, _ = run(ENGINE, "swift", "build", "-c", "release", *FLAGS)
        if not built:
            return False, ""
    bundle = PHONE / ".build/debug/PhonePackageTests.xctest"
    binary = bundle / "Contents/MacOS/PhonePackageTests"
    if (fresh(binary, PHONE / "Sources", PHONE / "Tests")
            and (PHONE / "Package.swift").stat().st_mtime_ns <= binary.stat().st_mtime_ns):
        cmd = ["xctest", "-XCTest", "PhoneTests.ContractTests", str(bundle)]
    else:
        cmd = ["swift", "test", *FLAGS, "--disable-swift-testing", "--filter", "ContractTests"]
    with tempfile.NamedTemporaryFile() as log:
        os.environ["HYPERGRAVITY_CONTRACT_REPORT"] = log.name
        ok, output = run(PHONE, *cmd)
        return ok and " skipped " not in output, log.read().decode()


def main() -> int:
    started = time.monotonic()
    os.environ.update(HYPERGRAVITY_PYTHON=sys.executable, NO_PROXY="*", no_proxy="*", SHELL="/bin/false")
    routes, apps, cli = mounted(), swift(), hyg()
    calls = apps.keys() | cli.keys()
    errors = report(routes, apps, cli)
    ok, output = run(
        SERVER, sys.executable, "-m", "pytest", "-qs", "--tb=short",
        "tests/test_client_inventory.py", "tests/test_wire_events.py", "tests/test_wire_words.py",
        "tests/test_sure_inventory.py",
        "tests/test_purge_event.py", "tests/test_project_links.py", "tests/test_project_contract.py",
        "tests/test_step_contract.py", "tests/test_worker_contract.py", "tests/test_worker_history.py",
        "tests/test_device_contract.py", "tests/test_race_cost.py", "tests/test_undo_place.py",
        "tests/test_endpoint_contract.py", "tests/test_contract_observer.py",
    )
    events, words = count(output, "events"), count(output, "words")
    passed, log = phone_tests()
    observed = set(re.findall(r"contract events (\S+) (\w+)", log))
    sockets = {key("WS", path) for path, _ in observed}
    missing_sockets = {c for c in apps.keys() & routes.keys() if c.startswith("WS ")} - sockets
    for call in sorted(missing_sockets):
        print("No event observed", call)
    expected = {c for c in apps.keys() & routes.keys() if not c.startswith("WS ")}
    replies = {key(method, path) for method, path in re.findall(r"contract calls 2\d\d (\w+) (\S+)", log)}
    # The phone removes its own transport. The Swift test verifies removal on the Mac.
    disconnects = set(re.findall(r"contract disconnect (.+)", log))
    assert disconnects <= {"DELETE /api/devices/me"}
    replies -= disconnects
    missing = expected - replies - disconnects
    for call in sorted(disconnects):
        print("Verified disconnect", call)
    for call in sorted(missing):
        print("No successful Swift reply", call)
    print(f"Observed {len(observed)} event kinds on {len(sockets)} sockets. Compared both directions in source.")
    print(f"Elapsed {time.monotonic() - started:.1f} seconds. Replies count distinct Swift HTTP methods and paths.")
    print(f"Compared {len(calls)} calls, {len(expected & replies)} replies, {events} events and {words} words.")
    return int(bool(errors or missing or missing_sockets) or not (ok and events and words and passed and replies))


if __name__ == "__main__":
    raise SystemExit(main())
