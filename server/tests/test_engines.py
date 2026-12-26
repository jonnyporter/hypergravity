"""The programs that run models: what they may touch, how they answer, and how they end."""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.localmodels import llama, process, sandbox, thinking, words
from hypergravity_server.localmodels.find import Found
from hypergravity_server.localmodels.mac import in_memory
from hypergravity_server.localmodels.process import Child, EngineError

SUPPORT = Path(__file__).parent / "support"


async def nothing(_: float) -> None:
    return


async def output_of(child: Child) -> list[str]:
    await child.start()
    lines = [line async for line in child.lines()]
    await child.wait()
    return lines


def python(code: str, tmp_path: Path, **more: Any) -> Child:
    program = Path(os.path.realpath(sys.executable))
    folders = [Path(sys.base_prefix), *more.pop("folders", [])]
    return Child(
        program, lambda own: ["-I", "-B", "-S", "-c", code, str(own)],
        base=tmp_path / "run", folders=folders, **more,
    )


# --- The walls ---------------------------------------------------------------------------------


async def test_an_engine_can_only_touch_what_it_is_given(tmp_path: Path) -> None:
    (tmp_path / "diary.txt").write_text("private")
    (tmp_path / "models").mkdir()
    (tmp_path / "models/one.gguf").write_text("a model")
    (tmp_path / "models/other.gguf").write_text("another")
    listening = socket.socket()
    listening.bind(("127.0.0.1", 0))
    listening.listen()
    tries = {
        "its model": f"open({str(tmp_path / 'models/one.gguf')!r}).read()",
        "its folder": "open(sys.argv[1] + '/x', 'w').write('x')",
        "its socket": "socket.socket(socket.AF_UNIX).bind(sys.argv[1] + '/s')",
        "a neighbour": f"open({str(tmp_path / 'models/other.gguf')!r}).read()",
        "a private file": f"open({str(tmp_path / 'diary.txt')!r}).read()",
        "a list of files": f"os.listdir({str(tmp_path)!r})",
        "the home folder": "os.listdir(os.path.expanduser('~'))",
        "writing": f"open({str(tmp_path / 'new.txt')!r}, 'w')",
        "changing its model": f"open({str(tmp_path / 'models/one.gguf')!r}, 'a')",
        "this Mac's servers": f"socket.create_connection({listening.getsockname()!r}, 2)",
        "the internet": "socket.create_connection(('1.1.1.1', 443), 2)",
        "opening a port": "socket.socket().bind(('127.0.0.1', 0))",
        "another program": "os.posix_spawn('/bin/echo', ['echo'], {})",
        "a second process": "os._exit(0) if os.fork() == 0 else None",
        "ending the helper": f"os.kill({os.getpid()}, 0)",
    }
    code = "import json, os, socket, sys\nfor name, what in json.loads(" + repr(json.dumps(tries)) + (
        ").items():\n"
        "    try:\n        exec(what)\n        print(name)\n"
        "    except OSError:\n        pass\n"
    )
    child = python(code, tmp_path, files=[tmp_path / "models/one.gguf"])
    try:
        assert await output_of(child) == ["its model", "its folder", "its socket"], child.complaints
    finally:
        listening.close()
        await child.end()


def test_a_path_can_not_break_out_of_the_rules(tmp_path: Path) -> None:
    odd = tmp_path / 'a" b)(allow network*)\\'
    rules = sandbox.profile(Path("/bin/ls"), folders=[odd], files=[], own=tmp_path)
    done = subprocess.run([sandbox.SANDBOX_EXEC, "-p", rules, "/bin/ls", "/usr"], capture_output=True)
    assert done.returncode == 0
    assert '\\"' in rules and "\\\\" in rules
    with pytest.raises(ValueError):
        sandbox.profile(Path("/bin/ls"), folders=[tmp_path / "a\nb"], files=[], own=tmp_path)


async def test_what_macos_builds_for_a_program_can_have_folders_of_its_own(tmp_path: Path) -> None:
    program, name = Path(os.path.realpath(sys.executable)), f"net.oovra.hypergravity.test-{os.getpid()}"
    temporary, caches = (Path(os.path.realpath(os.confstr(which) or "")) for which in (65537, 65538))
    code = (
        "import os\n"
        "for folder in [os.path.realpath(os.confstr(which)) for which in (65537, 65538)]:\n"
        "    for place in (folder, os.path.dirname(folder)):\n"
        "        try:\n"
        "            with open(place + '/hg-try', 'w') as made: made.write('x')\n"
        "            os.unlink(place + '/hg-try')\n"
        "            print(place)\n"
        "        except OSError:\n"
        "            print('refused')\n"
    )
    child = Child(
        program, lambda own: ["-I", "-B", "-S", "-c", code], base=tmp_path,
        folders=[Path(sys.base_prefix)], user_folders=name,
    )
    try:
        assert await output_of(child) == [
            str(temporary / name), "refused", str(caches / name), "refused",
        ], child.complaints
    finally:
        await child.end()
        for folder in (temporary / name, caches / name):
            folder.rmdir()
    # Any other program only gets at what Metal keeps for it.
    assert sandbox.built_by_macos(Path("/x/llama-server")) == [
        caches / "llama-server", caches / "com.apple.metal", caches / "com.apple.metalfe",
    ]


# --- Starting and ending -----------------------------------------------------------------------


async def test_its_private_folder_is_only_for_this_user_and_goes_with_it(tmp_path: Path) -> None:
    child = python("import sys; sys.stdin.read()", tmp_path)
    await child.start()
    assert child.own.stat().st_mode & 0o777 == 0o700
    assert child.alive
    await child.end()
    assert child.exit_code == 0
    assert not child.own.exists()


async def test_a_deep_folder_does_not_make_the_socket_impossible(tmp_path: Path) -> None:
    own = process.private_folder(tmp_path / ("long" * 30))
    assert len(str(own / "s.sock")) < 104
    own.rmdir()


async def test_one_that_does_not_listen_is_ended_all_the_same(tmp_path: Path) -> None:
    code = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('here', flush=True); time.sleep(99)"
    child = python(code, tmp_path)
    await child.start()
    assert await anext(child.lines()) == "here"
    await child.end(patience=0.1)
    assert child.exit_code == -9


async def test_an_engine_ends_when_the_helper_is_gone(tmp_path: Path) -> None:
    """Also when the helper is ended by force and can't say goodbye."""
    code = (
        "import asyncio, os, sys\n"
        "from pathlib import Path\n"
        "from hypergravity_server.localmodels.process import Child\n"
        "async def main():\n"
        "    child = Child(Path(os.path.realpath(sys.executable)), lambda own: ['-I', '-S', '-c', "
        "'import sys; sys.stdin.read()'], base=Path(sys.argv[1]), folders=[Path(sys.base_prefix)])\n"
        "    await child.start()\n"
        "    print(child.pid, flush=True)\n"
        "    os.kill(os.getpid(), 9)\n"
        "asyncio.run(main())\n"
    )
    helper = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True)
    pid = int(helper.stdout)
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        await asyncio.sleep(0.05)
    os.kill(pid, 9)
    raise AssertionError("the engine went on without the helper")


def test_the_memory_of_a_process_is_known() -> None:
    assert 10**6 < process.own_memory(os.getpid()) < 10**10
    assert process.own_memory(2**22 + 1) == 0


def test_how_much_of_a_file_is_in_memory(tmp_path: Path) -> None:
    file, size, no_cache = tmp_path / "weights", 64 * 2**20, 48
    with open(file, "wb") as made:
        fcntl.fcntl(made.fileno(), no_cache, 1)
        made.write(b"x" * size)
    assert in_memory(file) < size // 20
    with open(file, "rb") as read:
        read.read(size // 4)
    assert size // 5 < in_memory(file) < size // 2
    file.read_bytes()
    assert in_memory(file) == size
    (tmp_path / "empty").touch()
    assert in_memory(tmp_path / "empty") == 0


def test_what_macos_takes_out_of_memory_is_noticed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Engine(process.Engine):
        def _used_in_place(self) -> list[str]:
            return ["weights", "helper"]

    said = {"weights": (1000, bytes([1, 1, 1, 0])), "helper": (100, bytes([1, 1]))}
    monkeypatch.setattr(process, "look_at", lambda file: said[file.name])
    engine = Engine(Found(str(tmp_path), "gguf"), 8192)
    engine.look()
    assert (engine._from_files, engine.pushed_out) == (850, 0)
    said["weights"] = (1000, bytes([0, 1, 0, 1]))
    engine.look()
    assert (engine._from_files, engine.pushed_out) == (600, 500)
    engine.look()
    assert (engine._from_files, engine.pushed_out) == (600, 0)
    # The file was taken away. What is known of it stays.
    said.clear()
    monkeypatch.setattr(process, "look_at", lambda file: file.stat())
    engine.look()
    assert (engine._from_files, engine.pushed_out) == (600, 0)


# --- llama.cpp ---------------------------------------------------------------------------------


@pytest.fixture
async def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Runs the stand-in without the sandbox, which does not start scripts."""
    program = tmp_path / "llama-server"
    program.write_text(f"#!{sys.executable}\n" + (SUPPORT / "fake_llama.py").read_text())
    outside = tmp_path / "no-sandbox"
    outside.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    for file in (program, outside):
        file.chmod(0o755)
    monkeypatch.setattr(sandbox, "SANDBOX_EXEC", str(outside))
    engines: list[llama.LlamaEngine] = []
    short = Path(tempfile.mkdtemp(prefix="hg-", dir=os.environ.get("TMPDIR", "/tmp")))

    def make(**acts: Any) -> llama.LlamaEngine:
        model = tmp_path / "model.gguf"
        model.write_text(json.dumps(acts))
        found = Found(
            path=str(model), form="gguf", job="chat", name="Little One", family="qwen3",
            files=[str(model)], size=1000,
        )
        engines.append(llama.LlamaEngine(program, found, 4096, base=short))
        return engines[-1]

    yield make
    for engine in engines:
        await engine.stop()
    assert not list(short.iterdir())
    short.rmdir()


async def ask(engine: llama.LlamaEngine, text: str, conversation: str = "one") -> list[Any]:
    return [e async for e in engine.answer([{"role": "user", "content": text}], None, 0.0, conversation)]


async def kept(engine: llama.LlamaEngine, conversation: str, tokens: int, letter: str = "") -> int:
    """How many tokens of so many it did not have to read again."""
    events = await ask(engine, (letter or conversation[0]) * tokens * 4, conversation)
    return next(e.figures["kept"] for e in events if e.kind == "speed")


async def test_it_loads_with_progress_and_answers(run: Any, tmp_path: Path) -> None:
    engine, seen = run(each_step=0.3), []
    engine.found.size = 10**9

    async def progress(share: float) -> None:
        seen.append(share)

    await engine.start(progress)
    assert seen == sorted(seen) and 0 < seen[-2] < 0.5 and seen[-1] == 1.0
    assert engine.alive and engine.memory_bytes() > 10**6
    events = await ask(engine, "x" * 3161)
    assert [e.kind for e in events] == ["reading", "reading", "content_delta", "speed", "done"]
    assert events[1].figures == {"progress": 0.5, "tokens": 400, "total": 800, "seconds_left": 2.0}
    assert events[3].figures == {
        "kept": 0, "read": 800, "read_seconds": 4.0, "written": 20, "write_seconds": 1.0, "guessed": 3,
    }
    # macOS does not count the file of the weights as the program's own memory.
    weights = tmp_path / "weights"
    weights.write_bytes(b"x" * 50_000_000)
    before, engine.found.files = engine.memory_bytes(), [str(weights)]
    engine.look()
    assert 49_000_000 < engine.memory_bytes() - before < 60_000_000
    weights.unlink()
    engine.look()
    assert 49_000_000 < engine.memory_bytes() - before < 60_000_000
    await engine.stop()
    assert engine.child.exit_code == 0 and engine.memory_bytes() == 0


async def test_a_file_can_be_seen_while_it_is_written(run: Any) -> None:
    engine = run()
    await engine.start(nothing)
    events = await ask(engine, "tool")
    drafts = [e for e in events if e.kind == "tool_draft"]
    assert [d.text for d in drafts][-1] == '{"path": "a.py", "content": "x = 1\\n"}'
    assert len(drafts) == 3 and drafts[0].tool_name == "write_file"
    calls = next(e for e in events if e.kind == "tool_calls").tool_calls
    assert json.loads(calls[0].arguments_json) == {"path": "a.py", "content": "x = 1\n"}


async def test_leaving_an_answer_stops_the_model(run: Any) -> None:
    engine = run()
    await engine.start(nothing)
    answer = engine.answer([{"role": "user", "content": "forever"}], None, 0.0, "one")
    async for event in answer:
        if event.kind == "content_delta":
            break
    await answer.aclose()
    for _ in range(100):
        if (engine.child.own / "stopped").exists():
            break
        await asyncio.sleep(0.02)
    assert (engine.child.own / "stopped").exists()
    assert (await ask(engine, "hello"))[-1].kind == "done"


async def test_what_goes_wrong_is_said_in_words(run: Any) -> None:
    engine = run(room=4096)
    await engine.start(nothing)
    with pytest.raises(process.ConversationTooLong) as too_long:
        await ask(engine, "x" * 36_000)
    assert too_long.value.used > 9000 and too_long.value.length == 4096
    with pytest.raises(EngineError, match="It has no idea"):
        await ask(engine, "odd")
    with pytest.raises(EngineError) as broken:
        await ask(engine, "break")
    assert str(broken.value) == words.ENGINE_STOPPED
    assert not engine.alive
    for acts, text in ({"damaged": 1}, words.damaged("Little One")), ({"memory": 1}, words.OUT_OF_MEMORY):
        with pytest.raises(EngineError) as failed:
            await run(**acts).start(nothing)
        assert str(failed.value) == text


async def test_loading_can_be_stopped_in_the_middle(run: Any) -> None:
    engine = run(each_step=30)
    loading = asyncio.create_task(engine.start(nothing))
    while not engine.alive:
        await asyncio.sleep(0.01)
    engine.cancel()
    with pytest.raises(EngineError):
        await asyncio.wait_for(loading, 5)


async def test_what_was_read_can_be_kept_and_brought_back(run: Any, tmp_path: Path) -> None:
    engine = run()
    await engine.start(nothing)
    assert await engine.save("one") is None
    assert await kept(engine, "one", 500) == 0
    file = await engine.save("one")
    assert file
    os.rename(file, tmp_path / "kept")
    await engine.stop()

    engine = run()
    await engine.start(nothing)
    assert not engine.holds("one") and not engine.knows_beginning("one")
    assert await engine.restore("one", tmp_path / "kept")
    assert engine.holds("one") and (tmp_path / "kept").exists()
    assert await kept(engine, "one", 500) >= 500
    (tmp_path / "wrong").write_text("something else")
    assert not await engine.restore("two", tmp_path / "wrong")
    assert not await engine.restore("two", tmp_path / "nowhere")
    assert engine.holds("one") and not engine.holds("two")


async def test_several_conversations_share_the_memory(run: Any, tmp_path: Path) -> None:
    engine = run()
    await engine.start(nothing)
    for name in "abc":
        assert await kept(engine, name, 900) < 10
    # Each one is still there, although the others came between.
    assert [await kept(engine, name, 900) >= 900 for name in "abc"] == [True] * 3
    # There is room for 4096 tokens, and a quarter of it is for the answer. The oldest one goes.
    assert engine.gives_up_for("c", 900) == [] and engine.gives_up_for("d", 900) == ["a"]
    assert await kept(engine, "d", 900) < 10
    assert [engine.holds(name) for name in "abcd"] == [False, True, True, True]
    # What nobody needs any more goes first, and only when its room is needed.
    engine.let_go("b")
    assert await kept(engine, "d", 900) >= 900
    asked = [json.loads(line) for line in (tmp_path / "model.gguf.asked").read_text().splitlines()]
    assert "erase" not in [a["what"] for a in asked] and len({a["id_slot"] for a in asked[:3]}) == 3
    await kept(engine, "d", 1500)
    asked = [json.loads(line) for line in (tmp_path / "model.gguf.asked").read_text().splitlines()]
    assert [a["id_slot"] for a in asked if a["what"] == "erase"] == [asked[1]["id_slot"]]
    assert [engine.holds(name) for name in "abcd"] == [False, False, True, True]


async def test_a_new_conversation_begins_where_an_old_one_was(run: Any) -> None:
    engine = run()
    await engine.start(nothing)
    await kept(engine, "a", 600, "x")
    assert not engine.knows_beginning("b")
    engine.let_go("a")
    assert not engine.holds("a") and engine.knows_beginning("b")
    assert await kept(engine, "b", 600, "x") >= 600
    # It is broken off, and a part of it is there all the same.
    answer = engine.answer([{"role": "user", "content": "forever"}], None, 0.0, "c")
    assert (await anext(answer)).kind == "reading"
    await answer.aclose()
    assert engine.holds("b") and engine.holds("c")


async def ahead(engine: Any, text: str) -> list[Any]:
    asked = [{"role": "user", "content": text}]
    return [event async for event in engine.read_ahead(asked, None, "one")]


async def test_reading_ahead_says_only_how_far_it_is(run: Any, tmp_path: Path) -> None:
    engine = run()
    await engine.start(nothing)
    told = await ahead(engine, "x" * 4000)
    assert {event.kind for event in told} == {"reading"}
    assert 0 < told[-1].figures["progress"] < 1 and told[-1].figures["total"] >= 1000
    assert engine.holds("one") and await kept(engine, "one", 1000, "x") >= 1000
    assert await ahead(engine, "odd") == []


async def test_reading_ahead_takes_as_long_as_it_has_to(run: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = run(each_batch=0.1)
    await engine.start(nothing)
    monkeypatch.setattr(llama, "SILENCE", 0.3)
    assert len(await ahead(engine, "x" * 4000)) == 8 and engine.alive


async def test_the_engine_is_told_how_hard_to_think(run: Any) -> None:
    engine = run(template="{% if enable_thinking %}{% if reasoning_effort == 'low' %}")
    await engine.start(nothing)
    asked = [{"role": "user", "content": "what did you get"}]
    with pytest.raises(EngineError, match='"enable_thinking": true, "reasoning_effort": "low"'):
        _ = [e async for e in engine.answer(asked, None, 0.0, "one", effort="low")]


@pytest.mark.parametrize(
    ("template", "effort", "expected"),
    [
        ("{{ messages }}", "high", {}),
        ("{% if enable_thinking is defined and enable_thinking %}", "", {"enable_thinking": True}),
        ("{% if not thinking is defined %}{% set thinking = false %}", "low", {"thinking": True}),
        ("reasoning_effort not in ('xhigh', 'medium', 'low')", "high", {"reasoning_effort": "xhigh"}),
        ("reasoning_effort not in ('xhigh', 'medium', 'low')", "low", {"reasoning_effort": "low"}),
        ('reasoning_effort {"none": 0.0, "low": 0.2, "high": 0.9}', "medium", {"reasoning_effort": "high"}),
        ("reasoning_effort in ['low', 'medium']", "xhigh", {"reasoning_effort": "medium"}),
        ("reasoning_effort in ['low', 'medium']", "", {}),
        ("reasoning_effort in ['low', 'medium']", "with all might", {}),
        ("Thinking level: {{ reasoning_effort }}", "high", {}),
    ],
)
def test_thinking_is_asked_for_in_the_words_of_the_family(template: str, effort: str, expected: dict) -> None:
    assert thinking.settings_for(template, effort) == expected


@pytest.mark.parametrize("stage", ["read", "write", "ahead", "save", "restore"])
async def test_an_engine_cannot_hold_work_forever(
    run: Any, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    engine = run(faults={stage: "hang"})
    await engine.start(nothing)
    monkeypatch.setattr(llama, "SILENCE", 0.15)
    async with asyncio.timeout(2):
        with pytest.raises(EngineError, match=words.ENGINE_SILENT):
            if stage == "ahead":
                await ahead(engine, "hi")
            elif stage in ("save", "restore"):
                await ask(engine, "hi")
                file = await engine.save("one")
                assert file
                await engine.restore("two", file)
            else:
                await ask(engine, "hi")
    assert not engine.alive


async def test_rubbish_is_never_a_finished_answer(run: Any) -> None:
    engine = run(bad_restore=True)
    await engine.start(nothing)
    for text in ("rubbish", "bad count", "bad speed", "empty stream"):
        with pytest.raises(EngineError, match=words.model_refused("")):
            await ask(engine, text)
        assert (await ask(engine, "next"))[-1].kind == "done"
    file = await engine.save("one")
    assert file and not await engine.restore("two", file)
    assert not engine.holds("two")
