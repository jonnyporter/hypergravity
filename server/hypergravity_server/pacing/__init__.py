"""Pace subscription work using the fractions reported by the agent catalog."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from .history import History, Outcome, Piece, Reading, Result
from .limits import Forecast, Limit, Meter, Outlook, Usage, outlook
from .routing import Advice, candidate, choose

__all__ = ["Advice", "Forecast", "Limit", "Outlook", "Pacer", "Piece", "Reading", "Result"]


class Pacer:
    """One owner per file. Pass None for an in-memory replay."""

    def __init__(self, path: Path | None, *, local: Sequence[str] = ("local",),
                 subscriptions: Sequence[str] | None = None) -> None:
        """Absent an explicit roster, each subscription seen is a candidate."""
        self._path = path
        self._local = tuple(local)
        self._subscriptions = subscriptions
        self._meters: dict[str, dict[str, Meter]] = {}
        self._history: dict[str, History] = {}
        if path and path.exists():
            data = json.loads(path.read_text())
            if data["version"] != 1:
                raise ValueError("Unknown pacing file version")
            for worker, readings in data["meters"].items():
                self._meters[worker] = {name: Meter(**m) for name, m in readings.items()}
            for worker, history in data.get("history", {}).items():
                history["outcomes"] = {k: Outcome(**v) for k, v in history["outcomes"].items()}
                self._history[worker] = History(**history)

    def _save(self) -> None:
        if not self._path:
            return
        data = {
            "version": 1,
            "meters": {worker: {name: asdict(m) for name, m in readings.items()}
                       for worker, readings in self._meters.items()},
            "history": {worker: asdict(h) for worker, h in self._history.items()},
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self._path.parent, delete=False, mode="w") as temp:
            try:
                json.dump(data, temp, allow_nan=False, separators=(",", ":"))
                temp.close()
                os.replace(temp.name, self._path)
            finally:
                Path(temp.name).unlink(missing_ok=True)

    def saw(self, worker: str, limits: Sequence[Usage], at: float) -> None:
        """Report the time of measurement, even if the message arrived later."""
        self._read(worker, Reading(at, limits))
        self._save()

    def _read(self, worker: str, reading: Reading) -> None:
        readings = self._meters.setdefault(worker, {})
        for limit in reading.limits:
            if meter := Meter.read(readings.get(limit.name), limit, reading.at):
                readings[limit.name] = meter

    def outlook(self, worker: str, now: float) -> Outlook:
        readings = self._meters.get(worker, {})
        windows = tuple(m.forecast(name, now) for name, m in readings.items())
        return outlook(windows, worker in self._local)

    def used(self, worker: str, piece: Piece, before: Reading | None,
             after: Reading | None, seconds: float) -> None:
        history = self._history.setdefault(worker, History())
        history.used(piece.units, before, after, seconds)
        if worker not in self._local:
            if before:
                self._read(worker, before)
            if after:
                self._read(worker, after)
            for name, meter in self._meters.setdefault(worker, {}).items():
                if after is None or not any(w.name == name for w in after.limits):
                    meter.pending += history.cost(name) * piece.units
        self._save()

    def ended(self, piece: Piece, result: Result) -> None:
        """Report again with the same IDs to correct an outcome, including an undo."""
        self._history.setdefault(result.worker, History()).ended(piece, result)
        self._save()

    def advise(self, piece: Piece, now: float) -> Advice:
        paid = self._subscriptions if self._subscriptions is not None else self._meters.keys()
        workers = dict.fromkeys((*paid, *self._local))
        options = [
            candidate(worker, worker in self._local, self._history.get(worker, History()),
                      self.outlook(worker, now), piece, now)
            for worker in workers
        ]
        return choose(options, piece)
