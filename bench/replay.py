"""Price copy rules on saved benchmark answers, without loading the model.

    python bench/replay.py trace.jsonl [--ms 1=10.2,2=12.3,...]

Each JSON line holds prompt and output token IDs (prompt, ids), the writer's
steps (rows, right, source, ms), the generation limit and grammar continuations
(sure, keyed by the number of tokens already written). The first token comes
from reading. Only the two upper bounds get to look ahead.
"""

from __future__ import annotations

import argparse
import json
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple

TIMES = "1=10.2,2=12.3,4=17.6,8=26.7,12=41.3,16=59.7,24=56.7,32=65.4"


def prices(times: str) -> list[float]:
    """Milliseconds by row count, with straight lines between measured sizes."""
    out = [0.0]
    for pair in times.split(","):
        size, value = pair.split("=")
        start, span = out[-1], int(size) - len(out) + 1
        if span < 1 or float(value) <= 0:
            raise ValueError(pair)
        out.extend(start + (float(value) - start) * n / span for n in range(1, span + 1))
    return out


class History:
    """Index once. Only sites followed by an already known token may be used."""

    def __init__(self, tokens: list[int]) -> None:
        self.text = tokens
        self.places: dict[int, list[int]] = defaultdict(list)
        for i, token in enumerate(tokens):
            self.places[token].append(i + 1)

    def sites(self, stop: int, key: int, most: int = 0) -> Sequence[int]:
        places = self.places[key]
        end = bisect_left(places, stop)
        return places[max(0, end - most) if most else 0 : end]

    def match(self, stop: int, least: int, *, latest: bool = False, since: int = 0, until: int | None = None) -> tuple[int, int]:
        best = length = 0
        for end in reversed(self.sites(until or stop, self.text[stop - 1], 0 if latest else 64)):
            if end < since + least:
                break
            n = 1
            while n < min(32, end - since) and self.text[end - n - 1] == self.text[stop - n - 1]:
                n += 1
            if n >= least and n > length:
                best, length = end, n
                if latest or length == 32:
                    break
        return best, length


class Gates:
    """Runtime gates of the in-context PLD comparison. Start enabled, without persistent recall.

    Rule from ddalcu/mlx-serve v26.12.6, MIT, src/engines/mlx/spec/{pld,gates}.zig
    and src/sdk/spec/pld_index.zig. Each request starts with a fresh counter.
    """

    def __init__(self) -> None:
        self.attempts = self.accepted = self.steps = self.right = self.pause = 0

    def ready(self, history: History, stop: int, written: int) -> bool:
        if not self.pause:
            return True
        self.pause -= 1
        if not self.pause:
            hits = sum(bool(history.match(i, 3, latest=True)[0]) for i in range(max(3, stop - 1 - min(written, 32)), stop - 1))
            if written >= 16 and 4 * hits >= min(written, 32):
                self.steps = self.right = 0
            else:
                self.pause = 32
        return False

    def learn(self, count: int, right: int) -> None:
        self.steps += 1
        self.right += right
        if count:
            self.attempts += 1
            self.accepted += right
            if self.attempts >= 5 and self.accepted < 2.5 * self.attempts:
                self.pause = 32
        elif self.steps >= 8 and self.right * 4 < self.steps:
            self.pause = 32


class Result(NamedTuple):
    ms: float
    steps: int


def bound(history: History, begin: int, costs: list[float], *, any_token: bool) -> Result:
    """Cheapest segmentation with perfect knowledge of future tokens and row costs."""
    text = history.text
    best = [Result(0.0, 0)] * (len(text) + 1)
    for at in range(len(text) - 1, begin, -1):
        most = min(len(costs) - 1, len(text) - at)
        if not any_token:
            rows = 1
            for site in history.sites(at + 1, text[at]):
                n = 1
                while n < most - 1 and site + n <= at and text[site + n - 1] == text[at + n]:
                    n += 1
                rows = max(rows, n + 1)
                if rows >= most:
                    break
            most = min(most, rows)
        best[at] = min(Result(costs[n] + best[at + n].ms, 1 + best[at + n].steps) for n in range(1, most + 1))
    return best[begin + 1]


def replay(row: dict[str, Any], way: str, costs: list[float]) -> Result:
    prompt, answer = row["prompt"], row["ids"]
    if way == "recorded":
        return Result(sum(costs[s["rows"]] for s in row["steps"]), len(row["steps"]))
    if way == "single":
        return Result(costs[1] * (len(answer) - 1), len(answer) - 1)
    history = History(prompt + answer)
    if way in ("perfect copy", "perfect prediction"):
        return bound(history, len(prompt), costs, any_token=way == "perfect prediction")
    gates = Gates()
    at, steps, ms = 1, 0, 0.0
    while at < len(answer):
        stop = len(prompt) + at
        limit = min(len(costs) - 2, row["limit"] - at - 1)
        draft: list[int] = []
        if way.startswith("PLD"):
            if way == "PLD" or gates.ready(history, stop, at):
                end, _ = history.match(stop, 3, latest=True)
                if end:
                    draft = history.text[end : min(stop, end + 5, end + limit)]
        else:
            least = int(way) if way.isdigit() else 2
            since = len(prompt) if way == "answer" else 0
            until = len(prompt) if way == "prompt" else stop
            end, length = history.match(stop, least, since=since, until=until)
            if way == "recent":
                # Prefer the last tool result and this answer (including its thinking) on a close match.
                recent, shared = history.match(stop, least, since=row["recent"])
                if recent and shared + 1 >= length:
                    end, length = recent, shared
            if end:
                count = 1 if length <= 2 else 3 if length < 6 else 7
                if way == "long" and length >= 12:
                    count = 31
                draft = history.text[end : min(until, end + count, end + limit)]
            if way in ("grammar", "long", "recent"):
                sure = row["sure"].get(str(at), [])[:limit]
                if draft[: len(sure)] != sure:
                    draft = sure
        right = 0
        while right < len(draft) and at + right < len(answer) and draft[right] == answer[at + right]:
            right += 1
        if way == "PLD gated":
            gates.learn(len(draft), right)
        ms += costs[len(draft) + 1]
        steps += 1
        at += 1 + right
    return Result(ms, steps)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--ms", default=TIMES)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.trace.read_text().splitlines()]
    previous: dict[str, int] = {}
    for row in rows:
        row["recent"] = min(previous.get(row["name"], 0), len(row["prompt"]))
        previous[row["name"]] = len(row["prompt"]) + len(row["ids"])
    costs = prices(args.ms)
    tokens = sum(len(row["ids"]) - 1 for row in rows)
    print(f"{tokens} tokens after the first of each answer")
    for way in ("recorded", "single", "PLD", "PLD gated", "3", "2", "1", "prompt", "answer", "grammar", "recent", "long",
                "perfect copy", "perfect prediction"):
        results = [replay(row, way, costs) for row in rows]
        seconds = sum(r.ms for r in results) / 1000
        print(f"{way:20} {sum(r.steps for r in results):5} steps  {seconds:6.2f} s  {tokens / seconds:6.1f} tokens/s")


if __name__ == "__main__":
    main()
