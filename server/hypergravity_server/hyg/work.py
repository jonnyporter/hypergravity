"""What comes after the work of an agent: its checks, clashes, the way into main, the whole
project, and what runs there.

States, lines and steps are those of the apps. The helper makes them, and they are shown as they are."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import words
from .commands import DONE, FAILED, Desk, follow, place_of
from .follow import proof_of
from .mac import HygProblem
from .screen import Screen
from .words import one_line, plain, short_path, span, when

_FEW = 5
_MOST_LINES = 12


def _json(desk: Desk, found: Any) -> None:
    desk.screen.tell(json.dumps(found, ensure_ascii=False))


def _name_it(desk: Desk, session: dict[str, Any]) -> None:
    """Which session this is about, before anything happens."""
    if not desk.args.json:
        desk.screen.say(desk.screen.dim(f"{one_line(session['title'], 60)}, {place_of(session)}"))


@contextlib.asynccontextmanager
async def _waiting(screen: Screen, line: str) -> AsyncIterator[None]:
    """With a line that turns."""

    async def drawing() -> None:
        while True:
            await asyncio.sleep(0.25)
            screen.draw()

    screen.status(plain(line))
    ticks = asyncio.create_task(drawing())
    try:
        yield
    finally:
        ticks.cancel()
        screen.status(None)


async def _until(
    desk: Desk, session: dict[str, Any], start: Callable[[], Awaitable[Any]], goes_on: Callable[[dict[str, Any]], bool], ends: str
) -> dict[str, Any]:
    """Starts something and shows how far it is until it is over. Ctrl-C ends it, through `ends`."""
    path = f"/api/sessions/{session['id']}"

    async def look() -> dict[str, Any]:
        return (await desk.mac.get(path))["session"]["work"]

    async with desk.mac.live(session["id"]) as live:
        await start()
        work = await look()
        async with _waiting(desk.screen, work["line"]):
            try:
                while goes_on(work):
                    desk.screen.status(plain(work["line"]))
                    event = json.loads(await live.recv())
                    if event["type"] == "work_updated":
                        # One that was on its way when this began can be older than the start.
                        work = event["work"] if goes_on(event["work"]) else await look()
            except asyncio.CancelledError:
                with contextlib.suppress(HygProblem):
                    await desk.mac.call("DELETE", f"{path}/{ends}")
                raise
    return work


def _outcome(desk: Desk, work: dict[str, Any]) -> int:
    """One line that says how it stands now. The number is 0 unless it needs somebody."""
    if desk.args.json:
        _json(desk, work)
    else:
        desk.screen.tell(proof_of(desk.screen, work))
    return FAILED if work["state"] == "needs_you" else DONE


# ----------------------------------------------------------------------- checks


async def check(desk: Desk) -> int:
    args, session = desk.args, await desk.session()
    path = f"/api/sessions/{session['id']}/checks"
    found = await desk.mac.get(path, limit=60)
    _name_it(desk, session)
    if args.choose or args.add or not (args.list or args.only or any(check["is_chosen"] for check in found["checks"])):
        # What runs by itself from now on is decided by a person. An agent that calls `hyg` has no keys.
        if desk.keyboard is None:
            raise HygProblem(words.CHOOSE_IN_A_TERMINAL)
        await desk.mac.post(path, {"trust": await _choose(desk, found["checks"])}, limit=60)
        found = await desk.mac.get(path, limit=60)
    if args.list:
        return _show_checks(desk, found, found["checks"])
    body = {}
    if args.only:
        named = args.only[0].lower()
        fits = [check for check in found["checks"] if named in (check["id"].lower(), check["name"].lower(), check["command"].lower())]
        fits = fits or [check for check in found["checks"] if named in f"{check['name']} {check['command']}".lower()]
        if len(fits) != 1:
            raise HygProblem(words.names_no_check(args.only[0]) if not fits else words.names_many_checks(args.only[0]))
        body = {"check": fits[0]["id"]}

    def counts(check: dict[str, Any]) -> bool:
        return check["id"] == body["check"] if body else check["is_chosen"]

    def has_passed(check: dict[str, Any]) -> bool:
        return bool(check["result"]) and check["result"]["state"] == "passed" and not check["result"]["is_old"]

    is_known = not args.again and not body and all(has_passed(check) for check in found["checks"] if counts(check))
    if not is_known:
        async def has_begun() -> bool:
            now = (await desk.mac.get(path, limit=60))["checks"]
            return any(check["result"] and check["result"]["state"] in ("running", "waiting") for check in now)

        async def start() -> None:
            if await has_begun():
                return
            try:
                await desk.mac.post(path, body, limit=60)
            except HygProblem as problem:
                # After a run or a choice they begin by themselves, perhaps in this very moment.
                if body or str(problem) != words.CHECKS_ARE_RUNNING:
                    raise

        def runs(work: dict[str, Any]) -> bool:
            return (work["checks"] or {}).get("state") in ("running", "waiting", "looking")

        await _until(desk, session, start, runs, "checks")
        found = await desk.mac.get(path, limit=60)
    shown = [check for check in found["checks"] if counts(check)]
    code = _show_checks(desk, found, shown)
    if is_known and not args.json:
        desk.screen.say(desk.screen.dim(words.PASSED_BEFORE))
    return code if all(has_passed(check) for check in shown) else FAILED


def _show_checks(desk: Desk, found: dict[str, Any], shown: list[dict[str, Any]]) -> int:
    if desk.args.json:
        _json(desk, {**found, "checks": shown})
        return DONE
    if not shown:
        raise HygProblem(words.NO_CHECKS_FOUND)
    for line in _check_lines(desk, shown, with_output=not desk.args.list):
        desk.screen.tell(line)
    return DONE


def _check_lines(desk: Desk, checks: list[dict[str, Any]], *, with_output: bool = False) -> list[str]:
    screen, lines = desk.screen, []
    room = max((len(_name(check)) for check in checks), default=0)
    for check in checks:
        result = check["result"]
        mark = {"passed": screen.good("●"), "failed": screen.bad("×")}.get(result["state"] if result else "", screen.dim("○"))
        said = [plain(result["line"]) if result else words.NOT_RUN_YET]
        if result and result["is_old"]:
            said.append(words.BEFORE_LAST_CHANGE)
        elif result and result["seconds"] and result["state"] in ("passed", "failed"):
            said.append(span(max(1, result["seconds"])))
        chosen = f"  {screen.accent(words.IS_CHOSEN)}" if desk.args.list and check["is_chosen"] else ""
        lines.append(f"{mark} {_name(check):<{room}}  {screen.dim(', '.join(said))}{chosen}")
        if with_output and result and result["state"] == "failed" and not result["is_old"]:
            lines += [f"    {plain(line, strict=True)}" for line in result["output"].rstrip().splitlines()[-_MOST_LINES:]]
    return lines


def _name(check: dict[str, Any]) -> str:
    return plain(f"{check['name']}, {check['folder']}" if check["folder"] else check["name"], strict=True)


async def _choose(desk: Desk, checks: list[dict[str, Any]]) -> list[Any]:
    """Those that count for the project from now on. Shows the whole command of each."""
    assert desk.keyboard is not None
    screen, chosen = desk.screen, [check["id"] for check in checks if check["is_chosen"]]
    if desk.args.add:
        command = desk.args.add[0]
        screen.say(f"  {plain(command, strict=True)}", "asked")
        if not await desk.confirm(words.RUN_THIS_BY_ITSELF):
            raise HygProblem(words.NOTHING_CHOSEN)
        return [*chosen, {"command": command}]
    lines = [screen.bold(words.WHICH_CHECKS)]
    for number, check in enumerate(checks, 1):
        command = f"  {screen.dim(plain(check['command'], strict=True))}" if check["command"] != check["name"] else ""
        mark = f"  {screen.accent(words.IS_CHOSEN)}" if check["is_chosen"] else ""
        lines.append(f"{screen.accent(str(number))} {_name(check)}{command}{mark}")
    lines.append(screen.dim(words.HOW_TO_CHOOSE if checks else words.NAME_A_CHECK))
    screen.say("\n".join(lines), "asked")
    said = await desk.keyboard.line(or_empty=True)
    if not said:
        if not chosen:
            raise HygProblem(words.NOTHING_CHOSEN)
        return chosen
    numbers = said.replace(",", " ").split()
    if not all(number.isdecimal() for number in numbers):
        return [*chosen, {"command": said}]
    if any(not 1 <= int(number) <= len(checks) for number in numbers):
        raise HygProblem(words.NOTHING_CHOSEN)
    return [checks[int(number) - 1]["id"] for number in dict.fromkeys(numbers)]


# --------------------------------------------------------------- into main and out


async def land(desk: Desk) -> int:
    session = await desk.session()
    _name_it(desk, session)

    async def start() -> None:
        if session["work"]["landing"]:
            return
        try:
            await desk.mac.post(f"/api/sessions/{session['id']}/land", {"message": desk.args.message}, limit=120)
        except HygProblem as problem:
            # The helper has looked at the files as they are now, and their state says why they cannot go in.
            if str(problem) != words.NOT_OFFERED:
                raise

    def lands(work: dict[str, Any]) -> bool:
        return work["landing"] is not None

    now = await _until(desk, session, start, lands, "land")
    _outcome(desk, now)
    return DONE if now["main"] and now["main"]["state"] == "in_main" else FAILED


async def fix(desk: Desk) -> int:
    """Gives what failed, or a clash with main, back to the agent, and stays while it works on it."""
    session = await desk.session()
    _name_it(desk, session)
    offered = [step["do"] for step in (session["work"]["next"], *session["work"]["also"]) if step]
    what = next((do.removeprefix("fix_") for do in offered if do.startswith("fix_")), None)
    if what is None:
        return _outcome(desk, session["work"]) or FAILED
    await desk.mac.post(f"/api/sessions/{session['id']}/fix", {"what": what}, limit=300)
    return await follow(desk, session, None)


async def clean_up(desk: Desk) -> int:
    session = await desk.session()
    _name_it(desk, session)
    return _outcome(desk, await desk.mac.post(f"/api/sessions/{session['id']}/clean-up", limit=120))


async def clash(desk: Desk) -> int:
    """Both sides of every place, one below the other."""
    session, screen = await desk.session(), desk.screen
    others = ((session["work"] or {}).get("clash") or {}).get("with") or []
    if not others:
        screen.tell(words.NO_CLASH_HERE)
        return DONE
    first = next((other for other in others if other["is_main"]), others[0])
    params = {} if first["is_main"] else {"with": first["id"]}
    found = await desk.mac.get(f"/api/sessions/{session['id']}/clash", params=params, limit=60)
    if desk.args.json:
        _json(desk, {**found, "with": first})
        return FAILED
    screen.say(f"{screen.good('<')} {one_line(session['title'], 60)}\n{screen.accent('>')} {one_line(first['title'], 60)}")
    for place in found["places"]:
        where = plain(place["path"], strict=True) + (f":{place['first_start']}" if place["first_start"] else "")
        screen.tell(f"\n{screen.bold(where)}")
        for lines, mark, paint in (
            (place["before"], " ", screen.dim), (place["first"], "<", screen.good), (place["second"], ">", screen.accent),
            (place["after"], " ", screen.dim),
        ):  # fmt: skip
            for line in lines:
                screen.tell(paint(f"{mark} {plain(line, strict=True)}"))
    for path in found["whole_files"]:
        screen.tell(f"\n{screen.bold(plain(path, strict=True))}  {screen.dim(words.WHOLE_FILE)}")
    return FAILED


# ------------------------------------------------------------------ the project


async def project(desk: Desk) -> int:
    """All of it. The number is 1 when something got lost on its way."""
    args, screen = desk.args, desk.screen
    if args.where:
        args.folder = " ".join(args.where)
    params = {"path": str(desk.folder)}
    began = datetime.now(UTC).isoformat()
    async with _waiting(screen, words.LOOKS_AT_PROJECT):
        # It answers after a few seconds, also when there is more to come. While agents work there
        # is always more, so what was seen since this began is good enough.
        while (picture := await desk.mac.get("/api/project", params=params, limit=60))["is_looking"]:
            if (picture["looked_at"] or "") > began:
                break
    lost = [piece for piece in picture["pieces"] if piece["stage"] == "lost"]
    if args.json:
        _json(desk, picture)
        return FAILED if lost else DONE
    screen.tell(f"{screen.bold(plain(picture['name']))}  {screen.dim(short_path(picture['path']))}")
    screen.tell(plain(picture["headline"]))
    if picture["detail"]:
        screen.tell(screen.dim(plain(picture["detail"])))
    open_ones = [piece for piece in picture["pieces"] if piece["stage"] != "landed" and not piece["lies_around"]]
    idle = [piece for piece in picture["pieces"] if piece["lies_around"]]
    landed = [piece for piece in picture["pieces"] if piece["stage"] == "landed" and not piece["lies_around"]]
    _pieces(desk, None, open_ones)
    for piece in lost[:_FEW]:
        await _lost_lines(desk, params, piece, with_title=len(lost) > 1)
    _pieces(desk, words.LIES_AROUND, idle)
    _pieces(desk, words.has_arrived(picture["target"] or "main"), landed, more=picture["more_landed"])
    if picture["programs"]:
        screen.tell(f"\n{screen.bold(words.RUNS_NOW)}")
        for line in _program_lines(desk, picture["programs"]):
            screen.tell(line)
    if chosen := [check for check in picture["checks"] if check["is_chosen"]]:
        args.list = False
        screen.tell(f"\n{screen.bold(words.CHECKS_HERE)}")
        for line in _check_lines(desk, chosen):
            screen.tell(line)
    return FAILED if lost else DONE


def _pieces(desk: Desk, heading: str | None, pieces: list[dict[str, Any]], more: int = 0) -> None:
    if not pieces:
        return
    screen = desk.screen
    marks = {"lost": screen.bad("×"), "committed": screen.good("●"), "working": screen.accent("◐"), "unclear": screen.bad("○")}
    shown = pieces if desk.args.all or heading is None else pieces[:_FEW]
    screen.tell(f"\n{screen.bold(heading)}" if heading else "")
    titles = [one_line(piece["title"], max(20, screen.width - 40)) for piece in shown]
    room = max(map(len, titles))
    for piece, title in zip(shown, titles, strict=True):
        note = plain(piece["note"]) + (f", {when(piece['landed_at'])}" if piece["landed_at"] else "")
        screen.tell(f"{marks.get(piece['stage'], screen.dim('○'))} {title:<{room}}  {screen.dim(note)}")
        if clash := piece["clash"]:
            files = ", ".join(plain(path, strict=True) for path in clash["files"][:3])
            screen.tell(f"    {screen.dim(words.same_lines_as(one_line(clash['title'], 50), files))}")
    if hidden := len(pieces) - len(shown) + more:
        command = "" if desk.args.all else "hyg project --all"
        text = words.and_more(hidden, command).replace(str(hidden), f"{hidden:,}", 1)
        screen.tell(screen.dim(text))


async def _lost_lines(desk: Desk, params: dict[str, str], piece: dict[str, Any], *, with_title: bool) -> None:
    """Which ones, and with which commit they went."""
    screen = desk.screen
    found = await desk.mac.get("/api/project/piece", params={**params, "id": piece["id"]}, limit=100)
    if with_title:
        screen.tell(f"\n{screen.bold(one_line(piece['title'], 70))}")
    for lost in found["lost"][: 100 if desk.args.all else _FEW]:
        where = plain(lost["path"], strict=True) + (f":{lost['line']}" if lost["line"] else "")
        blame = lost["lost_in"]
        why = f"  {screen.dim(words.lost_in(blame['commit'][:8], one_line(blame['title'], 50)))}" if blame else ""
        screen.tell(f"  {where}{why}")
        mark, paint = ("+", screen.good) if lost["is_back"] else ("-", screen.bad)
        for line in lost["lines"][: 100 if desk.args.all else _MOST_LINES]:
            screen.tell(f"    {paint(f'{mark} {plain(line, strict=True)}')}")


# ------------------------------------------------------------------ what runs


async def running(desk: Desk) -> int:
    args, screen = desk.args, desk.screen
    programs = (await desk.mac.get("/api/running", limit=40))["programs"]
    if args.stop is None:
        if args.json:
            _json(desk, programs)
            return DONE
        if not programs:
            screen.tell(words.NOTHING_RUNS)
        for line in _program_lines(desk, programs, with_place=True):
            screen.tell(line)
        return DONE
    number = args.stop
    found = [program for program in programs if number in program["ports"]]
    found = found or [program for program in programs if number == program["pid"]]
    if not found:
        raise HygProblem(words.no_program_with(number))
    body = {"pid": found[0]["pid"], "started_at": found[0]["started_at"], "force": args.force}
    async with _waiting(screen, words.stops_program(found[0]["name"])):
        answer = await desk.mac.post("/api/running/stop", body, limit=60)
    if args.json:
        _json(desk, answer)
    else:
        screen.tell(plain(answer["line"]))
    return DONE if answer["has_ended"] else FAILED


def _program_lines(desk: Desk, programs: list[dict[str, Any]], *, with_place: bool = False) -> list[str]:
    screen, lines = desk.screen, []
    names = [plain(program["name"], strict=True) for program in programs]
    ports = [words.on_ports(program["ports"]) if program["ports"] else "" for program in programs]
    room, wide = max(map(len, names), default=0), max(map(len, ports), default=0)
    for program, name, port in zip(programs, names, ports, strict=True):
        about = [str(program["pid"]), span(program["seconds"])]
        if with_place:
            about.insert(0, Path(program["project"]).name)
        mark = screen.bad("●") if program["note"] else screen.good("●")
        note = f"  {screen.bad(plain(program['note']))}" if program["note"] else ""
        lines.append(f"{mark} {name:<{room}}  {port:<{wide}}  {screen.dim(', '.join(about))}{note}")
        lines.append(f"    {screen.dim(one_line(program['command'], max(20, screen.width - 6)))}")
    return lines
