"""Tries the same agent on tasks with and without the project text read ahead.

    python bench/ahead.py <part of the model's folder name> \
        --package <folder of an installed Python package> --out <folder> \
        [--ways today,known] [--tasks a,b] [--most 80000] [--python <program>]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

import httpx
import websockets

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent / "server"
for _folder in (str(SERVER), str(HERE)):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

from ahead_tasks import TASKS, TASKS_BY_NAME, PlantError, Task, plant_all, select_tasks  # noqa: E402
from hypergravity_server.config import new_key  # noqa: E402
from hypergravity_server import project_text  # noqa: E402
from hypergravity_server.localmodels.find import THERE, known_places, read_json  # noqa: E402
from hypergravity_server.localmodels.service import installed  # noqa: E402
from hypergravity_server.starting import remove_folder  # noqa: E402

WAYS = ("today", "known")
DEFAULT_MOST = 80_000
TASK_TIMEOUT = 300.0
WARMUP_TIMEOUT = 600.0
CHECK_TIMEOUT = 60.0
ANSWER_TAIL = 300
DEFAULT_TOKEN = "ahead-bench-token-0001"
_COPY_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".DS_Store")


def parse_ways(raw: str) -> list[str]:
    """Parses a comma-separated subset of `today,known`."""
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    if not parts:
        raise ValueError("at least one way is required")
    unknown = [way for way in parts if way not in WAYS]
    if unknown:
        raise ValueError(f"unknown way(s): {', '.join(unknown)}")
    return list(dict.fromkeys(parts))


def plan_order(task_names: Sequence[str], ways: Sequence[str]) -> list[tuple[str, str]]:
    """Alternates which way goes first across tasks: today first on even tasks, known first on odd."""
    planned: list[tuple[str, str]] = []
    both = set(ways) == set(WAYS)
    for index, name in enumerate(task_names):
        if both:
            pair = ("today", "known") if index % 2 == 0 else ("known", "today")
        else:
            pair = tuple(ways)
        for way in pair:
            planned.append((name, way))
    return planned


def load_results(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def append_result(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        handle.flush()


def finished_pairs(rows: Sequence[dict[str, Any]]) -> set[tuple[str, str]]:
    return {(str(row["way"]), str(row["task"])) for row in rows if "way" in row and "task" in row}


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


def _git(folder: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c", "user.name=Bench",
            "-c", "user.email=bench@localhost",
            "-c", "commit.gpgsign=false",
            "-c", "init.defaultBranch=main",
            *args,
        ],
        cwd=folder,
        env=_git_env(),
        check=True,
        capture_output=True,
        text=True,
    )


def make_project(package_dir: Path, project_dir: Path, tasks: Sequence[Task] = TASKS) -> Path:
    """Copies `package_dir`, adds a README, plants all faults, and commits the Git repository."""
    package_dir = Path(os.path.abspath(package_dir))
    if not package_dir.is_dir():
        raise FileNotFoundError(f"package folder not found: {package_dir}")
    if project_dir.exists():
        remove_folder(project_dir)
    project_dir.mkdir(parents=True)
    pkg_name = package_dir.name
    shutil.copytree(package_dir, project_dir / pkg_name, ignore=_COPY_IGNORE)
    (project_dir / "README.md").write_text(
        f"# {pkg_name}\n\nCopy of the {pkg_name} package for local agent tasks.\n",
        encoding="utf-8",
    )
    # Plant before committing so git diff never gives away where the faults are.
    plant_all(project_dir, tasks)
    _git(project_dir, "init", "-q")
    _git(project_dir, "add", "-A")
    _git(project_dir, "commit", "-qm", "Initial project")
    return project_dir


def prepare_work(project_dir: Path, work_dir: Path, task: Task | None = None) -> Path:
    """Creates a fresh copy of `project_dir` at `work_dir` and places the task check if needed."""
    if work_dir.exists():
        remove_folder(work_dir)
    # Windows keeps the empty folder for as long as the helper watches it.
    is_empty = work_dir.is_dir() and not any(work_dir.iterdir())
    shutil.copytree(project_dir, work_dir, ignore=_COPY_IGNORE, ignore_dangling_symlinks=True, dirs_exist_ok=is_empty)
    if task is not None and task.kind == "fault":
        (work_dir / f"check_{task.name}.py").write_text(task.check, encoding="utf-8")
    return work_dir


def run_check(
    task: Task, work_dir: Path, verify_dir: Path, python: str, answer: str = ""
) -> tuple[bool, str]:
    """Runs `task.check` outside the session on a copy with the check file written anew."""
    if verify_dir.exists():
        remove_folder(verify_dir)
    shutil.copytree(work_dir, verify_dir, ignore=_COPY_IGNORE, ignore_dangling_symlinks=True)
    try:
        check_file = verify_dir / f"check_{task.name}.py"
        check_file.write_text(task.check, encoding="utf-8")
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONSAFEPATH", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["AHEAD_ANSWER"] = answer
        try:
            proc = subprocess.run(
                [python, "-B", str(check_file)],
                cwd=verify_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=CHECK_TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return False, f"check timed out after {CHECK_TIMEOUT:.0f}s"
        output = (proc.stdout + proc.stderr).strip()
        return proc.returncode == 0, output
    finally:
        remove_folder(verify_dir)


def write_python_shim(bin_dir: Path, home_dir: Path, python: str) -> Path:
    """Puts a `python3` wrapper in `bin_dir` and ensures login zsh shells keep it first in PATH."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    home_dir.mkdir(parents=True, exist_ok=True)
    shim = bin_dir / "python3"
    shim.write_text(
        "#!/bin/sh\n"
        "unset PYTHONPATH\n"
        "unset PYTHONSAFEPATH\n"
        "export PYTHONDONTWRITEBYTECODE=1\n"
        f"exec {shlex.quote(python)} \"$@\"\n",
        encoding="utf-8",
    )
    shim.chmod(0o755)
    if sys.platform == "win32":
        # PowerShell takes this one for `python3`, and the one above only counts in a shell of Git.
        (bin_dir / "python3.cmd").write_text(
            "@echo off\nset PYTHONPATH=\nset PYTHONSAFEPATH=\nset PYTHONDONTWRITEBYTECODE=1\n"
            f'"{python}" %*\n',
            encoding="utf-8",
        )
    # `tools.run_command` invokes `/bin/zsh -lc`, where `/etc/zprofile` runs `path_helper`
    # and moves `/usr/bin` ahead of inherited PATH; `.zprofile` runs right after it.
    export_line = f'export PATH={shlex.quote(str(bin_dir))}:"$PATH"\n'
    (home_dir / ".zprofile").write_text(export_line, encoding="utf-8")
    (home_dir / ".zshenv").write_text(export_line, encoding="utf-8")
    return shim


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _seed_models_places(helper_dir: Path, real_home: Path) -> None:
    """Copies known model directories into the isolated helper's models.json on first run."""
    models_file = helper_dir / "models.json"
    if models_file.exists():
        return
    places: list[str] = []
    try:
        places.extend(str(place.folder) for place in known_places(real_home) if place.state == THERE)
    except OSError:
        pass
    hg_dir = real_home / ".hypergravity"
    own_models = hg_dir / "models"
    if own_models.is_dir():
        places.append(str(own_models))
    existing_models = read_json(hg_dir / "models.json")
    for raw in existing_models.get("places") or []:
        if isinstance(raw, str) and Path(raw).is_dir():
            places.append(raw)
    settings = existing_models.get("settings")
    if isinstance(settings, dict):
        chosen = settings.get("folder")
        if isinstance(chosen, str) and chosen and Path(chosen).is_dir():
            places.append(chosen)
    unique = list(dict.fromkeys(places))
    if unique:
        models_file.write_text(json.dumps({"places": unique}) + "\n", encoding="utf-8")


def start_helper(
    out: Path,
    work_dir: Path,
    bin_dir: Path,
    home_dir: Path,
    *,
    port: int,
    active_text: Path | None,
) -> tuple[subprocess.Popen[bytes], str, Any]:
    real_home = Path.home()
    helper_dir = out / "helper"
    helper_dir.mkdir(parents=True, exist_ok=True)
    helper_dir.chmod(0o700)
    trash_dir = helper_dir / "trash"
    trash_dir.mkdir(exist_ok=True)

    config_path = helper_dir / "config.json"
    existing_cfg: dict[str, Any] = {}
    if config_path.is_file():
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing_cfg = loaded
        except (OSError, ValueError):
            pass

    token = str(existing_cfg.get("token") or DEFAULT_TOKEN)
    lm_url = os.environ.get("HYPERGRAVITY_LM_STUDIO_URL") or "http://127.0.0.1:9"
    cfg = {
        **existing_cfg,
        "token": token,
        # Without it the helper takes the file for one of an earlier version and changes the token.
        "mac_key": str(existing_cfg.get("mac_key") or new_key()),
        "port": port,
        "default_workspace": str(work_dir),
        "lm_studio_url": lm_url,
    }
    config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    config_path.chmod(0o600)
    if installed().any:
        _seed_models_places(helper_dir, real_home)

    env = dict(os.environ)
    old_py = [part for part in env.get("PYTHONPATH", "").split(os.pathsep) if part]
    py_parts = list(dict.fromkeys([str(SERVER), str(HERE), *old_py]))
    # Keep standard model stores discoverable under their app names even with an isolated HOME.
    if "HF_HUB_CACHE" not in env and "HF_HOME" not in env and (real_home / ".cache/huggingface/hub").is_dir():
        env["HF_HUB_CACHE"] = str(real_home / ".cache/huggingface/hub")
    if "OLLAMA_MODELS" not in env and (real_home / ".ollama/models").is_dir():
        env["OLLAMA_MODELS"] = str(real_home / ".ollama/models")
    if "LLAMA_CACHE" not in env and (real_home / "Library/Caches/llama.cpp").is_dir():
        env["LLAMA_CACHE"] = str(real_home / "Library/Caches/llama.cpp")
    if "HYPERGRAVITY_LM_STUDIO_URL" not in os.environ:
        env.setdefault("HYPERGRAVITY_LMS_BIN", "none")
    env.update(
        {
            "HOME": str(home_dir),
            "ZDOTDIR": str(home_dir),
            "PATH": f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}",
            "HYPERGRAVITY_CONFIG": str(config_path),
            "HYPERGRAVITY_DB": str(helper_dir / "helper.db"),
            "HYPERGRAVITY_HOST": "127.0.0.1",
            "HYPERGRAVITY_DISABLE_WORMHOLE": "1",
            "HYPERGRAVITY_DISABLE_MDNS": "1",
            "HYPERGRAVITY_TRASH": str(trash_dir),
            "HYPERGRAVITY_AGENTS_IN": str(helper_dir / "no-agents"),
            "HYPERGRAVITY_ENGINE": "none",
            "PYTHONPATH": os.pathsep.join(py_parts),
        }
    )
    if active_text is not None:
        active_text.unlink(missing_ok=True)
        env["AHEAD_TEXT"] = str(active_text)
    else:
        env.pop("AHEAD_TEXT", None)

    log_file = (helper_dir / "helper.log").open("ab")
    proc = subprocess.Popen(
        [
            sys.executable,
            str(HERE / "ahead_helper.py"),
            "--app-owned",
            "--no-lms-autostart",
            "--port",
            str(port),
        ],
        env=env,
        cwd=helper_dir,
        stdin=subprocess.PIPE,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    return proc, token, log_file


def stop_helper(proc: subprocess.Popen[bytes], log_file: Any) -> None:
    try:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(5)
    finally:
        log_file.close()


def pick_model(models: Sequence[dict[str, Any]], part: str) -> dict[str, Any]:
    needle = part.lower()
    fitting = [
        m
        for m in models
        if m.get("state") in ("ready", "loaded")
        and needle in f"{m.get('folder') or ''} {m.get('id') or ''} {m.get('display_name') or ''}".lower()
    ]
    if not fitting:
        seen = sorted({(m.get("id"), m.get("state"), m.get("engine")) for m in models})
        raise RuntimeError(f"no ready model matches {part!r}; found {seen}")
    return fitting[0]


async def wait_ready(
    http: httpx.AsyncClient, proc: subprocess.Popen[bytes], log_path: Path
) -> list[dict[str, Any]]:
    for _ in range(150):
        if proc.poll() is not None:
            tail = log_path.read_text("utf-8", errors="replace")[-2000:] if log_path.is_file() else ""
            raise RuntimeError(f"helper exited early ({proc.returncode}):\n{tail}")
        try:
            if (await http.get("/health")).status_code == 200:
                break
        except httpx.HTTPError:
            await asyncio.sleep(0.1)
    else:
        raise RuntimeError("helper did not answer /health in time")

    deadline = time.monotonic() + 60.0
    while True:
        if proc.poll() is not None:
            tail = log_path.read_text("utf-8", errors="replace")[-2000:] if log_path.is_file() else ""
            raise RuntimeError(f"helper exited during model discovery ({proc.returncode}):\n{tail}")
        answer = (await http.get("/api/models")).json()
        models = answer.get("models") or []
        if not answer.get("looking"):
            return list(models)
        if time.monotonic() > deadline:
            raise RuntimeError("timed out waiting for model discovery")
        await asyncio.sleep(0.2)


async def run_turn(
    http: httpx.AsyncClient,
    port: int,
    headers: dict[str, str],
    session_id: str,
    prompt: str,
    *,
    timeout: float,
) -> dict[str, Any]:
    begun = time.monotonic()
    first_word: float | None = None
    speed_steps = 0
    turn_steps = 0
    sums: dict[str, float] = {
        "kept": 0,
        "read": 0,
        "read_seconds": 0.0,
        "written": 0,
        "write_seconds": 0.0,
        "guessed": 0,
    }
    tools: Counter[str] = Counter()
    seen_calls: set[str] = set()
    ended = "error"
    error_detail = ""

    async with websockets.connect(
        f"ws://127.0.0.1:{port}/ws/sessions/{session_id}",
        additional_headers=headers,
        max_size=None,
    ) as socket_conn:
        await socket_conn.send(json.dumps({"type": "send_message", "content": prompt}))
        try:
            async with asyncio.timeout(timeout):
                async for raw in socket_conn:
                    event = json.loads(raw)
                    kind = event.get("type")
                    if kind in ("content_delta", "reasoning_delta", "tool_draft"):
                        if first_word is None:
                            first_word = time.monotonic() - begun
                    elif kind == "model_speed":
                        speed_steps += 1
                        for key in sums:
                            sums[key] += event.get(key) or 0
                    elif kind == "turn_completed":
                        turn_steps += 1
                    elif kind == "tool_call_started":
                        if first_word is None:
                            first_word = time.monotonic() - begun
                        call = event.get("tool_call") or {}
                        call_id = str(call.get("id") or "")
                        name = str(call.get("name") or "")
                        if name and (not call_id or call_id not in seen_calls):
                            if call_id:
                                seen_calls.add(call_id)
                            tools[name] += 1
                    elif kind == "error":
                        error_detail = str(event.get("message") or error_detail)
                    elif kind == "status" and event.get("state") == "idle":
                        run = event.get("last_run") or {}
                        ended = str(run.get("outcome") or "completed")
                        if run.get("detail"):
                            error_detail = str(run["detail"])
                        break
        except TimeoutError:
            ended = "timeout"
            try:
                await socket_conn.send(json.dumps({"type": "stop_generation"}))
                async with asyncio.timeout(5.0):
                    async for raw in socket_conn:
                        event = json.loads(raw)
                        if event.get("type") == "status" and event.get("state") == "idle":
                            break
            except Exception:
                pass

    elapsed = time.monotonic() - begun
    detail = (await http.get(f"/api/sessions/{session_id}")).json()
    messages = detail.get("messages") or []
    assistant_texts = [
        str(msg.get("content") or "")
        for msg in messages
        if msg.get("role") == "assistant" and str(msg.get("content") or "").strip()
    ]
    full_answer = assistant_texts[-1] if assistant_texts else ""

    return {
        "seconds": elapsed,
        "first_word_seconds": first_word,
        "steps": speed_steps or turn_steps,
        "tokens_kept": int(sums["kept"]),
        "tokens_read": int(sums["read"]),
        "read_seconds": float(sums["read_seconds"]),
        "tokens_written": int(sums["written"]),
        "write_seconds": float(sums["write_seconds"]),
        "tokens_guessed": int(sums["guessed"]),
        "tools": dict(tools),
        "ended": ended,
        "error_detail": error_detail,
        "full_answer": full_answer,
        "answer": full_answer[-ANSWER_TAIL:],
    }


def _set_active_text(active_text: Path | None, text: str | None) -> None:
    if active_text is None:
        return
    if text is None:
        active_text.unlink(missing_ok=True)
    else:
        active_text.write_text(text, encoding="utf-8")


async def _create_session(http: httpx.AsyncClient, model_id: str, work_dir: Path) -> str:
    resp = await http.post(
        "/api/sessions",
        json={
            "model_id": model_id,
            "agent_mode": "auto",
            "reasoning_effort": "low",
            "context_length": 0,
            "workspace_path": str(work_dir),
        },
    )
    resp.raise_for_status()
    return str(resp.json()["id"])


async def _warm_known(
    http: httpx.AsyncClient,
    port: int,
    headers: dict[str, str],
    model_id: str,
    project_dir: Path,
    work_dir: Path,
    out: Path,
    active_text: Path | None,
    most: int,
) -> str:
    base = await project_text.base_of(str(project_dir), most=most)
    known_text = base.text
    (out / "project_text.txt").write_text(known_text, encoding="utf-8")
    _set_active_text(active_text, known_text)
    prepare_work(project_dir, work_dir)
    warm_id = await _create_session(http, model_id, work_dir)
    try:
        warm = await run_turn(http, port, headers, warm_id, "Say OK.", timeout=WARMUP_TIMEOUT)
    finally:
        with suppress(httpx.HTTPError):
            await http.delete(f"/api/sessions/{warm_id}")
    if warm["ended"] in ("error", "timeout"):
        detail = f": {warm['error_detail']}" if warm["error_detail"] else ""
        raise RuntimeError(f"known warmup failed ({warm['ended']}){detail}")
    read_toks = warm["tokens_read"]
    kept_toks = warm["tokens_kept"]
    reused = (kept_toks > 0 and read_toks < max(500, base.tokens // 2)) or (
        0 < read_toks < min(1000, max(100, base.tokens // 2))
    )
    if reused:
        print(
            f"known warmup: kept state from earlier run "
            f"({base.tokens} text tokens, read {read_toks}, kept {kept_toks} in {warm['seconds']:.1f}s)",
            flush=True,
        )
    else:
        print(
            f"known warmup: {base.tokens} text tokens, "
            f"read {read_toks} tokens in {warm['seconds']:.1f}s",
            flush=True,
        )
    return known_text


async def _run_one_task(
    http: httpx.AsyncClient,
    port: int,
    headers: dict[str, str],
    model_id: str,
    task: Task,
    way: str,
    project_dir: Path,
    work_dir: Path,
    verify_dir: Path,
    active_text: Path | None,
    known_text: str | None,
    python: str,
    task_timeout: float,
) -> dict[str, Any]:
    _set_active_text(active_text, known_text if way == "known" else None)
    prepare_work(project_dir, work_dir, task)
    session_id = await _create_session(http, model_id, work_dir)
    try:
        turn = await run_turn(http, port, headers, session_id, task.request, timeout=task_timeout)
        is_right, _ = run_check(task, work_dir, verify_dir, python, answer=turn["full_answer"])
    finally:
        with suppress(httpx.HTTPError):
            await http.delete(f"/api/sessions/{session_id}")
    return {
        "way": way,
        "task": task.name,
        "right": is_right,
        "seconds": round(float(turn["seconds"]), 3),
        "first_word_seconds": (
            round(float(turn["first_word_seconds"]), 3)
            if turn["first_word_seconds"] is not None
            else None
        ),
        "steps": int(turn["steps"]),
        "tokens_read": int(turn["tokens_read"]),
        "read_seconds": round(float(turn["read_seconds"]), 3),
        "tokens_written": int(turn["tokens_written"]),
        "write_seconds": round(float(turn["write_seconds"]), 3),
        "tokens_guessed": int(turn["tokens_guessed"]),
        "tools": turn["tools"],
        "ended": turn["ended"],
        "answer": turn["answer"],
    }


async def run_trial(
    model_part: str,
    package_dir: Path,
    out: Path,
    *,
    ways: Sequence[str],
    tasks: Sequence[Task],
    most: int,
    python: str,
    task_timeout: float = TASK_TIMEOUT,
) -> list[dict[str, Any]]:
    out.mkdir(parents=True, exist_ok=True)
    results_path = out / "results.jsonl"
    existing = load_results(results_path)
    done = finished_pairs(existing)

    planned = plan_order([task.name for task in tasks], ways)
    pending = [(name, way) for name, way in planned if (way, name) not in done]
    if not pending:
        return existing

    project_dir = make_project(package_dir, out / "project", TASKS)
    work_dir = prepare_work(project_dir, out / "work")
    verify_dir = out / "verify"
    bin_dir = out / "bin"
    home_dir = out / "home"
    write_python_shim(bin_dir, home_dir, python)

    needs_known = any(way == "known" for _, way in pending)
    active_text = (out / "helper" / "ahead_active.txt") if needs_known else None
    port = free_port()
    proc, token, log_file = start_helper(
        out, work_dir, bin_dir, home_dir, port=port, active_text=active_text
    )
    headers = {"Authorization": f"Bearer {token}"}
    log_path = out / "helper" / "helper.log"

    try:
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", headers=headers, timeout=WARMUP_TIMEOUT + 60
        ) as http:
            models = await wait_ready(http, proc, log_path)
            model = pick_model(models, model_part)
            print(f"model: {model['id']} ({model.get('engine') or 'lmstudio'})", flush=True)

            known_text: str | None = None
            if needs_known:
                known_text = await _warm_known(
                    http, port, headers, model["id"], project_dir, work_dir, out, active_text, most
                )

            for task_name, way in pending:
                task = TASKS_BY_NAME[task_name]
                row = await _run_one_task(
                    http, port, headers, model["id"], task, way,
                    project_dir, work_dir, verify_dir, active_text, known_text, python, task_timeout,
                )
                append_result(results_path, row)
                existing.append(row)
                mark = "right" if row["right"] else "wrong"
                print(
                    f"{task.name} ({way}): {mark}, {row['seconds']:.1f}s, "
                    f"{row['steps']} steps, read {row['tokens_read']}, wrote {row['tokens_written']}, "
                    f"ended {row['ended']}",
                    flush=True,
                )
    finally:
        stop_helper(proc, log_file)
    return existing


def _tool_count(row: dict[str, Any]) -> int:
    tools = row.get("tools") or {}
    return sum(int(count) for count in tools.values())


def _fmt_float(value: Any) -> str:
    return "" if value is None else f"{float(value):.1f}"


def format_table(
    rows: Sequence[dict[str, Any]],
    tasks: Sequence[str] | None = None,
    ways: Sequence[str] | None = None,
) -> str:
    """Formats all result lines as a Markdown table with both ways side by side, sums, and totals."""
    if ways is not None:
        shown_ways = list(ways)
    else:
        present = [way for way in WAYS if any(row.get("way") == way for row in rows)]
        shown_ways = present or list(WAYS)

    if tasks is not None:
        seen_tasks = list(tasks)
    else:
        present_tasks = {str(row.get("task") or "") for row in rows}
        seen_tasks = [task.name for task in TASKS if task.name in present_tasks]
    for row in rows:
        name = str(row.get("task") or "")
        if name and name not in seen_tasks:
            seen_tasks.append(name)

    by_pair: dict[tuple[str, str], dict[str, Any]] = {
        (str(row["task"]), str(row["way"])): row
        for row in rows
        if "task" in row and "way" in row
    }

    metrics = ("ok", "s", "1st", "steps", "read", "wrote", "tools")
    header = ["Task", *(f"{way} {metric}" for metric in metrics for way in shown_ways)]
    sep = ["---", *( "---:" for _ in header[1:])]
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(sep) + " |"]

    totals: dict[str, dict[str, float]] = {
        way: {"right": 0, "count": 0, "seconds": 0.0, "first": 0.0, "steps": 0, "read": 0, "wrote": 0, "tools": 0}
        for way in shown_ways
    }

    for name in seen_tasks:
        cells = [name]
        for metric in metrics:
            for way in shown_ways:
                row = by_pair.get((name, way))
                if row is None:
                    cells.append("")
                    continue
                if metric == "ok":
                    cells.append("yes" if row.get("right") else "no")
                    totals[way]["count"] += 1
                    if row.get("right"):
                        totals[way]["right"] += 1
                elif metric == "s":
                    val = float(row.get("seconds") or 0.0)
                    totals[way]["seconds"] += val
                    cells.append(_fmt_float(val))
                elif metric == "1st":
                    raw_first = row.get("first_word_seconds")
                    if raw_first is not None:
                        totals[way]["first"] += float(raw_first)
                    cells.append(_fmt_float(raw_first))
                elif metric == "steps":
                    val = int(row.get("steps") or 0)
                    totals[way]["steps"] += val
                    cells.append(str(val))
                elif metric == "read":
                    val = int(row.get("tokens_read") or 0)
                    totals[way]["read"] += val
                    cells.append(str(val))
                elif metric == "wrote":
                    val = int(row.get("tokens_written") or 0)
                    totals[way]["wrote"] += val
                    cells.append(str(val))
                elif metric == "tools":
                    val = _tool_count(row)
                    totals[way]["tools"] += val
                    cells.append(str(val))
        lines.append("| " + " | ".join(cells) + " |")

    sum_cells = ["Sum"]
    for metric in metrics:
        for way in shown_ways:
            t = totals[way]
            if metric == "ok":
                sum_cells.append(f"{int(t['right'])}/{int(t['count'])}")
            elif metric == "s":
                sum_cells.append(f"{t['seconds']:.1f}")
            elif metric == "1st":
                sum_cells.append(f"{t['first']:.1f}")
            elif metric == "steps":
                sum_cells.append(str(int(t["steps"])))
            elif metric == "read":
                sum_cells.append(str(int(t["read"])))
            elif metric == "wrote":
                sum_cells.append(str(int(t["wrote"])))
            elif metric == "tools":
                sum_cells.append(str(int(t["tools"])))
    lines.append("| " + " | ".join(sum_cells) + " |")
    summary = ", ".join(f"{way} {int(totals[way]['right'])}/{int(totals[way]['count'])}" for way in shown_ways)
    lines.extend(["", f"Right: {summary}"])
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compare an agent on tasks with and without project text read ahead."
    )
    parser.add_argument("model", help="part of the model's folder name")
    parser.add_argument("--package", type=Path, required=True, help="folder of an installed Python package")
    parser.add_argument("--out", type=Path, required=True, help="folder for helper state, project copy and results")
    parser.add_argument("--ways", default="today,known", help="comma-separated subset of today,known")
    parser.add_argument("--tasks", default=None, help="comma-separated task names")
    parser.add_argument("--most", type=int, default=DEFAULT_MOST, help="max tokens for project_text.base_of")
    parser.add_argument("--python", default=sys.executable, help="Python program for checks and sandbox")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        ways = parse_ways(args.ways)
        tasks = select_tasks(args.tasks)
    except ValueError as exc:
        parser.error(str(exc))

    # Preserve venv paths without resolving symlinks to the base interpreter.
    python = os.path.abspath(args.python)
    package = Path(os.path.abspath(args.package))
    out = Path(os.path.abspath(args.out))
    try:
        rows = asyncio.run(
            run_trial(
                args.model,
                package,
                out,
                ways=ways,
                tasks=tasks,
                most=args.most,
                python=python,
            )
        )
    except PlantError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print("\n" + format_table(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
