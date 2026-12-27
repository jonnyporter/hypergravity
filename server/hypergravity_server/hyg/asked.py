"""`hyg asked`: whether a piece of work has what the person asked for."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from . import words
from .commands import DONE, FAILED, Desk, follow, place_of
from .mac import HygProblem
from .words import one_line, plain

_WAIT_SECONDS = 270.0
_POLL_SECONDS = 1.0


def _clean(text: Any) -> str:
    return plain(str(text or ""), strict=True)


def finish_words(check: dict[str, Any]) -> str:
    """The one message with exactly the open points. The person sees it before it goes."""
    lines = [words.ASKED_FINISH_INTRO()]
    for point in check.get("points") or ():
        if point.get("id") in (check.get("open") or ()):
            note = _clean(point.get("note"))
            lines.append(f"- “{_clean(point.get('quote'))}”" + (f" ({note})" if note else ""))
    return "\n".join(lines)


def headline(check: dict[str, Any]) -> str:
    found = check.get("verdict") or {}
    total, missing = found.get("total", 0), found.get("missing", 0)
    match found.get("kind"):
        case "all_there":
            return words.ASKED_ALL_THERE()
        case "settled":
            return words.ASKED_SETTLED()
        case "missing":
            return words.asked_missing(missing, total)
        case "unclear":
            return words.ASKED_UNCLEAR()
        case _:
            return words.ASKED_NO_POINTS()


def _place(point: dict[str, Any]) -> str:
    if point.get("path"):
        line = point.get("line")
        return _clean(point["path"]) + (f":{line}" if line else "")
    place = _clean(point.get("place"))
    return words.ASKED_IN_THE_ANSWER() if place == "reply" else place


def _show(desk: Desk, check: dict[str, Any]) -> None:
    screen = desk.screen
    screen.tell(headline(check))
    if check.get("is_stale"):
        screen.tell(screen.dim(words.ASKED_STALE()))
    for number, point in enumerate(check.get("points") or (), 1):
        answer = "aside" if point.get("set_aside") else point.get("answer")
        screen.tell(f"  {number}  {words.asked_mark(answer)}  “{_clean(point.get('quote'))}”")
        details = [part for part in (_clean(point.get("note")), _place(point)) if part]
        if details:
            screen.tell(f"       {screen.dim('  '.join(details))}")
    if check.get("extra"):
        screen.tell(words.ASKED_EXTRA())
        for item in check["extra"]:
            text = _clean(item.get("text"))
            screen.tell(f"  {_clean(item.get('path'))}" + (f"  {screen.dim(text)}" if text else ""))


async def _run(desk: Desk, path: str) -> dict[str, Any]:
    found = await desk.mac.post(path, {}, limit=120)
    check = found.get("asked") or {}
    if check.get("state") == "running":
        desk.screen.status(words.asked_reading(_clean(check.get("agent_name"))))
    try:
        async with asyncio.timeout(_WAIT_SECONDS):
            while (found.get("asked") or {}).get("state") == "running":
                await asyncio.sleep(_POLL_SECONDS)
                found = await desk.mac.get(path, limit=60)
    except TimeoutError as exc:
        raise HygProblem(words.ASKED_SLOW()) from exc
    except asyncio.CancelledError:
        await desk.mac.delete(path)
        raise
    return found


async def asked(desk: Desk) -> int:
    args = desk.args
    session = await desk.session()
    path = f"/api/sessions/{session['id']}/asked"
    if not args.json:
        desk.screen.say(desk.screen.dim(f"{one_line(session['title'], 60)}, {place_of(session)}"))
    found = await (_run(desk, path) if args.run else desk.mac.get(path, limit=60))
    check = found.get("asked")
    if args.fine is not None:
        points = (check or {}).get("points") or []
        if not 1 <= args.fine <= len(points):
            raise HygProblem(words.ASKED_NO_SUCH_POINT())
        found = await desk.mac.post(f"{path}/fine", {"point_id": points[args.fine - 1]["id"], "fine": True}, limit=60)
        check = found.get("asked")
    if args.json:
        desk.screen.tell(json.dumps(found, ensure_ascii=False))
    elif check is None or check.get("state") == "cancelled":
        who = found.get("with") or {}
        desk.screen.tell(words.asked_not_yet(_clean(who.get("name"))) if who else words.ASKED_NOT_YET())
        return DONE
    elif check.get("state") == "failed":
        desk.screen.tell(_clean(check.get("problem")))
    elif check.get("state") == "done":
        _show(desk, check)
    if args.finish and check and check.get("open"):
        message = finish_words(check)
        desk.screen.tell(message)
        if not await desk.review(words.ASKED_FINISH_SEND()):
            return FAILED
        return await follow(desk, session, message)
    if not check or check.get("state") != "done":
        return FAILED if check and check.get("state") == "failed" else DONE
    return FAILED if (check.get("verdict") or {}).get("kind") == "missing" else DONE
