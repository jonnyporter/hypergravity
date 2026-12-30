"""The programs that run models: what they may touch, how they answer, and how they end."""

from __future__ import annotations

import asyncio
import json
import os
import plistlib
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest

from support.programs import script_program
from support.rights import has_rights
from hypergravity_server.localmodels import fit, keep, kept as kept_mod, llama, mlx, process, sandbox, service, thinking, words
from hypergravity_server.localmodels.find import Found
from hypergravity_server.localmodels.kept import Kept
from hypergravity_server.localmodels.library import Engines, Library
from hypergravity_server.localmodels.mac import in_memory
from hypergravity_server.localmodels.mlx import MlxEngine
from hypergravity_server.localmodels.process import Child, EngineError
from hypergravity_server.localmodels.service import Installed, LocalModels
from hypergravity_server.platform import is_process_alive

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


@pytest.mark.skipif(sys.platform != "darwin", reason="The sandbox is a part of macOS")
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


@pytest.mark.skipif(sys.platform != "darwin", reason="The sandbox is a part of macOS")
def test_a_path_can_not_break_out_of_the_rules(tmp_path: Path) -> None:
    odd = tmp_path / 'a" b)(allow network*)\\'
    rules = sandbox.profile(Path("/bin/ls"), folders=[odd], files=[], own=tmp_path)
    done = subprocess.run([sandbox.SANDBOX_EXEC, "-p", rules, "/bin/ls", "/usr"], capture_output=True)
    assert done.returncode == 0
    assert '\\"' in rules and "\\\\" in rules
    with pytest.raises(ValueError):
        sandbox.profile(Path("/bin/ls"), folders=[tmp_path / "a\nb"], files=[], own=tmp_path)


@pytest.mark.skipif(sys.platform != "darwin", reason="The sandbox is a part of macOS")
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


@pytest.mark.skipif(sys.platform != "darwin", reason="The sandbox is a part of macOS")
async def test_a_program_of_a_signed_app_names_its_folders_itself(tmp_path: Path) -> None:
    """There macOS ignores the variable. Without the folders it builds everything for the graphics chip anew, each
    time a model is loaded."""
    real, name = Path(os.path.realpath(sys.executable)), f"net.oovra.hypergravity.test-{os.getpid()}"
    signed, rights = tmp_path / "signed/bin" / real.name, tmp_path / "rights.plist"
    signed.parent.mkdir(parents=True)
    shutil.copy(real, signed)
    (tmp_path / "signed/lib").symlink_to(real.parent.parent / "lib")
    # The libraries of this Python carry no signature of the same maker.
    rights.write_bytes(plistlib.dumps({"com.apple.security.cs.disable-library-validation": True}))
    subprocess.run(
        ["/usr/bin/codesign", "--force", "--options", "runtime", "--entitlements", str(rights), "--sign", "-", str(signed)],
        check=True, capture_output=True,
    )
    beginning = (Path(process.__file__).parent / "mlx_worker/start.py").read_text().split("    sys.path[:0]")[0]
    ending = "    sys.stdout.write(os.path.basename(os.path.realpath(os.confstr(65538))))\n"
    code = tmp_path / "start.py"
    told = {}
    for kind, text in (("alone", "import os, sys\nif True:\n" + ending), ("itself", beginning + ending)):
        code.write_text(text)
        done = subprocess.run(
            [str(signed), "-I", "-B", str(code), "{}"], capture_output=True, text=True, timeout=60,
            env={"PATH": "/usr/bin:/bin", "DIRHELPER_USER_DIR_SUFFIX": name},
        )
        assert done.returncode == 0, done.stderr
        told[kind] = done.stdout
    assert told == {"alone": "C", "itself": name}
    for which in (65537, 65538):
        with suppress(OSError):
            (Path(os.confstr(which) or "/x") / name).rmdir()


# --- Starting and ending -----------------------------------------------------------------------


async def test_its_private_folder_is_only_for_this_user_and_goes_with_it(tmp_path: Path) -> None:
    child = python("import sys; sys.stdin.read()", tmp_path)
    await child.start()
    assert has_rights(child.own, 0o700)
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
    assert child.exit_code == (-9 if sys.platform != "win32" else child.exit_code) != 0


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
        if not is_process_alive(pid):
            return
        await asyncio.sleep(0.05)
    os.kill(pid, 9)
    raise AssertionError("the engine went on without the helper")


def test_the_memory_of_a_process_is_known() -> None:
    assert 10**6 < process.own_memory(os.getpid()) < 10**10
    assert process.own_memory(2**22 + 1) == 0


@pytest.mark.skipif(sys.platform != "darwin", reason="Only macOS lets a program keep a file out of memory with fcntl")
def test_how_much_of_a_file_is_in_memory(tmp_path: Path) -> None:
    import fcntl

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
    program = script_program(tmp_path / "llama-server", f"#!{sys.executable}\n" + (SUPPORT / "fake_llama.py").read_text(encoding="utf-8"))
    outside = tmp_path / "no-sandbox"
    outside.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    outside.chmod(0o755)
    monkeypatch.setattr(sandbox, "SANDBOX_EXEC", str(outside))
    engines: list[llama.LlamaEngine] = []
    short = Path(tempfile.mkdtemp(prefix="hg-", dir=os.environ.get("TMPDIR", "/tmp") if os.name != "nt" else None))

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
    if sys.platform == "darwin":
        # macOS does not count the file of the weights as the program's own memory. Others do.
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


# --- MLX long context and kept parts -----------------------------------------------------------


def _safetensors(meta: dict[str, str], payload: bytes = b"\x00" * 64) -> bytes:
    header = json.dumps({
        "__metadata__": meta,
        "t": {"dtype": "U8", "shape": [len(payload)], "data_offsets": [0, len(payload)]},
    }).encode("utf-8")
    return struct.pack("<Q", len(header)) + header + payload


def _staged(folder: Path, name: str, parts: list[str], new_parts: dict[str, bytes], tail: bytes = b"open") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / f"{name}.safetensors"
    file.write_bytes(_safetensors({"parts": json.dumps(parts)} if parts else {}, tail))
    if new_parts:
        parts_dir = file.with_suffix(".parts")
        parts_dir.mkdir(exist_ok=True)
        for pid, body in new_parts.items():
            (parts_dir / f"{pid}.safetensors").write_bytes(body)
    return file


def test_mlx_engine_hands_context_length_to_worker(tmp_path: Path) -> None:
    model = tmp_path / "muse"
    model.mkdir()
    found = Found(
        path=str(model), form="mlx", family="muse_glimmer", name="Muse",
        shape={"per_token": 13_312, "windows": {"2048": 39_936}},
    )
    short = MlxEngine(tmp_path, found, 131_072, base=tmp_path / "run")
    long_256 = MlxEngine(tmp_path, found, 262_144, base=tmp_path / "run")
    long_1m = MlxEngine(tmp_path, found, 1_048_576, base=tmp_path / "run")
    try:
        for engine, expected in ((short, 131_072), (long_256, 262_144), (long_1m, 1_048_576)):
            assert engine.child
            options = json.loads(engine._arguments(engine.child.own)[-1])
            assert options["context"] == expected
        assert short.identity != long_256.identity
        assert long_256.identity == long_1m.identity
    finally:
        for engine in (short, long_256, long_1m):
            if engine.child and engine.child.own.exists():
                engine.child.own.rmdir()


def test_kept_parts_growth_crash_limit_and_corruption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept = Kept(tmp_path / "read")
    stage = tmp_path / "stage"
    model = "muse-packed"
    p0, p1, p2, p3 = ("0" * 32, "1" * 32, "2" * 32, "3" * 32)
    body = b"p" * 2000

    # Three saves of a growing conversation write each part once and keep its mtime.
    assert kept.take(_staged(stage, "s1", [p0], {p0: body}), model, "a", 20_000)
    parts_dir = kept._model(model) / "parts"
    part0 = next(parts_dir.glob(f"{p0}.*.part"))
    old_t0 = part0.stat().st_mtime_ns - 5_000_000_000
    os.utime(part0, ns=(old_t0, old_t0))
    written_1 = sum(kept._written.values())

    assert kept.parts_of(model) == {p0}
    assert kept.take(_staged(stage, "s2", [p0, p1], {p1: body}), model, "a", 20_000)
    assert part0.stat().st_mtime_ns == old_t0
    part1 = next(parts_dir.glob(f"{p1}.*.part"))
    old_t1 = part1.stat().st_mtime_ns - 3_000_000_000
    os.utime(part1, ns=(old_t1, old_t1))
    written_2 = sum(kept._written.values())
    # Only the new part and the small conversation file counted as written.
    assert written_2 - written_1 < 2 * len(body)

    assert kept.parts_of(model) == {p0, p1}
    assert kept.take(_staged(stage, "s3", [p0, p1, p2], {p2: body}), model, "a", 20_000)
    assert part0.stat().st_mtime_ns == old_t0 and part1.stat().st_mtime_ns == old_t1
    assert kept.parts_of(model) == {p0, p1, p2}
    conv_a = kept.find(model, "a")
    assert conv_a and kept.size() == kept.bytes_of(conv_a) > 3 * len(body)

    # A second conversation that shares p0 reuses it without rewriting or double-counting.
    size_before_b = kept.size()
    assert kept.take(_staged(stage, "sb", [p0, p3], {p3: body}), model, "b", 20_000)
    assert part0.stat().st_mtime_ns == old_t0
    assert kept.size() < size_before_b + len(body) + 500

    # A crash between writing a part and writing its conversation file leaves an orphan;
    # restart cleanup removes the orphan and any half-written file while keeping intact ones.
    orphan = parts_dir / f"{'f' * 32}.deadbeef.part"
    half = parts_dir / f"{'e' * 32}.deadbeef.half"
    orphan.write_bytes(b"orphan")
    half.write_bytes(b"half")
    Kept(kept.folder).clean(20_000, restarting=True)
    assert not orphan.exists() and not half.exists()
    assert kept.find(model, "a") is not None and kept.find(model, "b") is not None

    # A crash during `take` (replacing the conversation file fails) leaves no new orphan parts.
    p4 = "4" * 32
    real_replace = os.replace

    def fail_read(src: Path, dst: Path) -> None:
        if dst.suffix == ".read":
            raise OSError(28, "disk full")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_read)
    assert not kept.take(_staged(stage, "sc", [p4], {p4: body}), model, "c", 20_000)
    monkeypatch.setattr(os, "replace", real_replace)
    assert not list(parts_dir.glob(f"{p4}.*"))

    # Deletion by the limit removes the oldest unused conversation as a whole, keeping shared parts.
    conv_a, conv_b = kept.find(model, "a"), kept.find(model, "b")
    assert conv_a and conv_b
    os.utime(conv_a, (0, time.time() - 1000))
    os.utime(conv_b, (0, time.time() - 500))
    limit_for_b = kept.bytes_of(conv_b) + 100
    kept.clean(limit_for_b)
    assert kept.find(model, "a") is None and kept.find(model, "b") is not None
    assert kept.parts_of(model) == {p0, p3}
    assert kept.size() <= limit_for_b

    # Corrupting a part counts the conversation as missing on restart and deletes both.
    part3 = next(parts_dir.glob(f"{p3}.*.part"))
    part3.write_bytes(b"broken")
    restarted = Kept(kept.folder)
    assert restarted.find(model, "b") is None
    assert restarted.size() == 0

    # Missing a part also counts as missing and cleans up the rest of the conversation.
    assert restarted.take(_staged(stage, "sd", [p0, p1], {p0: body, p1: body}), model, "d", 20_000)
    next(parts_dir.glob(f"{p1}.*.part")).unlink()
    assert restarted.find(model, "d") is None
    assert restarted.size() == 0


async def test_mlx_engine_saves_and_restores_parts_inside_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    worker_script = tmp_path / "parts_worker.py"
    worker_script.write_text(
        "import json, struct, sys\n"
        "from pathlib import Path\n"
        "opts = json.loads(sys.argv[1])\n"
        "print(json.dumps({'event': 'ready', 'template': ''}), flush=True)\n"
        "talks = {}\n"
        "def st(meta, body):\n"
        "    h = json.dumps({'__metadata__': meta, 't': {'dtype': 'U8', 'shape': [len(body)], 'data_offsets': [0, len(body)]}}).encode()\n"
        "    return struct.pack('<Q', len(h)) + h + body\n"
        "def read_st(p):\n"
        "    raw = Path(p).read_bytes()\n"
        "    n = struct.unpack('<Q', raw[:8])[0]\n"
        "    return json.loads(raw[8:8+n])['__metadata__'], raw[8+n:]\n"
        "for line in sys.stdin:\n"
        "    o = json.loads(line)\n"
        "    do, cid = o['do'], o.get('conversation', '')\n"
        "    if do == 'answer':\n"
        "        msg = o['messages'][-1]['content']\n"
        "        parts = talks.get(cid, ([], b''))[0]\n"
        "        parts = parts + [f'{len(parts):032x}']\n"
        "        talks[cid] = (parts, msg.encode())\n"
        "        print(json.dumps({'id': o['id'], 'event': 'text', 'text': f'ctx={opts[\"context\"]} parts={len(parts)}'}), flush=True)\n"
        "        print(json.dumps({'id': o['id'], 'event': 'end', 'why': 'stop', 'held': {k: 100 for k in talks}}), flush=True)\n"
        "    elif do == 'save':\n"
        "        parts, tail = talks[cid]\n"
        "        have = set(o.get('have') or ())\n"
        "        pdir = Path(o['parts'])\n"
        "        for pid in parts:\n"
        "            if pid not in have:\n"
        "                pdir.mkdir(exist_ok=True)\n"
        "                (pdir / f'{pid}.safetensors').write_bytes(st({'pid': pid}, f'data:{pid}'.encode()))\n"
        "        Path(o['file']).write_bytes(st({'parts': json.dumps(parts)}, tail))\n"
        "        print(json.dumps({'id': o['id'], 'event': 'end', 'why': 'stop', 'held': {k: 100 for k in talks}}), flush=True)\n"
        "    elif do == 'restore':\n"
        "        try:\n"
        "            meta, tail = read_st(o['file'])\n"
        "            parts = json.loads(meta.get('parts', '[]'))\n"
        "            pdir = Path(o['parts'])\n"
        "            for pid in parts:\n"
        "                pm, pb = read_st(pdir / f'{pid}.safetensors')\n"
        "                assert pm['pid'] == pid and pb == f'data:{pid}'.encode()\n"
        "            talks[cid] = (parts, tail)\n"
        "            why = 'stop'\n"
        "        except Exception:\n"
        "            why = 'missing'\n"
        "        print(json.dumps({'id': o['id'], 'event': 'end', 'why': why, 'held': {k: 100 for k in talks}}), flush=True)\n"
        "    elif do == 'forget':\n"
        "        talks.pop(cid, None)\n"
        "        print(json.dumps({'id': o['id'], 'event': 'end', 'why': 'stop', 'held': {k: 100 for k in talks}}), flush=True)\n"
    )
    monkeypatch.setattr(mlx, "_PROGRAM", worker_script)
    model = tmp_path / "muse"
    model.mkdir()
    found = Found(
        path=str(model), form="mlx", family="muse_glimmer", name="Muse",
        shape={"per_token": 13_312, "windows": {"2048": 39_936}},
    )
    kept = Kept(tmp_path / "read")
    engine = MlxEngine(tmp_path, found, 262_144, base=tmp_path / "run")
    try:
        await engine.start(nothing)
        events = [e async for e in engine.answer([{"role": "user", "content": "one"}], None, 0.0, "c1")]
        assert any(e.kind == "content_delta" and e.text == "ctx=262144 parts=1" for e in events)
        saved1 = await engine.save("c1", have=kept.parts_of(engine.identity))
        assert saved1 and kept.take(saved1, engine.identity, "c1", 100_000)

        parts_dir = kept._model(engine.identity) / "parts"
        p0 = next(parts_dir.glob(f"{0:032x}.*.part"))
        t0 = p0.stat().st_mtime_ns - 5_000_000_000
        os.utime(p0, ns=(t0, t0))

        events = [e async for e in engine.answer([{"role": "user", "content": "two"}], None, 0.0, "c1")]
        assert any(e.kind == "content_delta" and e.text == "ctx=262144 parts=2" for e in events)
        saved2 = await engine.save("c1", have=kept.parts_of(engine.identity))
        assert saved2 and not (saved2.with_suffix(".parts") / f"{0:032x}.safetensors").exists()
        assert kept.take(saved2, engine.identity, "c1", 100_000)
        assert p0.stat().st_mtime_ns == t0
    finally:
        await engine.stop()

    # After a restart, a new engine restores straight from the kept part files inside its sandbox.
    again = MlxEngine(tmp_path, found, 262_144, base=tmp_path / "run")
    try:
        await again.start(nothing)
        stored = kept.find(again.identity, "c1")
        assert stored and await again.restore("c1", stored)
        events = [e async for e in again.answer([{"role": "user", "content": "three"}], None, 0.0, "c1")]
        assert any(e.kind == "content_delta" and e.text == "ctx=262144 parts=3" for e in events)
    finally:
        await again.stop()


def test_kept_parts_handles_large_and_oversized_headers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept = Kept(tmp_path / "read")
    stage = tmp_path / "stage"
    model = "muse-1m"
    p0 = "a" * 32
    body = b"p" * 1024

    # A 17 MiB safetensors header (above the old 16 MiB cap) still parses its part list.
    big_file = stage / "big.safetensors"
    stage.mkdir(parents=True, exist_ok=True)
    big_file.write_bytes(_safetensors({"parts": json.dumps([p0]), "pieces": "x" * (17 * 1024 * 1024)}, b"open"))
    parts_src = big_file.with_suffix(".parts")
    parts_src.mkdir()
    (parts_src / f"{p0}.safetensors").write_bytes(body)
    assert kept_mod.parts_in(big_file) == [p0]
    assert kept.take(big_file, model, "long", 30 * 1024 * 1024)
    assert kept.parts_of(model) == {p0}
    assert kept.find(model, "long") is not None

    # An oversized safetensors header returns None and never deletes already-kept parts.
    p1 = "b" * 32
    small = _staged(stage, "small", [p1], {p1: body})
    assert kept.take(small, model, "keepme", 30 * 1024 * 1024)
    monkeypatch.setattr(kept_mod, "_MAX_HEADER", 512)
    too_big = stage / "too_big.safetensors"
    too_big.write_bytes(_safetensors({"parts": json.dumps([p1]), "pieces": "y" * 1024}, b"open"))
    too_big_parts = too_big.with_suffix(".parts")
    too_big_parts.mkdir()
    (too_big_parts / f"{p1}.safetensors").write_bytes(body)
    written_before = sum(kept._written.values())
    assert kept_mod.parts_in(too_big) is None
    assert not kept.take(too_big, model, "keepme", 30 * 1024 * 1024)
    assert sum(kept._written.values()) > written_before
    monkeypatch.undo()
    assert kept.parts_of(model) == {p0, p1}
    assert kept.find(model, "keepme") is not None

    # Plain non-safetensors files still report no parts.
    plain = stage / "plain.bin"
    plain.write_bytes(b"read:correct")
    assert kept_mod.parts_in(plain) == []


def test_kept_pinned_parts_survive_concurrent_forget(tmp_path: Path) -> None:
    kept = Kept(tmp_path / "read")
    stage = tmp_path / "stage"
    model = "muse-packed"
    p0, p1, p_only_a, p2 = ("0" * 32, "1" * 32, "a" * 32, "2" * 32)
    body = b"p" * 1000

    assert kept.take(_staged(stage, "a", [p0, p1, p_only_a], {p0: body, p1: body, p_only_a: body}), model, "a", 50_000)

    # B pins existing parts before A is deleted mid-save.
    pinned = kept.pin_parts(model)
    assert pinned == {p0, p1, p_only_a}
    kept.forget("a")
    kept.forgotten("a")
    assert kept.find(model, "a") is None
    assert kept.parts_of(model) == {p0, p1, p_only_a}

    # B finishes saving with shared [p0, p1] and new p2; unpinning sweeps only p_only_a.
    assert kept.take(_staged(stage, "b", [p0, p1, p2], {p2: body}), model, "b", 50_000)
    kept.unpin_parts(model, pinned)
    assert kept.parts_of(model) == {p0, p1, p2}
    assert kept.find(model, "b") is not None

    # If a save fails after pinning and the original is deleted, unpinning sweeps everything.
    pinned2 = kept.pin_parts(model)
    kept.forget("b")
    kept.forgotten("b")
    assert kept.parts_of(model) == {p0, p1, p2}
    kept.unpin_parts(model, pinned2)
    assert kept.size() == 0

    # A failed `take` with a missing part still records the staged bytes in `_written`.
    written_before = sum(kept._written.values())
    missing_part = _staged(stage, "bad", [p0, p1], {p0: body})
    assert not kept.take(missing_part, model, "c", 50_000)
    assert sum(kept._written.values()) >= written_before + len(body)


def test_kept_invariants_and_broken_symlinks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kept = Kept(tmp_path / "read")
    stage = tmp_path / "stage"
    model = "one"
    p0 = "0" * 32
    body = b"p" * 1000

    # Permissions, Time Machine exclusion, path traversal safety, and cross-model isolation.
    assert kept.take(_staged(stage, "s", [p0], {p0: body}), model, "../../../evil", 50_000)
    place = kept.find(model, "../../../evil")
    assert place and place.resolve().is_relative_to(kept.folder.resolve())
    assert has_rights(place, 0o600)
    assert has_rights(kept.folder, 0o700)
    parts_dir = kept._model(model) / "parts"
    part0 = next(parts_dir.glob(f"{p0}.*.part"))
    assert has_rights(part0, 0o600)
    if sys.platform == "darwin":
        marked = subprocess.run(["/usr/bin/xattr", str(kept.folder)], capture_output=True, text=True)
        assert "com_apple_backup_excludeItem" in marked.stdout

    # Moving a slot to another model fails CRC check.
    assert kept.take(_staged(stage, "s2", [p0], {p0: body}), "two", "conv", 50_000)
    other = kept.find("two", "conv")
    assert other
    other.unlink()
    place.rename(other.parent / place.name)
    assert kept.find("two", "../../../evil") is None

    # Broken symlinks inside the model folder and parts/ are unlinked by clean() so empty dirs go.
    kept.clean(0)
    assert kept.size() == 0
    model_dir = kept._model("broken")
    (model_dir / "parts").mkdir(parents=True)
    (model_dir / "parts" / "dangling.part").symlink_to(tmp_path / "nowhere")
    (model_dir / "dangling.read").symlink_to(tmp_path / "nowhere")
    kept.clean(50_000)
    assert not model_dir.exists()

    # 14-day expiry removes old conversations and their parts.
    assert kept.take(_staged(stage, "old", [p0], {p0: body}), model, "old", 50_000)
    old_file = kept.find(model, "old")
    assert old_file
    os.utime(old_file, (0, time.time() - 15 * 24 * 3600))
    kept.clean(50_000)
    assert kept.size() == 0

    # Daily write limit holds through kept.Kept too.
    monkeypatch.setattr(keep, "_A_DAY", sum(kept._written.values()) + 1500)
    assert kept.has_room(1000, 50_000)
    assert not kept.has_room(2000, 50_000)


async def test_mlx_engine_cancel_save_and_restore_eviction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker_script = tmp_path / "cancel_evict_worker.py"
    worker_script.write_text(
        "import json, shutil, struct, sys, threading, time\n"
        "from pathlib import Path\n"
        "opts = json.loads(sys.argv[1])\n"
        "print(json.dumps({'event': 'ready', 'template': ''}), flush=True)\n"
        "stopped = set()\n"
        "orders = []\n"
        "cond = threading.Condition()\n"
        "def reader():\n"
        "    for line in sys.stdin:\n"
        "        o = json.loads(line)\n"
        "        with cond:\n"
        "            if o.get('do') == 'stop':\n"
        "                stopped.add(o['id'])\n"
        "            else:\n"
        "                orders.append(o)\n"
        "            cond.notify_all()\n"
        "    with cond:\n"
        "        orders.append(None)\n"
        "        cond.notify_all()\n"
        "threading.Thread(target=reader, daemon=True).start()\n"
        "def st(meta, body):\n"
        "    h = json.dumps({'__metadata__': meta, 't': {'dtype': 'U8', 'shape': [len(body)], 'data_offsets': [0, len(body)]}}).encode()\n"
        "    return struct.pack('<Q', len(h)) + h + body\n"
        "held = {}\n"
        "ops = []\n"
        "while True:\n"
        "    with cond:\n"
        "        while not orders:\n"
        "            cond.wait()\n"
        "        o = orders.pop(0)\n"
        "    if o is None:\n"
        "        break\n"
        "    do, cid = o['do'], o.get('conversation', '')\n"
        "    ops.append(f'{do}:{cid}')\n"
        "    if do == 'answer':\n"
        "        held[cid] = 2_000_000\n"
        "        print(json.dumps({'id': o['id'], 'event': 'text', 'text': ','.join(ops)}), flush=True)\n"
        "        print(json.dumps({'id': o['id'], 'event': 'end', 'why': 'stop', 'held': dict(held)}), flush=True)\n"
        "    elif do == 'save':\n"
        "        f, pdir = Path(o['file']), Path(o['parts'])\n"
        "        pdir.mkdir(exist_ok=True)\n"
        "        (pdir / f'{0:032x}.safetensors').write_bytes(b'p' * 1000)\n"
        "        print(json.dumps({'id': o['id'], 'event': 'reading', 'kept': 0, 'done': 1, 'total': 2, 'seconds': 0.1}), flush=True)\n"
        "        deadline = time.monotonic() + 2.0\n"
        "        while o['id'] not in stopped and time.monotonic() < deadline:\n"
        "            time.sleep(0.01)\n"
        "        if o['id'] in stopped:\n"
        "            f.unlink(missing_ok=True)\n"
        "            shutil.rmtree(pdir, ignore_errors=True)\n"
        "            why = 'stopped'\n"
        "        else:\n"
        "            f.write_bytes(st({'parts': json.dumps([f'{0:032x}'])}, b'open'))\n"
        "            why = 'stop'\n"
        "        print(json.dumps({'id': o['id'], 'event': 'end', 'why': why, 'held': dict(held)}), flush=True)\n"
        "    elif do == 'restore':\n"
        "        held[cid] = 2_000_000\n"
        "        print(json.dumps({'id': o['id'], 'event': 'end', 'why': 'stop', 'held': dict(held)}), flush=True)\n"
        "    elif do == 'forget':\n"
        "        held.pop(cid, None)\n"
        "        print(json.dumps({'id': o['id'], 'event': 'end', 'why': 'stop', 'held': dict(held)}), flush=True)\n"
    )
    monkeypatch.setattr(mlx, "_PROGRAM", worker_script)
    model = tmp_path / "muse"
    model.mkdir()
    found = Found(
        path=str(model), form="mlx", family="muse_glimmer", name="Muse",
        shape={"per_token": 13_312, "windows": {"2048": 100}},
    )
    engine = MlxEngine(tmp_path, found, 1_048_576, base=tmp_path / "run")
    try:
        await engine.start(nothing)
        assert engine.child
        _ = [e async for e in engine.answer([{"role": "user", "content": "hi"}], None, 0.0, "a")]

        # Cancelling save mid-write waits for stop, keeps engine alive, and leaks no files.
        saving = asyncio.create_task(engine.save("a"))
        async with asyncio.timeout(3):
            while not list(engine.child.own.glob("*.parts")):
                await asyncio.sleep(0.01)
        saving.cancel()
        with pytest.raises(asyncio.CancelledError):
            await saving
        assert engine.alive
        assert list(engine.child.own.iterdir()) == []

        # Restoring a large conversation evicts an idle conversation in `_left` before restore.
        engine._room = 3_000_000
        engine.let_go("a")
        kept = Kept(tmp_path / "read")
        p0, p1 = "0" * 32, "1" * 32
        part_body = b"z" * 1_000_000
        assert kept.take(_staged(tmp_path / "stage", "b", [p0, p1], {p0: part_body, p1: part_body}), engine.identity, "b", 10_000_000)
        file_b = kept.find(engine.identity, "b")
        assert file_b is not None
        assert await engine.restore("b", file_b)
        assert not engine.holds("a") and "a" not in engine._held and engine.holds("b")
        events = [e async for e in engine.answer([{"role": "user", "content": "next"}], None, 0.0, "b")]
        ops = "".join(e.text for e in events if e.kind == "content_delta").split(",")
        assert ops.index("forget:a") < ops.index("restore:b")
    finally:
        await engine.stop()


async def test_local_models_mlx_parts_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker_script = tmp_path / "service_mlx_worker.py"
    worker_script.write_text(
        "import json, struct, sys\n"
        "from pathlib import Path\n"
        "opts = json.loads(sys.argv[1])\n"
        "print(json.dumps({'event': 'ready', 'template': ''}), flush=True)\n"
        "talks = {}\n"
        "def st(meta, body):\n"
        "    h = json.dumps({'__metadata__': meta, 't': {'dtype': 'U8', 'shape': [len(body)], 'data_offsets': [0, len(body)]}}).encode()\n"
        "    return struct.pack('<Q', len(h)) + h + body\n"
        "def read_st(p):\n"
        "    raw = Path(p).read_bytes()\n"
        "    n = struct.unpack('<Q', raw[:8])[0]\n"
        "    return json.loads(raw[8:8+n])['__metadata__'], raw[8+n:]\n"
        "for line in sys.stdin:\n"
        "    o = json.loads(line)\n"
        "    do, cid = o['do'], o.get('conversation', '')\n"
        "    if do == 'answer':\n"
        "        parts = talks.get(cid, ([], 0))[0]\n"
        "        kept_n = len(parts) * 500\n"
        "        parts = parts + [f'{len(parts):032x}']\n"
        "        talks[cid] = (parts, len(parts) * 500)\n"
        "        print(json.dumps({'id': o['id'], 'event': 'text', 'text': f'parts={len(parts)}'}), flush=True)\n"
        "        print(json.dumps({'id': o['id'], 'event': 'end', 'why': 'stop', 'kept': kept_n, 'read': 500, 'read_seconds': 1.0, 'written': 10, 'write_seconds': 0.5, 'guessed': 0, 'held': {k: 100 for k in talks}}), flush=True)\n"
        "    elif do == 'save':\n"
        "        parts, _ = talks[cid]\n"
        "        have = set(o.get('have') or ())\n"
        "        pdir = Path(o['parts'])\n"
        "        for pid in parts:\n"
        "            if pid not in have:\n"
        "                pdir.mkdir(exist_ok=True)\n"
        "                (pdir / f'{pid}.safetensors').write_bytes(st({'pid': pid}, b'x' * 4000))\n"
        "        Path(o['file']).write_bytes(st({'parts': json.dumps(parts)}, b'open'))\n"
        "        print(json.dumps({'id': o['id'], 'event': 'end', 'why': 'stop', 'held': {k: 100 for k in talks}}), flush=True)\n"
        "    elif do == 'restore':\n"
        "        try:\n"
        "            meta, _ = read_st(o['file'])\n"
        "            parts = json.loads(meta.get('parts', '[]'))\n"
        "            pdir = Path(o['parts'])\n"
        "            for pid in parts:\n"
        "                pm, pb = read_st(pdir / f'{pid}.safetensors')\n"
        "                assert pm['pid'] == pid and pb == b'x' * 4000\n"
        "            if (Path(opts['model']) / 'fail_restore').exists():\n"
        "                raise ValueError('fail')\n"
        "            talks[cid] = (parts, len(parts) * 500)\n"
        "            why = 'stop'\n"
        "        except Exception:\n"
        "            why = 'missing'\n"
        "        print(json.dumps({'id': o['id'], 'event': 'end', 'why': why, 'held': {k: 100 for k in talks}}), flush=True)\n"
        "    elif do == 'forget':\n"
        "        talks.pop(cid, None)\n"
        "        print(json.dumps({'id': o['id'], 'event': 'end', 'why': 'stop', 'held': {k: 100 for k in talks}}), flush=True)\n"
    )
    monkeypatch.setattr(mlx, "_PROGRAM", worker_script)
    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", "none")
    monkeypatch.setattr(service, "WORTH_SECONDS", 0.0)
    monkeypatch.setattr(fit, "graphics_limit", lambda: 64 * 1024**3)
    monkeypatch.setattr(fit, "room_now", lambda given_back=0: fit.Room(64 * 1024**3, 60 * 1024**3))

    model_dir = tmp_path / "home/.lmstudio/models/maker/Muse-Glimmer-1.5-30B-MLX-4bit"
    model_dir.mkdir(parents=True)
    (model_dir / "config.json").write_text(json.dumps({
        "model_type": "muse_glimmer", "num_hidden_layers": 2, "hidden_size": 64, "head_dim": 8,
        "num_attention_heads": 8, "num_key_value_heads": 4, "max_position_embeddings": 1_048_576,
        "quantization": {"bits": 4, "group_size": 64},
    }))
    (model_dir / "tokenizer.json").write_text("{}")
    (model_dir / "chat_template.jinja").write_text("{{ messages }}")
    (model_dir / "model.safetensors").write_bytes(b"\0" * 1000)

    mlx_pkg = tmp_path / "mlx_pkg"
    (mlx_pkg / "mlx_vlm/models/muse_glimmer").mkdir(parents=True)
    (mlx_pkg / "mlx_vlm/models/muse_glimmer/__init__.py").write_text("")

    engines = Installed(mlx=mlx_pkg)
    lib = Library(
        tmp_path / "settings", home=tmp_path / "home", env={}, use_spotlight=False,
        engines=Engines(mlx_families=frozenset({"muse_glimmer"})),
    )
    models = LocalModels(lib, engines, base_url="http://127.0.0.1:9")
    try:
        await models.look()
        model_id = lib.entries()[0].id

        async def say(text: str, conv: str = "c1") -> list[Any]:
            return [e async for e in models.stream_chat_completion(
                model_id=model_id, messages=[{"role": "user", "content": text}],
                conversation=conv, context_length=262_144,
            )]

        events1 = await say("first")
        assert any(e.kind == "content_delta" and e.text == "parts=1" for e in events1)
        assert models._loaded
        identity = models._loaded.engine.identity
        await models.unload_all()

        parts_dir = models.kept._model(identity) / "parts"
        p0 = next(parts_dir.glob(f"{0:032x}.*.part"))
        t0 = p0.stat().st_mtime_ns - 5_000_000_000
        os.utime(p0, ns=(t0, t0))
        assert models.kept.kept_parts_bytes(identity, "c1") > 0

        # Restore, grow, and unload: exercises `already > 0`, `pin_parts`, and preserves p0 mtime.
        events2 = await say("second")
        assert any(e.kind == "content_delta" and e.text == "parts=2" for e in events2)
        await models.unload_all()
        assert p0.stat().st_mtime_ns == t0
        assert models.kept.parts_of(identity) == {f"{0:032x}", f"{1:032x}"}

        # If worker refuses restore, `_turn_to` discards the conversation file and its parts.
        (model_dir / "fail_restore").write_text("1")
        events3 = await say("third")
        assert any(e.kind == "content_delta" and e.text == "parts=1" for e in events3)
        assert models.kept.size() == 0
    finally:
        await models.close()
