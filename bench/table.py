"""Puts the numbers of engines side by side, as a table in Markdown. Ours comes last.

    python bench/table.py lmstudio.json -- ours-0.json ours-1.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from statistics import median
from typing import Any

# What counts in each test: the wait for the first word, the speed of writing, or all of it.
_COUNTS = {
    "A read 8K": "read", "A read 30K": "read",
    "B write after 2K": "per_second", "B write after 16K": "per_second",
    "C give back a file": "per_second", "D the same as a call": "per_second",
    "E next step after 30K": "first", "F after a pause, 30K": "first",
    "G instructions, first time": "first", "G new session": "first", "G new session after a pause": "first",
    "P first session of a project": "first", "P second session of a project": "first", "P session of another project": "first",
    "H a whole run, 12 steps": "seconds",
}
_UNITS = {"read": "tokens/s read", "per_second": "tokens/s written", "first": "s to the first word", "seconds": "s for all of it"}
_MEMORY = (
    ("loaded_gb", "Memory when loaded"), ("most_gb", "Memory at most"),
    ("swapped_out_gb", "Written to swap meanwhile, by all programs of the Mac"),
)


def _value(turn: dict[str, Any], what: str) -> float:
    if what == "read":
        # Nothing of these texts was known before.
        return float(turn["prompt"] / turn["first"])
    return float(turn[what])


def _values(numbers: dict[str, Any], test: str, what: str) -> list[float]:
    return sorted(_value(turn, what) for turn in numbers["tests"].get(test, []))


def _cell(values: list[float]) -> str:
    """The median with the smallest and the largest. A star marks what was measured only once."""
    if not values:
        return ""
    if len(values) == 1:
        return f"{_short(values[0])}*"
    return f"{_short(median(values))} ({_short(values[0])} to {_short(values[-1])})"


def _short(value: float) -> str:
    return f"{value:.2f}" if value < 10 else f"{value:.1f}"


def _clock(numbers: dict[str, Any], test: str) -> str:
    clocks = sorted(turn["gpu"]["mhz"] for turn in numbers["tests"].get(test, []) if turn.get("gpu", {}).get("mhz"))
    return "" if not clocks else f", {clocks[0]} MHz" if clocks[0] == clocks[-1] else f", {clocks[0]} to {clocks[-1]} MHz"


def joined(files: list[str]) -> dict[str, Any]:
    """What was measured with one engine in several runs."""
    found = [json.loads(Path(name).read_text("utf-8")) for name in files]
    tests: dict[str, list[dict[str, Any]]] = {}
    for name, turns in (pair for numbers in found for pair in numbers["tests"].items()):
        tests.setdefault(name, []).extend(turns)
    memory = [numbers["memory"] for numbers in found if numbers.get("memory")]
    # Each run may have reached less than the others, and all of them together wrote to the swap.
    held = {}
    for what, how in (("loaded_gb", max), ("most_gb", max), ("swapped_out_gb", sum)):
        if values := [part[what] for part in memory if what in part]:
            held[what] = how(values)
    return {"engine": found[-1]["engine"], "tests": tests, "memory": held}


def table(engines: list[dict[str, Any]]) -> str:
    """The last one is compared with each of the others."""
    names = [numbers["engine"]["name"] for numbers in engines]
    lines = [
        "| Test | What | " + " | ".join(names) + " | " + " | ".join(f"Against {name}" for name in names[:-1]) + " | Runs |",
        "|---|---|" + "---:|" * (2 * len(names)),
    ]
    for test, what in _COUNTS.items():
        found = [_values(numbers, test, what) for numbers in engines]
        if not any(found):
            continue
        cells = [_cell(values) + _clock(numbers, test) if values else "" for values, numbers in zip(found, engines, strict=True)]
        lines.append(f"| {test} | {_UNITS[what]} | {' | '.join([*cells, *_better(found, what in ('read', 'per_second'))])} | {', '.join(str(len(values)) for values in found)} |")
    for what, name in _MEMORY:
        cells = [f"{numbers['memory'][what]:.1f}" if what in numbers["memory"] else "" for numbers in engines]
        lines.append(f"| {name} | GB | {' | '.join(cells)} |" + " |" * len(names))
    lines += ["", "\\* measured once. Else the median, with the smallest and the largest value."]
    return "\n".join(lines)


def _better(found: list[list[float]], more: bool) -> list[str]:
    """How many times as good the last one is as each of the others."""
    *others, ours = found
    if not ours:
        return [""] * len(others)
    return [f"{median(ours) / median(one) if more else median(one) / median(ours):.2f}x" if one else "" for one in others]


if __name__ == "__main__":
    groups = [group.split() for group in " ".join(name.replace(" ", "\0") for name in sys.argv[1:]).split(" -- ")]
    print(table([joined([name.replace("\0", " ") for name in group]) for group in groups]))
