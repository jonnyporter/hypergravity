"""The questions to the person, in the form that the screens get them.

Each is one JSON object in `arguments_json` of an approval. `docs/plan/computer.md` says what a screen may rely on.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..stakes import Outside
from . import scripts, words
from .kinds import App
from .looks import Look, Thing, cut, shorten

Question = dict[str, Any]

_YES, _FOR_SESSION, _FOR_PROJECT, _NO = "approve", "approve_session", "approve_always", "reject"
_FIELDS = ("field", "search", "textarea", "date", "combobox", "popup", "checkbox", "switch", "radio", "slider", "stepper")
_MOST_FIELDS = 14
_LONGEST_FIELD = 2_000


# What even Bypass asks about: it goes to somebody else, or it is gone.
_FOR_A_PERSON = frozenset(("sends", "buys", "deletes", "publishes", "gives_access"))


def needs_person(question: Question) -> bool:
    """Whether somebody has to answer this in Bypass too. There nothing asks for a folder, a site or a click, but which app
    it may use and what can't be undone are for the person in every mode."""
    match question["kind"]:
        case "app":
            return True
        case "step":
            return not _FOR_A_PERSON.isdisjoint(question["stakes"])
        case "script":
            return scripts.may_lose(question["script"])
    return False


def is_free(question: Question, asks: str, *, is_bypass: bool) -> bool:
    """Whether this is done without asking. "never" is a person's own word and covers everything that is a question at all.
    What no app may do here (passwords, banking, the Terminal) is refused before and never becomes a question."""
    if asks == "never":
        return True
    if asks == "serious":
        return question["kind"] == "app" or not needs_person(question)
    return is_bypass and not needs_person(question)


def _choices(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [{"decision": decision, "words": said} for decision, said in pairs]


def _read(outside: Sequence[Outside], matched: str = "") -> dict[str, Any]:
    """What it has read from others, the newest first and each place once."""
    newest = {text.source: text for text in outside}
    if not newest:
        return {}
    shown = list(reversed(newest.values()))
    said = [words.has_read([text.source for text in shown])]
    if matched:
        said.append(words.from_outside(matched))
    return {
        "read": " ".join(said),
        "read_texts": [{"source": text.source, "text": cut(text.text, 300)} for text in shown if text.text][:3],
    }


def use_app(app: App) -> Question:
    # Screens that know nothing of this yet ask "Use <tool>?", and that is right here.
    return {
        "kind": "app", "app": app.as_data(), "tool": app.name, "title": words.use_app(app.name), "text": words.USE_APP,
        "choices": _choices((_FOR_SESSION, words.ALLOW), (_FOR_PROJECT, words.IN_THE_PROJECT), (_NO, words.NO)),
    }  # fmt: skip


def only_now(question: Question, *, keeps_session: bool) -> Question:
    """The same question without a yes that lasts: never for the project, and for the session only where that is said. A yes
    for this time takes the place of what is gone, so that there is always one."""
    gone = {_FOR_PROJECT} if keeps_session else {_FOR_PROJECT, _FOR_SESSION}
    choices = [choice for choice in question["choices"] if choice["decision"] not in gone]
    if all(choice["decision"] == _NO for choice in choices):
        choices = [*_choices((_YES, words.ONCE)), *choices]
    return {**question, "choices": choices}


def use_site(site: str, app: App, look: Look, outside: Sequence[Outside]) -> Question:
    site = site.strip().lower()
    look_site = str(look.get("site") or "").strip().lower()
    address = str(look.get("address") or "") if look_site == site else ""
    return {
        "kind": "site", "app": app.as_data(), "site": site, "address": address,
        "title": words.use_site(site, app.name), "text": words.USE_SITE if site else words.USE_UNKNOWN_SITE,
        "window": str(look.get("title") or ""), **_read(outside),
        "choices": _choices((_FOR_SESSION, words.FOR_THE_TASK), (_NO, words.NO)),
    }  # fmt: skip


def type_in(app: App, outside: Sequence[Outside]) -> Question:
    return {
        "kind": "typing", "app": app.as_data(), "title": words.type_in(app.name), "text": "", **_read(outside),
        "choices": _choices((_YES, words.ONCE), (_FOR_SESSION, words.FOR_THE_TASK), (_NO, words.NO)),
    }  # fmt: skip


def use_clipboard(app: App, outside: Sequence[Outside]) -> Question:
    return {
        "kind": "clipboard", "app": app.as_data(), "title": words.USE_CLIPBOARD, "text": words.CLIPBOARD, **_read(outside),
        "choices": _choices((_YES, words.ONCE), (_FOR_SESSION, words.FOR_THE_TASK), (_NO, words.NO)),
    }  # fmt: skip


def open_files(file: Path, app: App, outside: Sequence[Outside]) -> Question:
    home = str(Path.home())
    return {
        "kind": "files", "app": app.as_data(), "title": words.open_files(file.parent.name, app.name), "text": words.OPEN_FILES,
        "file": str(file).replace(home, "~", 1) if file.is_relative_to(home) else str(file), **_read(outside),
        "choices": _choices((_YES, words.ONCE), (_FOR_SESSION, words.FOR_THE_TASK), (_NO, words.NO)),
    }  # fmt: skip


def run_script(apps: Sequence[App], script: str, outside: Sequence[Outside]) -> Question:
    return {
        "kind": "script", "apps": [app.as_data() for app in apps], "title": words.run_script([app.name for app in apps]),
        "text": words.SCRIPT, "script": script, **_read(outside), "choices": _choices((_YES, words.DO_IT), (_NO, words.DO_NOT)),
    }  # fmt: skip


def do_step(
    do: str, what: str, app: App, stakes: Sequence[str], look: Look, thing: Thing | None, outside: Sequence[Outside],
    *, text: str = "", picture: str | None = None, has_changed: bool = False,
    unclear: Sequence[str] = (), matched: str = "",
) -> Question:  # fmt: skip
    """Everything is prepared, and this is what the person sees before it happens."""
    said = [words.HAS_CHANGED] if has_changed else []
    for stake in words.AT_STAKE:
        if stake not in stakes:
            continue
        if stake == "unclear":
            said += [words.UNCLEAR[why] for why in dict.fromkeys(unclear) if why in words.UNCLEAR] or [words.AT_STAKE["unclear"]]
        else:
            said.append(words.AT_STAKE[stake])
    question: Question = {
        "kind": "step", "app": app.as_data(), "title": words.do_step(do, what, app.name), "text": " ".join(said),
        "stakes": list(stakes), "window": look["title"], "fields": in_fields(look), **_read(outside, matched),
        "choices": _choices((_YES, words.DO_IT), (_NO, words.DO_NOT)),
    }  # fmt: skip
    if picture:
        question["picture"] = picture
        if thing is not None and (width := look["size"][0]) and (height := look["size"][1]):
            left, top, wide, high = thing["frame"]
            question["frame"] = [round(part, 4) for part in (left / width, top / height, wide / width, high / height)]
    if text:
        # All of it, or they would say yes to something they have not seen.
        question["writes"] = text
    return question


def in_fields(look: Look) -> list[dict[str, Any]]:
    """What is filled in, for whoever can't see the picture. Never a password. `length` stands where a text goes on."""
    found: list[dict[str, Any]] = []
    for thing in look["things"]:
        if thing["is_secret"] or thing["role"] not in _FIELDS:
            continue
        value = thing.get("value") or next((state for state in thing["states"] if state in ("on", "mixed", "selected")), "")
        if value:
            found.append({"name": cut(thing["name"], 40), "value": shorten(value, _LONGEST_FIELD)})
            if (length := thing.get("length") or len(value)) > _LONGEST_FIELD:
                found[-1]["length"] = length
    if look.get("over"):
        found = [{"name": "", "value": shorten(t["name"], 200)} for t in look["things"] if t["role"] in ("text", "heading") and t["name"]] + found
    return found[:_MOST_FIELDS]
