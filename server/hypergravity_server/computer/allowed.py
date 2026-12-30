"""Which sessions may use apps at all, and which apps each of them may use.

Every session may, unless a person has switched it off for this Mac or for that session. Work that nobody watches may not,
unless a person has switched it on there. Which apps is for a person to say, and for nobody else. Three kinds of yes: until
the work on this message is over, in this session, and always in this project. The first one is never written down.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

from .. import platform
from . import words

Until = Literal["run", "session", "project"]
Kind = Literal["app", "clipboard", "typing", "files", "site"]
CLIPBOARD = "clipboard"
# In place of a folder, for all work that belongs to no project.
WITHOUT_PROJECT = ""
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


# How much somebody wants to be asked about work in apps, on this whole Mac. The first is what holds when nothing was chosen.
ASKS = ("each", "serious", "never")


class Allowed:
    def __init__(self, file: Path) -> None:
        self._file = file
        self._runs: defaultdict[str, dict[str, str]] = defaultdict(dict)
        try:
            known = json.loads(file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            known = {}
        except (OSError, ValueError):
            known = None
        # What can't be read allows nothing, or a switch that somebody turned off would be on again.
        self.is_on_here = isinstance(known, dict) and known.get("is_on", True) is True
        known = known if isinstance(known, dict) else {}
        # A word that is not known asks as if nothing was chosen.
        self.asks: str = asks if (asks := known.get("asks")) in ASKS else ASKS[0]
        self._sessions: dict[str, dict[str, Any]] = known.get("sessions") or {}
        self._projects: dict[str, dict[str, str]] = known.get("projects") or {}

    def chosen(self, session: str) -> bool | None:
        """What was said for this session alone. Nothing for nearly all of them."""
        said = self._sessions.get(session, {}).get("is_on")
        return said if isinstance(said, bool) else None

    def is_on(self, session: str) -> bool:
        """Whether this session may use apps. If not, it does not even see the tools for it."""
        said = self.chosen(session)
        return self.is_on_here if said is None else said

    def switch(self, session: str, is_on: bool) -> None:
        self._sessions.setdefault(session, {})["is_on"] = is_on
        if not is_on:
            self._runs.pop(session, None)
        self._save()

    def switch_here(self, is_on: bool) -> None:
        """For this whole Mac. Off is off everywhere, and what was off alone stays off when it is switched on again."""
        self.is_on_here = is_on
        if not is_on:
            for known in self._sessions.values():
                if known.get("is_on"):
                    del known["is_on"]
            self._runs.clear()
        self._save()

    def ask(self, asks: str) -> None:
        """How much to ask on this whole Mac: for each app, only before what is serious, or never."""
        if asks not in ASKS:
            raise ValueError(asks)
        self.asks = asks
        self._save()

    def keep_out(self, sessions: Iterable[str]) -> None:
        """Nobody watches these, so they get no apps by themselves. A switch that somebody has set stays as it is."""
        new = [session for session in sessions if self.chosen(session) is None]
        for session in new:
            self._sessions.setdefault(session, {})["is_on"] = False
        if new:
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
        platform.create_private_dir(self._file.parent)
        number, name = tempfile.mkstemp(dir=self._file.parent, prefix=".allowed-")
        with os.fdopen(number, "w", encoding="utf-8") as file:
            known = {"is_on": self.is_on_here, "asks": self.asks, "sessions": self._sessions, "projects": self._projects}
            json.dump(known, file, ensure_ascii=False)
        os.replace(name, self._file)
