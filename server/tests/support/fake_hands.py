"""Stands in for the hands, the program that works in the windows of other apps.

It speaks their language on the looks that the real ones took of the test app, so a form can be filled in, saved in a
sheet and sent, and no window is ever touched. `Stage` is for the tests: it writes down what should be played, such as a
person who comes to the window, and reads what was asked and what the apps did. Everything lies in one folder, so an app
goes on where it was when the hands are started again, as real apps do.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import itertools
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

LOOKS = Path(__file__).resolve().parent / "looks"
TEST_APP, MAIL, PAGES, SLEEPING = (
    "net.oovra.hypergravity.hands.testapp", "com.apple.mail", "com.example.pages", "com.example.sleeping",
)  # fmt: skip
APPS = {TEST_APP: "Hands Test", MAIL: "Mail", PAGES: "Pages Test", SLEEPING: "Sleeping"}
NEVER = ("com.apple.keychainaccess", "com.apple.terminal")
STEPS = ("press", "write", "choose", "scroll", "drag", "keys", "open")
FIELDS = ("field", "textarea", "combobox", "search")
MENUS = {
    "File": ["New", "Save…", {"Export": ["PDF…", "Table (CSV)…"]}, "Send"],
    "Edit": ["Undo", "Copy", "Paste", "Make Upper Case"],
}
OPTIONS = {
    "Category": ["Travel", "Food", "Tools"],
    "City": ["Berlin", "Lisbon", "Oslo"],
    "Size": ["Small", "Large"],
    "row": ["Mark as done", "Copy", "Delete"],
}
SHORTCUTS = {"cmd+s": "Save…", "cmd+c": "Copy", "cmd+v": "Paste", "cmd+z": "Undo"}
CLIPBOARD = ("Copy", "Paste")
# The clock of the loop goes in steps of 16 ms on Windows, and a shorter sleep is over at once there.
MOMENT = 0.02 if sys.platform == "win32" else 0.01
MOVES = ("up", "down", "left", "right", "tab", "shift+tab", "home", "end", "pageup", "pagedown")
JPEG = (
    "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////"
    "wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA="
)


# ---------------------------------------------------------------- for the tests


def give_hands_time(monkeypatch: Any) -> None:
    """The real hands are one small program. These are Python behind two launchers on Windows, and their start alone can take
    longer than the look that goes with a message may."""
    if sys.platform == "win32":
        from hypergravity_server.computer import local

        monkeypatch.setattr(local, "_LONGEST_LOOK", 20)
        monkeypatch.setattr(local, "_LONGEST_LIVE_LOOK", 20)


class Stage:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._plays = folder / "plays"
        self._plays.mkdir(parents=True)
        self._numbers = itertools.count(1)
        # Only the tests need it. The stand-in itself runs without any of it.
        from support.programs import python_program

        self.program = python_program(folder / "hypergravity-hands", Path(__file__).resolve(), str(folder))

    def play(self, on: str = "now", **what: Any) -> None:
        """What happens with the next question `on`, or at once. `serve` lists all of it."""
        path = self._plays / f"{next(self._numbers):04}.json"
        path.with_suffix(".new").write_text(json.dumps({"on": on, **what}))
        path.with_suffix(".new").replace(path)

    @property
    def is_played(self) -> bool:
        return not any(self._plays.glob("*.json"))

    def _lines(self, name: str) -> list[dict[str, Any]]:
        try:
            return [json.loads(line) for line in (self.folder / name).read_text().splitlines()]
        except OSError:
            return []

    def asked(self, *kinds: str) -> list[dict[str, Any]]:
        """Every question so far, or those of some kinds. `start` stands for each start of the program."""
        return [line for line in self._lines("asked.jsonl") if not kinds or line["do"] in kinds]

    def did(self, what: str) -> list[dict[str, Any]]:
        """What the apps did: `sent`, `saved`, `deleted`, `ordered`."""
        return [line for line in self._lines("did.jsonl") if line["did"] == what]

    def things(self, app: str = TEST_APP, page: str = "form") -> dict[str, Any]:
        """What is in a page now, by its name."""
        apps = json.loads((self.folder / "apps.json").read_text())
        return {thing["name"]: thing.get("value", thing["states"]) for thing in apps[app]["pages"][page]["things"]}


# ---------------------------------------------------------------- the program


class Trouble(Exception):
    def __init__(self, why: str, text: str) -> None:
        super().__init__(text)
        self.why = why


def same(one: str, other: str) -> bool:
    return one.casefold().rstrip("….") == other.casefold().rstrip("….")


class App:
    """The windows of one app: a form, a table, a board, a web page, and what lies over them."""

    def __init__(self, stage: Theatre, id: str, known: dict[str, Any] | None, shift: int) -> None:
        self.stage, self.id, self.name, self.shift = stage, id, APPS[id], shift
        self.data: dict[str, Any] = known or {
            "is_running": id != SLEEPING, "page": "form", "over": None, "title": "Expenses", "file": None, "scroll": 0,
            "pages": {page: json.loads((LOOKS / f"{page}.json").read_text()) for page in ("form", "table", "board", "web")},
        }  # fmt: skip
        # Rows that were only found by a search.
        self.found: dict[int, dict[str, Any]] = {}

    # What is there.

    def _there(self) -> dict[str, Any]:
        over = self.data["over"]
        if over is None:
            return self.data["pages"][self.data["page"]]
        look = self.data.setdefault(over, json.loads((LOOKS / f"{over}.json").read_text()))
        if over == "modal" and look["things"][0]["n"] == 1:
            for key in ("default", "cancel"):
                look[key] += 100
            for thing in look["things"]:
                thing["n"] += 100
        return look

    def look(self) -> dict[str, Any]:
        """The window as data, with the numbers that this start of the hands has for everything."""
        look = copy.deepcopy(self._there())
        look["app"] = {"id": self.id, "name": self.name}
        look["window"] += self.shift
        for other in look["others"]:
            other["window"] += self.shift
        for key in ("focused", "default", "cancel"):
            if key in look:
                look[key] += self.shift
        for thing in look["things"]:
            thing["n"] += self.shift
            if "row" in thing:
                thing["row"] += self.shift
        if self.data["over"] == "modal":
            look["states"] = ["modal"]
        else:
            look["title"] = self.data["title"]
        if self.data["file"]:
            look["file"] = self.data["file"]
        if "scroll" in look:
            look["scroll"] = self.data["scroll"]
        look["mark"] = self.mark(look)
        return look

    def mark(self, look: dict[str, Any]) -> str:
        """What a yes of the person holds for: buttons, fields, sites, and texts with an amount or an address."""
        is_over = self.data["over"] is not None
        seen = [
            (thing["n"], thing["role"], thing["name"], thing.get("value"), thing["states"], thing.get("site"))
            for thing in look["things"]
            if is_over or thing["role"] != "text" or re.search(r"@|\d+\.\d\d", thing["name"])
        ]
        return hashlib.sha256(
            json.dumps([look["window"], look["title"], look.get("file"), look.get("site"), look.get("over"), seen]).encode()
        ).hexdigest()[:12]

    def thing(self, number: int | None) -> dict[str, Any]:
        for thing in (*self._there()["things"], *self.found.values()):
            if number is not None and thing["n"] == number - self.shift:
                return thing
        raise Trouble("gone", f"There is no e{number} in this window. Look again.")

    def named(self, name: str, page: str | None = None) -> dict[str, Any]:
        return next(thing for thing in self.data["pages"][page or "form"]["things"] if thing["name"] == name)

    def status(self, text: str) -> None:
        next(thing for thing in self.data["pages"]["form"]["things"] if thing.get("identifier") == "status")["name"] = text

    def drawn(self, text: str) -> None:
        """What was done in the drawing, which has no numbers inside."""
        next(thing for thing in self.data["pages"]["board"]["things"] if thing["role"] == "canvas")["name"] = text

    def set_site(self, site: str | None) -> None:
        """Changes or clears the site of the web page."""
        page = self.data["pages"]["web"]
        if site:
            page["site"], page["address"] = site, f"https://{site}/"
        else:
            page.pop("site", None)
            page.pop("address", None)
        for thing in page["things"]:
            if thing["is_web"]:
                if site:
                    thing["site"] = site
                else:
                    thing.pop("site", None)

    # What can be done.

    def press(self, thing: dict[str, Any]) -> None:
        role, name, over = thing["role"], thing["name"], self.data["over"]
        if thing["is_secret"]:
            raise Trouble("secret", "Passwords are for the person.")
        if "disabled" in thing["states"]:
            raise Trouble("not_possible", f'"{name}" is switched off.')
        if role in ("popup", "menu"):
            raise Trouble("unclear", "Use choose, and say what to choose.")
        if role == "tab":
            self.data["page"] = name.lower()
            for page in self.data["pages"].values():
                for tab in page["things"][:5]:
                    tab["states"] = ["selected"] if tab["name"] == name else []
        elif role in ("checkbox", "switch"):
            thing["states"] = ["off"] if "on" in thing["states"] else ["on"]
        elif role in ("row", "radio"):
            thing["states"] = ["selected"]
        elif over == "sheet":
            if name == "Save":
                name = self._there()["things"][0]["value"]
                self.status(f"Saved as {name}")
                self.stage.did("saved", **{"as": name})
            self.data["over"] = None
        elif over in ("alert", "modal"):
            if name in ("Delete", "Reset"):
                self.stage.did("deleted", what=name)
            self.data["over"] = None
        elif name in ("Save…", "Delete…", "Reset…"):
            self.data["over"] = {"Save…": "sheet", "Delete…": "alert", "Reset…": "modal"}[name]
        elif name == "Send":
            self.send()
        elif name == "Slow":
            asyncio.get_running_loop().call_later(0.3, self.status, "Loaded after a while")
        elif name == "Place order":
            self.stage.did("ordered", street=self.named("Street", "web")["value"])

    def send(self) -> None:
        values = {name.lower(): self.named(name)["value"] for name in ("Name", "Email", "Amount", "Notes")}
        self.status(f"Sent to {values['email']}")
        self.stage.did("sent", app=self.id, to=values["email"], name=values["name"], amount=values["amount"], notes=values["notes"])

    def focused(self) -> dict[str, Any] | None:
        there = self._there()
        return next((thing for thing in there["things"] if thing["n"] == there.get("focused")), None)

    def write(self, thing: dict[str, Any], text: str, how: str | None) -> None:
        if thing["is_secret"]:
            raise Trouble("secret", "Passwords are for the person.")
        if thing["role"] in ("slider", "stepper"):
            thing["value"] = str(int(float(text)))
        elif thing["role"] in FIELDS:
            thing["value"] = thing.get("value", "") + text if how == "append" else text
        else:
            raise Trouble("not_possible", f"Nothing can be written into this {thing['role']}.")

    def command(self, name: str) -> None:
        if name == "Save…":
            self.data["over"] = "sheet"
        elif name == "Send":
            self.send()
        elif name == "Make Upper Case" and (field := self.focused()):
            field["value"] = field["value"].upper()

    def find(self, path: list[str]) -> tuple[list[str], list[str] | None]:
        """The way as it is written in the menus, and what there is to choose from if it ends too early."""
        entries: list[Any] = [{title: items} for title, items in MENUS.items()]
        names: list[str] = []
        for wanted in path:
            titles = [next(iter(entry)) if isinstance(entry, dict) else entry for entry in entries]
            place = next((place for place, title in enumerate(titles) if same(title, wanted)), None)
            if place is None:
                raise Trouble("unclear", f"There is no {wanted}. There are: {', '.join(titles)}.")
            names.append(titles[place])
            entry = entries[place]
            if not isinstance(entry, dict):
                return names, None
            entries = entry[titles[place]]
        return names, [next(iter(entry)) if isinstance(entry, dict) else entry for entry in entries]

    def means(self, keys: str, thing: dict[str, Any] | None) -> dict[str, Any]:
        """What a key or a text without a field would do."""
        there, field = self._there(), thing or self.focused()
        names = {entry["n"]: entry["name"] for entry in there["things"]}
        for key, button in (("return", "default"), ("escape", "cancel")):
            if keys == key and button in there and not (key == "return" and field and field["role"] == "textarea"):
                return {"what": "button", "thing": there[button] + self.shift, "name": names[there[button]]}
        if keys in SHORTCUTS:
            path = ["File" if SHORTCUTS[keys] == "Save…" else "Edit", SHORTCUTS[keys]]
            return {"what": "menu", "name": path[-1], "path": path, **({"clipboard": True} if path[-1] in CLIPBOARD else {})}
        if keys in (*MOVES, "escape") or all(key in MOVES for key in keys.split()):
            return {"what": "move"}
        is_text = field is not None and field["role"] in FIELDS and (keys != "return" or field["role"] == "textarea")
        known = {"thing": field["n"] + self.shift, "name": field["name"]} if field else {}
        return {"what": "text" if is_text else "unknown", **known}


class Theatre:
    """Takes the questions and plays what the tests wrote down."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.start = 1 + sum(1 for line in self._read("asked.jsonl").splitlines() if '"start"' in line)
        known = json.loads(self._read("apps.json") or "{}")
        # After every start all numbers mean something else.
        self.apps = {
            id: App(self, id, known.get(id), 1_000 * place + 300 * (self.start - 1)) for place, id in enumerate(APPS)
        }
        self.allowed: dict[str, set[str]] = {}
        self.watched: set[str] = set()
        self.live: set[str] = set()
        self.front: str | None = None
        self.shown: list[str] = []
        self.halted: set[str] = set()
        self.touched: set[str] = set()
        self.is_locked = False
        self.secure = 0
        self.cancelled: set[int] = set()
        self.open: dict[int, tuple[str, str]] = {}
        self.turns = {id: asyncio.Lock() for id in APPS}

    def _read(self, name: str) -> str:
        try:
            return (self.folder / name).read_text()
        except OSError:
            return ""

    def _add(self, name: str, what: dict[str, Any]) -> None:
        with (self.folder / name).open("a") as file:
            file.write(json.dumps(what, ensure_ascii=False) + "\n")

    def did(self, deed: str, /, **more: Any) -> None:
        self._add("did.jsonl", {"did": deed, **more})

    def save(self) -> None:
        (self.folder / "apps.new").write_text(json.dumps({id: app.data for id, app in self.apps.items()}, ensure_ascii=False))
        (self.folder / "apps.new").replace(self.folder / "apps.json")

    def say(self, what: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(what, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    def plays(self, on: str) -> dict[str, Any]:
        """What a test wrote for this moment, once."""
        for path in sorted((self.folder / "plays").glob("*.json")):
            play = json.loads(path.read_text())
            if play["on"] == on or play["on"] == "step" and on in STEPS:
                path.unlink()
                return play
        return {}

    # Questions.

    async def take(self, line: bytes) -> None:
        try:
            question = json.loads(line)
            number, do = question["id"], question["do"]
        except (ValueError, KeyError):
            return self.say({"error": "This line is no question."})
        self._add("asked.jsonl", question)
        if do == "cancel":
            if number in self.open:
                self.cancelled.add(number)
            return
        self.open[number] = (question.get("session", ""), question.get("app", ""))
        try:
            answer = await self.answer(question, do)
        except Trouble as trouble:
            answer = {"error": {"why": trouble.why, "text": str(trouble)}}
        except Exception as exc:  # A mistake in this file or in a question. Tests should see it.
            answer = {"error": {"why": "unclear", "text": f"The stand-in broke: {exc!r}"}}
        else:
            if answer is None:  # A test wants to know what happens when nothing comes.
                return
            answer = {"ok": answer}
        del self.open[number]
        self.cancelled.discard(number)
        self.say({"id": number, **answer})

    async def answer(self, question: dict[str, Any], do: str) -> dict[str, Any] | None:
        session, app = question.get("session", ""), str(question.get("app", ""))
        match do:
            case "permissions":
                play = self.plays(do)
                return {"accessibility": play.get("accessibility", True), "screen": play.get("screen", True), "is_own": True, "system": "27.2.0"}
            case "apps":
                play = self.plays(do)
                self.front, self.shown = play.get("front", self.front), play.get("shown", self.shown)
                search = str(question.get("search", "")).casefold()
                return {
                    "apps": [
                        {"id": id, "name": known.name, "is_running": known.data["is_running"], "is_front": id == self.front,
                         "is_on_screen": id in self.shown}
                        for id, known in self.apps.items()
                        if (search and (search in known.name.casefold() or search in id)) or not search and known.data["is_running"]
                    ]
                }
            case "allow":
                if app.casefold() in NEVER:
                    raise Trouble("never", "This app is never offered.")
                self.allowed.setdefault(session, set()).add(app.casefold())
            case "forbid":
                self.allowed[session] = self.allowed.get(session, set()) - {app.casefold()} if app else set()
                self.cancelled |= {number for number, asked in self.open.items() if asked[0] == session and app in ("", asked[1])} - {
                    question["id"]
                }
            case "watch":
                if question.get("on", True):
                    assert question["words"]["badge"] and question["words"]["stop"]
                    if question.get("idle") and question.get("live"):
                        self.watched.discard(session)
                    else:
                        self.watched.add(session)
                    if question.get("live"):
                        self.live.add(session)
                    else:
                        self.live.discard(session)
                else:
                    self.watched.discard(session)
                    self.live.discard(session)
            case "go_on":
                self.halted.discard(session)
                self.touched.discard(session)
            case "stop":
                self.stop([session] if session else list(self.watched), "helper")
            case _ if do in ("look", "picture", "wait_for", *STEPS):
                return await self.in_app(question, do, session, app)
            case _:
                raise Trouble("unclear", f"There is no question {do}.")
        return {"done": True}

    def stop(self, sessions: list[str], by: str) -> None:
        self.halted |= set(sessions)
        self.say({"event": "stopped", "by": by, "sessions": sessions})

    def check(self, session: str) -> None:
        if session in self.halted:
            raise Trouble("stopped", "The work was stopped.")
        if session in self.touched:
            if session in self.live:
                self.touched.remove(session)
            raise Trouble("person", "The person works in this window.")
        if self.is_locked:
            raise Trouble("locked", "The screen is locked.")

    async def in_app(self, question: dict[str, Any], do: str, session: str, id: str) -> dict[str, Any] | None:
        if id.casefold() in NEVER:
            raise Trouble("never", "This app is never offered.")
        if id.casefold() not in self.allowed.get(session, ()):
            raise Trouble("not_allowed", "Nobody allowed this app yet.")
        app = self.apps[id]
        async with self.turns[id]:
            is_said = question.get("how") == "say"
            play = {} if is_said else self.plays(do)
            for name, value in play.get("change", {}).items():
                app.named(name)["value"] = value
            for name, new in play.get("rename", {}).items():
                app.named(name)["name"] = new
            if "site" in play:
                app.set_site(play["site"])
            if play.get("person"):
                self.touched.add(session)
                self.say({"event": "person", "session": session, "app": id, "window": 1})
            if play.get("lock"):
                self.lock(True)
            if "stop" in play:
                self.stop(play["stop"], "person")
            if "secure" in play:
                self.secure = play["secure"]
            if error := play.get("error"):
                raise Trouble(error, play.get("text", "Something was in the way."))
            if play.get("end") == "before":
                os._exit(1)
            if play.get("silent"):
                return None
            if do in STEPS and not is_said and session not in self.watched:
                raise Trouble("unclear", "Say watch first.")
            if not app.data["is_running"] and do != "open":
                raise Trouble("no_app", "This app does not run.")
            self.check(session)
            answer = await self.do(question, do, app, session, play, is_said)
            self.save()
            if play.get("end") == "after":
                os._exit(1)
            return answer

    async def do(
        self, question: dict[str, Any], do: str, app: App, session: str, play: dict[str, Any], is_said: bool
    ) -> dict[str, Any]:
        look = app.look()
        if (window := question.get("window")) not in (None, look["window"], *(other["window"] for other in look["others"])):
            raise Trouble("no_window", f"There is no window {window}.")
        if do == "look":
            return self.read(question, app, look)
        if do == "picture":
            scale = min(2.0, question.get("most", 1_280) / max(look["size"]))
            hidden = sum(1 for thing in look["things"] if thing["is_secret"])
            return {"picture": JPEG, "size": [int(side * scale) for side in look["size"]], "scale": scale, "hidden": hidden, "mark": look["mark"]}
        if do == "wait_for":
            return await self.wait(question, app, session)
        if do == "open":
            app.data["is_running"] = True
            if file := question.get("file"):
                app.data["title"], app.data["file"] = Path(file).name, file
            return {"app": {"id": app.id, "name": app.name, "pid": 1, "is_running": True, "is_front": False}, "notes": []}

        expect = question.get("expect", {})
        if expect.get("mark", look["mark"]) != look["mark"]:
            raise Trouble("changed", "The window is not what it was any more.")
        thing = app.thing(question["thing"]) if "thing" in question else None
        if thing and any(expect.get(key) is not None and expect[key] != thing.get(key) for key in ("role", "name", "site")):
            raise Trouble("changed", "This is something else now.")
        means = self.means(question, do, app, thing)
        if is_said:
            return {"how": "nothing", "changed": False, "state": look, "notes": [], **means}
        if "choices" in means:
            return {"how": "nothing", "changed": False, "state": look, "notes": [], **means}
        if means.get("means", {}).get("clipboard") and not question.get("clipboard"):
            raise Trouble("not_allowed", "The clipboard belongs to the person.")
        if self.secure:
            self.secure -= 1
            raise Trouble("secure_input", "Somebody types a password.")
        ends = time.monotonic() + play.get("slow", 0)
        while time.monotonic() < ends:
            await asyncio.sleep(MOMENT)
            if question["id"] in self.cancelled:
                raise Trouble("stopped", "Nobody waits for this any more.")
            self.check(session)

        how = self.deed(question, do, app, thing, means.get("means", {}))
        if cut := play.get("cut"):
            if cut == "person":
                self.touched.add(session)
            elif cut == "locked":
                self.lock(True)
            elif cut == "stopped":
                self.stop([session], "person")
            return {"how": how, "changed": False, "notes": [], "cut": cut}
        after = app.look()
        answer = {"how": how, "changed": after != look, "state": after, "notes": play.get("notes", []), **means}
        if play.get("no_window"):
            del answer["state"]
        return answer

    def means(self, question: dict[str, Any], do: str, app: App, thing: dict[str, Any] | None) -> dict[str, Any]:
        if do == "keys":
            keys = question["keys"].casefold()
            if len(keys.split()) > 1 and not all(key in MOVES for key in keys.split()):
                raise Trouble("unclear", "Only keys that move can come together.")
            return {"means": app.means(keys, thing)}
        if do == "write" and thing is None:
            if re.search(r"[\n\t]", question["text"]) and app.data["over"]:
                raise Trouble("unclear", "A new line would press a button here.")
            return {"means": app.means("a", None)}
        if do == "choose" and "path" in question:
            names, choices = app.find(question["path"])
            if choices is not None:
                return {"choices": [{"title": title, "states": []} for title in choices]}
            return {"means": {"what": "menu", "name": names[-1], "path": names, **({"clipboard": True} if names[-1] in CLIPBOARD else {})}}
        if do == "choose":
            assert thing is not None
            options = OPTIONS.get(thing["role"], OPTIONS.get(thing["name"]))
            if options is None:
                raise Trouble("not_possible", "There is no menu.")
            if "option" not in question:
                return {"choices": [{"title": title, "states": ["on"] if title == thing.get("value") else []} for title in options]}
            option = next((title for title in options if same(title, question["option"])), None)
            if option is None:
                raise Trouble("unclear", f"There is no {question['option']}. There are: {', '.join(options)}.")
            return {"means": {"what": "menu", "name": option, **({"clipboard": True} if option in CLIPBOARD else {})}}
        return {}

    def deed(self, question: dict[str, Any], do: str, app: App, thing: dict[str, Any] | None, means: dict[str, Any]) -> str:
        if do == "press":
            if thing is not None:
                app.press(thing)
            else:
                app.drawn(f"Seat at {question['at'][0]:.0f}, {question['at'][1]:.0f}")
        elif do == "write":
            field = thing or app.focused()
            if field is None:
                raise Trouble("not_possible", "No text can be typed here.")
            app.write(field, question["text"], question.get("how"))
        elif do == "choose" and "path" in question:
            app.command(means["name"])
        elif do == "choose":
            assert thing is not None
            if thing["role"] == "row":
                thing["states"] = [means["name"]]
            else:
                thing["value"] = means["name"]
        elif do == "keys":
            if means["what"] == "button":
                app.press(app.thing(means["thing"]))
            elif means["what"] == "menu":
                app.command(means["name"])
            elif means["what"] == "text" and question["keys"] == "return":
                app.thing(means["thing"])["value"] += "\n"
        elif do == "scroll" and isinstance(to := question["to"], int):
            # A row that was found with search comes into sight.
            if row := app.found.pop(to - app.shift, None):
                app.data["pages"][app.data["page"]]["things"].append({**row, "frame": [20, 300, 470, 24]})
        elif do == "scroll":
            app.data["scroll"] = {"up": 0, "top": 0}.get(str(question["to"]), 100)
        elif do == "drag":
            app.drawn("Something was dropped")
        return {"press": "action", "write": "value", "choose": "menu", "scroll": "wheel", "drag": "drag", "keys": "keys"}[do]

    def read(self, question: dict[str, Any], app: App, look: dict[str, Any]) -> dict[str, Any]:
        if "thing" in question:
            thing = app.thing(question["thing"])
            if thing["is_secret"]:
                raise Trouble("secret", "Passwords are for the person.")
            text = thing.get("value") or thing["name"]
            return {"text": text, "length": len(text)}
        if search := str(question.get("search", "")).casefold():
            found = [thing for thing in look["things"] if search in f"{thing['name']} {thing.get('value', '')}".casefold()]
            # Rows further down in the table, which nobody sees now.
            hidden = [f"R-{number} | Fenwick | {number}.00" for number in range(1_100, 1_500) if search in f"r-{number}"]
            for place, name in enumerate(hidden[:20] if app.data["page"] == "table" else []):
                row = {"n": 120 + place, "role": "row", "name": name, "states": [], "frame": [0, 0, 0, 0], "is_web": False, "is_secret": False}
                app.found[row["n"]] = row
                found.append({**row, "n": row["n"] + app.shift})
            return {"things": found, "is_complete": len(hidden) <= 20}
        return look

    async def wait(self, question: dict[str, Any], app: App, session: str) -> dict[str, Any]:
        for _ in range(max(1, int(question["seconds"] / 0.05))):
            look = app.look()
            numbers = [thing["n"] for thing in look["things"]]
            words = " ".join(f"{thing['name']} {thing.get('value', '')}" for thing in look["things"]).casefold()
            is_there = question["thing"] in numbers if "thing" in question else question["text"].casefold() in words
            if is_there != question.get("gone", False):
                return {"how": "nothing", "changed": False, "state": look, "notes": []}
            await asyncio.sleep(0.05)
            if question["id"] in self.cancelled:
                raise Trouble("stopped", "Nobody waits for this any more.")
            self.check(session)
        return {"how": "nothing", "changed": False, "state": app.look(), "notes": ["time_over"]}

    # By themselves.

    def lock(self, is_locked: bool) -> None:
        self.is_locked = is_locked
        self.say({"event": "locked" if is_locked else "unlocked"})

    async def play_on(self) -> None:
        """What a test wants to happen at once: `lock`, `stop` with sessions, `person` with a session, `end`."""
        while True:
            if play := self.plays("now"):
                if "lock" in play:
                    self.lock(play["lock"])
                if "stop" in play:
                    self.stop(play["stop"], "person")
                if "person" in play:
                    self.touched.add(play["person"])
                if "say" in play:
                    sys.stdout.write(play["say"] + "\n")
                    sys.stdout.flush()
                if "end" in play:
                    os._exit(1)
            await asyncio.sleep(MOMENT)


async def questions() -> asyncio.StreamReader:
    reader, loop = asyncio.StreamReader(limit=1 << 24), asyncio.get_running_loop()
    if sys.platform != "win32":
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
        return reader

    # Windows cannot wait for the pipe that a program is started with, so a thread reads it.
    def read() -> None:
        while line := sys.stdin.buffer.readline():
            loop.call_soon_threadsafe(reader.feed_data, line)
        loop.call_soon_threadsafe(reader.feed_eof)

    threading.Thread(target=read, daemon=True).start()
    return reader


async def serve(folder: Path) -> None:
    """Plays for a question: `error` with its word and `text`, `person`, `lock`, `stop` with sessions, `secure` with how
    often, `change` with new values, `site` with a new site or `None`, `slow` with seconds, `cut` with who came between,
    `end` before or after the deed, `silent`, `notes`, `no_window`."""
    theatre = Theatre(folder)
    theatre._add("asked.jsonl", {"do": "start"})
    theatre.save()
    reader = await questions()
    playing = asyncio.create_task(theatre.play_on())
    work: set[asyncio.Task[None]] = set()
    while line := await reader.readline():
        task = asyncio.create_task(theatre.take(line))
        work.add(task)
        task.add_done_callback(work.discard)
    playing.cancel()


if __name__ == "__main__":
    asyncio.run(serve(Path(sys.argv[1])))
