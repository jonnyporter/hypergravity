"""Tests for plain error sentences wrapping technical errors from other programs."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from hypergravity_server import git_work, words
from hypergravity_server.agent import (
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
    in_words,
)
from hypergravity_server.agents import setup
from hypergravity_server.agents.acp import NEEDS_SIGN_IN, AcpAgent
from hypergravity_server.agents.claude_code import ClaudeCode
from hypergravity_server.agents.codex import _in_words as codex_in_words
from hypergravity_server.agents.process import AgentProblem, AgentProcess, RpcError, RpcPeer, SessionGone
from hypergravity_server.db import Database
from hypergravity_server.files.hiding import without_secrets
from hypergravity_server.git_run import GitProblem
from hypergravity_server.lmstudio import LMStudioClient, LMStudioError, parse_load_progress_line
from hypergravity_server.localmodels.process import EngineError
from hypergravity_server.models import LastRun
from hypergravity_server.work_details import failure
from support.programs import script_program

SECRET = "sk-proj1234567890abcdefghij1234"


async def _no_wait(_sid: str) -> None:
    return None


def _turn() -> Any:
    session = SimpleNamespace(
        id="s1",
        agent_mode="agent",
        sandbox_policy="workspace",
        model_id="default",
        reasoning_effort="medium",
        bypass=False,
    )
    runner = SimpleNamespace(
        tainted_by=lambda _sid: [],
        _wait_pending_taint=_no_wait,
    )

    async def session_now() -> Any:
        return session

    return SimpleNamespace(
        _runner=runner,
        session=session,
        session_now=session_now,
        has_spoken=False,
        folder=".",
        close_prompt=lambda: None,
    )


def _split_said(message: str) -> tuple[str, str]:
    opening, sep, said = message.partition(" It said: ")
    assert sep == " It said: ", f"Missing ' It said: ' marker in: {message!r}"
    assert "\x1b" not in said
    assert "\n" not in said
    assert len(said) <= 300
    return opening, said


def test_program_failed_cleans_ansi_empty_lines_secrets_and_word_bounds() -> None:
    raw = f"\x1b[31mError:\x1b[0m\n\n\x1b]0;title\x07line\tone\x07\n\nAPI_KEY=my_private_val_99 {SECRET}"
    msg = words.program_failed("Claude Code couldn’t finish replying.", raw)
    opening, said = _split_said(msg)
    assert opening == "Claude Code couldn’t finish replying."
    assert said == "Error: line one API_KEY=... ..."
    assert "title" not in msg
    assert "my_private_val_99" not in msg
    assert SECRET not in msg
    assert failure(LastRun(outcome="error", detail=msg)) == (
        "Stopped: Error: line one API_KEY=... ...",
        True,
    )

    key_err = words.program_failed(
        "Claude Code couldn’t finish replying.",
        "API_KEY=my_private_val_99 connection refused. Try again.",
    )
    assert failure(LastRun(outcome="error", detail=key_err)) == (
        "Stopped: API_KEY=... connection refused.",
        True,
    )
    email_err = words.program_failed(
        "Codex couldn’t finish replying.",
        "Cannot save the login of sam@example.com because disk is full.",
    )
    assert failure(LastRun(outcome="error", detail=email_err)) == (
        "Stopped: Cannot save the login of ... because disk is full.",
        True,
    )
    email_end_err = words.program_failed(
        "Codex couldn’t finish replying.",
        "Cannot save sam@example.com. Try again.",
    )
    assert failure(LastRun(outcome="error", detail=email_end_err)) == (
        "Stopped: Cannot save ....",
        True,
    )
    four_dot_err = words.program_failed(
        "Codex couldn’t finish replying.",
        "Failed.... Next step.",
    )
    assert failure(LastRun(outcome="error", detail=four_dot_err)) == (
        "Stopped: Failed....",
        True,
    )

    mid_word = "abcdefg " * 50
    _, trimmed = _split_said(words.program_failed("Codex couldn’t finish replying.", mid_word))
    assert trimmed.endswith("abcdefg…")

    exact_300 = ("abcdef " * 42) + "xyz123"
    assert len(exact_300) == 300
    _, trimmed_exact = _split_said(words.program_failed("Codex couldn’t finish replying.", exact_300))
    assert trimmed_exact.endswith("abcdef…")

    exact_300_period = ("abcdef " * 42) + "xyz12."
    assert len(exact_300_period) == 300
    _, kept_exact = _split_said(
        words.program_failed("Codex couldn’t finish replying.", exact_300_period)
    )
    assert kept_exact == exact_300_period

    straddling_secret = ("word " * 57) + "bad " + SECRET + " end"
    _, redacted = _split_said(
        words.program_failed("Claude Code couldn’t finish replying.", straddling_secret)
    )
    assert SECRET not in redacted
    assert "1234567890" not in redacted
    assert "bad ... end" in redacted

    assert (
        words.program_failed(
            "Codex couldn’t finish replying.",
            "  \x1b[31m\n\n\t\x1b[0m ",
            empty="Codex couldn’t finish replying and gave no details.",
        )
        == "Codex couldn’t finish replying and gave no details."
    )


def test_claude_ending_wraps_technical_errors_and_keeps_known_ones() -> None:
    claude = ClaudeCode("claude", {}, _turn(), None)

    ending = claude._ending(
        {
            "type": "result",
            "is_error": True,
            "result": f"\x1b[31mAPI error 500\x1b[0m\n\n{'abcdefg ' * 50}{SECRET}",
        }
    )
    assert ending.outcome == "error" and ending.detail is not None
    opening, said = _split_said(ending.detail)
    assert opening == "Claude Code couldn’t finish replying."
    assert said.startswith("API error 500 ")
    assert said.endswith("abcdefg…")
    assert SECRET not in ending.detail

    empty = claude._ending({"type": "result", "is_error": True, "result": "\x1b[31m\n\n\x1b[0m"})
    assert empty.detail == "Claude Code couldn’t finish replying and gave no details."

    limit_msg = "You have reached your limit. Resets at 4pm (America/New_York)."
    assert claude._ending({"type": "result", "is_error": True, "result": limit_msg}).detail == limit_msg

    auth = claude._ending({"type": "result", "is_error": True, "result": "Please run /login"})
    assert auth.detail == words.sign_in_first("Claude Code")


async def test_claude_prompt_crash_wraps_last_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProcess:
        is_running = True

        async def send(self, _: dict[str, Any]) -> None:
            return None

        async def read(self) -> None:
            return None

        async def stop(self) -> None:
            return None

        def last_error(self) -> str:
            return f"\x1b[31mfatal crash\x1b[0m API_KEY=my_private_val_99 {'abcdefg ' * 50}"

    claude = ClaudeCode("claude", {}, _turn(), None)

    async def no_keys() -> list[str]:
        return []

    monkeypatch.setattr(claude, "_key_file_names", no_keys)
    monkeypatch.setattr(claude, "_arguments", lambda *_: [])
    claude._started_with = []
    claude._process = FakeProcess()  # type: ignore[assignment]

    with pytest.raises(AgentProblem) as caught:
        await claude.prompt("hello", [])
    opening, said = _split_said(str(caught.value))
    assert opening == "Claude Code stopped unexpectedly."
    assert said.startswith("fatal crash API_KEY=...")
    assert said.endswith("abcdefg…")
    assert "my_private_val_99" not in said


def test_codex_errors_wrap_technical_and_keep_known_ones() -> None:
    msg = codex_in_words(f"\x1b[31mstream failed\x1b[0m\n\n{'abcdefg ' * 50}{SECRET}")
    opening, said = _split_said(msg)
    assert opening == "Codex couldn’t finish replying."
    assert said.startswith("stream failed ")
    assert said.endswith("abcdefg…")
    assert SECRET not in msg

    ask_msg = codex_in_words("bad request", "couldn’t complete the request")
    assert ask_msg == "Codex couldn’t complete the request. It said: bad request."

    assert codex_in_words("   ") == "Codex couldn’t finish replying and gave no details."
    assert codex_in_words("401 Unauthorized") == words.sign_in_first("Codex")
    assert codex_in_words("You hit your usage limit.") == "You hit your usage limit."


async def test_acp_errors_wrap_technical_and_keep_known_ones() -> None:
    class FailingPeer:
        def __init__(self, exc: RpcError) -> None:
            self._exc = exc

        async def ask(self, *_: Any, **__: Any) -> Any:
            raise self._exc

    def make(exc: RpcError) -> AcpAgent:
        agent = AcpAgent(["agy", "acp"], "Antigravity", words.sign_in_first("Antigravity"), {}, _turn(), None)
        agent._peer = FailingPeer(exc)  # type: ignore[assignment]
        return agent

    with pytest.raises(AgentProblem) as caught:
        await make(RpcError(-32603, f"\x1b[31mupstream error\x1b[0m\n\n{'abcdefg ' * 50}{SECRET}"))._ask(
            "session/prompt", {}
        )
    opening, said = _split_said(str(caught.value))
    assert opening == "Antigravity couldn’t finish replying."
    assert said.startswith("upstream error ")
    assert said.endswith("abcdefg…")
    assert SECRET not in said

    with pytest.raises(AgentProblem) as caught_req:
        await make(RpcError(-32603, "boom"))._ask("session/new", {})
    assert str(caught_req.value) == "Antigravity couldn’t complete the request. It said: boom."

    with pytest.raises(SessionGone):
        await make(RpcError(-32002, "Session not found"))._ask("session/resume", {})

    with pytest.raises(AgentProblem, match="^Antigravity isn’t signed in"):
        await make(RpcError(NEEDS_SIGN_IN, "Authentication required"))._ask("session/prompt", {})

    limit = "RESOURCE_EXHAUSTED: quota exceeded"
    with pytest.raises(AgentProblem) as caught_limit:
        await make(RpcError(-32603, limit))._ask("session/prompt", {})
    assert str(caught_limit.value) == limit


def test_rpc_peer_ended_words_wraps_and_stays_single_line() -> None:
    peer = RpcPeer.__new__(RpcPeer)
    peer._name = "Codex"
    peer.process = SimpleNamespace(last_error=lambda: f"\x1b[31mcrashed\x1b[0m {SECRET}")
    opening, said = _split_said(peer._ended_words())
    assert opening == "Codex stopped unexpectedly."
    assert said == "crashed ..."
    assert SECRET not in said

    peer.process = SimpleNamespace(last_error=lambda: "Cannot save the login of sam@example.com")
    ended = peer._ended_words()
    assert "sam@example.com" not in ended
    assert ended == "Codex stopped unexpectedly. It said: Cannot save the login of ..."

    peer.process = SimpleNamespace(last_error=lambda: "")
    assert peer._ended_words() == "Codex stopped unexpectedly."


def test_agent_in_words_wraps_technical_and_keeps_plain_errors() -> None:
    msg = in_words(RuntimeError(f"\x1b[31mLM Studio returned HTTP 500\x1b[0m\n\nAPI_KEY=my_private_val_99 {SECRET}"))
    opening, said = _split_said(msg)
    assert opening == "LM Studio couldn’t complete the request."
    assert said == "LM Studio returned HTTP 500 API_KEY=... ..."
    assert "my_private_val_99" not in msg
    assert SECRET not in msg

    assert in_words(AgentProblem("Already formatted.")) == "Already formatted."
    assert in_words(GitProblem("Git failed.")) == "Git failed."
    assert in_words(EngineError("Model stopped.")) == "Model stopped."
    assert in_words(FileNotFoundError("LM Studio `lms` command not found.")) == "LM Studio `lms` command not found."
    assert in_words(TimeoutError("Loading qwen timed out after 4 min.")) == "Loading qwen timed out after 4 min."
    assert in_words(RuntimeError("Loading was stopped.")) == "Loading was stopped."
    assert in_words(RuntimeError("LM Studio stopped responding.")) == "LM Studio stopped responding."
    assert in_words(RuntimeError("You have reached your limit.")) == "You have reached your limit."


async def test_limit_errors_are_cleaned_redacted_and_trimmed_on_words() -> None:
    raw = f"\x1b[31mAPI error: quota exceeded\x1b[0m\n\nAPI_KEY=my_private_val_99 {SECRET} " + (
        "abcdefg " * 60
    )
    claude = ClaudeCode("claude", {}, _turn(), None)

    class FailingPeer:
        def __init__(self, exc: RpcError) -> None:
            self._exc = exc

        async def ask(self, *_: Any, **__: Any) -> Any:
            raise self._exc

    acp = AcpAgent(["agy", "acp"], "Antigravity", words.sign_in_first("Antigravity"), {}, _turn(), None)
    acp._peer = FailingPeer(RpcError(-32603, raw))  # type: ignore[assignment]
    with pytest.raises(AgentProblem) as caught:
        await acp._ask("session/prompt", {})

    results = [
        in_words(RuntimeError(raw)),
        claude._ending({"type": "result", "is_error": True, "result": raw}).detail,
        codex_in_words(raw),
        str(caught.value),
    ]
    for msg in results:
        assert msg is not None
        assert "\x1b" not in msg
        assert "\n" not in msg
        assert "my_private_val_99" not in msg
        assert SECRET not in msg
        assert len(msg) <= 500
        assert msg.startswith("API error: quota exceeded API_KEY=... ...")
        assert msg.endswith("abcdefg…")

    assert codex_in_words("You\x1b[0m hit your limit.") == "You hit your limit."
    assert codex_in_words("RESOURCE_EXHAUSTED: quota exceeded") == "RESOURCE_EXHAUSTED: quota exceeded"
    clean_limit = "You have reached your limit. Resets at 4pm (America/New_York)."
    assert claude._ending({"type": "result", "is_error": True, "result": clean_limit}).detail == clean_limit


async def test_agent_in_words_wraps_untrusted_prefixes_and_lmstudio_load_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    osc_long = f"\x1b]0;title\x07API_KEY=my_private_val_99 {'abcdefg ' * 60}"
    cases = [
        RuntimeError(
            f"LM Studio couldn’t load qwen. Try again there. LM Studio reported: “{osc_long}”."
        ),
        FileNotFoundError("Config not found: API_KEY=my_private_val_99"),
        TimeoutError("request timed out after API_KEY=my_private_val_99"),
        RuntimeError("LM Studio isn’t ready: API_KEY=my_private_val_99"),
    ]
    for exc in cases:
        _, said = _split_said(in_words(exc))
        assert "title" not in said
        assert "my_private_val_99" not in said
        assert "\x1b" not in said
        assert "API_KEY=..." in said
    _, long_said = _split_said(in_words(cases[0]))
    assert long_said.endswith("abcdefg…")

    assert parse_load_progress_line("\x1b]0;title\x07API_KEY=my_private_val_99 45%") == (
        0.45,
        "API_KEY=... 45%",
    )

    fake_lms = script_program(
        tmp_path / "lms",
        f"#!{sys.executable}\n"
        "import sys\n"
        "if sys.argv[1] == 'ps':\n"
        "    print('[]')\n"
        "elif sys.argv[1] == 'load':\n"
        f"    sys.stderr.write({osc_long!r} + '\\n')\n"
        "    sys.exit(1)\n",
    )
    monkeypatch.setattr("hypergravity_server.lmstudio.find_lms_binary", lambda: str(fake_lms))
    client = LMStudioClient("http://127.0.0.1:1234")
    with pytest.raises(LMStudioError) as caught:
        await client.load_model_streaming("qwen", context_length=4096)
    rendered = in_words(caught.value, action="couldn’t load the model")
    opening, said = _split_said(rendered)
    assert opening == "LM Studio couldn’t load qwen."
    assert "title" not in said
    assert "my_private_val_99" not in said
    assert said.startswith("API_KEY=... ")
    assert said.endswith("abcdefg…")


def test_claude_ending_falls_back_to_errors_when_result_cleans_empty() -> None:
    claude = ClaudeCode("claude", {}, _turn(), None)
    ending = claude._ending(
        {
            "type": "result",
            "is_error": True,
            "result": "\x1b[31m\n\n\x1b[0m",
            "errors": ["\x1b[31m\x1b[0m", "upstream HTTP 500"],
        }
    )
    assert ending.detail == "Claude Code couldn’t finish replying. It said: upstream HTTP 500."


def test_agent_process_last_error_skips_blank_lines_and_redacts_and_caps() -> None:
    proc = AgentProcess.__new__(AgentProcess)
    proc._errors = bytearray(b"fatal: out of disk space\n\x1b[31m\x1b[0m\n")
    proc.error_redacted = False
    assert proc.last_error() == "fatal: out of disk space"
    assert proc.error_redacted is False

    proc._errors = bytearray((f"\x1b[31mAPI_KEY=my_private_val_99 " + "abcdefg " * 100).encode())
    out = proc.last_error()
    assert len(out) <= 300
    assert "\x1b" not in out
    assert "my_private_val_99" not in out
    assert out.startswith("API_KEY=... ")
    assert out.endswith("abcdefg…")
    assert proc.error_redacted is True

    proc._errors = bytearray(b"Cannot save the login of sam@example.com\n")
    peer = RpcPeer.__new__(RpcPeer)
    peer._name = "Codex"
    peer.process = proc
    ended = peer._ended_error()
    assert "sam@example.com" not in str(ended)
    assert ended.redacted is True
    assert setup.as_sentence(ended) is None


async def test_handle_load_model_names_local_model_and_in_words_uses_who(tmp_path: Path) -> None:
    assert in_words(httpx.ConnectError(""), who="The model") == "Couldn’t reach the model. Check that it’s running."
    assert in_words(TimeoutError(""), who="The model") == "The model timed out. Try again."
    assert in_words(httpx.ReadError(""), who="The model") == "The model disconnected mid-response. Try again."

    db = Database(tmp_path / "load.db")
    await db.init()
    session = await db.create_session(
        title="Load",
        workspace_path=str(tmp_path),
        model_id="our-mlx-model",
    )
    events: list[dict[str, Any]] = []

    class LocalFailingLM(LMStudioClient):
        def is_ours(self, model_id: str) -> bool:
            return model_id == "our-mlx-model"

        async def load_model_streaming(self, *_: Any, **__: Any) -> None:
            raise RuntimeError("disk I/O error")

    broadcaster = SessionBroadcaster()
    broadcaster.on_event = lambda _sid, ev: events.append(ev)
    runner = AgentRunner(
        db=db,
        lmstudio=LocalFailingLM("http://127.0.0.1:9"),
        broadcaster=broadcaster,
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    try:
        await runner.handle_load_model(session.id, "our-mlx-model")
        await runner._load_tasks[session.id]
    finally:
        await runner.shutdown()

    assert [e["message"] for e in events if e.get("type") == "error"] == [
        "The model couldn’t load. It said: disk I/O error."
    ]


def test_without_secrets_redacts_email_quoted_and_json() -> None:
    assert without_secrets("Cannot save the login of sam@example.com") == "Cannot save the login of ..."
    assert without_secrets('API_KEY="my_private_val_99"') == 'API_KEY="..."'
    assert without_secrets("TOKEN='my_private_val_99'") == "TOKEN='...'"
    assert without_secrets("SECRET=`my_private_val_99`") == "SECRET=`...`"
    assert without_secrets('{"api_key": "my_private_val_99"}') == '{"api_key": "..."}'
    assert without_secrets('{"status": "completed"}') == '{"status": "completed"}'
    assert without_secrets("codex@0.180.0") == "codex@0.180.0"

    msg = words.program_failed(
        "Codex stopped unexpectedly.",
        'API_KEY="my_private_val_99" {"api_key": "my_private_val_99"} sam@example.com',
    )
    assert "my_private_val_99" not in msg
    assert "sam@example.com" not in msg


def test_program_failed_strips_colon_sgr_charset_and_dcs_escapes() -> None:
    for raw in (
        "\x1b[38:2::255:0:0mboom\x1b[0m",
        "\x1b[4:3mboom\x1b[0m",
        "\x1b(Bboom",
        "\x1bPq#0;2;0;0;0\x1b\\boom",
        "\x1b]0;title\nboom",
    ):
        assert words.program_failed("Codex couldn’t finish replying.", raw) == (
            "Codex couldn’t finish replying. It said: boom."
        )


@pytest.mark.parametrize(("has_trash", "raw_name"), [(True, "trash"), (False, "osascript")])
@pytest.mark.skipif(sys.platform != "darwin", reason="Only macOS starts a program for this")
async def test_to_trash_timeout_names_trash_operation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    has_trash: bool,
    raw_name: str,
) -> None:
    monkeypatch.delenv("HYPERGRAVITY_TRASH", raising=False)
    monkeypatch.setattr(os, "access", lambda *_: has_trash)

    async def timed_out(*_: Any, **__: Any) -> tuple[int, str, str]:
        raise GitProblem(f"{raw_name} timed out after 2 min.") from TimeoutError()

    monkeypatch.setattr(git_work, "_run", timed_out)
    with pytest.raises(GitProblem, match=r"^Moving to Trash timed out after 2 min\.$"):
        await git_work.to_trash(str(tmp_path / "copy"))
