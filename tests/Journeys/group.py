"""Run the journeys in separate XCTest processes, with private defaults and draft storage."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SHORT = {1, 2, 3, 4, 6}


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
    wanted = sorted(SHORT if short else tests)
    names = ["RealHelperTests", *(tests[number] for number in wanted)]
    if not short:
        names.append("Before")
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=3) as workers:
        passed = list(workers.map(lambda name: run(bundle, name), names))
    print(f"Journeys {wanted} and RealHelperTests took {time.monotonic() - start:.2f} seconds")
    return 0 if all(passed) else 1


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), sys.argv[2] == "short"))
