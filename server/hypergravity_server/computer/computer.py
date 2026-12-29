"""Holds the work in other apps together: one desk for each session, the hands they share, and what the screens are told."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ..stakes import Effects, Outside, Own, Step, judge, note
from ..stakes.files import Files
from . import words
from .allowed import Allowed, Until
from .desk import Desk
from .hands import Hands, HandsProblem
from .learned import Learned
from .record import clean
from .tools import LIVE, PROMPT, TAKES_OVER, WAY_IN, definitions

logger = logging.getLogger(__name__)

# The hands have permissions of their own, so they end when nobody needed them for so long.
_REST_AFTER = 600.0
_CLEAN_EVERY = 6 * 3600.0
# The hands say when the Mac is unlocked. If they can't, it is tried again after so long.
_LOOK_FOR_UNLOCK_AFTER = 15.0


async def _nobody(*_: Any) -> None:
    """Nobody listens yet."""


class Computer:
    def __init__(self, folder: Path, hands: Hands | None = None) -> None:
        self.folder = folder
        self.hands = hands or Hands()
        self.hands.on_event = self._hear
        self.allowed = Allowed(folder / "allowed.json")
        self.learned = Learned(folder / "learned.json")
        # How the screens of a session hear something, and how its work is ended.
        self.scrub: Callable[[str, Any], Any] = lambda session, value: value
        self.broadcast: Callable[[str, dict[str, Any]], Awaitable[None]] = _nobody
        self.stop_session: Callable[[str], Awaitable[None]] = _nobody
        self.end_live: Callable[[str], Awaitable[None]] = _nobody
        self.stops = 0
        self._desks: dict[str, Desk] = {}
        self._owners: dict[str, Desk] = {}
        # Sessions that took over the Mac, with the app that the person had in front.
        self.in_front: dict[str, str] = {}
        self.live: set[str] = set()
        # Per-session Slingshot strictness override (False = proactive, True = strict, absent = legacy default).
        self.live_strict: dict[str, bool] = {}
        self._own: dict[str, Own] = {}
        self.began = asyncio.Event()
        self._is_unlocked = asyncio.Event()
        self._is_unlocked.set()
        self._can_photograph = True
        self._permissions_lock = asyncio.Lock()
        self._work: set[asyncio.Task[Any]] = set()
        self._resting: asyncio.TimerHandle | None = None

    def start(self) -> None:
        self._in_background(self._keep_clean())

    async def close(self) -> None:
        self.live.clear()
        self.live_strict.clear()
        self.in_front.clear()
        await asyncio.gather(*(desk.close() for desk in self._desks.values()), return_exceptions=True)
        if self._resting is not None:
            self._resting.cancel()
        for task in list(self._work):
            task.cancel()
        await asyncio.gather(*self._work, return_exceptions=True)
        await self.hands.close()

    # ------------------------------------------------------------ for whoever runs a model

    def is_on(self, session: str) -> bool:
        return self.hands.is_there and self.allowed.is_on(session)

    def is_used(self, session: str) -> bool:
        """Whether it has worked in an app, or a person has switched it on for this session alone."""
        return self.is_on(session) and (self.is_in_front(session) or self.allowed.chosen(session) is True or self.desk(session).record.count > 0)

    def definitions(self, session: str, *, can_see: bool) -> list[dict[str, Any]]:
        """The tools for a session. One that may not use apps does not even see them, and one that has used none yet
        only sees the way in: all of them are a long text for a model on this Mac."""
        if not self.is_on(session):
            return []
        return definitions(can_see=can_see) if self.is_used(session) else list(WAY_IN)

    def prompt(self, session: str) -> str:
        """What a model has to know about them, for the end of its instructions."""
        if session in self.live and self.is_on(session):
            return LIVE
        front = f"\n\n{self.instructions(session)}" if self.is_in_front(session) else ""
        return f"\n\n{PROMPT}{front}" if self.is_used(session) or front else ""

    def instructions(self, session: str) -> str:
        return LIVE if session in self.live else TAKES_OVER

    def is_in_front(self, session: str) -> bool:
        return session in self.in_front and self.is_on(session)

    def is_relaxed(self, session: str | None) -> bool:
        """True when a live Slingshot session has Strict permissions turned off."""
        return bool(session and session in self.live and self.live_strict.get(session) is False)

    async def set_strict(self, session: str, strict: bool) -> None:
        """Discard proactive grants before acknowledging the stricter mode."""
        if session not in self.live:
            return
        revoke = strict and self.is_relaxed(session)
        self.live_strict[session] = strict
        if revoke:
            try:
                await self.hands.forbid(session)
            except (HandsProblem, asyncio.CancelledError):
                self.take_over(session, None)
                raise
        self.changed(session)

    def take_over(
        self, session: str, app: str | None, *, live: bool = False, idle: bool = True, strict: bool | None = None,
    ) -> None:
        """A shortcut points once. In a live conversation the hands report the app afresh with each message."""
        if app is not None and live:
            if strict is not None:
                self.live_strict[session] = strict
            if self.is_on(session) and session not in self.live:
                self.live.add(session)
                self.in_front[session] = ""
                self._rest_later()
                self.desk(session).start_live(idle=idle)
                self.changed(session)
            elif strict is not None and session in self.live:
                self.changed(session)
            return
        if session in self.live:
            self.live.remove(session)
            self.live_strict.pop(session, None)
            self._in_background(self.end_live(session))
            self.in_front.pop(session)
            self.desk(session).end_run(stop_live=True)
        elif app is None and session in self.in_front:
            self.end_run(session)
        if app is not None:
            self.in_front[session] = app

    async def stop_all(self) -> None:
        self.stops += 1
        sessions = self.live | {row["session"] for row in self.active()}
        for session in list(self.live):
            self.take_over(session, None)
        await asyncio.gather(*(self.stop_session(session) for session in sessions))

    def desk(self, session: str) -> Desk:
        if (desk := self._desks.get(session)) is None:
            desk = self._desks[session] = Desk(session, self)
        return desk

    def window_marks(self, session: str) -> tuple[tuple[int, str], ...]:
        return desk.window_marks() if (desk := self._desks.get(session)) else ()

    def read_in_apps(self, session: str) -> list[Outside]:
        desk = self._desks.get(session)
        if desk is None and (self.folder / session / "steps.jsonl").is_file():
            desk = self.desk(session)
        return desk.outside if desk else []

    def judge(
        self,
        session: str,
        name: str,
        arguments: dict[str, Any],
        folder: str | Path,
        project: str | Path | None = None,
        *, sources: list[str] | None = None,
    ) -> tuple[bool, Callable[[], None] | None]:
        """Whether a tool of the helper needs a yes once this session has read from outside, and how to note what it made."""
        outside = self.read_in_apps(session) or [Outside(source, "") for source in sources or ()]
        if not outside:
            return False, None
        place = Path(folder).expanduser()
        root = Path(project).expanduser() if project is not None else place
        own = self._own.setdefault(session, {})
        try:
            verdict = judge(Step(name=name, arguments=arguments, folder=place, project=root, own=own), outside)
            if not verdict.needs_yes and name == "write_file" and not verdict.effects.made and (target := arguments.get("path")):
                files = Files(root, Effects(), own)
                if files.is_lost(files.at(str(target), Path(os.path.realpath(place)))):
                    return True, None
        except Exception:
            logger.warning("The judge could not say what is at stake")
            return True, None
        # Do not claim moved unkept files or pre-wait predictions into own.
        if verdict.needs_yes or any(fact.kind == "moves" and not fact.is_kept for fact in verdict.effects.why):
            return verdict.needs_yes, None
        return False, lambda: note(verdict.effects, own)

    def picture_of(self, session: str, call: str) -> Path | None:
        """The picture that a model asked for with this call, if it is still there."""
        if not self.is_on(session):
            return None
        desk = self.desk(session)
        name = desk.asked_pictures.get(call)
        return desk.record.file(name) if name else None

    def end_run(self, session: str, *, completed: bool = False) -> None:
        """The work on a message is over, however it ended."""
        app = self.in_front.pop(session, None)
        if session in self.live:
            self.in_front[session] = ""
        if (desk := self._desks.get(session)) is not None:
            desk.end_run(app if completed else None)

    async def forget(self, session: str) -> None:
        """The session was deleted, and everything it did in apps goes with it."""
        self.in_front.pop(session, None)
        self.live_strict.pop(session, None)
        if session in self.live:
            self.live.remove(session)
            await self.end_live(session)
        if (desk := self._desks.get(session)) is not None:
            await desk.close()
            self._desks.pop(session, None)
            self._rest_later()
        self._own.pop(session, None)
        self.allowed.forget(session)
        await asyncio.to_thread(shutil.rmtree, self.folder / session, ignore_errors=True)

    # ------------------------------------------------------------ what the person says

    def switch(self, session: str, is_on: bool) -> None:
        """Whether a session may use apps at all. Off, it ends what it does there."""
        self.allowed.switch(session, is_on)
        if not is_on:
            self.take_over(session, None)
        if (desk := self._desks.get(session)) is not None:
            desk.switch(is_on)
        self.changed(session)

    def switch_here(self, is_on: bool) -> None:
        """The same for this whole Mac. Off ends all work in apps at once."""
        before = {session: self.allowed.is_on(session) for session in self._desks}
        self.allowed.switch_here(is_on)
        if not is_on:
            self.stops += 1
            for session in list(self.live):
                self.take_over(session, None)
            self.live_strict.clear()
            self.in_front.clear()
        for session, desk in self._desks.items():
            if (now := self.allowed.is_on(session)) != before[session]:
                desk.switch(now)
                self.changed(session)

    def ask(self, asks: str) -> None:
        """How much agents ask before they do something in an app, on this whole Mac."""
        self.allowed.ask(asks)

    def keep_out(self, *sessions: str) -> None:
        """Sessions that the app itself made: rules, night work, races, parts of a plan and helping agents."""
        self.allowed.keep_out(sessions)

    def allow(self, session: str, project: str, app: dict[str, Any], until: Until) -> None:
        self.allowed.allow(session, project, app["id"], app["name"], until)
        self.desk(session).regain(app["id"])
        self.changed(session)

    async def forbid(self, session: str, project: str, what: str, until: Until | None = None) -> None:
        """The person takes a yes back. Every session that works with it ends that at once."""
        had = [desk for desk in self._desks.values() if desk.is_working and desk.has_yes(what)]
        self.allowed.forbid(session, project, what, until)
        lost = {desk for desk in had if not desk.has_yes(what)}
        if (front := self.in_front.get(session)) and front.casefold() == what.casefold() and until in (None, "run"):
            self.in_front[session] = ""
            lost.add(self.desk(session))
        if until is None and (desk := self._desks.get(session)) is not None and desk.waits_for == "yes":
            lost.add(desk)
        await asyncio.gather(*(desk.lose(what) for desk in lost))
        for sid in {item.session for item in lost} | ({session} if session else set()):
            self.changed(sid)

    def active(self) -> list[dict[str, str]]:
        return [{"session": sid, "name": desk.active_name, "now": desk.now}
                for sid, desk in self._desks.items() if desk.is_working]

    # ------------------------------------------------------------ the hands

    async def apps(self, search: str | None = None, *, relaxed: bool = False) -> list[dict[str, Any]]:
        """The apps that can be used: those that run, and with a part of a name also others on this Mac."""
        return list((await self._ask("apps", search=search, relaxed=True if relaxed else None))["apps"])

    async def apps_for(self, session: str, search: str | None = None) -> list[dict[str, Any]]:
        """Session-aware app lookup that passes relaxed=True only for proactive Slingshot sessions."""
        if self.is_relaxed(session):
            return await self.apps(search, relaxed=True)
        return await self.apps() if search is None else await self.apps(search)

    async def mac_check(self) -> dict[str, Any]:
        return await self._ask("mac_check", limit=3)

    async def permissions(self, ask: str | None = None, *, need: str | None = None) -> dict[str, bool]:
        """What macOS allows the hands. With `ask` it brings up its own question for the person."""
        async with self._permissions_lock:
            if (
                not self._can_photograph
                and ask != "accessibility"
                and need != "accessibility"
                and not self._owners
                and not self.live
            ):
                # macOS tells a program only when it starts that it may take pictures now.
                await self.hands.rest_if_idle()
            answer = await self._ask("permissions", ask=ask)
            self._can_photograph = bool(answer["screen"])
            return {name: bool(answer[name]) for name in words.PERMISSIONS}

    async def _ask(self, what: str, **given: Any) -> dict[str, Any]:
        """Something that belongs to no work in an app."""
        try:
            return await self.hands.ask(what, **given)
        finally:
            self._rest_later()

    def take(self, app: str, desk: Desk) -> bool:
        """One app belongs to one session at a time, until the work on a message is over."""
        owner = self._owners.setdefault(app.casefold(), desk)
        self._rest_later()
        return owner is desk

    def free(self, desk: Desk) -> None:
        self._owners = {app: owner for app, owner in self._owners.items() if owner is not desk}
        self._rest_later()

    def _rest_later(self) -> None:
        if self._resting is not None:
            self._resting.cancel()
            self._resting = None
        if not self._owners and not self.live and self.hands.is_running:
            loop = asyncio.get_running_loop()
            self._resting = loop.call_later(_REST_AFTER, lambda: self._in_background(self._rest()))

    async def _rest(self) -> None:
        if not self._owners and not self.live:
            await self.hands.rest_if_idle()

    def _hear(self, event: dict[str, Any]) -> None:
        """What the hands say by themselves."""
        match event.get("event"):
            case "stopped":
                # The person did it with the key, on the window or in the menu bar.
                for session in event.get("sessions") or []:
                    if session in self.live:
                        self.take_over(session, None)
                    elif not (desk := self._desks.get(session)) or not desk.is_working:
                        continue
                    self._in_background(self.stop_session(session))
            case "locked":
                self._is_unlocked.clear()
            case "unlocked":
                self._is_unlocked.set()

    async def until_unlocked(self) -> None:
        """Until somebody unlocks the Mac, or for a while."""
        try:
            async with asyncio.timeout(_LOOK_FOR_UNLOCK_AFTER):
                await self._is_unlocked.wait()
        except TimeoutError:
            pass

    # ------------------------------------------------------------ the screens

    def state(self, session: str) -> dict[str, Any]:
        """What the screens show beside a session."""
        desk = self.desk(session)
        return {
            "is_there": self.hands.is_there,
            "is_on": self.allowed.is_on(session),
            "live": session in self.live,
            **({"strict": self.live_strict[session]} if session in self.live_strict else {}),
            "is_working": desk.is_working,
            "app": desk.app.as_data() if desk.app else None,
            "now": desk.now,
            "waits_for": desk.waits_for,
            "work_list": desk.work_list.as_data() if desk.work_list.items else None,
        }

    def tell(self, session: str, event: dict[str, Any]) -> None:
        self._in_background(self.broadcast(session, self.scrub(session, event)))

    def changed(self, session: str) -> None:
        self.tell(session, {"type": "computer_changed", "computer": self.state(session)})

    def add_step(self, desk: Desk, step: dict[str, Any]) -> None:
        self.tell(desk.session, {"type": "computer_step", "step": in_short(step)})

    # ------------------------------------------------------------ in the background

    async def _keep_clean(self) -> None:
        while True:
            await asyncio.to_thread(clean, self.folder)
            await asyncio.sleep(_CLEAN_EVERY)

    def _in_background(self, work: Awaitable[Any]) -> None:
        async def run() -> None:
            try:
                await work
            except HandsProblem as problem:
                logger.warning("The hands could not do something at the side: %s", problem.why)

        task = asyncio.create_task(run())
        self._work.add(task)
        task.add_done_callback(self._work.discard)


def in_short(step: dict[str, Any]) -> dict[str, Any]:
    """A step as the screens get it: one line in words, and the names of its pictures."""
    thing, means, given = step.get("thing") or {}, step.get("means") or {}, step["given"]
    opened = Path(given.get("file") or given.get("app") or "").name if step["do"] == "open" else ""
    name = str(thing.get("name") or means.get("name") or opened)
    path = given.get("path")
    line = words.did(step["do"], given, name if path is None else "", " > ".join(path) if path else str(given.get("option") or ""))
    if "maybe_done" in step["notes"]:
        line = words.maybe(line)
    elif step["status"] in ("BLOCKED", "ERROR"):
        line = words.did_not(line)
    files = step["files"]
    return {
        "n": step["n"],
        "at": step["at"],
        "call": step["call"],
        "app": step["app"],
        "do": step["do"],
        "line": line,
        "status": step["status"],
        "why": step["why"],
        "stakes": step["stakes"],
        "answer": (step["asked"] or {}).get("answer"),
        "pictures": {when: file for when in ("before", "after", "asked") if (file := files.get(f"picture_{when}"))},
    }
