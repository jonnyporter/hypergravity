"""What comes after the work of an agent: its checks, clashes, the way into main, the whole
project, and what runs there.

States, lines and steps are those of the apps. The helper makes them, and they are shown as they are."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import errno
import fcntl
import json
import os
import shlex
import subprocess
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

from .. import words
from ..config import get_db_path
from ..lifecycle import lock_path_for
from . import words as hyg_words
from .commands import DONE, FAILED, Desk, follow, place_of
from .follow import proof_of
from .mac import HygProblem, Mac, open_app
from .screen import Screen
from .words import count, one_line, plain, short_path, span, when

_FEW = 5
_MOST_LINES = 12
_MOST_CHECKPOINTS = 15
_MOST_PREVIEW = 20
_MAX_CHECKPOINT_LABEL = 120
_MAX_RESTORE_FILES = 2000
_PROJECT_SUBCOMMANDS = frozenset({"init", "checkpoints", "save", "restore"})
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
    where: list[str] = list(args.where)
    sub = None if args.open else (where[0] if where and where[0] in _PROJECT_SUBCOMMANDS else None)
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
    lock_path = lock_path_for(get_db_path())
    try:
        fd = os.open(lock_path, os.O_RDONLY | os.O_CLOEXEC)
    except FileNotFoundError:
        return
    except OSError:
        await Mac.check_before_edit()
        return
    try:
        # Stale lock files left after a crash carry a pid without holding flock.
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
            async with await Mac.reach(start=False) as mac:
                await mac.get("/api/settings")
            return
        await Mac.check_before_edit()
    finally:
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
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError):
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


def _preview_signature(preview: dict[str, Any]) -> tuple[bool, tuple[tuple[str, str], ...]]:
    items = tuple(
        sorted(
            (str(change.get("path") or ""), str(change.get("kind") or ""))
            for change in (preview.get("changes") or [])
            if isinstance(change, dict)
        )
    )
    return bool(preview.get("branch_moved")), items


def _undo_command(before_id: str, undo_paths: list[str], display_root: Path, *, include_folder: bool) -> str:
    parts = ["hyg", "project", "restore", shlex.quote(plain(before_id, strict=True)), "--undo"]
    if include_folder:
        parts += ["-C", shlex.quote(plain(str(display_root), strict=True))]
    parts += [f"--file={shlex.quote(plain(path, strict=True))}" for path in undo_paths]
    return " ".join(parts)


def _resolve_folder(raw_folder: str | None) -> Path:
    if raw_folder is not None and not raw_folder:
        raise HygProblem('Folder not found: "".')
    shown = plain(raw_folder, strict=True) if raw_folder is not None else "."
    try:
        folder = Path(raw_folder or Path.cwd()).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise HygProblem(f"Folder not found: {shown}{'' if shown.endswith('.') else '.'}") from exc
    if not folder.is_dir():
        clean = plain(str(folder), strict=True)
        raise HygProblem(f"Folder not found: {clean}{'' if clean.endswith('.') else '.'}")
    return folder


def _subcommand_folder(args: argparse.Namespace) -> Path:
    raw = " ".join(args.where[1:]) if len(args.where) > 1 else getattr(args, "folder", None)
    return _resolve_folder(raw)


def project_url(folder: Path) -> str:
    raw = str(folder)
    if not raw.startswith("/") or any(unicodedata.category(ch) == "Cc" for ch in raw):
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
    saved = await desk.mac.post(
        "/api/project/checkpoints", {"label": label}, params={"path": str(folder)}, limit=120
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
    if desk.keyboard is None:
        raise HygProblem("Needs confirmation in a terminal.")
    toplevel, project_root = _git_roots(folder)
    display_root = project_root or folder
    params = {"path": str(folder)}
    files = _rebase_restore_files(folder, toplevel, args.file) if args.file else None
    is_undo = bool(getattr(args, "undo", False))
    base = f"/api/project/checkpoints/{quote(checkpoint_id, safe='')}"
    preview = await desk.mac.post(f"{base}/preview", {"files": files}, params=params, limit=120)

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
        if current.get("branch_moved"):
            lines.append(screen.dim(hyg_words.PROJECT_BRANCH_MOVED))
        screen.say("\n".join(lines), "asked")
        return rest

    while True:
        changes = preview.get("changes") or []
        if not changes:
            if args.json:
                _json(desk, {"files": [], "moved_aside": [], "moved_to": None, "before": None})
            else:
                screen.tell(hyg_words.PROJECT_CHECKPOINT_NO_CHANGES)
            return DONE
        rest = render_preview(preview)
        while True:
            keys = {"y": "yes", "n": "no"}
            if rest:
                keys["v"] = f"view {count(len(rest), 'more file')}"
            prompt = f"{screen.bold(hyg_words.PROJECT_RESTORE_CONFIRM)}  " + "  ".join(
                f"{screen.accent(key)} {screen.dim(label)}" for key, label in keys.items()
            )
            screen.say(prompt, "asked")
            key = await desk.keyboard.key("".join(keys))
            if key == "v":
                screen.say("\n".join(_format_change(screen, change) for change in rest), "asked")
                rest = []
            else:
                break
        if key != "y":
            return FAILED
        latest = await desk.mac.post(f"{base}/preview", {"files": files}, params=params, limit=120)
        if _preview_signature(latest) == _preview_signature(preview):
            break
        preview = latest
        screen.say(hyg_words.PROJECT_PREVIEW_CHANGED, "asked")

    restored = await desk.mac.post(f"{base}/restore", {"files": files, "is_undo": is_undo}, params=params, limit=120)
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
            case "checkpoints":
                return await _checkpoints(desk)
            case "save":
                return await _save_checkpoint(desk)
            case "restore":
                return await _restore_checkpoint(desk, args.where[1])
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
