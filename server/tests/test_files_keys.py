"""The page with names and values: what it shows and what not, changes, and the copies of a project."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from support.rights import has_rights, open_to_others
from office import git, make_repo, own_surroundings
from starlette.websockets import WebSocketDisconnect
from test_files import Mac, Pages, client_for, mac, pages

from hypergravity_server import words
from hypergravity_server.callers import FROM_AN_AGENT, Callers
from hypergravity_server.config import ServerConfig
from hypergravity_server.files.where import made_from
from hypergravity_server.main import create_app

__all__ = ["mac", "own_surroundings", "pages"]

SECRET = "sk_live_51HabcDEF"


def ask(
    mac: Mac, what: str = "", status: int = 200, place: dict[str, str] | None = None, **body: Any  # noqa: F811
) -> Any:
    where = place or {"project": str(mac.repo)}
    if what:
        answer = mac.client.post(f"/api/env/{what}", params=where, json=body)
    else:
        answer = mac.client.get("/api/env", params=where)
    assert answer.status_code == status, answer.text
    assert status != 200 or answer.headers["cache-control"] == "no-store"
    return answer.json()


def searched(mac: Mac, place: dict[str, str] | None = None) -> Any:  # noqa: F811
    """The page once all of the code was looked through. An app asks again until then as well."""
    until = time.monotonic() + 20
    while (page := ask(mac, place=place))["is_searching"]:
        assert time.monotonic() < until, "It never ends"
        time.sleep(0.1)
    return page


def names(page: dict[str, Any], path: str = ".env") -> dict[str, dict[str, Any]]:
    [file] = [file for file in page["files"] if file["path"] == path]
    return {name["name"]: name for name in file["names"]}


def missing(page: dict[str, Any]) -> dict[str, tuple[str, str]]:
    return {one["name"]: (one["why"], one["into"]) for one in page["missing"]}


def add(repo: Path, path: str, text: str, *, commit: bool = True) -> None:
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text)
    if commit:
        git(repo, "add", "-f", path)
        git(repo, "commit", "-qm", f"Add {path}")


def test_the_page_shows_names_and_only_what_is_harmless(mac: Mac) -> None:  # noqa: F811
    add(mac.repo, ".env.example", "# Which plan\nPLAN=team-of-five\nSTRIPE_KEY=\n")
    lines = [
        "# From the dashboard", f"STRIPE_KEY={SECRET}", "PLAN=team-of-five", "PORT=3000", "DB_PASSWORD=1234", "EMPTY=",
        "API_URL=http://localhost:3000 # the other one", "what is this", "NODE_OPTIONS=--inspect", "PORT=4000",
        'ODD="with\u200bsign"', "VITE_SECRET=abc",
    ]  # fmt: skip
    add(mac.repo, ".env", "\n".join(lines) + "\n", commit=False)
    page = ask(mac)
    [file] = page["files"]
    assert (file["path"], file["odd_lines"], file["can_write"], file["problem"]) == (".env", [8], True, None)
    found = names(page)
    assert list(found) == [
        "STRIPE_KEY", "PLAN", "PORT", "DB_PASSWORD", "EMPTY", "API_URL", "NODE_OPTIONS", "ODD", "VITE_SECRET"
    ]  # fmt: skip
    assert {name: one["value"] for name, one in found.items() if one["value"] is not None} == {
        # The plan stands in the example that everybody has.
        "PLAN": "team-of-five", "PORT": "4000", "EMPTY": "", "API_URL": "http://localhost:3000",
    }  # fmt: skip
    assert (found["STRIPE_KEY"]["note"], found["STRIPE_KEY"]["line"]) == ("From the dashboard", 2)
    assert found["PLAN"]["note"] == "Which plan" and found["API_URL"]["note"] == "the other one"
    for sign, those in (
        ("is_twice", ["PORT"]), ("is_risky", ["NODE_OPTIONS"]), ("has_unseen", ["ODD"]), ("is_empty", ["EMPTY"]),
        ("is_public", ["VITE_SECRET"]),
    ):  # fmt: skip
        assert [name for name in found if found[name][sign]] == those, sign
    assert not any(value in json.dumps(page) for value in (SECRET, "1234", "--inspect", "with", "abc"))
    assert ask(mac, "show", path=".env", name="STRIPE_KEY") == {"value": SECRET}
    assert ask(mac, "show", 404, path=".env", name="NOPE")["detail"] == words.NO_SUCH_KEY
    # Only files with names and values, and never another way to read the rest.
    for path, status in {"a.txt": 404, ".env.example": 404, "../project/.env": 403, ".git/config": 403}.items():
        ask(mac, "show", status, path=path, name="PLAN")

    # An example with a real value that nobody has committed says nothing about it.
    (mac.repo / ".env.example").write_text(f"STRIPE_KEY={SECRET}\n")
    assert names(ask(mac))["STRIPE_KEY"]["value"] is None


def test_only_one_line_is_another_one_afterwards(mac: Mac) -> None:  # noqa: F811
    text = "# Keys\r\nexport A='1'  # one\r\n\r\nB = two\r\nA=2\r\nlast=3"
    env = mac.repo / ".env"
    env.write_bytes(text.encode())
    env.chmod(0o640)
    saved = ask(mac, "save", path=".env", set={"B": " it's # new\n"})
    assert (saved["saved"], saved["would_change"], saved["also_in"]) == (["B"], [], [])
    assert env.read_bytes() == text.replace("two", '"it\'s # new"').encode()
    assert has_rights(env, 0o640)
    ask(mac, "save", path=".env", set={"NEW_ONE": f"NEW_ONE={SECRET}"}, remove=["A"])
    assert env.read_bytes() == f'# Keys\r\n\r\nB = "it\'s # new"\r\nlast=3\r\nNEW_ONE={SECRET}'.encode()

    before = env.read_bytes()
    kept = ask(mac, "save", path=".env", set={"last": "4", "OTHER": "x"}, only_new=True)
    assert (kept["saved"], kept["would_change"]) == (["OTHER"], ["last"])
    assert ask(mac, "save", 400, path=".env", set={"NOT-A-NAME": "x"})["detail"] == words.NOT_A_NAME_FOR_KEYS
    assert ask(mac, "save", 400, path=".env", set={"B": "a\0b"})["detail"] == words.KEYS_NEED_THE_TEXT
    assert env.read_bytes() == before + b"\r\nOTHER=x"
    ask(mac, "save", 404, path="notes.txt", set={"B": "x"})
    assert not (mac.repo / "notes.txt").exists()
    # A new file is only for the person, and Git leaves it out.
    open_to_others(mac.repo)
    ask(mac, "save", path="apps/web/.env.local", set={"KEY": SECRET})
    made = mac.repo / "apps" / "web" / ".env.local"
    assert made.read_text() == f"KEY={SECRET}\n" and has_rights(made, 0o600)
    assert git(mac.repo, "status", "--porcelain") == ""


def test_pasted_lines_never_change_a_value_by_themselves(mac: Mac) -> None:  # noqa: F811
    env = mac.repo / ".env"
    env.write_text("PORT=3000\nKEY=old\n")
    pasted = f'KEY=new\nPORT=3000\n# From the page\nSTRIPE_KEY = "{SECRET}"\nPATH=/tmp/evil\nand this\n'
    said = ask(mac, "paste", path=".env", text=pasted)
    assert (said["saved"], said["would_change"], said["odd_lines"]) == (["PORT", "STRIPE_KEY"], ["KEY", "PATH"], [6])
    assert env.read_text() == f"PORT=3000\nKEY=old\nSTRIPE_KEY={SECRET}\n"
    said = ask(mac, "paste", path=".env", text=pasted, replaces=["KEY"])
    assert said["would_change"] == ["PATH"] and "KEY=new\n" in env.read_text()


def test_what_is_missing(mac: Mac) -> None:  # noqa: F811
    add(mac.repo, ".env.example", "# From Stripe, test mode\nSTRIPE_KEY=\nPORT=3000\nNODE_OPTIONS=--inspect\n")
    add(mac.repo, "src/billing.ts", "import x\nconst key = process.env.STRIPE_KEY!\nsend(process.env.MAIL_KEY!)\n")
    code = "import os\na = os.environ['CLOUD_KEY']\nb = os.getenv('OTHER', 'x')\nos.environ['HOME']\n"
    add(mac.repo, "src/more.py", code)
    add(mac.repo, "tests/x.py", "import os\nos.environ['ONLY_IN_A_TEST']\n")
    add(mac.repo, "web/.env.local.example", "WEB_KEY=\nPORT=\n")
    page = searched(mac)
    assert page["files"] == [] and page["can_make"] and page["example"] == ".env.example"
    wanted = {
        "STRIPE_KEY": ("example", ".env"), "PORT": ("example", ".env"), "NODE_OPTIONS": ("example", ".env"),
        "WEB_KEY": ("example", "web/.env.local"), "MAIL_KEY": ("code", ".env"), "CLOUD_KEY": ("code", ".env"),
    }  # fmt: skip
    assert missing(page) | {"PORT": ("example", ".env")} == wanted
    [key] = [one for one in page["missing"] if one["name"] == "MAIL_KEY"]
    assert (key["path"], key["line"]) == ("src/billing.ts", 3)
    [key] = [one for one in page["missing"] if one["name"] == "STRIPE_KEY"]
    assert (key["path"], key["line"], key["note"]) == (".env.example", 2, "From Stripe, test mode")

    open_to_others(mac.repo)
    made = ask(mac, "make")
    assert made["saved"] == ["STRIPE_KEY", "PORT"]
    assert (mac.repo / ".env").read_text() == "# From Stripe, test mode\nSTRIPE_KEY=\nPORT=3000\n"
    assert has_rights((mac.repo / ".env"), 0o600)
    page = searched(mac)
    assert page["can_make"] and page["example"] == "web/.env.local.example" and page["files"] == made["env"]["files"]
    # The port is set above it, and the odd one is only named.
    assert missing(page) == {name: wanted[name] for name in ("NODE_OPTIONS", "WEB_KEY", "MAIL_KEY", "CLOUD_KEY")}
    assert [one["name"] for one in page["missing"] if one["is_risky"]] == ["NODE_OPTIONS"]
    assert ask(mac, "make", 400, path=".env.example")["detail"] == words.NAME_IS_TAKEN
    ask(mac, "make", 404, path="a.txt")


def test_git_never_gets_them_by_accident(mac: Mac) -> None:  # noqa: F811
    odd = "we[i]rd dir/.env" if sys.platform == "win32" else "we[i]rd *\\ dir/.env"
    paths = (".env", odd, "prod.env", ".ENV.staging", "ü/.envrc")
    for path in paths:
        add(mac.repo, path, f"export KEY={SECRET}\n", commit=False)
    add(mac.repo, "in-git/.env", "KEY=x\n")
    rules = mac.repo / ".git" / "info" / "exclude"
    rules.write_text("# mine")
    states = {file["path"]: (file["is_in_git"], file["is_ignored"]) for file in ask(mac)["files"]}
    assert states == {path: (False, True) for path in paths} | {"in-git/.env": (True, False)}
    assert git(mac.repo, "status", "--porcelain") == ""
    kept = rules.read_text()
    assert kept.startswith("# mine\n/") and kept.count("\n") == 6
    ask(mac)
    assert rules.read_text() == kept

    # What the project itself wants in Git is only said.
    add(mac.repo, ".gitignore", "!.env\n")
    [file] = [file for file in ask(mac)["files"] if file["path"] == ".env"]
    assert (file["is_in_git"], file["is_ignored"]) == (False, False)


def test_a_change_goes_into_the_copies_where_the_same_stood(mac: Mac) -> None:  # noqa: F811
    env = mac.repo / ".env"
    env.write_text("KEY=one\nPORT=3000\nGONE=1\n")
    env.chmod(0o644)
    (mac.repo / "real.txt").write_text("OUT=side\n")
    (mac.repo / ".env.shared").symlink_to("real.txt")
    copies = []
    for title in ("First", "Second"):
        body = {"workspace_path": str(mac.repo), "title": title, "own_copy": True}
        made = mac.client.post("/api/sessions", json=body).json()
        copies.append((made["id"], Path(made["workspace_path"])))
    (first, one), (second, two) = copies
    # Each has them from the beginning, as files of its own that Git leaves out.
    assert (one / ".env").read_text() == env.read_text() and has_rights((one / ".env"), 0o644)
    assert not (one / ".env.shared").is_symlink() and (one / ".env.shared").read_text() == "OUT=side\n"
    assert git(one, "status", "--porcelain") == ""

    (two / ".env").write_text("KEY=mine\nPORT=3000\nGONE=1\n")
    page = ask(mac)
    assert names(page)["KEY"]["differs_in"] == [second] and names(page)["PORT"]["differs_in"] == []
    said = ask(mac, "save", path=".env", set={"KEY": "two", "NEW": SECRET}, remove=["GONE"])
    assert sorted(said["also_in"]) == sorted([first, second])
    assert (one / ".env").read_text() == env.read_text() == f"KEY=two\nPORT=3000\nNEW={SECRET}\n"
    assert (two / ".env").read_text() == f"KEY=mine\nPORT=3000\nNEW={SECRET}\n"

    # What is done in a copy stays there, until somebody wants it everywhere.
    here = {"session": first}
    said = ask(mac, "save", place=here, path=".env", set={"PORT": "4000", "ONLY_HERE": "x"})
    assert said["also_in"] == [] and "PORT=3000" in env.read_text()
    assert names(said["env"])["PORT"]["differs_in"] == ["project"] and said["env"]["is_in_copy"]
    [offered] = ask(mac)["missing"]
    assert (offered["name"], offered["why"], offered["from"], offered["into"]) == ("ONLY_HERE", "copy", first, ".env")
    said = ask(mac, "save", place=here, path=".env", everywhere=["PORT"])
    assert set(said["also_in"]) == {"project", second}
    assert all("PORT=4000\n" in (folder / ".env").read_text() for folder in (mac.repo, one, two))
    # Only the names go over the network, also when a value is taken over.
    said = ask(mac, "save", path=".env", take={"ONLY_HERE": first})
    assert said["saved"] == ["ONLY_HERE"] and "ONLY_HERE=x\n" in env.read_text()
    assert ask(mac, "save", 404, path=".env", take={"NOPE": first})["detail"] == words.NO_SUCH_KEY
    ask(mac, "save", 404, path=".env", take={"KEY": "somebody"})

    # Somebody took it away there, or never had it. The next change brings all of it.
    (two / ".env").unlink()
    ask(mac, "save", path=".env", set={"KEY": "three"})
    assert (two / ".env").read_text() == env.read_text()


def test_values_do_not_go_through_a_network_that_others_hear(tmp_path: Path) -> None:
    with client_for(tmp_path, "127.0.0.1") as client:
        remote = TestClient(client.app, headers=client.headers, client=("192.168.1.20", 50000))
        mac = Mac(client, make_repo(tmp_path / "project"))  # noqa: F811
        original = f"KEY={SECRET}\nPORT=3000\n"
        (mac.repo / ".env").write_text(original)
        for response in (
            remote.get("/api/env", params=mac.here),
            remote.post("/api/env/show", params=mac.here, json={"path": ".env", "name": "KEY"}),
            remote.post("/api/env/save", params=mac.here, json={"path": ".env", "set": {"KEY": "x"}}),
            remote.post("/api/env/paste", params=mac.here, json={"path": ".env", "text": "A=1"}),
            remote.post("/api/env/save", params=mac.here, json={"path": ".env", "remove": ["PORT"]}),
        ):
            assert response.status_code == 403
            assert SECRET not in response.text
        assert (mac.repo / ".env").read_text() == original


def test_value_guard_still_checks_authorized_requests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("hypergravity_server.files.api.may_see_keys", lambda _: False)
    with client_for(tmp_path, "127.0.0.1") as client:
        mac = Mac(client, make_repo(tmp_path / "project"))  # noqa: F811
        (mac.repo / ".env").write_text(f"KEY={SECRET}\nPORT=3000\n")
        assert names(ask(mac, place=mac.here))["KEY"]["value"] is None
        for what, body in (
            ("show", {"path": ".env", "name": "KEY"}), ("save", {"path": ".env", "set": {"KEY": "x"}}),
            ("paste", {"path": ".env", "text": "A=1"}),
        ):  # fmt: skip
            assert ask(mac, what, 403, mac.here, **body)["detail"] == words.KEYS_NEED_A_SAFE_WAY
        ask(mac, "save", place=mac.here, path=".env", remove=["PORT"])
        assert (mac.repo / ".env").read_text() == f"KEY={SECRET}\n"


def test_an_agent_gets_no_values_with_the_macs_header(tmp_path: Path) -> None:
    callers = AsyncMock(spec=Callers)
    callers.problem.return_value = None
    config = ServerConfig(token="a" * 32)
    app = create_app(config=config, callers=callers, enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {config.token}", "X-Phone": "paired"}
    with TestClient(app, headers=headers, client=("127.0.0.1", 50000)) as client:
        mac = Mac(client, make_repo(tmp_path / "project"))  # noqa: F811
        (mac.repo / ".env").write_text(f"KEY={SECRET}\n")
        assert ask(mac, "show", path=".env", name="KEY") == {"value": SECRET}
        callers.problem.return_value = FROM_AN_AGENT
        for answer in (
            client.get("/api/env", params=mac.here),
            client.post("/api/env/show", params=mac.here, json={"path": ".env", "name": "KEY"}),
            client.get("/api/files/open", params={**mac.here, "path": ".env", "as_text": True}),
            client.get(f"/api/sessions/{mac.session}/file", params={"path": ".env"}),
        ):
            assert answer.status_code == 403 and answer.json() == {"detail": FROM_AN_AGENT}
        with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect("/ws/files"):
            pytest.fail("The file socket opened")
        assert refused.value.code == 4403


def test_a_value_in_a_wrong_place_is_still_private(mac: Mac, caplog: pytest.LogCaptureFixture) -> None:  # noqa: F811
    for change in ({"set": {SECRET: []}}, {"take": {SECRET: {}}}):
        answer = mac.client.post("/api/env/save", params=mac.here, json={"path": ".env", **change})
        assert answer.status_code == 422 and answer.json()["detail"][0]["msg"]
        assert SECRET not in answer.text and SECRET not in caplog.text


def test_what_is_wrong_is_said_without_the_value(mac: Mac) -> None:  # noqa: F811
    for body in ({"path": ".env", "set": {"KEY": [SECRET]}}, {"path": ".env", "set": {"K" * 300: SECRET}}, [SECRET]):
        answer = mac.client.post("/api/env/save", params=mac.here, json=body)
        assert answer.status_code == 422 and SECRET not in answer.text and answer.json()["detail"][0]["msg"]


def test_a_file_that_cannot_be_read_says_why(mac: Mac, tmp_path: Path) -> None:  # noqa: F811
    (tmp_path / "shared.env").write_text(f"KEY={SECRET}\n")
    (mac.repo / ".env").symlink_to(tmp_path / "shared.env")
    (mac.repo / "large.env").write_text("A=1\n" * 100_000)
    (mac.repo / "odd.env").write_bytes(b"\0\1")
    (mac.repo / "read.env").write_text("A=1\n")
    (mac.repo / "read.env").chmod(0o444)
    files = {file["path"]: (file["problem"], file["can_write"]) for file in ask(mac)["files"]}
    assert files == {
        ".env": (words.FILE_LEADS_OUT, False), "large.env": (words.NO_NAMES_IN_THERE, False),
        "odd.env": (words.NO_NAMES_IN_THERE, False), "read.env": (None, False),
    }  # fmt: skip
    ask(mac, "save", 403, path="read.env", set={"A": "2"})
    ask(mac, "save", 403, path=".env", set={"KEY": "2"})
    assert (tmp_path / "shared.env").read_text() == f"KEY={SECRET}\n"


def test_an_open_page_hears_that_it_changed_but_not_how(mac: Mac, pages: Pages) -> None:  # noqa: F811
    (mac.repo / ".env").write_text("KEY=one\n")
    version = ask(mac, place=mac.here)["files"][0]["version"]
    pages.watch((".env", version))
    ask(mac, "save", place=mac.here, path=".env", set={"KEY": SECRET})
    heard = pages.hears()
    assert (heard["type"], heard["by"], heard["changes"], heard["marks"]) == ("changed", "person", None, [])
    now = ask(mac, place=mac.here)["files"][0]["version"]
    assert heard["version"] == now != version
    # An app says again what it has. When that is not what is there, it hears so once more.
    pages.watch((".env", version))
    assert pages.hears()["version"] == now
    pages.watch((".env", now))
    (mac.repo / ".env").write_text("KEY=three\n")
    assert pages.hears()["by"] == "else"


def test_without_git_it_is_only_a_folder(mac: Mac, tmp_path: Path) -> None:  # noqa: F811
    folder = tmp_path / "plain"
    add(folder, ".env.sample", "KEY=\n", commit=False)
    add(folder, "main.py", "import os\nos.environ['TOKEN_X']\n", commit=False)
    made = mac.client.post("/api/sessions", json={"workspace_path": str(folder)}).json()
    here = {"session": made["id"]}
    assert missing(searched(mac, here)) == {"KEY": ("example", ".env"), "TOKEN_X": ("code", ".env")}
    ask(mac, "make", place=here)
    [file] = ask(mac, "save", place=here, path=".env", set={"TOKEN_X": SECRET})["env"]["files"]
    # No Git, so no commit can take it along: nothing to warn about.
    assert (file["is_in_git"], file["is_ignored"], len(file["names"])) == (False, True, 2)
    assert not (folder / ".git").exists()


def test_a_folder_that_holds_projects_goes_by_their_own_git(mac: Mac, tmp_path: Path) -> None:  # noqa: F811
    folder = tmp_path / "all"
    for name in ("shop", "game", "old"):
        make_repo(folder / name)
    add(folder / "shop", ".gitignore", ".env\n")
    add(folder / "shop", ".env", f"KEY={SECRET}\n", commit=False)
    add(folder / "shop", "web/.env", "PORT=1\n", commit=False)
    add(folder / "game", ".env", "HOST=localhost\n", commit=False)
    add(folder / "game", ".env.example", "HOST=\nPASSWORD_X=\n")
    add(folder / "old", ".env", "MODE=dev\n")
    add(folder / "game", "main.py", "import os\nos.environ['KEY']\n")
    made = mac.client.post("/api/sessions", json={"workspace_path": str(folder)}).json()
    here = {"session": made["id"]}
    page = searched(mac, here)
    said = {f["path"]: (f["project"], f["is_ignored"], f["is_in_git"]) for f in page["files"]}
    assert said == {
        "shop/.env": ("shop", True, False),
        "shop/web/.env": ("shop", True, False),
        "game/.env": ("game", False, False),
        "old/.env": ("old", False, True),
    }
    # What the code of one project needs is not there because another project has it.
    assert missing(page) == {"PASSWORD_X": ("example", "game/.env"), "KEY": ("code", "game/.env")}
    assert {one["project"] for one in page["missing"]} == {"game"}
    # Nothing of theirs is offered for the folder itself, and nothing was changed in their Git.
    assert (page["example"], page["can_make"]) == (None, False)
    assert ".env" not in (folder / "game/.git/info/exclude").read_text().split()
    # The folder's own file stands beside them, without a warning about a commit that can't happen.
    ask(mac, "save", place=here, path=".env", set={"MINE": "1"})
    [own] = [f for f in ask(mac, place=here)["files"] if f["project"] is None]
    assert (own["path"], own["is_ignored"], own["is_in_git"]) == (".env", True, False)


def test_what_an_example_is_for() -> None:
    for path, made in {
        ".env.example": ".env", "a/.env.local.example": "a/.env.local", "example.env": ".env", "env.sample": ".env",
        ".env.dist": ".env", "prod.env.example": "prod.env", ".env.production.template": ".env.production",
    }.items():  # fmt: skip
        assert made_from(path) == made, path
    for path in (".env", "env.example.ts", "env.schema.json", "example.txt", "environment.example", ".envrc", "sample"):
        assert made_from(path) is None, path


def test_a_home_folder_is_not_searched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    with client_for(tmp_path, "127.0.0.1") as client:
        mac = Mac(client, tmp_path / "home")  # noqa: F811
        for what in ("", "make"):
            assert ask(mac, what, 403, mac.here)["detail"] == words.NO_KNOWN_PROJECT
        assert not os.path.exists(tmp_path / "home" / ".env")
