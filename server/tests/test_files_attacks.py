"""What somebody could try with a path, a link or a strange file, while it is opened or saved."""

from __future__ import annotations

import errno
import os
import random
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from support.rights import without
from fastapi.testclient import TestClient
from test_files import Mac, mac, own_surroundings

from hypergravity_server import tools, words
from hypergravity_server.files import disk, finding, saving
from hypergravity_server.files.spots import Refused, Spot, find

__all__ = ["mac", "own_surroundings"]


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    folder = tmp_path / "outside"
    folder.mkdir()
    (folder / "private.txt").write_text("private\n")
    return folder


def refused(mac: Mac, path: str) -> list[int]:
    """What everything that takes a path answers."""
    asked = mac.client.get("/api/files/open", params={**mac.here, "path": path})
    given = [
        mac.client.put("/api/files/save", params=mac.here, json={"path": path, "text": "x", "based_on": None, "base": ""}),
        mac.client.post("/api/files/new", params=mac.here, json={"path": path, "text": "x"}),
        mac.client.post("/api/files/delete", params=mac.here, json={"path": path}),
        mac.client.post("/api/files/rename", params=mac.here, json={"path": path, "to": "taken-away"}),
        mac.client.post("/api/files/rename", params=mac.here, json={"path": "b.txt", "to": path}),
    ]
    assert "private" not in "".join(answer.text for answer in (asked, *given))
    return [answer.status_code for answer in (asked, *given)]


def test_nothing_outside_is_read_or_written(mac: Mac, outside: Path) -> None:
    for path in ("../outside/private.txt", "x/../../outside/private.txt", str(outside / "private.txt"), "/etc/hosts", "a.txt/../../x"):
        assert refused(mac, path) == [403] * 6, path
    (mac.repo / "way").symlink_to(outside)
    (mac.repo / "one.txt").symlink_to(outside / "private.txt")
    for path in ("way/private.txt", "way/new.txt"):
        assert refused(mac, path) == [403] * 6, path
    assert mac.open("one.txt", 403)["detail"] == words.FILE_LEADS_OUT
    assert mac.save("one.txt", "x", None, "private\n", status=403)["detail"] == words.FILE_LEADS_OUT
    assert mac.get("folder", 403, path="way")["detail"] == words.FILE_LEADS_OUT
    assert (outside / "private.txt").read_text() == "private\n" and os.listdir(outside) == ["private.txt"]
    # The link itself lies in the project, and only the link goes.
    mac.post("delete", path="one.txt")
    assert not (mac.repo / "one.txt").is_symlink() and (outside / "private.txt").exists()
    assert (mac.repo / "b.txt").read_text() == "b\n"


def test_git_keeps_its_own_files(mac: Mac) -> None:
    settings = (mac.repo / ".git" / "config").read_text()
    (mac.repo / "g").symlink_to(".git")
    (mac.repo / "c").symlink_to(".git/config")
    (mac.repo / "sub").mkdir()
    for path in (".git/config", ".GIT/config", ".Git/hooks/post-commit", ".g\u200cit/config", "./.git/config", ".git", "sub/.git/config",
                 "sub/.git", "g/config", "g/hooks/pre-commit"):  # fmt: skip
        assert refused(mac, path) == [403] * 6, path
    assert mac.open("c", 403)["detail"] == words.FILE_IN_GIT
    assert (mac.repo / ".git" / "config").read_text() == settings
    assert not (mac.repo / ".git" / "hooks" / "pre-commit").exists()


def again(do: Callable[..., Any], *given: Any) -> None:
    """Windows says no while somebody has a file open that is moved, and every program there tries it again."""
    for _ in range(2000):
        try:
            do(*given)
            return
        except PermissionError:
            if sys.platform != "win32":
                raise
            time.sleep(0.0005)
    raise AssertionError("It was never free")


def test_a_link_that_is_put_there_meanwhile_leads_nowhere(mac: Mac, outside: Path) -> None:
    """Another program swaps a folder for a link to one outside, all the time, while we read and write."""
    inside, hidden = mac.repo / "inside", mac.repo / "hidden"
    inside.mkdir()
    (inside / "private.txt").write_text("mine\n")
    (outside / "private.txt").write_text("theirs\n")
    stop = threading.Event()

    def swap() -> None:
        while not stop.is_set():
            again(os.rename, inside, hidden)
            os.symlink(outside, inside, target_is_directory=True)
            again(os.unlink, inside)
            again(os.rename, hidden, inside)
            if sys.platform == "win32":
                # Whoever holds the folder open is waited for there, and has to get a turn.
                time.sleep(0.005)

    program = threading.Thread(target=swap)
    program.start()
    done, not_done = 0, 0
    try:
        end = time.monotonic() + 3
        while time.monotonic() < end:
            try:
                spot = find(str(mac.repo), "inside/private.txt")
                found = disk.read(spot, 1000)
                assert found.data is not None and b"theirs" not in found.data
                disk.replace(spot, b"mine %d\n" % done, found)
                done += 1
            except (Refused, disk.Changed):
                not_done += 1
    finally:
        stop.set()
        program.join()
    assert (outside / "private.txt").read_text() == "theirs\n" and os.listdir(outside) == ["private.txt"]
    # Windows keeps the folder where it is while we work in it, so little fails there.
    assert done > 10 and (not_done > 10 or sys.platform == "win32"), (done, not_done)
    assert (inside / "private.txt").read_text().startswith("mine")


def test_strange_files_hold_nobody_up(mac: Mac) -> None:
    if sys.platform != "win32":  # There pipes have no place among files.
        os.mkfifo(mac.repo / "pipe")
    (mac.repo / "folder").mkdir()
    with (mac.repo / "huge.bin").open("wb") as huge:
        huge.truncate(3 * 1024**3)
    at = time.monotonic()
    if sys.platform != "win32":
        assert mac.open("pipe", 404)["detail"] == words.NOT_A_FILE
        assert mac.save("pipe", "x", None, "", status=404)["detail"] == words.NOT_A_FILE
    assert mac.open("folder", 404)["detail"] == words.NOT_A_FILE
    huge_one = mac.open("huge.bin")
    assert (huge_one["kind"], huge_one["size"], huge_one["can_write"]) == ("large", 3 * 1024**3, False)
    assert mac.save("huge.bin", "x", huge_one["version"], status=413)["detail"] == words.FILE_TOO_LARGE
    assert mac.open("a.txt/x", 404)["detail"] == words.NO_SUCH_FILE
    assert mac.open("n" * 300, 404)["detail"] == words.NO_SUCH_FILE
    mac.open("a\0b", 404)
    assert time.monotonic() - at < 3
    (mac.repo / "huge.bin").unlink()

    # A folder where a file was a moment ago.
    first = mac.open("a.txt")
    (mac.repo / "a.txt").unlink()
    (mac.repo / "a.txt").mkdir()
    assert mac.save("a.txt", "x", first["version"], status=404)["detail"] == words.NOT_A_FILE
    assert (mac.repo / "a.txt").is_dir()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows allows no such name")
def test_a_name_with_a_line_break_is_one_name(mac: Mac) -> None:
    name = "one\nM  two.txt"
    (mac.repo / name).write_text("text\n")
    found = mac.open(name)
    assert found["path"] == name and found["marks"] == [{"line": 1, "count": 1, "kind": "new"}]
    assert mac.save(name, "more\n", found["version"])["state"] == "saved"
    assert name in [one["path"] for one in mac.get("names", query="two")["files"]]
    assert {one["name"]: one["state"] for one in mac.get("folder")["entries"]}[name] == "new"
    assert [one["path"] for one in mac.get("words", query="more")["places"]] == [name]


def test_without_the_right_nothing_changes(mac: Mac) -> None:
    closed = mac.repo / "closed"
    closed.mkdir()
    (closed / "a.txt").write_text("a\n")
    first = mac.open("closed/a.txt")
    if sys.platform == "win32":
        with without(closed, "(WD,AD,WEA,WA,DC,DE)"):
            assert mac.open("closed/a.txt")["why_not"] == "read_only"
            assert mac.save("closed/a.txt", "x", first["version"], status=403)["detail"] == words.FILE_NOT_ALLOWED
            mac.post("new", 403, path="closed/b.txt")
        with without(closed / "a.txt", "(RD,WD,DE)"):
            assert mac.open("closed/a.txt", 403)["detail"] == words.FILE_NOT_ALLOWED
        # Marked in File Explorer.
        (closed / "a.txt").chmod(0o400)
        try:
            assert mac.open("closed/a.txt")["why_not"] == "read_only"
            mac.save("closed/a.txt", "x", first["version"], status=403)
        finally:
            (closed / "a.txt").chmod(0o600)
        assert (closed / "a.txt").read_text() == "a\n"
        return
    closed.chmod(0o500)
    try:
        assert mac.open("closed/a.txt")["why_not"] == "read_only"
        assert mac.save("closed/a.txt", "x", first["version"], status=403)["detail"] == words.FILE_NOT_ALLOWED
        mac.post("new", 403, path="closed/b.txt")
        mac.post("rename", 403, path="closed/a.txt", to="b2.txt")
        closed.chmod(0o000)
        assert mac.open("closed/a.txt", 403)["detail"] == words.FILE_NOT_ALLOWED
    finally:
        closed.chmod(0o700)
    # Locked in Finder.
    subprocess.run(["chflags", "uchg", str(closed / "a.txt")], check=True)
    try:
        assert mac.open("closed/a.txt")["why_not"] == "read_only"
        mac.save("closed/a.txt", "x", first["version"], status=403)
        mac.post("rename", 403, path="closed/a.txt", to="b2.txt")
    finally:
        subprocess.run(["chflags", "nouchg", str(closed / "a.txt")], check=True)
    assert (closed / "a.txt").read_text() == "a\n" and os.listdir(closed) == ["a.txt"]


@pytest.fixture
def small_disk(tmp_path: Path) -> Iterator[Path]:
    if sys.platform != "darwin":
        pytest.skip("Only macOS makes a disk without an administrator")
    image, place = tmp_path / "small.dmg", tmp_path / "small"
    place.mkdir()
    subprocess.run(["hdiutil", "create", "-quiet", "-size", "3m", "-fs", "HFS+", "-volname", "Small", str(image)], check=True)
    subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-noautoopen", "-mountpoint", str(place), str(image)], check=True)
    try:
        yield place
    finally:
        subprocess.run(["hdiutil", "detach", "-quiet", "-force", str(place)], check=True)


def test_on_a_full_disk_the_file_stays_as_it_was(mac: Mac, small_disk: Path) -> None:
    file = small_disk / "note.txt"
    file.write_text("a line\n" * 1000)
    here = {"project": str(small_disk)}
    first = mac.client.get("/api/files/open", params={**here, "path": "note.txt"}).json()
    saved = mac.client.put("/api/files/save", params=here, json={"path": "note.txt", "text": first["text"] + "x", "based_on": first["version"]})
    assert saved.json()["state"] == "saved", saved.text
    with pytest.raises(OSError) as full, (small_disk / "rest").open("wb") as rest:
        while True:
            rest.write(b"x" * 4096)
            rest.flush()
    assert full.value.errno == errno.ENOSPC
    before = sorted(os.listdir(small_disk))
    body = {"path": "note.txt", "text": first["text"] * 20, "based_on": saved.json()["version"]}
    answer = mac.client.put("/api/files/save", params=here, json=body)
    assert (answer.status_code, answer.json()["detail"]) == (507, words.DISK_IS_FULL)
    assert file.read_text() == first["text"] + "x" and sorted(os.listdir(small_disk)) == before


def test_somebody_who_writes_at_the_last_moment_is_not_written_over(mac: Mac, monkeypatch: pytest.MonkeyPatch) -> None:
    """Between our look and our swap, by a program that replaces the file and by one that writes into it."""
    file = mac.repo / "a.txt"
    first = mac.open("a.txt")
    real, times = disk._like, 0

    def slow(old: int, about: os.stat_result, new: int) -> None:
        nonlocal times
        times += 1
        now = file.read_text()
        if times == 1:
            (mac.repo / "beside").write_text(now.replace("line 1\n", "line one\n"))
            again(os.replace, mac.repo / "beside", file)
        elif times == 2:
            with file.open("a") as more:
                more.write("last\n")
        real(old, about, new)

    monkeypatch.setattr(disk, "_like", slow)
    done = mac.save("a.txt", first["text"].replace("line 9\n", "line nine\n"), first["version"])
    assert times == 3 and done["state"] == "merged"
    text = file.read_text()
    assert "line one\n" in text and text.endswith("line 20\nlast\n") and "line nine\n" in text
    assert os.listdir(disk._ours()) == []


def test_a_volume_that_cannot_swap_is_replaced(mac: Mac, monkeypatch: pytest.MonkeyPatch) -> None:
    real = disk._rename

    def cannot(folder: int, name: str, to_folder: int, to: str, how: int) -> None:
        if how == disk._SWAP:
            raise OSError(errno.ENOTSUP, "Not here")
        real(folder, name, to_folder, to, how)

    monkeypatch.setattr(disk, "_rename", cannot)
    first = mac.open("a.txt")
    assert mac.save("a.txt", "mine\n", first["version"])["state"] == "saved"
    assert (mac.repo / "a.txt").read_text() == "mine\n"


def test_a_search_result_is_checked_again_before_showing_the_line(tmp_path: Path) -> None:
    # Git found this word in a regular file. Its name now leads to a file with keys.
    (tmp_path / ".env").write_text("KEY=marked-value\n")
    (tmp_path / "notes.txt").symlink_to(".env")
    hits = [("notes.txt", 1, 1, b"KEY")]
    assert finding._with_lines(str(tmp_path), hits) == []


async def test_the_agents_file_tools_leave_the_settings_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = tmp_path / "config.json"
    settings.write_text('{"token":"private-marker"}')
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(settings))
    (tmp_path / "alias.json").hardlink_to(settings)
    (tmp_path / "other.json").write_text('{"token":"public-marker"}')
    found = await tools.search_files(tmp_path, "token")
    assert "public-marker" in found and "private-marker" not in found
    for name in ("config.json", "alias.json"):
        with pytest.raises(tools.WorkspaceSecurityError):
            tools.read_file(tmp_path, name)


def test_the_helper_settings_are_not_project_files(mac: Mac, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = mac.repo / "config.json"
    settings.write_text('{"token":"private-marker"}')
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(settings))
    (mac.repo / "alias.json").hardlink_to(settings)
    for name in ("config.json", "alias.json"):
        mac.open(name, 403, as_text=True)
    assert mac.get("words", query="private-marker")["places"] == []


def test_links_to_keys_are_files_with_keys(mac: Mac) -> None:
    (mac.repo / ".env").write_text("KEY=marked-value\n")
    (mac.repo / "notes.md").symlink_to(".env")
    names = (".ENV", ".envrc", "prod.env", "deploy.pem", ".env.local", "id_rsa")
    for path in ("notes.md", ".env", *names):
        if path in names and path != ".ENV":
            (mac.repo / path).write_text("KEY=marked-value\n")
        found = mac.open(path)
        assert found["text"] is None and "marked-value" not in str(found), path
        assert found["kind"] == ("secret" if path in ("deploy.pem", "id_rsa") else "env"), path
        assert "marked-value" in mac.open(path, as_text=True)["text"]
    for example in (".env.example", ".env.local.example", "example.env", ".env.dist"):
        (mac.repo / example).write_text("KEY=\n")
        assert mac.open(example)["kind"] == "text"
    assert mac.get("words", query="marked")["places"] == []
    # A host name alone never identifies a phone.
    for host, status in (("192.168.1.20", 403), ("100.100.1.1", 403), ("wormhole", 403)):
        phone = TestClient(mac.client.app, headers=mac.client.headers, client=(host, 1))
        phone.portal = mac.client.portal
        asked = phone.get("/api/files/open", params={**mac.here, "path": ".env", "as_text": True})
        body = {"path": ".env", "text": "KEY=other\n", "based_on": "x"}
        saved = phone.put("/api/files/save", params=mac.here, json=body)
        assert (asked.status_code, saved.status_code) == (status, status)
        assert status == 200 or "marked-value" not in asked.text + saved.text


def test_two_writers_never_lose_what_was_typed(tmp_path: Path) -> None:
    """A person who types and saves, against a program that writes the same file as fast as it can. Every line
    that was typed is in the file, or in the question which version to take."""
    seconds, seed = float(os.environ.get("HYG_LONG", "3")), int(os.environ.get("HYG_SEED", "1"))
    folder = tmp_path / "two"
    folder.mkdir()
    file = folder / "f.txt"
    file.write_text("".join(f"line {number}\n" for number in range(40)))
    spot = Spot(os.path.realpath(folder), "f.txt")
    end = time.monotonic() + seconds
    others: list[str] = []
    failed: list[BaseException] = []
    stop = threading.Event()

    def program() -> None:
        """It knows about the person only what it reads. So it takes its line out and puts it back in, by
        reading and then writing at once, as agents do. Its own lines must all be there in the end as well."""
        chance = random.Random(seed + 1)
        number = 0
        try:
            while not stop.is_set():
                time.sleep(chance.random() * 0.06)
                with writing:
                    now = file.read_text().split("\n")
                    at = chance.randrange(len(now))
                    line = f"theirs {number}"
                    now.insert(at, line)
                    if chance.random() < 0.5:
                        (folder / "beside").write_text("\n".join(now))
                        again(os.replace, folder / "beside", file)
                    else:
                        with file.open("w") as into:
                            into.write("\n".join(now))
                others.append(line)
                number += 1
        except BaseException as exc:
            failed.append(exc)

    # The other one reads and writes in one go. What it overwrites between the two is not for us to prevent.
    writing = threading.Lock()
    real = disk._swap_in

    def swap(*given: Any) -> None:
        with writing:
            real(*given)

    chance = random.Random(seed)
    other = threading.Thread(target=program)
    typed: list[str] = []
    asked = saves = 0
    base = file.read_text()
    text = base
    version = saving.version_of(base.encode())
    disk._swap_in = swap  # type: ignore[assignment]
    try:
        other.start()
        # Give each writer its full share even if the Mac was busy.
        while not failed and (time.monotonic() < end or saves <= 20 or len(others) <= 20):
            lines = text.split("\n")
            line = f"mine {len(typed)}"
            lines.insert(chance.randrange(len(lines)), line)
            typed.append(line)
            text = "\n".join(lines)
            for _ in range(50):
                try:
                    saved = saving.bring_in(spot, text, base, version, is_secret=False)
                    break
                except disk.Changed:
                    continue
            else:
                continue
            saves += 1
            if saved.state == "clash":
                asked += 1
                # The person sees both, and takes theirs with their own lines added.
                there = saved.text.split("\n")
                missing = [one for one in typed if one in lines and one not in there]
                text, base, version = "\n".join([*missing, *there]), saved.text, saved.version
                continue
            text, base, version = saved.text, saved.text, saved.version
            here = set(text.split("\n"))
            assert here.issuperset(typed), "Something that was typed is gone"
    finally:
        stop.set()
        other.join()
        disk._swap_in = real
    assert not failed, failed
    final = set(file.read_text().split("\n")) | set(text.split("\n"))
    assert final.issuperset(typed) and set(file.read_text().split("\n")).issuperset(others)
    print(f"{saves} saves, {asked} questions, {len(others)} writes of the other one")
    assert saves > 20 and len(others) > 20


def test_thousands_of_edits_at_the_worst_moment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The same without waiting for chance: the other one writes while the new version is being written, right
    before the swap, or between two saves. Lines are put in, changed and taken out on both sides."""
    seconds, seed = float(os.environ.get("HYG_LONG", "3")), int(os.environ.get("HYG_SEED", "1"))
    chance = random.Random(seed)
    # Whether it survives a power cut is not what this is about, and it takes the most time.
    monkeypatch.setattr(disk, "_BARRIER", 0)
    monkeypatch.setattr(os, "fsync", lambda file: None)
    monkeypatch.setattr(disk, "_FRESH_NS", 0)
    folder = Path(os.path.realpath(tmp_path)) / "many"
    folder.mkdir()
    file, spot = folder / "f.txt", Spot(str(folder), "f.txt")
    number = 0

    def edit(lines: list[str], who: str) -> tuple[list[str], list[str]]:
        nonlocal number
        lines, put = list(lines), []
        for _ in range(chance.randrange(1, 4)):
            at, gone = chance.randrange(len(lines) + 1), chance.randrange(3)
            new = []
            for _ in range(chance.randrange(3)):
                number += 1
                new.append(f"{who} {number}" if chance.random() < 0.9 else chance.choice(["", "}", "    "]))
            # Nobody takes out here what the other one has just put in. That is a case of its own.
            old = [line for line in lines[at : at + gone] if not line.startswith(("mine", "theirs"))]
            kept = [line for line in lines[at : at + gone] if line.startswith(("mine", "theirs"))]
            lines[at : at + gone] = kept + new
            put += [line for line in new if line.startswith(who)]
            del old
        return lines, put

    theirs: list[str] = []

    def other_one() -> None:
        now, put = edit(file.read_text().split("\n"), "theirs")
        theirs.extend(put)
        if chance.random() < 0.5:
            (folder / "beside").write_text("\n".join(now))
            again(os.replace, folder / "beside", file)
        else:
            file.write_text("\n".join(now))

    real_fill, real_rename = disk._fill, disk._rename
    left = 0

    def fill(opened: int, data: bytes) -> None:
        nonlocal left
        real_fill(opened, data)
        if left and chance.random() < 0.3:
            left -= 1
            other_one()

    def rename(*given: Any) -> None:
        nonlocal left
        if left and given[4] == disk._SWAP and chance.random() < 0.3:
            left = 0
            other_one()
        real_rename(*given)

    monkeypatch.setattr(disk, "_fill", fill)
    monkeypatch.setattr(disk, "_rename", rename)
    runs = asked = 0
    end = time.monotonic() + seconds
    while time.monotonic() < end or runs <= 100:
        runs += 1
        base = "\n".join(chance.choice(["", "}", "a", "b", f"l{chance.randrange(9)}"]) for _ in range(chance.randrange(1, 25)))
        file.write_text(base)
        theirs.clear()
        version = saving.version_of(base.encode())
        lines, typed = edit(base.split("\n"), "mine")
        if chance.random() < 0.5:
            other_one()
        for _ in range(20):
            left = chance.randrange(3)
            try:
                saved = saving.bring_in(spot, "\n".join(lines), base, version, is_secret=False)
                break
            except disk.Changed:
                continue
        else:
            pytest.fail("All 20 save attempts raced with another edit")
        now = file.read_text()
        assert set(theirs) <= set(now.split("\n")), "Something of the other one is gone"
        if saved.state == "clash":
            asked += 1
            assert saved.text == now and not set(typed) & set(now.split("\n"))
            for place in saved.places:
                assert place["mine"][1] or place["theirs"][1]
        else:
            assert set(typed) <= set(now.split("\n")), "Something that was typed is gone"
            assert saved.text == now
    print(f"{runs} runs, {asked} questions")
    assert runs > 100 and os.listdir(folder) == ["f.txt"] and os.listdir(disk._ours()) == []
