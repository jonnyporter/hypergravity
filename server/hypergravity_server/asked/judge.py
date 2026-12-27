"""Holds the answer of a model against the person's words and the files. No proof, no "done".

Everything here is plain: it asks nobody and reads no file. What the model says counts only where
the quote is really in the person's words and the place is really in what was made.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .types import AskedCheck, AskedExtra, AskedPoint

MOST_POINTS = 40
MOST_EXTRA = 5
_ANSWERS = ("done", "partly", "missing", "unsure")
_MOST_QUOTE = 300
_MOST_NOTE = 200
_CHECK_WORDS_RE = re.compile(r"\b(test|tests|check|checks|build|builds|compile|compiles|pass|passes|lint)\b", re.I)
# Words in "don't change anything else" that say nothing about what was to stay.
_COMMON = {
    "touch", "change", "changes", "delete", "remove", "edit", "modify", "alter", "move", "rename", "anything",
    "everything", "something", "else", "other", "others", "rest", "please", "already", "there", "that", "this", "with",
    "they", "them", "from", "have", "should", "make", "want", "their", "your",
}
# The person's own words must say that something was to stay or not to happen. A model can't call a piece of work that.
_LEAVE_RE = re.compile(
    r"\b(no|not|never|nothing|none|without|avoid|except|only|just|leave|keep|stay|stays|untouched|unchanged|same|as is"
    r"|nicht|nichts|kein\w*|ohne|nie|nur|lass\w*|behalt\w*|bleib\w*|sin|nunca|nada|solo|sólo|deja\w*|manten\w*"
    r"|pas|sans|jamais|rien|seulement|laisse\w*|garde\w*)\b|n't\b|不|别|沒|没|ない|しない|まま", re.I)
_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


@dataclass(frozen=True)
class Said:
    """Something the person wrote."""

    n: int
    id: str
    text: str
    kind: str = "message"  # message, answer, agreed
    question: str = ""


@dataclass(frozen=True)
class Changed:
    path: str
    status: str  # A, M, D, R
    # The difference, or the text of a made file.
    text: str = ""
    binary: bool = False
    lines: int | None = None


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    output: str = ""


@dataclass
class Material:
    said: list[Said] = field(default_factory=list)
    changes: list[Changed] = field(default_factory=list)
    # What the worker wrote at the end.
    reply: str = ""
    checks: list[Check] = field(default_factory=list)
    # Some of the files were too long or too many for one look.
    cut: bool = False
    # Some of the person's words were cut.
    words_cut: bool = False


def unframed(text: str) -> str:
    """Words that a model copied out of the material, the way they stood there before `pack.prompt` framed them."""
    return text.replace("<\\/", "</").replace("<\\words", "<words")


def normal(text: str) -> str:
    """One way to compare quotes: spaces, quote marks, dashes and capitals do not count."""
    text = unicodedata.normalize("NFKC", unframed(text))
    for old, new in (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'), ("–", "-"), ("—", "-")):
        text = text.replace(old, new)
    return " ".join(text.split()).casefold()


def point_id(message_id: str, quote: str) -> str:
    return hashlib.sha256(f"{message_id}\n{normal(quote)}".encode()).hexdigest()[:12]


def parse(raw: str) -> dict[str, Any] | None:
    """The first JSON object with `points` in what a model wrote."""
    decoder = json.JSONDecoder()
    start = raw.find("{")
    while start >= 0:
        try:
            found, _ = decoder.raw_decode(raw, start)
        except ValueError:
            found = None
        if isinstance(found, dict) and isinstance(found.get("points"), list):
            return found
        start = raw.find("{", start + 1)
    return None


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    value = " ".join(unframed(value).split())
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _find_said(material: Material, quote: str, hint: int | None) -> Said | None:
    wanted = normal(quote)
    if len(wanted) < 3:
        return None
    # The later word beats the earlier one, so the latest message that has the quote is taken.
    ordered = sorted(material.said, key=lambda s: (s.n != hint, -s.n))
    return next((said for said in ordered if wanted in normal(said.text)), None)


def _line_of(diff: str, shows: str) -> int | None:
    """The line in the new file on which the difference has `shows`."""
    wanted = normal(shows.split("\n")[0])
    at = None
    for line in diff.split("\n"):
        hunk = _HUNK_RE.match(line)
        if hunk:
            at = int(hunk.group(1))
        elif at is not None:
            if line.startswith("-"):
                continue
            if wanted and wanted in normal(line[1:]):
                return at
            at += 1
    return None


def _has(text: str, shows: str) -> bool:
    wanted = normal(shows)
    if len(wanted) < 3:
        return False
    # A difference marks every line at its start. The model may copy it with or without.
    bare = "\n".join(line[1:] if line[:1] in "+- " else line for line in text.split("\n"))
    return wanted in normal(text) or wanted in normal(bare)


def _left_alone(quote: str, material: Material) -> bool:
    """Whether these words ask for something to stay, and no changed line names what was to stay."""
    quote = normal(quote)
    if not _LEAVE_RE.search(quote):
        return False
    things = {w for w in re.findall(r"\w{4,}", quote) if not _LEAVE_RE.fullmatch(w)} - _COMMON
    for change in material.changes:
        lines = change.text.split("\n")
        if any(line.startswith("@@") for line in lines):
            lines = [line for line in lines if line[:1] in "+-"]
        changed = normal(change.path + " " + " ".join(lines))
        if any(thing in changed for thing in things):
            return False
    return True


def _proof(point: dict[str, Any], material: Material) -> tuple[bool, str, int | None, str]:
    """Whether the place the model names is there: (found, path, line, place)."""
    shows = point.get("shows") if isinstance(point.get("shows"), str) else ""
    name = _text(point.get("check"), 100)
    if name:
        check = next((c for c in material.checks if normal(c.name) == normal(name)), None)
        if check is not None and check.passed:
            return True, "", None, check.name
    path = _text(point.get("path"), 400).removeprefix("./")
    if path:
        change = next((c for c in material.changes if c.path == path), None)
        if change is None:
            return False, "", None, ""
        line = _int(point.get("line"))
        if line is not None and change.lines is not None and line > change.lines:
            return False, "", None, ""
        if change.binary or change.status == "D":
            return True, path, None, ""
        if not _has(change.text, shows):
            return False, "", None, ""
        return True, path, _line_of(change.text, shows) or line, ""
    # Something was to be left alone. No line shows that, only that every change was read and none goes against it.
    if point.get("wants") == "leave" and not material.cut and _left_alone(str(point.get("quote")), material):
        return True, "", None, ""
    # What the worker wrote is proof only where an answer was wanted, not where work was.
    if (not material.changes or point.get("wants") == "reply") and _has(material.reply, shows):
        return True, "", None, "reply"
    return False, "", None, ""


def judge(raw: dict[str, Any], material: Material, set_aside: Iterable[str] = ()) -> AskedCheck:
    """The answer as it is kept."""
    aside = [normal(quote) for quote in set_aside]
    failed = [check for check in material.checks if not check.passed]
    points: list[AskedPoint] = []
    covered: set[int] = set()
    complete = not material.words_cut
    given = raw.get("points") if isinstance(raw.get("points"), list) else []
    for item in given:
        if not isinstance(item, dict):
            complete = False
            continue
        quote = _text(item.get("quote"), _MOST_QUOTE)
        said = _find_said(material, quote.rstrip("…"), _int(item.get("message")))
        if said is None:
            # Not the person's words, for example words out of a file. It is not shown, and it is
            # not sure any more that everything was looked at.
            complete = False
            continue
        covered.add(said.n)
        ident = point_id(said.id, quote)
        if any(p.id == ident for p in points):
            continue
        if len(points) >= MOST_POINTS:
            complete = False
            break
        answer = item.get("answer") if item.get("answer") in _ANSWERS else "unsure"
        note = _text(item.get("note"), _MOST_NOTE)
        found, path, line, place = _proof(item, material)
        if answer == "done" and not found:
            answer, note = "unsure", ""
        elif answer == "missing" and material.cut:
            # It may be in a part that was not read.
            answer, note = "unsure", ""
        if answer == "done" and failed and _CHECK_WORDS_RE.search(quote):
            answer, note, path, line, place = "partly", "", "", None, failed[0].name
        points.append(AskedPoint(
            id=ident, quote=quote, message_id=said.id, answer=answer, note=note,
            path=path, line=line, place=place,
            set_aside=any(a and (a in normal(quote) or normal(quote) in a) for a in aside),
        ))
    none = raw.get("no_wish") if isinstance(raw.get("no_wish"), list) else []
    covered.update(n for n in none if _int(n))
    if any(said.kind == "message" and said.n not in covered for said in material.said):
        complete = False
    return AskedCheck(state="done", points=points, extra=_extra(raw, material, points), complete=complete)


def _extra(raw: dict[str, Any], material: Material, points: list[AskedPoint]) -> list[AskedExtra]:
    paths = {change.path for change in material.changes}
    used = {point.path for point in points if point.path}
    extra: dict[str, str] = {}
    # A deleted file that no point needs is said even when the model keeps quiet about it.
    for change in material.changes:
        if change.status == "D" and change.path not in used:
            extra[change.path] = ""
    for item in raw.get("extra") if isinstance(raw.get("extra"), list) else []:
        if not isinstance(item, dict):
            continue
        path = _text(item.get("path"), 400).removeprefix("./")
        if path in paths:
            extra[path] = _text(item.get("text"), _MOST_NOTE) or extra.get(path, "")
    return [AskedExtra(path=path, text=text) for path, text in list(extra.items())[:MOST_EXTRA]]


def verdict(check: AskedCheck) -> dict[str, Any]:
    """What the one line says. `all_there` only when nothing is open and nothing was skipped."""
    total = len(check.points)
    open_points = [p for p in check.points if not p.set_aside]
    missing = sum(p.answer in ("missing", "partly") for p in open_points)
    unsure = sum(p.answer == "unsure" for p in open_points)
    if missing:
        kind = "missing"
    elif not total:
        kind = "no_points"
    elif unsure or not check.complete:
        kind = "unclear"
    elif any(p.set_aside and p.answer != "done" for p in check.points):
        kind = "settled"
    else:
        kind = "all_there"
    return {"kind": kind, "total": total, "missing": missing, "unsure": unsure}


def open_points(check: AskedCheck) -> list[AskedPoint]:
    """What "Finish what's missing" asks for."""
    return [p for p in check.points if not p.set_aside and p.answer in ("missing", "partly")]


def in_order(points: list[AskedPoint]) -> list[AskedPoint]:
    """What is missing stands on top, what was set aside at the end."""
    rank = {"missing": 0, "partly": 1, "unsure": 2, "done": 3}
    return sorted(points, key=lambda p: (p.set_aside, rank[p.answer]))
