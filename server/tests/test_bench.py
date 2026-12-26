"""Bench runner: repeatable prompts, output fingerprints, and comparing two runs."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

BENCH = Path(__file__).resolve().parents[2] / "bench"
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

import run as bench_run  # noqa: E402
from answer import Answer  # noqa: E402


class _FakeWatch:
    def __init__(self, _pids: Any) -> None:
        self.now = 0

    def base(self) -> int:
        return 0

    def lately(self) -> int:
        return 0

    def finish(self) -> dict[str, float]:
        return {"most_gb": 0.0, "swapped_out_gb": 0.0}


class _FakeClock:
    def begin(self) -> None:
        pass

    def end(self) -> dict[str, float]:
        return {"mhz": 1000, "busy": 0.5, "watts": 10.0}


class _FakeEngine:
    name = "Fake"

    def __init__(self, family: str, replies: Answer | list[Answer] | Callable[[int], Answer]) -> None:
        self.family = family
        self._replies = replies
        self.prompts: list[list[dict[str, Any]]] = []
        self.names: list[str] = []

    def about(self) -> dict[str, Any]:
        return {"fake": True}

    def pids(self) -> list[int]:
        return []

    def keeps(self) -> dict[str, float]:
        return {}

    def give_way(self) -> None:
        pass

    async def start(self) -> float:
        return 0.0

    async def stop(self) -> None:
        pass

    async def ask(self, messages: list[dict[str, Any]], tools: Any, longest: int, name: str) -> Answer:
        step = len(self.prompts)
        self.prompts.append(messages)
        self.names.append(name)
        if callable(self._replies):
            return self._replies(step)
        if isinstance(self._replies, list):
            return self._replies[step]
        return self._replies


@pytest.fixture
def fake_bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[int, _FakeEngine]]:
    model = tmp_path / "model"
    model.mkdir()
    (model / "config.json").write_text(json.dumps({"model_type": "qwen3_5", "quantization": {"bits": 4}}), "utf-8")

    async def _no_sleep(_seconds: float) -> None:
        pass

    monkeypatch.setattr(bench_run.mac, "free_share", lambda: 80)
    monkeypatch.setattr(bench_run.mac, "about", lambda: {"chip": "Fake"})
    monkeypatch.setattr(bench_run.mac, "heat", lambda: 0)
    monkeypatch.setattr(bench_run.mac, "MemoryWatch", _FakeWatch)
    monkeypatch.setattr(bench_run, "GPUWatch", _FakeClock)
    monkeypatch.setattr(bench_run.asyncio, "sleep", _no_sleep)

    def run_with(
        replies: Answer | list[Answer] | Callable[[int], Answer], out: Path, *extra: str, tests: str = "read",
    ) -> tuple[int, _FakeEngine]:
        made: list[_FakeEngine] = []

        def build(_choice: Any, family: str) -> _FakeEngine:
            engine = _FakeEngine(family, replies)
            made.append(engine)
            return engine

        monkeypatch.setattr(bench_run, "engine_for", build)
        code = bench_run.main([
            "--engine", "ours", "--model", str(model), "--tests", tests, "--turns", "1", "--out", str(out), *extra,
        ])
        return code, made[0]

    return run_with


def _write_numbers(path: Path, tests: dict[str, list[dict[str, Any]]], run: str | None = "a1b2c3") -> Path:
    body: dict[str, Any] = {"tests": tests}
    if run is not None:
        body["run"] = run
    path.write_text(json.dumps(body), "utf-8")
    return path


def _agent_replies(
    step12_text: str,
    step1_calls: list[dict[str, str]],
    step2_calls: list[dict[str, str]],
    *,
    id_prefix: str = "call",
    thinking: str = "",
) -> list[Answer]:
    middle = [
        Answer(
            thinking=thinking,
            calls=[{"id": f"{id_prefix}_{step}", "name": "read_file", "arguments": f'{{"step": {step}}}'}],
        )
        for step in range(3, 12)
    ]
    return [
        Answer(thinking=thinking, calls=step1_calls),
        Answer(thinking=thinking, calls=step2_calls),
        *middle,
        Answer(thinking=thinking, text=step12_text),
    ]


def test_run_option_repeats_prompts_and_records_run(
    fake_bench: Callable[..., tuple[int, _FakeEngine]], tmp_path: Path,
) -> None:
    reply = Answer(text="ArgumentParser", written=2, first=0.1, seconds=0.2)
    first_out, second_out = tmp_path / "first.json", tmp_path / "second.json"

    code1, engine1 = fake_bench(reply, first_out, "--run", "a1b2c3")
    code2, engine2 = fake_bench(reply, second_out, "--run", "a1b2c3")
    assert code1 == 0 and code2 == 0
    assert engine1.prompts == engine2.prompts
    assert engine1.names == engine2.names == ["aa1b2c30"]
    assert "Session a1b2c30." in engine1.prompts[0][0]["content"]
    assert json.loads(first_out.read_text("utf-8"))["run"] == "a1b2c3"
    assert json.loads(second_out.read_text("utf-8"))["run"] == "a1b2c3"

    # A short word of up to 12 letters and digits works as well.
    word_out = tmp_path / "word.json"
    code3, engine3 = fake_bench(reply, word_out, "--run", "Check1234567")
    assert code3 == 0
    assert json.loads(word_out.read_text("utf-8"))["run"] == "Check1234567"
    assert "Session Check12345670." in engine3.prompts[0][0]["content"]

    # Without --run a random hex name is chosen and recorded so the run can be repeated.
    random_out, replay_out = tmp_path / "random.json", tmp_path / "replay.json"
    code4, random_engine = fake_bench(reply, random_out)
    assert code4 == 0
    chosen = json.loads(random_out.read_text("utf-8"))["run"]
    assert re.fullmatch(r"[0-9a-f]{6}", chosen)
    code5, replay_engine = fake_bench(reply, replay_out, "--run", chosen)
    assert code5 == 0
    assert replay_engine.prompts == random_engine.prompts


def test_continuing_existing_file_preserves_run_and_rejects_conflict(
    fake_bench: Callable[..., tuple[int, _FakeEngine]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    reply = Answer(text="ArgumentParser", written=2, first=0.1, seconds=0.2)
    ours, replay = tmp_path / "ours.json", tmp_path / "replay.json"

    code1, read_engine = fake_bench(reply, ours, tests="read")
    assert code1 == 0
    chosen = json.loads(ours.read_text("utf-8"))["run"]

    # Adding another test without --run reuses the file's recorded run name.
    code2, write_engine = fake_bench(reply, ours, tests="write")
    assert code2 == 0
    assert json.loads(ours.read_text("utf-8"))["run"] == chosen
    assert f"Session {chosen}0-2000." in write_engine.prompts[0][0]["content"]

    code3, replay_engine = fake_bench(reply, replay, "--run", chosen, tests="read,write")
    assert code3 == 0
    assert replay_engine.prompts == [*read_engine.prompts, *write_engine.prompts]
    capsys.readouterr()
    assert bench_run.main(["--same", str(ours), str(replay)]) == 0

    # A conflicting --run fails before loading a model and leaves the file untouched.
    before = ours.read_text("utf-8")

    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("must not load a model on conflicting --run")

    monkeypatch.setattr(bench_run, "engine_for", fail)
    with pytest.raises(SystemExit) as ended:
        bench_run.main([
            "--engine", "ours", "--model", str(tmp_path / "model"),
            "--tests", "write", "--turns", "1", "--run", "other1", "--out", str(ours),
        ])
    assert ended.value.code == 2
    err = capsys.readouterr().err
    assert chosen in err and "other1" in err
    assert ours.read_text("utf-8") == before

    # Cancelling before any test finishes does not write a new run into an existing file.
    legacy = _write_numbers(tmp_path / "legacy.json", {"A read 8K": [{"turn": 0, "text": "1111111111111111"}]}, run=None)
    legacy_before = legacy.read_text("utf-8")

    def cancel(_step: int) -> Answer:
        raise asyncio.CancelledError

    code4, _ = fake_bench(cancel, legacy, tests="read")
    assert code4 == 75
    assert legacy.read_text("utf-8") == legacy_before


@pytest.mark.parametrize("bad", ["", "a" * 13, "../bad", "a/b", "two words", "with-dash", "with_under", "a.b", "café", "abc\n"])
def test_wrong_run_name_is_rejected(bad: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "out.json"
    with pytest.raises(SystemExit) as ended:
        bench_run.main(["--engine", "ours", "--model", str(tmp_path), "--out", str(out), "--run", bad])
    assert ended.value.code == 2
    err = capsys.readouterr().err
    assert "argument --run:" in err and "1 to 12 letters or digits" in err
    assert "unrecognized arguments" not in err
    assert not out.exists()


def test_wrong_run_name_cli_exits_nonzero(tmp_path: Path) -> None:
    out = tmp_path / "out.json"
    done = subprocess.run(
        [sys.executable, str(BENCH / "run.py"), "--engine", "ours", "--model", str(tmp_path), "--out", str(out), "--run", "../bad"],
        capture_output=True, text=True, check=False,
    )
    assert done.returncode == 2
    assert "argument --run:" in done.stderr and "1 to 12 letters or digits" in done.stderr
    assert "unrecognized arguments" not in done.stderr
    assert not out.exists()


def test_fingerprint_hashes_text_and_calls_without_storing_text(
    fake_bench: Callable[..., tuple[int, _FakeEngine]], tmp_path: Path,
) -> None:
    call_a = {"id": "call_1", "name": "read_file", "arguments": '{"path": "SECRET_PATH.py"}'}
    call_b = {"id": "call_2", "name": "write_file", "arguments": '{"path": "out.py", "content": "x"}'}
    base = Answer(thinking="first thought", text="UNIQUE_SECRET_TEXT", calls=[call_a, call_b])
    same_meaning = Answer(
        thinking="different thought",
        text="UNIQUE_SECRET_TEXT",
        calls=[{**call_a, "id": "other_1"}, {**call_b, "id": "other_2"}],
    )

    fp = bench_run.fingerprint(base)
    assert re.fullmatch(r"[0-9a-f]{16}", fp)
    assert fp == bench_run.fingerprint(same_meaning)
    assert fp != bench_run.fingerprint(Answer(text="OTHER_TEXT", calls=[call_a, call_b]))
    assert fp != bench_run.fingerprint(Answer(text="UNIQUE_SECRET_TEXT", calls=[call_b, call_a]))
    assert fp != bench_run.fingerprint(Answer(text="UNIQUE_SECRET_TEXT", calls=[{**call_a, "name": "other"}, call_b]))
    assert fp != bench_run.fingerprint(Answer(text="UNIQUE_SECRET_TEXT", calls=[{**call_a, "arguments": "{}"}, call_b]))
    assert bench_run.fingerprint(Answer(text="ab", calls=[])) != bench_run.fingerprint(
        Answer(text="a", calls=[{"id": "1", "name": "b", "arguments": ""}]),
    )

    out = tmp_path / "out.json"
    code, _ = fake_bench(base, out, "--run", "abc123")
    assert code == 0
    saved = json.loads(out.read_text("utf-8"))
    # Only how an answer begins stands there in words, to see what a model was up to.
    assert saved["tests"]["A read 8K"][0].pop("begins") == base.thinking + base.text
    raw = json.dumps(saved)
    assert "UNIQUE_SECRET_TEXT" not in raw
    assert "SECRET_PATH.py" not in raw
    assert saved["tests"]["A read 8K"][0]["text"] == fp


def test_agent_run_fingerprint_covers_all_step_text_and_boundaries(
    fake_bench: Callable[..., tuple[int, _FakeEngine]], tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    c1 = {"id": "c1", "name": "list_dir", "arguments": '{"path": "."}'}
    c2 = {"id": "c2", "name": "read_file", "arguments": '{"path": "graphlib.py"}'}
    run_a, run_same = tmp_path / "a.json", tmp_path / "same.json"
    run_prose, run_shifted = tmp_path / "prose.json", tmp_path / "shifted.json"

    assert fake_bench(_agent_replies("Added levels() to graphlib.py.", [c1], [c2]), run_a, "--run", "abc123", tests="run")[0] == 0
    assert fake_bench(
        _agent_replies(
            "Added levels() to graphlib.py.", [{**c1, "id": "x1"}], [{**c2, "id": "x2"}],
            id_prefix="other", thinking="extra thought",
        ),
        run_same, "--run", "abc123", tests="run",
    )[0] == 0
    assert fake_bench(_agent_replies("Completely different text.", [c1], [c2]), run_prose, "--run", "abc123", tests="run")[0] == 0
    assert fake_bench(_agent_replies("Added levels() to graphlib.py.", [c1, c2], []), run_shifted, "--run", "abc123", tests="run")[0] == 0
    capsys.readouterr()

    raw_a = run_a.read_text("utf-8")
    assert "Added levels() to graphlib.py." not in raw_a

    # Same 12 steps match even when call IDs and thinking differ.
    assert bench_run.main(["--same", str(run_a), str(run_same)]) == 0
    assert capsys.readouterr().out.startswith("same")

    # Differing prose in step 12 changes the fingerprint.
    assert bench_run.main(["--same", str(run_a), str(run_prose)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("different") and "H a whole run, 12 steps" in out

    # Moving a call across a step boundary changes the fingerprint.
    assert bench_run.main(["--same", str(run_a), str(run_shifted)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("different") and "H a whole run, 12 steps" in out


def test_same_with_equal_runs_loads_no_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("must not load a model or check memory")

    monkeypatch.setattr(bench_run, "engine_for", fail)
    monkeypatch.setattr(bench_run.mac, "free_share", fail)

    a = _write_numbers(tmp_path / "a.json", {
        "A read 8K": [{"turn": 0, "text": "0123456789abcdef"}],
        "B write after 2K": [{"turn": 1, "text": "bbbbbbbbbbbbbbbb"}, {"turn": 0, "text": "aaaaaaaaaaaaaaaa"}],
    })
    b = _write_numbers(tmp_path / "b.json", {
        "A read 8K": [{"turn": 0, "text": "0123456789abcdef", "seconds": 9.9}],
        "B write after 2K": [{"turn": 0, "text": "aaaaaaaaaaaaaaaa"}, {"turn": 1, "text": "bbbbbbbbbbbbbbbb"}],
    })

    assert bench_run.main(["--same", str(a), str(b)]) == 0
    output = capsys.readouterr().out
    assert "same" in output and "A read 8K" in output and "B write after 2K" in output

    done = subprocess.run(
        [sys.executable, str(BENCH / "run.py"), "--same", str(a), str(b)],
        capture_output=True, text=True, check=False,
    )
    assert done.returncode == 0
    assert "same" in done.stdout and "A read 8K" in done.stdout


def test_same_with_different_runs_returns_one(
    fake_bench: Callable[..., tuple[int, _FakeEngine]], tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    first_out, second_out = tmp_path / "with.json", tmp_path / "alone.json"
    fake_bench(Answer(text="one"), first_out, "--run", "same1")
    fake_bench(Answer(text="two"), second_out, "--run", "same1")
    capsys.readouterr()

    assert bench_run.main(["--same", str(first_out), str(second_out)]) == 1
    out = capsys.readouterr().out
    assert "different" in out and "A read 8K" in out

    a = _write_numbers(tmp_path / "a.json", {
        "A read 8K": [{"turn": 0, "text": "1111111111111111"}],
        "B write after 2K": [{"turn": 0, "text": "2222222222222222"}, {"turn": 1, "text": "3333333333333333"}],
    })
    b = _write_numbers(tmp_path / "b.json", {
        "A read 8K": [{"turn": 0, "text": "1111111111111111"}],
        "B write after 2K": [{"turn": 0, "text": "2222222222222222"}, {"turn": 1, "text": "4444444444444444"}],
    })
    assert bench_run.main(["--same", str(a), str(b)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("same") and "A read 8K" in lines[0]
    assert lines[1].startswith("different") and "B write after 2K" in lines[1] and "turn 1" in lines[1]


def test_same_checks_duplicate_turns_and_unturned_entries(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    dup_a = _write_numbers(tmp_path / "dup_a.json", {
        "A read 8K": [{"turn": 0, "text": "1111111111111111"}, {"turn": 0, "text": "aaaaaaaaaaaaaaaa"}],
    })
    single_b = _write_numbers(tmp_path / "single_b.json", {
        "A read 8K": [{"turn": 0, "text": "aaaaaaaaaaaaaaaa"}],
    })
    dup_diff = _write_numbers(tmp_path / "dup_diff.json", {
        "A read 8K": [{"turn": 0, "text": "2222222222222222"}, {"turn": 0, "text": "aaaaaaaaaaaaaaaa"}],
    })
    dup_same = _write_numbers(tmp_path / "dup_same.json", {
        "A read 8K": [{"turn": 0, "text": "1111111111111111"}, {"turn": 0, "text": "aaaaaaaaaaaaaaaa"}],
    })
    dup_repeat = _write_numbers(tmp_path / "dup_repeat.json", {
        "A read 8K": [{"turn": 0, "text": "aaaaaaaaaaaaaaaa"}, {"turn": 0, "text": "aaaaaaaaaaaaaaaa"}],
    })
    mixed = _write_numbers(tmp_path / "mixed.json", {
        "A read 8K": [{"text": "1111111111111111"}, {"turn": 0, "text": "aaaaaaaaaaaaaaaa"}],
    })

    # Extra entry with differing earlier fingerprint must not be dropped.
    assert bench_run.main(["--same", str(dup_a), str(single_b)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("different") and "turn 0 #1" in out and "turn 0 #2 missing in single_b.json" in out

    # Same count, differing earlier entry for the same turn.
    assert bench_run.main(["--same", str(dup_a), str(dup_diff)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("different") and "turn 0 #1" in out

    # Extra duplicate entry with equal fingerprint is still a count mismatch.
    assert bench_run.main(["--same", str(dup_repeat), str(single_b)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("missing") and "turn 0 #2 missing in single_b.json" in out

    # Matching duplicates compare equal.
    assert bench_run.main(["--same", str(dup_a), str(dup_same)]) == 0
    assert capsys.readouterr().out.startswith("same")

    # An entry without "turn" at index 0 must not collide with "turn": 0 at index 1.
    assert bench_run.main(["--same", str(mixed), str(single_b)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("missing") and "entry 0 missing in single_b.json" in out


def test_same_with_missing_tests_turns_or_fingerprints_returns_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    # Missing test in the second file.
    a = _write_numbers(tmp_path / "a.json", {
        "A read 8K": [{"turn": 0, "text": "1111111111111111"}],
        "B write after 2K": [{"turn": 0, "text": "2222222222222222"}],
    })
    b = _write_numbers(tmp_path / "b.json", {
        "A read 8K": [{"turn": 0, "text": "1111111111111111"}],
    })
    assert bench_run.main(["--same", str(a), str(b)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("same") and "A read 8K" in lines[0]
    assert lines[1].startswith("missing") and "B write after 2K" in lines[1] and "a.json" in lines[1]

    # Missing test in the first file.
    assert bench_run.main(["--same", str(b), str(a)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].startswith("missing") and "B write after 2K" in lines[1] and "a.json" in lines[1]

    # Missing turn in one file.
    c = _write_numbers(tmp_path / "c.json", {
        "A read 8K": [{"turn": 0, "text": "1111111111111111"}, {"turn": 1, "text": "2222222222222222"}],
    })
    assert bench_run.main(["--same", str(c), str(b)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("missing") and "turn 1" in out and "b.json" in out

    # Missing fingerprint in an older file.
    old = _write_numbers(tmp_path / "old.json", {"A read 8K": [{"turn": 0, "seconds": 1.2}]})
    assert bench_run.main(["--same", str(b), str(old)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("missing") and "A read 8K" in out and "old.json" in out

    # No tests in either file.
    empty = _write_numbers(tmp_path / "empty.json", {})
    assert bench_run.main(["--same", str(empty), str(empty)]) == 1
    assert capsys.readouterr().out.startswith("missing")
