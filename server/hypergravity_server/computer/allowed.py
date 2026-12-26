"""Which sessions may use apps at all, and which apps each of them may use.

A person says so, and nobody else. Three kinds of yes: until the work on this message is over, in this session, and always
in this project. The first one is never written down.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal

from . import words

Until = Literal["run", "session", "project"]
Kind = Literal["app", "clipboard", "typing", "files", "site"]
CLIPBOARD = "clipboard"
# A yes from before something from outside was read does not count afterwards. The new one has this at the end.
AFTER_OUTSIDE = " after outside"


def typing(app: str) -> str:
    """To type in an app that was allowed before something from outside was read."""
    return f"typing {app}"


def files(app: str, folder: Path) -> str:
    """To open what is in this folder, outside of the project, in one app."""
    return f"files {app} {folder}"


def site(app: str, site: str) -> str:
    """To work in web pages of this site in one app."""
    return f"site {app} {site}"


def kind(what: str) -> Kind:
    """What a yes is for. Apps have their name alone, everything else begins with a word."""
    first = what.partition(" ")[0]
    return first if first in ("clipboard", "typing", "files", "site") else "app"  # type: ignore[return-value]


class Allowed:
    def __init__(self, file: Path) -> None:
        self._file = file
        self._runs: defaultdict[str, dict[str, str]] = defaultdict(dict)
        try:
            known = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            known = {}
        known = known if isinstance(known, dict) else {}
        self._sessions: dict[str, dict[str, Any]] = known.get("sessions") or {}
        self._projects: dict[str, dict[str, str]] = known.get("projects") or {}

    def is_on(self, session: str) -> bool:
        """Whether this session may use apps. If not, it does not even see the tools for it."""
        return bool(self._sessions.get(session, {}).get("is_on"))

    def switch(self, session: str, is_on: bool) -> None:
        self._sessions.setdefault(session, {})["is_on"] = is_on
        if not is_on:
            self._runs.pop(session, None)
        self._save()

    def allow(self, session: str, project: str, what: str, name: str, until: Until) -> None:
        what = what.casefold()
        match until:
            case "run":
                self._runs[session][what] = name
                return
            case "session":
                self._sessions.setdefault(session, {}).setdefault("apps", {})[what] = name
            case "project":
                self._projects.setdefault(project, {})[what] = name
        self._save()

    def until(self, session: str, project: str, what: str) -> Until | None:
        """How long this is allowed, or nothing if nobody said yes to it."""
        what = what.casefold()
        if what in self._projects.get(project, {}):
            return "project"
        if what in self._sessions.get(session, {}).get("apps", {}):
            return "session"
        return "run" if what in self._runs.get(session, {}) else None

    def grants(self) -> list[tuple[str, dict[str, str]]]:
        """Include every duration, even for projects without a session."""
        rows = []
        for until, places in (("project", self._projects), ("session", self._sessions), ("run", self._runs)):
            for owner, place in places.items():
                apps = place.get("apps", {}) if until == "session" else place
                seen = set()
                for key, name in apps.items():
                    what = key.removesuffix(AFTER_OUTSIDE)
                    if what not in seen:
                        rows.append((owner, self._row(what, name, until)))
                        seen.add(what)
        return rows

    @staticmethod
    def _row(what: str, name: str, until: str) -> dict[str, str]:
        return {"what": what, "kind": kind(what), "name": name, "line": words.may(kind(what), name), "until": until}

    def forbid(self, session: str, project: str, what: str, until: Until | None = None) -> None:
        """Takes back every yes for it that this session has, also the one for the whole project."""
        what = what.casefold().removesuffix(AFTER_OUTSIDE)
        places = {"project": self._projects.get(project, {}), "session": self._sessions.get(session, {}).get("apps", {}),
                  "run": self._runs.get(session, {})}
        for place in places.values() if until is None else [places[until]]:
            for key in (what, what + AFTER_OUTSIDE):
                place.pop(key, None)
        self._save()

    def all(self, session: str, project: str) -> list[dict[str, str]]:
        """Everything this session has a yes for, and for how long. The longest one counts."""
        places = (("run", self._runs.get(session, {})), ("session", self._sessions.get(session, {}).get("apps", {})),
                  ("project", self._projects.get(project, {})))  # fmt: skip
        found: dict[str, dict[str, str]] = {}
        for until, allowed in places:
            for key, name in allowed.items():
                what = key.removesuffix(AFTER_OUTSIDE)
                found[what] = self._row(what, name, until)
        return sorted(found.values(), key=lambda one: (one["kind"] != "app", one["line"].casefold()))

    def end_run(self, session: str) -> None:
        self._runs.pop(session, None)

    def forget(self, session: str) -> None:
        self._runs.pop(session, None)
        if self._sessions.pop(session, None) is not None:
            self._save()

    def _save(self) -> None:
        self._file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        number, name = tempfile.mkstemp(dir=self._file.parent, prefix=".allowed-")
        with os.fdopen(number, "w", encoding="utf-8") as file:
            json.dump({"sessions": self._sessions, "projects": self._projects}, file, ensure_ascii=False)
        os.replace(name, self._file)
