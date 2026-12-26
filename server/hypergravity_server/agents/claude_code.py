"""Claude Code, spoken to through the interface it documents for programs."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import tempfile
from collections import defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from ..config import get_config_path
from ..efforts import nearest
from ..files.rules import claude_config_folder, for_claude_code
from ..models import PlanStep, SessionSummary
from ..tools import _make_unified_diff
from ..words import sign_in_first
from .bridge import KEY_TOOL_NAME, SERVER_NAME, TOOL_NAME, PermissionBridge
from .process import AgentProblem, AgentProcess, SessionGone
from .turn import AgentTurn, Ending, read_text, short_path

_PLAN_STATUS = {"pending": "pending", "in_progress": "in_progress", "completed": "done"}
_HIDDEN = {"ToolSearch", "TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet",
           "EnterPlanMode", "ExitPlanMode", "AskUserQuestion"}
_LOOK_ONLY = "This session may only look at things. Say what you would do instead."
# So many seconds a question waits for the words before it.
_PATIENCE = 2.0
# Same bound as snapshots, so a slow Git call never stalls or aborts a turn.
_SCAN_TIMEOUT = 8.0


class ClaudeCode:
    def __init__(
        self,
        program: str,
        env: dict[str, str],
        turn: AgentTurn,
        ref: str | None,
        note_usage: Any = None,
        efforts_of: Callable[[str], list[str] | None] | None = None,
    ) -> None:
        self._program = program
        self._env = env
        self._turn = turn
        self.ref = ref
        self._note_usage = note_usage or (lambda _: None)
        self._efforts_of = efforts_of
        self._bridge = PermissionBridge(
            self._decide, ask_for_key=lambda name, why: self._turn.ask_for_key(name, why)
        )
        self._config: str | None = None
        self._process: AgentProcess | None = None
        self._started_with: list[str] = []
        self._todo: dict[str, PlanStep] = {}
        self._streamed: set[str] = set()
        self._drafts: dict[int, list[str]] = {}
        # The steps that its output has told of. The question about one comes over another line.
        self._told: defaultdict[str, asyncio.Event] = defaultdict(asyncio.Event)

    async def open(self) -> None:
        await self._bridge.start()
        # Only its owner can read the bridge key.
        fd, self._config = tempfile.mkstemp(prefix=f"hypergravity-{os.getpid()}-", suffix=".json")
        with os.fdopen(fd, "w") as file:
            json.dump(self._bridge.config, file)

    async def close(self) -> None:
        await self._bridge.close()
        if self._process is not None:
            await self._process.stop()
            self._process = None
        if self._config is not None:
            Path(self._config).unlink(missing_ok=True)
            self._config = None

    def _effort(self, session: SessionSummary) -> str | None:
        known = self._efforts_of(session.model_id) if self._efforts_of is not None else None
        if known is None:
            return session.reasoning_effort
        return nearest(session.reasoning_effort, known)

    def _arguments(self, session: SessionSummary, found: Iterable[str] = ()) -> list[str]:
        mode, policy = session.agent_mode, session.sandbox_policy
        # With the key it could approve its own steps.
        key = str(get_config_path().resolve())
        settings: dict[str, Any] = {
            "showThinkingSummaries": True,
            "permissions": {
                "allow": [f"mcp__{SERVER_NAME}__{KEY_TOOL_NAME}"],
                "deny": [f"Read(/{key})", f"Edit(/{key})"],
            },
        }
        if mode == "auto" and policy == "workspace":
            # Commands run without a question where its sandbox keeps them in the folder.
            settings["sandbox"] = {
                "enabled": True,
                "autoAllowBashIfSandboxed": True,
                "filesystem": {"denyRead": [key]},
            }
        # Changes of files come here in every mode, and `may` settles them.
        permission = "plan" if mode == "plan" else "default"
        words = [
            "-p",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--include-partial-messages",
            "--verbose",
            "--permission-mode", permission,
            "--permission-prompt-tool", f"mcp__{SERVER_NAME}__{TOOL_NAME}",
            "--mcp-config", self._config or "",
            "--settings", json.dumps(settings),
        ]  # fmt: skip
        if effort := self._effort(session):
            words += ["--effort", effort]
        disallowed: list[str] = []
        if mode == "ask":
            # Commands too: the person's own settings may let some through without a question.
            disallowed = ["Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"]
        elif policy == "read_only":
            disallowed = ["Edit", "Write", "MultiEdit", "NotebookEdit"]
        # Kept out of `--settings` so the sandbox still lets programs read `.env`.
        disallowed += for_claude_code(claude_config_folder(self._env), found)
        if disallowed:
            words += ["--disallowedTools", ",".join(disallowed)]
        if session.model_id and session.model_id != "default":
            words += ["--model", session.model_id]
        return words

    async def _key_file_names(self) -> list[str]:
        # Imported here because `files.where` imports `git_work`, which imports `agents`.
        from ..files.where import files_with_keys
        from ..git_run import GitProblem, ask

        home = Path(self._env["HOME"]) if self._env.get("HOME") else Path.home()
        try:
            async with asyncio.timeout(_SCAN_TIMEOUT):
                top = await ask(self._turn.folder, "rev-parse", "--show-toplevel")
                root = top or self._turn.folder
                # Never walk a whole home folder on every prompt.
                if top is None and home.resolve().is_relative_to(Path(root).resolve()):
                    return []
                kept = await files_with_keys(root)
                return [Path(path).name for path in kept.paths]
        except (TimeoutError, GitProblem, OSError):
            return []

    async def prompt(self, text: str, images: list[str]) -> Ending:
        arguments = self._arguments(self._turn.session, await self._key_file_names())
        if self._process is not None and (
            arguments != self._started_with or not self._process.is_running
        ):
            await self._process.stop()
            self._process = None
        if self._process is None:
            self._started_with = arguments
            resume = ["--resume", self.ref] if self.ref else []
            self._process = await AgentProcess.start(
                [self._program, *arguments, *resume], cwd=self._turn.folder, env=self._env
            )
        process = self._process
        content: list[dict[str, Any]] = [{"type": "text", "text": text}] if text else []
        for url in images:
            if match := re.match(r"data:([\w/+.-]+);base64,(.*)", url, re.S):
                source = {"type": "base64", "media_type": match[1], "data": match[2]}
                content.append({"type": "image", "source": source})
        await process.send(
            {
                "type": "user",
                "message": {"role": "user", "content": content},
                "parent_tool_use_id": None,
            }
        )
        try:
            while (message := await process.read()) is not None:
                if ending := await self._take(message):
                    return ending
        except asyncio.CancelledError:
            self._turn.close_prompt()
            # It writes down what it has done until then, and goes on from there next time.
            process.interrupt()
            self._process = None
            await asyncio.shield(process.stop(patience=2.0))
            raise
        self._process = None
        await process.stop()
        detail = process.last_error()
        if self.ref and "No conversation found" in detail:
            raise SessionGone
        raise AgentProblem("Claude Code stopped unexpectedly" + (f": {detail}" if detail else "."))

    # What it says

    async def _take(self, message: dict[str, Any]) -> Ending | None:
        kind = message.get("type")
        # What its helpers say to each other stays between them. Their steps show as one.
        if kind != "result" and message.get("parent_tool_use_id"):
            self._has_told(message.get("message") or {})
            return None
        if kind == "system":
            await self._take_system(message)
        elif kind == "stream_event":
            await self._take_piece(message.get("event") or {})
        elif kind == "assistant":
            await self._take_message(message.get("message") or {})
            self._has_told(message.get("message") or {})
        elif kind == "user":
            await self._take_results(message)
        elif kind == "rate_limit_event":
            self._note_usage(_usage(message.get("rate_limit_info") or {}))
        elif kind == "result":
            return self._ending(message)
        return None

    async def _take_system(self, message: dict[str, Any]) -> None:
        subtype = message.get("subtype")
        if subtype == "init":
            self.ref = message.get("session_id") or self.ref
            await self._turn.status("thinking", "Thinking")
        elif subtype == "api_retry":
            await self._turn.status(
                "thinking", f"Retrying, attempt {message.get('attempt') or 1}"
            )
        elif subtype == "status" and message.get("status") == "compacting":
            await self._turn.status("thinking", "Shortening the conversation")
        elif subtype == "thinking_tokens":
            count = int(message.get("estimated_tokens") or 0)
            if count >= 1000:
                await self._turn.status("thinking", f"Thinking, {count / 1000:.0f}K tokens")

    async def _take_piece(self, event: dict[str, Any]) -> None:
        kind, index = event.get("type"), int(event.get("index") or 0)
        if kind == "message_start":
            self._streamed.add(str((event.get("message") or {}).get("id")))
            self._drafts.clear()
        elif kind == "content_block_start":
            block = event.get("content_block") or {}
            if block.get("type") == "text":
                await self._turn.new_paragraph()
            elif block.get("type") == "tool_use":
                self._drafts[index] = [str(block.get("name")), ""]
        elif kind == "content_block_delta":
            delta = event.get("delta") or {}
            if delta.get("type") == "text_delta":
                await self._turn.say(delta.get("text") or "")
            elif delta.get("type") == "thinking_delta":
                await self._turn.think(delta.get("thinking") or "")
            elif delta.get("type") == "input_json_delta" and index in self._drafts:
                draft = self._drafts[index]
                draft[1] += delta.get("partial_json") or ""
                if words := _draft_words(*draft):
                    await self._turn.status("streaming", words)

    async def _take_message(self, message: dict[str, Any]) -> None:
        was_streamed = message.get("id") in self._streamed
        for block in message.get("content") or []:
            kind = block.get("type")
            if kind == "text" and not was_streamed:
                await self._turn.new_paragraph()
                await self._turn.say(block.get("text") or "")
            elif kind == "thinking" and not was_streamed:
                await self._turn.think(block.get("thinking") or "")
            elif kind == "tool_use":
                await self._note_step(block["id"], block["name"], block.get("input") or {})

    def _has_told(self, message: dict[str, Any]) -> None:
        content = message.get("content")
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_use":
                self._told[str(block.get("id"))].set()

    async def _take_results(self, message: dict[str, Any]) -> None:
        content = (message.get("message") or {}).get("content")
        detail = message.get("tool_use_result")
        for block in content if isinstance(content, list) else []:
            if block.get("type") != "tool_result":
                continue
            output = _as_text(block.get("content"))
            if isinstance(detail, dict) and "stdout" in detail:
                parts = [detail.get("stdout") or "", detail.get("stderr") or ""]
                output = "\n".join(p for p in parts if p) or output
            await self._turn.end_step(
                block["tool_use_id"], output=output, worked=not block.get("is_error")
            )
            await self._turn.status("thinking", "Thinking")

    def _ending(self, message: dict[str, Any]) -> Ending:
        self.ref = message.get("session_id") or self.ref
        words = str(message.get("result") or "").strip()
        if not message.get("is_error"):
            return Ending("completed" if self._turn.has_spoken or words else "empty")
        subtype = message.get("subtype")
        if subtype == "error_max_turns":
            return Ending("turn_limit", str(message.get("num_turns") or ""))
        errors = "; ".join(str(e) for e in message.get("errors") or [])
        detail = words or errors or "Claude Code reported an error without details."
        if "/login" in detail or "authentication" in detail.lower():
            detail = sign_in_first("Claude Code")
        return Ending("error", detail[:500])

    # What it does

    async def _note_step(self, id: str, name: str, given: dict[str, Any]) -> None:
        if name == "TodoWrite":
            await self._turn.plan(
                [
                    PlanStep(
                        title=str(item.get("content") or ""),
                        status=_PLAN_STATUS.get(item.get("status"), "pending"),  # type: ignore[arg-type]
                    )
                    for item in given.get("todos") or []
                    if isinstance(item, dict) and item.get("content")
                ]
            )
        elif name == "TaskCreate":
            self._todo[str(len(self._todo) + 1)] = PlanStep(title=str(given.get("subject") or ""))
            await self._turn.plan(list(self._todo.values()))
        elif name == "TaskUpdate":
            number = str(given.get("taskId") or "")
            if (step := self._todo.get(number)) and given.get("status"):
                if given["status"] == "deleted":
                    del self._todo[number]
                else:
                    step.status = _PLAN_STATUS.get(given["status"], "pending")  # type: ignore[assignment]
                await self._turn.plan(list(self._todo.values()))
        elif name not in _HIDDEN:
            step_name, arguments = self._in_our_words(name, given)
            diff = None if self._turn.has_change(id) else await self._preview(name, given)
            await self._turn.step(id, step_name, arguments, diff=diff)

    def _in_our_words(self, name: str, given: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        def path(key: str = "file_path") -> str:
            return short_path(str(given.get(key) or ""), self._turn.folder)

        match name:
            case "Bash":
                return "run_command", {"command": given.get("command") or ""}
            case "Read":
                return "read_file", {"path": path()}
            case "Edit" | "MultiEdit":
                return "edit_file", {"path": path()}
            case "NotebookEdit":
                return "edit_file", {"path": path("notebook_path")}
            case "Write":
                return "write_file", {"path": path()}
            case "Glob":
                return "find_files", {"pattern": given.get("pattern") or ""}
            case "Grep":
                return "search_files", {"query": given.get("pattern") or ""}
            case "LS":
                return "list_dir", {"path": path("path")}
            case "WebSearch":
                return "web_search", {"query": given.get("query") or ""}
            case "WebFetch":
                return "web_fetch", {"url": given.get("url") or ""}
            case "Task" | "Agent":
                return "helper", {"task": given.get("description") or "", **given}
        if name == f"mcp__{SERVER_NAME}__{KEY_TOOL_NAME}":
            return KEY_TOOL_NAME, {"name": given.get("name") or "", "why": given.get("why") or ""}
        if match := re.fullmatch(r"mcp__(.+?)__(.+)", name):
            return "other_tool", {"tool": match[2], "from": match[1], **given}
        return "other_tool", {"tool": name, **given}

    async def _preview(self, name: str, given: dict[str, Any]) -> str | None:
        """What a change does to its file. It may be done already when this is asked."""
        if name not in ("Edit", "Write"):
            return None
        path = Path(self._turn.folder) / str(given.get("file_path") or "")
        now = await read_text(path)
        label = short_path(str(path), self._turn.folder)
        if name == "Write":
            new = str(given.get("content") or "")
            old = now if now is not None and now != new else ""
            return _make_unified_diff(old, new, f"a/{label}" if old else "/dev/null", f"b/{label}")
        before, after = str(given.get("old_string") or ""), str(given.get("new_string") or "")
        count = -1 if given.get("replace_all") else 1
        if now is not None and before and before in now:
            old, new = now, now.replace(before, after, count)
        elif now is not None and after and after in now:
            old, new = now.replace(after, before, count), now
        else:
            old, new = before, after
        return _make_unified_diff(old, new, f"a/{label}", f"b/{label}")

    async def _decide(self, name: str, given: dict[str, Any], id: str) -> dict[str, Any]:
        def no(why: str) -> dict[str, Any]:
            return {"behavior": "deny", "message": why}

        if name == f"mcp__{SERVER_NAME}__{TOOL_NAME}":
            return no("This is not for direct use.")
        # Else a step could stand above the words that announce it, when this Mac is busy.
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._told[id].wait(), _PATIENCE)
        allowed = {"behavior": "allow", "updatedInput": given}
        if name == f"mcp__{SERVER_NAME}__{KEY_TOOL_NAME}":
            return allowed
        if name == "AskUserQuestion":
            answers: dict[str, str] = {}
            for asked in given.get("questions") or []:
                options = [o for o in asked.get("options") or [] if isinstance(o, dict)]
                lines = [f"{o['label']}: {o['description']}" for o in options if o.get("description")]
                words = "\n".join([str(asked.get("question") or ""), *(["", *lines] if lines else [])])
                answers[asked.get("question") or ""] = await self._turn.answer_to(
                    id, words, [str(o.get("label") or "") for o in options]
                )
            return {"behavior": "allow", "updatedInput": {**given, "answers": answers}}
        if name == "ExitPlanMode":
            if plan := str(given.get("plan") or "").strip():
                await self._turn.new_paragraph()
                await self._turn.say(plan)
            return no("The person reads the plan now and will say how to go on. Stop here.")
        if name in _HIDDEN:
            return allowed
        await self._note_step(id, name, given)
        command = str(given.get("command") or "") if name == "Bash" else None
        if await self._turn.may(id, command=command, why=str(given.get("description") or "")):
            return allowed
        if self._turn.session.agent_mode in ("ask", "plan"):
            return no(_LOOK_ONLY)
        return no("The person said no to this step. Ask what they want instead, or go on without it.")


def _as_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for block in content if isinstance(content, list) else []:
        if isinstance(block, dict):
            parts.append(block.get("text") or f"[{block.get('type') or 'other'}]")
    return "\n".join(str(p) for p in parts)


def _draft_words(name: str, written: str) -> str:
    found = re.search(r'"file_path"\s*:\s*"((?:[^"\\]|\\.)+)"', written)
    file = found[1].rsplit("/", 1)[-1] if found else ""
    if name == "Bash":
        return "Writing a command"
    if name not in ("Write", "Edit"):
        return ""
    # Counted roughly, so that the words don't change with every line.
    lines = written.count("\\n") // 10 * 10
    words = f"Writing {file}" if file else "Writing a change"
    return f"{words}, {lines} lines" if lines else words


def _usage(info: dict[str, Any]) -> list[dict[str, Any]]:
    names = {"five_hour": "5 hours", "seven_day": "Week"}
    return [
        {"name": names.get(key, key.replace("_", " ")), "used": window.get("utilization"),
         "resets_at": window.get("resetsAt")}
        for key, window in (info.get("unifiedWindows") or {}).items()
        if isinstance(window, dict) and window.get("utilization") is not None
    ]  # fmt: skip
