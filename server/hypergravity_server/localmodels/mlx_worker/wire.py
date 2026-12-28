"""Orders come in and events go out, one JSON object in each line."""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
from collections.abc import Callable
from typing import Any, TextIO

# After so many seconds without work, memory that is only needed for speed goes back.
SILENCE = 20.0


class Wire:
    """Reads in a thread of its own, so that a stop is seen in the middle of work."""

    def __init__(self, coming: TextIO | None = None, going: TextIO | None = None) -> None:
        if going is None:
            # What a library prints must not get between the events.
            going = os.fdopen(os.dup(1), "w", encoding="ascii")
            os.dup2(2, 1)
        self._going = going
        self._orders: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stopped: set[int] = set()
        # The texts of files that are about to be written, by conversation.
        self.hints: dict[str, tuple[str, str]] = {}
        # Project file snapshots for speculative lookup, by project key.
        self.projects: dict[str, list[tuple[str, str]]] = {}
        threading.Thread(target=self._read, args=(coming or sys.stdin, coming is None), daemon=True).start()

    def _read(self, coming: TextIO, ends_all: bool) -> None:
        for line in coming:
            try:
                order = json.loads(line)
            except ValueError:
                continue
            if order.get("do") == "stop":
                self._stopped.add(order["id"])
            elif order.get("do") == "hint":
                self.hints[order["conversation"]] = (order["path"], order["text"])
            elif order.get("do") == "project":
                files = order.get("files")
                project = order.get("project")
                if isinstance(project, str) and project and isinstance(files, list):
                    self.projects[project] = [
                        (str(item[0]), str(item[1]))
                        for item in files
                        if isinstance(item, (list, tuple)) and len(item) == 2
                    ]
            else:
                self._orders.put(order)
        if ends_all:
            # The helper is gone. macOS frees everything, also in the middle of work.
            os._exit(0)
        self._orders.put(None)

    def next(self, meanwhile: Callable[[], None] = lambda: None) -> dict[str, Any] | None:
        """Waits for work, and does `meanwhile` once when none comes for a while. Nothing when there will be no more."""
        try:
            return self._orders.get(timeout=SILENCE)
        except queue.Empty:
            meanwhile()
            return self._orders.get()

    def stopped(self, order: dict[str, Any]) -> bool:
        return order.get("id") in self._stopped

    def waiting(self) -> bool:
        """Other work is there already."""
        return not self._orders.empty()

    def say(self, order: dict[str, Any] | None = None, **event: Any) -> None:
        if order is not None:
            event["id"] = order.get("id")
        self._going.write(json.dumps(event, separators=(",", ":")) + "\n")
        self._going.flush()
