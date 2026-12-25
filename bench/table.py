"""Puts the numbers of two engines side by side, as a table in Markdown.

    python bench/table.py lmstudio.json ours.json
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
    return "" if not clocks else str(clocks[0]) if clocks[0] == clocks[-1] else f"{clocks[0]} to {clocks[-1]}"


def table(theirs: dict[str, Any], ours: dict[str, Any]) -> str:
    names = [numbers["engine"]["name"] for numbers in (theirs, ours)]
    lines = [
        f"| Test | What | {names[0]} | {names[1]} | Better by | MHz, {names[0]} | MHz, {names[1]} | Runs |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for test, what in _COUNTS.items():
        one, other = (_values(numbers, test, what) for numbers in (theirs, ours))
        if not one and not other:
            continue
        more = what in ("read", "per_second")
        ratio = 0.0 if not one or not other else median(other) / median(one) if more else median(one) / median(other)
        lines.append(
            f"| {test} | {_UNITS[what]} | {_cell(one)} | {_cell(other)} | {f'{ratio:.2f}x' if ratio else ''} "
            f"| {_clock(theirs, test)} | {_clock(ours, test)} | {len(one)}, {len(other)} |"
        )
    for what, name in _MEMORY:
        one, other = ([memory[what]] if what in (memory := numbers.get("memory", {})) else [] for numbers in (theirs, ours))
        lines.append(f"| {name} | GB | {_cell(one).rstrip('*')} | {_cell(other).rstrip('*')} | | | | |")
    lines += ["", "\\* measured once. Else the median, with the smallest and the largest value."]
    return "\n".join(lines)


if __name__ == "__main__":
    print(table(*(json.loads(Path(name).read_text("utf-8")) for name in sys.argv[1:3])))
