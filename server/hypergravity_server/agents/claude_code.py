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
from typing import Any, Literal

from .. import update_paths
from ..computer.tools import COMPUTER_TOOLS
from ..config import get_config_path, get_db_path
from ..efforts import nearest
from ..files.rules import claude_config_folder, for_agent, for_claude_code
from ..models import PlanStep, RunOutcome, SessionSummary
from ..outcomes import record_ending
from ..starting import as_powershell
from ..tools import _make_unified_diff
from ..words import UPDATE_PRIVATE, clean_error, clean_said, program_failed, sign_in_first
from ..work_details import Guard, limit_of, moment
from .bridge import (
    CALL_TOOL_NAME,
    DESCRIBE_TOOL_NAME,
    COLLABORATION_TOOLS,
    KEY_TOOL_NAME,
    SERVER_NAME,
    READ_ONLY_PROXIES,
    PREVIEW_TOOL_NAMES,
    READ_DOCUMENT_TOOL_NAME,
    SUGGEST_RULE_TOOL_NAME,
    TOOL_NAME,
    USE_SKILL_TOOL_NAME,
    WEB_FETCH_TOOL_NAME,
    WEB_SEARCH_TOOL_NAME,
    PermissionBridge,
)
from .process import AgentProblem, AgentProcess, SessionGone
from .turn import (
    AgentTurn,
    Ending,
    check_pre_write_bytes,
    check_pre_write_edit,
    read_text,
    short_path,
)

_PLAN_STATUS = {"pending": "pending", "in_progress": "in_progress", "completed": "done"}
_HIDDEN = {"ToolSearch", "TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet",
           "EnterPlanMode", "ExitPlanMode", "AskUserQuestion"}
_GATED_PROXY_TOOLS = (WEB_SEARCH_TOOL_NAME, WEB_FETCH_TOOL_NAME, CALL_TOOL_NAME)
_MCP_COMPUTER = frozenset(f"mcp__{SERVER_NAME}__{name}" for name in COMPUTER_TOOLS)
_MCP_READ_ONLY_PROXY = frozenset(f"mcp__{SERVER_NAME}__{name}" for name in READ_ONLY_PROXIES + PREVIEW_TOOL_NAMES)
_MCP_PREVIEW = frozenset(f"mcp__{SERVER_NAME}__{name}" for name in PREVIEW_TOOL_NAMES)
_MCP_HELPING = frozenset(f"mcp__{SERVER_NAME}__{name}" for name in COLLABORATION_TOOLS)
_MCP_GATED_PROXY = frozenset(f"mcp__{SERVER_NAME}__{name}" for name in _GATED_PROXY_TOOLS)
_LOOK_ONLY = "This session may only look at things. Say what you would do instead."
# So many seconds a question waits for the words before it.
_PATIENCE = 2.0
# On Windows it has a tool for each of them, and which one it takes is its own choice.
_SHELLS = ("Bash", "PowerShell") if os.name == "nt" else ("Bash",)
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
        note_limit: Any = None,
    ) -> None:
        self._program = program
        self._env = env
        self.fresh_environment: dict[str, str] | None = None
        self._turn = turn
        self.ref = ref
        self._note_usage = note_usage or (lambda _: None)
        self._note_limit = note_limit or (lambda _: None)
        self._efforts_of = efforts_of
        self._bridge = PermissionBridge(
            self._decide,
            ask_for_key=lambda name, why: self._turn.ask_for_key(name, why),
            preview_ready=lambda: isinstance(self._turn, AgentTurn) and self._turn.preview_ready(),
            helping=lambda: self._turn.helping_tools() if isinstance(self._turn, AgentTurn) else [],
            proxy_tool=lambda name, args: self._turn.call_proxy_tool(name, args),
            computer=turn if isinstance(turn, AgentTurn) else None,
            scrub=lambda text: self._turn.scrub_text(text),
        )
        self._config: str | None = None
        self._process: AgentProcess | None = None
        self._started_with: list[str] = []
        self._actual_mode: str | None = None
        self._without_auto = False
        self._todo: dict[str, PlanStep] = {}
        self._streamed: set[str] = set()
        self._commands: dict[str, tuple[str, str]] = {}
        # Keyed by (parent_tool_use_id, block index) so parent and child streams do not collide.
        self._drafts: dict[tuple[str | None, int], list[str]] = {}
        self._child_parents: dict[str, str] = {}
        self._parent_owned: set[str] = set()
        # Step IDs whose permission callback ran before stdout delivered their assistant message.
        self._provisional: set[str] = set()
        self._provisional_children: defaultdict[str, set[str]] = defaultdict(set)
        self._helper_names: dict[str, str] = {}
        self._last_model: str | None = None
        # The steps that its output has told of. The question about one comes over another line.
        self._told: defaultdict[str, asyncio.Event] = defaultdict(asyncio.Event)
        # Outer wrapper IDs for gated proxy tools; PermissionBridge owns their step and taint.
        self._proxy_steps: set[str] = set()

    async def open(self) -> None:
        if self._config is not None:
            return
        await self._listen()
        if isinstance(self._turn, AgentTurn) and self._turn.apps_note():
            await self._prepare_program()

    async def _listen(self) -> None:
        await self._bridge.start()
        # Only its owner can read the bridge key.
        fd, self._config = tempfile.mkstemp(prefix=f"hypergravity-{os.getpid()}-", suffix=".json")
        with os.fdopen(fd, "w") as file:
            json.dump(self._bridge.config, file)

    def _reset_process_state(self) -> None:
        self._commands.clear()
        self._actual_mode = None
        self._streamed.clear()
        self._drafts.clear()
        self._child_parents.clear()
        self._parent_owned.clear()
        self._provisional.clear()
        self._provisional_children.clear()
        self._helper_names.clear()
        self._told.clear()
        self._proxy_steps.clear()

    async def close(self) -> None:
        await self._bridge.close()
        if self._process is not None:
            await self._process.stop()
            self._process = None
        self._reset_process_state()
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
        # With the key or external MCP files it could approve steps or call external tools.
        config_path = get_config_path()
        key = str(config_path.resolve())
        config_dir = config_path.parent.resolve()
        mcp_token = str((config_dir / "mcp-token").resolve())
        mcp_json = str((config_dir / "mcp.json").resolve())
        private = str((get_db_path().parent / "computer").resolve())
        deny_paths = list(dict.fromkeys((key, mcp_token, mcp_json, private)))
        updates = sorted(map(str, update_paths.roots())) + [p + "*" for p in sorted(update_paths.shelves())]
        deny_paths += updates
        allow_mcp = [
            f"mcp__{SERVER_NAME}__{KEY_TOOL_NAME}",
            *(f"mcp__{SERVER_NAME}__{name}" for name in READ_ONLY_PROXIES),
        ]
        if self._bridge.preview_on():
            allow_mcp.extend(sorted(_MCP_PREVIEW))
        allow_mcp.extend(f"mcp__{SERVER_NAME}__{name}" for name in sorted(self._bridge.collaboration_names()))
        if self._bridge.apps_on():
            allow_mcp.extend(sorted(_MCP_COMPUTER))
        # Let web/tool calls go straight to PermissionBridge so approval runs once, outside ask/plan.
        if mode not in ("ask", "plan"):
            allow_mcp += [f"mcp__{SERVER_NAME}__{name}" for name in _GATED_PROXY_TOOLS]
        # Files that the person sends along with a message lie beside the project. Giving them was the yes.
        if (given := self._turn.given_folder()) is not None:
            allow_mcp.append(f"Read(/{_in_rules(given)}/**)")
        settings: dict[str, Any] = {
            "showThinkingSummaries": True,
            "fastMode": False,
            "permissions": {
                "allow": allow_mcp,
                "deny": [
                    rule
                    for path in [*deny_paths, *(p + "/**" for p in updates)]
                    for rule in (f"Read(/{_in_rules(path)})", f"Edit(/{_in_rules(path)})")
                ],
            },
        }
        permission = "plan" if mode == "plan" else "default"
        if mode == "auto":
            if session.bypass:
                permission = "bypassPermissions"
            elif not self._without_auto:
                permission = "auto"
        words = [
            "-p",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--include-partial-messages",
            "--verbose",
            "--permission-mode", permission,
            "--setting-sources", "",
            "--append-system-prompt", for_agent(session),
            "--permission-prompt-tool", f"mcp__{SERVER_NAME}__{TOOL_NAME}",
            "--mcp-config", self._config or "",
            "--settings", json.dumps(settings),
        ]  # fmt: skip
        if permission == "bypassPermissions":
            words.append("--allow-dangerously-skip-permissions")
        if effort := self._effort(session):
            words += ["--effort", effort]
        disallowed: list[str] = []
        if mode == "ask":
            # Commands too: the person's own settings may let some through without a question.
            disallowed = [
                "Edit", "Write", "MultiEdit", "NotebookEdit", *_SHELLS,
                "WebSearch", "WebFetch",
                *(f"mcp__{SERVER_NAME}__{name}" for name in _GATED_PROXY_TOOLS),
            ]
        elif mode == "plan":
            if policy == "read_only":
                disallowed = ["Edit", "Write", "MultiEdit", "NotebookEdit"]
            disallowed += [
                "WebSearch", "WebFetch",
                *(f"mcp__{SERVER_NAME}__{name}" for name in _GATED_PROXY_TOOLS),
            ]
        elif policy == "read_only" and not session.bypass:
            disallowed = ["Edit", "Write", "MultiEdit", "NotebookEdit"]
            if mode == "auto":
                disallowed += _SHELLS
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

        own = self._env.get("HOME") if os.name != "nt" else self._env.get("USERPROFILE")
        home = Path(own) if own else Path.home()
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

    def _disabled(self, key: str) -> bool:
        # We start with empty setting sources. Honour the person's explicit opt-outs.
        try:
            data = json.loads((claude_config_folder(self._env) / "settings.json").read_text("utf-8"))
        except (OSError, ValueError):
            return False
        if not isinstance(data, dict):
            return False
        return any(isinstance(source, dict) and source.get(key) in ("disable", True)
                   for source in (data, data.get("permissions")))

    async def prepare(self) -> None:
        self._bridge.waiting = True
        await self._listen()
        await self._prepare_program()

    async def _prepare_program(self) -> None:
        session = self._turn.session
        if session.bypass and self._disabled("disableBypassPermissionsMode"):
            return
        if session.agent_mode == "auto" and not session.bypass:
            self._without_auto = self._disabled("disableAutoMode")
        await self._start(self._arguments(session, await self._key_file_names()))
        assert self._process
        # Only initialization is allowed to speak before the message.
        async with asyncio.timeout(15):
            while message := await self._process.read():
                response = message.get("response") or {}
                if message.get("type") == "control_response" and response.get("request_id") == "initialize":
                    return
                if message.get("type") != "system":
                    break
        await self._process.stop()
        self._process = None

    async def _start(self, arguments: list[str]) -> None:
        self._reset_process_state()
        self._started_with = arguments
        resume = ["--resume", self.ref] if self.ref else []
        self._process = await AgentProcess.start(
            [self._program, *arguments, *resume], cwd=self._turn.folder, env=self._env
        )
        if isinstance(self._turn, AgentTurn):
            self._turn.process = self._process
        await self._process.send({
            "type": "control_request", "request_id": "initialize",
            "request": {"subtype": "initialize", "hooks": {
                "PreToolUse": [{"matcher": "|".join(_SHELLS), "hookCallbackIds": ["folder"]}],
            }},
        })

    async def prompt(self, text: str, images: list[str]) -> Ending:
        # Live control is released before cancellation reaches this coroutine.
        live = isinstance(self._turn, AgentTurn) and self._turn.live
        found = await self._key_file_names()
        session = await self._turn.session_now()
        if session.bypass and self._disabled("disableBypassPermissionsMode"):
            await self._use_auto()
            session = await self._turn.session_now()
        if session.agent_mode == "auto" and not session.bypass:
            self._without_auto = (self.fresh_environment is None and self._without_auto) or self._disabled("disableAutoMode")
        arguments = self._arguments(session, found)
        if self._process is not None and (
            arguments != self._started_with or not self._process.is_running
        ):
            await self._process.stop()
            self._process = None
        if self.fresh_environment is not None:
            turn = self._turn if isinstance(self._turn, AgentTurn) else None
            if self._process and turn:
                turn.activate_widget(self._env)
            else:
                # A changed command line gets a new bridge key as well.
                self._env = self.fresh_environment
                await self.close()
                await self._listen()
                arguments = self._arguments(session, found)
            self.fresh_environment = None
        if self._process is None:
            await self._start(arguments)
        assert self._process is not None
        self._bridge.waiting = False
        self._commands.clear()
        process = self._process
        content: list[dict[str, Any]] = [{"type": "text", "text": text}] if text else []
        for url in images:
            if match := re.match(r"data:([\w/+.-]+);base64,(.*)", url, re.S):
                source = {"type": "base64", "media_type": match[1], "data": match[2]}
                content.append({"type": "image", "source": source})
        if isinstance(self._turn, AgentTurn) and self._turn.timeline:
            self._turn.timeline.mark("prompt")
        await process.send(
            {
                "type": "user",
                "message": {"role": "user", "content": content},
                "parent_tool_use_id": None,
            }
        )
        self._last_model = None
        ending: Ending | None = None
        started = False
        try:
            while (message := await process.read()) is not None:
                if message.get("type") in ("system", "assistant", "stream_event", "user"):
                    started = True
                if ending := await self._take(message):
                    break
        except asyncio.CancelledError:
            self._turn.close_prompt()
            # It writes down what it has done until then, and goes on from there next time.
            process.interrupt(in_its_words={
                "type": "control_request", "request_id": "stop", "request": {"subtype": "interrupt"},
            })
            self._process = None
            await asyncio.shield(process.stop(patience=0.18 if live else 2.0))
            raise
        if ending is not None:
            await record_ending(self._turn, ending, model_id=self._last_model)
            return ending
        self._process = None
        await process.stop()
        detail = process.last_error()
        # Only retry an option rejected at launch, never a prompt that may have done work.
        if not started and session.agent_mode == "auto":
            if session.bypass and re.search("bypassPermissions|skip-permissions|bypass permissions", detail, re.I):
                await self._use_auto()
                return await self.prompt(text, images)
            if not session.bypass and not self._without_auto and re.search("permission-mode|disableAutoMode", detail):
                self._without_auto = True
                return await self.prompt(text, images)
        if self.ref and "No conversation found" in detail:
            raise SessionGone
        opening = "Claude Code stopped unexpectedly."  # words: draft
        raise AgentProblem(program_failed(opening, detail, empty=opening))

    async def _use_auto(self) -> None:
        session = await self._turn.session_now()
        if not session.bypass:
            return
        runner = self._turn._runner
        await runner.db.update_session(session.id, bypass=False)
        if runner.keeper:
            runner.keeper.tell(session.id)
        await self._turn.say("Claude Code has Bypass turned off on this computer. Using Auto.\n\n")  # words: draft

    # What it says

    async def _take(self, message: dict[str, Any]) -> Ending | None:
        kind = message.get("type")
        if kind == "control_request" and self._process:
            request = message.get("request") or {}
            if request.get("subtype") == "hook_callback" and request.get("callback_id") == "folder":
                self._remember_command(request)
                await self._process.send({"type": "control_response", "response": {
                    "subtype": "success", "request_id": message["request_id"], "response": {},
                }})
            return None
        raw_parent = message.get("parent_tool_use_id")
        parent_id = str(raw_parent) if raw_parent else None
        if parent_id is None and kind in ("result", "assistant", "prompt_suggestion"):
            candidate = message.get("prompt_suggestion") or message.get("suggestion")
            if isinstance(candidate, str) and isinstance(self._turn, AgentTurn):
                self._turn.suggest(candidate)
        if kind == "system":
            if parent_id is None:
                await self._take_system(message)
        elif kind == "stream_event":
            await self._take_piece(message.get("event") or {}, parent_id)
        elif kind == "assistant":
            await self._take_message(message.get("message") or {}, parent_id)
            self._has_told(message.get("message") or {}, parent_id)
        elif kind == "user":
            await self._take_results(message, parent_id)
        elif kind == "rate_limit_event":
            if parent_id is None:
                self._note_usage(_usage(message.get("rate_limit_info") or {}))
        elif kind == "result":
            if parent_id is None:
                return self._ending(message)
        return None

    async def _take_system(self, message: dict[str, Any]) -> None:
        subtype = message.get("subtype")
        if subtype == "init":
            self.ref = message.get("session_id") or self.ref
            self._actual_mode = str(message.get("permissionMode") or message.get("permission_mode") or "")
            if "--allow-dangerously-skip-permissions" in self._started_with and self._actual_mode != "bypassPermissions":
                await self._use_auto()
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

    async def _take_piece(
        self, event: dict[str, Any], parent_id: str | None = None
    ) -> None:
        kind, index = event.get("type"), int(event.get("index") or 0)
        key = (parent_id, index)
        if kind == "message_start":
            if parent_id is None:
                self._streamed.add(str((event.get("message") or {}).get("id")))
            for existing in [k for k in self._drafts if k[0] == parent_id]:
                del self._drafts[existing]
        elif kind == "content_block_start":
            block = event.get("content_block") or {}
            if block.get("type") == "text" and parent_id is None:
                await self._turn.new_paragraph()
            elif block.get("type") == "tool_use":
                self._drafts[key] = [str(block.get("name")), ""]
        elif kind == "content_block_stop":
            self._drafts.pop(key, None)
        elif kind == "content_block_delta":
            delta = event.get("delta") or {}
            if delta.get("type") == "text_delta" and parent_id is None:
                await self._turn.say(delta.get("text") or "")
            elif delta.get("type") == "thinking_delta" and parent_id is None:
                await self._turn.think(delta.get("thinking") or "")
            elif delta.get("type") == "input_json_delta" and key in self._drafts:
                draft = self._drafts[key]
                draft[1] += delta.get("partial_json") or ""
                if parent_id is None and (words := _draft_words(*draft)):
                    await self._turn.status("streaming", words)

    def _owner_of(self, tool_id: str) -> tuple[bool, str | None]:
        if self._turn.has_step(tool_id):
            if tool_id in self._provisional:
                return False, None
            return True, self._turn.parent_of(tool_id)
        if tool_id in self._parent_owned:
            return True, None
        if tool_id in self._child_parents:
            return True, self._child_parents[tool_id]
        return False, None

    async def _claim_owner(
        self,
        tool_id: str,
        parent_id: str | None,
        *,
        helper_name: str | None = None,
    ) -> bool:
        known, owner = self._owner_of(tool_id)
        if known and owner != parent_id:
            return False
        was_provisional = tool_id in self._provisional
        self._provisional.discard(tool_id)
        if parent_id is None:
            self._parent_owned.add(tool_id)
        elif parent_id != tool_id:
            self._child_parents.setdefault(tool_id, parent_id)
        if was_provisional:
            helper = helper_name or (self._helper_names.get(parent_id) if parent_id else None)
            await self._turn.attach_parent(tool_id, parent_id, helper)
            parent_helper = self._helper_names.get(parent_id) if parent_id else None
            for sub_id in self._provisional_children.pop(tool_id, ()):
                await self._turn.attach_parent(sub_id, parent_id, parent_helper)
        return True

    async def _take_message(
        self, message: dict[str, Any], parent_id: str | None = None
    ) -> None:
        was_streamed = parent_id is None and message.get("id") in self._streamed
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text" and parent_id is None and not was_streamed:
                await self._turn.new_paragraph()
                await self._turn.say(block.get("text") or "")
            elif kind == "thinking" and parent_id is None and not was_streamed:
                await self._turn.think(block.get("thinking") or "")
            elif kind == "tool_use":
                tool_id = str(block["id"])
                given = block.get("input") or {}
                helper = (
                    _helper_name(given)
                    if block.get("name") in ("Task", "Agent")
                    else None
                )
                if not await self._claim_owner(tool_id, parent_id, helper_name=helper):
                    continue
                await self._note_step(
                    tool_id,
                    block["name"],
                    given,
                    parent_call_id=parent_id,
                )

    def _has_told(
        self, message: dict[str, Any], parent_id: str | None = None
    ) -> None:
        content = message.get("content")
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                tool_id = str(block.get("id"))
                known, owner = self._owner_of(tool_id)
                if known and owner != parent_id:
                    continue
                if parent_id is None:
                    self._parent_owned.add(tool_id)
                elif parent_id != tool_id:
                    self._child_parents.setdefault(tool_id, parent_id)
                self._told[tool_id].set()

    async def _take_results(
        self, message: dict[str, Any], parent_id: str | None = None
    ) -> None:
        content = (message.get("message") or {}).get("content")
        detail = message.get("tool_use_result")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            tool_use_id = str(block["tool_use_id"])
            if tool_use_id in self._proxy_steps:
                self._proxy_steps.discard(tool_use_id)
                for draft_key in [k for k in self._drafts if k[0] == tool_use_id]:
                    del self._drafts[draft_key]
                if parent_id is None:
                    await self._turn.status("thinking", "Thinking")
                continue
            if tool_use_id in self._provisional:
                if not await self._claim_owner(tool_use_id, parent_id):
                    continue
            elif not self._turn.has_step(tool_use_id) or self._turn.parent_of(tool_use_id) != parent_id:
                continue
            output = _as_text(block.get("content"))
            if isinstance(detail, dict) and "stdout" in detail:
                parts = [detail.get("stdout") or "", detail.get("stderr") or ""]
                output = "\n".join(p for p in parts if p) or output
            await self._turn.end_step(
                tool_use_id, output=output, worked=not block.get("is_error")
            )
            for draft_key in [k for k in self._drafts if k[0] == tool_use_id]:
                del self._drafts[draft_key]
            if parent_id is None:
                await self._turn.status("thinking", "Thinking")

    def _ending(self, message: dict[str, Any]) -> Ending:
        self.ref = message.get("session_id") or self.ref
        tokens_in, tokens_cached, tokens_out, resolved_model = _usage_counts(message)
        self._last_model = resolved_model

        def done(outcome: RunOutcome, detail: str | None = None) -> Ending:
            return Ending(
                outcome=outcome,
                detail=detail,
                tokens_in=tokens_in,
                tokens_cached=tokens_cached,
                tokens_out=tokens_out,
            )

        words = str(message.get("result") or "").strip()
        if not message.get("is_error"):
            return done("completed" if self._turn.has_spoken or words else "empty")
        subtype = message.get("subtype")
        if subtype == "error_max_turns":
            return done("turn_limit", str(message.get("num_turns") or ""))
        errors = "; ".join(
            part for e in message.get("errors") or [] if (part := clean_said(str(e)))
        )
        detail = clean_said(words) or errors
        if not detail:
            return done("error", "Claude Code couldn’t finish replying and gave no details.")  # words: draft
        if "/login" in detail or "authentication" in detail.lower():
            return done("error", sign_in_first("Claude Code"))
        if (hit := limit_of(detail, "", "", [])) is not None:
            parsed = moment(hit.until) if hit.until else None
            self._note_limit(parsed.timestamp() if parsed is not None else None)
            return done("error", clean_error(detail))
        return done(
            "error",
            program_failed(
                "Claude Code couldn’t finish replying.",  # words: draft
                detail,
                empty="Claude Code couldn’t finish replying and gave no details.",  # words: draft
            ),
        )

    # What it does

    async def _note_step(
        self,
        id: str,
        name: str,
        given: dict[str, Any],
        *,
        parent_call_id: str | None = None,
    ) -> None:
        if parent_call_id is None:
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
                return
            if name == "TaskCreate":
                self._todo[str(len(self._todo) + 1)] = PlanStep(
                    title=str(given.get("subject") or "")
                )
                await self._turn.plan(list(self._todo.values()))
                return
            if name == "TaskUpdate":
                number = str(given.get("taskId") or "")
                if (step := self._todo.get(number)) and given.get("status"):
                    if given["status"] == "deleted":
                        del self._todo[number]
                    else:
                        step.status = _PLAN_STATUS.get(given["status"], "pending")  # type: ignore[assignment]
                    await self._turn.plan(list(self._todo.values()))
                return
        if name in _HIDDEN:
            return
        if name in _MCP_GATED_PROXY or name in _MCP_PREVIEW or name in _MCP_HELPING or name in _MCP_COMPUTER or name == f"mcp__{SERVER_NAME}__{READ_DOCUMENT_TOOL_NAME}":
            self._proxy_steps.add(id)
            return
        if self._turn.has_step(id) and self._turn.parent_of(id) != parent_call_id:
            return
        step_name, arguments = self._in_our_words(name, given)
        if step_name == "helper":
            helper = _helper_name(given)
            if helper:
                self._helper_names[id] = helper
        else:
            helper = self._helper_names.get(parent_call_id) if parent_call_id else None
        diff = None if self._turn.has_change(id) else await self._preview(name, given)
        await self._turn.step(
            id,
            step_name,
            arguments,
            diff=diff,
            parent_call_id=parent_call_id,
            helper_name=helper,
        )

    def _in_our_words(self, name: str, given: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        def path(key: str = "file_path") -> str:
            return short_path(str(given.get(key) or ""), self._turn.folder)

        match name:
            case "Bash" | "PowerShell":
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
                return "helper", {"task": given.get("description") or "", **given, "provider": "claude"}
        if name == f"mcp__{SERVER_NAME}__{KEY_TOOL_NAME}":
            return KEY_TOOL_NAME, {"name": given.get("name") or "", "why": given.get("why") or ""}
        if name == f"mcp__{SERVER_NAME}__{WEB_SEARCH_TOOL_NAME}":
            return WEB_SEARCH_TOOL_NAME, {"query": given.get("query") or ""}
        if name == f"mcp__{SERVER_NAME}__{WEB_FETCH_TOOL_NAME}":
            return WEB_FETCH_TOOL_NAME, {"url": given.get("url") or ""}
        if name == f"mcp__{SERVER_NAME}__{DESCRIBE_TOOL_NAME}":
            return DESCRIBE_TOOL_NAME, {
                k: given.get(k) for k in ("server", "tool", "query") if given.get(k) is not None
            }
        if name == f"mcp__{SERVER_NAME}__{CALL_TOOL_NAME}":
            return CALL_TOOL_NAME, {
                "server": given.get("server") or "",
                "tool": given.get("tool") or "",
                "arguments": given.get("arguments") if isinstance(given.get("arguments"), dict) else {},
            }
        if name == f"mcp__{SERVER_NAME}__{SUGGEST_RULE_TOOL_NAME}":
            return SUGGEST_RULE_TOOL_NAME, {"target": given.get("target") or "rule"}
        if name == f"mcp__{SERVER_NAME}__{USE_SKILL_TOOL_NAME}":
            return USE_SKILL_TOOL_NAME, {
                k: given.get(k) for k in ("name", "path", "query") if given.get(k) is not None
            }
        if match := re.fullmatch(r"mcp__(.+?)__(.+)", name):
            return "other_tool", {**given, "tool": match[2], "from": match[1]}
        return "other_tool", {**given, "tool": name}

    async def _preview(self, name: str, given: dict[str, Any]) -> str | None:
        """What a change does to its file. It may be done already when this is asked."""
        if name not in ("Edit", "Write"):
            return None
        path = Path(self._turn.folder) / str(given.get("file_path") or "")
        if update_paths.protected(str(path), self._turn.folder):
            return None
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

    async def _check_pre_write(self, name: str, given: dict[str, Any]) -> tuple[Guard, str] | None:
        settings = self._turn.guard_settings()
        saved = self._turn.is_guard_saved()
        file_path = str(given.get("file_path") or "")
        if not file_path:
            return None
        if name == "Write":
            content = str(given.get("content") or "").encode("utf-8")
            hit = await asyncio.to_thread(
                check_pre_write_bytes, self._turn.folder, file_path, content, settings=settings, saved=saved
            )
        elif name == "Edit":
            edits = [(str(given.get("old_string") or ""), str(given.get("new_string") or ""), bool(given.get("replace_all")))]
            hit = await asyncio.to_thread(
                check_pre_write_edit, self._turn.folder, file_path, edits, settings=settings, saved=saved
            )
        elif name == "MultiEdit":
            raw_edits = given.get("edits") if isinstance(given.get("edits"), list) else []
            edits = [
                (str(item.get("old_string") or ""), str(item.get("new_string") or ""), bool(item.get("replace_all")))
                for item in raw_edits
                if isinstance(item, dict)
            ]
            hit = await asyncio.to_thread(
                check_pre_write_edit, self._turn.folder, file_path, edits, settings=settings, saved=saved
            )
        else:
            return None
        if hit is None:
            return None
        guard, message = hit
        return guard, self._turn.scrub_text(message)

    def _remember_command(self, request: dict[str, Any]) -> None:
        # Only the control stream knows the shell's folder. The permission arrives over MCP.
        data = request.get("input")
        if not isinstance(data, dict) or data.get("hook_event_name") != "PreToolUse" or data.get("tool_name") not in _SHELLS:
            return
        step = data.get("tool_use_id") or request.get("tool_use_id")
        if not isinstance(step, str) or not step or request.get("tool_use_id") not in (None, step):
            return
        self._commands.pop(step, None)
        given, folder = data.get("tool_input"), data.get("cwd")
        command = given.get("command") if isinstance(given, dict) else None
        if isinstance(command, str) and isinstance(folder, str) and "\0" not in folder and os.path.isabs(folder):
            self._commands[step] = command, folder

    async def _decide(self, name: str, given: dict[str, Any], id: str) -> dict[str, Any]:
        def no(why: str) -> dict[str, Any]:
            return {"behavior": "deny", "message": why}

        if name == f"mcp__{SERVER_NAME}__{TOOL_NAME}":
            return no("This is not for direct use.")
        # Else a step could stand above the words that announce it, when this Mac is busy.
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._told[id].wait(), _PATIENCE)
        told = self._told[id].is_set()
        if not told and id not in self._parent_owned and id not in self._child_parents:
            self._provisional.add(id)
        parent_id = self._child_parents.get(id)
        helper = self._helper_names.get(parent_id) if parent_id else None
        allowed = {"behavior": "allow", "updatedInput": given}
        if name == f"mcp__{SERVER_NAME}__{KEY_TOOL_NAME}" or name in _MCP_READ_ONLY_PROXY:
            return allowed
        if name in _MCP_COMPUTER:
            return allowed if self._bridge.apps_on() else no("Work in apps is off for this run.")
        if name in _MCP_HELPING:
            tool = name.removeprefix(f"mcp__{SERVER_NAME}__")
            return allowed if tool in self._bridge.collaboration_names() else no("This team tool is unavailable here.")
        if name in _MCP_GATED_PROXY:
            canonical = name.removeprefix(f"mcp__{SERVER_NAME}__")
            self._proxy_steps.add(id)
            if await self._turn.approve_outer_proxy_call(
                canonical, given, parent_call_id=parent_id, helper_name=helper
            ):
                return allowed
            if (await self._turn.session_now()).agent_mode in ("ask", "plan"):
                return no(_LOOK_ONLY)
            return no("The person said no to this step. Ask what they want instead, or go on without it.")
        if name == "AskUserQuestion":
            answers: dict[str, str] = {}
            for asked in given.get("questions") or []:
                current_parent = self._child_parents.get(id)
                current_helper = self._helper_names.get(current_parent) if current_parent else None
                options = [o for o in asked.get("options") or [] if isinstance(o, dict)]
                lines = [f"{o['label']}: {o['description']}" for o in options if o.get("description")]
                words = "\n".join([str(asked.get("question") or ""), *(["", *lines] if lines else [])])
                on_step = (
                    (lambda step_id, qid=id: self._provisional_children[qid].add(step_id))
                    if id in self._provisional
                    else None
                )
                answers[asked.get("question") or ""] = await self._turn.answer_to(
                    id,
                    words,
                    [str(o.get("label") or "") for o in options],
                    parent_call_id=current_parent,
                    helper_name=current_helper,
                    on_step=on_step,
                )
            return {"behavior": "allow", "updatedInput": {**given, "answers": answers}}
        if name == "ExitPlanMode":
            if told and parent_id is None and (plan := str(given.get("plan") or "").strip()):
                await self._turn.new_paragraph()
                await self._turn.say(plan)
            return no("The person reads the plan now and will say how to go on. Stop here.")
        if name in _HIDDEN:
            return allowed
        if (
            self._turn.has_step(id)
            and self._turn.parent_of(id) != parent_id
            and id not in self._provisional
        ):
            return no("The person said no to this step. Ask what they want instead, or go on without it.")
        if any(update_paths.protected(str(given.get(key) or ""), self._turn.folder)
               for key in ("path", "file_path", "notebook_path")):
            await self._note_step(id, name, given, parent_call_id=parent_id)
            await self._turn.refuse_step(id, UPDATE_PRIVATE)
            return no(UPDATE_PRIVATE)
        session = await self._turn.session_now()
        if name in ("Write", "Edit", "MultiEdit") and not session.bypass:
            if session.agent_mode in ("ask", "plan") or session.sandbox_policy == "read_only":
                await self._note_step(id, name, given, parent_call_id=parent_id)
                reason = (
                    "Blocked: this session may only look."
                    if session.agent_mode in ("ask", "plan")
                    else "Blocked: this session may not change files."
                )
                await self._turn.refuse_step(id, reason)
                return no(_LOOK_ONLY if session.agent_mode in ("ask", "plan") else reason)
            if hit := await self._check_pre_write(name, given):
                guard, message = hit
                if not await self._turn.keep_emptied(guard):
                    await self._note_step(id, name, given, parent_call_id=parent_id)
                    await self._turn.refuse_step(id, message)
                    return no(message)
        await self._note_step(id, name, given, parent_call_id=parent_id)
        command = str(given.get("command") or "") if name in _SHELLS else None
        observed = self._commands.pop(id, None)
        folder = observed[1] if observed and command == observed[0] else ""
        if command and name == "PowerShell":
            command = as_powershell(command)
        # Native Auto, and Claude's critical-folder exception in Bypass, expressly ask a person.
        review: Literal["person", "critical", "helper"] = "helper"
        if self._actual_mode == "bypassPermissions":
            review = "critical"
        elif self._actual_mode == "auto":
            review = "person"
        if await self._turn.may(id, command=command, why=str(given.get("description") or ""),
                                folder=folder, review=review):
            return allowed
        if (await self._turn.session_now()).agent_mode in ("ask", "plan"):
            return no(_LOOK_ONLY)
        return no("The person said no to this step. Ask what they want instead, or go on without it.")


def _in_rules(path: str | Path) -> str:
    """Claude Code compares paths as Git Bash writes them, so C:\\Users is /c/Users in a rule."""
    if os.name != "nt":
        return str(path)
    drive, rest = os.path.splitdrive(path)
    return f"/{drive[0].lower()}{rest}".replace("\\", "/") if drive[1:] == ":" else str(path).replace("\\", "/")


def _helper_name(given: dict[str, Any]) -> str | None:
    for key in ("name", "subagent_type", "description"):
        value = given.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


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
    file = re.split(r"/|\\\\", found[1])[-1] if found else ""
    if name in _SHELLS:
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
        # The one with "overage" is the limit of one model, without saying which.
        if isinstance(window, dict) and window.get("utilization") is not None and "overage" not in key
    ]  # fmt: skip


def _non_neg_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _usage_counts(message: dict[str, Any]) -> tuple[int | None, int | None, int | None, str | None]:
    """Extract (tokens_in, tokens_cached, tokens_out, resolved_model) from a Claude Code result."""
    resolved_model: str | None = None
    model_usage = message.get("modelUsage")
    model_items: list[tuple[str, dict[str, Any]]] = []
    if isinstance(model_usage, dict):
        model_items = [
            (str(name), data) for name, data in model_usage.items() if isinstance(data, dict)
        ]
        if model_items:
            def _weight(item: tuple[str, dict[str, Any]]) -> int:
                data = item[1]
                return (
                    _non_neg_int(data.get("inputTokens"))
                    + _non_neg_int(data.get("cacheCreationInputTokens"))
                    + _non_neg_int(data.get("cacheReadInputTokens"))
                    + _non_neg_int(data.get("outputTokens"))
                )

            resolved_model = max(model_items, key=_weight)[0]

    usage = message.get("usage")
    usage_keys = (
        "input_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
        "output_tokens",
    )
    if isinstance(usage, dict) and any(usage.get(k) is not None for k in usage_keys):
        uncached = _non_neg_int(usage.get("input_tokens"))
        cache_create = _non_neg_int(usage.get("cache_creation_input_tokens"))
        cache_read = _non_neg_int(usage.get("cache_read_input_tokens"))
        out = _non_neg_int(usage.get("output_tokens"))
        return (uncached + cache_create + cache_read, cache_read, out, resolved_model)

    model_keys = (
        "inputTokens",
        "cacheCreationInputTokens",
        "cacheReadInputTokens",
        "outputTokens",
    )
    if model_items and any(
        data.get(k) is not None for _, data in model_items for k in model_keys
    ):
        uncached = sum(_non_neg_int(d.get("inputTokens")) for _, d in model_items)
        cache_create = sum(_non_neg_int(d.get("cacheCreationInputTokens")) for _, d in model_items)
        cache_read = sum(_non_neg_int(d.get("cacheReadInputTokens")) for _, d in model_items)
        out = sum(_non_neg_int(d.get("outputTokens")) for _, d in model_items)
        return (uncached + cache_create + cache_read, cache_read, out, resolved_model)

    return (None, None, None, resolved_model)
