"""Held-out tasks for the shared-input benchmark. Never run generated code."""
from __future__ import annotations

import json
import random
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Task:
    prompt: str
    expected: Any
    limit: int = 2048


def tasks() -> dict[str, Task]:
    """Fixed independent fixtures for transformations that admit a strict answer."""
    rng = random.Random(982711)
    output = {}
    only_json = " Reply with just the JSON value. No explanations or Markdown.\n\n"

    # Exact Unicode strings, JSON escaping and nulls.
    contacts = [
        ("r118", "Zoë 茶", "North", '6" board'),
        ("r029", "Ada", "Central", "two"),
        ("r180", "Noémie", "North", None),
        ("r212", "张伟", "West", "naïve"),
        ("r036", "Иван", "North", "C:\\test"),
        ("r005", "Kāne 🚲", "North", "5"),
    ]
    output["extract"] = Task(
        "These are rows of [id,name,region,note]. For the North region only, return a JSON "
        "object mapping each id to [name,note]. Copy all strings and null values exactly."
        + only_json + json.dumps(contacts, ensure_ascii=False),
        {i: [name, note] for i, name, region, note in contacts if region == "North"},
    )

    # Join two small tables. The unused rows guard against simply copying a list.
    color = ["amber", "blue", "cyan", "green", "magenta", "orange", "red", "white"]
    bins = [f"K{n}" for n in rng.sample(range(11, 99), len(color))]
    mapping = dict(zip(bins, color))
    orders = [rng.choice(bins) for _ in range(10)]
    output["join"] = Task(
        "Look up each key in the orders list in the bin-to-color map. Return a JSON array "
        "of colors in order, including repetitions." + only_json
        + json.dumps({"map": mapping, "orders": orders}),
        [mapping[k] for k in orders],
    )

    # A small ledger whose correct result follows from all 12 rows.
    names = ["east", "north", "south", "west"]
    ledger = [(rng.choice(names), rng.choice([-9, -5, -1, 2, 3, 6, 11])) for _ in range(12)]
    output["ledger"] = Task(
        "Sum the signed integer changes by region, starting each region at zero. Return a JSON "
        "object with exactly the keys east, north, south, west and integer totals as values."
        + only_json + "\n".join(f"{name},{qty:+d}" for name, qty in ledger),
        {key: sum(qty for name, qty in ledger if name == key) for key in names},
    )

    # Stateful, order-sensitive reconciliation of status events.
    active = [f"job-{n:03}" for n in rng.sample(range(900), 11)]
    events = [(job, rng.choice(["busy", "ready"])) for job in active]
    events += [(rng.choice(active), rng.choice(["busy", "failed", "ready"])) for _ in range(9)]
    latest = dict(events)
    output["events"] = Task(
        "Each line is a job id followed by its new state. The last update for an id wins. "
        "List just the ids whose final state is ready, as a JSON array sorted in ascending "
        "lexicographic order." + only_json + "\n".join(" ".join(pair) for pair in events),
        sorted(job for job, state in latest.items() if state == "ready"),
    )

    # Indexing and retrieval amid two similar distractor types.
    routes = [
        {"zone": "Z" + str(i), "primary": f"db-{a:03}", "replica": f"db-{b:03}"}
        for i, (a, b) in enumerate(zip(rng.sample(range(200), 68), rng.sample(range(200, 400), 68)))
    ]
    requested = [64, 3, 25, 38, 51]
    output["routes"] = Task(
        "Using this table, return the replica database id for each of Z64, Z3, Z25, Z38 and Z51 "
        "in exactly that order, as a JSON array of five strings." + only_json
        + "\n".join(json.dumps(row) for row in routes),
        [routes[i]["replica"] for i in requested],
    )

    # Two edits in nonadjacent sections, with a similar key kept unchanged.
    settings = []
    for i in range(18):
        settings += [f"[worker_{i:02}]", f"port = {8180+i}", f'queue = "regional-{i%4}"',
                     "retries = 2", "enabled = true", ""]
    source = "\n".join(settings)
    changed = settings.copy()
    changed[6 * 3 + 3] = "retries = 7"
    changed[6 * 16 + 4] = "enabled = false"
    output["patch"] = Task(
        "In this TOML file set retries to 7 for worker_03 and enabled to false for worker_16. "
        "Return the complete updated file, preserving all other text, spaces and blank lines. "
        "No Markdown or explanation.\n\n" + source, "\n".join(changed),
    )
    return output


TASKS = tasks()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def matches(case: str, answer: str) -> bool:
    """JSON ignores whitespace and key order. Types, array order and spelling matter."""
    expected = TASKS[case].expected
    if isinstance(expected, str):
        return answer.replace("\r\n", "\n").removesuffix("\n") == expected.removesuffix("\n")
    try:
        value = json.loads(answer, object_pairs_hook=_unique)
        return json.dumps(value, sort_keys=True, allow_nan=False) == json.dumps(expected, sort_keys=True)
    except (ValueError, RecursionError):
        return False
