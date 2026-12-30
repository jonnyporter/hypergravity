"""What stays of the work in other apps: the steps of a session, what it may use, its work list, and the rules for scripts."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

import pytest

from support.rights import is_private, open_to_others

from hypergravity_server import tools
from hypergravity_server.computer import scripts, words
from hypergravity_server.computer.allowed import AFTER_OUTSIDE, CLIPBOARD, Allowed, files, kind, typing
from hypergravity_server.computer.record import Record, clean
from hypergravity_server.computer.scripts import apps_of, trouble_with
from hypergravity_server.computer.work_list import WorkList

MAIL, NUMBERS = "com.apple.mail", "com.apple.Numbers"


# ---------------------------------------------------------------- what is allowed


def test_a_yes_holds_as_long_as_the_person_said(tmp_path: Path) -> None:
    open_to_others(tmp_path)
    file = tmp_path / "computer" / "allowed.json"
    allowed = Allowed(file)
    allowed.allow("a", "/work", MAIL, "Mail", "run")
    allowed.allow("a", "/work", NUMBERS, "Numbers", "session")
    allowed.allow("a", "/work", "com.apple.Notes", "Notes", "project")
    assert [allowed.until("a", "/work", app) for app in (MAIL, NUMBERS, "com.apple.Notes")] == ["run", "session", "project"]
    # Another session has only what holds for the project, and only in the same one.
    assert [allowed.until("b", "/work", app) for app in (MAIL, NUMBERS, "com.apple.Notes")] == [None, None, "project"]
    assert allowed.until("b", "/other", "com.apple.Notes") is None

    allowed.end_run("a")
    assert allowed.until("a", "/work", MAIL) is None and allowed.until("a", "/work", NUMBERS) == "session"
    # The helper starts again. What was only for one message is not even in the file.
    allowed.allow("a", "/work", MAIL, "Mail", "run")
    assert "mail" not in file.read_text() and is_private(file) and is_private(file.parent)
    again = Allowed(file)
    assert [again.until("a", "/work", app) for app in (MAIL, NUMBERS.upper(), "com.apple.Notes")] == [None, "session", "project"]
    assert not list(file.parent.glob(".allowed-*"))


def test_a_yes_can_be_taken_back(tmp_path: Path) -> None:
    allowed = Allowed(tmp_path / "allowed.json")
    for until in ("run", "session", "project"):
        allowed.allow("a", "/work", MAIL, "Mail", until)  # type: ignore[arg-type]
    allowed.allow("a", "/work", CLIPBOARD, CLIPBOARD, "session")
    allowed.allow("a", "/work", CLIPBOARD + AFTER_OUTSIDE, CLIPBOARD, "session")
    allowed.forbid("a", "/work", MAIL.upper())
    assert allowed.until("a", "/work", MAIL) is None and Allowed(tmp_path / "allowed.json").until("b", "/work", MAIL) is None
    allowed.forbid("a", "/work", CLIPBOARD)
    assert allowed.until("a", "/work", CLIPBOARD) is None and allowed.until("a", "/work", CLIPBOARD + AFTER_OUTSIDE) is None
    assert allowed.all("a", "/work") == []
    allowed.forbid("nobody", "/nowhere", "nothing")


def test_everything_that_is_allowed_in_words(tmp_path: Path) -> None:
    allowed = Allowed(tmp_path / "allowed.json")
    folder = Path("/Users/somebody/Bills & more")
    allowed.allow("a", "/work", CLIPBOARD + AFTER_OUTSIDE, CLIPBOARD, "run")
    allowed.allow("a", "/work", files("com.apple.mail", folder), words.folder_in(folder.name, "Mail"), "session")
    allowed.allow("a", "/work", typing(MAIL), "Mail", "session")
    allowed.allow("a", "/work", NUMBERS, "Numbers", "run")
    allowed.allow("a", "/work", NUMBERS, "Numbers", "project")
    allowed.allow("a", "/work", MAIL, "Mail", "run")
    found = allowed.all("a", "/work")
    assert [(one["kind"], one["line"], one["until"]) for one in found] == [
        ("app", "Mail", "run"),
        ("app", "Numbers", "project"),
        ("files", "Files from Bills & more in Mail", "session"),
        ("clipboard", "The clipboard", "run"),
        ("typing", "Typing in Mail", "session"),
    ]
    assert [kind(one["what"]) for one in found] == [one["kind"] for one in found]
    # What stands there is what takes it back.
    for one in found:
        allowed.forbid("a", "/work", one["what"])
    assert not allowed.all("a", "/work")


def test_the_switch_of_a_session(tmp_path: Path) -> None:
    allowed = Allowed(tmp_path / "allowed.json")
    assert allowed.is_on("a") and allowed.chosen("a") is None
    allowed.switch("a", True)
    allowed.allow("a", "/work", MAIL, "Mail", "session")
    allowed.allow("a", "/work", NUMBERS, "Numbers", "run")
    allowed.switch("a", False)
    assert not allowed.is_on("a") and allowed.until("a", "/work", NUMBERS) is None
    # Switched on again it knows what the person said before.
    allowed.switch("a", True)
    assert Allowed(tmp_path / "allowed.json").is_on("a") and allowed.until("a", "/work", MAIL) == "session"
    allowed.forget("a")
    assert "a" not in json.loads((tmp_path / "allowed.json").read_text())["sessions"]


def test_the_switch_of_the_whole_mac(tmp_path: Path) -> None:
    file = tmp_path / "allowed.json"
    # A file from before this switch was there.
    file.write_text(json.dumps({"sessions": {"old": {"is_on": True}}, "projects": {}}))
    allowed = Allowed(file)
    assert allowed.is_on_here and allowed.is_on("anybody")
    allowed.switch("quiet", False)
    allowed.keep_out(["old", "night"])
    assert [allowed.is_on(one) for one in ("old", "night", "quiet")] == [True, False, False]
    allowed.allow("old", "/work", MAIL, "Mail", "run")
    allowed.switch_here(False)
    # Off is off for everybody, and stays it after the next start.
    assert not Allowed(file).is_on_here and not any(allowed.is_on(one) for one in ("old", "night", "quiet", "new"))
    assert allowed.until("old", "/work", MAIL) is None
    allowed.switch("alone", True)
    assert allowed.is_on("alone") and not allowed.is_on("new")
    allowed.switch_here(True)
    assert [Allowed(file).is_on(one) for one in ("old", "new", "night", "quiet")] == [True, True, False, False]


def test_how_much_is_asked_is_kept(tmp_path: Path) -> None:
    file = tmp_path / "allowed.json"
    allowed = Allowed(file)
    assert allowed.asks == "each"
    for asks in ("never", "serious", "each"):
        allowed.ask(asks)
        assert Allowed(file).asks == asks and Allowed(file).is_on_here
    with pytest.raises(ValueError):
        allowed.ask("sometimes")
    # Only one of the known words asks less.
    for strange in ('"NEVER"', "true", "1", "null", '["never"]', '{"never": 1}'):
        file.write_text('{"is_on": true, "asks": ' + strange + "}")
        assert Allowed(file).asks == "each" and Allowed(file).is_on_here


@pytest.mark.parametrize("broken", ["", "no json", "[]", "null", '{"is_on": 1}', '{"is_on": null, "sessions": null}'])
def test_a_broken_file_allows_nothing(tmp_path: Path, broken: str) -> None:
    (tmp_path / "allowed.json").write_text(broken)
    allowed = Allowed(tmp_path / "allowed.json")
    assert not allowed.is_on("a") and allowed.until("a", "/work", MAIL) is None
    allowed.switch("a", True)
    again = Allowed(tmp_path / "allowed.json")
    assert again.is_on("a") and not again.is_on("b")


# ---------------------------------------------------------------- the record


def step(**more: Any) -> dict[str, Any]:
    return {
        "at": "2026-12-24T10:00:00Z", "seconds": 0.4, "call": "c1", "app": {"id": MAIL, "name": "Mail"},
        "window": {"n": 1, "title": "Expenses"}, "do": "press", "given": {"thing": "e19"},
        "thing": {"role": "button", "name": "Send"}, "means": None, "said": None, "status": "OK", "why": None, "notes": [],
        "changes": [], "stakes": [], "asked": None, "outside": [], "files": {}, **more,
    }  # fmt: skip


def test_steps_are_counted_and_kept(tmp_path: Path) -> None:
    open_to_others(tmp_path)
    record = Record(tmp_path / "a")
    assert record.count == 0 and record.steps() == []
    assert [record.add(step())["n"] for _ in range(3)] == [1, 2, 3]
    again = Record(tmp_path / "a")
    assert again.count == 3 and again.add(step(do="write"))["n"] == 4
    assert [one["n"] for one in again.steps()] == [1, 2, 3, 4] and [one["n"] for one in again.steps(2)] == [3, 4]
    assert is_private(tmp_path / "a" / "steps.jsonl") and is_private(tmp_path / "a")


def test_a_line_that_was_cut_off_does_no_harm(tmp_path: Path) -> None:
    record = Record(tmp_path / "a")
    record.add(step())
    with (tmp_path / "a" / "steps.jsonl").open("a") as file:
        file.write('{"n": 2, "at": "20\n')
    again = Record(tmp_path / "a")
    assert again.add(step())["n"] == 3
    assert [one["n"] for one in again.steps()] == [1, 3] and again.outside() == []


def test_the_same_look_is_one_file(tmp_path: Path) -> None:
    open_to_others(tmp_path)
    record = Record(tmp_path / "a")
    assert record.keep_look({"title": "One"}) == record.keep_look({"title": "One"}) == "looks/1.json"
    assert record.keep_look({"title": "Two"}) == "looks/2.json"
    assert Record(tmp_path / "a").keep_look({"title": "Two"}) == "looks/3.json"
    kept = record.file("looks/2.json")
    assert kept is not None and json.loads(kept.read_text()) == {"title": "Two"} and is_private(kept)
    # The look came first here, so it made the folder of the steps as well.
    record.add(step())
    assert is_private(tmp_path / "a" / "steps.jsonl")


def test_only_names_of_the_record_lead_to_a_file(tmp_path: Path) -> None:
    record = Record(tmp_path / "a")
    record.add(step())
    record.keep_picture("pictures/1-after.jpg", b"jpeg")
    (tmp_path / "secret.jpg").write_bytes(b"")
    assert record.file("pictures/1-after.jpg")
    for name in ("pictures/2-after.jpg", "steps.jsonl", "pictures/../steps.jsonl", "../secret.jpg", "/etc/hosts", "pictures/1-after.jpg\n", ""):
        assert record.file(name) is None, name


def test_what_was_read_from_outside_is_known_again(tmp_path: Path) -> None:
    record = Record(tmp_path / "a")
    record.add(step(outside=[{"source": "Mail", "text": "Pay this"}]))
    record.add(step())
    record.add(step(outside=[{"source": "example.com", "text": "Hello"}]))
    assert [(text.source, text.text, text.at) for text in Record(tmp_path / "a").outside()] == [
        ("Mail", "Pay this", "2026-12-24T10:00:00Z"),
        ("example.com", "Hello", "2026-12-24T10:00:00Z"),
    ]


def test_pictures_and_looks_go_after_a_week(tmp_path: Path) -> None:
    record = Record(tmp_path / "a")
    record.add(step())
    record.keep_look({"title": "Old"})
    record.keep_picture("pictures/1-before.jpg", b"old")
    record.keep_picture("pictures/2-after.jpg", b"new")
    week_ago = time.time() - 8 * 24 * 3600
    for name in ("looks/1.json", "pictures/1-before.jpg", "steps.jsonl"):
        os.utime(tmp_path / "a" / name, (week_ago, week_ago))
    clean(tmp_path)
    assert record.file("looks/1.json") is None and record.file("pictures/1-before.jpg") is None
    assert record.file("pictures/2-after.jpg") and record.steps()
    clean(tmp_path / "nowhere")


# ---------------------------------------------------------------- the work list


def test_the_helper_counts(tmp_path: Path) -> None:
    open_to_others(tmp_path)
    file = tmp_path / "a" / "work_list.json"
    work = WorkList(file)
    assert work.in_words() == "" and "Give all items first" in work.told()
    assert work.start(["R-1", "R-2", "R-3", "R-4", "R-5"]) == "0 of 5 done.\nNext: 1 R-1\n2 R-2\n3 R-3\n… and 2 more"
    work.set(1, "done")
    work.set(2, "skipped", "No date on it")
    assert work.set(3, "failed") == "1 of 5 done, 1 skipped, 1 did not work, 2 left.\nNext: 4 R-4\n5 R-5"
    again = WorkList(file)
    assert again.as_data() == {
        "items": [
            {"text": "R-1", "state": "done"},
            {"text": "R-2", "state": "skipped", "note": "No date on it"},
            {"text": "R-3", "state": "failed"},
            {"text": "R-4", "state": "open"},
            {"text": "R-5", "state": "open"},
        ],
        "counts": {"done": 1, "skipped": 1, "failed": 1, "open": 2},
        "words": "1 of 5 done, 1 skipped, 1 did not work, 2 left",
    }
    again.set(4, "done")
    assert again.set(5, "done") == "3 of 5 done, 1 skipped, 1 did not work. Nothing is left."
    assert is_private(file)


def test_a_new_list_keeps_what_was_done(tmp_path: Path) -> None:
    work = WorkList(tmp_path / "work_list.json")
    work.start(["R-1", "R-2"])
    work.set(1, "done")
    assert work.start(["R-0", "R-1", "R-2"]).startswith("1 of 3 done, 2 left.\nNext: 1 R-0\n3 R-2")


def test_a_list_says_what_is_wrong(tmp_path: Path) -> None:
    work = WorkList(tmp_path / "work_list.json")
    work.start(["one"])
    for number in (0, 2):
        with pytest.raises(ValueError, match=f"no item {number}. The list has 1"):
            work.set(number, "done")
    with pytest.raises(ValueError, match="1000 items at most"):
        work.start([str(number) for number in range(1_001)])
    (tmp_path / "work_list.json").write_text("{broken")
    assert WorkList(tmp_path / "work_list.json").items == []


# ---------------------------------------------------------------- scripts


@pytest.mark.parametrize(
    "script",
    [
        'do shell script "ls"',
        'DO  SHELL\nSCRIPT "ls"',
        'tell application "Terminal" to do (* *) shell script "ls"',
        'run script "do shell script \\"ls\\""',
        "load script file x",
        'use framework "Foundation"',
        "use scripting additions with administrator privileges",
        'tell application "System Events" to keystroke "a"',
        'tell application "System Events" to get name of every process',
        "key code 36",
        "«event sysoexec» \"ls\"",
        "do ¬\nshell script \"ls\"",
        # A text that is only the name of a command could be handed to something that runs it.
        'tell application "Notes" to make new note with properties {body:"keystroke"}',
        # AppleScript reads all of these, and after the first quote code looks like a text.
        '(* "*)" *)\ntell application "Mail" to delete message 1 of inbox',
        'set |"| to 1\ntell application "Mail" to delete message 1 of inbox',
        'tell application "Notes" to count notes\nset x to "',
    ],
)
def test_ways_around_the_questions_are_refused(script: str) -> None:
    assert trouble_with(script)


@pytest.mark.parametrize(
    "script",
    [
        'tell application "Numbers" to get name of every document',
        '-- do shell script "ls"\nreturn 1',
        'return "do not run script here" # run script',
    ],
)
def test_words_in_a_comment_or_a_text_are_no_commands(script: str) -> None:
    assert trouble_with(script) is None


@pytest.mark.parametrize(
    ("script", "apps"),
    [
        ("return 1", []),
        ('tell application "Numbers" to count documents', ["Numbers"]),
        ('tell app id "com.apple.mail" to count accounts\ntell APPLICATION "Numbers" to beep', ["com.apple.mail", "Numbers"]),
        ('tell application "Numbers"\nend tell\ntell application "Numbers" to beep', ["Numbers"]),
        ('-- tell application "Mail"\ntell application "Notes" to count notes', ["Notes"]),
        # A backslash before the end of a line is no end of the text.
        ('set x to "a\\\n"\ntell application "Mail" to count accounts', ["Mail"]),
        ('set x to "application"\nreturn "Mail"', []),
        # A comment between the word and the name hides nothing.
        ('tell application -- the one for letters\n"Mail" to count accounts', ["Mail"]),
        ('tell application id # here\n"com.apple.mail" to count accounts', ["com.apple.mail"]),
        ("tell current application to return 1", []),
        ('using terms from application "Mail"\ntell application "Notes" to count notes\nend using terms from', ["Mail", "Notes"]),
    ],
)
def test_the_apps_of_a_script(script: str, apps: list[str]) -> None:
    assert apps_of(script) == apps


@pytest.mark.parametrize(
    "script",
    [
        'set x to "Mail"\ntell application x to count accounts',
        'tell application ("Ma" & "il") to count accounts',
        'tell application named "Mail" to count accounts',
        'tell application file "Macintosh HD:Applications:Mail.app" to count accounts',
        'repeat with one in {"Mail"}\ntell application one to quit\nend repeat',
    ],
)
def test_an_app_that_is_not_named_is_no_app(script: str) -> None:
    with pytest.raises(ValueError, match="Name every app"):
        apps_of(script)


needs_mac = pytest.mark.skipif(not shutil.which("osascript"), reason="There are only scripts on a Mac")


@needs_mac
async def test_a_script_gives_back_its_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = await scripts.run('return "a" & (1 + 1)')
    if not tools._probe_sandbox_exec():
        assert not answer[0] and "sandbox_apply" in answer[1]
        assert not os.environ.get("HANDS_LIVE")
        return
    assert answer == (True, "a2")
    is_done, text = await scripts.run('error "No such row"')
    assert not is_done and text.startswith("No such row") and "execution error" not in text
    is_done, text = await scripts.run("this is nothing")
    assert not is_done and text
    monkeypatch.setattr(scripts, "_LONGEST_ANSWER", 10)
    assert await scripts.run('return "abcdefghijklmnop"') == (True, "abcdefghij\n… and 6 more characters. Ask for less at once.")


@needs_mac
async def test_a_script_that_hangs_is_ended() -> None:
    began = time.monotonic()
    is_done, text = await scripts.run("repeat\ndelay 1\nend repeat", limit=0.7)
    assert not is_done and time.monotonic() - began < 5
    assert ("was ended" if tools._probe_sandbox_exec() else "sandbox_apply") in text


@needs_mac
async def test_a_script_cannot_leave_its_box(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key, free = tmp_path / "config.json", tmp_path / "free.txt"
    key.write_text("the key")
    free.write_text("free")
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(key))
    answer = await scripts.run(f'return read POSIX file "{free}"')
    if tools._probe_sandbox_exec():
        assert answer == (True, "free")
    else:
        assert not answer[0] and "sandbox_apply" in answer[1]
    is_done, text = await scripts.run(f'return read POSIX file "{key}"')
    assert not is_done and "the key" not in text
    is_done, _ = await scripts.run('do shell script "/bin/echo hello"')
    assert not is_done
    made = tmp_path / "made.txt"
    is_done, _ = await scripts.run(f'set f to open for access POSIX file "{made}" with write permission\nwrite "x" to f\nclose access f')
    assert not is_done and not made.exists()


@needs_mac
async def test_script_subprocess_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    start = asyncio.create_subprocess_exec
    programs = iter([("/bin/cat",), ("/bin/sh", "-c", "echo '1:2: execution error: Bad row' >&2; exit 1"), ("/bin/sleep", "30")])

    async def stand_in(*args: str, **kwargs: Any) -> asyncio.subprocess.Process:
        assert args[:2] == ("/usr/bin/sandbox-exec", "-p") and args[3:] == ("/usr/bin/osascript", "-")
        assert args[2].startswith(scripts._PROFILE) and kwargs["start_new_session"]
        return await start(*next(programs), **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", stand_in)
    monkeypatch.setattr(scripts, "_LONGEST_ANSWER", 10)
    assert await scripts.run("abcdefghijklmnop") == (True, "abcdefghij\n… and 6 more characters. Ask for less at once.")
    assert await scripts.run("") == (False, "Bad row")
    began = time.monotonic()
    done, text = await scripts.run("", limit=0.2)
    assert not done and "was ended" in text and time.monotonic() - began < 5


def test_private_windows_cannot_be_a_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools, "get_db_path", lambda: tmp_path / "db")
    root = tmp_path / "computer"
    root.mkdir()
    (tmp_path / "alias").symlink_to(root)
    for folder, part in ((root, "."), (tmp_path, "alias"), (tmp_path, "computer/steps.jsonl")):
        with pytest.raises(tools.WorkspaceSecurityError):
            tools.resolve_workspace_path(folder, part)


@needs_mac
def test_macos_says_whether_scripts_may_work_in_an_app() -> None:
    assert scripts.may_steer("net.oovra.no-such-app") == "not_running"


def test_scripts_cannot_give_a_command_by_its_number() -> None:
    assert scripts.trouble_with("<<event testtest>>") is not None
    assert scripts.trouble_with('return "the << symbol"') is None


def test_every_text_for_the_person_is_as_long_as_it_says() -> None:
    long = "A name that is much longer than anybody would call an app or a button"
    titles = [
        words.use_app(long), words.use_site(long, long), words.use_site("", long), words.type_in(long), words.USE_CLIPBOARD, words.open_files(long, long), words.run_script([long, long]),
        *(words.do_step(do, long, long) for do in ("press", "choose", "keys", "drag", "write")),
    ]  # fmt: skip
    assert all(title.endswith("?") and len(title) <= 66 for title in titles), [(len(title), title) for title in titles if len(title) > 66]
    sentences = [
        words.USE_SITE, words.USE_UNKNOWN_SITE, *words.UNCLEAR.values(),
        words.USE_APP, *words.AT_STAKE.values(), words.HAS_CHANGED, words.has_read([long] * 5), words.CLIPBOARD, words.OPEN_FILES,
        words.SCRIPT, words.you_are_there(long), words.PASSWORD_IS_TYPED, words.NEEDS_PERMISSION, words.NO_WINDOW, words.NO_SUCH_APP,
        words.NO_HANDS, words.HANDS_ENDED, words.HANDS_KEEP_ENDING, words.TOOK_TOO_LONG, words.APP_IS_BUSY,
        *(text for _, text in words.PERMISSIONS.values()),
    ]  # fmt: skip
    assert all(text.endswith(".") and len(text) <= 170 for text in sentences)
    buttons = [words.STOP, words.ONCE, words.ALLOW, words.FOR_THE_TASK, words.IN_THE_PROJECT, words.NO, words.DO_IT, words.DO_NOT, words.GO_ON]
    assert all(len(text.split()) <= 3 for text in buttons) and len(words.MARK) <= 26
    assert len(words.site_in(long, long)) <= 54
    everything = Path(words.__file__).read_text()
    assert "\u2014" not in everything and "\u2013" not in everything
    assert not [text for text in (*titles, *sentences, *buttons) if "!" in text]
