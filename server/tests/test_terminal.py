"""Tests for `Values.merge`, `Stream.flush_idle`, and the stdlib PTY `TerminalManager`."""

from __future__ import annotations

import asyncio
import base64
import itertools
import os
import subprocess
import time
from pathlib import Path

import pytest
from support.programs import private

from hypergravity_server import platform, words
from hypergravity_server import terminal as terminal_mod
from hypergravity_server.files.hiding import Stream, Values
from hypergravity_server.files.net import set_global_values
from hypergravity_server.git_run import GitProblem
from hypergravity_server.terminal import (
    MAX_EXCERPT_CHARS,
    MAX_LOG_BYTES,
    MAX_TERMINALS_PER_SESSION,
    SECRET_REFRESH_SECONDS,
    NoSuchTerminal,
    TerminalError,
    TerminalManager,
    TooManyTerminals,
    clamp_size,
    decode_input_frame,
    resolve_shell,
)

ON_WINDOWS = os.name == "nt"
GIT_BASH = r"C:\Program Files\Git\bin\bash.exe"
KEY = "sk_live_51HabcXYZ0123456789qrst"
UNLISTED_TOKEN = "ghp_UnlistedSecretToken1234567890"


def _values_with(name: str, value: str, path: str = ".env") -> Values:
    vals = Values()
    vals.learn(path, f"{name}={value}\n")
    return vals


async def _collect_until(
    queue: asyncio.Queue[dict[str, object]],
    predicate: object,
    *,
    timeout: float = 5.0,
) -> tuple[str, int | None]:
    chunks: list[str] = []
    exit_code: int | None = None
    # A console and the shell of Git take their time on Windows, most of all beside other work.
    deadline = time.monotonic() + (max(timeout, 90) if ON_WINDOWS else timeout)
    while time.monotonic() < deadline:
        left = deadline - time.monotonic()
        try:
            frame = await asyncio.wait_for(queue.get(), max(0.01, left))
        except TimeoutError:
            break
        if frame["type"] == "output":
            chunks.append(base64.b64decode(str(frame["data"])).decode("utf-8", errors="replace"))
        elif frame["type"] == "exit":
            raw_code = frame.get("code")
            exit_code = raw_code if isinstance(raw_code, int) else None
        text = "".join(chunks)
        if callable(predicate) and predicate(text, exit_code):
            return text, exit_code
    raise AssertionError(f"Timed out waiting for PTY output. Got: {''.join(chunks)!r}, exit={exit_code!r}")


# --- Values.merge and Stream.flush_idle ---


def test_values_merge_keeps_existing_names_and_prefers_longest() -> None:
    short = "sk_live_1234567890ab"
    longer = "sk_live_1234567890ab_EXTRA"
    primary = _values_with("PRIMARY", short)
    extra = _values_with("CONFLICT", short)
    extra.learn(".env.global", f"LONGER={longer}\n")

    primary.merge(extra)
    primary.merge(primary)
    primary.merge(Values())

    assert primary.out_of(short) == "(hidden: PRIMARY)"
    assert primary.out_of(longer) == "(hidden: LONGER)"
    assert extra.out_of(longer) == "(hidden: LONGER)"
    assert extra.out_of(short) == "(hidden: CONFLICT)"


def test_stream_flush_idle_echoes_short_prefixes_and_masks_long_ones() -> None:
    vals = _values_with("STRIPE_KEY", KEY)

    short_stream = Stream(vals)
    assert short_stream.flush_idle() == ""
    assert short_stream.next("s") == ""
    assert short_stream.flush_idle() == "s"
    assert short_stream.flush_idle() == ""

    eleven_stream = Stream(vals)
    assert eleven_stream.next(KEY[:11]) == ""
    assert eleven_stream.flush_idle() == KEY[:11]

    exact_stream = Stream(vals)
    assert exact_stream.next(KEY[:12]) == ""
    assert exact_stream.flush_idle() == "(hidden: STRIPE_KEY)"
    assert exact_stream.flush_idle() == ""
    assert exact_stream.next(KEY[12:] + " ok") == " ok"

    split_stream = Stream(vals)
    assert split_stream.next("prefix " + KEY[:20]) == "prefix "
    assert split_stream.flush_idle() == "(hidden: STRIPE_KEY)"
    assert split_stream.next(KEY[20:25]) == ""
    assert split_stream.flush_idle() == ""
    assert split_stream.next(KEY[25:] + "\n") == "\n"

    unrelated_stream = Stream(vals)
    assert unrelated_stream.next(KEY[:15]) == ""
    assert unrelated_stream.flush_idle() == "(hidden: STRIPE_KEY)"
    assert unrelated_stream.next("ls\r\n") == "ls\r\n"


def test_interrupted_secret_stays_hidden_across_terminal_reads() -> None:
    vals = _values_with("STRIPE_KEY", KEY)
    warning = "sleep: Operation not permitted\r\n"
    for cut in range(1, len(KEY[15:])):
        stream = Stream(vals)
        assert stream.next(KEY[:15]) == ""
        assert stream.flush_idle() == "(hidden: STRIPE_KEY)"
        out = stream.next(warning[:5]) + stream.next(warning[5:] + KEY[15 : 15 + cut])
        out += stream.next(KEY[15 + cut :] + "\r\n") + stream.rest()
        assert out == warning + "\r\n"


def test_stream_flush_idle_handles_overlapping_secret_tails_and_rest_resets() -> None:
    first = "sk_live_51HabcXYZ_END"
    second = "sk_live_51HabcXYZ_END_EXTRA"
    vals = _values_with("ONE", first)
    vals.learn(".env", f"TWO={second}\n")

    stream = Stream(vals)
    assert stream.next("sk_live_51HabcXYZ") == ""
    assert stream.flush_idle() == "(hidden: TWO)"
    assert stream.next("_END") == ""
    assert stream.next("_EXTRA!") == "!"

    stream2 = Stream(vals)
    assert stream2.next("sk_live_51HabcXYZ") == ""
    assert stream2.flush_idle() == "(hidden: TWO)"
    assert stream2.next("_END") == ""
    assert stream2.next("\n") == "\n"

    stream3 = Stream(vals)
    assert stream3.next("sk_live_51HabcXYZ") == ""
    assert stream3.rest() == "(hidden: TWO)"
    assert stream3.next("_END_EXTRA") == "_END_EXTRA"


def test_stream_flush_idle_strips_diverging_masked_tail() -> None:
    secret = "sk_live_51HabcXYZ0123456789qrstuvwxyz"
    vals = _values_with("API_KEY", secret)

    stream = Stream(vals)
    assert stream.next(secret[:12]) == ""
    assert stream.flush_idle() == "(hidden: API_KEY)"
    assert stream.next(secret[12:-1] + "\n") == "\n"

    short_diverge = Stream(vals)
    assert short_diverge.next(secret[:12]) == ""
    assert short_diverge.flush_idle() == "(hidden: API_KEY)"
    assert short_diverge.next(secret[12:16] + "\n") == secret[12:16] + "\n"

    first = "sk_live_51HabcXYZ_END"
    second = "sk_live_51HabcXYZ_END_EXTRA"
    overlap = _values_with("ONE", first)
    overlap.learn(".env", f"TWO={second}\n")
    ov_stream = Stream(overlap)
    assert ov_stream.next("sk_live_51HabcXYZ") == ""
    assert ov_stream.flush_idle() == "(hidden: TWO)"
    assert ov_stream.next("_END_EXTR!") == "!"


# --- TerminalManager PTY behavior ---


@pytest.fixture
def pty_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    home = tmp_path / "home"
    home.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    copy = tmp_path / "copy"
    copy.mkdir()
    monkeypatch.setenv("HOME", str(home))
    # What these tests type is for a shell as on the Mac. Git brings one to Windows.
    monkeypatch.setenv("SHELL", GIT_BASH if ON_WINDOWS else "/bin/sh")
    monkeypatch.setenv("HYPERGRAVITY_TOKEN", "hg-secret-token-value")
    monkeypatch.setenv("HYPERGRAVITY_CUSTOM_SECRET", "hg-custom-secret")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("PS1", "> ")
    set_global_values(None)
    return copy, project, tmp_path / "logs"


@pytest.fixture(autouse=True)
def reset_global_secrets() -> object:
    yield
    set_global_values(None)


def test_shell_resolution_and_size_clamping(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHELL", str(tmp_path / "missing-shell"))
    if ON_WINDOWS:
        assert Path(resolve_shell()).name in ("pwsh.exe", "powershell.exe")
        assert Path(resolve_shell(GIT_BASH)) == Path(GIT_BASH)
    else:
        assert resolve_shell() in ("/bin/zsh", "/bin/sh")
        assert resolve_shell("/bin/sh") == "/bin/sh"
    assert clamp_size(0, -5) == (1, 1)
    assert clamp_size(9999, 9999) == (500, 200)
    assert decode_input_frame(base64.b64encode(b"hi").decode("ascii")) == b"hi"


async def _prepare_quiet_shell(term: object, queue: asyncio.Queue[dict[str, object]]) -> None:
    """Disable PTY echo and wait until a formatted marker confirms `stty -echo` ran."""
    term.write(b"stty -echo\nprintf 'RDY_%s\\n' 1\n")  # type: ignore[attr-defined]
    await _collect_until(queue, lambda text, _c: "RDY_1" in text)
    while not queue.empty():
        queue.get_nowait()


async def test_pty_env_resize_alt_screen_and_exit(pty_env: tuple[Path, Path, Path]) -> None:
    copy, project, logs = pty_env
    manager = TerminalManager(logs_dir=logs)
    try:
        term = await manager.create("s1", copy, project_root=project, cols=80, rows=24)
        queue = term.subscribe()

        assert private(term.log_path, 0o600)
        assert private(term.log_path.parent)
        assert term.info().is_history is False

        await _prepare_quiet_shell(term, queue)
        term.resize(120, 35)
        term.write(
            b"printf 'ROOT=%s|WT=%s|TOK=%s|CC=%s\\n' "
            b"\"$T3CODE_PROJECT_ROOT\" \"$T3CODE_WORKTREE_PATH\" "
            b"\"${HYPERGRAVITY_TOKEN-unset}\" \"${CLAUDECODE-unset}\"\n"
            b"stty size\n"
            b"printf '\\033[?1049h\\033[31mALT_OK\\033[0m\\033[?1049l\\n'\n"
            b"exit 7\n"
        )
        output, exit_code = await _collect_until(queue, lambda _t, code: code is not None)
        assert exit_code == 7
        assert f"ROOT={project.resolve()}|WT={copy.resolve()}|TOK=unset|CC=unset" in output
        assert "35 120" in output
        assert "\x1b[?1049h\x1b[31mALT_OK\x1b[0m\x1b[?1049l" in output

        log_bytes = await manager.read_log(term.id)
        assert b"\x1b[?1049h\x1b[31mALT_OK\x1b[0m\x1b[?1049l" in log_bytes
        assert term.info().status == "exited"
        assert term.info().exit_code == 7
        assert term.info().is_history is True
    finally:
        await manager.close_all()


async def test_pty_idle_echo_and_split_secret_scrubbing(pty_env: tuple[Path, Path, Path]) -> None:
    copy, project, logs = pty_env
    (project / ".env").write_text(f"STRIPE_KEY={KEY}\n")
    secret_file = copy / "val.txt"
    secret_file.write_text(KEY)

    manager = TerminalManager(logs_dir=logs)
    try:
        term = await manager.create("s1", copy, project_root=project)
        queue = term.subscribe()

        await _prepare_quiet_shell(term, queue)
        # Flush a single byte matching the secret prefix after ~150 ms without waiting for a newline.
        term.write(b"printf 's'; sleep 0.6; printf 'DONE_%s\\n' 1\n")
        t0 = time.monotonic()
        echoed, _ = await _collect_until(queue, lambda text, _c: "s" in text and "DONE_1" not in text)
        assert "s" in echoed
        assert time.monotonic() - t0 < 0.55
        await _collect_until(queue, lambda text, _c: "DONE_1" in text)

        # Print >= _BEGINNING bytes, pause past 150 ms, then print the remainder.
        term.write(
            b"dd if=val.txt bs=1 count=15 2>/dev/null; sleep 0.35; "
            b"dd if=val.txt bs=1 skip=15 2>/dev/null; printf '\\nDONE_%s\\n' 2\n"
        )
        out, _ = await _collect_until(queue, lambda text, _c: "DONE_2" in text)
        assert "(hidden: STRIPE_KEY)" in out
        assert KEY[:15] not in out
        assert KEY[15:] not in out
        assert KEY not in out

        raw_log = term.log_path.read_text(encoding="utf-8")
        assert "(hidden: STRIPE_KEY)" in raw_log
        assert KEY[:15] not in raw_log
        assert KEY[15:] not in raw_log
    finally:
        await manager.close_all()


async def test_pty_refreshes_rotated_and_global_secrets(pty_env: tuple[Path, Path, Path]) -> None:
    assert SECRET_REFRESH_SECONDS == 2.0
    copy, project, logs = pty_env
    (project / ".env").write_text("OLD_KEY=old_live_111111111111111\n")
    rotated = "rot_live_999888777666555"
    global_secret = "glob_live_444333222111000"

    manager = TerminalManager(logs_dir=logs, secret_refresh_seconds=0.1)
    try:
        term = await manager.create("s1", copy, project_root=project)
        queue = term.subscribe()
        await _prepare_quiet_shell(term, queue)

        (project / ".env").write_text(f"ROTATED_KEY={rotated}\n")
        set_global_values(_values_with("GLOBAL_KEY", global_secret, ".env.global"))
        await asyncio.sleep(0.15)

        term.write(b"cat ../project/.env; printf '%s\\n' '" + global_secret.encode() + b"'; printf 'END_%s\\n' MARK\n")
        out, _ = await _collect_until(queue, lambda text, _c: "END_MARK" in text)
        assert "(hidden: ROTATED_KEY)" in out
        assert "(hidden: GLOBAL_KEY)" in out
        assert rotated not in out
        assert global_secret not in out
    finally:
        await manager.close_all()


async def test_log_ring_cap_and_mode_0600(pty_env: tuple[Path, Path, Path]) -> None:
    copy, project, logs = pty_env
    manager = TerminalManager(logs_dir=logs, max_log_bytes=MAX_LOG_BYTES)
    try:
        term = await manager.create("s1", copy, project_root=project)
        queue = term.subscribe()
        await _prepare_quiet_shell(term, queue)
        term.write(
            b"printf 'HEAD_%s\\n' MARKER\n"
            b"awk 'BEGIN { line=\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\"; "
            b"for (i=0; i<36000; i++) print line }'\n"
            b"printf 'TAIL_%s\\n' MARKER\n"
        )
        await _collect_until(queue, lambda text, _c: "TAIL_MARKER" in text, timeout=15.0)
        size = term.log_path.stat().st_size
        assert size <= MAX_LOG_BYTES
        assert private(term.log_path, 0o600)
        raw = term.log_path.read_bytes()
        assert b"TAIL_MARKER" in raw
        assert b"HEAD_MARKER" not in raw

        # Ensure UTF-8 multibyte character is never split at the tail boundary.
        term._append_log(("é" * 500).encode("utf-8"))
        tail = await manager.read_log(term.id, tail_bytes=5)
        tail.decode("utf-8")
    finally:
        await manager.close_all()


async def test_per_session_cap_of_twelve(pty_env: tuple[Path, Path, Path]) -> None:
    copy, project, logs = pty_env
    manager = TerminalManager(logs_dir=logs)
    try:
        created = [await manager.create("s1", copy, project_root=project) for _ in range(MAX_TERMINALS_PER_SESSION)]
        with pytest.raises(TooManyTerminals, match=words.TOO_MANY_TERMINALS):
            await manager.create("s1", copy, project_root=project)

        other = await manager.create("s2", copy, project_root=project)
        assert other.status == "running"

        await manager.delete(created[0].id, keep_log=False)
        replacement = await manager.create("s1", copy, project_root=project)
        assert replacement.status == "running"
    finally:
        await manager.close_all()


async def test_close_session_and_close_all_logs(pty_env: tuple[Path, Path, Path]) -> None:
    copy, project, logs = pty_env
    manager = TerminalManager(logs_dir=logs)
    t1 = await manager.create("s1", copy, project_root=project)
    t2 = await manager.create("s2", copy, project_root=project)
    pid_file = copy / "bg.pid"
    q1 = t1.subscribe()
    q2 = t2.subscribe()
    await _prepare_quiet_shell(t1, q1)
    # Keep default job control enabled so SIGHUP propagation and child job cleanup are exercised.
    number = b"cat /proc/$!/winpid" if ON_WINDOWS else b"echo $!"
    t1.write(b"sleep 60 & " + number + b" > bg.pid; printf 'BG_%s\\n' READY\n")
    await _collect_until(q1, lambda text, _c: "BG_READY" in text)
    bg_pid = int(pid_file.read_text().strip())

    await _prepare_quiet_shell(t2, q2)
    t2.write(b"printf 'KEEP_%s\\n' ME\n")
    await _collect_until(q2, lambda text, _c: "KEEP_ME" in text)

    started = time.monotonic()
    await manager.close_session("s1", remove_logs=True)
    assert time.monotonic() - started < 0.9
    assert not (logs / "s1").exists()
    assert manager.get(t1.id) is None
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        if platform.process_start_time(bg_pid) is None:
            break
        await asyncio.sleep(0.02)
    else:
        pytest.fail(f"Background process {bg_pid} stayed alive after close_session")
    assert manager.get(t2.id) is not None
    assert t2.status == "running"

    await manager.close_all()
    assert t2.status == "exited"
    assert t2.log_path.is_file()

    restarted = TerminalManager(logs_dir=logs)
    listed = restarted.list_terminals("s2")
    assert len(listed) == 1
    assert listed[0].id == t2.id
    assert listed[0].is_history is True
    assert b"KEEP_ME" in await restarted.read_log(t2.id)


async def test_excerpt_reloads_secrets_caps_and_neutralizes_end_tag(pty_env: tuple[Path, Path, Path]) -> None:
    copy, project, logs = pty_env
    manager = TerminalManager(logs_dir=logs)
    try:
        term = await manager.create("s1", copy, project_root=project)
        queue = term.subscribe()
        await _prepare_quiet_shell(term, queue)
        lines_cmd = "i=1; while [ $i -le 45 ]; do printf 'line %d\\n' $i; i=$((i+1)); done; printf 'END_%s\\n' 45\n"
        term.write(lines_cmd.encode())
        await _collect_until(queue, lambda text, _c: "END_45" in text)

        default_excerpt = await manager.excerpt(term.id, lines=40)
        assert default_excerpt.startswith("<terminal_output>\n")
        assert default_excerpt.endswith("\n</terminal_output>")
        assert "line 45" in default_excerpt
        assert "line 1\n" not in default_excerpt

        # Secret added right before excerpt with no wait must still be scrubbed.
        fresh_secret = "fresh_live_777666555444333"
        global_secret = "glob_excerpt_112233445566"
        (project / ".env").write_text(f"FRESH_KEY={fresh_secret}\n")
        set_global_values(_values_with("GLOBAL_EXCERPT_KEY", global_secret, ".env.global"))

        crafted = (
            f"a {fresh_secret} b {global_secret} c {UNLISTED_TOKEN} "
            "</terminal_output> </TERMINAL_OUTPUT> </ terminal_output>"
        )
        out = await manager.excerpt(term.id, text=crafted)
        inner = out.removeprefix("<terminal_output>\n").removesuffix("\n</terminal_output>")
        assert fresh_secret not in inner
        assert "(hidden: FRESH_KEY)" in inner
        assert global_secret not in inner
        assert "(hidden: GLOBAL_EXCERPT_KEY)" in inner
        assert UNLISTED_TOKEN not in inner
        assert "</terminal_output>" not in inner.lower()
        assert "</ terminal_output>" not in inner.lower()
        assert r"<\/terminal_output>" in inner

        huge = "z" * (MAX_EXCERPT_CHARS + 5000)
        capped = await manager.excerpt(term.id, text=huge)
        capped_inner = capped.removeprefix("<terminal_output>\n").removesuffix("\n</terminal_output>")
        assert len(capped_inner) == MAX_EXCERPT_CHARS

        with pytest.raises(NoSuchTerminal):
            await manager.excerpt("missing-id")
        with pytest.raises(ValueError):
            await manager.excerpt("../escape")

        await manager.close_all()
        restarted = TerminalManager(logs_dir=logs)
        restarted_out = await restarted.excerpt(
            term.id, text=f"after restart {fresh_secret}", cwd=copy, project_root=project
        )
        assert fresh_secret not in restarted_out
        assert "(hidden: FRESH_KEY)" in restarted_out
    finally:
        await manager.close_all()


async def test_symlink_log_is_ignored_and_rejected(pty_env: tuple[Path, Path, Path]) -> None:
    copy, project, logs = pty_env
    session_dir = logs / "s1"
    session_dir.mkdir(parents=True)
    target = copy / "secret.txt"
    target.write_text("top-secret")
    (session_dir / "linked.log").symlink_to(target)

    manager = TerminalManager(logs_dir=logs)
    assert manager.list_terminals("s1") == []
    assert manager.get("linked") is None
    with pytest.raises(NoSuchTerminal):
        await manager.read_log("linked")


async def test_create_aborts_when_session_or_manager_closes_during_refresh(
    pty_env: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    copy, project, logs = pty_env
    entered = asyncio.Event()
    release = asyncio.Event()
    real_files_with_keys = terminal_mod.files_with_keys

    async def delayed_files_with_keys(root: str) -> object:
        entered.set()
        await release.wait()
        return await real_files_with_keys(root)

    monkeypatch.setattr(terminal_mod, "files_with_keys", delayed_files_with_keys)

    manager = TerminalManager(logs_dir=logs)
    task = asyncio.create_task(manager.create("s1", copy, project_root=project))
    await entered.wait()
    await manager.close_session("s1", remove_logs=True)
    release.set()
    with pytest.raises(TerminalError):
        await task
    assert not (logs / "s1").exists()
    assert manager.list_terminals("s1") == []

    entered.clear()
    release.clear()
    task2 = asyncio.create_task(manager.create("s2", copy, project_root=project))
    await entered.wait()
    await manager.close_all()
    release.set()
    with pytest.raises(TerminalError):
        await task2
    assert not (logs / "s2").exists()
    assert manager.list_terminals("s2") == []


async def test_secret_discovery_toplevel_git_problem_and_new_subdir(
    pty_env: tuple[Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy, project, logs = pty_env
    repo = tmp_path / "repo"
    web = repo / "apps" / "web"
    api = repo / "apps" / "api"
    web.mkdir(parents=True)
    api.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    root_secret = "root_repo_key_111222333444"
    api_secret = "api_sib_key_555666777888"
    (repo / ".env").write_text(f"ROOT_KEY={root_secret}\n")
    (api / ".env").write_text(f"API_KEY={api_secret}\n")

    manager = TerminalManager(logs_dir=logs, secret_refresh_seconds=0.1)
    try:
        term = await manager.create("s1", web)
        queue = term.subscribe()
        await _prepare_quiet_shell(term, queue)
        term.write(b"cat ../../.env ../api/.env; printf 'TOP_%s\\n' DONE\n")
        out, _ = await _collect_until(queue, lambda text, _c: "TOP_DONE" in text)
        assert "(hidden: ROOT_KEY)" in out
        assert "(hidden: API_KEY)" in out
        assert root_secret not in out
        assert api_secret not in out

        # A brand-new subdir `.env` created after spawn must be loaded before emitting the chunk.
        sub_dir = web / "sub"
        sub_dir.mkdir()
        sub_secret = "sub_fresh_key_999000111222"
        (sub_dir / ".env").write_text(f"SUB_KEY={sub_secret}\n")
        await asyncio.sleep(0.15)
        term.write(b"cat sub/.env; printf 'SUB_%s\\n' DONE\n")
        sub_out, _ = await _collect_until(queue, lambda text, _c: "SUB_DONE" in text)
        assert "(hidden: SUB_KEY)" in sub_out
        assert sub_secret not in sub_out

        # A Git timeout must not abort refresh or skip known folders.
        rotated_secret = "rot_after_timeout_333444555"
        (repo / ".env").write_text(f"ROT_KEY={rotated_secret}\n")

        async def failing_files_with_keys(_root: str) -> object:
            raise GitProblem("git timed out")

        monkeypatch.setattr(terminal_mod, "files_with_keys", failing_files_with_keys)
        out_excerpt = await manager.excerpt(term.id, text=f"value {rotated_secret}")
        assert rotated_secret not in out_excerpt
        assert "(hidden: ROT_KEY)" in out_excerpt
    finally:
        await manager.close_all()


async def test_log_compacts_to_watermark_and_avoids_per_chunk_rewrite(
    pty_env: tuple[Path, Path, Path]
) -> None:
    copy, project, logs = pty_env
    manager = TerminalManager(logs_dir=logs, max_log_bytes=1024)
    try:
        term = await manager.create("s1", copy, project_root=project)
        term._append_log(b"a" * 1100)
        size_after_compact = term.log_path.stat().st_size
        assert size_after_compact <= 768
        ino = term.log_path.stat().st_ino
        term._append_log(b"b" * 100)
        assert term.log_path.stat().st_ino == ino
        assert term.log_path.stat().st_size == size_after_compact + 100
    finally:
        await manager.close_all()


@pytest.mark.skipif(not ON_WINDOWS, reason="The console of Windows")
async def test_console_of_windows(pty_env: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """PowerShell is what a person gets there. A build that says much must not wait for whoever reads it."""
    copy, project, logs = pty_env
    monkeypatch.delenv("SHELL")
    manager = TerminalManager(logs_dir=logs)
    try:
        term = await manager.create("s1", copy, project_root=project)
        queue = term.subscribe()
        await _collect_until(queue, lambda text, _c: "PS " in text)
        term.write(b"\"ROOT=$env:T3CODE_PROJECT_ROOT|TOK=$env:HYPERGRAVITY_TOKEN|APP=$env:APPDATA|\"\r")
        told, _ = await _collect_until(queue, lambda text, _c: "ROOT=C" in text and "|\r\n" in text)
        plain = told.replace("\r\n", "")
        assert f"ROOT={project.resolve()}|TOK=|APP={os.environ['APPDATA']}|" in plain
        term.write(b"foreach ($i in 1..15000) { 'x' * 60 }; 'TAIL_' + 'MARKER'\r")
        pieces = itertools.count()
        await _collect_until(queue, lambda text, _c: next(pieces) < 0 or "TAIL_MARKER" in text)
        # As it comes from the console it would be 24,000 pieces and take ten times as long, whatever else goes on here.
        assert next(pieces) < 8000
        term.write(b"exit 7\r")
        _, code = await _collect_until(queue, lambda _t, code: code is not None)
        assert code == 7
    finally:
        await manager.close_all()


@pytest.mark.skipif(not ON_WINDOWS, reason="The console of Windows")
async def test_console_that_never_starts_leaves_no_folder(pty_env: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    copy, _, logs = pty_env
    logs.mkdir(exist_ok=True)
    made: list[Path] = []

    def fail(self: terminal_mod.TerminalSession, *_: object) -> None:
        made.append(Path(self.cwd))
        raise terminal_mod.TerminalError("no console")

    monkeypatch.setattr(terminal_mod.TerminalSession, "_spawn_conpty", fail)
    with pytest.raises(terminal_mod.TerminalError):
        terminal_mod.TerminalSession(
            terminal_id="t1", session_id="s1", cwd=str(copy), project_root=None, title="Install", cols=80, rows=24,
            log_path=logs / "t1.log", shell_path="powershell.exe", setup_command="npm ci",
            tracker=terminal_mod._SecretTracker([]), loop=asyncio.get_running_loop(),
        )  # fmt: skip
    assert made and not made[0].exists()


@pytest.mark.skipif(ON_WINDOWS, reason="Windows has no poll")
async def test_reader_poll_error_triggers_eof_instead_of_hanging(
    pty_env: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    copy, project, logs = pty_env

    class FailingPoller:
        def register(self, _fd: int, _events: int) -> None:
            pass

        def modify(self, _fd: int, _events: int) -> None:
            pass

        def poll(self) -> list[tuple[int, int]]:
            raise OSError("poll failed")

    monkeypatch.setattr(terminal_mod.select, "poll", FailingPoller)
    manager = TerminalManager(logs_dir=logs)
    try:
        term = await manager.create("s1", copy, project_root=project)
        queue = term.subscribe()
        await _collect_until(queue, lambda _t, code: code is not None or term.status == "exited")
        assert term.status == "exited"
    finally:
        await manager.close_all()


async def test_excerpt_preserves_lines_with_bare_carriage_returns(
    pty_env: tuple[Path, Path, Path]
) -> None:
    copy, project, logs = pty_env
    manager = TerminalManager(logs_dir=logs)
    try:
        term = await manager.create("s1", copy, project_root=project)
        await manager.close_all()
        normal = "".join(f"normal {n}\r\n" for n in range(1, 31))
        progress = "\r".join(f"{p}%" for p in range(40)) + "\n"
        term.log_path.write_bytes((normal + progress).encode("utf-8"))
        out = await manager.excerpt(term.id, lines=40)
        inner = out.removeprefix("<terminal_output>\n").removesuffix("\n</terminal_output>")
        assert "normal 1" in inner
        assert "normal 30" in inner
        assert len(inner.split("\n")) == 31
        assert "0%\r1%" in inner
    finally:
        await manager.close_all()
