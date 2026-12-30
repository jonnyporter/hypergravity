"""Files that a person opens and changes by hand, through the routes that the apps use."""

from __future__ import annotations

import asyncio
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.types import Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect
from office import git, make_repo, own_surroundings

from hypergravity_server import words
from hypergravity_server.config import ServerConfig
from hypergravity_server.main import create_app

__all__ = ["own_surroundings"]


class Mac:
    """The helper with one session in a project, and an app next to it."""

    def __init__(self, client: TestClient, repo: Path) -> None:
        self.client, self.repo = client, repo
        made = client.post("/api/sessions", json={"workspace_path": str(repo), "title": "Work"})
        assert made.status_code in (200, 201), made.text
        self.session = made.json()["id"]
        self.here = {"session": self.session}

    def open(self, path: str, status: int = 200, **more: Any) -> dict[str, Any]:
        answer = self.client.get("/api/files/open", params={**self.here, "path": path, **more})
        assert answer.status_code == status, answer.text
        return answer.json()

    def save(self, path: str, text: str, based_on: str | None, base: str | None = None, status: int = 200) -> dict[str, Any]:
        body = {"path": path, "text": text, "based_on": based_on, "base": base}
        answer = self.client.put("/api/files/save", params=self.here, json=body)
        assert answer.status_code == status, answer.text
        return answer.json()

    def post(self, what: str, status: int = 200, **body: Any) -> dict[str, Any]:
        answer = self.client.post(f"/api/files/{what}", params=self.here, json=body)
        assert answer.status_code == status, answer.text
        return answer.json()

    def get(self, what: str, status: int = 200, **asked: Any) -> dict[str, Any]:
        answer = self.client.get(f"/api/files/{what}", params={**self.here, **asked})
        assert answer.status_code == status, answer.text
        return answer.json()


def client_for(tmp_path: Path, host: str) -> TestClient:
    app = create_app(config=ServerConfig(token="a" * 32), enable_mdns=False, enable_wormhole=False)
    return TestClient(app, headers={"Authorization": f"Bearer {'a' * 32}"}, client=(host, 50_000))


@pytest.fixture
def mac(tmp_path: Path) -> Iterator[Mac]:
    with client_for(tmp_path, "127.0.0.1") as client:
        yield Mac(client, make_repo(tmp_path / "project"))


def test_a_file_opens_with_what_its_page_needs(mac: Mac) -> None:
    git(mac.repo, "checkout", "-qb", "topic")
    text = (mac.repo / "a.txt").read_text()
    (mac.repo / "a.txt").write_text(text.replace("line 2\n", "line two\nand more\n").replace("line 9\n", ""))
    found = mac.open("a.txt")
    assert found["kind"] == "text" and found["text"].startswith("line 1\nline two\nand more\n")
    assert (found["can_write"], found["why_not"], found["line_end"], found["branch"]) == (True, None, "lf", "topic")
    assert (found["is_in_git"], found["is_ignored"], found["is_in_copy"]) == (True, False, False)
    assert found["marks"] == [
        {"line": 2, "count": 2, "kind": "changed"},
        {"line": 10, "count": 0, "kind": "gone", "lines": 1},
    ]
    (mac.repo / "new.py").write_text("a\nb\n")
    assert mac.open("new.py")["marks"] == [{"line": 1, "count": 2, "kind": "new"}]
    (mac.repo / "build").mkdir()
    (mac.repo / "build" / "x.js").write_text("a")
    built = mac.open("build/x.js")
    assert built["is_ignored"] and built["marks"] == []
    # An agent names it in full.
    assert mac.open(str(mac.repo / "a.txt"))["path"] == "a.txt"


def test_a_save_is_only_there_when_nothing_of_anybody_is_lost(mac: Mac) -> None:
    first = mac.open("a.txt")
    mine = first["text"].replace("line 3\n", "line three\n")
    saved = mac.save("a.txt", mine, first["version"])
    assert saved["state"] == "saved" and (mac.repo / "a.txt").read_text() == mine
    assert saved["marks"] == [{"line": 3, "count": 1, "kind": "changed"}]
    assert mac.open("a.txt")["version"] == saved["version"]

    # Somebody else changes another line.
    (mac.repo / "a.txt").write_text(mine.replace("line 1\n", "line 1\nin between\n"))
    more = mine.replace("line 12\n", "line twelve\n")
    merged = mac.save("a.txt", more, saved["version"])
    assert merged["state"] == "merged" and merged["who"] is None
    assert merged["changes"] == [{"line": 2, "count": 0, "lines": ["in between"]}]
    on_disk = (mac.repo / "a.txt").read_text()
    assert "in between\n" in on_disk and "line twelve\n" in on_disk

    # And now the same one.
    (mac.repo / "a.txt").write_text(on_disk.replace("line twelve", "line 12, theirs"))
    clash = mac.save("a.txt", on_disk.replace("line twelve", "line 12, mine"), merged["version"])
    assert clash["state"] == "clash" and clash["places"] == [{"mine": [13, 1], "theirs": [13, 1], "base": [13, 1]}]
    assert (mac.repo / "a.txt").read_text() == clash["theirs"]
    decided = mac.save("a.txt", on_disk.replace("line twelve", "line 12, both"), clash["version"])
    assert decided["state"] == "saved" and "line 12, both" in (mac.repo / "a.txt").read_text()


def test_a_version_that_nobody_has_any_more_needs_the_text(mac: Mac) -> None:
    text = mac.open("a.txt")["text"]
    (mac.repo / "a.txt").write_text(text.replace("line 1\n", "line one\n"))
    mine = text.replace("line 20", "line twenty")
    assert mac.save("a.txt", mine, "f" * 32) == {"state": "base_needed"}
    assert mac.save("a.txt", mine, "f" * 32, text)["state"] == "merged"
    assert (mac.repo / "a.txt").read_text() == text.replace("line 1\n", "line one\n").replace("line 20", "line twenty")


def test_everything_else_about_a_file_stays_as_it_was(mac: Mac) -> None:
    file = mac.repo / "run.sh"
    file.write_bytes(b"\xef\xbb\xbf#!/bin/sh\r\necho one\r\nlast")
    file.chmod(0o755)
    marks = {"com.apple.quarantine": "0083;65a00000;Safari;1-2-3", "user.note": "keep"}
    if sys.platform == "win32":
        marks = {"Zone.Identifier": "[ZoneTransfer]\r\nZoneId=3\r\n", "note": "keep"}
        for name, value in marks.items():
            Path(f"{file}:{name}").write_bytes(value.encode())
        subprocess.run(["icacls", str(file), "/grant", "*S-1-1-0:(R)"], check=True, capture_output=True)
        rights = subprocess.run(["icacls", str(file)], check=True, capture_output=True).stdout
    for name, value in marks.items() if sys.platform == "darwin" else ():
        subprocess.run(["xattr", "-w", name, value, str(file)], check=True)
    os.utime(file, (time.time() - 86_400, time.time() - 86_400))
    before = file.stat()
    # Only an administrator makes links to files on Windows.
    link = "run.sh" if sys.platform == "win32" else "link.sh"
    if link != "run.sh":
        (mac.repo / link).symlink_to("run.sh")

    found = mac.open(link)
    assert (found["path"], found["line_end"], found["text"]) == ("run.sh", "crlf", "#!/bin/sh\necho one\nlast")
    assert mac.save(link, "#!/bin/sh\necho one\necho two\nlast", found["version"])["state"] == "saved"
    assert file.read_bytes() == b"\xef\xbb\xbf#!/bin/sh\r\necho one\r\necho two\r\nlast"
    after = file.stat()
    assert (after.st_mode, after.st_uid, after.st_gid) == (before.st_mode, before.st_uid, before.st_gid)
    assert abs(after.st_birthtime - before.st_birthtime) < 0.001 and after.st_mtime > before.st_mtime
    if sys.platform == "win32":
        assert {name: Path(f"{file}:{name}").read_bytes().decode() for name in marks} == marks
        assert subprocess.run(["icacls", str(file)], check=True, capture_output=True).stdout == rights
    if sys.platform == "darwin":
        told = subprocess.run(["xattr", "-l", str(file)], check=True, capture_output=True, text=True).stdout
        assert "com.apple.quarantine: 0083;" in told and "user.note: keep" in told
    assert link == "run.sh" or (mac.repo / link).is_symlink()
    # Nothing is left lying around.
    assert sorted(entry.name for entry in mac.repo.iterdir()) == sorted({".git", ".gitignore", "a.txt", "b.txt", link, "run.sh"})


def test_a_mixed_file_keeps_the_end_of_each_line_that_stays(mac: Mac) -> None:
    file = mac.repo / "mixed.txt"
    file.write_bytes(b"one\r\ntwo\nthree\r\nfour\rfive")
    found = mac.open("mixed.txt")
    assert (found["line_end"], found["text"]) == ("mixed", "one\ntwo\nthree\nfour\nfive")
    mac.save("mixed.txt", "one\nnew\ntwo!\nthree\nfour\nfive", found["version"])
    assert file.read_bytes() == b"one\r\nnew\r\ntwo!\nthree\r\nfour\rfive"


def test_what_cannot_be_written_says_why(mac: Mac) -> None:
    (mac.repo / "old.txt").write_bytes("Gr\xfc\xdfe\n".encode("latin-1"))
    (mac.repo / "x.bin").write_bytes(b"a\0b")
    (mac.repo / "big.log").write_bytes(b"a line\n" * 400_000)
    (mac.repo / "huge.log").write_bytes(b"a line\n" * 900_000)
    (mac.repo / "p.png").write_bytes(b"\x89PNG")
    (mac.repo / "locked.txt").write_text("a\n")
    (mac.repo / "locked.txt").chmod(0o444)
    found = {name: mac.open(name) for name in ("old.txt", "x.bin", "big.log", "huge.log", "p.png", "locked.txt")}
    assert {name: (one["kind"], one["why_not"], one["text"] is None) for name, one in found.items()} == {
        "old.txt": ("text", "encoding", False),
        "x.bin": ("binary", "binary", True),
        "big.log": ("text", "large", False),
        "huge.log": ("large", "large", True),
        "p.png": ("picture", "binary", True),
        "locked.txt": ("text", "read_only", False),
    }
    assert not any(one["can_write"] for one in found.values())
    assert mac.save("old.txt", "x", found["old.txt"]["version"], status=400)["detail"] == words.NOT_A_TEXT
    assert mac.save("big.log", "x", found["big.log"]["version"], status=413)["detail"] == words.FILE_TOO_LARGE
    assert mac.save("locked.txt", "x", found["locked.txt"]["version"], status=403)["detail"] == words.FILE_NOT_ALLOWED
    assert mac.save("a.txt", "x\0", mac.open("a.txt")["version"], status=400)["detail"] == words.NOT_A_TEXT


def test_on_another_branch_nothing_is_brought_together(mac: Mac) -> None:
    first = mac.open("a.txt")
    git(mac.repo, "checkout", "-qb", "other")
    assert mac.save("a.txt", "mine\n", first["version"]) == {"state": "other_branch", "branch": "other"}
    assert (mac.repo / "a.txt").read_text() == first["text"]
    again = mac.open("a.txt")
    assert mac.save("a.txt", "mine\n", again["version"])["state"] == "saved"


def test_files_are_made_renamed_deleted_and_taken_back(mac: Mac) -> None:
    assert mac.post("new", path="src/deep/a.ts", text="one\n") == {"path": "src/deep/a.ts"}
    assert (mac.repo / "src/deep/a.ts").read_text() == "one\n"
    assert mac.post("new", 400, path="src/deep/a.ts", text="")["detail"] == words.NAME_IS_TAKEN
    assert mac.post("new", 400, path="a\nb.ts")["detail"] == words.NAME_DOES_NOT_WORK
    mac.post("new", path="empty", is_folder=True)
    assert (mac.repo / "empty").is_dir()

    assert mac.post("rename", path="src/deep/a.ts", to="lib/B.ts") == {"path": "lib/B.ts"}
    assert mac.post("rename", path="lib/B.ts", to="lib/b.ts") == {"path": "lib/b.ts"}
    assert os.listdir(mac.repo / "lib") == ["b.ts"]
    assert mac.post("rename", 400, path="lib/b.ts", to="a.txt")["detail"] == words.NAME_IS_TAKEN
    assert mac.post("rename", 400, path="lib", to="lib/in/itself")["detail"] == words.NAME_DOES_NOT_WORK
    mac.post("rename", 404, path="nothing", to="x")

    for path in ("lib/b.ts", "lib"):
        gone = mac.post("delete", path=path)
        assert not (mac.repo / path).exists()
        assert any(Path(os.environ["HYPERGRAVITY_TRASH"]).iterdir())
        assert mac.post("undo", undo=gone["undo"]) == {"path": path}
        assert (mac.repo / "lib/b.ts").read_text() == "one\n"
        mac.post("undo", 404, undo=gone["undo"])
    mac.post("delete", 404, path=".")


def test_names_words_and_folders(mac: Mac) -> None:
    (mac.repo / "src").mkdir()
    (mac.repo / "src" / "billing.ts").write_text("const Key = 1\nkey(2)\n")
    (mac.repo / "src" / "date_test.py").write_text("x\n")
    (mac.repo / "build").mkdir()
    (mac.repo / "build" / "billing.js").write_text("key\n")
    (mac.repo / ".gitignore").write_text("build/\n.env\n")
    (mac.repo / ".env").write_text("KEY=key\n")
    (mac.repo / "elsewhere.txt").symlink_to(mac.repo.parent / "nothing there.txt")
    mac.open("src/date_test.py")
    names = mac.get("names", query="bill")["files"]
    assert names == [{"path": "src/billing.ts", "at": [4, 5, 6, 7], "is_changed": True, "kind": "text"}]
    assert [one["path"] for one in mac.get("names", query="dtest")["files"]] == ["src/date_test.py"]
    assert mac.get("names", query=".env")["files"][0]["kind"] == "env"
    assert mac.get("names")["files"][0]["path"] == "src/date_test.py"
    assert mac.get("names", query="t", limit=1)["more"]

    places = mac.get("words", query="key")["places"]
    assert places == [
        {"path": "src/billing.ts", "line": 1, "text": "const Key = 1", "at": [6, 3]},
        {"path": "src/billing.ts", "line": 2, "text": "key(2)", "at": [0, 3]},
    ]
    assert len(mac.get("words", query="key", case=True)["places"]) == 1
    assert mac.get("words", query="k.y[(]", regex=True)["places"][0]["at"] == [0, 4]
    assert mac.get("words", 400, query="k[", regex=True)["detail"] == words.BAD_PATTERN
    assert mac.get("words", query="ke", whole=True)["places"] == []

    entries = {one["name"]: one for one in mac.get("folder")["entries"]}
    # When it was changed last, for whoever wants the newest first. Only a file has a size worth telling.
    changed = entries["src"].pop("changed_at")
    assert abs(changed - time.time()) < 3600
    assert ".git" not in entries and entries["src"] == {
        "name": "src", "path": "src", "is_folder": True, "is_ignored": False, "state": "changed", "size": None,
    }  # fmt: skip
    assert entries["a.txt"]["size"] == (mac.repo / "a.txt").stat().st_size
    assert entries["elsewhere.txt"]["size"] is None
    assert entries["build"]["is_ignored"] and entries[".env"]["is_ignored"] and entries["a.txt"]["state"] is None
    assert entries[".gitignore"]["state"] == "changed"
    inside = {one["path"]: one["state"] for one in mac.get("folder", path="src")["entries"]}
    assert inside == {"src/billing.ts": "new", "src/date_test.py": "new"}


class Pages:
    """What an app hears over its socket."""

    def __init__(self, socket: Any, mac: Mac) -> None:
        self.socket, self.mac = socket, mac

    def watch(self, *files: tuple[str, str | None]) -> None:
        self.socket.send_json({"watch": [{**self.mac.here, "path": path, "version": version} for path, version in files]})

    def hears(self, seconds: float = 5) -> dict[str, Any]:
        """The next thing. Without a limit a test would wait for ever for what does not come."""

        def give_up(*_: object) -> None:
            raise AssertionError("Nothing was heard")

        if sys.platform == "win32":
            heard: queue.Queue[dict[str, Any]] = queue.Queue()
            threading.Thread(target=lambda: heard.put(self.socket.receive_json()), daemon=True).start()
            try:
                return heard.get(timeout=seconds)
            except queue.Empty:
                give_up()
        before = signal.signal(signal.SIGALRM, give_up)
        signal.setitimer(signal.ITIMER_REAL, seconds)
        try:
            return self.socket.receive_json()
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, before)


@pytest.fixture
def pages(mac: Mac) -> Iterator[Pages]:
    with mac.client.websocket_connect("/ws/files") as socket:
        yield Pages(socket, mac)


def test_an_open_page_hears_at_once_what_others_do(mac: Mac, pages: Pages) -> None:
    file = mac.repo / "a.txt"
    first = mac.open("a.txt")
    pages.watch(("a.txt", first["version"]))
    # Once the page has said what it shows. A second list only comes after the first one is known.
    pages.watch(("a.txt", first["version"]), ("nothing.txt", "x"))
    assert pages.hears()["type"] == "gone"

    at = time.monotonic()
    other = mac.repo / "beside"
    other.write_text(first["text"].replace("line 5\n", "line five\n"))
    os.replace(other, file)
    heard = pages.hears()
    assert time.monotonic() - at < 0.3
    assert (heard["type"], heard["path"], heard["session"]) == ("changed", "a.txt", mac.session)
    assert (heard["from"], heard["by"], heard["who"]) == (first["version"], "else", None)
    assert heard["changes"] == [{"line": 5, "count": 1, "lines": ["line five"]}]
    assert heard["marks"] == [{"line": 5, "count": 1, "kind": "changed"}]
    assert heard["version"] == mac.open("a.txt")["version"]

    # Written into the same file, several times in a row.
    with file.open("a") as more:
        for number in range(3):
            more.write(f"more {number}\n")
            more.flush()
    second = pages.hears()
    assert second["from"] == heard["version"]
    assert second["changes"] == [{"line": 21, "count": 0, "lines": ["more 0", "more 1", "more 2"]}]

    # The app's own save.
    text = mac.open("a.txt")["text"]
    saved = mac.save("a.txt", text.replace("line 1\n", "line one\n"), second["version"])
    third = pages.hears()
    assert (third["version"], third["by"], third["from"]) == (saved["version"], "person", second["version"])

    file.rename(mac.repo / "c.txt")
    gone = pages.hears()
    assert (gone["type"], gone["to"]) == ("gone", "c.txt")
    file.write_text("again\n")
    back = pages.hears()
    assert (back["type"], back["from"], back["changes"]) == ("changed", None, None)


def test_an_open_page_hears_about_another_branch_first(mac: Mac, pages: Pages) -> None:
    git(mac.repo, "checkout", "-qb", "other")
    (mac.repo / "a.txt").write_text("other\n")
    git(mac.repo, "commit", "-qam", "Other")
    git(mac.repo, "checkout", "-q", "main")
    pages.watch(("a.txt", mac.open("a.txt")["version"]), ("b.txt", mac.open("b.txt")["version"]), ("nothing.txt", "x"))
    assert pages.hears()["type"] == "gone"
    git(mac.repo, "checkout", "-q", "other")
    heard = [pages.hears() for _ in range(4)]
    assert sorted((one["path"], one["type"]) for one in heard) == [
        ("a.txt", "branch"), ("a.txt", "changed"), ("b.txt", "branch"), ("nothing.txt", "branch"),
    ]  # fmt: skip
    a = [one for one in heard if one["path"] == "a.txt"]
    assert (a[0]["type"], a[0]["branch"]) == ("branch", "other") and a[1]["changes"] is None


def open_files() -> int:
    """Windows has no list of them, and there nothing is opened to watch a file."""
    return 0 if sys.platform == "win32" else len(os.listdir("/dev/fd"))


def test_without_open_pages_nothing_is_watched(mac: Mac) -> None:
    files = mac.client.app.state.files  # type: ignore[attr-defined]
    before = open_files()
    with mac.client.websocket_connect("/ws/files") as socket:
        page = Pages(socket, mac)
        page.watch(("a.txt", None), ("b.txt", None))
        assert {page.hears()["type"] for _ in range(2)} == {"changed"}
        assert (files._watcher._queue or files._watcher._poll_task) is not None and len(files._watched) == 2
    end = time.monotonic() + 2
    while files._watched and time.monotonic() < end:
        time.sleep(0.01)
    assert files._watcher._queue is None and not files._watcher._opened
    assert open_files() <= before


def test_only_the_mac_itself_opens_what_belongs_to_no_project(mac: Mac, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "note.txt").write_text("a\n")
    asked = {"project": str(elsewhere), "path": "note.txt"}
    found = mac.client.get("/api/files/open", params=asked).json()
    assert (found["can_write"], found["why_not"], found["text"]) == (True, "alone", "a\n")
    assert mac.client.get("/api/files/names", params={"project": str(elsewhere)}).status_code == 403
    app = mac.client.app
    dev_id = "test-phone"
    app.state.config.devices[dev_id] = {  # type: ignore[attr-defined]
        "key": "A" * 43,
        "secret": "B" * 43,
        "name": "Phone",
        "paired_at": "2026-01-01T00:00:00Z",
        "last_seen": "2026-01-01T00:00:00Z",
        "kind": "phone",
        "rights": "all",
    }

    def as_phone(scope_app: Any) -> Any:
        async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
            scope["phone"] = dev_id
            scope["rights"] = "all"
            await scope_app(scope, receive, send)

        return wrapped

    try:
        for host in ("192.168.1.20", "wormhole", "100.100.1.1"):
            phone = TestClient(as_phone(app), client=(host, 1))
            phone.portal = mac.client.portal
            answer = phone.get("/api/files/open", params=asked)
            assert (answer.status_code, answer.json()["detail"]) == (403, words.NO_KNOWN_PROJECT)
            assert phone.get("/api/files/open", params={**mac.here, "path": "a.txt"}).status_code == 200
    finally:
        app.state.config.devices.pop(dev_id, None)  # type: ignore[attr-defined]
    assert mac.client.get("/api/files/open", params={"path": "a.txt"}).status_code == 422


def test_names_in_two_forms_are_one_file(mac: Mac) -> None:
    if sys.platform == "darwin":
        composed, apart = (unicodedata.normalize(form, "Übung é.txt") for form in ("NFC", "NFD"))
        (mac.repo / apart).write_text("one\n")
        first, second = mac.open(composed), mac.open(apart)
        assert first["version"] == second["version"] and first["path"] == second["path"]
    assert mac.open("A.TXT")["path"] == "a.txt"
    assert asyncio.iscoroutinefunction(mac.client.app.state.files.save)  # type: ignore[attr-defined]


def test_somebody_without_the_key_hears_nothing(mac: Mac) -> None:
    stranger = TestClient(mac.client.app, client=("127.0.0.1", 1))
    stranger.portal = mac.client.portal
    for method, path in (("GET", "open?path=a.txt"), ("PUT", "save"), ("POST", "new"), ("GET", "names"), ("GET", "folder")):
        assert stranger.request(method, f"/api/files/{path}", params=mac.here).status_code == 401
    with pytest.raises(WebSocketDisconnect) as refused, stranger.websocket_connect("/ws/files"):
        pytest.fail("A stranger got in")
    assert refused.value.code == 4401
