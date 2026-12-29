"""How a look at a window becomes the short lines that a model reads, and what is different between two looks.

What a look holds is written down in `docs/plan/computer.md`.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .kinds import kind_of

Look = dict[str, Any]
Thing = dict[str, Any]

_LONGEST_VALUE = 40
_LONGEST_NAME = 60
_LONGEST_TEXT = 120
_MOST_THINGS = 100
_SMALL_WINDOW = 30
# A first look that leaves out less than this makes the model ask for the whole window and gains nothing.
_WORTH_LEAVING_OUT = 0.4
# When a larger part of a window is different, the whole window says it better than a list of changes.
_NEW_PART = 0.4
_READ = ("text", "heading", "row", "item")
_TWO_STATES = {"on": "off", "off": "on", "open": "closed", "closed": "open"}


def on_screen(apps: list[dict[str, Any]]) -> str:
    """For a model that does not know what is there. The hands name the nearest app first."""
    near = [cut(app["name"], 60) for app in apps if app.get("is_on_screen")][:6]
    others = [cut(app["name"], 60) for app in apps if app["is_running"] and not app.get("is_on_screen")][:8]
    return " ".join([
        *([f"On the screen, nearest first: {', '.join(near)}."] if near else []),
        *([f"Open without a window in sight: {', '.join(others)}."] if others else []),
    ])


def cut(text: str, longest: int) -> str:
    """In one line, with an ellipsis where something is missing. Quotes would end it too early."""
    line = " ".join(text.replace('"', "'").split())
    return line if len(line) <= longest else line[: longest - 1].rstrip() + "…"


def shorten(text: str, longest: int) -> str:
    """As it is, for people to read, and without its end when it is longer."""
    return text if len(text) <= longest else text[: longest - 1].rstrip() + "…"


def framed(what: str, text: str) -> str:
    """A text from an app behind a line of ours. Nothing in it can look like the end of it, and so like a line of ours."""
    if "\n" not in text and "\r" not in text:
        return f"{what}: {text}"
    while (end := f"<<{secrets.token_hex(2)}>>") in text:
        pass
    return f"{what}, up to {end}:\n{text}\n{end}"


def find(look: Look | None, number: int | None) -> Thing | None:
    return next((thing for thing in (look or {}).get("things", []) if thing["n"] == number), None)


def proves(look: Look, then: dict[str, str]) -> bool | None:
    """None means the observation cannot establish either presence or absence."""
    if look.get("more") or {"loading", "incomplete"}.intersection(look["states"]):
        return None
    if "thing" in then:
        matches = [t for t in look["things"] if f"e{t['n']}" == then["thing"]]
    else:
        matches = [t for t in look["things"] if t["name"] == then["name"]]
    if not matches:
        return False
    if len(matches) != 1:
        return None
    thing = matches[0]
    if thing["is_secret"] or thing["role"] == "password" or thing.get("length"):
        return None
    if "value" not in then:
        return True
    if thing["role"] in ("checkbox", "switch", "radio"):
        states = {"on", "off", "mixed"}.intersection(thing["states"])
        return then["value"] in states if len(states) == 1 else None
    return thing.get("value") == then["value"]


def opened_list(before: Look, after: Look, number: int | None) -> list[Thing]:
    """Opening a group can make the requested label appear without selecting it."""
    if before["window"] != after["window"] or before.get("over") != after.get("over"):
        return []
    group = find(before, number)
    now = find(after, number)
    if not group or not now or group["name"] != now["name"]:
        return []
    old = {t["n"] for t in before["things"]}
    choices = ("button", "item", "row", "radio", "menu", "checkbox", "switch")
    added = [t for t in after["things"] if t["n"] not in old and t["role"] in choices]
    if not added:
        return []
    # Some apps only give the count at the end of the button's name.
    if ("open" in now["states"] and "open" not in group["states"]
            or "closed" in group["states"] or group["role"] == "heading"
            or group["name"].endswith(f", {len(added)}")):
        return added
    return []


def shown_choices(look: Look, thing: Thing) -> list[Thing]:
    """What stands below a group that is open already. Its name ends with their number, such as "Film, 3"."""
    count = re.search(r", (\d{1,2})$", thing["name"])
    at = next((i for i, t in enumerate(look["things"]) if t["n"] == thing["n"]), None)
    if not count or at is None or not (most := int(count[1])):
        return []
    below = look["things"][at + 1 : at + 1 + most]
    is_whole = len(below) == most and all(
        t["role"] in ("button", "item", "row", "radio") and t.get("section") == thing.get("section")
        and not t["is_secret"] and not re.search(r", \d{1,2}$", t["name"]) for t in below
    )
    return below if is_whole else []


def says_so(before: Look, after: Look | None, name: str) -> str:
    """A new text of the app with the name of what was pressed, such as "Applied Warm Film". What follows a comma in a name,
    such as a time, is rarely repeated there."""
    name = name.split(",")[0].strip()
    if not after or before["window"] != after["window"] or len(name) < 4:
        return ""
    says = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.I)
    old = {(t["role"], t["name"]) for t in before["things"]}
    return next((cut(t["name"], 80) for t in after["things"] if t["role"] in ("text", "heading") and (t["role"], t["name"]) not in old
                 and says.search(t["name"]) and name.casefold() != t["name"].casefold()
                 and not t["is_secret"] and not is_from_outside(after, t)), "")


_WRITTEN_INTO = ("field", "password", "textarea", "combobox", "search", "date", "slider", "stepper")
_ONLY_READ = ("text", "heading", "image")


def named(look: Look | None, name: str, tool: str) -> list[Thing]:
    """The things that go by this name and can be meant by a step. More than one, when nobody can tell which."""

    def plain(text: str) -> str:
        return " ".join(text.casefold().split()).strip(" :*….")

    def fits(thing: Thing) -> bool:
        if tool == "app_write":
            return thing["role"] in _WRITTEN_INTO
        return thing["role"] not in _ONLY_READ

    wanted, there = plain(name), (look or {}).get("things", [])
    if not wanted:
        return []
    able = [thing for thing in there if fits(thing)]
    # A text can be pressed too, where nothing else has the name.
    for things in (able, [] if tool == "app_write" else there):
        for is_it in (str.__eq__, str.startswith, str.__contains__):
            if found := [thing for thing in things if is_it(plain(thing["name"]), wanted)]:
                return found if len(found) < 2 else [t for t in found if "disabled" not in t["states"]] or found
    return []


def in_short(thing: Thing) -> str:
    """`e20 button "Send"`"""
    longest = _LONGEST_TEXT if thing["role"] in _READ else _LONGEST_NAME
    return f'e{thing["n"]} {thing["role"]} "{cut(thing["name"], longest)}"'


def _line(thing: Thing, look: Look, stakes: str | None, *, local_live: bool = False) -> str:
    line, marks = in_short(thing), list(thing["states"])
    value = thing.get("value")
    if thing["is_secret"]:
        marks.append("hidden")
    elif thing["role"] in ("table", "list"):
        marks += [value] if value else []
    elif value is not None:
        line += f' = "{cut(value, _LONGEST_VALUE)}"'
        if (length := thing.get("length") or len(value)) > _LONGEST_VALUE:
            marks.append(f"{length} characters")
    if look.get("focused") == thing["n"]:
        marks.append("focused")
    if look.get("hovered") == thing["n"]:
        marks.append("under pointer")
    if not thing["name"].strip() and thing["role"] in ("button", "link", "menu", "image"):
        marks.append("no name")
    if stakes:
        # A warning about a possible effect is not an instruction to declare it.
        marks.append("helper asks for approval" if local_live else f"needs a yes: {stakes}")
    if marks:
        line += f" ({', '.join(marks)})"
    return line + (f" in e{thing['row']}" if thing.get("row") else "")


_STATES = {"modal": "has to be answered first", "incomplete": "not everything could be read, search for what is missing"}


def head(look: Look) -> str:
    """`APP Expenses | WINDOW 1 "Expenses" | sheet | Return: e30 "Save"`"""
    parts = [f"APP {cut(look['app']['name'], 100)}", f'WINDOW {look["window"]} "{cut(look["title"], 80)}"']
    parts += [look["over"]] if look.get("over") else []
    parts += [_STATES.get(state, state) for state in look["states"] if state != "front"]
    if file := look.get("file"):
        parts.append(f'file "{cut(file, 300)}"')
    if (scroll := look.get("scroll")) is not None:
        parts.append(f"scrolled {scroll}%")
    if look.get("hovered") is None and isinstance(pointer := look.get("pointer"), list) and len(pointer) == 2:
        parts.append(f"pointer ({pointer[0]}, {pointer[1]})")
    for key, what in (("Return", "default"), ("Escape", "cancel")):
        if button := find(look, look.get(what)):
            parts.append(f'{key}: e{button["n"]} "{cut(button["name"], _LONGEST_VALUE)}"')
    return " | ".join(parts)


def is_from_outside(look: Look, thing: Thing) -> bool:
    """Whether somebody else may have written it: a web page, or what stands in a mail or a chat."""
    app = look["app"]["id"]
    return bool(thing["is_web"]) or (
        thing["role"] in _READ and (kind_of(app) in ("mail", "messages") or app.casefold() == "com.apple.finder")
    )


def shown(look: Look) -> tuple[list[Thing], int]:
    """The first 100 things that a model reads, and how many more were left out in all."""
    things = look["things"]
    return things[:_MOST_THINGS], int(look.get("more") or 0) + max(0, len(things) - _MOST_THINGS)


def _more(count: int) -> str:
    return f"… and {count} more things. Look with search to find one."


def _added(thing: Thing, look: Look, stakes: Mapping[int, str] | None) -> str:
    outside = "(outside) " if is_from_outside(look, thing) else ""
    return f"+ {outside}{_line(thing, look, (stakes or {}).get(thing['n']))}"


def extra_choices(look: Look, numbers: set[int], stakes: Mapping[int, str]) -> list[str]:
    """A group near the end of the hundred things can put its children beyond them."""
    return [_added(t, look, stakes) for t in look["things"][_MOST_THINGS:]
            if t["n"] in numbers and not t["is_secret"]][:20]


def _first_sections(look: Look, task: str, stakes: Mapping[int, str]) -> list[Thing]:
    """Keep each named control with its neighbours. Leave uncertain views whole."""
    things: list[Thing] = look["things"]
    if (len(things) < _SMALL_WINDOW or look.get("over") or look["others"]
            or {"modal", "loading", "incomplete"}.intersection(look["states"])):
        return things
    request = " ".join(task.casefold().split())
    matched: set[str | None] = set()
    keep: set[str | None] = set()
    controls = {look.get("focused"), look.get("default"), look.get("cancel"), look.get("hovered")}
    for thing in things:
        section = thing.get("section")
        if section == "Popover" or thing.get("row") is not None:
            return things
        if thing["is_secret"] or is_from_outside(look, thing) or thing["role"] in ("password", "text"):
            keep.add(section)
            continue
        if thing["n"] in stakes or thing["n"] in controls:
            keep.add(section)
        name = " ".join(thing["name"].casefold().split())
        if thing["role"] not in _ONLY_READ and 3 <= len(name) <= _LONGEST_NAME and name in request:
            if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", request):
                matched.add(section)
    if not matched:
        return things
    keep.update(matched)
    kept = [t for t in things if t.get("section") in keep]
    return kept if len(kept) <= len(things) * (1 - _WORTH_LEAVING_OUT) else things


def lines(look: Look, stakes: Mapping[int, str] | None = None, *, local_live: bool = False, task: str = "") -> list[str]:
    """Only the first local live look may show fewer than the usual first 100 things."""
    result = [head(look)]
    for other in look["others"]:
        marks = [*other["states"], *(["has to be answered first"] if other["is_modal"] else [])]
        result.append(f'ALSO WINDOW {other["window"]} "{cut(other["title"], 80)}"' + (f" ({', '.join(marks)})" if marks else ""))
    section: tuple[Any, bool] = (None, False)
    row: int | None = None
    things, more = shown(look)
    disabled = {t["name"] for t in things if "disabled" in t["states"]} if local_live else set()
    if local_live and task and not more:
        things = _first_sections(look, task, stakes or {})
        if len(things) < len(look["things"]):
            result.append("Sections matching the request. Use app_look for the whole window.")
    for thing in things:
        line = _line(thing, look, (stakes or {}).get(thing["n"]), local_live=local_live)
        if thing["name"] and thing["name"] in disabled and "disabled" not in thing["states"]:
            line += " (enabled)"
        # What is in a row stands beside it: `e36 row "R-1000 | Fenwick" with e37 checkbox "Done" (off)`
        if row is not None and thing.get("row") == row:
            result[-1] += f"{' with' if result[-1].endswith(row_end) else ','} {line.removesuffix(f' in e{row}')}"
            continue
        here = (thing.get("section"), is_from_outside(look, thing))
        if here != section:
            section = here
            result.append(f"@{cut(here[0] or 'Window', 80)}" + (" (outside)" if here[1] else ""))
        result.append(line)
        row, row_end = (thing["n"], line) if thing["role"] in ("row", "item") else (None, "")
    if more:
        result.append(_more(more))
    return result


@dataclass
class Difference:
    lines: list[str] = field(default_factory=list)
    # So much is different that the whole window says it better.
    is_new: bool = False


def _states(before: Thing, after: Thing) -> str:
    was, now = before["states"], after["states"]
    new = [state for state in now if state not in was]
    gone = [f"not {state}" for state in was if state not in now and _TWO_STATES.get(state) not in now and "mixed" not in now]
    return ", ".join(new + gone)


def _change(before: Thing, after: Thing) -> str | None:
    """What is different about one thing: `~ e6 field "Name" = "" -> "Jane"`"""
    parts: list[str] = []
    if (was := before.get("value") or "") != (now := after.get("value") or "") and after["role"] not in ("table", "list"):
        parts.append(f'= "{cut(was, _LONGEST_VALUE)}" -> "{cut(now, _LONGEST_VALUE)}"')
    if before["states"] != after["states"] and (states := _states(before, after)):
        parts.append(f"now {states}")
    name = ""
    if before["name"] != after["name"]:
        longest = _LONGEST_TEXT if after["role"] in _READ else _LONGEST_NAME
        name = f' -> "{cut(after["name"], longest)}"'
    return f"~ {in_short(before)}{name} {', '.join(parts)}".rstrip() if parts or name else None


def difference(before: Look | None, after: Look, stakes: Mapping[int, str] | None = None) -> Difference:
    """What is different in the same window. Places and the focus are left out."""
    if before is None or (before["window"], before.get("over")) != (after["window"], after.get("over")):
        return Difference(is_new=True)
    result: list[str] = []
    if before["title"] != after["title"]:
        result.append(f'~ window {after["window"]} "{cut(before["title"], 80)}" -> "{cut(after["title"], 80)}"')
    windows = {other["window"] for other in before["others"]} | {before["window"]}
    result += [f'+ window {other["window"]} "{cut(other["title"], 80)}"' for other in after["others"] if other["window"] not in windows]
    windows = {other["window"] for other in after["others"]} | {after["window"]}
    result += [f'- window {other["window"]} "{cut(other["title"], 80)}"' for other in before["others"] if other["window"] not in windows]

    before_things, before_more = shown(before)
    after_things, after_more = shown(after)
    old, new = {thing["n"]: thing for thing in before_things}, {thing["n"] for thing in after_things}
    for thing in after_things:
        if (was := old.get(thing["n"])) is None:
            result.append(_added(thing, after, stakes))
        elif change := _change(was, thing):
            result.append(change)
    result += [f"- {in_short(thing)}" for thing in before_things if thing["n"] not in new]
    most = max(len(before_things), len(after_things))
    is_new = len(result) > max(6, _NEW_PART * most)
    if after_more != before_more:
        result.append(_more(after_more) if after_more else "No more things are left out.")
    return Difference(result, is_new=is_new)


def outside_texts(look: Look) -> dict[str, list[str]]:
    """What somebody else wrote in this window, by the place it stands in. In a page that can be anything, also what stands on
    a button or in a field."""
    found: dict[str, list[str]] = {}
    app = look["app"]
    for thing in look["things"]:
        if thing["is_secret"] or not is_from_outside(look, thing):
            continue
        if texts := [text for text in (thing["name"], thing.get("value")) if text and text.strip()]:
            place = thing.get("section") or look["title"]
            found.setdefault(f"{look['app']['name']}, {place}" if place else look["app"]["name"], []).append(": ".join(texts))
    if kind_of(app["id"]) in ("mail", "messages", "browser") or app["id"].casefold() == "com.apple.finder":
        titles = [look["title"], *(other["title"] for other in look["others"])]
        unseen = [title for title in titles if title and f"{app['name']}, {title}" not in found]
        if unseen or not found:
            found.setdefault(app["name"], []).extend(unseen)
    return found
