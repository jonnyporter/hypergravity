"""Deterministic project snapshots and incremental change summaries for local models."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hypergravity_server import project_text
from hypergravity_server.project_text import FILES_BEGIN, FILES_END, Base, base_of, since

# Windows looks through every file that is new before anybody may read it.
MOST_SECONDS = 8.0 if sys.platform == "win32" else 2.0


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
def _isolated_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests independent from user and system git configuration."""
    settings = tmp_path / "gitconfig"
    settings.write_text(
        "[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n"
        "[commit]\ngpgsign = false\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def make_git_project(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q")
    return folder


async def test_same_folder_gives_same_bytes_twice_and_from_a_copy(tmp_path: Path) -> None:
    repo = make_git_project(tmp_path / "one")
    write(repo / ".gitignore", "ignored.log\n")
    write(repo / "README.md", "# Plums\n")
    write(repo / "pyproject.toml", '[project]\nname = "plums"\n')
    write(repo / "src/app.py", "def main():\n    return 1\n")
    write(repo / "src/util.py", "def add(a, b):\n    return a + b\n")
    write(repo / "tests/test_app.py", "def test_main():\n    assert True\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "First")
    write(repo / "notes.txt", "untracked\n")
    write(repo / "ignored.log", "do not include\n")

    first = await base_of(str(repo), most=10_000)
    second = await base_of(str(repo), most=10_000)
    assert first == second and first.text == second.text

    other = tmp_path / "elsewhere" / "copied"
    shutil.copytree(repo, other)
    copied = await base_of(str(other), most=10_000)
    assert copied == first and copied.text == first.text

    assert first.text.startswith(FILES_BEGIN)
    assert first.text.endswith(FILES_END)
    assert first.tokens == len(first.text) // 4
    assert first.tokens <= 10_000
    assert "do not include" not in first.text
    assert "ignored.log" not in first.versions and "ignored.log" not in first.left_out
    assert "notes.txt" in first.versions

    # Project descriptors stand first, then remaining files by folder and name.
    order = ["README.md", "pyproject.toml", ".gitignore", "notes.txt", "src/app.py", "src/util.py", "tests/test_app.py"]
    positions = [first.text.index(f"=== {path} ===") for path in order]
    assert positions == sorted(positions)


async def test_one_changed_file_changes_nothing_before_its_place(tmp_path: Path) -> None:
    repo = make_git_project(tmp_path / "stable")
    write(repo / "README.md", "# Stable\n")
    write(repo / "pyproject.toml", "[project]\nname = 'stable'\n")
    write(repo / "a.py", "A = 1\n")
    write(repo / "mid/b.py", "B = 2\n")
    write(repo / "mid/c.py", "C = 3\n")
    write(repo / "z/d.py", "D = 4\n")

    before = await base_of(str(repo), most=10_000)
    write(repo / "mid/c.py", "C = 300\nEXTRA = 'longer'\n")
    after = await base_of(str(repo), most=10_000)

    place = before.text.index("=== mid/c.py ===")
    assert after.text[:place] == before.text[:place]
    assert after.text[place:] != before.text[place:]


async def test_secrets_are_left_out(tmp_path: Path) -> None:
    repo = make_git_project(tmp_path / "keys")
    write(repo / "app.py", "print('ok')\n")
    write(repo / ".env.example", "API_KEY=placeholder\n")
    secrets = {
        ".env": "SECRET_ONE=alpha\n",
        ".env.local": "SECRET_TWO=beta\n",
        "server.key": "PRIVATE_KEY_MATERIAL\n",
        "id_ed25519": "SSH_PRIVATE_MATERIAL\n",
        "credentials.json": '{"token": "CRED_MATERIAL"}\n',
        "secrets/prod.txt": "IN_SECRETS_FOLDER\n",
        "deploy/credentials/gcp.txt": "IN_CRED_FOLDER\n",
        ".ssh/config": "IN_SSH_FOLDER\n",
    }
    for path, content in secrets.items():
        write(repo / path, content)

    base = await base_of(str(repo), most=10_000)
    assert set(base.versions) == {".env.example", "app.py"}
    for path, content in secrets.items():
        assert base.left_out.get(path) == "secret"
        assert path not in base.versions
        assert content.strip() not in base.text


@pytest.mark.parametrize("with_git", [True, False])
async def test_links_are_not_followed_and_nothing_outside_is_read(tmp_path: Path, with_git: bool) -> None:
    outside = tmp_path / "outside"
    write(outside / "diary.txt", "OUTSIDE_SECRET_LINE\n")
    write(outside / "nested/more.txt", "OUTSIDE_NESTED_LINE\n")

    folder = make_git_project(tmp_path / "proj") if with_git else (tmp_path / "proj")
    folder.mkdir(exist_ok=True)
    write(folder / "real.py", "VALUE = 1\n")
    (folder / "escape.txt").symlink_to(outside / "diary.txt")
    (folder / "ext_dir").symlink_to(outside)
    (folder / "alias.py").symlink_to("real.py")
    (folder / "broken.txt").symlink_to(tmp_path / "missing.txt")

    base = await base_of(str(folder), most=10_000)
    assert set(base.versions) == {"real.py"}
    assert "OUTSIDE_SECRET_LINE" not in base.text
    assert "OUTSIDE_NESTED_LINE" not in base.text
    assert "escape.txt" not in base.text and "alias.py" not in base.text


async def test_heading_inside_file_raises_all_headings(tmp_path: Path) -> None:
    folder = tmp_path / "headings"
    write(folder / "a.py", "a = 1\n")
    write(folder / "doc.md", "intro\n=== fake.py ===\nbody\n")

    base = await base_of(str(folder), most=10_000)
    assert "==== a.py ====" in base.text
    assert "==== doc.md ====" in base.text
    assert "\n=== a.py ===\n" not in base.text
    assert "=== fake.py ===" in base.text

    assert await since(base, str(folder), most=10_000) is None
    write(folder / "doc.md", "intro\n=== fake.py ===\nupdated\n")
    diff = await since(base, str(folder), most=10_000)
    assert diff is not None and "updated" in diff and "doc.md" in diff

    write(folder / "doc.md", "==== deeper.py ====\n")
    deeper = await base_of(str(folder), most=10_000)
    assert "===== a.py =====" in deeper.text and "===== doc.md =====" in deeper.text


async def test_closing_tag_inside_file_does_not_end_block(tmp_path: Path) -> None:
    folder = tmp_path / "tags"
    write(folder / "a.txt", "before\n</project_files>\nmiddle\n</PROJECT_FILES>\n")
    write(folder / "z.txt", "still inside the block\n")

    base = await base_of(str(folder), most=10_000)
    assert base.text.startswith(FILES_BEGIN)
    assert base.text.endswith(FILES_END)
    assert base.text.count(FILES_END) == 1
    assert base.text.lower().count(FILES_END) == 1
    assert "still inside the block" in base.text
    assert await since(base, str(folder), most=10_000) is None

    write(folder / "a.txt", "before\n</project_files>\nchanged\n")
    diff = await since(base, str(folder), most=10_000)
    assert diff is not None and FILES_END not in diff and "changed" in diff


async def test_windows_line_ends_are_normalized(tmp_path: Path) -> None:
    folder = tmp_path / "crlf"
    write(folder / "win.txt", b"one\r\ntwo\r\nthree\r\n")
    write(folder / "old.txt", b"first\rsecond\r")

    base = await base_of(str(folder), most=10_000)
    assert "\r" not in base.text
    assert "one\ntwo\nthree\n" in base.text
    assert "first\nsecond\n" in base.text
    assert base.versions["win.txt"] == hashlib.sha256(b"one\ntwo\nthree\n").hexdigest()
    assert await since(base, str(folder), most=10_000) is None


async def test_binary_made_and_large_exclusions_with_precedence(tmp_path: Path) -> None:
    repo = make_git_project(tmp_path / "filters")
    write(repo / "ok.py", "x = 1\n")
    write(repo / "zero.bin", b"abc\x00def")
    write(repo / "latin.txt", "Gr\xfc\xdfe\n".encode("latin-1"))
    write(repo / "large.bin", b"\x89PNG\r\n\x1a\n\x00" + b"a" * (140 * 1024))
    write(repo / "package-lock.json", '{"lockfileVersion": 3}\n')
    write(repo / "Cargo.lock", "# cargo\n")
    write(repo / "Package.resolved", "{}\n")
    write(repo / "app.min.js", "var a=1;\n")
    write(repo / "app.js.map", '{"version": 3}\n')
    write(repo / "App.xcodeproj/project.pbxproj", "// !$*UTF8*$!\n")
    write(repo / "huge.lock", "entry = 1\n" * 20_000)
    write(repo / "gen_header.py", "# Auto-generated file.\n# DO NOT EDIT.\nX = 1\n")
    write(repo / ".gitattributes", "gen/*.py linguist-generated\ngen/keep.py -linguist-generated\n")
    write(repo / "gen/drop.py", "AUTO = 1\n")
    write(repo / "gen/keep.py", "MANUAL = 1\n")
    write(repo / "large.txt", "line of text\n" * 15_000)

    base = await base_of(str(repo), most=20_000)
    assert set(base.versions) == {".gitattributes", "gen/keep.py", "ok.py"}
    assert base.left_out == {
        "zero.bin": "binary",
        "latin.txt": "binary",
        "large.bin": "binary",
        "package-lock.json": "made",
        "Cargo.lock": "made",
        "Package.resolved": "made",
        "app.min.js": "made",
        "app.js.map": "made",
        "App.xcodeproj/project.pbxproj": "made",
        "huge.lock": "made",
        "gen_header.py": "made",
        "gen/drop.py": "made",
        "large.txt": "large",
    }

    # `.gitattributes` also works in a folder without Git.
    plain = tmp_path / "plain_attrs"
    write(plain / ".gitattributes", "*.pb.go linguist-generated=true\nkeep.pb.go linguist-generated=false\n")
    write(plain / "api.pb.go", "package api\n")
    write(plain / "keep.pb.go", "package api\n")
    plain_base = await base_of(str(plain), most=10_000)
    assert plain_base.left_out == {"api.pb.go": "made"}
    assert "keep.pb.go" in plain_base.versions


async def test_folder_without_git_skips_hidden_and_tool_folders(tmp_path: Path) -> None:
    folder = tmp_path / "no_git"
    write(folder / "README.md", "# Plain\n")
    write(folder / "src/main.py", "def run():\n    pass\n")
    write(folder / ".env", "KEY=secret\n")
    write(folder / ".hidden/skip.py", "SKIP = 1\n")
    write(folder / ".cache/entry.txt", "SKIP = 2\n")
    write(folder / "node_modules/pkg/index.js", "module.exports = 1\n")
    write(folder / "__pycache__/main.pyc", b"\x00\x01")
    write(folder / "venv/lib/mod.py", "SKIP = 3\n")
    write(folder / "DerivedData/out.txt", "SKIP = 4\n")
    write(folder / ".DS_Store", b"\x00\x00")

    base = await base_of(str(folder), most=10_000)
    assert set(base.versions) == {"README.md", "src/main.py"}
    assert base.left_out == {".env": "secret"}
    for skipped in ("node_modules", ".hidden", "DerivedData", "venv", "__pycache__"):
        assert skipped not in base.text


async def test_too_little_room_builds_map_and_keeps_most_imported_whole(tmp_path: Path) -> None:
    repo = make_git_project(tmp_path / "tight")
    pad = "# " + ("padding text " * 30) + "\n"
    write(repo / "README.md", "# Tight Project\n" + pad)
    write(repo / "core.py", "class Engine:\n    pass\n\ndef run():\n    return Engine()\n" + pad)
    write(repo / "a.py", "import core\n\ndef handle_a():\n    return core.run()\n" + pad)
    write(repo / "b.py", "from core import Engine\n\ndef handle_b():\n    return Engine()\n" + pad)
    write(repo / "c.py", "from core import run\n\ndef handle_c():\n    return run()\n" + pad)
    write(repo / "ios/View.swift", "public struct Screen {}\npublic func launch() {}\n" + pad)
    write(repo / "web/app.ts", "export interface User { id: string }\nexport function render() {}\n" + pad)
    write(repo / "cmd/srv.go", "package main\ntype Server struct{}\nfunc NewServer() {}\n" + pad)
    write(repo / "crate/lib.rs", "pub struct Config {}\npub fn start() {}\n" + pad)
    write(
        repo / "many.py",
        "".join(f"def very_long_symbol_name_number_{n:02d}():\n    return {n}\n" for n in range(25)),
    )
    write(repo / "tests/test_core.py", "import core\n\ndef test_run():\n    assert core.run()\n")

    base = await base_of(str(repo), most=520)
    assert base.tokens <= 520
    assert "Project map:" in base.text
    assert "core.py" in base.versions
    assert any(reason == "room" for reason in base.left_out.values())

    map_part = base.text.split("Project map:\n", 1)[1].split("\n\n===", 1)[0]
    map_lines = map_part.splitlines()
    assert all(len(line) <= 200 for line in map_lines)
    by_file = {line.split(": ", 1)[0]: line for line in map_lines}
    expected_paths = {
        "README.md", "core.py", "a.py", "b.py", "c.py", "many.py",
        "ios/View.swift", "web/app.ts", "cmd/srv.go", "crate/lib.rs", "tests/test_core.py",
    }
    assert expected_paths <= set(by_file)
    assert "Engine" in by_file["core.py"] and "run" in by_file["core.py"]
    assert "Screen" in by_file["ios/View.swift"] and "launch" in by_file["ios/View.swift"]
    assert "User" in by_file["web/app.ts"] and "render" in by_file["web/app.ts"]
    assert "Server" in by_file["cmd/srv.go"] and "NewServer" in by_file["cmd/srv.go"]
    assert "Config" in by_file["crate/lib.rs"] and "start" in by_file["crate/lib.rs"]


async def test_ranking_prefers_code_before_tests_small_before_large_and_preserves_order(tmp_path: Path) -> None:
    folder = tmp_path / "rank"
    # Both a_medium.py and tests/test_tiny.py fit alone in the room left after z_hub.py,
    # and a_medium.py sorts earlier by name than m_small.py, so both tie-breakers are forced.
    write(folder / "a_medium.py", "M = '" + ("m" * 265) + "'\n")
    write(folder / "m_small.py", "S = '" + ("s" * 175) + "'\n")
    write(folder / "z_hub.py", "HUB = '" + ("h" * 235) + "'\n")
    write(folder / "use1.py", "import z_hub\nU1 = '" + ("u" * 600) + "'\n")
    write(folder / "use2.py", "from z_hub import HUB\nU2 = '" + ("v" * 600) + "'\n")
    write(folder / "tests/test_tiny.py", "T = '" + ("t" * 135) + "'\n")

    base = await base_of(str(folder), most=245)
    assert base.tokens <= 245
    assert "z_hub.py" in base.versions
    assert "m_small.py" in base.versions
    assert "a_medium.py" not in base.versions
    assert "tests/test_tiny.py" not in base.versions
    # Chosen files stand in canonical order (m_small.py before z_hub.py), not weight order.
    assert base.text.index("=== m_small.py ===") < base.text.index("=== z_hub.py ===")


async def test_map_falls_back_to_folder_counts_when_even_map_exceeds_a_third(tmp_path: Path) -> None:
    folder = tmp_path / "many_files"
    for group in ("src", "lib", "tests"):
        for index in range(25):
            write(folder / group / f"module_name_{index:02d}.py", f"def fn_{index}():\n    return {index}\n")

    base = await base_of(str(folder), most=180)
    assert base.tokens <= 180
    assert "Project folders:" in base.text
    assert "src: 25 files" in base.text
    assert "lib: 25 files" in base.text
    assert "tests: 25 files" in base.text


async def test_since_changed_new_removed_renamed_left_out_and_turned_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_git_project(tmp_path / "changes")
    long_lines = [f"line {n:02d} = {n}" for n in range(1, 31)]
    write(repo / "long.py", "\n".join(long_lines) + "\n")
    write(repo / "short.py", "x = 1\n")
    write(repo / "gone.py", "OLD_GONE_CONTENT = 1\n")
    write(repo / "old_name.py", "def moved():\n    return 'moved'\n")
    write(repo / "notes.txt", "HARMLESS_BEFORE\n")
    write(repo / "big.txt", "large line\n" * 15_000)
    write(repo / "package-lock.json", '{"v": 1}\n')
    write(repo / "data.bin", b"\x00\x01\x02")
    write(repo / ".env", "EXISTING_SECRET=1\n")

    base = await base_of(str(repo), most=20_000)
    assert await since(base, str(repo), most=10_000) is None

    # Adding or editing secrets alone produces nothing.
    write(repo / ".env", "EXISTING_SECRET=2\n")
    write(repo / "secrets/new.txt", "BRAND_NEW_SECRET\n")
    assert await since(base, str(repo), most=10_000) is None

    # Changed whole file (unified diff with 3 lines of context).
    edited = list(long_lines)
    edited[14] = "line 15 = 999"
    write(repo / "long.py", "\n".join(edited) + "\n")
    # Changed short whole file (whole new text is shorter than a unified diff).
    write(repo / "short.py", "x = 2\n")
    # New file.
    write(repo / "fresh.py", "def fresh():\n    return 42\n")
    # Removed file.
    (repo / "gone.py").unlink()
    # Renamed file.
    (repo / "old_name.py").rename(repo / "new_name.py")
    # Harmless file renamed to a secret name.
    (repo / "notes.txt").rename(repo / ".env.local")
    write(repo / ".env.local", "TURNED_SECRET_VALUE\n")
    # Left-out files changed.
    write(repo / "big.txt", "large line\n" * 15_000 + "EXTRA_LARGE_SECRET_MARKER\n")
    write(repo / "package-lock.json", '{"v": 2, "marker": "LOCK_MARKER"}\n')
    write(repo / "data.bin", b"\x00\x01\x03")

    diff = await since(base, str(repo), most=10_000)
    assert diff is not None

    # Long changed file gets a unified diff with 3 lines of context.
    assert "--- a/long.py" in diff and "+++ b/long.py" in diff
    assert " line 12 = 12" in diff and "-line 15 = 15" in diff and "+line 15 = 999" in diff and " line 18 = 18" in diff
    assert "line 01 = 1" not in diff and "line 30 = 30" not in diff

    # Short changed file uses whole new text instead of a longer diff.
    assert "=== short.py ===\nx = 2" in diff and "--- a/short.py" not in diff

    # New file is shown whole.
    assert "=== fresh.py (new) ===\ndef fresh():\n    return 42" in diff

    # Removed file is one line without its old content.
    assert "removed: gone.py" in diff and "OLD_GONE_CONTENT" not in diff

    # Renamed file shows removal of old name and full text of new name.
    assert "removed: old_name.py" in diff and "new_name.py" in diff and "return 'moved'" in diff

    # Left-out files mention only the path with "changed", never their content.
    assert "changed: big.txt" in diff and "EXTRA_LARGE_SECRET_MARKER" not in diff
    assert "changed: package-lock.json" in diff and "LOCK_MARKER" not in diff
    assert "changed: data.bin" in diff

    # Renamed-to-secret file shows old harmless path removed, never the secret name or value.
    assert "removed: notes.txt" in diff
    assert ".env" not in diff and "TURNED_SECRET_VALUE" not in diff and "BRAND_NEW_SECRET" not in diff

    # File left out for "room" reports only path + changed without content.
    tight_base = await base_of(str(repo), most=180)
    room_file = next(path for path, why in tight_base.left_out.items() if why == "room")
    write(repo / room_file, "ROOM_FILE_PRIVATE_TEXT\n")
    room_diff = await since(tight_base, str(repo), most=10_000)
    assert room_diff is not None
    assert f"changed: {room_file}" in room_diff and "ROOM_FILE_PRIVATE_TEXT" not in room_diff

    # A file that was harmless in base and looks secret now by its name never appears.
    harmless = make_git_project(tmp_path / "turned")
    write(harmless / "config.txt", "mode = dev\n")
    harmless_base = await base_of(str(harmless), most=10_000)
    assert "config.txt" in harmless_base.versions
    write(harmless / "config.txt", "SECRET_AFTER_RENAME=999\n")
    orig_looks_secret = project_text.looks_secret
    monkeypatch.setattr(
        project_text, "looks_secret", lambda p: p == "config.txt" or orig_looks_secret(p)
    )
    assert await since(harmless_base, str(harmless), most=10_000) is None

    # A manually constructed Base that names a secret file still never leaks it.
    write(harmless / ".env", "REAL_SECRET=123\n")
    manual = Base(text=f"{FILES_BEGIN}\n{FILES_END}", versions={".env": "0" * 64}, left_out={}, tokens=10)
    assert await since(manual, str(harmless), most=10_000) is None


async def test_since_shrinks_largest_entries_when_over_most(tmp_path: Path) -> None:
    folder = tmp_path / "shrink"
    write(folder / "big.py", "".join(f"v{n} = {n}\n" for n in range(100)))
    write(folder / "small.py", "x = 1\n")

    base = await base_of(str(folder), most=20_000)
    write(folder / "big.py", "".join(f"v{n} = {n + 1000}\n" for n in range(100)))
    write(folder / "small.py", "x = 2\n")

    diff = await since(base, str(folder), most=80)
    assert diff is not None
    assert len(diff) // 4 <= 80
    assert "big.py: changed, read it again" in diff
    assert "x = 2" in diff


async def test_1500_small_files_under_two_seconds_and_read_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_git_project(tmp_path / "many")
    for group in range(15):
        for index in range(100):
            write(repo / f"pkg_{group:02d}/m_{index:03d}.py", f"def f_{group}_{index}():\n    return {index}\n")

    started = time.monotonic()
    base = await base_of(str(repo), most=200_000)
    elapsed = time.monotonic() - started

    assert elapsed < MOST_SECONDS
    assert len(base.versions) == 1500
    assert not base.left_out

    # Files past the reading caps count as left out for "room".
    monkeypatch.setattr(project_text, "_MAX_FILES", 10)
    capped = await base_of(str(repo), most=200_000)
    assert len(capped.versions) == 10
    assert sum(why == "room" for why in capped.left_out.values()) == 1490

    monkeypatch.setattr(project_text, "_MAX_FILES", 2_000)
    monkeypatch.setattr(project_text, "_MAX_BYTES", 500)
    byte_capped = await base_of(str(repo), most=200_000)
    assert 0 < len(byte_capped.versions) < 50
    assert sum(why == "room" for why in byte_capped.left_out.values()) > 1400


async def test_persisted_base_tracks_left_out_changes_and_equality(tmp_path: Path) -> None:
    folder = tmp_path / "persist"
    write(folder / "keep.py", "def keep():\n    return 1\n")
    write(folder / "room.py", "def old_sym():\n    return '" + ("r" * 800) + "'\n")
    write(folder / "package-lock.json", '{"v": 1}\n')
    write(folder / "big.txt", "line of text\n" * 15_000)
    write(folder / "data.bin", b"\x00\x01\x02")

    base = await base_of(str(folder), most=220)
    assert base.left_out["room.py"] == "room"
    assert base.left_out["package-lock.json"] == "made"
    assert base.left_out["big.txt"] == "large"
    assert base.left_out["data.bin"] == "binary"

    # Full round-trip through JSON preserves left_out_versions and equality.
    reloaded = Base(**json.loads(json.dumps(dataclasses.asdict(base))))
    assert reloaded == base
    assert await since(reloaded, str(folder), most=10_000) is None

    write(folder / "package-lock.json", '{"v": 2}\n')
    # Text and versions stay identical, yet Base equality reflects the changed left-out file.
    after_lock = await base_of(str(folder), most=220)
    assert after_lock.text == base.text and after_lock != base

    write(folder / "room.py", "def new_sym():\n    return '" + ("r" * 800) + "'\n")
    write(folder / "big.txt", "line of text\n" * 15_000 + "tail\n")
    write(folder / "data.bin", b"\x00\x01\x03")

    diff = await since(reloaded, str(folder), most=10_000)
    assert diff is not None
    for path in ("room.py", "package-lock.json", "big.txt", "data.bin"):
        assert f"changed: {path}" in diff

    # Even without left_out_versions, a symbol change in the map is still detected.
    bare = Base(base.text, base.versions, base.left_out, base.tokens)
    bare_diff = await since(bare, str(folder), most=10_000)
    assert bare_diff is not None and "changed: room.py" in bare_diff


async def test_since_verifies_base_versions_before_new_files_and_ignores_capped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "cap_since"
    for name in ("a_1.py", "b_2.py", "c_3.py", "d_4.py", "z_5.py"):
        write(folder / name, f"{name[0]} = 1\n")

    monkeypatch.setattr(project_text, "_MAX_FILES", 5)
    base = await base_of(str(folder), most=20_000)
    assert len(base.versions) == 5

    # Adding README.md (which sorts first) must not crowd z_5.py out or report it as changed.
    write(folder / "README.md", "# New Readme\n")
    diff = await since(base, str(folder), most=10_000)
    assert diff is not None
    assert "=== README.md (new) ===" in diff
    assert "z_5.py" not in diff

    # An actual edit to z_5.py is still read and reported.
    write(folder / "z_5.py", "z = 'UPDATED_Z5'\n")
    diff_edited = await since(base, str(folder), most=10_000)
    assert diff_edited is not None
    assert "README.md" in diff_edited and "z_5.py" in diff_edited and "UPDATED_Z5" in diff_edited

    # Hitting _MAX_BYTES while verifying earlier files must not falsely flag unread tail files as changed.
    write(folder / "z_5.py", "z = 1\n")
    write(folder / "a_1.py", "a = '" + ("x" * 140) + "'\n")
    write(folder / "b_2.py", "b = '" + ("y" * 140) + "'\n")
    monkeypatch.setattr(project_text, "_MAX_BYTES", 200)
    diff_bytes = await since(base, str(folder), most=10_000)
    assert diff_bytes is not None
    assert "a_1.py" in diff_bytes and "z_5.py" not in diff_bytes


async def test_large_binary_files_do_not_exhaust_byte_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "assets_cap"
    write(folder / "README.md", "# Assets\n")
    # 8 binary PNGs at 480 KB each (3.84 MB total) sort before src/.
    png = b"\x89PNG\r\n\x1a\n\x00" + b"p" * (480 * 1024)
    for index in range(8):
        write(folder / f"assets/img_{index:02d}.png", png)
    for index in range(20):
        write(folder / f"src/mod_{index:02d}.py", f"def fn_{index}():\n    return {index}\n")

    monkeypatch.setattr(project_text, "_MAX_BYTES", 1_000_000)
    base = await base_of(str(folder), most=50_000)
    for index in range(8):
        assert base.left_out[f"assets/img_{index:02d}.png"] == "binary"
    assert "README.md" in base.versions
    for index in range(20):
        assert f"src/mod_{index:02d}.py" in base.versions


async def test_since_trailing_newline_and_control_char_line_numbers(tmp_path: Path) -> None:
    folder = tmp_path / "newlines"
    lines = [f"line {n:03d}" for n in range(1, 201)]
    write(folder / "big.py", "\n".join(lines) + "\n")
    write(folder / "no_nl.py", "\n".join(lines))

    base = await base_of(str(folder), most=50_000)
    # Remove only the trailing newline from big.py: expect a tiny diff around line 200.
    write(folder / "big.py", "\n".join(lines))
    diff = await since(base, str(folder), most=50_000)
    assert diff is not None
    assert "No newline at end of file" in diff
    assert "line 200" in diff and "line 001" not in diff
    assert len(diff) < 500

    # Restore big.py and add a trailing newline to no_nl.py: expect a single changed line, not the whole file.
    write(folder / "big.py", "\n".join(lines) + "\n")
    write(folder / "no_nl.py", "\n".join(lines) + "\n")
    diff_add = await since(base, str(folder), most=50_000)
    assert diff_add is not None
    assert "changed: no_nl.py" in diff_add and "line 001" not in diff_add

    # Control characters like \x0c and \u2028 must not split lines or shift hunk numbers.
    ctrl_lines = [f"row {n:02d}" for n in range(1, 31)]
    ctrl_lines[1] = "row 02\x0cpart"
    ctrl_lines[3] = "row 04\u2028part"
    write(folder / "ctrl.py", "\n".join(ctrl_lines) + "\n")
    ctrl_base = await base_of(str(folder), most=50_000)
    ctrl_lines[24] = "ROW 25"
    write(folder / "ctrl.py", "\n".join(ctrl_lines) + "\n")
    diff_ctrl = await since(ctrl_base, str(folder), most=50_000)
    assert diff_ctrl is not None
    assert "@@ -22,7 +22,7 @@" in diff_ctrl


async def test_cloud_only_files_under_limit_are_skipped_without_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "icloud"
    write(folder / "local.py", "X = 1\n")
    write(folder / "cloud.py", "Y = 2\n")
    write(folder / ".gitattributes", "*.py linguist-generated\n")

    real_stat = os.stat
    real_read = project_text.disk.read
    # OneDrive marks its files in another way than iCloud does.
    elsewhere = {"st_file_attributes": 0x400000} if sys.platform == "win32" else {"st_flags": project_text._IS_ELSEWHERE}

    def fake_stat(path: object, *args: object, **kwargs: object) -> object:
        res = real_stat(path, *args, **kwargs)  # type: ignore[arg-type]
        is_asked = "dir_fd" in kwargs or (sys.platform == "win32" and kwargs.get("follow_symlinks") is False)
        if isinstance(path, str) and is_asked and os.path.basename(path) in ("cloud.py", ".gitattributes"):
            return SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_size=res.st_size, st_reparse_tag=0, **elsewhere)
        return res

    def guarded_read(spot: project_text.Spot, most: int) -> project_text.disk.Found:
        assert spot.name not in ("cloud.py", ".gitattributes")
        return real_read(spot, most)

    monkeypatch.setattr(os, "stat", fake_stat)
    monkeypatch.setattr(project_text.disk, "read", guarded_read)

    base = await base_of(str(folder), most=10_000)
    assert set(base.versions) == {"local.py"}
    assert "cloud.py" not in base.left_out


async def test_since_many_large_changes_shrinks_fast_off_event_loop(tmp_path: Path) -> None:
    folder = tmp_path / "bulk_since"
    original = "".join(f"value_{n:03d} = {n} # " + ("a" * 30) + "\n" for n in range(200))
    changed = "".join(f"value_{n:03d} = {n + 1000} # " + ("b" * 30) + "\n" for n in range(200))
    for index in range(300):
        write(folder / f"pkg/f_{index:03d}.py", original)

    base = await base_of(str(folder), most=2_000_000)
    assert len(base.versions) == 300
    for index in range(300):
        write(folder / f"pkg/f_{index:03d}.py", changed)

    ticks = 0
    done = False

    async def ticker() -> None:
        nonlocal ticks
        while not done:
            ticks += 1
            await asyncio.sleep(0.005)

    started = time.monotonic()
    tick_task = asyncio.create_task(ticker())
    try:
        diff = await since(base, str(folder), most=2_000)
    finally:
        done = True
        await tick_task
    elapsed = time.monotonic() - started

    assert diff is not None
    assert elapsed < MOST_SECONDS
    assert len(diff) // 4 <= 2_000
    assert "changed, read it again" in diff
    assert ticks > 0
