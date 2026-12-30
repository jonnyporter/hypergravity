"""Agents that speak the Agent Client Protocol, such as Antigravity."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import __version__, update_paths, words
from ..computer.tools import COMPUTER_TOOLS
from ..efforts import nearest
from ..files.rules import for_agent
from ..models import PlanStep, SessionSummary
from ..outcomes import record_ending
from ..starting import as_agent_runs_it
from ..tools import _make_unified_diff
from ..words import UPDATE_PRIVATE, clean_error, program_failed
from ..work_details import Guard, limit_of
from .bridge import (
    APP_INPUTS,
    CALL_TOOL_NAME,
    DESCRIBE_TOOL_NAME,
    HELPING_INPUTS,
    COLLABORATION_TOOLS,
    KEY_TOOL_NAME,
    SERVER_NAME,
    READ_ONLY_PROXIES,
    PREVIEW_TOOL_NAMES,
    bridge_preview_tool_definitions,
    READ_DOCUMENT_TOOL_NAME,
    SUGGEST_RULE_TOOL_NAME,
    USE_SKILL_TOOL_NAME,
    WEB_FETCH_TOOL_NAME,
    WEB_SEARCH_TOOL_NAME,
    PermissionBridge,
)
from .process import AgentProblem, AgentProcess, RpcError, RpcPeer, SessionGone
from .turn import (
    AgentTurn,
    Ending,
    check_pre_write_bytes,
    check_pre_write_sequence,
    resolve_guard_path,
    short_path,
)

NEEDS_SIGN_IN = -32000
# Fallback interval for mode checks when no settings update event arrives, in seconds.
FOLLOW_EVERY = 5.0
_UNKNOWN_SESSION = -32002
_PLAN_STATUS = {"pending": "pending", "in_progress": "in_progress", "completed": "done"}
_ENDINGS = {"max_tokens": "cut_off", "max_turn_requests": "turn_limit", "cancelled": "stopped"}


def _quota_notice(reply: str) -> bool:
    # Some ACP clients send a limit as a normal paragraph followed by end_turn.
    return bool(re.fullmatch(
        r"\s*⚠\ufe0f?\s*Individual quota reached\.\s*Please upgrade your subscription to increase your limits\."
        r"(?:\s*Resets in [\dhms .]+)?\s*", reply, re.I,
    ))
_OUR_MCP_ALLOWED_KEYS: dict[str, frozenset[str]] = {
    **APP_INPUTS,
    **{spec["name"]: frozenset(spec["inputSchema"]["properties"]) for spec in bridge_preview_tool_definitions()},
    KEY_TOOL_NAME: frozenset({"name", "why"}),
    WEB_SEARCH_TOOL_NAME: frozenset({"query"}),
    WEB_FETCH_TOOL_NAME: frozenset({"url"}),
    DESCRIBE_TOOL_NAME: frozenset({"server", "tool", "query"}),
    CALL_TOOL_NAME: frozenset({"server", "tool", "arguments"}),
    USE_SKILL_TOOL_NAME: frozenset({"name", "path", "query"}),
    READ_DOCUMENT_TOOL_NAME: frozenset({"path", "page_start", "page_end", "sheet", "row_start", "row_end", "ocr"}),
    SUGGEST_RULE_TOOL_NAME: frozenset({"sentence", "target", "draft_content", "reason"}),
    **HELPING_INPUTS,
}
_GATED_PROXY_TOOLS = frozenset({WEB_SEARCH_TOOL_NAME, WEB_FETCH_TOOL_NAME, CALL_TOOL_NAME})
_OUR_MCP_TITLES = {
    tool: re.compile(
        rf"(?:mcp_?_?)?{re.escape(SERVER_NAME)}(?:__|_|/|:|\.| - ){re.escape(tool)}"
        rf"|{re.escape(tool)}\s*\({re.escape(SERVER_NAME)}\)",
    )
    for tool in _OUR_MCP_ALLOWED_KEYS
}
_OUR_MCP_SERVER_REF_RE = re.compile(
    rf"(?:mcp_?_?)?{re.escape(SERVER_NAME)}(?:__|_|/|:|\.| - )([A-Za-z0-9_.-]+)"
)


async def start_acp(
    argv: list[str], name: str, env: dict[str, str], cwd: str, on_request: Any, on_notice: Any
) -> RpcPeer:
    process = await AgentProcess.start(argv, cwd=cwd, env=env)
    peer = RpcPeer(process, name=name, on_request=on_request, on_notice=on_notice)
    try:
        client = {"name": "hypergravity", "title": "Hypergravity", "version": __version__}
        # It reads, writes and runs things by itself, so nothing is offered here.
        abilities = {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}
        peer.about = await peer.ask(
            "initialize",
            {"protocolVersion": 1, "clientCapabilities": abilities, "clientInfo": client},
        )
    except BaseException:
        await peer.close()
        raise
    return peer


class AcpAgent:
    def __init__(
        self,
        argv: list[str],
        name: str,
        sign_in: str,
        env: dict[str, str],
        turn: AgentTurn,
        ref: str | None,
        efforts_of: Callable[[str], list[str] | None] | None = None,
        *, apps: bool = False, fx_version: tuple[int, ...] | None = None,
        provider: str | None = None,
    ) -> None:
        self._fx_version = fx_version
        self._provider = (provider or "").strip()
        self._argv = argv
        self._name = name
        self._sign_in = sign_in
        self._env = env
        self._turn = turn
        self.ref = ref
        self._efforts_of = efforts_of
        self._session_id = ref
        self._bridge = PermissionBridge(
            ask_for_key=lambda name, why: self._turn.ask_for_key(name, why, who=self._name),
            preview_ready=lambda: isinstance(self._turn, AgentTurn) and self._turn.preview_ready(),
            helping=lambda: self._turn.helping_tools() if isinstance(self._turn, AgentTurn) else [],
            proxy_tool=lambda name, args: self._turn.call_proxy_tool(name, args),
            computer=turn if isinstance(turn, AgentTurn) and apps else None,
            scrub=lambda text: self._turn.scrub_text(text),
        )
        self._peer: RpcPeer | None = None
        self._is_open = False
        self._needs_rules = not ref
        self._modes: set[str] = set()
        self._options: dict[str, dict[str, Any]] = {}
        self._has_options = False
        self._default_model: str | None = None
        self._set: dict[str, str] = {}
        self._steps: dict[str, dict[str, Any]] = {}
        # The same as the agent said it, for a later part that only says what is new.
        self._said: dict[str, dict[str, Any]] = {}
        self._reply_prefix = ""
        self._speaks = False
        # Outer wrapper IDs for gated proxy tools; PermissionBridge owns their step and taint.
        self._proxy_steps: set[str] = set()
        # Tracked native subagent conversation IDs: conv_id -> (tool_call_id, label).
        self._subagents: dict[str, tuple[str, str]] = {}
        # Tracked native swarm state: title and roster name -> spawning tool_call_id.
        self._swarm_title: str | None = None
        self._swarm_steps: dict[str, str] = {}

    async def prepare(self) -> None:
        self._peer = await start_acp(self._argv, self._name, self._env, self._turn.folder, None, None)

    async def open(self) -> None:
        if self._peer is None:
            self._peer = await start_acp(
                self._argv, self._name, self._env, self._turn.folder, self._answer, self._notice
            )
        else:
            self._peer.bind(self._answer, self._notice)
        if isinstance(self._turn, AgentTurn):
            self._turn.process = self._peer.process
        if self._takes_http_mcp():
            try:
                await self._bridge.start()
            except BaseException:
                await self.close()
                raise

    async def close(self) -> None:
        await self._bridge.close()
        if self._peer is not None:
            peer, self._peer = self._peer, None
            self._is_open = False
            self._set = {}
            self._options = {}
            self._has_options = False
            self._default_model = None
            self._proxy_steps.clear()
            await peer.close()

    def _takes_http_mcp(self) -> bool:
        assert self._peer is not None
        caps = self._peer.about.get("agentCapabilities")
        mcp = caps.get("mcpCapabilities") if isinstance(caps, dict) else None
        return isinstance(mcp, dict) and bool(mcp.get("http"))

    async def _open_session(self) -> dict[str, Any]:
        assert self._peer is not None
        method = "session/resume" if self._session_id else "session/new"
        extra = {"sessionId": self._session_id} if self._session_id else {}
        if self._bridge.is_running:
            headers = [{"name": name, "value": value} for name, value in self._bridge.headers.items()]
            server = {"type": "http", "name": SERVER_NAME, "url": self._bridge.url, "headers": headers}
            try:
                return await self._peer.ask(
                    method, {"cwd": self._turn.folder, "mcpServers": [server], **extra}
                )
            except RpcError as exc:
                if exc.code == _UNKNOWN_SESSION:
                    raise SessionGone from exc
                if exc.code == NEEDS_SIGN_IN:
                    raise AgentProblem(self._sign_in) from exc
                # Keep working when an agent advertises HTTP MCP but refuses the server config.
                await self._bridge.close()
        return await self._ask(method, {"cwd": self._turn.folder, "mcpServers": [], **extra})

    async def _ask(self, method: str, params: dict[str, Any], *, limit: float | None = 60) -> Any:
        assert self._peer is not None
        try:
            return await self._peer.ask(method, params, limit=limit)
        except RpcError as exc:
            if exc.code == _UNKNOWN_SESSION:
                raise SessionGone from exc
            if exc.code == NEEDS_SIGN_IN:
                raise AgentProblem(self._sign_in) from exc
            cleaned = clean_error(str(exc))
            if limit_of(cleaned, "", "", []) is not None:
                raise AgentProblem(cleaned) from exc
            action = "couldn’t finish replying" if method == "session/prompt" else "couldn’t complete the request"
            raise AgentProblem(
                program_failed(
                    f"{self._name} {action}.",  # words: draft
                    cleaned,
                    empty=f"{self._name} {action} and gave no details.",  # words: draft
                )
            ) from exc

    def _mode(self, session: SessionSummary) -> str:
        if session.agent_mode in ("ask", "plan"):
            return "plan"
        if session.agent_mode != "auto" or (session.sandbox_policy == "read_only" and not session.bypass):
            return "ask" if self._fx_version is not None else "default"
        if session.bypass:
            if self._fx_version is not None:
                if self._fx_version >= (0, 0, 14) and "full-access" in self._modes:
                    return "full-access"
                return "ask"
            for name in ("yolo", "full-access", "always-proceed", "full"):
                if name in self._modes:
                    return name
        if "auto" in self._modes:
            return "auto"
        return "accept-edits" if "accept-edits" in self._modes else "default"

    async def _settle_mode(self, session: SessionSummary) -> None:
        mode = self._mode(session)
        if mode not in self._modes:
            safe = next((name for name in ("ask", "default", "plan") if name in self._modes), None)
            if safe is None:
                if self._fx_version is not None or self._set.get("mode") in {
                    "auto", "full-access", "yolo", "always-proceed", "full", "assisted", "accept-edits",
                }:
                    raise AgentProblem(words.AGENT_NOT_AVAILABLE)
                return
            mode = safe
        if self._set.get("mode") == mode:
            return
        try:
            if "mode" in self._options and mode in option_values(self._options["mode"]):
                reply = await self._ask("session/set_config_option", {
                    "sessionId": self._session_id, "configId": "mode", "value": mode,
                })
                returned = options_map((reply or {}).get("configOptions") or []).get("mode")
                if returned and returned.get("currentValue") != mode:
                    raise AgentProblem(words.AGENT_NOT_AVAILABLE)
            else:
                await self._ask("session/set_mode", {"sessionId": self._session_id, "modeId": mode})
        except asyncio.CancelledError:
            # A mode request may already have reached the agent. Select again on the next prompt.
            self._set.pop("mode", None)
            raise
        except AgentProblem:
            if mode != "auto" or not (self._modes & {"accept-edits", "default", "ask"}):
                raise
            # An account can advertise Auto but refuse it for this model.
            self._modes.discard("auto")
            await self._settle_mode(session)
            return
        self._set["mode"] = mode

    async def _follow_mode(self) -> None:
        """The person can change the mode while it works. That has to count at once: in Auto it no longer asks."""
        getter = getattr(self._turn, "settings_event", None)
        event: asyncio.Event | None = getter() if callable(getter) else None
        while True:
            if event is not None:
                try:
                    await asyncio.wait_for(event.wait(), timeout=FOLLOW_EVERY)
                except TimeoutError:
                    pass
                event.clear()
            else:
                await asyncio.sleep(FOLLOW_EVERY)
            try:
                await self._settle_mode(await self._turn.session_now())
            except (AgentProblem, RpcError, SessionGone, TimeoutError):
                # Never keep working under the old grant when a downgrade failed.
                if self._peer:
                    await self._peer.tell("session/cancel", {"sessionId": self._session_id})
                raise

    async def prompt(self, text: str, images: list[str]) -> Ending:
        if self._peer is None:
            await self.open()
        if not self._is_open:
            opened = await self._open_session()
            if not self._session_id:
                self._session_id = str(opened["sessionId"])
            modes = (opened or {}).get("modes") or {}
            self._modes = {str(m.get("id")) for m in modes.get("availableModes") or []}
            if current := modes.get("currentModeId"):
                self._set["mode"] = str(current)
            raw_options = (opened or {}).get("configOptions")
            self._has_options = isinstance(raw_options, list)
            self._options = options_map(raw_options) if self._has_options else {}
            option = self._options.get("mode") or {}
            self._modes.update(option_values(option))
            if current := option.get("currentValue"):
                self._set["mode"] = str(current)
            if self._fx_version is not None:
                # fx needs an explicit selection even when it reports the right default.
                self._set.pop("mode", None)
            current_model = (self._options.get("model") or {}).get("currentValue")
            self._default_model = str(current_model) if current_model else None
            self._is_open = True
        getter = getattr(self._turn, "settings_event", None)
        if callable(getter) and (settings_ev := getter()) is not None:
            settings_ev.clear()
        await self._settle_choices(await self._turn.session_now())

        self._speaks = False
        self._reply_prefix = ""
        await self._turn.status("thinking", "Thinking")
        if self._needs_rules:
            rules = for_agent(await self._turn.session_now())
            text = f"{rules}\n\n{text}" if text else rules
        content: list[dict[str, Any]] = [{"type": "text", "text": text}] if text else []
        for url in images:
            if match := re.match(r"data:([\w/+.-]+);base64,(.*)", url, re.S):
                content.append({"type": "image", "mimeType": match[1], "data": match[2]})
        # Only mark sent once `session/prompt` is dispatched with no `await` in between.
        if isinstance(self._turn, AgentTurn) and self._turn.timeline:
            self._turn.timeline.mark("prompt")
        self._needs_rules = False
        self.ref = self._session_id
        work = asyncio.create_task(
            self._ask(
                "session/prompt", {"sessionId": self._session_id, "prompt": content}, limit=None
            )
        )
        follows = asyncio.create_task(self._follow_mode())
        try:
            done, _ = await asyncio.wait({work, follows}, return_when=asyncio.FIRST_COMPLETED)
            if follows in done:
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
                await self.close()
                await follows
            answer = await work
        except asyncio.CancelledError:
            self._turn.close_prompt()
            assert self._peer is not None
            await self._peer.tell("session/cancel", {"sessionId": self._session_id})
            # It says that it has stopped, and its last steps, before the next message goes out.
            done, _ = await asyncio.shield(asyncio.wait({work}, timeout=3))
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
            if not done:
                # It still works on that. The next message gets a new one that knows the session.
                await asyncio.shield(self.close())
            raise
        finally:
            follows.cancel()
            await asyncio.gather(follows, return_exceptions=True)
        tokens_in, tokens_cached, tokens_out = _usage_of(answer)
        reason = str((answer or {}).get("stopReason") or "end_turn")
        if reason == "end_turn" and len(self._reply_prefix) < 512 and _quota_notice(self._reply_prefix):
            ending = Ending("error", f"{self._name} reached its usage limit. Check the saved agent results.",
                            tokens_in=tokens_in, tokens_cached=tokens_cached, tokens_out=tokens_out)
        elif reason == "refusal":
            ending = Ending(
                "error",
                f"{self._name} refused this request.",
                tokens_in=tokens_in,
                tokens_cached=tokens_cached,
                tokens_out=tokens_out,
            )
        elif outcome := _ENDINGS.get(reason):
            ending = Ending(
                outcome,  # type: ignore[arg-type]
                tokens_in=tokens_in,
                tokens_cached=tokens_cached,
                tokens_out=tokens_out,
            )
        else:
            ending = Ending(
                "completed" if self._turn.has_spoken else "empty",
                tokens_in=tokens_in,
                tokens_cached=tokens_cached,
                tokens_out=tokens_out,
            )
        await record_ending(
            self._turn,
            ending,
            model_id=self._set.get("model") or self._default_model,
        )
        return ending

    async def _settle_choices(self, session: SessionSummary) -> None:
        await self._settle_mode(session)

        model_values = option_values(self._options.get("model") or {})
        wanted_model = session.model_id
        if wanted_model in ("", "default"):
            target_model = self._default_model if "model" in self._set else None
        else:
            target_model = wanted_model
        if (
            target_model
            and self._set.get("model") != target_model
            and target_model in model_values
        ):
            answer = await self._ask(
                "session/set_config_option",
                {"sessionId": self._session_id, "configId": "model", "value": target_model},
            )
            self._set["model"] = target_model
            self._set.pop("thought_level", None)
            if isinstance(answer, dict) and isinstance(answer.get("configOptions"), list):
                self._options = options_map(answer["configOptions"])
                self._has_options = True
            else:
                # Old thought levels belonged to the previous model.
                self._options.pop("thought_level", None)
                self._has_options = False

        active_model = self._set.get("model") or self._default_model or session.model_id
        thought_values = option_values(self._options.get("thought_level") or {})
        if self._has_options:
            effort = nearest(session.reasoning_effort, list(thought_values))
        else:
            known = self._efforts_of(active_model) if self._efforts_of is not None else None
            effort = session.reasoning_effort if known is None else nearest(session.reasoning_effort, known)
        if (
            effort
            and (not self._has_options or effort in thought_values)
            and self._set.get("thought_level") != effort
        ):
            params = {
                "sessionId": self._session_id,
                "configId": "thought_level",
                "value": effort,
            }
            if self._has_options:
                answer = await self._ask("session/set_config_option", params)
            else:
                assert self._peer is not None
                try:
                    answer = await self._peer.ask("session/set_config_option", params)
                except RpcError as exc:
                    if exc.code == _UNKNOWN_SESSION:
                        raise SessionGone from exc
                    if exc.code == NEEDS_SIGN_IN:
                        raise AgentProblem(self._sign_in) from exc
                    return
            self._set["thought_level"] = effort
            if isinstance(answer, dict) and isinstance(answer.get("configOptions"), list):
                self._options = options_map(answer["configOptions"])
                self._has_options = True

    # What it says and does

    async def _notice(self, method: str, params: dict[str, Any]) -> None:
        if method != "session/update":
            return
        update, turn = params.get("update") or {}, self._turn
        match update.get("sessionUpdate"):
            case "current_mode_update":
                if mode := update.get("currentModeId"):
                    self._set["mode"] = str(mode)
            case "agent_message_chunk":
                if (words := _text(update.get("content"))) and not self._speaks:
                    self._speaks = True
                    await turn.new_paragraph()
                if words and len(self._reply_prefix) < 512:
                    self._reply_prefix += words[:512-len(self._reply_prefix)]
                await turn.say(words)
            case "agent_thought_chunk":
                self._speaks = False
                await turn.think(_text(update.get("content")))
            case "tool_call" | "tool_call_update":
                self._speaks = False
                await self._take_step(update)
            case "plan":
                await turn.plan(
                    [
                        PlanStep(
                            title=str(entry.get("content") or ""),
                            status=_PLAN_STATUS.get(entry.get("status"), "pending"),  # type: ignore[arg-type]
                        )
                        for entry in update.get("entries") or []
                        if entry.get("content")
                    ]
                )

    async def _take_step(self, update: dict[str, Any]) -> str:
        id = str(update.get("toolCallId") or "")
        said = self._said.setdefault(id, {})
        said.update({k: v for k, v in update.items() if v is not None})
        known = self._steps[id] = _unwrapped(said)
        matched, verified_server = self._match_our_mcp_tool(known, allow_bad_app_keys=True)
        if id in self._proxy_steps or (verified_server and matched in _GATED_PROXY_TOOLS | COMPUTER_TOOLS | {READ_DOCUMENT_TOOL_NAME, *PREVIEW_TOOL_NAMES, *COLLABORATION_TOOLS}):
            self._proxy_steps.add(id)
            if known.get("status") in ("completed", "failed"):
                self._proxy_steps.discard(id)
                await self._turn.status("thinking", "Thinking")
            return matched or "other_tool"
        name, arguments, diff = self._in_our_words(known)
        parent_id, helper_name = self._subagent_meta(known, name, arguments)
        await self._turn.step(
            id, name, arguments, diff=diff, parent_call_id=parent_id, helper_name=helper_name
        )
        if known.get("status") in ("completed", "failed"):
            output = _output(known)
            raw_tool = _tool_name(known)
            if name == "helper" and raw_tool == "invoke_subagent":
                self._remember_subagent(id, arguments, output, known.get("rawOutput"))
            elif name == "helper" and raw_tool == "swarm" and arguments.get("swarm_action") == "add":
                self._remember_swarm(id, arguments)
            await self._turn.end_step(
                id, output=output, worked=known["status"] == "completed", diff=diff
            )
            await self._turn.status("thinking", "Thinking")
        return name

    def _subagent_meta(
        self, step: dict[str, Any], name: str, arguments: dict[str, Any]
    ) -> tuple[str | None, str | None]:
        meta = step.get("_meta") if isinstance(step.get("_meta"), dict) else {}
        explicit_parent = next(
            (
                str(v).strip()
                for v in (
                    step.get("parentToolCallId"),
                    step.get("parent_call_id"),
                    meta.get("parentToolCallId"),
                    meta.get("parent_call_id"),
                )
                if isinstance(v, str) and v.strip()
            ),
            None,
        )
        if name != "helper":
            return explicit_parent, None
        raw_tool = _tool_name(step)
        if raw_tool == "send_message":
            recipient = str(arguments.get("recipient") or "").strip()
            if tracked := self._subagents.get(recipient):
                return explicit_parent or tracked[0], tracked[1]
        if raw_tool == "swarm" and arguments.get("swarm_action") in ("kill", "model"):
            target = str(arguments.get("agent") or "").strip()
            if parent := self._swarm_steps.get(target):
                return explicit_parent or parent, target or None
        label = str(arguments.get("role") or arguments.get("agent") or "").strip() or None
        return explicit_parent, label

    def _remember_swarm(self, tool_call_id: str, arguments: dict[str, Any]) -> None:
        base = str(arguments.get("agent") or "").strip()
        if base:
            self._swarm_steps[base] = tool_call_id
        for worker in arguments.get("swarm_workers") or []:
            if isinstance(worker, dict) and (wname := str(worker.get("name") or "").strip()):
                self._swarm_steps[wname] = tool_call_id

    def _effective_provider(self) -> str:
        return self._provider or str(getattr(self._turn.session, "agent_id", "") or "")

    def _remember_subagent(
        self,
        tool_call_id: str,
        arguments: dict[str, Any],
        output: str | None,
        raw_output: Any = None,
    ) -> None:
        conv_id: str | None = None
        if isinstance(raw_output, dict) and isinstance(raw_output.get("conversationId"), str):
            candidate = raw_output["conversationId"].strip()
            if _UUID_RE.fullmatch(candidate):
                conv_id = candidate
        if conv_id is None and output:
            if match := _CONVERSATION_ID_RE.search(output):
                conv_id = match.group(1)
        if not conv_id:
            return
        label = str(arguments.get("agent") or arguments.get("role") or "").strip() or "Subagent"
        self._subagents[conv_id] = (tool_call_id, label)

    def _place_of(self, raw: dict[str, Any], command: str | None) -> str:
        """The folder a command runs in, "" when that is not known or the command is only the title of the step."""
        said = next((str(raw[k]) for k in ("command", "CommandLine", "cmd") if raw.get(k)), None)
        if not command or said != command:
            return ""
        if place := raw.get("cwd") or raw.get("Cwd"):
            return str(Path(self._turn.folder) / str(place))
        # Antigravity starts every command in the folder of the session. A newer one that can name another is not trusted blindly.
        if "CommandLine" in raw and not any(re.search("cwd|dir|folder|path", k, re.I) for k in raw):
            return self._turn.folder
        return ""

    def _in_our_words(self, step: dict[str, Any]) -> tuple[str, dict[str, Any], str | None]:
        given = step.get("rawInput") if isinstance(step.get("rawInput"), dict) else {}
        places = [str(p.get("path") or "") for p in step.get("locations") or []]
        title, kind = str(step.get("title") or ""), step.get("kind")
        changes = [c for c in step.get("content") or [] if c.get("type") == "diff"]
        if changes:
            parts = []
            for change in changes:
                path = short_path(str(change.get("path") or ""), self._turn.folder)
                old, new = change.get("oldText"), str(change.get("newText") or "")
                # Often only the lines that change, without the end of the last one.
                if old and new and not old.endswith("\n") and not new.endswith("\n"):
                    old, new = f"{old}\n", f"{new}\n"
                parts.append(
                    _make_unified_diff(
                        old or "", new,
                        f"a/{path}" if old is not None else "/dev/null", f"b/{path}",
                    )
                )  # fmt: skip
            first = changes[0]
            path = short_path(str(first.get("path") or ""), self._turn.folder)
            name = "edit_file" if first.get("oldText") is not None else "write_file"
            others = [short_path(str(c.get("path") or ""), self._turn.folder) for c in changes[1:]]
            others += [p for p in map(self._short, places) if p != path]
            return name, _with_others(path, others), "\n".join(parts)
        path = self._short(places[0]) if places else ""
        if kind == "execute":
            command = next(
                (str(given[k]) for k in ("command", "CommandLine", "cmd") if given.get(k)), title
            )
            arguments: dict[str, Any] = {"command": command}
            if summary := _step_summary(given):
                arguments["summary"] = summary
            return "run_command", arguments, None
        if kind == "read" and path:
            return "read_file", {"path": path}, None
        if kind in ("edit", "delete", "move"):
            places += [v for k, v in given.items() if isinstance(v, str)
                       and (k.casefold().endswith("path") or k.casefold() in ("source", "destination", "from", "to"))]
            if places:
                return "edit_file", _with_others(self._short(places[0]), [self._short(p) for p in places[1:]]), None
        if kind == "search":
            query = next((str(given[k]) for k in ("query", "Query", "pattern") if given.get(k)), title)
            return "search_files", {"query": query}, None
        if kind == "fetch":
            url = next((str(given[k]) for k in ("url", "Url") if given.get(k)), title)
            return "web_fetch", {"url": url}, None
        if our_tool := self._our_mcp_tool(step):
            if our_tool == KEY_TOOL_NAME:
                return (
                    KEY_TOOL_NAME,
                    {"name": str(given.get("name") or ""), "why": str(given.get("why") or "")},
                    None,
                )
            if our_tool == WEB_SEARCH_TOOL_NAME:
                return WEB_SEARCH_TOOL_NAME, {"query": str(given.get("query") or "")}, None
            if our_tool == WEB_FETCH_TOOL_NAME:
                return WEB_FETCH_TOOL_NAME, {"url": str(given.get("url") or "")}, None
            if our_tool == DESCRIBE_TOOL_NAME:
                return (
                    DESCRIBE_TOOL_NAME,
                    {k: given.get(k) for k in ("server", "tool", "query") if given.get(k) is not None},
                    None,
                )
            if our_tool == CALL_TOOL_NAME:
                return (
                    CALL_TOOL_NAME,
                    {
                        "server": str(given.get("server") or ""),
                        "tool": str(given.get("tool") or ""),
                        "arguments": given.get("arguments") if isinstance(given.get("arguments"), dict) else {},
                    },
                    None,
                )
            if our_tool == SUGGEST_RULE_TOOL_NAME:
                return SUGGEST_RULE_TOOL_NAME, {"target": given.get("target") or "rule"}, None
            if our_tool == USE_SKILL_TOOL_NAME:
                return (
                    USE_SKILL_TOOL_NAME,
                    {k: given.get(k) for k in ("name", "path", "query") if given.get(k) is not None},
                    None,
                )
        raw_tool = _tool_name(step)
        provider = self._effective_provider()
        if raw_tool == "invoke_subagent":
            role = str(given.get("Role") or given.get("TypeName") or "").strip()
            model = str(given.get("Model") or "").strip()
            prompt = str(given.get("Prompt") or "").strip()
            if role and model and model.lower() != "inherit":
                agent = f"{role} ({model})"
            else:
                agent = role or (model if model and model.lower() != "inherit" else "Subagent")
            arguments = {"agent": agent, "task": prompt}
            if provider:
                arguments["provider"] = provider
            if role:
                arguments["role"] = role
            if model and model.lower() != "inherit":
                arguments["model"] = model
            return "helper", arguments, None
        if raw_tool == "send_message":
            recipient = str(given.get("Recipient") or "").strip()
            message = str(given.get("Message") or "").strip()
            tracked = self._subagents.get(recipient)
            agent = tracked[1] if tracked else (recipient or "Subagent")
            arguments = {"agent": agent, "task": message}
            if provider:
                arguments["provider"] = provider
            if recipient:
                arguments["recipient"] = recipient
            return "helper", arguments, None
        if raw_tool == "swarm":
            action = str(given.get("Action") or given.get("action") or "").strip().lower()
            if action == "title":
                swarm_title = str(given.get("title") or given.get("Title") or "").strip()
                if swarm_title:
                    self._swarm_title = swarm_title
                return "other_tool", {**given, "tool": f"swarm title: {swarm_title}" if swarm_title else "swarm title"}, None
            if action == "models":
                return "other_tool", {**given, "tool": "list swarm models"}, None
            base = str(given.get("name") or given.get("Name") or "").strip() or "worker"
            brief = str(given.get("brief") or given.get("Brief") or "").strip()
            model = str(given.get("model") or given.get("Model") or "").strip()
            workspace = str(given.get("workspace") or given.get("Workspace") or "").strip()
            arguments = {"kind": "swarm", "swarm_action": action or "status", "agent": base}
            if provider:
                arguments["provider"] = provider
            if self._swarm_title:
                arguments["swarm_title"] = self._swarm_title
            if model:
                arguments["model"] = model
            if workspace:
                arguments["workspace"] = workspace
            if action == "add":
                raw_tasks = given.get("tasks") or given.get("Tasks")
                raw_n = given.get("n") if given.get("n") is not None else given.get("N")
                workers: list[dict[str, str]] = []
                if isinstance(raw_tasks, list) and raw_tasks:
                    workers = [{"name": f"{base}-{i + 1}", "task": str(item).strip()} for i, item in enumerate(raw_tasks)]
                elif isinstance(raw_n, int) and not isinstance(raw_n, bool) and raw_n > 1:
                    workers = [{"name": f"{base}-{i + 1}", "task": brief} for i in range(raw_n)]
                else:
                    workers = [{"name": base, "task": brief}]
                arguments["role"] = base
                arguments["task"] = brief
                arguments["swarm_workers"] = workers
                arguments["worker_count"] = len(workers)
                if sid := str(step.get("toolCallId") or ""):
                    self._swarm_steps[base] = sid
                    for worker in workers:
                        self._swarm_steps[worker["name"]] = sid
                return "helper", arguments, None
            if action == "kill":
                arguments["task"] = f"Stop {base}"
                return "helper", arguments, None
            if action == "model":
                arguments["task"] = f"Switch {base} to {model}" if model else f"Switch model for {base}"
                return "helper", arguments, None
            arguments["agent"] = self._swarm_title or "Swarm"
            arguments["task"] = "Check swarm status"
            return "helper", arguments, None
        if raw_tool == "manage_subagents":
            action = str(given.get("Action") or "").strip()
            label = f"manage subagents ({action})" if action else "manage subagents"
            return "other_tool", {**given, "tool": label}, None
        if raw_tool == "define_subagent":
            defined = str(given.get("Name") or "").strip()
            label = f"define subagent {defined}" if defined else "define subagent"
            return "other_tool", {**given, "tool": label}, None
        return "other_tool", {**given, "tool": title or kind or "a tool"}, None

    def _our_mcp_tool(self, step: dict[str, Any]) -> str | None:
        return self._match_our_mcp_tool(step)[0]

    def _match_our_mcp_tool(
        self, step: dict[str, Any], *, allow_bad_app_keys: bool = False
    ) -> tuple[str | None, bool]:
        if not self._bridge.is_running or step.get("kind") not in (None, "other"):
            return None, False
        if step.get("locations") or any(
            isinstance(c, dict) and c.get("type") == "diff" for c in step.get("content") or []
        ):
            return None, False
        given = step.get("rawInput")
        if given is not None and not isinstance(given, dict):
            return None, False
        meta = step.get("_meta") if isinstance(step.get("_meta"), dict) else {}
        mcp_meta = meta.get("mcp") if isinstance(meta.get("mcp"), dict) else {}
        servers: set[str] = set()
        for raw_server in (mcp_meta.get("server"), meta.get("serverName"), meta.get("server")):
            if raw_server is None:
                continue
            if not isinstance(raw_server, str) or raw_server.strip() != SERVER_NAME:
                return None, False
            servers.add(SERVER_NAME)
        verified_server = bool(servers)

        explicit: set[str] = set()
        for raw_tool in (mcp_meta.get("tool"), meta.get("toolName"), meta.get("tool")):
            if raw_tool is None:
                continue
            if not isinstance(raw_tool, str) or not raw_tool.strip():
                return None, False
            stripped = raw_tool.strip()
            prefixed = next(
                (tool for tool, pattern in _OUR_MCP_TITLES.items() if pattern.fullmatch(stripped)),
                None,
            )
            explicit.add(prefixed if prefixed is not None else stripped)
        if len(explicit) > 1:
            return None, False

        raw_title = step.get("title")
        if raw_title is not None and not isinstance(raw_title, str):
            return None, False
        title = raw_title.strip() if isinstance(raw_title, str) else ""
        title_tool = next(
            (tool for tool, pattern in _OUR_MCP_TITLES.items() if pattern.fullmatch(title)),
            None,
        )
        title_refs = set(_OUR_MCP_SERVER_REF_RE.findall(title)) if title else set()

        matched: str | None = None
        if len(explicit) == 1:
            chosen = next(iter(explicit))
            if chosen not in _OUR_MCP_ALLOWED_KEYS:
                return None, False
            if title:
                if title_refs and title_refs != {chosen}:
                    return None, False
                if title_tool is not None and title_tool != chosen:
                    return None, False
                if title_tool is None and not title_refs and title != chosen:
                    return None, False
            matched = chosen
        elif title_tool is not None and (not title_refs or title_refs == {title_tool}):
            matched = title_tool
        elif verified_server and title in _OUR_MCP_ALLOWED_KEYS and not title_refs:
            matched = title
        if matched is None:
            return None, False
        if given is not None and not (set(given) <= _OUR_MCP_ALLOWED_KEYS[matched]):
            # Verified call_mcp_tool calls to our own app tools are validated by PermissionBridge
            # (-32602 with allowed keys) instead of falling through to a misleading permission denial.
            if (
                allow_bad_app_keys
                and verified_server
                and matched in COMPUTER_TOOLS
                and step.get("name") == "call_mcp_tool"
            ):
                return matched, verified_server
            return None, False
        return matched, verified_server

    def _short(self, path: str) -> str:
        return short_path(path, self._turn.folder)

    async def _check_pre_write(self, step: dict[str, Any]) -> tuple[Guard, str] | None:
        settings = self._turn.guard_settings()
        saved = self._turn.is_guard_saved()
        changes = [
            item for item in step.get("content") or [] if isinstance(item, dict) and item.get("type") == "diff"
        ]
        grouped: dict[str, tuple[str, list[tuple[Any, ...]]]] = {}
        for change in changes:
            raw_path = str(change.get("path") or "")
            resolved = resolve_guard_path(self._turn.folder, raw_path)
            if resolved is None:
                continue
            _, rel = resolved
            old_text = change.get("oldText")
            new_text = str(change.get("newText") or "")
            op: tuple[Any, ...] = (
                ("bytes", new_text.encode("utf-8"))
                if old_text is None
                else ("edit", str(old_text), new_text, False)
            )
            grouped.setdefault(rel, (raw_path, []))[1].append(op)
        for raw_path, ops in grouped.values():
            hit = await asyncio.to_thread(
                check_pre_write_sequence,
                self._turn.folder,
                raw_path,
                ops,
                settings=settings,
                saved=saved,
            )
            if hit is not None:
                guard, message = hit
                return guard, self._turn.scrub_text(message)
        if not changes and step.get("kind") == "delete":
            for place in step.get("locations") or []:
                if not isinstance(place, dict) or not place.get("path"):
                    continue
                hit = await asyncio.to_thread(
                    check_pre_write_bytes,
                    self._turn.folder,
                    str(place["path"]),
                    b"",
                    settings=settings,
                    saved=saved,
                )
                if hit is not None:
                    guard, message = hit
                    return guard, self._turn.scrub_text(message)
        return None

    async def _answer(self, method: str, params: dict[str, Any]) -> Any:
        if method != "session/request_permission":
            raise RpcError(-32601, "Not supported")
        def choose(allowed: bool) -> dict[str, Any]:
            # Only ever for this one step. What holds for longer is kept by Hypergravity.
            kinds = ("allow_once",) if allowed else ("reject_once", "reject_always")
            for option in params.get("options") or []:
                if option.get("kind") in kinds:
                    return {"outcome": {"outcome": "selected", "optionId": option["optionId"]}}
            return {"outcome": {"outcome": "cancelled"}}

        step = params.get("toolCall") or {}
        id = str(step.get("toolCallId") or "")
        name = await self._take_step(step)
        matched, verified_server = self._match_our_mcp_tool(self._steps[id], allow_bad_app_keys=True)
        review = _auto_review(params.get("_meta")) or _auto_review(self._steps[id].get("_meta"))
        native = self._set.get("mode") == "auto" and review.get("trigger") != "default_fallback"
        reason = str(review.get("reason") or review.get("rationale") or params.get("reason") or "")
        if matched in COMPUTER_TOOLS:
            allowed = verified_server and self._bridge.apps_on()
        elif matched in PREVIEW_TOOL_NAMES:
            allowed = verified_server and self._bridge.preview_on()
        elif matched in COLLABORATION_TOOLS:
            allowed = verified_server and matched in self._bridge.collaboration_names()
        elif (
            (matched in READ_ONLY_PROXIES and verified_server)
            or matched == KEY_TOOL_NAME
        ):
            allowed = True
        elif verified_server and matched in _GATED_PROXY_TOOLS:
            given = self._in_our_words(self._steps[id])[1]
            try:
                allowed = await self._turn.approve_outer_proxy_call(
                    matched, given, native_reason=reason if native else None,
                )
            except asyncio.CancelledError:
                if (task := asyncio.current_task()) is not None and task.cancelling():
                    raise
                return {"outcome": {"outcome": "cancelled"}}
        else:
            step_data = self._steps[id]
            has_diff = any(
                isinstance(c, dict) and c.get("type") == "diff"
                for c in step_data.get("content") or []
            )
            is_change = (
                name in ("edit_file", "write_file")
                or step_data.get("kind") in ("edit", "delete", "move")
                or has_diff
            )
            session = await self._turn.session_now()
            if not is_change and self._turn.is_given(name, _paths_of(step_data)):
                return choose(True)
            if session.agent_mode in ("ask", "plan") or (
                is_change and session.sandbox_policy == "read_only" and not session.bypass
            ):
                reason = (
                    "Blocked: this session may only look."
                    if session.agent_mode in ("ask", "plan")
                    else "Blocked: this session may not change files."
                )
                await self._turn.refuse_step(id, reason)
                return choose(False)
            raw = step_data.get("rawInput")
            if not isinstance(raw, dict):
                raw = {}
            paths = _paths_of(step_data)
            given = self._in_our_words(step_data)[1]
            command = str(given.get("command") or "") if name == "run_command" else None
            place = self._place_of(raw, command)
            if (any(update_paths.protected(path, self._turn.folder, parents=is_change) for path in paths)
                    or (command and update_paths.mentions(command, place or self._turn.folder))):
                await self._turn.refuse_step(id, UPDATE_PRIVATE)
                return choose(False)
            if (hit := await self._check_pre_write(step_data)) and not await self._turn.keep_emptied(hit[0]):
                await self._turn.refuse_step(id, hit[1])
                return choose(False)
            outside = is_change and session.sandbox_policy != "unrestricted" and any(
                resolve_guard_path(self._turn.folder, p) is None for p in paths
            )
            try:
                allowed = await self._turn.may(
                    id, command=command and as_agent_runs_it(command), why=reason, folder=place, always_ask=outside,
                    review="person" if native else "helper",
                )
            except asyncio.CancelledError:
                if (task := asyncio.current_task()) is not None and task.cancelling():
                    raise
                return {"outcome": {"outcome": "cancelled"}}
        return choose(allowed)


def _paths_of(step: dict[str, Any]) -> list[str]:
    """Every place that a step names, in whichever part of it."""
    paths = [str(item["path"]) for group in ("locations", "content") for item in step.get(group) or []
             if isinstance(item, dict) and item.get("path")]
    raw = step.get("rawInput")
    return paths + [v for k, v in (raw.items() if isinstance(raw, dict) else ()) if isinstance(v, str)
                    and (k.casefold().endswith("path") or k.casefold() in ("source", "destination", "from", "to"))]


def _tool_name(step: dict[str, Any]) -> str:
    for key in ("name", "title"):
        value = step.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _step_summary(given: dict[str, Any]) -> str | None:
    for key in ("toolSummary", "description", "summary"):
        raw = given.get(key)
        if not isinstance(raw, str):
            continue
        cleaned = " ".join(raw.split())
        if cleaned:
            return cleaned[:77].rstrip() + "…" if len(cleaned) > 80 else cleaned
    return None


_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_CONVERSATION_ID_RE = re.compile(rf'"conversationId"\s*:\s*"({_UUID_RE.pattern})"')


def _auto_review(meta: Any) -> dict[str, Any]:
    agent = meta.get("antigravity") if isinstance(meta, dict) else None
    review = agent.get("autoReview") if isinstance(agent, dict) else None
    if not isinstance(review, dict):
        return {}
    # Antigravity says {"type": "default_fallback"}, an older one said only the word.
    trigger = review.get("trigger")
    return {**review, "trigger": trigger.get("type") if isinstance(trigger, dict) else trigger}


def _unwrapped(step: dict[str, Any]) -> dict[str, Any]:
    """Antigravity calls every tool of a server through one of its own, which arrives as if it were a command."""
    given = step.get("rawInput")
    if step.get("name") != "call_mcp_tool" or not isinstance(given, dict):
        return step
    server, tool, arguments = given.get("ServerName"), given.get("ToolName"), given.get("Arguments")
    if not isinstance(server, str) or not isinstance(tool, str) or not server.strip() or not tool.strip():
        return step
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return step
    meta = step.get("_meta") if isinstance(step.get("_meta"), dict) else {}
    is_ours = server.strip() == SERVER_NAME
    return {
        **step, "kind": "other", "rawInput": arguments,
        "title": tool.strip() if is_ours else f"{tool.strip()} on {server.strip()}",
        "_meta": {**meta, "mcp": {"server": server.strip(), "tool": tool.strip()}},
    }


def _with_others(path: str, others: list[str]) -> dict[str, Any]:
    """One step can change several files. All of them count when it is about what it may do."""
    rest = list(dict.fromkeys(p for p in others if p != path))
    return {"path": path, "others": rest} if rest else {"path": path}


def options_map(config_options: list[Any]) -> dict[str, dict[str, Any]]:
    """Indexes ACP configOptions by their id."""
    return {
        str(option["id"]): option
        for option in config_options
        if isinstance(option, dict) and "id" in option
    }


def option_values(option: dict[str, Any]) -> dict[str, str]:
    """The values of a choice with their names. They can come in groups."""
    return {
        str(value["value"]): str(value.get("name") or value["value"])
        for value in _option_entries(option)
    }


def option_descriptions(option: dict[str, Any]) -> dict[str, Any]:
    """What is said about each value of a choice, where something is said."""
    return {str(value["value"]): value.get("description") for value in _option_entries(option)}


def _option_entries(option: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        value
        for entry in option.get("options") or []
        for value in entry.get("options") or [entry]
        if "value" in value
    ]


def _text(content: Any) -> str:
    return str(content.get("text") or "") if isinstance(content, dict) else ""


def _output(step: dict[str, Any]) -> str | None:
    parts = [
        _text(entry.get("content"))
        for entry in step.get("content") or []
        if entry.get("type") == "content"
    ]
    if text := "\n".join(p for p in parts if p):
        # What Antigravity puts around the output of a command that went well.
        return re.sub(r"^Command exited with code 0\.\s+Command output:\n", "", text)
    raw = step.get("rawOutput")
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        return next((str(raw[k]) for k in ("output", "stdout", "text", "result") if raw.get(k)), None)
    return None


def _non_neg_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _first_present(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if mapping.get(key) is not None:
            return mapping[key]
    return None


def _usage_of(answer: Any) -> tuple[int | None, int | None, int | None]:
    """Extract (tokens_in, tokens_cached, tokens_out) from an ACP session/prompt response."""
    usage = answer.get("usage") if isinstance(answer, dict) else None
    if not isinstance(usage, dict):
        return (None, None, None)
    raw_in = _first_present(usage, "inputTokens", "input_tokens")
    raw_out = _first_present(usage, "outputTokens", "output_tokens")
    raw_cached_read = _first_present(usage, "cachedReadTokens", "cached_read_tokens")
    raw_cached_write = _first_present(
        usage, "cachedWriteTokens", "cached_write_tokens", "cacheCreationTokens", "cache_creation_tokens"
    )
    raw_cached_in = _first_present(usage, "cachedInputTokens", "cached_input_tokens")
    if all(v is None for v in (raw_in, raw_out, raw_cached_read, raw_cached_write, raw_cached_in)):
        return (None, None, None)
    inp = _non_neg_int(raw_in)
    out = _non_neg_int(raw_out)
    thought = _non_neg_int(
        _first_present(usage, "thoughtTokens", "thought_tokens", "reasoningTokens", "reasoning_tokens")
    )
    if raw_cached_read is not None or raw_cached_write is not None:
        cached_read = _non_neg_int(raw_cached_read)
        cached_write = _non_neg_int(raw_cached_write)
        raw_total = _first_present(usage, "totalTokens", "total_tokens")
        if raw_total is not None:
            total = _non_neg_int(raw_total)
            if total == inp + out + thought:
                return (max(inp, cached_read), cached_read, out)
            if total == inp + cached_write + out + thought:
                return (max(inp, cached_read) + cached_write, cached_read, out)
            if total == inp + cached_read + cached_write + out + thought:
                return (inp + cached_read + cached_write, cached_read, out)
            if thought:
                if total == inp + out:
                    return (max(inp, cached_read), cached_read, out)
                if total == inp + cached_write + out:
                    return (max(inp, cached_read) + cached_write, cached_read, out)
                if total == inp + cached_read + cached_write + out:
                    return (inp + cached_read + cached_write, cached_read, out)
            return (max(inp, cached_read) + cached_write, cached_read, out)
        return (inp + cached_read + cached_write, cached_read, out)
    if raw_cached_in is not None:
        cached_in = _non_neg_int(raw_cached_in)
        return (max(inp, cached_in), cached_in, out)
    return (inp, 0, out)
