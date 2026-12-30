"""Examples for Slingshot. A template has neither text to type nor a way to act on its own."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, ValidationError

from .. import platform
from ..files.hiding import has_secret
from .looks import Look, Thing, shown

_SKIP = frozenset("the this that like last yesterday today again same please for with from into and make fill out put".split())
_PRIVATE = re.compile(r"hidden:|password|passcode|secret|token|one.time|verification|\b(code|otp|pin|2fa|mfa|\d{4,})\b", re.I)
_VALUE = {"write": "text", "choose": "option"}
Digest = Annotated[str, Field(pattern="^[a-f0-9]{32}$")]


def words(text: str) -> set[str]:
    if len(text) > 512 or _PRIVATE.search(text) or has_secret(text):
        return set()
    return set(re.findall(r"\b[^\W\d_]{3,32}\b", text.casefold())) - _SKIP


def without_entries(task: set[str], steps: list[dict[str, Any]]) -> set[str]:
    """Leave no hint of an entry, including when it was part of the request."""
    terms = task.copy()
    for step in steps:
        given = step["given"]
        if set(given) - {"name", "thing", "text", "option", "stakes"}:
            return set()
        for key in ("text", "option"):
            value = given.get(key, "")
            if len(value) > 512 or _PRIVATE.search(value) or has_secret(value):
                return set()
            terms.difference_update(words(value))
    return terms


def _fingerprint(salt: str, text: str) -> str:
    return hashlib.blake2b(text.encode(), salt=bytes.fromhex(salt), digest_size=16).hexdigest()


def _unique(look: Look, thing: Thing) -> bool:
    name = thing["name"]
    return bool(name and len(name) <= 60 and name.isprintable() and not _PRIVATE.search(name) and not has_secret(name)
                and not thing["is_secret"] and not thing["is_web"] and not thing.get("site")
                and not look.get("site") and not look.get("more") and not {"loading", "incomplete"}.intersection(look["states"])
                and sum(t["name"] == name for t in look["things"]) == 1)


class Action(BaseModel):
    do: Literal["write", "choose", "press"]
    role: Literal["field", "textarea", "search", "combobox", "date", "button", "popup", "checkbox", "switch", "radio", "slider", "stepper"]
    label: Digest


class Template(BaseModel):
    id: Digest
    saved: int = Field(ge=0, le=253402300799)
    app: str = Field(pattern="^[A-Za-z0-9_-]+(\\.[A-Za-z0-9_-]+)+$", max_length=200)
    terms: list[Digest] = Field(min_length=1, max_length=64)
    steps: list[Action] = Field(min_length=1, max_length=25)

    def matches(self, index: int, look: Look, thing: Thing) -> bool:
        step = self.steps[index]
        return (look["app"]["id"] == self.app and thing["role"] == step.role
                and step.label == _fingerprint(self.id, thing["name"]) and _unique(look, thing))

    def accepts(self, plan: list[dict[str, Any]]) -> bool:
        if len(plan) != len(self.steps):
            return False
        for step, asked in zip(self.steps, plan):
            given, value = asked["given"], _VALUE.get(step.do)
            if (asked["tool"] != "app_" + step.do or not given.get("name") or set(given) - {"name", "stakes", value}
                    or value and not given.get(value)):
                return False
        return True

    def example(self, look: Look) -> str:
        steps = []
        visible = shown(look)[0]
        for index, step in enumerate(self.steps):
            name = next((t["name"] for t in visible if self.matches(index, look, t)), "")
            row = {"do": step.do, "name": name}
            if step.do in _VALUE:
                row[_VALUE[step.do]] = ""
            steps.append(row)
        return ("Optional learned app_do example. Fill all blanks from this request and exact current names. "
                "Ignore it if unsure.\n" + json.dumps({"learned": True, "steps": steps}, ensure_ascii=False))


class Learned:
    def __init__(self, file: Path) -> None:
        self.file = file
        self.items: list[Template] = []
        try:
            if file.is_file() and not file.is_symlink() and file.stat().st_size < 256_000:
                self.items = [Template.model_validate(row) for row in json.loads(file.read_bytes())[:32]]
        except (ValueError, TypeError, OSError, KeyError, RecursionError):
            pass

    def offer(self, app: str, task: set[str]) -> Template | None:
        best, score = None, 0
        for item in self.items:
            if item.app.casefold() != app.casefold():
                continue
            same = set(item.terms).intersection(_fingerprint(item.id, term) for term in task)
            size = max(len(task), len(item.terms))
            if len(same) < min(2, size) or 2 * len(same) < size:
                continue
            if len(same) > score:
                best, score = item, len(same)
            elif len(same) == score:
                best = None
        return best

    def remember(self, app: str, task: set[str], controls: list[tuple[str, Look, Thing]]) -> None:
        if not task or not controls or _PRIVATE.search(app) or has_secret(app):
            return
        if controls[0][1]["app"]["id"].casefold() != app.casefold():
            return
        app = controls[0][1]["app"]["id"]
        salt = secrets.token_hex(16)
        try:
            steps = []
            for do, look, thing in controls:
                if look["app"]["id"] != app or not _unique(look, thing):
                    return
                steps.append(Action(do=do, role=thing["role"], label=_fingerprint(salt, thing["name"])))
            template = Template(id=salt, saved=int(time.time()), app=app, terms=sorted(_fingerprint(salt, t) for t in task), steps=steps)
        except ValidationError:
            return
        old = self.offer(app, task)
        self._save([template, *(item for item in self.items if item != old)][:32])

    def rows(self) -> list[dict[str, Any]]:
        return [{"id": t.id, "saved": t.saved, "app": t.app, "steps": [f"{s.do} {s.role}" for s in t.steps]} for t in self.items]

    def forget(self, key: str) -> None:
        self._save([item for item in self.items if item.id != key])

    def _save(self, items: list[Template]) -> None:
        platform.create_private_dir(self.file.parent)
        with tempfile.NamedTemporaryFile(dir=self.file.parent, mode="w", delete_on_close=False) as out:
            json.dump([item.model_dump() for item in items], out)
            out.close()
            os.replace(out.name, self.file)
        self.items = items
