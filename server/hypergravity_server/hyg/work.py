"""What comes after the work of an agent: its checks, clashes, the way into main, the whole
project, and what runs there.

States, lines and steps are those of the apps. The helper makes them, and they are shown as they are."""

from __future__ import annotations

from .. import i18n

import argparse
import asyncio
import contextlib
import errno
import json
import os

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]
import shlex
import subprocess
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

from websockets.exceptions import ConnectionClosed

from .. import platform, words
from ..config import get_db_path
from ..lifecycle import lock_guard_path_for, lock_path_for
from . import words as hyg_words
from .commands import DONE, FAILED, Desk, reviews, follow, place_of
from .follow import proof_of
from .mac import HygProblem, Mac, open_app
from .screen import Screen
from .words import count, one_line, plain, short_path, span, when
from ..platform import at

_FEW = 5
_MOST_LINES = 12
_MOST_CHECKPOINTS = 15
_MOST_PREVIEW = 20
_MAX_CHECKPOINT_LABEL = 120
_MAX_RESTORE_FILES = 2000
_PROJECT_SUBCOMMANDS = frozenset({"init", "make", "checkpoints", "save", "restore"})
_PREVIEW_ORDER = {"removed": 0, "created": 1, "changed": 2}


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
    if found.get("repos"):
        return await _repo_checks(desk, session, path, found)
    if args.repo:
        raise HygProblem(words.NOT_OFFERED)
    if args.choose or args.add or not (args.list or args.only or any(check["is_chosen"] for check in found["checks"])):
        # What runs by itself from now on is decided by a person. An agent that calls `hyg` has no keys.
        if desk.keyboard is None and not (args.add and getattr(args, "yes", False)):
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
                if body or not problem.matches("checks_are_running", words.CHECKS_ARE_RUNNING):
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


async def _repo_checks(desk: Desk, session: dict[str, Any], path: str, found: dict[str, Any]) -> int:
    args = desk.args
    rows = found["repos"]
    if args.repo:
        rows = [r for r in rows if args.repo in (r["name"], r["id"], r["rel_path"])]
        if len(rows) != 1:
            raise HygProblem(words.NOT_OFFERED)
    ids = {r["id"] for r in rows}
    body: dict[str, Any] = {"repo": rows[0]["id"]} if args.repo else {}
    if args.add or args.choose:
        if not args.repo or not (desk.keyboard or args.add and getattr(args, "yes", False)):
            raise HygProblem(words.CHOOSE_IN_A_TERMINAL)
        body["trust"] = await _choose(desk, rows[0]["checks"])
    if args.only:
        matches = [(r, c) for r in rows for c in r["checks"] if args.only[0] in (c["name"], c["id"])]
        if len(matches) != 1:
            raise HygProblem(words.names_many_checks(args.only[0]) if matches else words.names_no_check(args.only[0]))
        row, check = matches[0]
        body.update(repo=row["id"], check=check["id"])
        ids = {row["id"]}
    if not args.list or "trust" in body:
        def running(work: dict[str, Any]) -> bool:
            return (work.get("checks") or {}).get("state") in ("running", "waiting", "looking")
        await _until(desk, session, lambda: desk.mac.post(path, body, limit=60), running, "checks")
        found = await desk.mac.get(path, limit=60)
    rows = [r for r in found["repos"] if r["id"] in ids]
    success = True
    for row in rows:
        checks = [c for c in row["checks"] if args.list or c["is_chosen"] and c["id"] == body.get("check", c["id"])]
        if row["has_changes"] and not args.list:
            success &= all((c["result"] or {}).get("state") == "passed" and not c["result"]["is_old"] for c in checks)
        if not args.json:
            desk.screen.tell(plain(row["rel_path"], strict=True))
            for line in _check_lines(desk, checks, with_output=not args.list):
                desk.screen.tell(line)
    if args.json:
        _json(desk, {**found, "repos": rows})
    return DONE if success else FAILED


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
    screen, chosen = desk.screen, [check["id"] for check in checks if check["is_chosen"]]
    if desk.args.add:
        command = desk.args.add[0]
        screen.say(f"  {plain(command, strict=True)}", "asked")
        if not await desk.review(words.RUN_THIS_BY_ITSELF):
            raise HygProblem(words.NOTHING_CHOSEN)
        return [*chosen, {"command": command}]
    assert desk.keyboard is not None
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


async def why(desk: Desk) -> int:
    file, _, line = desk.args.location.rpartition(":")
    if not file or not line.isdecimal() or int(line) < 1:
        raise HygProblem(i18n.t("hyg.work.why", "Specify a file and line number, like src/app.py:42."))  # words: draft
    params = {"path": str(desk.folder), "file": file, "line": line}
    if desk.args.session:
        params["session_id"] = (await desk.session())["id"]
    result = await desk.mac.get("/api/project/why-line", params=params)
    if desk.args.json:
        _json(desk, result)
    else:
        desk.screen.tell(plain(result["note"]))
        if message := result.get("message"):
            desk.screen.tell(plain(message))
    return DONE if result.get("origins") else FAILED


async def report(desk: Desk) -> int:
    from ..diagnostics import SupportReport

    payload = await desk.mac.get("/api/diagnostics", limit=60)
    text = SupportReport.model_validate(payload).model_dump_json(indent=2)
    desk.screen.tell(text)
    if desk.args.save:
        path = Path(desk.args.save).expanduser()
        question = i18n.t("hyg.report.save", "Save this report to {file}?", file=plain(str(path), strict=True))  # words: draft
        if not await desk.confirm(question):
            return FAILED
        try:
            fd = at.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write(text + "\n")
        except OSError as exc:
            raise HygProblem(words.NOT_OFFERED) from exc
    return DONE


async def theme(desk: Desk) -> int:
    return print_theme(desk.args, desk.screen)


def print_theme(args: argparse.Namespace, screen: Screen) -> int:
    """Write a single importable palette with no references to other files."""
    import re
    import stat

    from . import theme as terminal

    keys = {
        "editor.background", "editor.foreground", "focusBorder", "button.background",
        "textLink.foreground", "activityBarBadge.background", "gitDecoration.addedResourceForeground",
        "editorGutter.addedBackground", "diffEditor.insertedTextBackground",
        "gitDecoration.deletedResourceForeground", "editorGutter.deletedBackground", "diffEditor.removedTextBackground",
    }
    limit = 2 * 1024 * 1024
    try:
        if args.reset:
            if args.file is not None:
                raise ValueError
            terminal.reset()
            return DONE
        if not args.file:
            raise ValueError
        fd = at.open(Path(args.file).expanduser(), os.O_RDONLY | at.O_NONBLOCK | at.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError
            data = source.read(limit + 1)
        if len(data) > limit:
            raise ValueError
        # Preserve strings while removing JSONC comments and trailing commas.
        string = r'"(?:[^"\\]|\\.)*"'
        text = re.sub(string + r'|//[^\r\n]*|/\*[\s\S]*?\*/',
                      lambda m: m[0] if m[0].startswith('"') else ' ', data.decode("utf-8-sig"))
        text = re.sub(string + r'|,(?=\s*[\]}])', lambda m: m[0] if m[0] != ',' else '', text)
        colors = json.loads(text)["colors"]
        palette = {
            key: value for key, value in colors.items()
            if key in keys and isinstance(value, str) and re.fullmatch(r"#[\da-fA-F]{3,4}(?:[\da-fA-F]{3,4})?", value, re.ASCII)
            and len(value) in (4, 5, 7, 9)
        }
        if not palette:
            raise ValueError
        if args.use:
            terminal.save(palette)
    except (OSError, AttributeError, KeyError, TypeError, ValueError, RecursionError):
        raise HygProblem(words.NOT_OFFERED) from None
    screen.tell(json.dumps({"colors": palette}))
    return DONE


async def views(desk: Desk) -> int:
    args = desk.args
    path = {"path": str(desk.folder)}
    if args.page is not None and (args.open is None or args.page < 1):
        raise HygProblem(words.NOT_OFFERED)
    if args.filter and not args.requests:
        raise HygProblem(words.NOT_OFFERED)
    if args.requests or args.issues is not None:
        key = "forget_view" if args.forget else "save_view"
        view = {"scope": args.requests or "issues", "query": (args.filter or args.issues or "").strip()}
        payload = await desk.mac.call("PATCH", "/api/project", params=path, json={key: view})
    elif args.forget:
        raise HygProblem(words.NOT_OFFERED)
    else:
        payload = await desk.mac.get("/api/project", params=path)
    saved = payload.get("saved_views")
    if not isinstance(saved, list):
        raise HygProblem(words.NOT_OFFERED)
    if args.open is None:
        if args.json:
            _json(desk, saved)
        else:
            for index, item in enumerate(saved, 1):
                desk.screen.tell(f"{index}  {plain(item['scope'])}  {plain(item['query'], strict=True)}")
        return DONE

    if not 1 <= args.open <= len(saved):
        raise HygProblem(words.NOT_OFFERED)
    item = saved[args.open - 1]
    if item["scope"] == "issues":
        args.query, args.state = [item["query"]], "open"
        return await issue(desk, page=args.page)
    if args.page:
        path["page"] = str(args.page)
    result = await desk.mac.get("/api/project/requests", params={**path, "view": item["scope"]})
    query = item["query"].casefold()
    result["requests"] = [
        row for row in result["requests"]
        if any(query in str(row.get(key) or "").casefold() for key in ("title", "author", "number"))
    ]
    if args.json:
        _json(desk, result)
    else:
        for row in result["requests"]:
            desk.screen.tell(f"#{row['number']} {plain(row['title'])}")
    return DONE


async def issue(desk: Desk, *, page: int | None = None) -> int:
    result = await desk.mac.get("/api/project/issues", params={
        "path": str(desk.folder), "state": desk.args.state, "q": " ".join(desk.args.query),
        **({"page": page} if page else {}),
    })
    if desk.args.json:
        _json(desk, result)
    else:
        for row in result["issues"]:
            desk.screen.tell(f"#{row['number']} {plain(row['title'])}")
    return DONE


async def _land_all(desk: Desk) -> int:
    if desk.args.session or desk.args.message:
        raise HygProblem(words.NOT_OFFERED)
    params = {"path": str(desk.folder)}
    project = await desk.mac.get("/api/project", params=params, limit=60)
    if project.get("is_looking") and not project.get("target"):
        async with _waiting(desk.screen, words.LOOKS_AT_PROJECT):
            for _ in range(4):
                await asyncio.sleep(0.25)
                project = await desk.mac.get("/api/project", params=params, limit=60)
                if project.get("target") or not project.get("is_looking"):
                    break
    rows = (project.get("merge_queue") or {}).get("eligible") or []
    if not rows or not project.get("target"):
        raise HygProblem(words.BATCH_EMPTY)
    for row in rows:
        desk.screen.say(one_line(row["title"], 60))
    target = project["target"]
    if not await desk.review(i18n.t("hyg.work._land_all", "Merge {value1} into {value2}?", value1=len(rows), value2=plain(target))):  # words: draft
        return FAILED
    sessions = [{"id": row["session_id"], "tip": row["tip"], "tree": row["tree"]} for row in rows]
    made = await desk.mac.post("/api/project/merge-all", {
        **params, "target": target, "sessions": sessions, "auto_resolve": not desk.args.no_resolve,
    }, limit=120)
    try:
        while True:
            queue = await desk.mac.get("/api/project/merge-all", params=params)
            if queue.get("batch_id") != made["batch_id"] or queue.get("state") != "running":
                break
            if not desk.args.json and queue.get("items"):
                desk.screen.status(plain(queue["items"][0]["line"]))
            await asyncio.sleep(0.5)
    except asyncio.CancelledError:
        with contextlib.suppress(HygProblem):
            await desk.mac.call("DELETE", "/api/project/merge-all", params={**params, "batch_id": made["batch_id"]})
        raise
    finally:
        desk.screen.status(None)
    for attempt in range(11):
        current = {s["id"]: s.get("work") or {} for s in await desk.sessions()}
        results = [current.get(sid, {}) for sid in made["queued"]]
        if not any(row.get("landing") for row in results) or attempt == 10:
            break
        await asyncio.sleep(0.1)
    if queue.get("batch_id") != made["batch_id"]:
        queue = {}
    stopped = {}
    if queue.get("state") == "halted":
        stopped = {item["session_id"]: item["line"] for item in queue.get("items", [])}
    if desk.args.json:
        _json(desk, {**made, "results": results, "reason": queue.get("reason"), "stopped": stopped})
    else:
        names = {r["session_id"]: r["title"] for r in rows}
        for sid, row in zip(made["queued"], results, strict=True):
            line = stopped.get(sid) or row.get("line") or words.COULD_NOT_LOOK
            desk.screen.tell(f"{one_line(names.get(sid, sid), 60)}  {plain(line)}")
    if queue.get("state") in ("halted", "cancelled"):
        if queue.get("reason") and not desk.args.json:
            desk.screen.tell(plain(queue["reason"]))
        return FAILED
    return DONE if results and all((r.get("main") or {}).get("state") == "in_main" for r in results) else FAILED


def _repo_outcome(row: dict[str, Any]) -> str:
    name = one_line(row["rel_path"])
    if row.get("read_only"):
        return words.multi_readonly_row(name)
    main = row.get("main") or {}
    branch = main.get("branch")
    state = main.get("state")
    if state == "in_main":
        lines = main.get("lines", 0)
        changed = main.get("changed", 0)
        line = words.in_main_and_changed(lines, changed, branch) if changed else words.all_in_main(lines, branch)
    elif state == "lost":
        line = words.lines_lost(main["missing"], branch)
    elif not main and not row.get("changes") and not row.get("landing_state"):
        line = words.MULTI_CHANGES_EMPTY
    elif state == "open":
        line = "Not merged"  # words: draft
    else:
        line = words.PIECE_IS_UNCLEAR
    return f"{name}  {plain(line)}"


async def land(desk: Desk) -> int:
    if desk.args.all:
        return await _land_all(desk)
    if desk.args.no_resolve:
        raise HygProblem(words.NOT_OFFERED)
    session = await desk.session()
    _name_it(desk, session)

    work = session["work"]
    path = f"/api/sessions/{session['id']}"
    if work.get("repos") and not work["landing"]:
        # This also refreshes edits made when the terminal had no listener.
        await desk.mac.get(path + "/changes", limit=60)
        work = (await desk.mac.get(path))["session"]["work"]
    repos = [r for r in work.get("repos") or [] if not r["read_only"] and r["kind"] != "plain"]
    body: dict[str, Any] = {"message": desk.args.message}
    if desk.args.undo:
        tips = {r["id"]: r["target_tip"] for r in repos if r.get("landing_state") == "merged" and r.get("target_tip")}
        single = work.get("undo_tips") if not repos else None
        if single and not desk.args.only_safe:
            tips = single
            for branch, tip in tips.items():
                desk.screen.say(f"{one_line(branch)}  {plain(tip[:9])}")
        if not tips or not work.get("landing_id") or desk.args.message:
            raise HygProblem(words.NOT_OFFERED)
        for r in repos:
            if r["id"] in tips:
                desk.screen.say(one_line(r["name"]))
        prompt = i18n.t("hyg.review.safe", "Undo the safe parts of this merge?") if desk.args.only_safe else i18n.t("hyg.review.undo", "Undo this merge in these repositories?")  # words: draft
        if single:
            prompt = words.SURE_ACTIONS["undo_merge"]
        if not await desk.review(prompt):
            return FAILED
        result = await desk.mac.post(path + "/undo-merge", {
            "landing_id": work["landing_id"], "expected_tips": tips, "only_safe": desk.args.only_safe,
        }, limit=120)
        if desk.args.json:
            _json(desk, result)
        else:
            names = {r["id"]: r["rel_path"] for r in repos}
            for rid in result["reverted"]:
                desk.screen.tell(plain(names.get(rid, rid)))
            for rid, reason in result.get("skipped", {}).items():
                desk.screen.tell(f"{plain(names.get(rid, rid))}  {plain(reason)}")
        return DONE if result.get("phase") == "rolled_back" else FAILED
    if not work["landing"] and (work.get("main") or {}).get("state") == "in_main":
        return _outcome(desk, work)
    if repos and not work["landing"]:
        if not all(r.get("tip") and r.get("tree") and r.get("target_tip") for r in repos):
            raise HygProblem(words.NOT_OFFERED)
        body = {
            "why": work["why"],
            "expected_tips": {r["id"]: {k: r[k] for k in ("tip", "tree", "target_tip")} for r in repos},
        }
        if desk.args.message:
            body["repo_messages"] = {r["id"]: desk.args.message for r in repos}
        for r in repos:
            desk.screen.say(f"{one_line(r['rel_path'])}  {plain(r['tip'][:9])}  {plain(r['target_tip'][:9])}")
        if not await desk.review(i18n.t("hyg.review.land", "Merge changes in these repositories?")):  # words: draft
            return FAILED

    async def start() -> None:
        if work["landing"]:
            return
        try:
            await desk.mac.post(path + "/land", body, limit=120)
        except HygProblem as problem:
            # The helper has looked at the files as they are now, and their state says why they cannot go in.
            if repos or not problem.matches("not_offered", words.NOT_OFFERED):
                raise

    def lands(work: dict[str, Any]) -> bool:
        return work["landing"] is not None

    now = await _until(desk, session, start, lands, "land")
    if not desk.args.json:
        for row in now.get("repos") or []:
            desk.screen.tell(_repo_outcome(row))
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


def _validate_restore_files(files: list[str]) -> None:
    if len(files) > _MAX_RESTORE_FILES:
        raise HygProblem(hyg_words.PROJECT_BAD_FILE_PATH)
    for item in files:
        parsed = PurePosixPath(item)
        if not item or "\0" in item or parsed.is_absolute() or ".." in parsed.parts or not parsed.parts:
            raise HygProblem(hyg_words.PROJECT_BAD_FILE_PATH)


def _valid_checkpoint_id(raw: str) -> bool:
    return (
        bool(raw.strip())
        and raw == raw.strip()
        and raw not in (".", "..")
        and not any(ch in raw for ch in ("/", "\\", "\0"))
        and not any(unicodedata.category(ch) == "Cc" for ch in raw)
    )


def check_project_args(args: argparse.Namespace) -> None:
    """Rejects incompatible `hyg project` flags before reaching the helper."""
    if getattr(args, "allowed", False) or getattr(args, "revoke", None) is not None:
        if args.all or args.open or args.file or args.undo or args.where or args.repos is not None:
            raise HygProblem(words.NOT_OFFERED)
    if getattr(args, "repos", None) is not None and (args.all or args.open or args.file or args.undo or args.where):
        raise HygProblem(words.NOT_OFFERED)
    where: list[str] = list(args.where)
    sub = None if args.open else (where[0] if where and where[0] in _PROJECT_SUBCOMMANDS else None)
    if getattr(args, "copy_folder", None) or getattr(args, "no_copy_folders", False):
        if sub or args.open or args.all or args.revoke or args.allowed or args.repos is not None or args.position:
            raise HygProblem(words.NOT_OFFERED)
    if getattr(args, "position", None) and (
        sub or args.open or args.all or args.revoke or args.allowed or args.repos is not None
    ):
        raise HygProblem(words.NOT_OFFERED)
    if sub != "save" and (getattr(args, "keep_ignored", None) or getattr(args, "no_ignored", False)):
        raise HygProblem(words.NOT_OFFERED)
    if args.file is not None:
        if sub != "restore":
            raise HygProblem(hyg_words.PROJECT_FILE_ONLY_RESTORE)
        _validate_restore_files(args.file)
    if getattr(args, "undo", False) and sub != "restore":
        raise HygProblem(hyg_words.PROJECT_UNDO_ONLY_RESTORE)
    if args.all and sub not in (None, "checkpoints"):
        raise HygProblem(hyg_words.PROJECT_ALL_USAGE)
    if args.open:
        if args.json:
            raise HygProblem(hyg_words.PROJECT_OPEN_NO_JSON)
        if args.all:
            raise HygProblem(hyg_words.PROJECT_ALL_USAGE)
        if args.folder is not None and where:
            raise HygProblem(hyg_words.PROJECT_OPEN_USAGE)
        return
    if sub == "init":
        if args.folder is not None and len(where) > 1:
            raise HygProblem(hyg_words.PROJECT_INIT_USAGE)
    elif sub == "checkpoints":
        if args.folder is not None and len(where) > 1:
            raise HygProblem(hyg_words.PROJECT_CHECKPOINTS_USAGE)
    elif sub == "save":
        if len(" ".join(where[1:]).strip()) > _MAX_CHECKPOINT_LABEL:
            raise HygProblem(hyg_words.PROJECT_LABEL_TOO_LONG)
    elif sub == "restore":
        if len(where) != 2 or not _valid_checkpoint_id(where[1]):
            raise HygProblem(hyg_words.PROJECT_RESTORE_USAGE)


async def check_before_open() -> None:
    """Checks caller permission only when a helper actually holds the database lock."""
    lock_path = lock_guard_path_for(get_db_path())
    try:
        fd = at.open(lock_path, os.O_RDONLY | platform.O_CLOEXEC | platform.O_BINARY)
    except FileNotFoundError:
        return
    except OSError:
        await Mac.check_before_edit()
        return
    try:
        # Stale lock files left after a crash carry a pid without holding flock/LockFileEx.
        platform.lock_file(fd, exclusive=False, nonblocking=True)
    except OSError as exc:
        if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
            async with await Mac.reach(start=False) as mac:
                await mac.get("/api/settings")
            return
        await Mac.check_before_edit()
    finally:
        with contextlib.suppress(OSError):
            platform.unlock_file(fd)
        os.close(fd)


def _git_roots(folder: Path) -> tuple[Path | None, Path | None]:
    """Returns `(toplevel, project_root)` for `folder`, matching `git_work.project_of`."""
    try:
        done = subprocess.run(
            [
                "git", "-c", "core.fsmonitor=false", "-C", str(folder),
                "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir", "--show-toplevel",
            ],
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"},
            capture_output=True, text=True, encoding="utf-8", timeout=10, check=False,
        )
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None, None
    if done.returncode != 0:
        return None, None
    lines = done.stdout.strip().splitlines()
    if len(lines) != 3:
        return None, None
    own, common, top = lines
    toplevel = Path(os.path.realpath(top))
    if own == common:
        return toplevel, toplevel
    common_path = Path(common)
    project_root = Path(os.path.realpath(common_path.parent if common_path.name == ".git" else common_path))
    return toplevel, project_root


def _rebase_restore_files(folder: Path, toplevel: Path | None, files: list[str]) -> list[str]:
    unique = list(dict.fromkeys(files))
    if toplevel is None:
        return unique
    rebased: list[str] = []
    for item in unique:
        # Use normpath instead of resolve so symlinks keep their repository path.
        candidate = Path(os.path.normpath(os.path.join(str(folder), item)))
        if candidate == toplevel or not candidate.is_relative_to(toplevel):
            raise HygProblem(hyg_words.PROJECT_BAD_FILE_PATH)
        rebased.append(candidate.relative_to(toplevel).as_posix())
    return list(dict.fromkeys(rebased))


def _format_change(screen: Screen, change: dict[str, Any]) -> str:
    kind = str(change.get("kind") or "")
    path = str(change.get("path") or "")
    fate_text = hyg_words.PROJECT_RESTORE_FATES.get(kind, plain(kind))
    fate = screen.bad(fate_text) if kind == "removed" else screen.dim(fate_text)
    return f"  {plain(path, strict=True)}  {fate}"


def _preview_signature(preview: dict[str, Any]) -> tuple[bool, str, tuple[tuple[str, str], ...]]:
    items = tuple(
        sorted(
            (str(change.get("path") or ""), str(change.get("kind") or ""))
            for change in (preview.get("changes") or [])
            if isinstance(change, dict)
        )
    )
    return bool(preview.get("branch_moved")), str(preview.get("tree") or ""), items


def _undo_command(before_id: str, undo_paths: list[str], display_root: Path, *, include_folder: bool) -> str:
    parts = ["hyg", "project", "restore", shlex.quote(plain(before_id, strict=True)), "--undo"]
    if include_folder:
        parts += ["-C", shlex.quote(plain(str(display_root), strict=True))]
    parts += [f"--file={shlex.quote(plain(path, strict=True))}" for path in undo_paths]
    return " ".join(parts)


def _resolve_folder(raw_folder: str | None) -> Path:
    if raw_folder is not None and not raw_folder:
        raise HygProblem(i18n.t("hyg.work._resolve_folder", "Folder not found: \"\"."))
    shown = plain(raw_folder, strict=True) if raw_folder is not None else "."
    try:
        folder = Path(raw_folder or Path.cwd()).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise HygProblem(i18n.t("hyg.work._resolve_folder.2", "Folder not found: {shown}{value2}", shown=shown, value2='' if shown.endswith('.') else '.')) from exc
    if not folder.is_dir():
        clean = plain(str(folder), strict=True)
        raise HygProblem(i18n.t("hyg.work._resolve_folder.1", "Folder not found: {clean}{value2}", clean=clean, value2='' if clean.endswith('.') else '.'))
    return folder


def _subcommand_folder(args: argparse.Namespace) -> Path:
    raw = " ".join(args.where[1:]) if len(args.where) > 1 else getattr(args, "folder", None)
    return _resolve_folder(raw)


def project_url(folder: Path) -> str:
    raw = str(folder)
    if not folder.is_absolute() or any(unicodedata.category(ch) == "Cc" for ch in raw):
        raise HygProblem(hyg_words.PROJECT_BAD_FOLDER_PATH)
    # Encode '+' and every reserved character so URLComponents decodes the exact path.
    return f"hypergravity://project?path={quote(raw, safe='')}"


def open_project(args: argparse.Namespace) -> int:
    """Opens a project page in the Mac app via `hypergravity://project?path=...`."""
    raw = " ".join(args.where) if args.where else getattr(args, "folder", None)
    folder = _resolve_folder(raw)
    open_app(project_url(folder))
    return DONE


async def _init_project(desk: Desk) -> int:
    args, screen = desk.args, desk.screen
    folder = _subcommand_folder(args)
    picture = await desk.mac.post("/api/project/init", params={"path": str(folder)}, limit=60)
    if args.json:
        _json(desk, picture)
        return DONE
    name = plain(str(picture.get("name") or folder.name))
    path = str(picture.get("path") or folder)
    screen.tell(f"{screen.bold(name)}  {screen.dim(short_path(path))}")
    screen.tell(hyg_words.project_git_started(name))
    return DONE


async def _make_project(desk: Desk) -> int:
    """Of the work of a session without one. The folder stays where it is, so the session goes on in it."""
    args, screen = desk.args, desk.screen
    args.session = args.where[1:]
    session = await desk.session()
    if not session.get("without_project"):
        raise HygProblem(hyg_words.HAS_PROJECT)
    session = await desk.mac.post(f"/api/sessions/{session['id']}/project")
    if args.json:
        _json(desk, session)
    else:
        path = str(session["workspace_path"])
        screen.tell(f"{screen.bold(plain(Path(path).name))}  {screen.dim(short_path(path))}")
    return DONE


async def _checkpoints(desk: Desk) -> int:
    args, screen = desk.args, desk.screen
    folder = _subcommand_folder(args)
    answer = await desk.mac.get("/api/project/checkpoints", params={"path": str(folder)}, limit=60)
    checkpoints = answer.get("checkpoints") or []
    if args.json:
        _json(desk, answer)
        return DONE
    if not checkpoints:
        screen.tell(hyg_words.PROJECT_NO_CHECKPOINTS)
        return DONE
    shown = checkpoints if args.all else checkpoints[:_MOST_CHECKPOINTS]
    for checkpoint in shown:
        checkpoint_id = str(checkpoint.get("id") or "")
        title = one_line(str(checkpoint.get("title") or checkpoint_id), max(20, screen.width - 36))
        files_count = checkpoint.get("files")
        meta = [
            plain(str(checkpoint.get("branch") or "")),
            count(files_count, "file") if isinstance(files_count, int) else "",
            when(checkpoint.get("at")),
        ]
        if kind := hyg_words.PROJECT_CHECKPOINT_KINDS.get(str(checkpoint.get("kind") or "")):
            meta.insert(0, kind)
        screen.tell(f"{screen.bold(title)}  {screen.dim(', '.join(part for part in meta if part))}")
        if checkpoint_id:
            screen.tell(f"  {screen.dim(plain(checkpoint_id, strict=True))}")
    if hidden := len(checkpoints) - len(shown):
        text = words.and_more(hidden, "hyg project checkpoints --all").replace(str(hidden), f"{hidden:,}", 1)
        screen.tell(screen.dim(text))
    return DONE


async def _save_checkpoint(desk: Desk) -> int:
    args, screen = desk.args, desk.screen
    folder = _resolve_folder(getattr(args, "folder", None))
    label = " ".join(args.where[1:]).strip() or None
    body: dict[str, Any] = {"label": label}
    if getattr(args, "keep_ignored", None) or getattr(args, "no_ignored", False):
        body["ignored"] = args.keep_ignored or []
    saved = await desk.mac.post(
        "/api/project/checkpoints", body, params={"path": str(folder)}, limit=120
    )
    if args.json:
        _json(desk, saved)
        return DONE
    saved_id = str(saved.get("id") or "")
    title = one_line(str(saved.get("title") or label or saved_id), 80)
    files_count = saved.get("files")
    meta = ", ".join(
        part
        for part in (
            plain(str(saved.get("branch") or "")),
            count(files_count, "file") if isinstance(files_count, int) else "",
        )
        if part
    )
    screen.tell(f"{hyg_words.project_checkpoint_saved(title)}  {screen.dim(meta)}")
    if saved_id:
        screen.tell(f"  {screen.dim(plain(saved_id, strict=True))}")
    return DONE


async def _restore_checkpoint(desk: Desk, checkpoint_id: str) -> int:
    args, screen = desk.args, desk.screen
    raw_folder = getattr(args, "folder", None)
    folder = _resolve_folder(raw_folder)
    if desk.keyboard is None and not reviews(desk):
        raise HygProblem(i18n.t("hyg.work._restore_checkpoint", "Needs confirmation in a terminal."))
    toplevel, project_root = _git_roots(folder)
    display_root = project_root or folder
    params = {"path": str(folder)}
    files = _rebase_restore_files(folder, toplevel, args.file) if args.file else None
    is_undo = bool(getattr(args, "undo", False))
    base = f"/api/project/checkpoints/{quote(checkpoint_id, safe='')}"

    async def get_preview() -> dict[str, Any]:
        return await desk.mac.post(f"{base}/preview", {"files": files}, params=params, limit=120)

    def render_preview(current: dict[str, Any]) -> list[dict[str, Any]]:
        ordered = sorted(
            (change for change in (current.get("changes") or []) if isinstance(change, dict)),
            key=lambda change: (_PREVIEW_ORDER.get(str(change.get("kind") or ""), 9), str(change.get("path") or "")),
        )
        shown, rest = ordered[:_MOST_PREVIEW], ordered[_MOST_PREVIEW:]
        lines = [f"{screen.bold(plain(display_root.name))}  {screen.dim(short_path(str(display_root)))}"]
        lines += [_format_change(screen, change) for change in shown]
        if rest:
            text = words.and_more(len(rest), "").replace(str(len(rest)), f"{len(rest):,}", 1)
            lines.append(f"  {screen.dim(text)}")
        lines.append(screen.dim(words.CHECKPOINT_LIMIT))
        if missing := current.get("cannot_restore"):
            lines.append(words.CHECKPOINT_SKIPPED)
            lines.extend(plain(name, strict=True) for name in missing)
        if current.get("branch_moved"):
            lines.append(screen.dim(hyg_words.PROJECT_BRANCH_MOVED))
        screen.say("\n".join(lines), "asked")
        return rest

    preview = await get_preview()
    if not preview.get("changes"):
        if args.json:
            _json(desk, {"files": [], "moved_aside": [], "moved_to": None, "before": None})
        else:
            screen.tell(hyg_words.PROJECT_CHECKPOINT_NO_CHANGES)
        return DONE

    async def choose(warning: str | None = None) -> bool:
        assert desk.keyboard
        nonlocal preview
        if warning is not None:
            preview = await get_preview()
        if not warning and (warning is not None or changed):
            screen.say(hyg_words.PROJECT_PREVIEW_CHANGED, "asked")
        if warning:
            screen.say(screen.bad(warning), "asked")
        rest = render_preview(preview)
        while True:
            keys = {"y": i18n.t("hyg.key.yes", "yes"), "n": i18n.t("hyg.key.no", "no")}
            if rest:
                keys["v"] = i18n.t("hyg.work._restore_checkpoint.1", "view {value1}", value1=count(len(rest), 'more file'))
            prompt = f"{screen.bold(hyg_words.PROJECT_RESTORE_CONFIRM)}  " + "  ".join(
                f"{screen.accent(key)} {screen.dim(label)}" for key, label in keys.items()
            )
            screen.say(prompt + " [y/N]", "asked")
            key = await desk.keyboard.key("".join(keys) + "\r\n")
            if key == "v":
                screen.say("\n".join(_format_change(screen, change) for change in rest), "asked")
                rest = []
            else:
                break
        if key != "y":
            return False
        latest = await get_preview()
        if _preview_signature(latest) != _preview_signature(preview):
            preview = latest
            raise PreviewChanged
        return True

    class PreviewChanged(Exception):
        pass

    changed = False
    while True:
        try:
            options: dict[str, Any] = {}
            if reviews(desk):
                options["prompt"] = choose
            elif not await choose():
                return FAILED
            restored = await desk.mac.post(
                f"{base}/restore", {"files": files, "is_undo": is_undo}, params=params, limit=120, **options,
            )
            break
        except PreviewChanged:
            changed = True
    if args.json:
        _json(desk, restored)
        return DONE
    screen.tell(hyg_words.PROJECT_RESTORED)
    moved = list(restored.get("moved_aside") or [])
    if moved:
        where = plain(str(restored.get("moved_to") or ""), strict=True)
        screen.tell(screen.dim(hyg_words.project_moved_aside(len(moved), where)))
    before = restored.get("before")
    before_id = str(before.get("id") or "") if isinstance(before, dict) else ""
    undo_paths = list(dict.fromkeys([*(str(p) for p in (restored.get("files") or [])), *(str(p) for p in moved)]))
    if before_id and undo_paths:
        command = _undo_command(before_id, undo_paths, display_root, include_folder=raw_folder is not None or display_root != folder)
        screen.tell(screen.dim(hyg_words.project_undo_restore(command)))
    return DONE


async def project(desk: Desk) -> int:
    """All of it, or open in app, Git init, and checkpoints. Returns 1 when something got lost."""
    args, screen = desk.args, desk.screen
    check_project_args(args)
    if args.open:
        return open_project(args)
    if args.where:
        match args.where[0]:
            case "init":
                return await _init_project(desk)
            case "make":
                return await _make_project(desk)
            case "checkpoints":
                return await _checkpoints(desk)
            case "save":
                return await _save_checkpoint(desk)
            case "restore":
                return await _restore_checkpoint(desk, args.where[1])
        args.folder = " ".join(args.where)
    params = {"path": str(desk.folder)}
    if getattr(args, "copy_folder", None) or getattr(args, "no_copy_folders", False):
        folders = list(dict.fromkeys(args.copy_folder or []))
        picture = await desk.mac.call("PATCH", "/api/project", params=params, json={"copy_folders": folders})
        if picture.get("copy_folders") != folders:
            raise HygProblem(words.NOT_OFFERED)
        if args.json:
            _json(desk, picture)
        else:
            screen.tell(one_line(picture["name"], 60))
        return DONE
    if move := getattr(args, "position", None):
        key, value, verb = {
            "pin": ("pinned", True, hyg_words.PINNED),
            "unpin": ("pinned", False, hyg_words.UNPINNED),
            "archive": ("archived", True, hyg_words.ARCHIVED),
            "unarchive": ("archived", False, hyg_words.UNARCHIVED),
        }[move]
        picture = await desk.mac.call("PATCH", "/api/project", params=params, json={key: value})
        if picture.get(key) is not value:
            raise HygProblem(words.NOT_OFFERED)
        if args.json:
            _json(desk, picture)
        else:
            desk.screen.tell(f"{verb} “{one_line(picture['name'], 60)}”")
        return DONE
    if getattr(args, "allowed", False) or getattr(args, "revoke", None) is not None:
        picture = await desk.mac.get("/api/project", params=params, limit=60)
        if args.revoke is not None:
            if args.revoke not in picture.get("always_allowed", []):
                raise HygProblem(words.NOT_OFFERED)
            picture = await desk.mac.call(
                "PATCH", "/api/project", params=params, json={"no_longer_allowed": [args.revoke]},
            )
            if args.revoke in picture.get("always_allowed", []):
                raise HygProblem(words.NOT_OFFERED)
        dates = picture.get("allowed_since", {})
        rows = [{"project": picture.get("path", params["path"]), "command": command, "since": dates.get(command)}
                for command in picture.get("always_allowed", [])]
        if args.json:
            _json(desk, rows)
        for row in ([] if args.json else rows):
            since = datetime.fromtimestamp(row["since"], UTC).isoformat() if row["since"] else ""
            screen.tell("  ".join(filter(None, (
                plain(row["project"], strict=True), since, plain(row["command"], strict=True),
            ))))
        return DONE
    if args.repos is not None:
        picture = await desk.mac.get("/api/project", params=params, limit=60)
        configured = {r["rel_path"]: r for r in picture.get("repos", [])}
        discovered = {r["rel_path"]: r for r in picture.get("discovered_repos", [])}
        choices = {**discovered, **configured}
        if args.repos:
            if not set(args.repos) <= choices.keys():
                raise HygProblem(words.NOT_OFFERED)
            selected = [{"rel_path": path, "id": r["id"], "included": path in args.repos,
                         "target": r.get("target"), "read_only": r.get("read_only", False)}
                        for path, r in choices.items()]
            for row in selected:
                screen.say(("+ " if row["included"] else "- ") + plain(row["rel_path"], strict=True))
            if not await desk.confirm(i18n.t("hyg.review.repos", "Use these repositories for new sessions?")):  # words: draft
                return FAILED
            picture = await desk.mac.call("PATCH", "/api/project", params=params, json={"repos": selected})
            configured = {r["rel_path"]: r for r in picture["repos"]}
        if args.json:
            _json(desk, {k: picture.get(k, []) for k in ("repos", "discovered_repos")})
        else:
            for path in choices:
                screen.tell(("+ " if path in configured else "- ") + plain(path, strict=True))
        return DONE
    began = datetime.now(UTC).isoformat()
    async with _waiting(screen, words.LOOKS_AT_PROJECT):
        # It answers after a few seconds, also when there is more to come. While agents work there
        # is always more, so what was seen since this began is good enough.
        while (picture := await desk.mac.get("/api/project", params=params, limit=60))["is_looking"]:
            if (picture["looked_at"] or "") > began:
                break
    lost = [piece for piece in picture["pieces"] if piece["stage"] == "lost"]
    result = FAILED if lost or not picture.get("is_complete", True) else DONE
    if args.json:
        _json(desk, picture)
        return result
    screen.tell(f"{screen.bold(plain(picture['name']))}  {screen.dim(short_path(picture['path']))}")
    screen.tell(plain(picture["headline"]))
    if picture["detail"]:
        screen.tell(screen.dim(plain(picture["detail"])))
    open_ones = [piece for piece in picture["pieces"] if piece["stage"] != "landed" and not piece["lies_around"]]
    idle = [piece for piece in picture["pieces"] if piece["lies_around"]]
    landed = [piece for piece in picture["pieces"] if piece["stage"] == "landed" and not piece["lies_around"]]
    _pieces(desk, None, open_ones)
    for piece in (lost if args.all else lost[:_FEW]):
        await _lost_lines(desk, params, piece, with_title=len(lost) > 1)
    _pieces(desk, words.LIES_AROUND, idle)
    _pieces(desk, words.has_arrived(picture["target"] or "main"), landed, more=picture["more_landed"])
    if problem := picture.get("running_problem"):
        screen.tell(f"\n{screen.bold(words.RUNS_NOW)}")
        screen.tell(plain(problem, strict=True))
    elif picture["programs"]:
        screen.tell(f"\n{screen.bold(words.RUNS_NOW)}")
        for line in _program_lines(desk, picture["programs"]):
            screen.tell(line)
    if chosen := [check for check in picture["checks"] if check["is_chosen"]]:
        args.list = False
        screen.tell(f"\n{screen.bold(words.CHECKS_HERE)}")
        for line in _check_lines(desk, chosen):
            screen.tell(line)
    return result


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
    for lost in (found["lost"] if desk.args.all else found["lost"][:_FEW]):
        where = plain(lost["path"], strict=True) + (f":{lost['line']}" if lost["line"] else "")
        blame = lost["lost_in"]
        why = f"  {screen.dim(words.lost_in(blame['commit'][:8], one_line(blame['title'], 50)))}" if blame else ""
        screen.tell(f"  {where}{why}")
        mark, paint = ("+", screen.good) if lost["is_back"] else ("-", screen.bad)
        for line in (lost["lines"] if desk.args.all else lost["lines"][:_MOST_LINES]):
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


# ----------------------------------------------------------- agreed and review


def _pos_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _format_location(path: str, line: Any) -> str:
    clean_path = plain(path, strict=True)
    line_num = _pos_int(line)
    return f"{clean_path}:{line_num}" if line_num is not None else clean_path


def _has_agreed_edits(args: argparse.Namespace) -> bool:
    return any(
        getattr(args, name, None) is not None
        for name in ("goal", "decisions", "boundaries", "clear_failed")
    )


def check_agreed_args(args: argparse.Namespace) -> None:
    """Rejects invalid `hyg agreed` flags before contacting the helper."""
    revision = getattr(args, "revision", None)
    if revision is not None and revision < 0:
        raise HygProblem(hyg_words.AGREED_REVISION_NEGATIVE)
    if revision is not None and not _has_agreed_edits(args):
        raise HygProblem(hyg_words.AGREED_REVISION_NEEDS_EDIT)
    clear_failed = getattr(args, "clear_failed", None)
    if clear_failed is not None and not clear_failed.strip():
        raise HygProblem(hyg_words.AGREED_CLEAR_FAILED_EMPTY)


_REVIEW_WAIT_SECONDS = 195.0
_REVIEW_POLL_SECONDS = 5.0


def _dropped_items(current: dict[str, Any], key: str, replacement: list[str] | None) -> list[str]:
    if replacement is None:
        return []
    old_items = [str(item) for item in (current.get(key) or ()) if str(item).strip()]
    kept = {item.strip() for item in replacement if item.strip()}
    return [item for item in old_items if item.strip() not in kept]


def _format_dropped(dropped: list[tuple[str, list[str]]]) -> str:
    lines: list[str] = []
    for heading, items in dropped:
        lines.append(hyg_words.agreed_replaces(heading.lower()))
        lines += [f"  - {plain(item, strict=True)}" for item in items]
    return "\n".join(lines)


async def agreed(desk: Desk) -> int:
    """Shows or edits what was agreed for a session."""
    args = desk.args
    check_agreed_args(args)
    session = await desk.session()
    path = f"/api/sessions/{session['id']}/agreed"
    _name_it(desk, session)
    dropped: list[tuple[str, list[str]]] = []
    confirmed = False
    if not _has_agreed_edits(args):
        found = await desk.mac.get(path)
    else:
        if args.revision is not None:
            revision = args.revision
        else:
            current = await desk.mac.get(path)
            raw_rev = current.get("revision") if isinstance(current, dict) else None
            if not _is_int(raw_rev):
                raise HygProblem(hyg_words.AGREED_OLD_HELPER)
            revision = raw_rev
            if isinstance(current, dict):
                for heading, key, replacement in (
                    (hyg_words.AGREED_DECISIONS, "decisions", args.decisions),
                    (hyg_words.AGREED_BOUNDARIES, "boundaries", args.boundaries),
                ):
                    if lost := _dropped_items(current, key, replacement):
                        dropped.append((heading, lost))
        if dropped and not args.json and desk.keyboard is not None:
            desk.screen.say(_format_dropped(dropped), "asked")
            if not await desk.confirm(hyg_words.AGREED_REPLACE_CONFIRM):
                return FAILED
            confirmed = True
        body: dict[str, Any] = {"revision": revision}
        if args.goal is not None:
            body["goal"] = args.goal
        if args.decisions is not None:
            body["decisions"] = list(args.decisions)
        if args.boundaries is not None:
            body["boundaries"] = list(args.boundaries)
        if args.clear_failed is not None:
            body["clear_failed_try_id"] = args.clear_failed.strip()
        found = await desk.mac.patch(path, body)
        if dropped and not args.json and not confirmed:
            desk.screen.say(_format_dropped(dropped))
    if not isinstance(found, dict):
        raise HygProblem(hyg_words.AGREED_OLD_HELPER)
    if args.json:
        _json(desk, found)
        return DONE
    _print_agreed(desk.screen, found)
    return DONE


def _print_agreed(screen: Screen, found: dict[str, Any]) -> None:
    goal = str(found.get("goal") or "").strip()
    if goal:
        screen.tell(f"{screen.bold(hyg_words.AGREED_GOAL)}  {plain(goal, strict=True)}")
    else:
        screen.tell(screen.dim(hyg_words.AGREED_NO_GOAL))

    meta: list[str] = []
    if _is_int(found.get("revision")):
        meta.append(i18n.t("hyg.work._print_agreed", "revision {value1}", value1=found['revision']))
    if stamp := when(found.get("updated_at")):
        meta.append(stamp)
    if meta:
        screen.tell(screen.dim(", ".join(meta)))

    for heading, key in (
        (hyg_words.AGREED_DECISIONS, "decisions"),
        (hyg_words.AGREED_BOUNDARIES, "boundaries"),
    ):
        items = [str(item) for item in (found.get(key) or ()) if str(item).strip()]
        if items:
            screen.tell(f"\n{screen.bold(heading)}")
            for item in items:
                screen.tell(f"  - {plain(item, strict=True)}")

    checks = [plain(str(name), strict=True) for name in (found.get("checks") or ()) if str(name).strip()]
    if checks:
        screen.tell(f"\n{screen.bold(hyg_words.AGREED_CHECKS)}  {', '.join(checks)}")

    tries = [item for item in (found.get("failed_tries") or ()) if isinstance(item, dict)]
    if tries:
        screen.tell(f"\n{screen.bold(hyg_words.AGREED_FAILED_TRIES)}")
        for entry in tries:
            entry_id = plain(str(entry.get("id") or ""), strict=True)
            summary = plain(str(entry.get("summary") or ""), strict=True)
            head = f"  {screen.dim(entry_id)}  {summary}" if entry_id else f"  {summary}"
            screen.tell(head)
            details = [
                plain(str(part), strict=True)
                for part in (entry.get("reason"), entry.get("agent_id"), when(entry.get("at")))
                if part
            ]
            if files := [plain(str(f), strict=True) for f in (entry.get("files") or ()) if f]:
                details.append(", ".join(files))
            if details:
                screen.tell(f"    {screen.dim(', '.join(details))}")


async def _run_review(desk: Desk, session_id: str, path: str) -> dict[str, Any]:
    async with desk.mac.live(session_id) as live:
        started = await desk.mac.post(f"{path}/review", {}, limit=60)
        current = started if isinstance(started, dict) else {}
        if current.get("state") != "running":
            return await desk.mac.get(f"{path}/changes", limit=60)
        agent_label = plain(str(current.get("agent_id") or ""), strict=True)
        status = hyg_words.review_running(agent_label) if agent_label else hyg_words.REVIEW_RUNNING
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _REVIEW_WAIT_SECONDS
        async with _waiting(desk.screen, status):
            try:
                while True:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        raise HygProblem(hyg_words.REVIEW_TIMED_OUT)
                    try:
                        raw = await asyncio.wait_for(live.recv(), timeout=min(_REVIEW_POLL_SECONDS, remaining))
                    except TimeoutError:
                        found = await desk.mac.get(f"{path}/changes", limit=60)
                        latest = found.get("review") if isinstance(found, dict) else None
                        if isinstance(latest, dict) and latest.get("state") == "running":
                            current = latest
                            continue
                        return found
                    event = json.loads(raw)
                    if event.get("type") != "review_updated" or not isinstance(event.get("review"), dict):
                        continue
                    candidate = event["review"]
                    if candidate.get("state") == "running":
                        current = candidate
                        label = plain(str(current.get("agent_id") or ""), strict=True)
                        desk.screen.status(hyg_words.review_running(label) if label else hyg_words.REVIEW_RUNNING)
                        continue
                    found = await desk.mac.get(f"{path}/changes", limit=60)
                    latest = found.get("review") if isinstance(found, dict) else None
                    if isinstance(latest, dict) and latest.get("state") == "running":
                        current = latest
                        continue
                    return found
            except ConnectionClosed as exc:
                raise HygProblem(hyg_words.REVIEW_LOST_CONNECTION) from exc
            except asyncio.CancelledError:
                with contextlib.suppress(HygProblem):
                    await desk.mac.delete(f"{path}/review")
                raise


async def review(desk: Desk) -> int:
    """Shows test guard findings, read-first places/touches, and review notes."""
    args = desk.args
    session = await desk.session()
    path = f"/api/sessions/{session['id']}"
    _name_it(desk, session)
    found = await _run_review(desk, session["id"], path) if args.run else await desk.mac.get(f"{path}/changes", limit=60)
    if not isinstance(found, dict):
        found = {}
    findings = [item for item in (found.get("guard_findings") or ()) if isinstance(item, dict)]
    read_first = found.get("read_first") if isinstance(found.get("read_first"), dict) else None
    review_data = found.get("review") if isinstance(found.get("review"), dict) else None
    blocked = any(item.get("clear") is True for item in findings)
    incomplete_run = bool(args.run and (review_data is None or review_data.get("state") != "done"))
    if args.json:
        _json(
            desk,
            {
                "tree": found.get("tree"),
                "guard_findings": findings,
                "read_first": read_first,
                "review": review_data,
            },
        )
        return FAILED if blocked or incomplete_run else DONE
    _print_review(desk.screen, findings, read_first, review_data)
    if findings:
        with contextlib.suppress(HygProblem):
            await desk.mac.post(f"{path}/seen", {"tests": [f.get("id") for f in findings]})
    return FAILED if blocked or incomplete_run else DONE


def _print_review(
    screen: Screen,
    findings: list[dict[str, Any]],
    read_first: dict[str, Any] | None,
    review_data: dict[str, Any] | None,
) -> None:
    sections = 0
    if findings:
        _print_guard_findings(screen, findings)
        sections += 1
    if read_first and any(read_first.get(key) for key in ("places", "touches", "folded")):
        if sections:
            screen.tell("")
        _print_read_first(screen, read_first)
        sections += 1
    if review_data and review_data.get("state") not in (None, "", "idle"):
        if sections:
            screen.tell("")
        _print_review_notes(screen, review_data)
        sections += 1
    if not sections:
        screen.tell(hyg_words.REVIEW_NONE)


def _print_guard_findings(screen: Screen, findings: list[dict[str, Any]]) -> None:
    ordered = sorted(findings, key=lambda item: (item.get("kind") != "reversed", not item.get("clear")))
    screen.tell(screen.bold(hyg_words.REVIEW_TEST_GUARD))
    for item in ordered:
        is_clear = item.get("clear") is True
        mark = screen.bad("×") if is_clear else screen.accent("○")
        warning = screen.bad if item.get("kind") == "reversed" else screen.dim
        level = screen.bad(hyg_words.REVIEW_BLOCKED) if is_clear else warning(hyg_words.REVIEW_WARNING)
        where = _format_location(str(item.get("path") or ""), item.get("after_line") or item.get("before_line"))
        meta = [
            plain(str(part), strict=True)
            for part in (item.get("name"), item.get("kind"))
            if part
        ]
        detail = f"  {screen.dim(', '.join(meta))}" if meta else ""
        screen.tell(f"{mark} {where}  {level}{detail}")
        if fact := str(item.get("fact") or "").strip():
            screen.tell(f"    {plain(fact, strict=True)}")
        for key, prefix, paint in (("before", "-", screen.bad), ("after", "+", screen.good)):
            text = str(item.get(key) or "")
            if text:
                for line in plain(text, strict=True).split("\n"):
                    screen.tell(f"    {paint(f'{prefix} {line}')}")


def _print_read_first(screen: Screen, read_first: dict[str, Any]) -> None:
    total = _pos_int(read_first.get("total"))
    heading = screen.bold(hyg_words.REVIEW_READ_FIRST)
    if total is not None:
        heading += f"  {screen.dim(count(total, 'line'))}"
    screen.tell(heading)
    touches = [item for item in (read_first.get("touches") or ()) if isinstance(item, dict)]
    for touch in touches:
        kind = str(touch.get("kind") or "")
        label = hyg_words.REVIEW_TOUCH_LABELS.get(kind, plain(kind, strict=True).replace("_", " "))
        where = _format_location(str(touch.get("path") or ""), touch.get("line"))
        detail = plain(str(touch.get("detail") or ""), strict=True)
        suffix = f"  {screen.dim(detail)}" if detail else ""
        screen.tell(f"  {screen.accent(label)}  {where}{suffix}")
        callers = [plain(str(c), strict=True) for c in (touch.get("callers") or ()) if c]
        if callers:
            screen.tell(f"    {screen.dim('callers: ' + ', '.join(callers))}")
    places = [item for item in (read_first.get("places") or ()) if isinstance(item, dict)]
    for place in places:
        path = plain(str(place.get("path") or ""), strict=True)
        first = _pos_int(place.get("first"))
        last = _pos_int(place.get("last"))
        if first is not None and last is not None and last != first:
            where = f"{path}:{first}-{last}"
        elif first is not None:
            where = f"{path}:{first}"
        else:
            where = path
        reason = plain(str(place.get("reason") or ""), strict=True)
        side = " (before)" if place.get("side") == "base" else ""
        suffix = f"  {screen.dim(reason + side)}" if (reason or side) else ""
        screen.tell(f"  {where}{suffix}")
    folded = [item for item in (read_first.get("folded") or ()) if isinstance(item, dict)]
    if folded:
        folded_paths = {str(item["path"]) for item in folded if item.get("path")}
        folded_count = len(folded_paths) if folded_paths else len(folded)
        screen.tell(screen.dim(i18n.t("hyg.work._print_read_first", "  {value1} folded", value1=count(folded_count, 'file'))))


def _print_review_notes(screen: Screen, review_data: dict[str, Any]) -> None:
    state = str(review_data.get("state") or "")
    is_stale = review_data.get("is_stale") is True
    meta: list[str] = []
    if agent_id := plain(str(review_data.get("agent_id") or ""), strict=True):
        meta.append(agent_id)
    if state and state != "done":
        meta.append(plain(state, strict=True))
    if is_stale:
        meta.append(hyg_words.REVIEW_STALE)
    heading = screen.bold(hyg_words.REVIEW_NOTES)
    if meta:
        heading += f"  {screen.dim(', '.join(meta))}"
    screen.tell(heading)
    summary = str(review_data.get("summary") or "").strip()
    if summary:
        shown = plain(summary, strict=True)
        if state == "failed":
            shown = screen.bad(shown)
        elif is_stale:
            shown = screen.dim(shown)
        screen.tell(f"  {shown}")
    notes = [item for item in (review_data.get("notes") or ()) if isinstance(item, dict)]
    for note in notes:
        where = _format_location(str(note.get("path") or ""), note.get("line"))
        kind = plain(str(note.get("kind") or ""), strict=True)
        text = plain(str(note.get("text") or ""), strict=True)
        parts = [where]
        if kind:
            parts.append(kind)
        if text:
            parts.append(text)
        line = "  ".join(parts)
        screen.tell(f"  {screen.dim(line) if is_stale else line}")
