"""Tests for first-start workspace suggestions, starters, TCC silence, and locked Bonjour."""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import struct
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from starlette.types import ASGIApp, Receive, Scope, Send

from hypergravity_server import first_start, main as main_module, words
from hypergravity_server.config import ServerConfig, load_or_create_config
from hypergravity_server.devices import Devices
from hypergravity_server.localmodels import drives, find
from hypergravity_server.main import MdnsController, _build_quick_paths, create_app
from hypergravity_server.work import Facts


# Letters that no computer has here. On Windows a drive is one of them, on the Mac a folder in `/Volumes`.
_LETTERS = {
    "SilentDrive": "Q:", "OfflineDrive": "R:", "GhostDrive": "S:", "HungNAS": "T:", "Ext": "U:", "ExtVol": "V:",
    "HungDrive": "W:", "Hung": "X:",
}  # fmt: skip


def _drive(name: str) -> str:
    """What this system calls a drive outside of the computer."""
    return _LETTERS[name] if sys.platform == "win32" else name


def _on_drive(name: str, inside: str = "") -> str:
    if sys.platform == "win32":
        return f"{_LETTERS[name]}\\{inside}"
    return f"/Volumes/{name}/{inside}" if inside else f"/Volumes/{name}"


def _link(path: Path, to: str | Path) -> None:
    """A link to a folder, also to one that is not there."""
    if sys.platform != "win32":
        path.symlink_to(to)
        return
    from support.junction import junction

    junction(path, os.path.normpath(path.parent / to))


@pytest.fixture(autouse=True)
def guarded_as_on_the_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only macOS keeps everybody out of these. What that means for a path can be tried everywhere."""
    monkeypatch.setattr(find, "_TCC_FOLDERS", ("Desktop", "Documents", "Downloads"))


def _as_phone(app: ASGIApp, device: str = "phone-test") -> ASGIApp:
    async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            scope = {**scope, "phone": device}
        await app(scope, receive, send)

    return wrapped


def _make_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


def _make_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ServerConfig:
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_path))
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "test.db"))
    return load_or_create_config(cfg_path)


def _touch(path: Path, text: str = "", mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _set_mtime(path: Path, mtime: float) -> None:
    os.utime(path, (mtime, mtime))


def _write_minimal_gguf(path: Path) -> None:
    """Writes a tiny valid GGUF header with a chat template so find_models accepts it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    kv: list[tuple[str, str]] = [
        ("general.architecture", "llama"),
        ("general.name", path.stem),
        ("tokenizer.chat_template", "{{ messages }}"),
    ]
    buf = bytearray(b"GGUF")
    buf += struct.pack("<IQQ", 3, 0, len(kv))
    for key, val in kv:
        kb, vb = key.encode("utf-8"), val.encode("utf-8")
        buf += struct.pack("<Q", len(kb)) + kb
        buf += struct.pack("<I", 8)  # GGUF string type
        buf += struct.pack("<Q", len(vb)) + vb
    path.write_bytes(bytes(buf))


class _FakeProcess:
    def __init__(self, *, hang: bool = False, stdout: bytes = b"", returncode: int = 0) -> None:
        self.hang = hang
        self._stdout = stdout
        self._exit_code = returncode
        self.returncode: int | None = None
        self.killed = False
        self.terminated = False
        self.waited = False
        self._done = asyncio.Event()

    async def communicate(self, input: bytes | None = None) -> tuple[bytes, bytes]:
        if self.hang:
            await self._done.wait()
            return b"", b""
        self.returncode = self._exit_code
        self._done.set()
        return self._stdout, b""

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        self._done.set()

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15
        self._done.set()

    async def wait(self) -> int:
        self.waited = True
        await self._done.wait()
        return self.returncode if self.returncode is not None else 0


async def _mac_get(
    app: ASGIApp, cfg: ServerConfig, url: str, *, params: dict[str, str] | None = None
) -> httpx.Response:
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50001))
    headers = {"Authorization": f"Bearer {cfg.token}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        return await client.get(url, headers=headers, params=params)


async def _phone_get(
    app: FastAPI, url: str, *, params: dict[str, str] | None = None, device: str = "phone-test"
) -> httpx.Response:
    app.state.config.devices.setdefault("phone-test", {"kind": "phone", "rights": "look"})
    transport = httpx.ASGITransport(app=_as_phone(app, device), client=("192.168.1.40", 50002))
    async with httpx.AsyncClient(transport=transport, base_url="http://192.168.1.10") as client:
        return await client.get(url, params=params)


async def _mac_post(app: ASGIApp, cfg: ServerConfig, url: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50001))
    headers = {"Authorization": f"Bearer {cfg.token}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        return await client.post(url, headers=headers)


def _check_starters(starters: list[dict[str, Any]]) -> None:
    assert len(starters) == 3
    for item in starters:
        assert set(item.keys()) == {"id", "label", "prompt", "mode"}
        assert isinstance(item["label"], str) and 0 < len(item["label"]) <= 46
        assert not item["label"].endswith(".")
        assert isinstance(item["prompt"], str) and item["prompt"]
        assert item["mode"] in ("ask", "agent")


# ------------------------------------------------------------ folder kinds & starters


@pytest.mark.asyncio
async def test_folder_kinds_and_starters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    dev = home / "Developer"

    web = dev / "my-site"
    _touch(web / "index.html", "<h1>Hi</h1>")
    _touch(web / "styles.css", "body {}")

    code = dev / "harbor-api"
    _touch(code / "pyproject.toml", "[tool.pytest.ini_options]\n")
    _touch(code / "src" / "app.py", "print('hi')\n")
    (code / "tests").mkdir(parents=True)
    _touch(code / "tests" / "test_app.py", "def test_ok(): pass\n")

    docs = dev / "handbook"
    _touch(docs / "guide.md", "# Guide\n")
    _touch(docs / "notes.txt", "notes\n")

    empty = dev / "blank"
    empty.mkdir(parents=True)

    other = dev / "assets"
    _touch(other / "blob.bin", "0101")

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        res = await _mac_get(app, cfg, "/api/workspaces/suggested")
        assert res.status_code == 200
        body = res.json()
        assert body["looking"] is False
        by_name = {row["name"]: row for row in body["folders"]}
        assert by_name["my-site"]["kind"] == "web"
        assert by_name["my-site"]["open_files"] == 0
        assert by_name["my-site"]["short_path"] == "~/Developer/my-site"
        assert by_name["my-site"]["source"] == "recent"
        assert by_name["harbor-api"]["kind"] == "code"
        assert by_name["handbook"]["kind"] == "docs"
        assert by_name["blank"]["kind"] == "empty"
        assert by_name["assets"]["kind"] == "other"

        for folder, expected_kind, expected_checks, first_id in (
            (web, "web", False, "web_colors"),
            (code, "code", True, "checks"),
            (docs, "docs", False, "summarize"),
            (empty, "empty", False, "empty_web"),
            (other, "other", False, "summarize"),
        ):
            st = await _mac_get(app, cfg, "/api/workspaces/starters", params={"path": str(folder)})
            assert st.status_code == 200
            data = st.json()
            assert data["kind"] == expected_kind
            assert data["has_checks"] is expected_checks
            assert data["open_files"] == 0
            assert data["starters"][0]["id"] == first_id
            _check_starters(data["starters"])

        # Mac asking about $HOME gets generic starters without scanning $HOME.
        orig_scandir = os.scandir

        def guard_scandir(target: Any = ".") -> Any:
            if isinstance(target, (str, bytes, os.PathLike)):
                if os.path.realpath(os.fspath(target)) == os.path.realpath(str(home)):
                    raise AssertionError("Must not scan $HOME")
            return orig_scandir(target)

        monkeypatch.setattr(first_start.os, "scandir", guard_scandir)
        home_res = await _mac_get(app, cfg, "/api/workspaces/starters", params={"path": str(home)})
        assert home_res.status_code == 200
        home_data = home_res.json()
        assert home_data["has_git"] is False
        assert home_data["open_files"] == 0
        assert home_data["has_checks"] is False
        monkeypatch.setattr(first_start.os, "scandir", orig_scandir)
        assert home_data["kind"] == "other"
        _check_starters(home_data["starters"])


@pytest.mark.asyncio
async def test_starters_uncommitted_changes_and_package_scripts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    repo = home / "Developer" / "app"
    (repo / ".git").mkdir(parents=True)
    _touch(repo / "package.json", json.dumps({"scripts": {"test": "vitest run"}}))

    async def fake_exec(*args: Any, **kwargs: Any) -> _FakeProcess:
        return _FakeProcess(stdout=b" M a.ts\n?? b.ts\n M c.ts\n")

    monkeypatch.setattr(first_start.asyncio, "create_subprocess_exec", fake_exec)

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        res = await _mac_get(app, cfg, "/api/workspaces/starters", params={"path": str(repo)})
        assert res.status_code == 200
        data = res.json()
        assert data["has_git"] is True
        assert data["has_checks"] is True
        assert data["open_files"] == 3
        assert [s["id"] for s in data["starters"]] == ["uncommitted", "checks", "overview"]
        assert data["starters"][0]["label"] == "Continue with my 3 uncommitted changes"
        assert data["starters"][0]["mode"] == "agent"
        _check_starters(data["starters"])

    assert words.continue_uncommitted(1) == "Continue with my 1 uncommitted change"
    assert len(words.continue_uncommitted(999_999_999)) <= 46


# ------------------------------------------------------------ 200-cap and looking: true


@pytest.mark.asyncio
async def test_suggested_caps_at_200_and_reports_looking_on_cap_and_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    dev = home / "Developer"
    for i in range(210):
        (dev / f"proj-{i:03d}").mkdir(parents=True)

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        res = await _mac_get(app, cfg, "/api/workspaces/suggested")
        assert res.status_code == 200
        body = res.json()
        assert len(body["folders"]) == 200
        assert body["looking"] is True

        # Expired 300 ms deadline sets looking: true before scanning finishes.
        monkeypatch.setattr(first_start, "SUGGESTED_DEADLINE", -1.0)
        cut = await _mac_get(app, cfg, "/api/workspaces/suggested")
        assert cut.status_code == 200
        assert cut.json()["looking"] is True


# ------------------------------------------------------------ top-3 git status & kill


@pytest.mark.asyncio
async def test_suggested_limits_git_status_to_top_3_and_uses_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    dev = home / "Developer"
    base_time = time.time() - 100
    repos: list[Path] = []
    for i in range(5):
        repo = dev / f"repo-{i}"
        (repo / ".git").mkdir(parents=True)
        _touch(repo / "main.py", "pass\n", mtime=base_time + i * 10)
        _set_mtime(repo, base_time + i * 10)
        repos.append(repo)

    calls: list[str] = []

    async def fake_exec(*args: Any, **kwargs: Any) -> _FakeProcess:
        if "status" in args and "--porcelain" in args:
            calls.append(str(kwargs["cwd"]))
            return _FakeProcess(stdout=b" M main.py\n?? extra.py\n")
        return _FakeProcess(returncode=1)

    monkeypatch.setattr(first_start.asyncio, "create_subprocess_exec", fake_exec)

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        res = await _mac_get(app, cfg, "/api/workspaces/suggested")
        assert res.status_code == 200
        folders = res.json()["folders"]
        assert len(folders) == 5
        assert len(calls) == 3
        assert [row["open_files"] for row in folders] == [2, 2, 2, None, None]

        # A cached non-copy WorkKeeper record skips live git status for that repo.
        calls.clear()
        session = await app.state.db.create_session(
            session_id="s-cached",
            title="Cached",
            workspace_path=str(repos[4].resolve()),
            model_id="default",
        )
        await app.state.work.created(session)
        app.state.work.records[session.id].facts = Facts(is_repo=True, open_files=7)

        res2 = await _mac_get(app, cfg, "/api/workspaces/suggested")
        assert res2.status_code == 200
        folders2 = res2.json()["folders"]
        assert len(calls) == 2
        assert [row["open_files"] for row in folders2] == [7, 2, 2, None, None]


@pytest.mark.asyncio
async def test_git_status_timeout_kills_and_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    repo = home / "Developer" / "slow-repo"
    (repo / ".git").mkdir(parents=True)
    _touch(repo / "main.py", "pass\n")

    spawned: list[_FakeProcess] = []

    async def hanging_exec(*args: Any, **kwargs: Any) -> _FakeProcess:
        proc = _FakeProcess(hang=True)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(first_start.asyncio, "create_subprocess_exec", hanging_exec)
    monkeypatch.setattr(first_start, "SUGGESTED_GIT_TIMEOUT", 0.02)
    monkeypatch.setattr(first_start, "STARTERS_GIT_TIMEOUT", 0.02)

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        res = await _mac_get(app, cfg, "/api/workspaces/suggested")
        assert res.status_code == 200
        assert res.json()["folders"][0]["open_files"] is None
        assert len(spawned) == 1
        assert spawned[0].killed is True and spawned[0].waited is True

        st = await _mac_get(app, cfg, "/api/workspaces/starters", params={"path": str(repo)})
        assert st.status_code == 200
        assert st.json()["open_files"] == 0
        assert len(spawned) == 2
        assert spawned[1].killed is True and spawned[1].waited is True


# ------------------------------------------------------------ symlink escape & silent drive


@pytest.mark.asyncio
async def test_suggested_skips_symlinks_and_silent_or_offline_drives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    dev = home / "Developer"
    good = dev / "good-app"
    _touch(good / "main.py", "pass\n")

    ssh = home / ".ssh"
    ssh.mkdir()
    desktop = home / "Desktop" / "private"
    desktop.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()

    _link(dev / "link-ssh", ssh)
    _link(dev / "link-desktop", desktop)
    _link(dev / "link-outside", outside)
    _link(dev / "link-volume", _on_drive("GhostDrive", "proj"))

    offline_root = _on_drive("OfflineDrive", "proj")
    silent_root = _on_drive("SilentDrive", "proj")
    monkeypatch.setattr(drives, "is_connected", lambda name: name == _drive("SilentDrive"))

    orig_at = drives.at

    def fake_at(path: Any, patience: float | None = None) -> None:
        if str(path).startswith(_on_drive("SilentDrive")):
            raise drives.DriveSilent("SilentDrive")
        return orig_at(path, patience)

    monkeypatch.setattr(drives, "at", fake_at)

    orig_stat = os.stat

    def guard_stat(path: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(path, (str, bytes, os.PathLike)):
            text = os.fsdecode(path)
            if text.startswith((_on_drive("OfflineDrive"), _on_drive("SilentDrive"), _on_drive("GhostDrive"))):
                raise AssertionError(f"Must not stat unavailable drive: {text}")
        return orig_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", guard_stat)

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        with monkeypatch.context() as mp:
            mp.setattr(app.state.db, "prepare_search", None)
            await app.state.db.create_session(
                session_id="s-offline", title="Offline", workspace_path=offline_root, model_id="default"
            )
            await app.state.db.create_session(
                session_id="s-silent", title="Silent", workspace_path=silent_root, model_id="default"
            )

        res = await _mac_get(app, cfg, "/api/workspaces/suggested")
        assert res.status_code == 200
        names = [row["name"] for row in res.json()["folders"]]
        assert names == ["good-app"]


# ------------------------------------------------------------ phone allowlist


@pytest.mark.asyncio
async def test_phone_starters_allowlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    dev = home / "Developer"
    depth1 = dev / "fresh-app"
    _touch(depth1 / "main.py", "pass\n")
    depth2 = dev / "org" / "sub-app"
    _touch(depth2 / "index.html", "<h1>Hi</h1>")
    depth3 = dev / "org" / "nested" / "too-deep"
    _touch(depth3 / "main.py", "pass\n")

    desktop_session = home / "Desktop" / "allowed-proj"
    _touch(desktop_session / "notes.md", "# Allowed\n")
    desktop_other = home / "Desktop" / "secret"
    desktop_other.mkdir(parents=True)
    documents_other = home / "Documents" / "secret"
    documents_other.mkdir(parents=True)
    downloads_other = home / "Downloads" / "secret"
    downloads_other.mkdir(parents=True)
    ssh = home / ".ssh"
    ssh.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    escape_ssh = dev / "escape-ssh"
    _link(escape_ssh, ssh)
    escape_desktop = dev / "escape-desktop"
    _link(escape_desktop, desktop_other)
    escape_outside = dev / "escape-outside"
    _link(escape_outside, outside)
    escape_vol = dev / "escape-vol"
    _link(escape_vol, _on_drive("Ext", "proj"))

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        await app.state.db.create_session(
            session_id="s-desk",
            title="Desktop session",
            workspace_path=str(desktop_session),
            model_id="default",
        )

        unknown = await _phone_get(app, "/api/workspaces/starters", params={"path": str(depth1)}, device="unknown")
        assert unknown.status_code == 403 and unknown.json()["detail"] == words.INSUFFICIENT_RIGHTS

        # Allowed: 0-session depth-1 and depth-2 dev folders, plus existing session root.
        for allowed in (depth1, depth2, desktop_session):
            res = await _phone_get(app, "/api/workspaces/starters", params={"path": str(allowed)})
            assert res.status_code == 200, f"Expected 200 for {allowed}, got {res.status_code}"
            _check_starters(res.json()["starters"])

        # Rejected with 403 and NO_KNOWN_PROJECT.
        for forbidden in (
            home,
            dev,
            depth3,
            desktop_other,
            documents_other,
            downloads_other,
            ssh,
            outside,
            escape_ssh,
            escape_desktop,
            escape_outside,
            escape_vol,
            Path(_on_drive("Ext", "proj")),
        ):
            res = await _phone_get(app, "/api/workspaces/starters", params={"path": str(forbidden)})
            assert res.status_code == 403, f"Expected 403 for {forbidden}, got {res.status_code}"
            assert res.json()["detail"] == words.NO_KNOWN_PROJECT


# ------------------------------------------------------------ TCC silence


def test_build_quick_paths_skips_desktop_and_documents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    dev = home / "Developer"
    dev.mkdir()
    (home / "Desktop").mkdir()
    (home / "Documents").mkdir()
    (home / "Downloads").mkdir()

    quick = _build_quick_paths(str(dev))
    paths = [Path(row["path"]).resolve() for row in quick]
    assert dev.resolve() in paths
    assert home.resolve() in paths
    assert (home / "Desktop").resolve() not in paths
    assert (home / "Documents").resolve() not in paths
    assert (home / "Downloads").resolve() not in paths


def test_find_models_spotlight_skips_unadded_tcc_and_volumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    added_dir = home / "Documents" / "MyModels"
    added_model = added_dir / "added.gguf"
    _write_minimal_gguf(added_model)

    plain_model = home / "Models" / "plain.gguf"
    _write_minimal_gguf(plain_model)

    desktop_model = home / "Desktop" / "desk.gguf"
    _write_minimal_gguf(desktop_model)
    docs_model = home / "Documents" / "Other" / "docs.gguf"
    _write_minimal_gguf(docs_model)
    downloads_model = home / "Downloads" / "dl.gguf"
    _write_minimal_gguf(downloads_model)

    link_to_docs = home / "Models" / "link-docs.gguf"
    link_to_docs.parent.mkdir(parents=True, exist_ok=True)
    link_to_docs.symlink_to(docs_model)

    link_to_vol = home / "Models" / "link-vol.gguf"
    link_to_vol.symlink_to("/Volumes/External/model.gguf")

    hits = [
        added_model,
        plain_model,
        desktop_model,
        docs_model,
        downloads_model,
        link_to_docs,
        link_to_vol,
        Path("/Volumes/External/model.gguf"),
    ]
    monkeypatch.setattr(find, "ask_spotlight", lambda pattern, limit=8: hits if pattern == "*.gguf" else [])
    # pytest tmp_path sits under /private/var on macOS, unlike a real user home under /Users.
    monkeypatch.setattr(
        find,
        "_NO_PLACE_FOR_MODELS_RE",
        re.compile(find._NO_PLACE_FOR_MODELS_RE.pattern.replace("|^/private/var/", "")),
    )

    assert find.is_guarded_path(plain_model, home) is False
    for guarded in (desktop_model, docs_model, downloads_model, link_to_docs, link_to_vol, Path("/Volumes/External/model.gguf")):
        assert find.is_guarded_path(guarded, home) is True

    added_place = find.Place("MyModels", added_dir, kind="added", state=find.THERE)
    # Direct scanning reads added_place; Spotlight itself skips all guarded hits (including firmlinks).
    blocked_dir = home / "Documents" / "BlockedModels"
    blocked_model = blocked_dir / "blocked.gguf"
    _write_minimal_gguf(blocked_model)
    firmlink_desk = Path("/System/Volumes/Data" + str(desktop_model))
    hits.extend([blocked_model, firmlink_desk])
    assert find.is_guarded_path(firmlink_desk, home) is True

    blocked_place = find.Place("BlockedModels", blocked_dir, kind="added", state=find.NO_ACCESS)
    found = find.find_models([added_place, blocked_place], use_spotlight=True)
    found_paths = {Path(m.path).resolve() for m in found}
    assert found_paths == {added_model.resolve(), plain_model.resolve()}

    # Without added_place, Spotlight alone does not return added_model under ~/Documents.
    spotlight_only = find.find_models([], use_spotlight=True)
    assert {Path(m.path).resolve() for m in spotlight_only} == {plain_model.resolve()}


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS guards these folders")
def test_models_in_the_persons_own_folders_are_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _make_home(tmp_path, monkeypatch)
    monkeypatch.setattr(find, "_TCC_FOLDERS", ())
    monkeypatch.setattr(find, "_NO_PLACE_FOR_MODELS_RE", re.compile(r"/node_modules/"))
    for name in ("Desktop/desk", "Documents/deep/docs", "Downloads/loaded", "Downloads/node_modules/not"):
        _write_minimal_gguf(home / f"{name}.gguf")
    listed = [home / "Desktop/desk.gguf", home / "Documents/deep/docs.gguf", Path(_on_drive("HungNAS", "away.gguf"))]
    monkeypatch.setattr(find, "_ask_index", lambda pattern, limit: listed if pattern == "*.gguf" else [])
    assert {Path(m.path).stem for m in find.find_models([], use_spotlight=True)} == {"desk", "docs", "loaded"}


@pytest.mark.skipif(sys.platform == "darwin", reason="The Mac has its own places")
def test_projects_are_found_where_other_programs_put_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _make_home(tmp_path, monkeypatch)
    monkeypatch.setattr(find, "_TCC_FOLDERS", ())
    there = ["source/repos", "PycharmProjects", "Documents/GitHub", "projects"]
    for name in there:
        (home / name / "app").mkdir(parents=True)
    assert {os.path.relpath(root, home.resolve()).replace("\\", "/") for root in first_start._dev_roots(home)} == set(there)
    # Only the person's real home brings the disks along. A test never looks at those.
    assert all(folder.is_relative_to(home) for folder in first_start._usual_folders(home))
    monkeypatch.setattr(first_start, "is_own_home", lambda _home: True)
    monkeypatch.setattr(first_start, "own_disks", lambda: [Path("Q:/")])
    assert Path("Q:/dev") in first_start._usual_folders(home)


# ------------------------------------------------------------ locked Bonjour lifecycle


@pytest.mark.asyncio
async def test_mdns_lifecycle_and_concurrent_pairing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_home(tmp_path, monkeypatch)
    monkeypatch.setattr(main_module.shutil, "which", lambda name: "/usr/bin/dns-sd" if name == "dns-sd" else None)

    async def fake_urls(port: int, timeout: float = 3.0) -> tuple[str, str | None]:
        return f"http://127.0.0.1:{port}", None

    monkeypatch.setattr(main_module, "async_get_network_urls", fake_urls)

    spawned: list[_FakeProcess] = []

    async def fake_exec(*args: Any, **kwargs: Any) -> _FakeProcess:
        assert args[0] == "dns-sd" and args[1] == "-R"
        await asyncio.sleep(0.01)
        proc = _FakeProcess(hang=True)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(main_module.asyncio, "create_subprocess_exec", fake_exec)

    async def advertised() -> None:
        # The lifespan starts discovery in the background to let local requests begin immediately.
        async with asyncio.timeout(2):
            while not spawned:
                await asyncio.sleep(0.005)
        assert len(spawned) == 1

    # 1. Fresh Mac (no devices, no before, no invitations): dns-sd stays off until POST /api/pairing.
    cfg1 = _make_config(tmp_path / "fresh", monkeypatch)
    sock1 = socket.socket()
    sock1.bind(("127.0.0.1", 0))
    sock1.listen(1)
    try:
        app1 = create_app(config=cfg1, enable_mdns=True, enable_wormhole=False, network=sock1)
        async with app1.router.lifespan_context(app1):
            assert isinstance(app1.state.mdns, MdnsController)
            assert spawned == []

            # Concurrent pairing requests start dns-sd exactly once.
            responses = await asyncio.gather(
                *(_mac_post(app1, cfg1, "/api/pairing") for _ in range(5))
            )
            assert all(r.status_code == 200 for r in responses)
            assert len(spawned) == 1
            assert app1.state.mdns.running is True
            assert app1.state.devices.has_invitations is True

            app1.state.devices.forget_invitations()
            assert app1.state.devices.has_invitations is False
        assert spawned[0].terminated is True
    finally:
        sock1.close()

    # 2. Startup with devices.has_invitations.
    cfg2 = _make_config(tmp_path / "invited", monkeypatch)
    spawned.clear()
    sock2 = socket.socket()
    sock2.bind(("127.0.0.1", 0))
    sock2.listen(1)
    try:
        app2 = create_app(config=cfg2, enable_mdns=True, enable_wormhole=False, network=sock2)
        app2.state.devices.invite()
        assert app2.state.devices.has_invitations is True
        async with app2.router.lifespan_context(app2):
            await advertised()
        assert spawned[0].terminated is True
    finally:
        sock2.close()

    # 3. Startup with before.kept starts dns-sd.
    cfg3 = _make_config(tmp_path / "before", monkeypatch)
    cfg3.before = {"token": "abc"}
    spawned.clear()
    sock3 = socket.socket()
    sock3.bind(("127.0.0.1", 0))
    sock3.listen(1)
    try:
        app3 = create_app(config=cfg3, enable_mdns=True, enable_wormhole=False, network=sock3)
        async with app3.router.lifespan_context(app3):
            await advertised()
        assert spawned[0].terminated is True
    finally:
        sock3.close()

    # 4. Startup with paired device starts dns-sd.
    cfg4 = _make_config(tmp_path / "paired", monkeypatch)
    cfg4.devices = {
        "dev1": {
            "key": "A" * 43,
            "secret": "B" * 43,
            "name": "iPhone",
            "paired_at": "2026-12-25T00:00:00Z",
            "last_seen": "2026-12-25T00:00:00Z",
        }
    }
    spawned.clear()
    sock4 = socket.socket()
    sock4.bind(("127.0.0.1", 0))
    sock4.listen(1)
    try:
        app4 = create_app(config=cfg4, enable_mdns=True, enable_wormhole=False, network=sock4)
        async with app4.router.lifespan_context(app4):
            await advertised()
        assert spawned[0].terminated is True
    finally:
        sock4.close()


def test_devices_has_invitations_expiry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_config(tmp_path / "expiry", monkeypatch)
    now = [100.0]
    monkeypatch.setattr("hypergravity_server.devices.time.monotonic", lambda: now[0])
    book = Devices(cfg)
    assert book.has_invitations is False
    book.invite()
    assert book.has_invitations is True
    now[0] += 601.0
    assert book.has_invitations is False


# ------------------------------------------------------------ review regressions


@pytest.mark.asyncio
async def test_session_at_home_never_walks_home_or_tcc_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    for name in ("Desktop", "Documents", "Downloads"):
        (home / name).mkdir()
    dev = home / "Developer" / "app"
    _touch(dev / "main.py", "pass\n")

    orig_scandir = os.scandir

    def guard_scandir(target: Any = ".") -> Any:
        if isinstance(target, (str, bytes, os.PathLike)):
            real = os.path.realpath(os.fspath(target))
            guarded = {
                os.path.realpath(str(home)),
                os.path.realpath(str(home / "Desktop")),
                os.path.realpath(str(home / "Documents")),
                os.path.realpath(str(home / "Downloads")),
            }
            if real in guarded:
                raise AssertionError(f"Must not scan {real}")
        return orig_scandir(target)

    monkeypatch.setattr(first_start.os, "scandir", guard_scandir)

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        with monkeypatch.context() as mp:
            mp.setattr(app.state.db, "prepare_search", None)
            await app.state.db.create_session(
                session_id="s-home", title="Home", workspace_path=str(home), model_id="default"
            )

        res = await _mac_get(app, cfg, "/api/workspaces/suggested")
        assert res.status_code == 200
        by_path = {row["path"]: row for row in res.json()["folders"]}
        home_row = by_path[os.path.realpath(str(home))]
        assert home_row["kind"] == "other"
        assert home_row["has_git"] is False
        assert home_row["open_files"] == 0

        phone_res = await _phone_get(app, "/api/workspaces/starters", params={"path": str(home)})
        assert phone_res.status_code == 200
        data = phone_res.json()
        assert data["kind"] == "other"
        assert data["has_git"] is False
        assert data["open_files"] == 0
        _check_starters(data["starters"])
    monkeypatch.setattr(first_start.os, "scandir", orig_scandir)


@pytest.mark.asyncio
async def test_connected_volumes_lowercase_volumes_and_wedged_git_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    dev = home / "Developer" / "local-app"
    _touch(dev / "main.py", "pass\n")

    monkeypatch.setattr(drives, "is_connected", lambda name: name == _drive("HungNAS"))
    orig_stat = os.stat
    never = tuple(_on_drive(name).casefold() for name in ("HungNAS", "OfflineDrive"))

    def guard_stat(path: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(path, (str, bytes, os.PathLike)):
            text = os.fsdecode(path).casefold()
            if text.startswith(never):
                raise AssertionError(f"Must not stat volume during suggested scan: {text}")
        return orig_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", guard_stat)

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        with monkeypatch.context() as mp:
            mp.setattr(app.state.db, "prepare_search", None)
            await app.state.db.create_session(
                session_id="s-nas", title="NAS", workspace_path=_on_drive("HungNAS", "proj"), model_id="default"
            )
            await app.state.db.create_session(
                session_id="s-lower",
                title="Lower",
                workspace_path=_on_drive("OfflineDrive", "proj").replace("/Volumes", "/volumes").replace("R:", "r:"),
                model_id="default",
            )
        res = await _mac_get(app, cfg, "/api/workspaces/suggested")
        assert res.status_code == 200
        rows = {row["name"]: row for row in res.json()["folders"]}
        assert "local-app" in rows
        assert "proj" in rows and rows["proj"]["open_files"] is None
        assert all(never[1] not in r["path"].casefold() for r in rows.values())

    # Wedged wait() after kill() still returns promptly instead of hanging.
    class _WedgedProcess(_FakeProcess):
        def kill(self) -> None:
            self.killed = True

        async def wait(self) -> int:
            self.waited = True
            await asyncio.sleep(5.0)
            return 0

    wedged = _WedgedProcess(hang=True)

    async def wedged_exec(*args: Any, **kwargs: Any) -> _WedgedProcess:
        return wedged

    monkeypatch.setattr(first_start.asyncio, "create_subprocess_exec", wedged_exec)
    monkeypatch.setattr(first_start, "_GIT_KILL_WAIT", 0.02)
    count = await asyncio.wait_for(first_start._git_open_files(str(dev), 0.01), timeout=0.5)
    assert count is None
    assert wedged.killed is True and wedged.waited is True


@pytest.mark.asyncio
async def test_mdns_close_ignores_process_lookup_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path / "mdns-gone", monkeypatch)
    cfg.before = {"token": "abc"}
    monkeypatch.setattr(main_module.shutil, "which", lambda name: "/usr/bin/dns-sd" if name == "dns-sd" else None)

    class _GoneProcess(_FakeProcess):
        def terminate(self) -> None:
            raise ProcessLookupError

    async def fake_exec(*args: Any, **kwargs: Any) -> _GoneProcess:
        return _GoneProcess(hang=True)

    monkeypatch.setattr(main_module.asyncio, "create_subprocess_exec", fake_exec)
    closed_lm: list[bool] = []
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    try:
        app = create_app(config=cfg, enable_mdns=True, enable_wormhole=False, network=sock)
        async with app.router.lifespan_context(app):
            orig_close = app.state.lmstudio.close

            async def tracked_close() -> None:
                closed_lm.append(True)
                await orig_close()

            monkeypatch.setattr(app.state.lmstudio, "close", tracked_close)
        assert closed_lm == [True]
    finally:
        sock.close()


@pytest.mark.asyncio
async def test_suggested_ranks_across_dev_roots_and_uses_depth2_mtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    old_time = time.time() - 3600
    dev = home / "Developer"
    for i in range(200):
        folder = dev / f"old-{i:03d}"
        folder.mkdir(parents=True)
        _set_mtime(folder, old_time - i)

    newest = home / "Projects" / "newest-app"
    _touch(newest / "main.py", "pass\n", mtime=time.time() - 10)
    _set_mtime(newest, time.time() - 10)

    # Depth-2 edit makes older root sort ahead of a newer depth-1 folder.
    depth2_active = home / "Projects" / "deep-active"
    _touch(depth2_active / "src" / "app.py", "pass\n", mtime=time.time() - 2)
    _set_mtime(depth2_active / "src", time.time() - 120)
    _set_mtime(depth2_active, time.time() - 120)

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        res = await _mac_get(app, cfg, "/api/workspaces/suggested")
        assert res.status_code == 200
        body = res.json()
        assert body["looking"] is True
        assert len(body["folders"]) == 200
        names = [row["name"] for row in body["folders"]]
        assert names[0] == "deep-active"
        assert names[1] == "newest-app"


@pytest.mark.skipif(sys.platform == "win32", reason="Two slashes lead to another computer there")
@pytest.mark.asyncio
async def test_leading_double_slashes_and_no_tcc_readlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    secret = home / "Desktop" / "secret"
    secret.mkdir(parents=True)

    assert find.is_guarded_path(f"/{home}/Desktop/secret", home) is True
    assert find.is_guarded_path("//Volumes/Hung/proj", home) is True

    orig_readlink = os.readlink

    def guard_readlink(path: Any) -> str:
        text = os.fsdecode(path)
        if "/Desktop/" in text or "/Volumes/" in text:
            raise AssertionError(f"Must not readlink guarded path: {text}")
        return orig_readlink(path)

    monkeypatch.setattr(os, "readlink", guard_readlink)
    assert find.resolve_links_no_volumes("//Volumes/Hung/proj") == "/Volumes/Hung/proj"

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        for candidate in (str(secret), f"/{secret}", "//Volumes/Hung/proj"):
            res = await _phone_get(app, "/api/workspaces/starters", params={"path": candidate})
            assert res.status_code == 403
            assert res.json()["detail"] == words.NO_KNOWN_PROJECT


@pytest.mark.asyncio
async def test_truncated_inspect_and_github_workflows_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    repo = home / "Developer" / "big-repo"
    repo.mkdir(parents=True)
    _touch(repo / "README.md", "# Big\n")

    monkeypatch.setattr(first_start, "STARTERS_DEADLINE", -1.0)
    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        res = await _mac_get(app, cfg, "/api/workspaces/starters", params={"path": str(repo)})
        assert res.status_code == 200
        data = res.json()
        assert data["kind"] == "other"
        assert data["starters"][0]["id"] == "summarize"

    # Symlinked .github/workflows must not be followed by os.path.isdir.
    monkeypatch.setattr(first_start, "STARTERS_DEADLINE", 0.20)
    sym_repo = home / "Developer" / "sym-repo"
    (sym_repo / ".github").mkdir(parents=True)
    target = tmp_path / "ext-workflows"
    target.mkdir()
    _link(sym_repo / ".github" / "workflows", target)
    info, truncated = first_start._inspect_folder(
        str(sym_repo), deadline=time.monotonic() + 1.0, check_scripts=True, home=home
    )
    assert truncated is False
    assert info.has_checks is False


# ------------------------------------------------------------ second review regressions


@pytest.mark.asyncio
async def test_dotdot_after_symlink_does_not_bypass_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    dev = home / "Developer"
    dev.mkdir()
    desktop_sub = home / "Desktop" / "sub"
    desktop_sub.mkdir(parents=True)
    (home / "Desktop" / "secret").mkdir(parents=True)

    _link(dev / "link-desk", desktop_sub)
    _link(dev / "link-vol", _on_drive("HungNAS", "sub"))
    # A junction is always whole, so there the chain is only in the path.
    chain = f"{dev}/link-chain" if sys.platform != "win32" else f"{dev}/link-again/../secret"
    if sys.platform == "win32":
        _link(dev / "link-again", "link-desk")
    else:
        (dev / "link-chain").symlink_to("link-desk/../secret")

    assert find.is_guarded_path(f"{dev}/link-desk/../secret", home) is True
    assert find.is_guarded_path(f"{dev}/link-vol/../proj", home) is True
    assert find.is_guarded_path(chain, home) is True
    assert first_start._volume_name(f"{dev}/link-vol/../proj") == _drive("HungNAS")

    orig_stat = os.stat
    orig_lstat = os.lstat
    hung = _on_drive("HungNAS").casefold()

    def guard_stat(path: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(path, (str, bytes, os.PathLike)):
            text = os.fsdecode(path).casefold()
            if "/desktop/" in text.replace("\\", "/") or hung in text:
                raise AssertionError(f"Must not stat guarded path: {text}")
        return orig_stat(path, *args, **kwargs)

    def guard_lstat(path: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(path, (str, bytes, os.PathLike)):
            text = os.fsdecode(path).casefold()
            if "/desktop/" in text.replace("\\", "/") or hung in text:
                raise AssertionError(f"Must not lstat guarded path: {text}")
        return orig_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", guard_stat)
    monkeypatch.setattr(os, "lstat", guard_lstat)

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        for candidate in (
            f"{dev}/link-desk/../secret",
            f"{dev}/link-vol/../proj",
            chain,
        ):
            res = await _phone_get(app, "/api/workspaces/starters", params={"path": candidate})
            assert res.status_code == 403
            assert res.json()["detail"] == words.NO_KNOWN_PROJECT

        # Mac request through link-vol/../proj guards against HungNAS with drives.watch.
        watched: list[str] = []
        monkeypatch.setattr(drives, "is_connected", lambda name: True)

        def fake_watch(work: Any, *args: Any, path: Any = "/", **kwargs: Any) -> Any:
            watched.append(os.fspath(path))
            raise drives.DriveSilent(_drive("HungNAS"))

        monkeypatch.setattr(drives, "watch", fake_watch)
        mac_res = await _mac_get(
            app, cfg, "/api/workspaces/starters", params={"path": f"{dev}/link-vol/../proj"}
        )
        assert mac_res.status_code == 404
        assert watched == [_on_drive("HungNAS")]


@pytest.mark.asyncio
async def test_phone_starters_skips_unrelated_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    fresh = home / "Developer" / "fresh-app"
    _touch(fresh / "main.py", "pass\n")
    ssh = home / ".ssh"
    ssh.mkdir()
    old_desk = home / "Desktop" / "old-proj"
    old_desk.mkdir(parents=True)

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        with monkeypatch.context() as mp:
            mp.setattr(app.state.db, "prepare_search", None)
            await app.state.db.create_session(
                session_id="s-hung",
                title="Hung",
                workspace_path=_on_drive("HungNAS", "proj"),
                model_id="default",
            )
            await app.state.db.create_session(
                session_id="s-desk",
                title="Desk",
                workspace_path=str(old_desk),
                model_id="default",
            )

        monkeypatch.setattr(drives, "is_connected", lambda name: True)

        def fail_watch(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("Must not call drives.watch for unrelated session")

        orig_stat = os.stat
        orig_readlink = os.readlink

        def guard_stat(path: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(path, (str, bytes, os.PathLike)):
                text = os.fsdecode(path).casefold()
                if _on_drive("HungNAS").casefold() in text or str(old_desk).casefold() in text:
                    raise AssertionError(f"Must not stat unrelated session: {text}")
            return orig_stat(path, *args, **kwargs)

        def guard_readlink(path: Any) -> str:
            text = os.fsdecode(path)
            if "/Desktop/" in text.replace("\\", "/") or _on_drive("HungNAS") in text:
                raise AssertionError(f"Must not readlink guarded session: {text}")
            return orig_readlink(path)

        monkeypatch.setattr(drives, "watch", fail_watch)
        monkeypatch.setattr(os, "stat", guard_stat)
        monkeypatch.setattr(os, "readlink", guard_readlink)

        ok_res = await _phone_get(app, "/api/workspaces/starters", params={"path": str(fresh)})
        assert ok_res.status_code == 200
        _check_starters(ok_res.json()["starters"])

        deny_res = await _phone_get(app, "/api/workspaces/starters", params={"path": str(ssh)})
        assert deny_res.status_code == 403
        assert deny_res.json()["detail"] == words.NO_KNOWN_PROJECT


@pytest.mark.asyncio
async def test_git_file_worktree_env_and_volume_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    dev = home / "Developer"
    outside = tmp_path / "outside"
    (outside / ".git").mkdir(parents=True)

    gitdir_desk = dev / "gitdir-desk"
    _touch(gitdir_desk / ".git", f"gitdir: {home}/Desktop/secret/.git\n")
    _touch(gitdir_desk / "main.py", "pass\n")

    gitdir_vol = dev / "gitdir-vol"
    _touch(gitdir_vol / ".git", f"gitdir: {_on_drive('HungDrive', 'repo/.git')}\n")
    _touch(gitdir_vol / "main.py", "pass\n")

    gitdir_outside = dev / "gitdir-outside"
    _touch(gitdir_outside / ".git", f"gitdir: {outside}/.git\n")
    _touch(gitdir_outside / "main.py", "pass\n")

    worktree_cfg = dev / "worktree-cfg"
    _touch(worktree_cfg / ".git" / "config", "[core]\n\tworktree = /Users/sam/Desktop\n")
    _touch(worktree_cfg / "main.py", "pass\n")

    include_cfg = dev / "include-cfg"
    _touch(include_cfg / ".git" / "config", "[include]\n\tpath = /Users/sam/Desktop/secret.cfg\n")
    _touch(include_cfg / "main.py", "pass\n")

    safe_repo = dev / "safe-repo"
    (safe_repo / ".git").mkdir(parents=True)
    _touch(safe_repo / "main.py", "pass\n")

    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        monkeypatch.setenv(var, "/should/be/stripped")

    calls: list[tuple[tuple[Any, ...], str, dict[str, str]]] = []

    async def fake_exec(*args: Any, **kwargs: Any) -> _FakeProcess:
        calls.append((args, str(kwargs["cwd"]), dict(kwargs["env"])))
        return _FakeProcess(stdout=b" M main.py\n")

    monkeypatch.setattr(first_start.asyncio, "create_subprocess_exec", fake_exec)

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        for unsafe in (gitdir_desk, gitdir_vol, gitdir_outside, worktree_cfg, include_cfg):
            res = await _phone_get(app, "/api/workspaces/starters", params={"path": str(unsafe)})
            assert res.status_code == 200
            assert res.json()["has_git"] is False
            assert res.json()["open_files"] == 0
        assert calls == []

        safe_res = await _phone_get(app, "/api/workspaces/starters", params={"path": str(safe_repo)})
        assert safe_res.status_code == 200
        assert safe_res.json()["has_git"] is True
        assert safe_res.json()["open_files"] == 1
        assert len(calls) == 1
        args, _, env = calls[0]
        assert f"core.worktree={safe_repo.resolve()}" in args
        for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
            assert var not in env

        # Volume session starters must never spawn git status even if inspect reports has_git=True.
        calls.clear()
        vol_path = _on_drive("ExtVol", "repo")
        with monkeypatch.context() as mp:
            mp.setattr(app.state.db, "prepare_search", None)
            await app.state.db.create_session(
                session_id="s-vol",
                title="Vol",
                workspace_path=vol_path,
                model_id="default",
            )
        monkeypatch.setattr(drives, "is_connected", lambda name: True)
        monkeypatch.setattr(
            drives,
            "watch",
            lambda work, *args, **kwargs: (
                (vol_path, True)
                if work.__name__ == "check"
                else (first_start._Inspection(has_git=True, kind="code"), False)
            ),
        )
        vol_res = await _phone_get(app, "/api/workspaces/starters", params={"path": vol_path})
        assert vol_res.status_code == 200
        assert vol_res.json()["open_files"] == 0
        assert calls == []


@pytest.mark.skipif(sys.platform == "win32", reason="Only macOS has these paths")
def test_firmlink_and_nfd_home_guards() -> None:
    nfc_home = Path("/Users/Ren\u00e9")
    assert find.is_guarded_path("/Users/Rene\u0301/Desktop/secret", nfc_home) is True
    assert find.is_guarded_path("/System/Volumes/Data/Users/Ren\u00e9/Desktop/secret", nfc_home) is True
    assert find.is_guarded_path("/System/Volumes/Data/Users/Rene\u0301/Documents/doc.pdf", nfc_home) is True
    assert find.is_guarded_path("/System/Volumes/Data/Volumes/Ext/proj", nfc_home) is True
    assert first_start._volume_name("/System/Volumes/Data/Volumes/Ext/proj") == "Ext"
    assert find.is_guarded_path("/System/Volumes/Data/Users/Ren\u00e9/Developer/app", nfc_home) is False


@pytest.mark.asyncio
async def test_drive_unavailable_single_retry_and_case_insensitive_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    ext, here, lower = _drive("Ext"), _on_drive("Ext", "proj"), _on_drive("Ext", "proj").replace("Ext", "ext").replace("U:", "u:")
    monkeypatch.setattr(drives, "is_connected", lambda name: name.casefold() == ext.casefold())
    monkeypatch.setattr(drives, "connected", lambda: {ext.casefold(): b"vol-1"})

    # Active silent entry matches case-insensitively without waiting.
    monkeypatch.setattr(drives, "_silent", {ext: (b"vol-1", time.monotonic() + 120.0)})
    assert first_start._drive_unavailable(lower) is True
    assert first_start._drive_unavailable(here, consume_retry=False) is True

    # Non-mutating check leaves an expired retry window intact; direct check consumes it once.
    expired_at = time.monotonic() - 1.0
    monkeypatch.setattr(drives, "_silent", {ext: (b"vol-1", expired_at)})
    assert first_start._drive_unavailable(here, consume_retry=False) is True
    assert drives._silent[ext][1] == expired_at
    assert first_start._drive_unavailable(here) is False

    # Starters retries an expired silent drive once through drives.at with the stored key casing.
    monkeypatch.setattr(drives, "_silent", {ext: (b"vol-1", time.monotonic() - 1.0)})
    at_calls: list[str] = []
    orig_at = drives.at

    def tracked_at(path: Any, patience: float | None = None) -> None:
        at_calls.append(os.fspath(path))
        return orig_at(path, patience)

    # Observe the starters module alone. Model discovery also probes drives during startup.
    monkeypatch.setattr(first_start, "drives", SimpleNamespace(**{**vars(drives), "at": tracked_at}))
    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        res = await _mac_get(app, cfg, "/api/workspaces/starters", params={"path": lower})
        assert res.status_code == 404
    assert at_calls == [_on_drive("Ext")]


@pytest.mark.asyncio
async def test_dev_root_symlink_to_home_or_ancestor_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    dev = home / "Developer"
    _touch(dev / "real-app" / "main.py", "pass\n")
    (home / ".ssh").mkdir()
    _link(home / "work", home)
    _link(home / "repos", "/")

    assert first_start._dev_roots(home) == [str(dev.resolve())]

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        deny_res = await _phone_get(
            app, "/api/workspaces/starters", params={"path": str(home / ".ssh")}
        )
        assert deny_res.status_code == 403
        assert deny_res.json()["detail"] == words.NO_KNOWN_PROJECT

        sug_res = await _mac_get(app, cfg, "/api/workspaces/suggested")
        assert sug_res.status_code == 200
        names = [row["name"] for row in sug_res.json()["folders"]]
        assert names == ["real-app"]


@pytest.mark.asyncio
async def test_dotfile_check_configs_detected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _make_home(tmp_path, monkeypatch)
    cfg = _make_config(tmp_path, monkeypatch)
    dev = home / "Developer"

    ruff_proj = dev / "ruff-proj"
    _touch(ruff_proj / "app.py", "pass\n")
    _touch(ruff_proj / ".ruff.toml", "line-length = 100\n")

    flake_proj = dev / "flake-proj"
    _touch(flake_proj / "app.py", "pass\n")
    _touch(flake_proj / ".flake8", "[flake8]\n")

    eslint_proj = dev / "eslint-proj"
    _touch(eslint_proj / "src" / "index.js", "export const a = 1;\n")
    _touch(eslint_proj / "src" / ".eslintrc.json", "{}\n")

    eslint_link = dev / "eslint-link"
    _touch(eslint_link / "index.js", "export const a = 1;\n")
    ext_rc = _touch(tmp_path / "ext-rc", "{}\n")
    (eslint_link / ".eslintrc.json").symlink_to(ext_rc)

    app = create_app(config=cfg, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        for folder in (ruff_proj, flake_proj, eslint_proj):
            res = await _mac_get(app, cfg, "/api/workspaces/starters", params={"path": str(folder)})
            assert res.status_code == 200
            data = res.json()
            assert data["has_checks"] is True
            assert data["starters"][0]["id"] == "checks"
            _check_starters(data["starters"])

        link_res = await _mac_get(
            app, cfg, "/api/workspaces/starters", params={"path": str(eslint_link)}
        )
        assert link_res.status_code == 200
        assert link_res.json()["has_checks"] is False
