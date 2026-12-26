"""What was in files with keys before a run, where nobody else can read it."""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

from hypergravity_server.files import keeping
from hypergravity_server.files.keeping import Keeping

KEY = bytes(range(32))
FILES = {"/p/.env": b"STRIPE_KEY=sk_live_MARKED0123456789\n", "/p/web/.env.local": b"\xff\x00MARKED\r\n", "/p/e": b""}


def store(folder: Path, key: bytes = KEY) -> Keeping:
    return Keeping(folder / "kept", lambda: key)


def test_it_comes_back_and_nobody_else_can_read_it(tmp_path: Path) -> None:
    id = store(tmp_path).keep(FILES)
    assert store(tmp_path).kept(id) == FILES
    files = [path for path in (tmp_path / "kept").rglob("*") if path.is_file()]
    everything = b"".join(str(file).encode() + file.read_bytes() for file in files)
    hashes = [make(data).hexdigest().encode() for data in FILES.values() for make in (hashlib.sha256, hashlib.sha1)]
    for secret in (b"MARKED", b"STRIPE_KEY", b".env", b"/p/", KEY, KEY.hex().encode(), *hashes):
        assert secret not in everything
    assert {stat.S_IMODE(file.stat().st_mode) for file in files} == {0o600}
    assert stat.S_IMODE((tmp_path / "kept").stat().st_mode) == 0o700


def test_the_same_twice_looks_different(tmp_path: Path) -> None:
    first, second = store(tmp_path).keep(FILES), store(tmp_path).keep(FILES)
    assert first != second and store(tmp_path).kept(first) == store(tmp_path).kept(second) == FILES
    files = [path.read_bytes() for path in (tmp_path / "kept").rglob("*") if path.is_file()]
    assert len(set(files)) == len(files)


def test_another_key_or_a_broken_file_gives_nothing_and_takes_nothing_away(tmp_path: Path) -> None:
    id = store(tmp_path).keep(FILES)
    with pytest.raises(KeyError):
        store(tmp_path, bytes(32)).kept(id)
    assert store(tmp_path).kept(id) == FILES
    files = [path for path in (tmp_path / "kept").rglob("*") if path.is_file()]
    file = max(files, key=lambda path: path.stat().st_size)
    whole = file.read_bytes()
    for broken in (whole[:-1] + bytes([whole[-1] ^ 1]), whole[: len(whole) // 2], b""):
        file.write_bytes(broken)
        with pytest.raises(KeyError):
            store(tmp_path).kept(id)
    assert file.exists()


@pytest.mark.parametrize("id", ["", ".", "..", "../kept", "a/b", "/etc/passwd", "x" * 5000, "a\0b"])
def test_an_id_from_outside_leads_nowhere(tmp_path: Path, id: str) -> None:
    store(tmp_path).keep(FILES)
    with pytest.raises(KeyError):
        store(tmp_path).kept(id)


def test_it_goes_after_thirty_days(tmp_path: Path) -> None:
    kept = store(tmp_path)
    id, now = kept.keep(FILES), time.time()
    kept.prune(now + 29 * 24 * 3600)
    assert kept.kept(id) == FILES
    kept.prune(now + 31 * 24 * 3600)
    with pytest.raises(KeyError):
        kept.kept(id)
    assert not [path for path in (tmp_path / "kept").rglob("*") if path.is_file()]


def test_a_test_never_comes_near_the_keychain(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*_: object, **__: object) -> None:
        raise AssertionError("No program may be started")

    monkeypatch.setattr(subprocess, "Popen", never)
    monkeypatch.setattr(os, "posix_spawn", never)
    monkeypatch.setenv("HYPERGRAVITY_DB", "/nowhere/test.db")
    monkeypatch.setenv("HYPERGRAVITY_KEEP_KEY", KEY.hex())
    assert keeping.key_of_this_mac() == KEY
    monkeypatch.delenv("HYPERGRAVITY_KEEP_KEY")
    assert keeping.key_of_this_mac() is None  # A helper with a folder of its own and no key keeps nothing.
