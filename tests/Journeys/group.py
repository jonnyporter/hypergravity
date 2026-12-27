"""Run the journeys in separate XCTest processes, with private defaults and draft storage."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SHORT = {1, 2, 3, 4, 6}


def inputs(compiler: str, developer: str, vt: str, *sources: str) -> str:
    """A group may reuse the bundle only with the same compiler, sources and resources."""
    digest = hashlib.sha256()
    for value in (compiler, developer, str(Path.cwd()), vt, os.getenv("SDKROOT", "")):
        digest.update(value.encode() + b"\0")
    files = [Path(name) for name in (*sources, "mac/run-tests.sh", "tests/parts.sh", __file__)]
    for directory in ("updater/Sources", "vendor/SwiftMath/mathFonts.bundle", vt):
        files.extend(path for path in Path(directory).rglob("*") if path.is_file())
    for directory in ("shared/Resources", "mac/Hypergravity"):
        files.extend(Path(directory).glob("*.xcstrings"))
    for file in sorted(files):
        digest.update(str(file).encode() + b"\0")
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def run(bundle: Path, name: str) -> bool:
    if name == "Before":
        return subprocess.run(["tests/Before/run.sh"]).returncode == 0
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, HOME=home, CFFIXED_USER_HOME=home)
        case = "HypergravityTests." + name
        result = subprocess.run(
            ["bash", "-c", 'xcrun xctest -XCTest "$1" "$2"', "journeys", case, str(bundle)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
    print(result.stdout, flush=True)
    return result.returncode == 0 and "Executed 0 tests" not in result.stdout and "Test Case " in result.stdout


def main(bundle: Path, short: bool) -> int:
    tests: dict[int, str] = {}
    for file in Path(__file__).parent.glob("*.swift"):
        for method, index in re.findall(r"func (test(\d\d)\w*)\(", file.read_text()):
            number = int(index)
            if number in tests:
                raise ValueError(f"Duplicate journey {number}")
            tests[number] = "Journeys/" + method
    missing = (SHORT if short else set(range(1, 26))) - tests.keys()
    if missing:
        raise ValueError(f"Missing journeys {sorted(missing)}")
    # Start the longer cases early so the last one does not hold up the group.
    longer = {3, 4, 5, 19, 22, 25}
    wanted = sorted(SHORT if short else tests, key=lambda number: (number not in longer, number))
    names = ["RealHelperTests", *(tests[number] for number in wanted)]
    if not short:
        names.insert(1, "Before")
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=4) as workers:
        passed = list(workers.map(lambda name: run(bundle, name), names))
    print(f"Journeys {sorted(wanted)} and RealHelperTests took {time.monotonic() - start:.2f} seconds")
    return 0 if all(passed) else 1


if __name__ == "__main__":
    if sys.argv[1] == "--inputs":
        print(inputs(*sys.argv[2:]))
        raise SystemExit(0)
    raise SystemExit(main(Path(sys.argv[1]), sys.argv[2] == "short"))
