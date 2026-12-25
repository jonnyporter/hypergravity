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
    "H a whole run, 12 steps": "seconds",
}
_UNITS = {"read": "tokens/s read", "per_second": "tokens/s written", "first": "s to the first word", "seconds": "s for all of it"}


def _value(turn: dict[str, Any], what: str) -> float:
    if what == "read":
        # Nothing of these texts was known before.
        return float(turn["prompt"] / turn["first"])
    return float(turn[what])


def _middle(numbers: dict[str, Any], test: str, what: str) -> tuple[float, int, int]:
    """The median, the clock of the graphics cores then, and how many turns there are."""
    turns = numbers["tests"].get(test, [])
    if not turns:
        return 0.0, 0, 0
    clocks = [turn["gpu"]["mhz"] for turn in turns if turn.get("gpu", {}).get("mhz")]
    return median(_value(turn, what) for turn in turns), round(median(clocks)) if clocks else 0, len(turns)


def table(theirs: dict[str, Any], ours: dict[str, Any]) -> str:
    names = [numbers["engine"]["name"] for numbers in (theirs, ours)]
    lines = [
        f"| Test | What | {names[0]} | {names[1]} | Better by | Clock in MHz | Turns |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for test, what in _COUNTS.items():
        (one, slow, turns), (other, fast, more) = (_middle(numbers, test, what) for numbers in (theirs, ours))
        if not turns and not more:
            continue
        ratio = (other / one if what in ("read", "per_second") else one / other) if one and other else 0
        cells = [f"{value:.1f}" if value else "" for value in (one, other)]
        lines.append(
            f"| {test} | {_UNITS[what]} | {cells[0]} | {cells[1]} | {f'{ratio:.2f}x' if ratio else ''} "
            f"| {slow or '?'}, {fast or '?'} | {turns}, {more} |"
        )
    for what, name in (("loaded_gb", "Memory when loaded"), ("most_gb", "Memory at most"), ("swapped_out_gb", "Written to swap")):
        one, other = (numbers.get("memory", {}).get(what) for numbers in (theirs, ours))
        lines.append(f"| {name} | GB | {one if one is not None else ''} | {other if other is not None else ''} | | | |")
    return "\n".join(lines)


if __name__ == "__main__":
    print(table(*(json.loads(Path(name).read_text("utf-8")) for name in sys.argv[1:3])))
