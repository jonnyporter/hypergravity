"""Print live Slingshot times in milliseconds from the last speech activity, Submit or receipt."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Iterator

EVENTS = ("speech", "submitted", "received", "session", "ready", "look", "prompt", "word", "tool", "first", "last", "end")


def lines(path: Path) -> Iterator[str]:
    yield " ".join(f"{key:>9}" for key in EVENTS)
    with path.open("rb") as source:
        for line in source:
            try:
                row = json.loads(line)
                start = row.get("speech") or row.get("submitted") or row["received"]
                yield " ".join(f"{1000 * (row[k] - start):9.1f}" if k in row else "        ." for k in EVENTS)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                continue  # A partial last write.


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="computer/<session>/timing.jsonl beside the helper database")
    for line in lines(parser.parse_args().file):
        print(line)
