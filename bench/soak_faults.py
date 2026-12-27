"""Repeatable interruptions. Stops and clocks apply only to children of the fixture."""

from __future__ import annotations

import asyncio
import errno
import io
import json
import os
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

from soak_home import SERVER, Home, until
from soak_meter import descendants, process


def instruments(case: str) -> None:
    """Installed by the isolated helper, never by an app."""
    from hypergravity_server import db, disk_space, git_merge, git_run

    root = Path.home()
    armed, stopped = root / "armed", root / "stopped"

    def freeze() -> None:
        armed.unlink()
        stopped.touch()
        os.kill(os.getpid(), signal.SIGSTOP)

    if case in ("write", "disk"):
        configure = db.Database._configure_conn
        count = 0
        lock = threading.Lock()

        def trace(sql: str) -> None:
            nonlocal count
            if not armed.exists() or not sql.lstrip().upper().startswith(("UPDATE ", "INSERT ", "DELETE ", "COMMIT")):
                return
            with lock:
                if armed.exists():
                    count += 1
                    if count == int(armed.read_text()):
                        (root / "write").write_text(sql.split()[0])
                        freeze()

        async def watch(self: db.Database, conn: Any, *args: Any, **kw: Any) -> None:
            await configure(self, conn, *args, **kw)
            if case == "write":
                await conn.set_trace_callback(trace)
            elif armed.exists() and armed.read_text() == "0":
                await conn.execute("PRAGMA max_page_count=1")

        db.Database._configure_conn = watch
        if case == "disk":
            free = disk_space.free_bytes
            classify = disk_space.is_disk_full_error

            def full(exc: BaseException, path: Path | None = None) -> bool:
                if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                    (root / "full").touch()
                return classify(exc, path)

            disk_space.is_disk_full_error = full
            disk_space.free_bytes = lambda path=None: int(armed.read_text()) if armed.exists() else free(path)

    if case in ("before", "after"):
        put = git_merge.put_into

        async def landing(*args: Any, **kw: Any) -> Any:
            if case == "before" and armed.exists():
                freeze()
            result = await put(*args, **kw)
            if case == "after" and armed.exists():
                freeze()
            return result

        git_merge.put_into = landing

    if case == "sleep":
        real = time.time
        advance = 0

        class Wall(datetime):
            @classmethod
            def now(cls, tz: Any = None) -> datetime:
                return datetime.fromtimestamp(real() + advance, tz)

        def wake(*_: Any) -> None:
            nonlocal advance
            advance, zone = json.loads((root / "clock").read_text())
            os.environ["TZ"] = zone
            time.tzset()
            (root / "changed").touch()

        db.datetime = Wall
        time.time = lambda: real() + advance
        signal.signal(signal.SIGUSR1, wake)

    if case in ("network", "receipt"):
        from hypergravity_server.delivery import Delivery

        status = Delivery.status

        async def receipt(self: Delivery, conn: Any, sid: str) -> dict[str, Any]:
            result = await status(self, conn, sid)
            if self.content and result["state"] == "sent":
                if case == "receipt":
                    if armed.exists():
                        freeze()
                    return result
                # Give Swift time to tear down the live channel while this reply is outstanding.
                pending = root / "receipt"
                pending.touch()
                async with asyncio.timeout(5):
                    while pending.exists():
                        await asyncio.sleep(.01)
            return result

        Delivery.status = receipt

    if case == "git":
        async def path() -> str:
            return str(root / "tools")

        git_run.search_path = path


def view(h: Home, sid: str) -> dict[str, Any]:
    detail = h.detail(sid)
    work = detail["session"]["work"]
    assert work["state"] in ("needs_you", "ready", "working", "done") and work["why"] and work["line"]
    print(work["state"], work["why"], work["line"][:130], flush=True)
    return detail


def complete(h: Home, sid: str, text: str) -> dict[str, Any]:
    until(lambda: not h.detail(sid)["is_active"])
    detail = view(h, sid)
    assert [row["content"] for row in detail["messages"] if row["role"] == "user"].count(text) == 1
    return detail


@contextmanager
def interrupted(h: Home, trigger: Callable[[], Any], *, both: bool = False, at: int = 1) -> Iterator[None]:
    (h.root / "armed").write_text(str(at))
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(trigger)
        try:
            def reached() -> bool:
                if result.done():
                    result.result()
                return (h.root / "stopped").is_file()
            until(reached, 12)
            children = descendants(h.helper.pid)
            if both:
                engine, = (pid for pid, p in children.items() if p.name.startswith("hypergravity"))
                os.kill(engine, signal.SIGKILL)
            yield
        finally:
            h.helper.kill()
            assert h.helper.wait(4) == -signal.SIGKILL
        with suppress(httpx.TransportError):
            result.result()

        def gone() -> bool:
            return not any((p := process(pid)) and p.born == child.born for pid, child in children.items())
        until(gone, 5)


def write(h: Home, project: Path, at: int) -> None:
    text = "Send this once"
    with h.running():
        sid = h.new(project, "Receipt")["id"]
        address = h.detail(sid)["delivery"]
        body = {**address, "written_at": time.time(), "content": text, "id": str(uuid4())}

        def deliver() -> dict[str, Any]:
            return h.call("POST", f"sessions/{sid}/outbox", json=body)

        with interrupted(h, deliver, at=at):
            if h.env["SOAK_CASE"] == "write":
                print("stopped before SQL", at, (h.root / "write").read_text())
    with h.running():
        receipt = deliver()
        assert receipt["state"] == "sent" and deliver() == receipt
        saved = complete(h, sid, text)
        assert [m["id"] for m in saved["messages"] if m["role"] == "user"] == [receipt["message_id"]]
        work = saved["session"]["work"]
        if work["state"] == "needs_you":
            assert work["why"] == "failed" and work["next"]["do"] == "go_on"
            h.call("POST", f"sessions/{sid}/do", json={"do": "go_on", "why": work["why"]})
            saved = complete(h, sid, text)
        assert saved["session"]["last_run"]["outcome"] == "completed"
        h.say(sid, "After restart")
        assert complete(h, sid, "After restart")["session"]["last_run"]["outcome"] == "completed"


def landing(h: Home, project: Path, case: str) -> None:
    with h.running():
        copy = h.new(project, "Land once", own_copy=True, auto_approve=True)
        sid = copy["id"]
        h.say(sid, "[write arrived.txt]")
        wanted = (Path(copy["workspace_path"]) / "arrived.txt").read_bytes()
        until(lambda: h.detail(sid)["session"]["work"]["state"] != "working")

        def land() -> Any:
            return h.call("POST", f"sessions/{sid}/land", json={"message": "Keep the lines"})

        with interrupted(h, land, both=True):
            assert (project / "arrived.txt").exists() == (case == "after")
    with h.running():
        state = complete(h, sid, "[write arrived.txt]")["session"]["work"]
        if case == "before":
            assert (Path(copy["workspace_path"]) / "arrived.txt").read_bytes() == wanted
            assert state["why"] == "not_landed"
            land()
        until(lambda: h.detail(sid)["session"]["work"]["why"] == "in_main")
        view(h, sid)
        assert (project / "arrived.txt").read_bytes() == wanted
        assert len(h.git(project, "log", "--format=%H", "--", "arrived.txt").splitlines()) == 1


def ask(h: Home, sid: str) -> str:
    with h.socket(sid) as live:
        live.send(json.dumps({"type": "send_message", "content": "ask"}))
        question, = until(lambda: h.detail(sid)["pending_questions"])
    until(lambda: h.detail(sid)["session"]["work"]["why"] == "question")
    assert view(h, sid)["is_active"]
    return question["id"]


def answer(h: Home, sid: str, question: str) -> None:
    h.call("POST", "questions/" + question, json={"answer": "Blue"})
    assert complete(h, sid, "ask")["session"]["last_run"]["outcome"] == "completed"


def clock(h: Home, hours: int, zone: str) -> Path:
    mark = h.root / "changed"
    mark.unlink(missing_ok=True)
    (h.root / "clock").write_text(json.dumps([hours * 3600, zone]))
    h.helper.send_signal(signal.SIGUSR1)
    return mark


def sleep(h: Home, project: Path) -> None:
    with h.running():
        sid = h.new(project, "Sleep", agent_id="claude")["id"]
        question = ask(h, sid)
        paused = []
        try:
            for pid in [h.helper.pid, *descendants(h.helper.pid)]:
                with suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGSTOP)
                    paused.append(pid)
            time.sleep(.2)
            changed = clock(h, 8, "America/Denver")
        finally:
            for pid in reversed(paused):
                with suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGCONT)
        until(changed.exists)
        answer(h, sid, question)
        h.say(sid, "Awake")
        until(clock(h, 7, "Asia/Tokyo").exists)
        h.say(sid, "Back an hour")
        rows = [m for m in view(h, sid)["messages"] if m["role"] == "user"]
        assert [m["content"] for m in rows] == ["ask", "Awake", "Back an hour"]
        stamps = [datetime.fromisoformat(m["created_at"]).timestamp() for m in rows]
        assert 28800 <= stamps[1] - stamps[0] < 28900 and stamps[2] < stamps[1] - 3500


def moved(h: Home, project: Path, case: str) -> None:
    held = h.root / "new"
    if case == "move":
        held = h.root / "other" / "project"
        held.parent.mkdir()
    with h.running():
        sid = h.new(project, "Moved", agent_id="claude")["id"]
        question = ask(h, sid)
        (project / "note.txt").write_text("A hand edit\n")
        if case == "delete":
            assert project == h.root / "project-1" and not project.is_symlink()
            shutil.copytree(project, held, symlinks=True)
            shutil.rmtree(project)
        else:
            project.rename(held)
        h.call("POST", "questions/" + question, json={"answer": "Blue"})
        assert complete(h, sid, "ask")["session"]["last_run"]["outcome"] == "completed"
        params = {"session": sid, "path": "note.txt"}
        missing = h.client.get("/api/files/open", params=params)
        assert 400 <= missing.status_code < 500 and missing.json()["detail"]
        print(missing.json()["detail"])
        held.rename(project)
        assert (project / "note.txt").read_text() == "A hand edit\n"
        assert h.call("GET", "files/open", params=params)["text"] == "A hand edit\n"
        h.say(sid, "Try again")
        complete(h, sid, "Try again")


def agent(h: Home, project: Path, case: str) -> None:
    def status(wanted: str, version: str = "") -> dict[str, Any]:
        def known() -> Any:
            for info in h.call("GET", "agents", params={"in_view": True})["agents"]:
                if info["id"] == "claude" and info["state"] == wanted:
                    if version and version not in (info.get("version") or ""):
                        continue
                    return info
        if wanted == "signed_out":
            h.call("GET", "agents", params={"again": True})
        return until(known)

    with h.running():
        sid = h.new(project, "Worker", agent_id="claude")["id"]
        status("ready")
        if case == "limit":
            with h.socket(sid) as live:
                live.send(json.dumps({"type": "send_message", "content": "fail"}))
                until(lambda: h.detail(sid)["session"]["last_run"])
            failed = complete(h, sid, "fail")
            assert failed["session"]["last_run"]["outcome"] == "error"
            assert failed["session"]["work"]["why"] == "limit"
        else:
            question = ask(h, sid)
            if case == "signed-out":
                (h.bin / "signed-out-claude").touch()
                assert status("signed_out")["detail"]
            elif case == "removed":
                (h.bin / "claude").unlink()
                assert status("missing")["detail"]
            else:
                (h.bin / "version-claude").write_text("9.9.10")
                h.install("claude")
                print("updated", status("ready", "9.9.10")["version"])
            answer(h, sid, question)
            if case == "removed":
                h.install("claude")
            (h.bin / "signed-out-claude").unlink(missing_ok=True)
            status("ready")
        h.say(sid, "Continue")
        complete(h, sid, "Continue")


def git(h: Home, project: Path) -> None:
    binary = shutil.which("git")
    assert binary
    tools = h.root / "tools"
    tools.mkdir()
    program = tools / "git"
    program.symlink_to(binary)
    with h.running():
        sid = h.new(project, "Git", agent_id="claude")["id"]
        question = ask(h, sid)
        (project / "note.txt").write_text("Changed while away\n")
        # Replace the executable at the same path and prove that the next operation uses it.
        new = tools / "new"
        new.write_text('#!/bin/sh\nprintf x >> "$HOME/updated"\nexec ' + shlex.quote(binary) + ' "$@"\n')
        new.chmod(0o700)
        new.replace(program)
        assert h.new(project, "Updated", own_copy=True)["copy_of"]
        assert (h.root / "updated").stat().st_size > 0
        program.unlink()
        refused = h.client.post("/api/sessions", json={"workspace_path": str(project), "own_copy": True})
        assert refused.status_code == 409 and "Git" in refused.json()["detail"], refused.status_code
        print(refused.json()["detail"])
        answer(h, sid, question)
        program.symlink_to(binary)
        made = h.new(project, "Back", own_copy=True)
        assert made["copy_of"] and (project / "note.txt").read_text() == "Changed while away\n"
        h.say(sid, "Check again")
        complete(h, sid, "Check again")


def disk(h: Home, project: Path, space: Callable[[int | None], None]) -> None:
    with h.running():
        sid = h.new(project, "Storage")["id"]
        space(200_000_000)
        h.say(sid, "Just enough space")
        # Saving the message needs overflow pages even if a few bytes still fit.
        text = "Remember the paragraph. " * 3000
        with h.socket(sid) as live:
            space(0)
            live.send(json.dumps({"type": "send_message", "content": text}))
            end = time.monotonic() + 15
            while True:
                event = json.loads(live.recv(timeout=max(.01, end - time.monotonic())))
                if event["type"] == "error":
                    assert event["status_code"] == 507, event["message"]
                    break
        assert h.client.get("/api/sessions").status_code == 507
        space(None)
        h.call("GET", "sessions")
        paused = view(h, sid)
        work = paused["session"]["work"]
        assert work["state"] == "needs_you" and work["why"] == "stopped"
        assert work["next"]["do"] == "go_on"
        h.call("POST", f"sessions/{sid}/do", json={"do": "go_on", "why": work["why"]})
        saved = complete(h, sid, text)
        assert saved["session"]["last_run"]["outcome"] == "completed"
        # Before begin_run, Go on retries the input. After the insert it adds a continuation.
        sent = [m for m in saved["messages"] if m["role"] == "user"]
        assert [m["content"] for m in sent if not m.get("asked")] == ["Just enough space", text]
        persisted = any(m["content"] == text for m in paused["messages"])
        assert [m["asked"]["do"] for m in sent if m.get("asked")] == (["go_on"] if persisted else [])
        first, resumed = h.model.requests
        assert text not in json.dumps(first["messages"])
        assert sum(json.dumps(m["content"]).count(text) for m in resumed["messages"] if m["role"] == "user") == 1
    with closing(sqlite3.connect(h.db)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def quota(h: Home, project: Path) -> None:
    marker = h.root / "armed"

    def space(value: int | None) -> None:
        if value is None:
            marker.unlink()
            return
        stage = h.root / "space"
        stage.write_text(str(value))
        stage.replace(marker)

    disk(h, project, space)
    assert (h.root / "full").is_file(), "SQLite did not report SQLITE_FULL"


def apfs(h: Home, project: Path) -> None:
    def tool(*args: str | Path) -> None:
        subprocess.run(args, env=h.env, cwd=h.root, check=True, timeout=20)

    help_text = subprocess.run(["diskutil", "image", "create", "blank", "--help"], capture_output=True,
                               env=h.env, cwd=h.root, timeout=10)
    modern = b"ASIF" in help_text.stdout + help_text.stderr
    if modern:
        image = h.root / "year.asif"
        tool("diskutil", "image", "create", "blank", "--size", str(320 << 20), "--volumeName", "YearTest",
             "--format", "ASIF", "--fs", "APFS", image)
    else:
        image = h.root / "year.sparseimage"
        tool("hdiutil", "create", "-size", "320m", "-type", "SPARSE", "-fs", "APFS", "-volname", "YearTest", image)
    # Keep the mount outside the directory that the runner removes recursively.
    mount = Path(tempfile.mkdtemp(prefix="volume-")).resolve()
    try:
        if modern:
            tool("diskutil", "image", "attach", "--nobrowse", "--mountPoint", mount, image)
        else:
            tool("hdiutil", "attach", "-nobrowse", "-noautoopen", "-mountpoint", mount, image)
        if not mount.is_mount() or not 200_000_000 < shutil.disk_usage(mount).total < 400_000_000:
            raise RuntimeError("Expected a small private volume")
        device = mount.stat().st_dev
        h.db = mount / "helper.db"
        h.env["HYPERGRAVITY_DB"] = str(h.db)
        filler = mount / "space"

        def space(target: int | None) -> None:
            if target is None:
                filler.unlink()
                return
            block = bytes(1024 * 1024)
            with filler.open("ab", buffering=0) as f:
                if os.fstat(f.fileno()).st_dev != device or device == h.root.stat().st_dev:
                    raise RuntimeError("Wrong volume")
                while f.tell() < 340_000_000:
                    if target and shutil.disk_usage(mount).free <= target + len(block):
                        break
                    try:
                        if not f.write(block):
                            raise RuntimeError("No progress filling the private image")
                    except OSError as exc:
                        if exc.errno != errno.ENOSPC or target:
                            raise
                        # APFS can report free bytes even when a one-byte append fails.
                        if len(block) == 1:
                            print("ENOSPC at one byte, reported free", shutil.disk_usage(mount).free)
                            return
                        block = block[:4096 if len(block) > 4096 else 1]
            left = shutil.disk_usage(mount).free
            print("volume free", left)
            assert target and target <= left < target + 2 * len(block)

        disk(h, project, space)
    finally:
        if mount.is_mount():
            if modern:
                tool("diskutil", "eject", mount)
            else:
                tool("hdiutil", "detach", mount)
        with suppress(FileNotFoundError):
            mount.rmdir()


def schedule() -> None:
    from hypergravity_server.rules_file import RuleWhen
    from hypergravity_server.rules_schedule import next_scheduled_slot

    for hour, day, zone, expected, kind in (
        ("02:30", "2026-03-08", "America/Denver", "09:00", "gap"),
        ("01:30", "2026-11-01", "America/Denver", "07:30", "fold"),
        ("08:30", "2026-11-01", "Asia/Tokyo", "23:30", None),
    ):
        rule = RuleWhen(kind="schedule", days=("mon", "tue", "wed", "thu", "fri", "sat", "sun"),
                        time=hour, zone=zone)
        slot = next_scheduled_slot(rule, after=datetime.fromisoformat(day).replace(tzinfo=UTC))
        assert slot and slot.dst_kind == kind and slot.at.strftime("%H:%M") == expected
        following = next_scheduled_slot(rule, after=slot.at)
        assert following and following.local.date() > slot.local.date()
        print(zone, hour, slot.slot_key, kind)


def drive(root: Path) -> None:
    from unittest.mock import patch

    from test_local_models import look, make_gguf
    from hypergravity_server.localmodels import find, library

    drive = root / "drive"
    model = make_gguf(drive / "models" / "me" / "x" / "away.gguf")
    data = model.read_bytes()
    lib = look(root)
    lib.add_place(drive / "models")
    assert [entry.id for entry in lib.look()] == ["away"]
    drive.rename(root / "unplugged")

    def missing(path: Path | str) -> str:
        return "Fixture" if Path(path).is_relative_to(drive) else ""

    with patch.object(find, "drive_of", missing), patch.object(library, "drive_of", missing):
        entry, = lib.look()
        assert entry.id == "away" and entry.why == "drive_missing" and entry.line
        print(entry.line)
        lib = look(root)
        assert lib.get("away").why == "drive_missing"
    (root / "unplugged").rename(drive)
    entry, = lib.look()
    assert entry.id == "away" and not entry.why and model.read_bytes() == data


CASES = ("write", "receipt", "before", "after", "sleep", "schedule", "drive", "rename", "move", "delete",
         "git", "replaced", "removed", "signed-out", "limit", "network", "disk", "upgrade")


def releases() -> list[str]:
    def git(*args: str) -> list[str]:
        return subprocess.check_output(["git", *args], cwd=SERVER, text=True, timeout=12).splitlines()

    names = git("tag", "--merged", "HEAD")
    names += git("log", "--format=%H", "-i", "--grep=ship-")
    # The local join mirror has no tags. Also exercise the December device snapshots.
    names += ["fcc08aeb", "ed3dc4d6", "9cccfa71", "181a81c3"]
    return list(dict.fromkeys(git("rev-parse", "--verify", "--end-of-options", n + "^{commit}")[0] for n in names))


def upgrade(h: Home, project: Path, ref: str) -> None:
    old = h.root / "previous"
    archive = subprocess.check_output(["git", "archive", ref, "server/hypergravity_server"],
                                      cwd=SERVER.parent, timeout=12)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(old, filter="data")
    h.env.update(SOAK_CASE="upgrade", PYTHONPATH=str(old / "server"))
    text = f"Keep my words from {ref[:10]}"
    with h.running():
        copy = h.new(project, "Old work", own_copy=True)
        sid = copy["id"]
        note = Path(copy["workspace_path"]) / "note.txt"
        assert note.parent != project
        h.say(sid, text)
        note.write_text("Before the update\n")
        saved = [(m["id"], m["content"]) for m in h.detail(sid)["messages"]]
        token = h.headers.copy()
    h.env.pop("SOAK_CASE")
    h.env["PYTHONPATH"] = str(SERVER)
    with h.running():
        rows = complete(h, sid, text)["messages"]
        assert saved == [(m["id"], m["content"]) for m in rows]
        assert h.headers == token and note.read_text() == "Before the update\n"
        h.say(sid, "After the update")
        complete(h, sid, "After the update")
        assert note.read_text() == "Before the update\n" and (project / "note.txt").read_text() == "first\n"
    with closing(sqlite3.connect(h.db)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def exercise(h: Home, project: Path, case: str, at: int = 2) -> None:
    h.env["SOAK_CASE"] = case
    if case in ("write", "receipt"):
        write(h, project, at)
    elif case in ("before", "after"):
        landing(h, project, case)
    elif case in ("move", "rename", "delete"):
        moved(h, project, case)
    elif case in ("removed", "replaced", "signed-out", "limit"):
        agent(h, project, case)
    elif case == "git":
        git(h, project)
    elif case in ("drive", "schedule"):
        env = {**h.env, "PYTHONPATH": f"{SERVER}:{SERVER / 'tests'}"}
        subprocess.run([sys.executable, __file__, case], env=env, cwd=h.root, check=True, timeout=20)
    elif case == "sleep":
        sleep(h, project)
    elif case == "disk":
        quota(h, project)
    elif case == "apfs":
        apfs(h, project)
    else:
        raise ValueError(case)


if __name__ == "__main__":
    if sys.argv[1] == "drive":
        drive(Path.home())
    else:
        schedule()
