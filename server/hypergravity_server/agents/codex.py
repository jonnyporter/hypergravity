"""Codex, spoken to through its app server."""

from __future__ import annotations

import asyncio
import json
import re
import shlex
import uuid
from collections.abc import Callable
from typing import Any

from .. import __version__, update_paths
from ..computer.tools import COMPUTER_TOOLS
from ..efforts import nearest
from ..files.rules import for_agent
from ..models import PlanStep, SessionSummary, ToolCallItem
from ..outcomes import record_ending
from ..starting import of_powershell
from ..tools import _make_unified_diff
from ..words import UPDATE_PRIVATE, clean_error, program_failed, sign_in_first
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
    USE_SKILL_TOOL_NAME,
    WEB_FETCH_TOOL_NAME,
    WEB_SEARCH_TOOL_NAME,
    PermissionBridge,
)
from .process import AgentProblem, AgentProcess, RpcError, RpcPeer, SessionGone
from .turn import (
    AgentTurn,
    Ending,
    check_pre_write_sequence,
    extract_added_diff_text,
    resolve_guard_path,
    short_path,
)

# A person may need an hour to find a key and paste it into the card.
_KEY_TIMEOUT_SECONDS = 3600

_PLAN_STATUS = {"pending": "pending", "inProgress": "in_progress", "completed": "done"}
_GATED_PROXY_TOOLS = frozenset({WEB_SEARCH_TOOL_NAME, WEB_FETCH_TOOL_NAME, CALL_TOOL_NAME})
_CODEX_AUTO_MCP_TOOLS = frozenset({KEY_TOOL_NAME, *READ_ONLY_PROXIES, *PREVIEW_TOOL_NAMES, *COLLABORATION_TOOLS})
_ELICIT_MESSAGE_RE = re.compile(rf"Allow\s+{re.escape(SERVER_NAME)}/([A-Za-z0-9_.-]+)\??")
_ELICIT_REF_RE = re.compile(rf"{re.escape(SERVER_NAME)}/([A-Za-z0-9_.-]+)")
_LOOK_ONLY = {
    "ask": "The person wants answers only. Look at files, but change nothing and run nothing that "
    "changes something.",
    "plan": "The person wants a plan only. Look at what you need, then write the plan. Change "
    "nothing and run nothing that changes something.",
}


# Codex brings its own way of working in apps and approves it by itself. Two ways side by side would mean that what
# the person chose for an app, and the list of apps that stay closed, hold for one of them only. This changes nothing
# in the person's settings of Codex, and a Codex that doesn't have them ignores it.
_WITHOUT_ITS_OWN_HANDS = (
    "-c", 'plugins={"unified-computer-use@openai-bundled"={enabled=false},"computer-use@openai-bundled"={enabled=false}}',
)


async def start_codex(
    program: str, env: dict[str, str], cwd: str, on_request: Any, on_notice: Any, *, live: bool = False
) -> RpcPeer:
    process = await AgentProcess.start([program, "app-server", *_WITHOUT_ITS_OWN_HANDS], cwd=cwd, env=env)
    peer = RpcPeer(process, name="Codex", on_request=on_request, on_notice=on_notice, stamp={})
    try:
        client = {"name": "hypergravity", "title": "Hypergravity", "version": __version__}
        hello: dict[str, Any] = {"clientInfo": client}
        if live:
            hello["capabilities"] = {"experimentalApi": True}
        try:
            await peer.ask("initialize", hello)
        except RpcError as exc:
            if not live or not any(field in str(exc) for field in ("experimentalApi", "capabilities")):
                raise
            await peer.ask("initialize", {"clientInfo": client})
        await peer.tell("initialized")
    except BaseException:
        await peer.close()
        raise
    return peer


class Codex:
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
        self._turn = turn
        self.ref = ref
        self._note_usage = note_usage or (lambda _: None)
        self._note_limit = note_limit or (lambda _: None)
        self._efforts_of = efforts_of
        self._bridge = PermissionBridge(
            ask_for_key=lambda name, why: self._turn.ask_for_key(name, why),
            preview_ready=lambda: isinstance(self._turn, AgentTurn) and self._turn.preview_ready(),
            helping=lambda: self._turn.helping_tools() if isinstance(self._turn, AgentTurn) else [],
            proxy_tool=lambda name, args: self._turn.call_proxy_tool(name, args),
            computer=turn if isinstance(turn, AgentTurn) else None,
            scrub=lambda text: self._turn.scrub_text(text),
        )
        self._peer: RpcPeer | None = None
        self._is_open = False
        self._started_limits: tuple[str | dict[str, Any], str, str] | None = None
        self._turn_id: str | None = None
        self._ended: dict[str, dict[str, Any]] = {}
        self._done: asyncio.Future[Ending] | None = None
        self._streamed: set[str] = set()
        self._files: dict[str, list[str]] = {}
        self._raw_changes: dict[str, list[dict[str, Any]]] = {}
        # Maps spawned child thread IDs to the collabAgentToolCall that started them.
        self._child_parents: dict[str, str] = {}
        self._helper_names: dict[str, str] = {}
        self._turn_usage: dict[str, list[int]] = {}
        self._turn_totals: dict[str, tuple[int, int, int]] = {}
        self._last_total: tuple[int, int, int] | None = None
        self._turn_start_total: tuple[int, int, int] | None = None
        self._started_resumed = bool(ref)
        self._thread_model: str | None = None
        # Outer wrapper IDs for gated proxy tools; PermissionBridge owns their step and taint.
        self._proxy_steps: set[str] = set()
        self._proxy_items: dict[str, tuple[str, dict[str, Any]]] = {}

    @property
    def _live(self) -> bool:
        return isinstance(self._turn, AgentTurn) and self._turn.live

    async def prepare(self) -> None:
        self._peer = await start_codex(self._program, self._env, self._turn.folder, None, None, live=self._live)

    async def open(self) -> None:
        await self._bridge.start()
        try:
            if self._peer is None:
                self._peer = await start_codex(
                    self._program, self._env, self._turn.folder, self._answer, self._notice, live=self._live
                )
            else:
                self._peer.bind(self._answer, self._notice)
            if isinstance(self._turn, AgentTurn):
                self._turn.process = self._peer.process
                if self._live and not self.ref:
                    await self._begin_thread(await self._turn.session_now())
        except BaseException:
            await self._bridge.close()
            raise

    async def close(self) -> None:
        await self._bridge.close()
        if self._peer is not None:
            peer, self._peer = self._peer, None
            self._is_open = False
            self._started_limits = None
            self._streamed.clear()
            self._files.clear()
            self._raw_changes.clear()
            self._child_parents.clear()
            self._helper_names.clear()
            self._proxy_steps.clear()
            self._proxy_items.clear()
            self._last_total = None
            await peer.close()

    def _limits(self, session: SessionSummary) -> tuple[str | dict[str, Any], str, str]:
        """Approval policy, sandbox and reviewer for both thread and turn."""
        mode, policy = session.agent_mode, session.sandbox_policy
        if mode in ("ask", "plan"):
            return "never", "readOnly", "user"
        if session.bypass:
            # T3 Code, CodexAdapter.ts, codexRuntimeModeTurnDefaults (MIT, copyright 2026 T3 Tools Inc.).
            # "never" would also suppress app tool requests.
            return {"granular": {
                "mcp_elicitations": True,
                "request_permissions": False,
                "rules": False,
                "sandbox_approval": False,
                "skill_approval": False,
            }}, "dangerFullAccess", "user"
        if mode == "auto":
            return "on-request", "readOnly" if policy == "read_only" else "workspaceWrite", "auto_review"
        if policy == "read_only":
            tainted = self._turn._runner.tainted_by(session.id)
            return "untrusted" if tainted else "on-request", "readOnly", "user"
        return "untrusted", "workspaceWrite", "user"

    def _effort(self, session: SessionSummary) -> str | None:
        known = self._efforts_of(session.model_id) if self._efforts_of is not None else None
        if known is None:
            return session.reasoning_effort
        return nearest(session.reasoning_effort, known)

    async def _begin_thread(self, session: SessionSummary) -> None:
        limits = self._limits(session)
        asks, sandbox, reviewer = limits
        kinds = {"readOnly": "read-only", "workspaceWrite": "workspace-write"}
        await self._open_thread({
            "cwd": self._turn.folder,
            "model": session.model_id if session.model_id not in ("", "default") else None,
            "approvalPolicy": asks,
            "approvalsReviewer": reviewer,
            "sandbox": kinds.get(sandbox, "danger-full-access"),
            "developerInstructions": for_agent(session),
        })
        self._is_open = True
        self._started_limits = limits

    async def prompt(self, text: str, images: list[str]) -> Ending:
        session = await self._turn.session_now()
        limits = self._limits(session)
        asks, sandbox, reviewer = limits
        if self._is_open and self._started_limits != limits:
            await self.close()
        if self._peer is None:
            await self.open()
        peer = self._peer
        assert peer is not None
        model = session.model_id if session.model_id not in ("", "default") else None
        if not self._is_open:
            await self._begin_thread(session)

        policy: dict[str, Any] = {"type": sandbox}
        if sandbox == "workspaceWrite":
            policy["writableRoots"] = [self._turn.folder]
        words = text
        if note := _LOOK_ONLY.get(session.agent_mode):
            words = f"{text}\n\n({note})"
        given: list[dict[str, Any]] = [{"type": "text", "text": words}]
        given += [{"type": "image", "url": url} for url in images]
        self._done = asyncio.get_running_loop().create_future()
        self._turn_id = None
        self._ended.clear()
        self._turn_usage.clear()
        self._turn_totals.clear()
        self._turn_start_total = self._last_total
        await self._turn.status("thinking", "Thinking")
        try:
            turn_params: dict[str, Any] = {
                "threadId": self.ref,
                "input": given,
                "cwd": self._turn.folder,
                "model": model,
                "approvalPolicy": asks,
                "approvalsReviewer": reviewer,
                "sandboxPolicy": policy,
                "summary": "detailed",
            }
            runner = self._turn._runner
            # Omitting the tier inherits a saved thread choice, including on resumed threads.
            turn_params["serviceTierForTurn"] = "default"
            if (session.fast and not runner.night_tracks(session.id)
                    and not await runner.is_rule_session(session.id)
                    and runner.agents.fast_description(session.agent_id, session.model_id)):
                turn_params["serviceTierForTurn"] = "priority"
            if effort := self._effort(session):
                turn_params["effort"] = effort
            if isinstance(self._turn, AgentTurn) and self._turn.timeline:
                self._turn.timeline.mark("prompt")
            started = await self._ask("turn/start", turn_params)
            self._turn_id = str(started["turn"]["id"])
            self._fold_pending_usage(self._turn_id)
            if early := self._ended.get(self._turn_id):
                self._complete(early)
            ending = await peer.until(self._done)
        except asyncio.CancelledError:
            self._turn.close_prompt()
            await asyncio.shield(self._interrupt())
            raise
        ending.fast = turn_params["serviceTierForTurn"] == "priority"
        await record_ending(self._turn, ending, model_id=self._thread_model)
        return ending

    def _mcp_configs(self) -> list[dict[str, Any]]:
        if not self._bridge.is_running:
            return []
        where = {"url": self._bridge.url, "http_headers": self._bridge.headers}
        return [
            {
                "mcp_servers": {
                    SERVER_NAME: {
                        **where,
                        "tool_timeout_sec": _KEY_TIMEOUT_SECONDS,
                        "tools": {
                            name: {"approval_mode": "approve"}
                            for name in (KEY_TOOL_NAME, *READ_ONLY_PROXIES,
                                         *(PREVIEW_TOOL_NAMES if self._bridge.preview_on() else ()),
                                         *self._bridge.collaboration_names(),
                                         *sorted(COMPUTER_TOOLS if self._bridge.apps_on() else ()))
                        },
                    }
                }
            },
            {"mcp_servers": {SERVER_NAME: where}},
        ]

    async def _open_thread(self, opening: dict[str, Any]) -> None:
        assert self._peer is not None
        self._thread_model = None
        self._started_resumed = bool(self.ref)
        method = "thread/resume" if self.ref else "thread/start"
        base = {**opening, "threadId": self.ref, "excludeTurns": True} if self.ref else opening
        attempts: list[dict[str, Any]] = [{"config": config} for config in self._mcp_configs()]
        # Codex keeps dynamic tools on the thread. Older servers still get the same tools through MCP.
        if attempts and not self.ref and self._live and (apps := self._bridge.app_tools()):
            dynamic = [{"type": "function", **tool, "deferLoading": False} for tool in apps]
            attempts.insert(0, {**attempts[0], "dynamicTools": dynamic})
        for options in attempts:
            try:
                answer = await self._peer.ask(method, {**base, **options})
                if isinstance(answer, dict) and isinstance(answer.get("model"), str):
                    self._thread_model = answer["model"]
                if not self.ref:
                    self.ref = str(answer["thread"]["id"])
                return
            except RpcError as exc:
                if _is_auth_error(str(exc)):
                    if self.ref:
                        raise SessionGone from exc
                    raise AgentProblem(_in_words(str(exc), "couldn’t start the session")) from exc
        # An older or minimal Codex that refuses config.mcp_servers still runs without it.
        await self._bridge.close()
        if self.ref:
            try:
                await self._peer.ask(method, base)
            except RpcError as exc:
                raise SessionGone from exc
        else:
            answer = await self._ask(method, base)
            self.ref = str(answer["thread"]["id"])

    def _note_limit_if_hit(self, detail: str) -> None:
        if (hit := limit_of(detail, "", "", [])) is not None:
            parsed = moment(hit.until) if hit.until else None
            self._note_limit(parsed.timestamp() if parsed is not None else None)

    async def _ask(self, method: str, params: dict[str, Any]) -> Any:
        assert self._peer is not None
        try:
            return await self._peer.ask(method, params)
        except RpcError as exc:
            self._note_limit_if_hit(clean_error(str(exc)))
            raise AgentProblem(_in_words(str(exc), "couldn’t complete the request")) from exc

    async def _interrupt(self) -> None:
        if self._peer is None or self._turn_id is None or self._done is None:
            return
        try:
            async with asyncio.timeout(3):
                await self._peer.ask(
                    "turn/interrupt", {"threadId": self.ref, "turnId": self._turn_id}
                )
                await self._peer.until(self._done)
        except (TimeoutError, RpcError, AgentProblem):
            # It did not stop in time; the next prompt opens a fresh process and resumes.
            await self.close()

    # What it says

    async def _notice(self, method: str, params: dict[str, Any]) -> None:
        turn = self._turn
        thread_id = params.get("threadId")
        if thread_id in (None, self.ref):
            parent_call_id = None
        elif isinstance(thread_id, str) and (mapped := self._child_parents.get(thread_id)):
            parent_call_id = mapped
        else:
            return  # Unknown thread. Nothing of it belongs in the conversation.

        if method == "item/autoApprovalReview/completed":
            await self._review(params, parent_call_id)
            return
        if parent_call_id is not None:
            match method:
                case "item/commandExecution/outputDelta":
                    item_id = params["itemId"]
                    if turn.has_step(item_id) and turn.parent_of(item_id) == parent_call_id:
                        await turn.step_output(item_id, params.get("delta") or "")
                case "item/started":
                    await self._begin(params["item"], parent_call_id=parent_call_id)
                case "item/completed":
                    await self._finish(params["item"], parent_call_id=parent_call_id)
            return

        match method:
            case "item/agentMessage/delta":
                if params["itemId"] not in self._streamed:
                    self._streamed.add(params["itemId"])
                    await turn.new_paragraph()
                await turn.say(params.get("delta") or "")
            case "item/reasoning/summaryTextDelta" | "item/reasoning/textDelta":
                self._streamed.add(params["itemId"])
                await turn.think(params.get("delta") or "")
            case "item/reasoning/summaryPartAdded":
                if params["itemId"] in self._streamed:
                    await turn.think("\n\n")
            case "item/commandExecution/outputDelta":
                item_id = params["itemId"]
                if turn.parent_of(item_id) is None:
                    await turn.step_output(item_id, params.get("delta") or "")
            case "item/started":
                await self._begin(params["item"])
            case "item/completed":
                await self._finish(params["item"])
            case "turn/plan/updated":
                await turn.plan(
                    [
                        PlanStep(
                            title=str(step.get("step") or ""),
                            status=_PLAN_STATUS.get(step.get("status"), "pending"),  # type: ignore[arg-type]
                        )
                        for step in params.get("plan") or []
                        if step.get("step")
                    ]
                )
            case "account/rateLimits/updated":
                self._note_usage(usage_of(params.get("rateLimits") or {}))
            case "thread/tokenUsage/updated":
                self._note_token_usage(params)
            case "error":
                if params.get("willRetry"):
                    await turn.status("thinking", "Retrying")
            case "turn/completed":
                self._complete(params.get("turn") or {})

    def _fold_pending_usage(self, turn_id: str) -> None:
        pending = self._turn_usage.pop("", None)
        if pending is not None:
            current = self._turn_usage.get(turn_id)
            if current is None:
                self._turn_usage[turn_id] = pending
            else:
                current[0] += pending[0]
                current[1] += pending[1]
                current[2] += pending[2]
        pending_total = self._turn_totals.pop("", None)
        if pending_total is not None:
            existing_total = self._turn_totals.get(turn_id)
            if existing_total is None or sum(pending_total) >= sum(existing_total):
                self._turn_totals[turn_id] = pending_total

    def _note_token_usage(self, params: dict[str, Any]) -> None:
        token_usage = params.get("tokenUsage")
        if not isinstance(token_usage, dict):
            return
        key = str(params.get("turnId") or self._turn_id or "")
        last = _token_counts(token_usage.get("last"))
        total = _token_counts(token_usage.get("total"))
        if total is not None:
            self._last_total = total
            self._turn_totals[key] = total
        if last is not None:
            current = self._turn_usage.get(key)
            if current is None:
                self._turn_usage[key] = list(last)
            else:
                current[0] += last[0]
                current[1] += last[1]
                current[2] += last[2]

    def _complete(self, turn: dict[str, Any]) -> None:
        if self._done is None or self._done.done():
            return
        if self._turn_id is None:
            # It can be over before it is said how it is called. Or it is the one before.
            self._ended[str(turn.get("id"))] = turn
            return
        if turn.get("id") not in (None, self._turn_id):
            return
        key = str(turn.get("id") or self._turn_id or "")
        self._fold_pending_usage(key)
        usage = self._turn_usage.pop(key, None)
        latest_total = self._turn_totals.pop(key, None)
        start_total = self._turn_start_total
        if (
            latest_total is not None
            and start_total is not None
            and all(latest_total[i] >= start_total[i] for i in range(3))
        ):
            # Prefer cumulative delta so mixed total-only and last updates stay exact.
            tokens_in = latest_total[0] - start_total[0]
            tokens_cached = latest_total[1] - start_total[1]
            tokens_out = latest_total[2] - start_total[2]
        elif usage is not None:
            tokens_in, tokens_cached, tokens_out = usage[0], usage[1], usage[2]
        elif latest_total is not None and not self._started_resumed:
            tokens_in, tokens_cached, tokens_out = latest_total
        else:
            fallback = _token_counts(turn.get("usage"))
            tokens_in, tokens_cached, tokens_out = fallback if fallback is not None else (None, None, None)
        if turn.get("status") == "failed":
            detail = _in_words(str((turn.get("error") or {}).get("message") or ""))
            self._note_limit_if_hit(detail)
            self._done.set_result(
                Ending("error", detail, tokens_in=tokens_in, tokens_cached=tokens_cached, tokens_out=tokens_out)
            )
        elif turn.get("status") == "interrupted":
            self._done.set_result(
                Ending("stopped", tokens_in=tokens_in, tokens_cached=tokens_cached, tokens_out=tokens_out)
            )
        else:
            self._done.set_result(
                Ending(
                    "completed" if self._turn.has_spoken else "empty",
                    tokens_in=tokens_in,
                    tokens_cached=tokens_cached,
                    tokens_out=tokens_out,
                )
            )

    def _record_child_threads(self, item: dict[str, Any], step_id: str) -> None:
        receivers = item.get("receiverThreadIds")
        if not isinstance(receivers, list):
            return
        for child_id in receivers:
            if isinstance(child_id, str) and child_id and child_id != self.ref:
                # Keep the original spawning call when later wait/sendInput items reuse the thread.
                self._child_parents.setdefault(child_id, step_id)

    def _gated_proxy_item(self, item: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
        if not self._bridge.is_running or item.get("type") not in ("mcpToolCall", "dynamicToolCall"):
            return None
        place = item.get("server") or item.get("namespace") or ""
        tool = item.get("tool")
        if self._live and not place and item["type"] == "dynamicToolCall" and isinstance(tool, str) and tool in COMPUTER_TOOLS:
            place = SERVER_NAME
        if place != SERVER_NAME or not isinstance(tool, str) or tool not in _GATED_PROXY_TOOLS | COMPUTER_TOOLS | {READ_DOCUMENT_TOOL_NAME, *PREVIEW_TOOL_NAMES, *COLLABORATION_TOOLS}:
            return None
        if tool in COMPUTER_TOOLS and any(item.get(k) not in (None, SERVER_NAME) for k in ("server", "namespace")):
            return None
        given = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
        return str(tool), given

    async def _begin(
        self, item: dict[str, Any], *, parent_call_id: str | None = None
    ) -> None:
        id = item["id"]
        if (proxy := self._gated_proxy_item(item)) is not None:
            self._proxy_steps.add(id)
            self._proxy_items[id] = proxy
            return
        if self._turn.has_step(id) and self._turn.parent_of(id) != parent_call_id:
            return
        helper = self._helper_names.get(parent_call_id) if parent_call_id else None
        if item["type"] == "fileChange":
            changes = item.get("changes") or []
            steps = [id if number == 0 else f"{id}_{number}" for number in range(len(changes))]
            if any(
                self._turn.has_step(step) and self._turn.parent_of(step) != parent_call_id
                for step in steps
            ):
                return
            self._files[id] = steps
            self._raw_changes[id] = [c for c in changes if isinstance(c, dict)]
            for step, change in zip(steps, changes):
                name, path, diff = self._change(change)
                await self._turn.step(
                    step,
                    name,
                    {"path": path},
                    diff=diff,
                    parent_call_id=parent_call_id,
                    helper_name=helper,
                )
        elif step := self._in_our_words(item):
            step_name, arguments = step
            if step_name == "helper" and item.get("tool") in (None, "spawnAgent"):
                helper = _helper_name(item)
                if helper:
                    self._helper_names[id] = helper
                self._record_child_threads(item, id)
            await self._turn.step(
                id,
                step_name,
                arguments,
                parent_call_id=parent_call_id,
                helper_name=helper,
            )

    async def _review(self, params: dict[str, Any], parent: str | None) -> None:
        review = params.get("review")
        if not isinstance(self._turn, AgentTurn) or not isinstance(review, dict) or review.get("status") == "approved":
            return
        turn = self._turn
        target = str(params.get("targetItemId") or params.get("itemId") or params.get("reviewId") or uuid.uuid4())
        if not turn.has_step(target):
            action = params["action"] if isinstance(params.get("action"), dict) else {}
            command = str(action.get("command") or "")
            name = "run_command" if command else "other_tool"
            args = {"command": command} if command else {"tool": str(action.get("type") or "Codex")}
            await turn.step(target, name, args, parent_call_id=parent, helper_name=self._helper_names.get(parent or ""))
        why = "Codex’s automatic review stopped this step."  # words: draft
        if rationale := str(review.get("rationale") or "").strip():
            why += " " + turn.scrub_text(rationale)
        for step in self._files.get(target) or [target]:
            if turn.has_step(step) and turn.parent_of(step) == parent:
                await turn.refuse_step(step, why, reviewed=True)

    async def _finish(
        self, item: dict[str, Any], *, parent_call_id: str | None = None
    ) -> None:
        id, kind, turn = item["id"], item["type"], self._turn
        if kind in ("agentMessage", "reasoning", "plan"):
            if parent_call_id is not None:
                return
            if kind == "agentMessage":
                if id not in self._streamed:
                    await turn.new_paragraph()
                    await turn.say(item.get("text") or "")
            elif kind == "reasoning":
                if id not in self._streamed:
                    parts = item.get("summary") or item.get("content") or []
                    await turn.think("\n\n".join(str(p) for p in parts))
            else:
                await turn.new_paragraph()
                await turn.say(item.get("text") or "")
            return
        if id in self._proxy_steps or self._gated_proxy_item(item) is not None:
            self._proxy_steps.discard(id)
            self._proxy_items.pop(id, None)
            if parent_call_id is None:
                await turn.status("thinking", "Thinking")
            return
        await self._begin(item, parent_call_id=parent_call_id)  # Some come only once they are done.
        steps = self._files.get(id) or [id]
        self._raw_changes.pop(id, None)
        status = item.get("status")
        for step in steps:
            if not turn.has_step(step) or turn.parent_of(step) != parent_call_id:
                continue
            if status == "declined":
                await turn.refuse_step(step, "Rejected by user.", reason="Denied")
            else:
                await turn.end_step(
                    step, output=_output(item), worked=status not in ("failed",)
                    and not item.get("exitCode"),
                )  # fmt: skip
        if parent_call_id is None:
            await turn.status("thinking", "Thinking")

    def _change(self, change: dict[str, Any]) -> tuple[str, str, str]:
        path = short_path(str(change.get("path") or ""), self._turn.folder)
        diff, kind = str(change.get("diff") or ""), (change.get("kind") or {}).get("type")
        if kind == "add" and not diff.startswith(("---", "@@")):
            return "write_file", path, _make_unified_diff("", diff, "/dev/null", f"b/{path}")
        if kind == "delete" and not diff.startswith(("---", "@@")):
            return "edit_file", path, _make_unified_diff(diff, "", f"a/{path}", "/dev/null")
        if not diff.startswith("---"):
            diff = f"--- a/{path}\n+++ b/{path}\n{diff}"
        return ("write_file" if kind == "add" else "edit_file"), path, diff

    def _in_our_words(self, item: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
        kind = item["type"]
        if kind == "commandExecution":
            actions = item.get("commandActions") or []
            only = actions[0] if len(actions) == 1 else {}
            path = short_path(str(only.get("path") or ""), self._turn.folder)
            if only.get("type") == "read":
                return "read_file", {"path": path}
            if only.get("type") == "listFiles":
                return "list_dir", {"path": path}
            if only.get("type") == "search" and only.get("query"):
                return "search_files", {"query": only["query"], "path": path}
            command = str(item.get("command") or "")
            return "run_command", {"command": of_powershell(command) or plain_command(command)}
        if kind == "webSearch":
            return "web_search", {"query": item.get("query") or ""}
        if kind in ("mcpToolCall", "dynamicToolCall"):
            place = item.get("server") or item.get("namespace") or ""
            given = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
            if self._bridge.is_running and place == SERVER_NAME:
                tool = item.get("tool")
                if tool == KEY_TOOL_NAME:
                    return KEY_TOOL_NAME, {"name": given.get("name") or "", "why": given.get("why") or ""}
                if tool == WEB_SEARCH_TOOL_NAME:
                    return WEB_SEARCH_TOOL_NAME, {"query": given.get("query") or ""}
                if tool == WEB_FETCH_TOOL_NAME:
                    return WEB_FETCH_TOOL_NAME, {"url": given.get("url") or ""}
                if tool == DESCRIBE_TOOL_NAME:
                    return DESCRIBE_TOOL_NAME, {
                        k: given.get(k) for k in ("server", "tool", "query") if given.get(k) is not None
                    }
                if tool == CALL_TOOL_NAME:
                    return CALL_TOOL_NAME, {
                        "server": given.get("server") or "",
                        "tool": given.get("tool") or "",
                        "arguments": given.get("arguments") if isinstance(given.get("arguments"), dict) else {},
                    }
                if tool == SUGGEST_RULE_TOOL_NAME:
                    return SUGGEST_RULE_TOOL_NAME, {"target": given.get("target") or "rule"}
                if tool == USE_SKILL_TOOL_NAME:
                    return USE_SKILL_TOOL_NAME, {
                        k: given.get(k) for k in ("name", "path", "query") if given.get(k) is not None
                    }
            return "other_tool", {"tool": item.get("tool"), "from": place, "with": item.get("arguments")}
        if kind == "collabAgentToolCall" and (
            item.get("tool") == "spawnAgent" or item.get("prompt")
        ):
            payload: dict[str, Any] = {"task": str(item.get("prompt") or ""), "provider": "codex"}
            if helper := _helper_name(item):
                payload["agent"] = helper
            return "helper", payload
        if kind == "imageView":
            return "read_file", {"path": short_path(str(item.get("path")), self._turn.folder)}
        return None

    # What it asks

    async def _check_pre_write(self, item_id: str) -> tuple[Guard, str] | None:
        changes = self._raw_changes.get(item_id) or []
        if not changes:
            return None
        settings = self._turn.guard_settings()
        saved = self._turn.is_guard_saved()
        grouped: dict[str, tuple[str, list[tuple[Any, ...]]]] = {}
        for change in changes:
            raw_path = str(change.get("path") or "")
            resolved = resolve_guard_path(self._turn.folder, raw_path)
            if resolved is None:
                continue
            _, rel = resolved
            diff = str(change.get("diff") or "")
            kind = (change.get("kind") or {}).get("type")
            if kind == "delete":
                op: tuple[Any, ...] = ("bytes", b"")
            elif kind == "add":
                op = ("bytes", extract_added_diff_text(diff).encode("utf-8"))
            else:
                op = ("diff", diff)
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
        return None

    async def _app_call(self, params: dict[str, Any]) -> dict[str, Any]:
        """Only the current parent turn can use the hands. Keep one validator and one permission path."""
        refused = {"success": False, "contentItems": []}
        name = params.get("tool")
        if (not self._live or not self.ref or params.get("threadId") != self.ref or params.get("namespace") is not None
                or not self._turn_id or params.get("turnId") != self._turn_id or not self._done or self._done.done()
                or not isinstance(name, str) or name not in COMPUTER_TOOLS or not self._bridge.apps_on()):
            return refused
        reply = await self._bridge._call_tool({"name": name, "arguments": params.get("arguments")})
        if not (result := reply.get("result")):
            return refused
        items = []
        for part in result["content"]:
            if part["type"] == "image":
                items.append({"type": "inputImage", "imageUrl": "data:image/jpeg;base64," + part["data"]})
            else:
                items.append({"type": "inputText", "text": part["text"]})
        return {"success": not result["isError"], "contentItems": items}

    async def _answer(self, method: str, params: dict[str, Any]) -> Any:
        if method == "item/tool/call":
            return await self._app_call(params)
        id = str(params.get("itemId") or "")
        thread_id = params.get("threadId")
        if thread_id in (None, self.ref):
            parent_call_id = None
        elif isinstance(thread_id, str) and (mapped := self._child_parents.get(thread_id)):
            parent_call_id = mapped
        else:
            return _decline(method)
        helper = self._helper_names.get(parent_call_id) if parent_call_id else None
        if method == "item/commandExecution/requestApproval":
            if self._turn.has_step(id) and self._turn.parent_of(id) != parent_call_id:
                return {"decision": "decline"}
            command = plain_command(str(params.get("command") or ""))
            typed = of_powershell(command) or command
            if command:
                # In full, whatever it was shown as before.
                await self._turn.step(
                    id,
                    "run_command",
                    {"command": typed},
                    parent_call_id=parent_call_id,
                    helper_name=helper,
                )
            cwd = str(params.get("cwd") or self._turn.folder)
            if (update_paths.protected(cwd, self._turn.folder) or update_paths.mentions(typed, cwd)
                    or _private_permission(params.get("additionalPermissions"), cwd)):
                await self._turn.refuse_step(id, UPDATE_PRIVATE)
                return {"decision": "decline"}
            allowed = await self._allowed(
                id, command=command, why=str(params.get("reason") or ""), folder=str(params.get("cwd") or "")
            )
            return {"decision": "accept" if allowed else "decline"}
        if method == "item/fileChange/requestApproval":
            steps = self._files.get(id) or [id]
            if any(
                not self._turn.has_step(step) or self._turn.parent_of(step) != parent_call_id
                for step in steps
            ):
                return {"decision": "decline"}
            session = await self._turn.session_now()
            if session.agent_mode in ("ask", "plan") or (session.sandbox_policy == "read_only" and not session.bypass):
                reason = (
                    "Blocked: this session may only look."
                    if session.agent_mode in ("ask", "plan")
                    else "Blocked: this session may not change files."
                )
                for step in steps:
                    await self._turn.refuse_step(step, reason)
                return {"decision": "decline"}
            grant = str(params.get("grantRoot") or "")
            paths = []
            for change in self._raw_changes.get(id, []):
                paths.append(str(change.get("path") or ""))
                kind = change.get("kind") or {}
                paths.append(str(kind.get("movePath") or kind.get("move_path") or ""))
            if update_paths.protected(grant, self._turn.folder) or any(
                update_paths.protected(path, self._turn.folder, parents=True) for path in paths
            ):
                for step in steps:
                    await self._turn.refuse_step(step, UPDATE_PRIVATE)
                return {"decision": "decline"}
            outside = session.sandbox_policy != "unrestricted" and any(
                path and resolve_guard_path(self._turn.folder, path) is None for path in [grant, *paths]
            )
            if (hit := await self._check_pre_write(id)) and not await self._turn.keep_emptied(hit[0]):
                for step in steps:
                    await self._turn.refuse_step(step, hit[1])
                return {"decision": "decline"}
            allowed = True
            for step in steps:
                allowed = allowed and await self._allowed(step, why=str(params.get("reason") or ""), always_ask=outside)
            return {"decision": "accept" if allowed else "decline"}
        if method == "item/tool/requestUserInput":
            answers = {}
            for asked in params.get("questions") or []:
                options = [str(o.get("label") or "") for o in asked.get("options") or []]
                lines = [
                    f"{o['label']}: {o['description']}"
                    for o in asked.get("options") or []
                    if o.get("description")
                ]
                words = "\n".join([str(asked.get("question") or ""), *(["", *lines] if lines else [])])
                said = await self._turn.answer_to(
                    id,
                    words,
                    options,
                    parent_call_id=parent_call_id,
                    helper_name=helper,
                )
                answers[asked["id"]] = {"answers": [said]}
            return {"answers": answers}
        if method == "item/permissions/requestApproval":
            # Never extend a grant to later turns.
            session = await self._turn.session_now()
            permissions = params.get("permissions")
            if (session.agent_mode != "auto" or not isinstance(permissions, dict) or not permissions
                    or (session.sandbox_policy == "read_only" and not session.bypass)):
                return _decline(method)
            step = f"permissions_{uuid.uuid4().hex[:8]}"
            await self._turn.step(
                step, "other_tool", {"tool": "Codex", "permissions": permissions},
                parent_call_id=parent_call_id, helper_name=helper,
            )
            if _private_permission(permissions, self._turn.folder):
                await self._turn.refuse_step(step, UPDATE_PRIVATE)
                return _decline(method)
            if await self._allowed(step, why=str(params.get("reason") or "")):
                await self._turn.end_step(step, output="Approved.")
                return {"permissions": permissions, "scope": "turn"}
            return _decline(method)
        if method == "mcpServer/elicitation/request":
            meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            if meta.get("codex_approval_kind") != "mcp_tool_call":
                return _decline(method)
            if params.get("serverName") != SERVER_NAME:
                if (await self._turn.session_now()).agent_mode != "auto":
                    return _decline(method)
                step = f"elicit_{uuid.uuid4().hex[:8]}"
                await self._turn.step(
                    step, "other_tool", {"tool": params.get("toolName"), "from": params.get("serverName")},
                    parent_call_id=parent_call_id, helper_name=helper,
                )
                if await self._allowed(step, why=str(params.get("message") or "")):
                    await self._turn.end_step(step, output="Approved.")
                    return {"action": "accept"}
                return _decline(method)
            if self._bridge.is_running:
                tool_name = _elicitation_tool(params, meta)
                if tool_name in COMPUTER_TOOLS:
                    scoped = self._proxy_items.get(id) if id else None
                    matches = not id or (scoped is not None and scoped[0] == tool_name)
                    return {"action": "accept" if matches and self._bridge.apps_on() else "decline"}
                if tool_name in PREVIEW_TOOL_NAMES and not self._bridge.preview_on():
                    return _decline(method)
                if tool_name in COLLABORATION_TOOLS and tool_name not in self._bridge.collaboration_names():
                    return _decline(method)
                if tool_name in _CODEX_AUTO_MCP_TOOLS:
                    return {"action": "accept"}
                session = await self._turn.session_now()
                if session.agent_mode in ("ask", "plan"):
                    return {"action": "decline"}
                if (
                    tool_name in _GATED_PROXY_TOOLS
                    and (proxy := self._proxy_items.get(id)) is not None
                    and proxy[0] == tool_name
                ):
                    message = str(params.get("message") or "")
                    # For a generic wrapper prompt show the actual tool and destination.
                    allowed = await self._turn.approve_outer_proxy_call(
                        proxy[0],
                        proxy[1],
                        native_reason="" if _ELICIT_MESSAGE_RE.fullmatch(message) else message,
                        parent_call_id=parent_call_id,
                        helper_name=helper,
                    )
                    return {"action": "accept" if allowed else "decline"}
                await self._turn._runner._wait_pending_taint(self._turn.session.id)
                tainted = bool(self._turn._runner.tainted_by(self._turn.session.id))
                if not tainted and tool_name is None:
                    return {"action": "decline"}
                if id and self._turn.has_step(id) and self._turn.parent_of(id) != parent_call_id:
                    return {"action": "decline"}
                reuse = bool(
                    id
                    and (existing := self._turn._steps.get(id)) is not None
                    and _matches_elicitation_step(existing[1], tool_name)
                )
                synthetic = not reuse
                step_id = id if reuse else f"elicit_{uuid.uuid4().hex[:8]}"
                if synthetic:
                    # Map approval-only steps to other_tool so closing them never records fake taint.
                    await self._turn.step(
                        step_id,
                        "other_tool",
                        {"tool": tool_name or "a tool", "from": SERVER_NAME},
                        parent_call_id=parent_call_id,
                        helper_name=helper,
                    )
                allowed = await self._allowed(
                    step_id,
                    why=str(params.get("message") or ""),
                    always_ask=not tainted,
                )
                if synthetic and allowed:
                    await self._turn.end_step(step_id, output="Approved.", worked=True)
                return {"action": "accept" if allowed else "decline"}
            return {"action": "decline"}
        raise RpcError(-32601, "Not supported")

    async def _allowed(
        self, step: str, *, command: str | None = None, why: str = "", always_ask: bool = False, folder: str = ""
    ) -> bool:
        try:
            # A switch to Auto can happen before the next thread/resume.
            native = self._started_limits is None or self._started_limits[2] == "auto_review"
            return await self._turn.may(
                step, command=command, why=why, always_ask=always_ask, folder=folder,
                review="person" if native else "helper",
            )
        except asyncio.CancelledError:
            if (task := asyncio.current_task()) is not None and task.cancelling():
                raise
            return False  # Only the question was taken back, by a stop or a new message.


def _private_permission(value: Any, folder: str) -> bool:
    if isinstance(value, dict):
        return any(_private_permission(v, folder) for v in value.values())
    if isinstance(value, list):
        return any(_private_permission(v, folder) for v in value)
    return isinstance(value, str) and update_paths.protected(value, folder, parents=True)


def _decline(method: str) -> Any:
    if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
        return {"decision": "decline"}
    if method == "item/permissions/requestApproval":
        return {"permissions": {}, "scope": "turn"}
    if method == "mcpServer/elicitation/request":
        return {"action": "decline"}
    if method == "item/tool/requestUserInput":
        return {"answers": {}}
    raise RpcError(-32601, "Not supported")


def _matches_elicitation_step(tool: ToolCallItem, tool_name: str | None) -> bool:
    if tool.status != "running":
        return False
    if tool_name and tool.name == tool_name and tool_name in ("call_tool", "web_search", "web_fetch"):
        return True
    if tool.name != "other_tool" or not tool_name:
        return False
    try:
        args = json.loads(tool.arguments_json or "{}")
    except (TypeError, ValueError):
        return False
    return isinstance(args, dict) and args.get("from") == SERVER_NAME and args.get("tool") == tool_name


def _elicitation_tool(params: dict[str, Any], meta: dict[str, Any]) -> str | None:
    explicit: set[str] = set()
    for mapping in (params, meta):
        for key in ("toolName", "tool"):
            if key in mapping and mapping[key] is not None:
                value = mapping[key]
                if not isinstance(value, str) or not value.strip():
                    return None
                explicit.add(value.strip())
    if len(explicit) > 1:
        return None
    message = params.get("message")
    if message is not None and not isinstance(message, str):
        return None
    stripped = message.strip() if isinstance(message, str) else ""
    msg_match = _ELICIT_MESSAGE_RE.fullmatch(stripped) if stripped else None
    msg_tool = msg_match.group(1) if msg_match is not None else None
    refs = set(_ELICIT_REF_RE.findall(stripped)) if stripped else set()
    if len(explicit) == 1:
        chosen = next(iter(explicit))
        if stripped:
            if refs and refs != {chosen}:
                return None
            if chosen in _CODEX_AUTO_MCP_TOOLS | COMPUTER_TOOLS and msg_tool != chosen:
                return None
        return chosen
    if msg_tool is not None and refs == {msg_tool}:
        return msg_tool
    return None


def _helper_name(item: dict[str, Any]) -> str | None:
    for key in ("name", "nickname", "agentType", "model"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def plain_command(command: str) -> str:
    """The command without the shell it is wrapped in."""
    try:
        parts = shlex.split(command)
    except ValueError:
        return command
    if len(parts) == 3 and re.fullmatch(r"(.*/)?(ba|z|)sh", parts[0]) and parts[1] in ("-lc", "-c"):
        return parts[2]
    return command


def _output(item: dict[str, Any]) -> str | None:
    if item["type"] == "commandExecution":
        code, text = item.get("exitCode"), item.get("aggregatedOutput") or ""
        return f"exit_code: {code}\n{text}" if code else text
    if item["type"] in ("mcpToolCall", "dynamicToolCall"):
        if error := item.get("error"):
            return str(error.get("message") if isinstance(error, dict) else error)
        content = (item.get("result") or {}).get("content") or item.get("contentItems") or []
        return "\n".join(str(c.get("text")) for c in content if isinstance(c, dict) and c.get("text"))
    return None


def _is_auth_error(problem: str) -> bool:
    low = problem.lower()
    return any(word in low for word in ("401", "not logged in", "unauthorized", "sign in again"))


def _in_words(problem: str, action: str = "couldn’t finish replying") -> str:
    cleaned = clean_error(problem)
    if _is_auth_error(cleaned):
        return sign_in_first("Codex")
    if limit_of(cleaned, "", "", []) is not None:
        return cleaned
    return program_failed(
        f"Codex {action}.",  # words: draft
        cleaned,
        empty=f"Codex {action} and gave no details.",  # words: draft
    )


def usage_of(limits: dict[str, Any]) -> list[dict[str, Any]]:
    found = []
    for window in (limits.get("primary"), limits.get("secondary")):
        if not window:
            continue
        minutes = int(window.get("windowDurationMins") or 0)
        # A window of the plan: a week, five hours, or whatever comes next.
        number, one = (minutes // 60, "hour") if minutes >= 60 else (minutes, "minute")
        name = "Week" if minutes >= 10_000 else f"{number} {one if number == 1 else one + 's'}" if minutes else "Limit"
        found.append(
            {
                "name": name,
                "used": (window.get("usedPercent") or 0) / 100,
                "resets_at": window.get("resetsAt"),
            }
        )
    return found


def _non_neg_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _token_counts(raw: Any) -> tuple[int, int, int] | None:
    """Extract (tokens_in, tokens_cached, tokens_out) from a Codex usage object."""
    if not isinstance(raw, dict):
        return None
    keys = (
        "inputTokens",
        "outputTokens",
        "cachedInputTokens",
        "input_tokens",
        "output_tokens",
        "cached_input_tokens",
    )
    if not any(raw.get(k) is not None for k in keys):
        return None
    inp = _non_neg_int(raw["inputTokens"] if raw.get("inputTokens") is not None else raw.get("input_tokens"))
    cached = _non_neg_int(
        raw["cachedInputTokens"] if raw.get("cachedInputTokens") is not None else raw.get("cached_input_tokens")
    )
    out = _non_neg_int(raw["outputTokens"] if raw.get("outputTokens") is not None else raw.get("output_tokens"))
    # OpenAI/Codex reports cached tokens as a subset of input tokens; guard against separate counts.
    return (max(inp, cached), cached, out)
