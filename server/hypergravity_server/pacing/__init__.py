"""Pace subscription work using the fractions reported by the agent catalog."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from .limits import Forecast, Limit, Meter, Outlook, Usage, outlook

__all__ = ["Forecast", "Limit", "Outlook", "Pacer"]


class Pacer:
    """One owner per file. Pass None for an in-memory replay."""

    def __init__(self, path: Path | None, *, local: Sequence[str] = ("local",)) -> None:
        self._path = path
        self._local = tuple(local)
        self._meters: dict[str, dict[str, Meter]] = {}
        if path and path.exists():
            data = json.loads(path.read_text())
            if data["version"] != 1:
                raise ValueError("Unknown pacing file version")
            for worker, readings in data["meters"].items():
                self._meters[worker] = {name: Meter(**m) for name, m in readings.items()}

    def _save(self) -> None:
        if not self._path:
            return
        data = {
            "version": 1,
            "meters": {worker: {name: asdict(m) for name, m in readings.items()}
                       for worker, readings in self._meters.items()},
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
        readings = self._meters.setdefault(worker, {})
        for limit in limits:
            if meter := Meter.read(readings.get(limit.name), limit, at):
                readings[limit.name] = meter
        self._save()

    def outlook(self, worker: str, now: float) -> Outlook:
        readings = self._meters.get(worker, {})
        windows = tuple(m.forecast(name, now) for name, m in readings.items())
        return outlook(windows, worker in self._local)
