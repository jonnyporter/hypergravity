"""Tests for copy provisioning, lifecycle hooks, and strict cache space scan/clear."""

from __future__ import annotations

import asyncio
import ctypes
import errno
import io
import json
import subprocess
import sys
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from hypergravity_server import copy_packages, copy_setup, git_run, git_work, words
from hypergravity_server.engine import Engine, EngineProblem, find_engine
from hypergravity_server.project_config import action_trust_hash, layout_trust_hash

_ENGINE_BIN = find_engine()


def git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=folder, check=True, capture_output=True, text=True
    ).stdout.strip()


def write(file: Path, content: str | bytes) -> Path:
    file.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        file.write_bytes(content)
    else:
        file.write_text(content, encoding="utf-8")
    return file


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate git settings and Hypergravity paths from the machine."""
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text(
        "[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n"
        "[commit]\ngpgsign = false\n[protocol \"file\"]\nallow = always\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "home" / "config.json"))
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "home" / "hypergravity.db"))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "harbor"
    write(folder / "app.py", "one\n")
    write(folder / "docs" / "guide.md", "guide\n")
    write(folder / "web" / "index.html", "<h1>hi</h1>\n")
    git(folder, "init", "-q")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "init")
    return folder.resolve()


def _make_sub_repo(path: Path, name: str, *, child: Path | None = None) -> Path:
    write(path / f"{name}.txt", f"{name}\n")
    git(path, "init", "-q")
    git(path, "add", "-A")
    git(path, "commit", "-qm", f"init {name}")
    if child is not None:
        git(path, "submodule", "add", "-q", str(child), "nested")
        git(path, "commit", "-qm", "add nested")
    return path.resolve()


async def test_parse_git_version_and_sparse_gate(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert copy_setup.parse_git_version("git version 2.39.5 (Apple Git-154)") == (2, 39)
    assert copy_setup.parse_git_version("git version 2.35.0") == (2, 35)
    assert copy_setup.parse_git_version("git version 2.34.9.windows.1") == (2, 34)
    assert copy_setup.parse_git_version("unknown") is None

    write(repo / "sparse-patterns", "/*\n!/docs/\n")
    write(repo / "t3.json", json.dumps({"worktreeSparsePatternsPath": "sparse-patterns"}))
    git(repo, "add", "sparse-patterns", "t3.json")
    git(repo, "commit", "-qm", "add sparse")

    copy = Path(await git_work.make_copy(str(repo), "oldgit"))

    async def fake_old_git(_folder: object) -> tuple[int, int]:
        return (2, 34)

    monkeypatch.setattr(copy_setup, "git_version", fake_old_git)
    run = await copy_setup.run_after_make(str(repo), str(copy), session_id="oldgit")
    assert run.state == "failed"
    assert run.step == "sparse_patterns"
    assert words.SPARSE_NEEDS_NEWER_GIT in run.missing
    assert (copy / "docs" / "guide.md").exists()
    assert (copy / "app.py").exists()


async def test_sparse_patterns_scope_to_copy_and_merge_cleanly(repo: Path) -> None:
    write(repo / "config" / "sparse", "/*\n!/docs/\n")
    write(repo / "t3.json", json.dumps({"worktreeSparsePatternsPath": "config/sparse"}))
    git(repo, "add", "config/sparse", "t3.json")
    git(repo, "commit", "-qm", "sparse config")

    copy = Path(await git_work.make_copy(str(repo), "sparse1"))
    run = await copy_setup.run_after_make(str(repo), str(copy), session_id="sparse1")
    assert run.state == "ready"
    assert run.missing == []
    assert (copy / "app.py").exists()
    assert not (copy / "docs" / "guide.md").exists()
    # Main working folder stays untouched and non-sparse.
    assert (repo / "docs" / "guide.md").exists()
    common_sparse = subprocess.run(
        ["git", "config", "--local", "--get", "core.sparseCheckout"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert common_sparse.returncode != 0
    assert git(copy, "status", "--porcelain") == ""

    write(copy / "app.py", "two\n")
    await git_work.commit(str(copy), "Update app")
    await git_work.bring_back(str(copy), str(repo))
    assert (repo / "app.py").read_text(encoding="utf-8") == "two\n"
    assert (repo / "docs" / "guide.md").read_text(encoding="utf-8") == "guide\n"


@pytest.mark.skipif(_ENGINE_BIN is None, reason="hypergravity-engine binary not built")
async def test_sparse_copy_engine_facts_and_prove(tmp_path: Path, repo: Path) -> None:
    write(repo / "config" / "sparse", "/*\n!/docs/\n")
    write(repo / "t3.json", json.dumps({"worktreeSparsePatternsPath": "config/sparse"}))
    git(repo, "add", "config/sparse", "t3.json")
    git(repo, "commit", "-qm", "sparse config")
    start = git(repo, "rev-parse", "HEAD")

    copy = Path(await git_work.make_copy(str(repo), "sparseeng"))
    run = await copy_setup.run_after_make(str(repo), str(copy), session_id="sparseeng")
    assert run.state == "ready"
    assert not (copy / "docs" / "guide.md").exists()

    write(copy / "app.py", "two\n")
    await git_work.commit(str(copy), "Update app")
    await git_work.bring_back(str(copy), str(repo))

    engine = Engine(program=_ENGINE_BIN, store=tmp_path / "engine")
    try:
        answer = await engine.ask("facts", path=str(copy), target="main", **{"from": start})
    finally:
        await engine.close()
    assert answer["is_repo"] is True
    assert answer["open_files"] == 0
    assert answer["landed"]["state"] == "arrived"
    assert answer["landed"]["missing"] == 0


async def test_sparse_patterns_rollback_handles_errors_and_restores_copy(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(repo / "config" / "sparse", "/*\n!/docs/\n")
    write(repo / "t3.json", json.dumps({"worktreeSparsePatternsPath": "config/sparse"}))
    git(repo, "add", "config/sparse", "t3.json")
    git(repo, "commit", "-qm", "sparse config")

    copy = Path(await git_work.make_copy(str(repo), "sproll"))
    real_run = git_run.run
    real_ask = git_run.ask

    async def fail_set_and_disable(argv: list[str], folder: object, **more: object) -> tuple[int, str, str]:
        if argv[:3] == ["git", "sparse-checkout", "set"]:
            return (1, "", "fatal: invalid pattern")
        if argv[:3] == ["git", "sparse-checkout", "disable"]:
            raise copy_setup.GitProblem("disable failed")
        return await real_run(argv, folder, **more)  # type: ignore[arg-type]

    async def fail_unset(folder: object, *args: str, **more: object) -> str | None:
        if "--unset-all" in args:
            raise copy_setup.GitProblem("config locked")
        return await real_ask(folder, *args, **more)  # type: ignore[arg-type]

    monkeypatch.setattr(git_run, "run", fail_set_and_disable)
    monkeypatch.setattr(git_run, "ask", fail_unset)
    res = await copy_setup.run_after_make(str(repo), str(copy), session_id="sproll")
    assert res.state == "failed"
    assert res.step == "sparse_patterns"
    assert any("invalid pattern" in item for item in res.missing)

    # Restore real git helpers: failing after files were excluded must repopulate the worktree.
    monkeypatch.setattr(git_run, "ask", real_ask)

    async def apply_then_fail(argv: list[str], folder: object, **more: object) -> tuple[int, str, str]:
        if argv[:3] == ["git", "sparse-checkout", "set"]:
            await real_run(argv, folder, **more)  # type: ignore[arg-type]
            return (1, "", "fatal: failed partway")
        return await real_run(argv, folder, **more)  # type: ignore[arg-type]

    monkeypatch.setattr(git_run, "run", apply_then_fail)
    err = await copy_setup.apply_sparse_patterns(str(repo), str(copy), "config/sparse")
    assert err is not None and "failed partway" in err
    assert (copy / "docs" / "guide.md").exists()


async def test_sparse_patterns_rejects_symlink(tmp_path: Path, repo: Path) -> None:
    outside = write(tmp_path / "outside-sparse", "/*\n!/docs/\n")
    (repo / "bad-sparse").symlink_to(outside)
    err = await copy_setup.apply_sparse_patterns(str(repo), str(repo), "bad-sparse")
    assert err is not None and "symlink" in err


async def test_worktree_submodules_modes(tmp_path: Path) -> None:
    inner = _make_sub_repo(tmp_path / "inner", "inner")
    outer = _make_sub_repo(tmp_path / "outer", "outer", child=inner)
    root = tmp_path / "mainrepo"
    write(root / "README.md", "hi\n")
    git(root, "init", "-q")
    git(root, "submodule", "add", "-q", str(outer), "deps/outer")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")

    # none: leave submodules uninitialized
    write(root / "t3.json", json.dumps({"worktreeSubmodules": "none"}))
    copy_none = Path(await git_work.make_copy(str(root), "subnone"))
    res_none = await copy_setup.run_after_make(str(root), str(copy_none), session_id="subnone")
    assert res_none.state == "ready"
    assert not (copy_none / "deps" / "outer" / "outer.txt").exists()

    # top-level: init outer, leave nested uninitialized
    write(root / "t3.json", json.dumps({"worktreeSubmodules": "top-level"}))
    copy_top = Path(await git_work.make_copy(str(root), "subtop"))
    res_top = await copy_setup.run_after_make(str(root), str(copy_top), session_id="subtop")
    assert res_top.state == "ready"
    assert (copy_top / "deps" / "outer" / "outer.txt").exists()
    assert not (copy_top / "deps" / "outer" / "nested" / "inner.txt").exists()

    # recursive: init outer and nested
    write(root / "t3.json", json.dumps({"worktreeSubmodules": "recursive"}))
    copy_rec = Path(await git_work.make_copy(str(root), "subrec"))
    res_rec = await copy_setup.run_after_make(str(root), str(copy_rec), session_id="subrec")
    assert res_rec.state == "ready"
    assert (copy_rec / "deps" / "outer" / "outer.txt").exists()
    assert (copy_rec / "deps" / "outer" / "nested" / "inner.txt").exists()


async def test_bring_keys_and_non_env_worktreeinclude(tmp_path: Path, repo: Path) -> None:
    outside = write(tmp_path / "outside.txt", "OUTSIDE\n")
    write(
        repo / ".gitignore",
        "\n".join(
            [
                ".env",
                ".env.local",
                "config/local.json",
                "cache/",
                "server.key",
                "secrets/",
                "escape.txt",
                "alias-to-env.txt",
                "alias-ok.txt",
                "local-data.txt",
            ]
        )
        + "\n",
    )
    write(
        repo / ".worktreeinclude",
        "\n".join(
            [
                ".env",
                "config/local.json",
                "cache/**",
                "server.key",
                "secrets/**",
                "escape.txt",
                "alias-to-env.txt",
                "alias-ok.txt",
                "local-data.txt",
                "unignored.txt",
            ]
        )
        + "\n",
    )
    git(repo, "add", ".gitignore", ".worktreeinclude")
    git(repo, "commit", "-qm", "ignore rules")

    write(repo / ".env", "API_KEY=super-secret-value-123456\n")
    write(repo / ".env.local", "DB_PASS=another-secret-value-789\n")
    write(repo / "config" / "local.json", '{"mode": "dev"}\n')
    write(repo / "cache" / "seed.bin", b"cached")
    write(repo / "server.key", "PRIVATE KEY\n")
    write(repo / "secrets" / "prod.txt", "SECRET\n")
    write(repo / "local-data.txt", "shared\n")
    write(repo / "unignored.txt", "nope\n")
    (repo / "escape.txt").symlink_to(outside)
    (repo / "alias-to-env.txt").symlink_to(".env")
    (repo / "alias-ok.txt").symlink_to("local-data.txt")

    copy = Path(await git_work.make_copy(str(repo), "inc1"))
    run = await copy_setup.run_after_make(str(repo), str(copy), session_id="inc1")
    assert run.state == "ready"
    assert (copy / ".env").read_text(encoding="utf-8") == "API_KEY=super-secret-value-123456\n"
    assert (copy / ".env.local").read_text(encoding="utf-8") == "DB_PASS=another-secret-value-789\n"
    assert (copy / "config" / "local.json").read_text(encoding="utf-8") == '{"mode": "dev"}\n'
    assert (copy / "cache" / "seed.bin").read_bytes() == b"cached"
    assert (copy / "alias-ok.txt").read_text(encoding="utf-8") == "shared\n"
    assert not (copy / "alias-ok.txt").is_symlink()
    assert not (copy / "server.key").exists()
    assert not (copy / "secrets").exists()
    assert not (copy / "escape.txt").exists()
    assert not (copy / "alias-to-env.txt").exists()
    assert not (copy / "unignored.txt").exists()

    # Defense in depth: calling _copy_include_sync directly still blocks symlinks to .env*.
    copy_direct = Path(await git_work.make_copy(str(repo), "inc2"))
    copied_direct, _ = copy_setup._copy_include_sync(str(repo), str(copy_direct), ["alias-to-env.txt", "alias-ok.txt"])
    assert copied_direct == ["alias-ok.txt"]
    assert not (copy_direct / "alias-to-env.txt").exists()
    assert (copy_direct / "alias-ok.txt").read_text(encoding="utf-8") == "shared\n"
    assert not (copy_direct / "alias-ok.txt").is_symlink()


async def test_trusted_layout_and_scripts_env_async_and_failure_scrubbing(repo: Path) -> None:
    secret_val = "sk_live_999888777666555444333"
    write(repo / ".gitignore", ".env\n")
    write(repo / ".env", f"SERVICE_TOKEN={secret_val}\n")
    layout = {"create": "printf '%s|%s' \"$T3CODE_PROJECT_ROOT\" \"$T3CODE_WORKTREE_PATH\" > layout.out", "remove": "echo removed > remove.out"}
    t3 = {
        "worktreeLayout": layout,
        "scripts": [
            {"name": "SyncOk", "command": "echo synced > sync.out", "runOnWorktreeCreate": True},
            {"name": "AsyncJob", "command": "sleep 0.05 && echo done > async.out", "runOnWorktreeCreate": True, "async": True},
            {"name": "Untrusted", "command": "echo bad > untrusted.out", "runOnWorktreeCreate": True},
        ],
    }
    write(repo / "t3.json", json.dumps(t3))
    git(repo, "add", ".gitignore", "t3.json")
    git(repo, "commit", "-qm", "t3")

    # Untrusted layout and scripts never run.
    copy_untrusted = Path(await git_work.make_copy(str(repo), "untr"))
    res_untrusted = await copy_setup.run_after_make(str(repo), str(copy_untrusted), session_id="untr")
    assert res_untrusted.state == "ready"
    assert not (copy_untrusted / "layout.out").exists()
    assert not (copy_untrusted / "sync.out").exists()
    assert not (copy_untrusted / "async.out").exists()
    assert not (copy_untrusted / "untrusted.out").exists()
    assert any("worktreeLayout.create" in w for w in res_untrusted.warnings)
    assert any("SyncOk" in w for w in res_untrusted.warnings)
    rm_untrusted = await copy_setup.run_layout_remove(str(repo), str(copy_untrusted))
    assert rm_untrusted.ran is False and rm_untrusted.warning is not None
    assert not (repo / "remove.out").exists()

    # Trusted layout create, sync script, and async script run with T3CODE_* env vars.
    approved_layout = {
        "create": layout_trust_hash("create", layout["create"], str(repo)),
        "remove": layout_trust_hash("remove", layout["remove"], str(repo)),
    }
    approved_actions = {
        "syncok": action_trust_hash("echo synced > sync.out", str(repo), layout=layout),
        "asyncjob": action_trust_hash("sleep 0.05 && echo done > async.out", str(repo), layout=layout),
    }
    copy = Path(await git_work.make_copy(str(repo), "trus"))
    tasks: list[asyncio.Task[None]] = []
    updates: list[copy_setup.SetupRun] = []
    res = await copy_setup.run_after_make(
        str(repo),
        str(copy),
        session_id="trus",
        approved_actions=approved_actions,
        approved_layout=approved_layout,
        on_update=updates.append,
        on_background=tasks.append,
    )
    assert res.state == "ready"
    assert (copy / "layout.out").read_text(encoding="utf-8") == f"{repo}|{copy}"
    assert (copy / "sync.out").read_text(encoding="utf-8") == "synced\n"
    assert not (copy / "untrusted.out").exists()
    assert any(u.state == "running" for u in updates)
    assert len(tasks) == 1
    await asyncio.gather(*tasks)
    assert (copy / "async.out").read_text(encoding="utf-8") == "done\n"

    # Trusted layout.remove runs in project root.
    rm = await copy_setup.run_layout_remove(str(repo), str(copy), approved_layout=approved_layout)
    assert rm.ran is True and rm.error is None
    assert (repo / "remove.out").read_text(encoding="utf-8") == "removed\n"

    # Missing program failure reports missing name, scrubs secrets, keeps copy usable.
    fail_cmd = f"definitely_missing_hg_tool_{secret_val}"
    write(repo / "t3.json", json.dumps({"scripts": [{"name": "Install", "command": fail_cmd, "runOnWorktreeCreate": True}]}))
    copy_fail = Path(await git_work.make_copy(str(repo), "fail"))
    fail_res = await copy_setup.run_after_make(
        str(repo),
        str(copy_fail),
        session_id="fail",
        approved_actions={"install": action_trust_hash(fail_cmd, str(repo))},
    )
    assert fail_res.state == "failed"
    assert fail_res.step == "Install"
    assert fail_res.missing and fail_res.missing[0].startswith("missing ")
    assert "Copy is ready." in fail_res.line
    assert secret_val not in fail_res.line
    assert all(secret_val not in item for item in fail_res.missing)
    assert (copy_fail / "app.py").exists()
    assert (copy_fail / ".env").exists()


async def test_on_settled_scopes_stops_and_gates_scripts(repo: Path) -> None:
    t3 = {
        "scripts": [
            {"name": "Dev", "command": "pnpm dev", "stopOnSettle": True},
            {"name": "Watch", "command": "pnpm watch", "stopOnSettle": False},
            {"name": "Cleanup", "command": "echo settled > settled.out", "runOnSettle": True},
            {"name": "UntrustedSettle", "command": "echo bad > bad.out", "runOnSettle": True},
        ]
    }
    write(repo / "t3.json", json.dumps(t3))
    copy_a = Path(await git_work.make_copy(str(repo), "seta"))
    copy_b = Path(await git_work.make_copy(str(repo), "setb"))

    rows = [
        {"id": "1", "session_id": "s1", "folder": str(copy_a), "action_id": "dev", "pid": 11, "started_at": "t1"},
        {"id": "2", "session_id": "s2", "folder": str(copy_a), "action_id": "dev", "pid": 22, "started_at": "t2"},
        {"id": "3", "session_id": "s1", "folder": str(copy_b), "action_id": "dev", "pid": 33, "started_at": "t3"},
        {"id": "4", "session_id": "s1", "folder": str(repo), "action_id": "dev", "pid": 44, "started_at": "t4"},
        {"id": "5", "session_id": "s1", "folder": str(copy_a), "action_id": "watch", "pid": 55, "started_at": "t5"},
    ]
    stopped: list[int] = []

    async def stop_action(row: copy_setup.RunningActionRow) -> bool:
        stopped.append(row.pid)
        return True

    approved = {"cleanup": action_trust_hash("echo settled > settled.out", str(repo))}
    res = await copy_setup.on_settled(
        str(repo),
        str(copy_a),
        session_id="s1",
        landed_tip="abc123",
        approved_actions=approved,
        running_actions=rows,
        stop_action=stop_action,
    )
    assert res.ran is True
    assert res.already_settled is False
    assert res.settled_tip == "abc123"
    assert stopped == [11]
    assert res.stopped_pids == [11]
    assert res.ran_scripts == ["cleanup"]
    assert res.skipped == ["untrustedsettle"]
    assert (copy_a / "settled.out").read_text(encoding="utf-8") == "settled\n"
    assert not (copy_a / "bad.out").exists()

    # Same landed tip is skipped.
    again = await copy_setup.on_settled(
        str(repo),
        str(copy_a),
        session_id="s1",
        landed_tip="abc123",
        previous_settled_tip="abc123",
        approved_actions=approved,
        running_actions=rows,
        stop_action=stop_action,
    )
    assert again.ran is False
    assert again.already_settled is True
    assert stopped == [11]


async def test_space_scan_and_clear_enforce_all_safety_checks(tmp_path: Path, repo: Path) -> None:
    write(
        repo / ".gitignore",
        "\n".join(
            [
                "node_modules/",
                "web/node_modules/",
                "cache_dir/",
                "build/",
                "target/",
                "tracked_cache/",
                "linked_cache/",
                "secret_cache/",
                "local_cache/",
            ]
        )
        + "\n",
    )
    write(repo / "package.json", "{}\n")
    write(repo / "tracked_cache" / "file.txt", "tracked\n")
    git(repo, "add", ".gitignore", "package.json")
    git(repo, "add", "-f", "tracked_cache/file.txt")
    git(repo, "commit", "-qm", "space setup")

    outside = tmp_path / "outside-cache"
    write(outside / "keep.txt", "SAFE OUTSIDE\n")

    copy = Path(await git_work.make_copy(str(repo), "spc1"))
    # Safe folders: TOOL_FOLDERS, CACHEDIR.TAG, and _BUILT_FROM.
    write(copy / "node_modules" / "pkg" / "index.js", b"a" * 100)
    write(copy / "cache_dir" / "CACHEDIR.TAG", b"tag")
    write(copy / "cache_dir" / "data.bin", b"b" * 50)
    write(copy / "build" / "bundle.js", b"c" * 40)

    # Unsafe folders that must be rejected.
    write(copy / "web" / "node_modules" / "pkg" / "sub.js", b"x" * 10)
    (copy / "web" / "node_modules" / "link").symlink_to(outside)
    write(copy / "tracked_cache" / "CACHEDIR.TAG", b"tag")
    write(copy / "secret_cache" / "CACHEDIR.TAG", b"tag")
    write(copy / "secret_cache" / "deep" / ".env", "KEY=1\n")
    write(copy / "local_cache" / "CACHEDIR.TAG", b"tag")
    write(copy / "local_cache" / "deep" / "app.local", "local\n")
    (copy / "linked_cache").symlink_to(outside)
    # _BUILT_FROM without marker file (no Cargo.toml or pom.xml) must not match.
    write(copy / "target" / "data.bin", b"z" * 20)

    report = await copy_setup.scan_space(str(repo))
    assert report.copy_count == 1
    found = {(item.copy_name, item.path): item.bytes for item in report.folders}
    assert found == {
        (copy.name, "node_modules"): 100,
        (copy.name, "cache_dir"): 53,
        (copy.name, "build"): 40,
    }
    assert report.clearable_bytes == 193
    assert report.total_bytes > report.clearable_bytes
    assert report.folders[0].model_dump(by_alias=True)["copy"] == copy.name

    # Confirm required.
    async def no_running(_projects: list[str]) -> list[object]:
        return []

    with pytest.raises(copy_setup.SpaceConflict) as no_confirm:
        await copy_setup.clear_space(str(repo), [f"{copy.name}/node_modules"], confirm=False, running_strict=no_running)
    assert no_confirm.value.status == 400

    # Engine unavailable -> 409.
    async def engine_down(_projects: list[str]) -> list[object]:
        raise EngineProblem("down")

    with pytest.raises(copy_setup.SpaceConflict) as down_exc:
        await copy_setup.clear_space(str(repo), [f"{copy.name}/node_modules"], confirm=True, running_strict=engine_down)
    assert down_exc.value.status == 409
    assert down_exc.value.detail == words.ENGINE_UNAVAILABLE
    assert (copy / "node_modules").exists()

    # Running program -> 409.
    async def busy(_projects: list[str]) -> list[object]:
        return [SimpleNamespace(name="node", ports=[5173])]

    with pytest.raises(copy_setup.SpaceConflict) as busy_exc:
        await copy_setup.clear_space(str(repo), [f"{copy.name}/node_modules"], confirm=True, running_strict=busy)
    assert busy_exc.value.status == 409
    assert (copy / "node_modules").exists()

    # Clear safe and attempt unsafe/outside folders.
    cleared = await copy_setup.clear_space(
        str(repo),
        [
            f"{copy.name}/node_modules",
            f"{copy.name}/cache_dir",
            f"{copy.name}/build",
            f"{copy.name}/web/node_modules",
            f"{copy.name}/tracked_cache",
            f"{copy.name}/secret_cache",
            f"{copy.name}/local_cache",
            f"{copy.name}/linked_cache",
            f"{copy.name}/target",
            f"{copy.name}/../escape",
            str(outside),
        ],
        confirm=True,
        running_strict=no_running,
    )
    assert cleared.freed_bytes == 193
    assert set(cleared.cleared) == {f"{copy.name}/node_modules", f"{copy.name}/cache_dir", f"{copy.name}/build"}
    assert len(cleared.refused) == 8
    assert not (copy / "node_modules").exists()
    assert not (copy / "cache_dir").exists()
    assert not (copy / "build").exists()
    assert (copy / "web" / "node_modules").exists()
    assert (copy / "tracked_cache" / "file.txt").exists()
    assert (copy / "secret_cache" / "deep" / ".env").exists()
    assert (copy / "local_cache" / "deep" / "app.local").exists()
    # The link itself stays as well. On Windows it is a junction.
    assert (copy / "linked_cache").is_symlink() or (copy / "linked_cache").is_junction()
    assert (copy / "target" / "data.bin").exists()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "SAFE OUTSIDE\n"


async def test_space_clear_rechecks_uncommitted_and_secret_files(repo: Path) -> None:
    write(repo / ".gitignore", "node_modules/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "ignore node_modules")
    copy = Path(await git_work.make_copy(str(repo), "rechk"))
    write(copy / "node_modules" / "a.js", b"12345")

    assert (await copy_setup.scan_space(str(repo))).clearable_bytes == 5

    # Introduce an ignored secret right before clear.
    write(copy / "node_modules" / "nested" / ".env-prod", "SECRET=1\n")

    async def no_running(_projects: list[str]) -> list[object]:
        return []

    res = await copy_setup.clear_space(str(repo), [f"{copy.name}/node_modules"], confirm=True, running_strict=no_running)
    assert res.freed_bytes == 0
    assert res.cleared == []
    assert len(res.refused) == 1
    assert (copy / "node_modules" / "a.js").exists()

    # Replace secret with an unignored (tracked) file in a second folder.
    (copy / "node_modules" / "nested" / ".env-prod").unlink()
    write(copy / "node_modules" / "added.txt", "work\n")
    git(copy, "add", "-f", "node_modules/added.txt")
    res2 = await copy_setup.clear_space(str(repo), [f"{copy.name}/node_modules"], confirm=True, running_strict=no_running)
    assert res2.freed_bytes == 0
    assert len(res2.refused) == 1
    assert (copy / "node_modules" / "added.txt").exists()


async def test_space_rejects_local_ancestors_and_confusable_git(repo: Path) -> None:
    write(repo / ".gitignore", "app.local/build/\n.local/node_modules/\nnode_modules/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "ignore local caches")
    copy = Path(await git_work.make_copy(str(repo), "locanc"))

    write(copy / "app.local" / "package.json", "{}\n")
    write(copy / "app.local" / "build" / "bundle.js", b"1234")
    write(copy / ".local" / "node_modules" / "pkg" / "index.js", b"5678")
    write(copy / "node_modules" / ".\u200bgit" / "config", b"fake")

    report = await copy_setup.scan_space(str(repo))
    assert report.folders == []
    assert report.clearable_bytes == 0

    async def no_running(_projects: list[str]) -> list[object]:
        return []

    cleared = await copy_setup.clear_space(
        str(repo),
        [
            f"{copy.name}/app.local/build",
            f"{copy.name}/.local/node_modules",
            f"{copy.name}/node_modules",
            f"{copy.name}/.\u200bgit",
        ],
        confirm=True,
        running_strict=no_running,
    )
    assert cleared.freed_bytes == 0
    assert cleared.cleared == []
    assert len(cleared.refused) == 4
    assert (copy / "app.local" / "build" / "bundle.js").exists()
    assert (copy / ".local" / "node_modules" / "pkg" / "index.js").exists()
    assert (copy / "node_modules" / ".\u200bgit" / "config").exists()


async def test_occupied_dirs_fails_closed_on_head_error(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(repo / ".gitignore", "build/\n")
    write(repo / "package.json", "{}\n")
    write(repo / "build" / "kept.js", "from head\n")
    git(repo, "add", ".gitignore", "package.json")
    git(repo, "add", "-f", "build/kept.js")
    git(repo, "commit", "-qm", "committed build")

    copy = Path(await git_work.make_copy(str(repo), "badhead"))
    git(copy, "rm", "--cached", "-r", "-q", "build")
    write(copy / "build" / "kept.js", "from head\n")

    real_run = git_run.run

    async def fail_head(argv: list[str], folder: object, **more: object) -> tuple[int, str, str]:
        if argv == ["git", "rev-parse", "--verify", "--quiet", "HEAD"]:
            return (128, "", "fatal: bad HEAD")
        return await real_run(argv, folder, **more)  # type: ignore[arg-type]

    monkeypatch.setattr(git_run, "run", fail_head)
    assert (await copy_setup.scan_space(str(repo))).folders == []

    async def no_running(_projects: list[str]) -> list[object]:
        return []

    cleared = await copy_setup.clear_space(str(repo), [f"{copy.name}/build"], confirm=True, running_strict=no_running)
    assert cleared.freed_bytes == 0
    assert cleared.refused == [{"folder": f"{copy.name}/build", "reason": "Couldn’t verify tracked files in this copy."}]
    assert (copy / "build" / "kept.js").exists()


async def test_missing_copy_never_runs_scripts_in_project_root(tmp_path: Path, repo: Path) -> None:
    write(repo / "keep.txt", "safe\n")
    t3 = {
        "scripts": [
            {"name": "CreateJob", "command": "touch created_in_root", "runOnWorktreeCreate": True},
            {"name": "SettleJob", "command": "rm -f keep.txt", "runOnSettle": True},
        ]
    }
    write(repo / "t3.json", json.dumps(t3))
    missing_copy = tmp_path / "does-not-exist"
    approved = {
        "createjob": action_trust_hash("touch created_in_root", str(repo)),
        "settlejob": action_trust_hash("rm -f keep.txt", str(repo)),
    }

    create_res = await copy_setup.run_after_make(
        str(repo), str(missing_copy), session_id="miss1", approved_actions=approved
    )
    assert create_res.state == "failed"
    assert not (repo / "created_in_root").exists()

    settle_res = await copy_setup.on_settled(
        str(repo), str(missing_copy), session_id="miss1", landed_tip="tip1", approved_actions=approved
    )
    assert settle_res.ran_scripts == []
    assert any("copy folder not found" in err.lower() for err in settle_res.errors)
    assert (repo / "keep.txt").read_text(encoding="utf-8") == "safe\n"


async def test_async_failure_does_not_race_with_ready_and_cancels(repo: Path) -> None:
    cmd = "definitely_missing_async_hg_tool"
    write(
        repo / "t3.json",
        json.dumps(
            {
                "scripts": [
                    {"name": "FastFail", "command": cmd, "runOnWorktreeCreate": True, "async": True},
                ]
            }
        ),
    )
    copy = Path(await git_work.make_copy(str(repo), "asyncrace"))
    approved = {"fastfail": action_trust_hash(cmd, str(repo))}
    seen: list[tuple[str, list[str]]] = []
    tasks: list[asyncio.Task[None]] = []

    async def persist(run: copy_setup.SetupRun) -> None:
        await asyncio.sleep(0)
        seen.append((run.state, list(run.missing)))

    initial = await copy_setup.run_after_make(
        str(repo),
        str(copy),
        session_id="asyncrace",
        approved_actions=approved,
        on_update=persist,
        on_background=tasks.append,
    )
    assert initial.state == "ready"
    assert len(tasks) == 1
    await asyncio.gather(*tasks)
    assert seen == [("ready", []), ("failed", ["missing definitely_missing_async_hg_tool"])]

    # Raising inside on_update during async failure is caught without breaking the task.
    async def broken_update(run: copy_setup.SetupRun) -> None:
        if run.state == "failed":
            raise RuntimeError("db closed")

    tasks2: list[asyncio.Task[None]] = []
    await copy_setup.run_after_make(
        str(repo),
        str(copy),
        session_id="asyncrace",
        approved_actions=approved,
        on_update=broken_update,
        on_background=tasks2.append,
    )
    await asyncio.gather(*tasks2)

    # Default background tasks can be cancelled by session_id.
    sleep_cmd = "sleep 30"
    write(
        repo / "t3.json",
        json.dumps({"scripts": [{"name": "Sleeper", "command": sleep_cmd, "runOnWorktreeCreate": True, "async": True}]}),
    )
    await copy_setup.run_after_make(
        str(repo),
        str(copy),
        session_id="cancelme",
        approved_actions={"sleeper": action_trust_hash(sleep_cmd, str(repo))},
    )
    assert any(owner == "cancelme" for owner in copy_setup._background_tasks.values())
    await copy_setup.cancel_background_tasks("cancelme")
    assert not any(owner == "cancelme" for owner in copy_setup._background_tasks.values())


async def test_symlinked_env_is_learned_and_generic_not_found_ignored(tmp_path: Path, repo: Path) -> None:
    real_env = write(tmp_path / "real.env", "SHORT_TOKEN=zxcvbn1234\n")
    write(repo / ".gitignore", ".env\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "ignore env")
    (repo / ".env").symlink_to(real_env)

    values = await copy_setup._load_project_values(str(repo))
    assert "zxcvbn1234" not in values.out_of("token zxcvbn1234")

    assert copy_setup._failure_reason("Install", 1, "", "Error: zxcvbn1234: not found\n", values) == "Install exited with code 1"
    assert copy_setup._failure_reason("Install", 127, "", "/bin/sh: 1: pnpm: not found\n", values) == "missing pnpm"
    assert copy_setup._failure_reason("Install", 127, "", "zsh:1: command not found: pnpm\n", values) == "missing pnpm"
    assert copy_setup._failure_reason("Install", 127, "", "sh: cmd_zxcvbn1234: command not found\n", values) == "missing cmd_(hidden: SHORT_TOKEN)"


def _with_packages(repo: Path, *paths: str) -> None:
    write(repo / ".gitignore", "".join(f"/{name}/\n" for name in paths))
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "ignore dependencies")


async def test_brought_folders_are_independent_and_ready_before_setup(repo: Path) -> None:
    _with_packages(repo, "node_modules", "web/cache", "vendor/bundle", "target")
    package = write(repo / "node_modules/tool/bin", "source")
    link = repo / "node_modules/.bin/tool"
    link.parent.mkdir()
    link.symlink_to("../tool/bin")
    write(repo / "web/cache/check", "cached")
    write(repo / "vendor/bundle/gem", "1")
    write(repo / "target/clean", "tracked")
    git(repo, "add", "-f", "target/clean")
    git(repo, "commit", "-qm", "keep target")
    command = "cat node_modules/.bin/tool web/cache/check vendor/bundle/gem > checked"
    write(repo / "t3.json", json.dumps({"scripts": [
        {"name": "Check", "command": command, "runOnWorktreeCreate": True},
    ]}))
    copy = Path(await git_work.make_copy(str(repo), "pkgs"))
    result = await copy_setup.run_after_make(
        str(repo), str(copy), copy_folders=["web/cache", "docs"],
        approved_actions={"check": action_trust_hash(command, str(repo))},
    )
    assert result.state == "ready"
    assert result.line == words.cloned_folders(["node_modules", "vendor/bundle", "web/cache"])
    assert (copy / "checked").read_text() == "sourcecached1"
    (copy / "node_modules/.bin/tool").write_text("changed")
    assert package.read_text() == "source"
    assert (copy / "target/clean").read_text() == "tracked"


@pytest.mark.parametrize("entry", [
    "secrets/config", "deep/.env.test", ".npmrc", "deep/key.pem", "CMakeCache.txt", ".git/config",
    "DerivedData/Cache", ".build/release", "outside", "chain", "absolute",
])
async def test_no_unsafe_folder_or_partial_tree(repo: Path, entry: str) -> None:
    _with_packages(repo, "cache")
    root = repo / "cache"
    write(root / "good", "x")
    if entry in ("outside", "absolute", "chain"):
        (root / "link").symlink_to({"outside": "../app.py", "absolute": str(repo / "app.py"), "chain": "other"}[entry])
        if entry == "chain":
            (root / "other").symlink_to("../../")
    else:
        write(root / entry, "private")
    copy = await git_work.make_copy(str(repo), "unsafe")
    assert not await copy_packages.prepare(str(repo), copy, ["cache", "../", ".git", ".env", "docs"])
    assert not (Path(copy) / "cache").exists()


@pytest.mark.parametrize("mismatch", ["", "Cargo.lock", "package-lock.json", "package.json", "hook", "incomplete"])
async def test_only_verified_plain_install_can_be_skipped(repo: Path, monkeypatch: pytest.MonkeyPatch, mismatch: str) -> None:
    _with_packages(repo, "node_modules")
    versions = json.dumps({"packages": {"node_modules/demo": {"version": "1.0.0"}}})
    write(repo / "package-lock.json", versions)
    write(repo / "package.json", json.dumps({"scripts": {"install": "build"}} if mismatch == "hook" else {}))
    write(repo / "Cargo.lock", "v1")
    write(repo / "node_modules/.package-lock.json", versions)
    if mismatch != "incomplete":
        write(repo / "node_modules/demo/package.json", "{}")
    git(repo, "add", "package.json", "package-lock.json", "Cargo.lock")
    git(repo, "commit", "-qm", "lock")
    copy = await git_work.make_copy(str(repo), "install")
    if mismatch and mismatch not in ("hook", "incomplete"):
        write(repo / mismatch, "v2")
    commands = ["npm install", "npm install --offline", "npm install && build", "npm ci", "do more"]
    write(repo / "t3.json", json.dumps({"scripts": [
        {"name": f"Install{i}", "command": command, "runOnWorktreeCreate": True}
        for i, command in enumerate(commands)
    ]}))
    ran: list[str] = []

    async def run(command: str, **kwargs: object) -> copy_setup._CommandOutcome:
        ran.append(command)
        return copy_setup._CommandOutcome(code=0, stdout="", stderr="")

    monkeypatch.setattr(copy_setup, "_run_shell_command", run)
    await copy_setup.run_after_make(
        str(repo), copy,
        approved_actions={f"install{i}": action_trust_hash(cmd, str(repo)) for i, cmd in enumerate(commands[:-1])},
    )
    assert ran == (commands[:-1] if mismatch else commands[1:-1])
    if mismatch.endswith((".lock", ".json")):
        assert not (Path(copy) / "node_modules").exists()


async def _starters_use_the_copy(repo: Path) -> None:
    """What pip puts there on Windows is a program with the path of its Python and the script in it."""
    import ensurepip

    wheel = next((Path(ensurepip.__file__).parent / "_bundled").glob("pip-*.whl"))
    starter = zipfile.ZipFile(wheel).read("pip/_vendor/distlib/t64.exe")
    script = io.BytesIO()
    with zipfile.ZipFile(script, "w") as packed:
        packed.writestr("__main__.py", "import sys, demo_path\nprint(sys.prefix)\n")
    python = str(repo / ".venv/Scripts/python.exe")
    demo = repo / ".venv/Scripts/demo.exe"
    demo.write_bytes(starter + f"#!{python[0].lower()}{python[1:]}\r\n".encode() + script.getvalue())
    packages = repo / ".venv/Lib/site-packages"
    write(packages / "demo.pth", f"{repo}\\src\n{repo}-other\n")
    write(packages / "__editable__demo.py", f"AT = {str(repo / 'src')!r}\n")
    write(repo / ".venv/Lib/site-packages/demo_path.py", "")
    copy = Path(await git_work.make_copy(str(repo), "python"))
    assert await copy_packages.prepare(str(repo), str(copy), []) == [".venv"]
    told = subprocess.check_output([copy / ".venv/Scripts/demo.exe"], text=True).strip()
    assert Path(told) == copy / ".venv"
    assert (copy / ".venv/Lib/site-packages/demo.pth").read_text() == f"{copy}\\src\n{repo}-other\n"
    assert (copy / ".venv/Lib/site-packages/__editable__demo.py").read_text() == f"AT = {str(copy / 'src')!r}\n"
    assert str(repo) in (repo / ".venv/Lib/site-packages/demo.pth").read_text()

    # A starter that nobody here knows would still run the Python of the project, so setup makes that one.
    demo.write_bytes(b"MZ\0" + python.encode() + b"\0UVUV")
    again = Path(await git_work.make_copy(str(repo), "unknown"))
    assert await copy_packages.prepare(str(repo), str(again), []) == []
    assert not (again / ".venv").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows has junctions")
async def test_links_between_packages_lead_into_the_copy(repo: Path) -> None:
    import _winapi

    _with_packages(repo, "node_modules")
    real = write(repo / "node_modules/.pnpm/tool@1/node_modules/tool/index.js", "source").parent
    _winapi.CreateJunction(str(real), str(repo / "node_modules/tool"))
    copy = Path(await git_work.make_copy(str(repo), "pnpm"))
    assert await copy_packages.prepare(str(repo), str(copy), []) == ["node_modules"]
    (copy / "node_modules/tool/index.js").write_text("changed")
    assert (copy / "node_modules/.pnpm/tool@1/node_modules/tool/index.js").read_text() == "changed"
    assert (repo / "node_modules/tool/index.js").read_text() == "source"

    _winapi.CreateJunction(str(repo.parent), str(repo / "node_modules/outside"))
    other = Path(await git_work.make_copy(str(repo), "outside"))
    assert await copy_packages.prepare(str(repo), str(other), []) == []


async def test_python_entry_points_use_the_copy(repo: Path) -> None:
    _with_packages(repo, ".venv")
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", "--copies", ".venv"], cwd=repo, check=True)
    if sys.platform == "win32":
        return await _starters_use_the_copy(repo)
    first = f"#!{repo}/.venv/bin/python\n"
    script = write(repo / ".venv/bin/demo", first + "import sys\nprint(sys.prefix)\n")
    script.chmod(0o755)
    copy = Path(await git_work.make_copy(str(repo), "python"))
    assert await copy_packages.prepare(str(repo), str(copy), []) == [".venv"]
    assert subprocess.check_output([copy / ".venv/bin/demo"], text=True).strip() == str(copy / ".venv")
    assert script.read_text().startswith(first)
    assert str(repo) not in (copy / ".venv/pyvenv.cfg").read_text()


@pytest.mark.parametrize("count", [16, 600])
async def test_large_and_small_leaves_check_for_changes(
    repo: Path, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    _with_packages(repo, "target")
    for i in range(count):
        write(repo / f"target/{i}", "compiled")
    copy = Path(await git_work.make_copy(str(repo), "flat"))
    call = "fclonefileat" if count == 16 else "clonefileat"
    clone = getattr(copy_packages._LIB, call)
    calls = 0

    def replace(*args: object) -> int:
        nonlocal calls
        calls += 1
        code = clone(*args)
        if calls == 1:
            write(repo / "target/0", "other")
        return code

    monkeypatch.setattr(copy_packages._LIB, call, replace)
    assert await copy_packages.prepare(str(repo), str(copy), []) == []
    assert calls >= 1 and not (copy / "target").exists()
    assert await copy_packages.prepare(str(repo), str(copy), []) == ["target"]
    assert (copy / "target/0").read_text() == "other"


@pytest.mark.parametrize("fault", ["changed", "lock", "full", "other", "unsupported", "existing", "stop"])
async def test_unfinished_clone_is_never_published(repo: Path, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    _with_packages(repo, "target")
    source = write(repo / "target/file", "before")
    copy = Path(await git_work.make_copy(str(repo), "partial"))
    old = set(copy.parent.iterdir())
    clone = copy_packages._LIB.clonefileat
    started, finish = threading.Event(), threading.Event()

    def attempt(*args: object) -> int:
        code = clone(*args)
        assert code == 0
        if fault == "stop":
            started.set()
            assert finish.wait(5)
        elif fault == "existing":
            write(copy / "target/file", "new")
        elif fault == "lock":
            write(repo / "Cargo.lock", "new")
        elif fault == "changed":
            source.write_text("after")
        else:
            ctypes.set_errno({"full": errno.ENOSPC, "other": errno.EXDEV, "unsupported": errno.ENOTSUP}[fault])
            return -1
        return code

    monkeypatch.setattr(copy_packages._LIB, "clonefileat", attempt)
    work = asyncio.create_task(copy_packages.prepare(str(repo), str(copy), []))
    if fault == "stop":
        assert await asyncio.to_thread(started.wait, 5)
        assert not (copy / "target").exists()
        work.cancel()
        await asyncio.sleep(0)
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await work
    else:
        assert await work == []
    assert set(copy.parent.iterdir()) == old
    if fault == "existing":
        assert (copy / "target/file").read_text() == "new"
    else:
        assert not (copy / "target").exists()
