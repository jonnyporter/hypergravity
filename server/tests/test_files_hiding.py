"""Nobody but the person sees a value: no model that reads, searches or compares, and nothing that is kept or sent."""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest
from support.rights import has_rights
from office import git, make_repo

from hypergravity_server import git_work, tools
from hypergravity_server.files import env
from hypergravity_server.files.hiding import (
    COULD_HOLD_KEYS,
    CannotPutBack,
    Stream,
    Values,
    looks_secret,
    names_only,
    put_back,
    without_secrets,
)
from hypergravity_server.files.net import Nets
from hypergravity_server.models import title_for

KEY = "sk_live_51HabcXYZ0123456789qrst"
FILE = f"""# From the dashboard
STRIPE_KEY={KEY}
PORT=3000
EMPTY=
QUOTED="two words" # OLD=sk_test_9
PEM="-----BEGIN PRIVATE KEY-----
MIIEvQIBADANBgkqhkiG9w0BAQEFAASC
-----END PRIVATE KEY-----"
STRIPE_KEY=again
not a line
"""
SEEN = """# From the dashboard
STRIPE_KEY=(hidden: STRIPE_KEY)
PORT=(hidden: PORT)
EMPTY=
QUOTED="(hidden: QUOTED)" # (hidden: line 5)
PEM="(hidden: PEM)"
STRIPE_KEY=(hidden: STRIPE_KEY, 2)
(hidden: line 10)
"""


def put(folder: Path, path: str, text: str) -> None:
    (folder / path).parent.mkdir(parents=True, exist_ok=True)
    (folder / path).write_text(text)


# What is shown, and put back


def test_only_the_names_are_shown() -> None:
    assert names_only(".env", FILE) == SEEN
    assert put_back(".env", SEEN, FILE) == FILE
    assert names_only("server.pem", "anything") == "(hidden: everything in here)\n"
    # For a shell this line is a command, and not a name with a value.
    assert names_only(".envrc", "A = b\nexport B=c\n") == "(hidden: line 1)\nexport B=(hidden: B)\n"


def test_what_is_another_value_says_so() -> None:
    now = names_only(".env", "A=1\nB=3\nC=4\n", "A=1\nB=2\n")
    assert now == "A=(hidden: A)\nB=(hidden: B, another one)\nC=(hidden: C)\n"


def test_a_model_changes_what_it_has_not_seen() -> None:
    changed = SEEN.replace("PORT=(hidden: PORT)", "PORT=4000").replace('"(hidden: QUOTED)"', "(hidden: QUOTED)")
    lines = [line for line in changed.split("\n") if "2)" not in line]
    lines.insert(0, lines.pop(1))
    after = put_back(".env", "\n".join([*lines, "NEW=1"]).replace("\n\n", "\n"), FILE)
    assert after == FILE.replace("PORT=3000", "PORT=4000").replace("STRIPE_KEY=again\n", "").replace(
        f"# From the dashboard\nSTRIPE_KEY={KEY}\n", f"STRIPE_KEY={KEY}\n# From the dashboard\n"
    ) + "NEW=1"


@pytest.mark.parametrize("line", [
    "OTHER=(hidden: OTHER)", "X=(hidden: line 99)", "A='(hidden: PORT) and more'", "(hidden: Z)", "(hidden: PORT)",
    "OTHER=(hidden: PORT)", "X=(hidden: line 10)", "# (hidden: PORT)", "A=1 # (hidden: PORT)", "POR=(hidden: PORT)",
])  # fmt: skip
def test_a_place_without_a_value_is_refused(line: str) -> None:
    with pytest.raises(CannotPutBack):
        put_back(".env", f"{SEEN}{line}\n", FILE)


@pytest.mark.parametrize("said, is_shown", [
    ("Get it from https://dashboard.example.com/apikeys", True), ("NOTE: more is slow", True),
    ("was export B=c", False), ("before: B=c", False), ("OLD: c", False), ('{"password": "c"}', False),
    ("the old password:c", False), ("sk_live_abc before", False), ("postgres://me:c@db/app", False),
])  # fmt: skip
def test_an_old_value_in_a_comment_is_not_shown(said: str, is_shown: bool) -> None:
    for line in (f"# {said}\nA=1\n", f"A=1 # {said}\n", f"A='1' # {said}\n"):
        view = names_only(".env", line)
        assert (said in view) is is_shown and put_back(".env", view, line) == line


def test_the_pieces_of_a_key_without_quotes_are_no_names() -> None:
    text = "A=-----BEGIN PRIVATE KEY-----\nMIIEvQ\nabcdEFG==\n-----END PRIVATE KEY-----\nB=1\n"
    found = env.read(text)
    assert found.names == ["A", "B"] and found.odd_lines == [2, 3, 4]
    assert "abcdEFG" not in names_only(".env", text)


# What a program prints


def known(text: str = FILE) -> Values:
    values = Values()
    values.learn("web/.env", text)
    return values


@pytest.mark.parametrize("text, told", [
    (f"key is {KEY}.", "key is (hidden: STRIPE_KEY)."),
    ("MIIEvQIBADANBgkqhkiG9w0BAQEFAASC", "(hidden: PEM)"),
    ("on port 3000, again", "on port 3000, again"),
    (KEY[:20] + "\n", "(hidden: STRIPE_KEY)\n"),
    ("..." + KEY[-18:], "...(hidden: STRIPE_KEY)"),
    (KEY[:9], KEY[:9]),
])  # fmt: skip
def test_values_go_out_of_a_text(text: str, told: str) -> None:
    assert known().out_of(text) == told


@pytest.mark.parametrize("name, value, printed, is_hidden", [
    ("DATABASE_URL", "postgres://me:hunter2x@db.example.com/app", "password hunter2x", True),
    ("DATABASE_URL", "postgres://me:p%40ssw0rd@db.example.com/app", "password p@ssw0rd", True),
    ("DATABASE_URL", "postgres://postgres:postgres@localhost/app", "FATAL: postgres", False),
    ("CONN", "Server=db;User=me;Password=Zz9!kk;", "Zz9!kk", True),
    ("PASSPHRASE", "correct-horse-battery-staple", "correct-horse-battery-staple", True),
    ("SECRET", 'a"b\\c\u00fc99', json.dumps({"out": json.dumps({"key": 'a"b\\c\u00fc99'})}), True),
    ("SECRET", "a/b+c d&e=1", "?key=a%2Fb%2Bc%20d%26e%3D1", True),
    ("AWS_REGION", "eu-central-1", "in eu-central-1", False),
    ("KEY_PATH", "./keys/jwt.pem", "open ./keys/jwt.pem", False),
    ("PASSWORD", "development", "in development", False),
    ("SLACK", "https://hooks.slack.com/services/T0000/B0000/XXXX1234XXXXabcdXXXXXXXX",
     "XXXX1234XXXXabcdXXXXXXXX", False),
    ("SLACK", "https://hooks.slack.com/services/T0000/B0000/XXXX1234XXXXabcdXXXXXXXX",
     "POST https://hooks.slack.com/services/T0000/B0000/XXXX1234XXXXabcdXXXXXXXX", True),
])  # fmt: skip
def test_only_what_could_be_a_secret(name: str, value: str, printed: str, is_hidden: bool) -> None:
    written = env.change("", {name: value})
    assert ("(hidden: " in known(written).out_of(printed)) is is_hidden


def test_a_value_in_many_pieces() -> None:
    chance = random.Random(7)
    text = f"It says {KEY} here, sk_live_ is a beginning, and {KEY}{KEY} too. s"
    for _ in range(300):
        stream, left, told = Stream(known()), text, ""
        while left:
            size = chance.randrange(1, 12)
            told, left = told + stream.next(left[:size]), left[size:]
        assert told + stream.rest() == text.replace(KEY, "(hidden: STRIPE_KEY)")
    cut_off = Stream(known())
    assert cut_off.next(f"It is {KEY[:15]}") + cut_off.rest() == "It is (hidden: STRIPE_KEY)"


def test_a_title_has_no_key() -> None:
    assert title_for(without_secrets(f"Set STRIPE_KEY to {KEY}, please")) == "Set STRIPE_KEY to ..., please"
    assert title_for(without_secrets("Use API_TOKEN=hunter2x, please")) == "Use API_TOKEN=..., please"
    plain = "Read https://example.com/docs/start and fix react-router-dom"
    assert without_secrets(plain) == plain


# The two ways out


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = make_repo(tmp_path / "shop")
    put(repo, "web/.env", FILE)
    return repo


async def test_an_empty_session_folder_stays_under_watch(tmp_path: Path) -> None:
    folder = tmp_path / "live"
    folder.mkdir()
    nets = Nets()
    await nets.begin("s", str(folder))
    put(folder, ".env", FILE)
    nets.look("s", now=True)
    assert nets.out_of("s", KEY) == "(hidden: STRIPE_KEY)"
    put(folder, "new/.env", "NEW_KEY=another-key-1234567\n")
    await nets.begin("s", str(folder))
    assert nets.out_of("s", "another-key-1234567") == "(hidden: NEW_KEY)"


async def test_what_is_kept_and_sent(repo: Path) -> None:
    nets = Nets()
    await nets.begin("s", str(repo))
    assert git(repo, "status", "--porcelain") == ""  # Nobody takes it along by accident.
    step = {"id": KEY, "arguments_json": json.dumps({"command": f'echo "{KEY}"'}), "output": f"a\n{KEY}", "count": 3}
    kept = nets.out_of("s", step)
    assert kept["id"] == KEY and kept["count"] == 3 and kept["output"] == "a\n(hidden: STRIPE_KEY)"
    assert json.loads(kept["arguments_json"]) == {"command": 'echo "(hidden: STRIPE_KEY)"'}
    # A new value counts from the moment it is in the file, and the old one does not come back.
    put(repo, "web/.env", "STRIPE_KEY=another-key-1234567\n")
    nets._of["s"]._looked = 0
    assert nets.out_of("s", f"{KEY} another-key-1234567") == "(hidden: STRIPE_KEY) (hidden: STRIPE_KEY)"
    assert nets.out_of("other", KEY) == KEY


async def test_words_that_come_in_pieces(repo: Path) -> None:
    nets = Nets()
    await nets.begin("s", str(repo))

    def said(*events: dict[str, object]) -> list[tuple[str, object]]:
        told = [one for event in events for one in nets.events("s", event)]
        return [(str(one["type"]), one.get("delta", one.get("message"))) for one in told]

    def piece(kind: str, words: str, call: str | None = None) -> dict[str, object]:
        return {"type": kind, "message_id": "m", "tool_call_id": call, "delta": words}

    assert said(piece("content_delta", "It is sk_l"), piece("content_delta", KEY[4:])) == [
        ("content_delta", "It is "), ("content_delta", "(hidden: STRIPE_KEY)")]  # fmt: skip
    # What had to wait comes before anything else goes on, and in its place.
    assert said(piece("content_delta", "Two words"), {"type": "status", "state": "idle"}) == [
        ("content_delta", "Two word"), ("content_delta", "s"), ("status", None)]  # fmt: skip
    # Two programs that print at the same time do not get in each other's way.
    one, other = piece("tool_output_delta", KEY[:12], "1"), piece("tool_output_delta", KEY[:9], "2")
    assert said(one, other, {**one, "delta": KEY[12:]}, {**other, "delta": KEY[9:]}) == [
        ("tool_output_delta", "(hidden: STRIPE_KEY)")] * 2  # fmt: skip
    assert said({"type": "message_created", "message": {"role": "user", "content": KEY}})[0][1]["content"] == KEY


# What a model on this Mac reads and changes


async def test_the_tools_of_a_model(repo: Path) -> None:
    (repo / "notes.md").symlink_to("web/.env")
    put(repo, "server.pem", KEY)
    for path in ("web/.env", "web/.ENV", "notes.md", "server.pem"):
        read = tools.read_file(repo, path)
        assert KEY not in read and "(hidden: " in read
        assert KEY not in tools.read_workspace_file_raw(repo, path)["content"]
        assert KEY not in tools.text_of_file(repo, path, 10_000)
    for glob in ("*", "*.env", ".env", "**/.env", "*.pem"):
        assert await tools.search_files(repo, "sk_live", glob) == "No matches found."
        assert tools._search_files_python(repo.resolve(), "sk_live", glob) == "No matches found."
    put(repo, "a.py", 'KEY = os.environ["STRIPE_KEY"]\n')
    assert "a.py:1:KEY = " in await tools.search_files(repo, "STRIPE_KEY")


@pytest.mark.parametrize("is_committed", [True, False])
async def test_the_changes_of_a_file_with_keys(repo: Path, is_committed: bool) -> None:
    git(repo, "add", "-f", "web/.env")
    if is_committed:
        git(repo, "commit", "-qm", "Keys by accident")
    put(repo, "web/.env", FILE.replace(KEY, "sk_live_another"))
    diffs = [await tools.git_diff(repo), await tools.git_diff(repo, "web/.env"), await tools.git_diff(repo / "web")]
    diffs.append(next(file["diff"] for file in (await tools.get_workspace_git_changes(repo))["files"]))
    for diff in diffs:
        assert "sk_live" not in diff and "+++ b/" in diff and "STRIPE_KEY=(hidden: STRIPE_KEY" in diff
        assert ("+STRIPE_KEY=(hidden: STRIPE_KEY, another one)" in diff) is is_committed
    os.unlink(repo / "web/.env")
    assert "sk_live" not in await tools.git_diff(repo)


def test_a_model_changes_a_file_with_keys(repo: Path) -> None:
    before = (repo / "web/.env").read_bytes()
    (repo / "web/.env").write_bytes(before.replace(b"\n", b"\r\n"))
    told = tools.edit_file(repo, "web/.env", "PORT=(hidden: PORT)", "PORT=4000")
    assert "+PORT=4000" in told and "3000" not in told and KEY not in told
    assert (repo / "web/.env").read_bytes() == before.replace(b"3000", b"4000").replace(b"\n", b"\r\n")
    tools.write_file(repo, "web/.env", "STRIPE_KEY=(hidden: STRIPE_KEY)\nNEW=1\n")
    assert (repo / "web/.env").read_bytes() == f"STRIPE_KEY={KEY}\r\nNEW=1\r\n".encode()
    for path, content in [("web/.env", "B=(hidden: STRIPE_KEY)\n"), (".env.new", "STRIPE_KEY=(hidden: STRIPE_KEY)\n")]:
        with pytest.raises(ValueError, match="behind the name"):
            tools.write_file(repo, path, content)
    put(repo, "server.pem", KEY)
    with pytest.raises(ValueError, match="Only the person"):
        tools.write_file(repo, "server.pem", "")


def test_a_change_never_goes_over_somebody_else(repo: Path) -> None:
    plan = tools.preview_edit_file(repo, "a.txt", "line 1\n", "one\n").mutation_plan
    assert plan is not None
    put(repo, "a.txt", "line 1\nand a line by hand\n")
    with pytest.raises(tools.FilePreimageMismatchError):
        tools.commit_file_mutation(plan)
    assert (repo / "a.txt").read_text() == "line 1\nand a line by hand\n"
    os.chmod(repo / "a.txt", 0o640)
    tools.edit_file(repo, "a.txt", "line 1\n", "one\n")
    assert has_rights(repo / "a.txt", 0o640)
    tools.write_file(repo, "new/deep.txt", "x")
    assert has_rights(repo / "new/deep.txt", 0o644)
    if sys.platform != "win32":  # There pipes have no place among files.
        os.mkfifo(repo / "pipe")
        with pytest.raises(tools.WorkspaceSecurityError):
            tools.read_file(repo, "pipe")


# Git


def in_all_objects(repo: Path, words: str) -> bool:
    every = ["git", "cat-file", "--batch-all-objects", "--batch"]
    return words.encode() in subprocess.run(every, cwd=repo, capture_output=True, check=True).stdout


def test_git_finds_all_that_could_hold_keys(tmp_path: Path) -> None:
    names = [
        ".env", ".ENV", ".env.local", ".env.production", "prod.env", ".envrc", "id_rsa", "ID_ED25519", "server.PEM",
        "a.p12", "a.pfx", "b.key", "c.keystore", "c.jks", "d.kdbx", ".netrc", ".npmrc", ".pypirc", ".git-credentials",
        "credentials", "credentials.json", "secret.json", "secrets.yaml", "secrets.yml", "Secrets.toml",
    ]  # fmt: skip
    repo = make_repo(tmp_path / "all")
    for number, name in enumerate(names):
        put(repo, f"{number}/deep/{name}", "x")
    git(repo, "add", "-A")
    found = git(repo, "ls-files", "--", *COULD_HOLD_KEYS).splitlines()
    assert {Path(path).name for path in found} >= set(names) and all(looks_secret(name) for name in names)


@pytest.mark.parametrize("is_in_git", [True, False])
async def test_a_note_of_all_files_has_no_keys(repo: Path, is_in_git: bool) -> None:
    if is_in_git:
        put(repo, "web/.env", "STRIPE_KEY=none\n")
        git(repo, "add", "-f", "web/.env")
        git(repo, "commit", "-qm", "With an empty one")
        put(repo, "web/.env", FILE)
    put(repo, "server.pem", KEY)
    put(repo, "new.txt", "new\n")
    assert await git_work.take_snapshot(str(repo), "s", "one")
    put(repo, "web/.env", "STRIPE_KEY=another\n")
    put(repo, "new.txt", "newer\n")
    going = await git_work.go_back(str(repo), "s", "one")
    assert [file.path for file in going.files] == ["new.txt"] and (repo / "new.txt").read_text() == "new\n"
    assert (repo / "web/.env").read_text() == "STRIPE_KEY=another\n" and (repo / "server.pem").read_text() == KEY
    assert not in_all_objects(repo, KEY)


async def test_an_older_note_never_goes_over_a_value(repo: Path) -> None:
    git(repo, "add", "-f", "web/.env")
    git(repo, "commit", "-qm", "As it was once")
    git(repo, "update-ref", "refs/hypergravity/s/old", "HEAD")
    put(repo, "web/.env", "STRIPE_KEY=another\n")
    assert (await git_work.look_back(str(repo), "s", "old")).files == []


async def test_a_new_secret_in_a_known_file_is_not_committed(repo: Path) -> None:
    put(repo, "web/.env", "PORT=3000\nSTRIPE_KEY=\n")
    git(repo, "add", "-f", "web/.env")
    git(repo, "commit", "-qm", "For everybody")
    put(repo, "web/.env", "PORT=4000\nSTRIPE_KEY=\n")
    await git_work.commit(str(repo), "Another port")
    put(repo, "web/.env", f"PORT=4000\nSTRIPE_KEY={KEY}\n")
    for only in (None, ["web/.env"]):
        with pytest.raises(git_work.LooksSecret):
            await git_work.commit(str(repo), "Oops", only=only)
    assert not in_all_objects(repo, KEY)


async def test_a_pull_request_takes_no_keys_along(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when there is no main branch on this Mac."""
    git(tmp_path, "init", "-q", "--bare", "server.git")
    git(repo, "branch", "-M", "main")
    git(repo, "remote", "add", "origin", str(tmp_path / "server.git"))
    git(repo, "push", "-q", "origin", "main")
    git(repo, "remote", "set-head", "origin", "main")
    git(repo, "switch", "-qc", "topic")
    git(repo, "branch", "-qD", "main")
    put(repo, "a.txt", "new\n")
    git(repo, "commit", "-qam", "Harmless")
    pushed = []

    async def push(folder: str, **_: object) -> None:
        pushed.append(folder)
        raise git_work.GitProblem("Pushed")

    async def has_request_cli(
        remote: str | None, *, host_kind: git_work.HostKind | None = None
    ) -> git_work.HostKind | None:
        return "github"

    monkeypatch.setattr(git_work, "push", push)
    monkeypatch.setattr(git_work, "_has_request_cli", has_request_cli)
    with pytest.raises(git_work.GitProblem, match="Pushed"):
        await git_work.open_pull_request(str(repo), "Title", "", draft=False)
    put(repo, ".env", FILE)
    git(repo, "add", "-f", ".env")
    git(repo, "commit", "-qm", "Everything")
    with pytest.raises(git_work.LooksSecret):
        await git_work.open_pull_request(str(repo), "Title", "", draft=False)
    assert pushed == [str(repo)]


@pytest.mark.parametrize("is_taken_out", [True, False])
async def test_keys_in_commits_of_an_agent_stay_out_of_main(repo: Path, is_taken_out: bool) -> None:
    copy = await git_work.make_copy(str(repo), "abcdef12")
    put(Path(copy), ".env", FILE)
    git(Path(copy), "add", "-f", ".env")
    git(Path(copy), "commit", "-qm", "Everything")
    if is_taken_out:
        git(Path(copy), "rm", "-q", "--cached", ".env")
        git(Path(copy), "commit", "-qm", "Not this")
        git(repo, "config", "core.excludesFile", str(repo / "all"))
        put(repo, "all", ".env\nall\n")
    with pytest.raises(git_work.LooksSecret):
        await git_work.bring_back(copy, str(repo))
    assert git(repo, "log", "--format=%s") == "First"


def test_long_document_word_does_not_stall_secret_filtering() -> None:
    import time

    from hypergravity_server.files.hiding import has_secret

    word = "a" * 18_000
    start = time.process_time()
    assert not has_secret(word)
    assert without_secrets(word) == word
    assert time.process_time() - start < 1
    for suffix in (f'API_KEY="{KEY}"', f"API_KEY={KEY}"):
        text = f"{word} {suffix}"
        assert has_secret(text)
        assert KEY not in without_secrets(text)
