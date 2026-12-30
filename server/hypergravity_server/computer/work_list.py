"""The items of a task that has to be done many times, and how far it is. The helper counts, not the model."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .. import platform
from . import words
from .looks import cut

_MOST_ITEMS = 1_000
_OPEN = "open"


class WorkList:
    def __init__(self, file: Path) -> None:
        self._file = file
        self.items: list[dict[str, str]] = []
        try:
            self.items = [dict(item) for item in json.loads(file.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            pass

    def start(self, items: list[str]) -> str:
        """A new list. Items that were on the old one keep their state, so that nothing is done twice."""
        if len(items) > _MOST_ITEMS:
            raise ValueError(f"A list has {_MOST_ITEMS} items at most. Put several into one.")
        known = {item["text"]: item for item in self.items}
        self.items = [known.get(text) or {"text": text, "state": _OPEN} for text in items]
        self._save()
        return self.told()

    def set(self, number: int, state: str, note: str = "") -> str:
        if not 1 <= number <= len(self.items):
            raise ValueError(f"There is no item {number}. The list has {len(self.items)}.")
        item = self.items[number - 1]
        item["state"] = state
        item.pop("note", None)
        if note:
            item["note"] = cut(note, 200)
        self._save()
        return self.told()

    def counts(self) -> dict[str, int]:
        states = [item["state"] for item in self.items]
        return {state: states.count(state) for state in ("done", "skipped", "failed", _OPEN)}

    def in_words(self) -> str:
        """What the person reads: "14 of 20 done, 2 skipped, 4 left"."""
        counts = self.counts()
        return words.counted(counts["done"], counts["skipped"], counts["failed"], counts[_OPEN]) if self.items else ""

    def told(self) -> str:
        """What the model reads: the count, and what comes next."""
        left = [f"{number} {cut(item['text'], 80)}" for number, item in enumerate(self.items, 1) if item["state"] == _OPEN]
        if not left:
            return f"{self.in_words()}. Nothing is left." if self.items else "The list is empty. Give all items first."
        return f"{self.in_words()}.\nNext: " + "\n".join(left[:3]) + (f"\n… and {len(left) - 3} more" if len(left) > 3 else "")

    def as_data(self) -> dict[str, Any]:
        return {"items": self.items, "counts": self.counts(), "words": self.in_words()}

    def _save(self) -> None:
        platform.create_private_dir(self._file.parent)
        number = os.open(self._file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(number, "w", encoding="utf-8") as file:
            json.dump(self.items, file, ensure_ascii=False)
