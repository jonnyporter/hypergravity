"""Stateless OpenAI and Anthropic HTTP endpoint driver with Keychain key scrubbing."""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx

from .. import conversation, instructions, words
from ..files.hiding import Values, hidden
from ..files.rules import for_agent
from ..lmstudio import AccumulatedToolCall, AnswerReader, StreamEvent, assemble_tool_calls
from ..models import ChatMessage, Instructions, SessionSummary
from ..tools import PREVIEW_TOOLS, TOOL_DEFINITIONS
from .checks import EndpointProtocol
from .endpoint_url import EndpointURLError, endpoint_api_url
from .keychain import KeychainError, KeychainStore
from .process import AgentProblem

if TYPE_CHECKING:
    from ..agent import AgentRunner
    from ..work import Agreed

DEFAULT_MAX_TOKENS = 8192
ANTHROPIC_VERSION = "2023-06-01"
_MAX_ERROR_BYTES = 64 * 1024
_MAX_JSON_BYTES = 1024 * 1024
# Ensures instructions.of_project uses its full MOST budget without LM Studio's window cap.
_INSTRUCTIONS_ROOM = instructions.MOST * 2
_KEY_LABEL = "API key"
_MIN_SECRET_LEN = 6
_PARTIAL_MIN_LEN = 12
_CONNECT_TIMEOUT = 10.0
_READ_TIMEOUT = 120.0
_WRITE_TIMEOUT = 60.0
_POOL_TIMEOUT = 10.0
_PERCENT_ESCAPE_RE = re.compile(r"%[0-9A-F]{2}")

_ANSI_COMPLETE_RE = re.compile(
    r"\x1b\][^\x07\x1b\n]*(?:\x07|\x1b\\)"
    r"|\x1b[PX^_][^\x1b\n]*\x1b\\"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b(?:[()*+\-./%#][A-Za-z0-9]|[0-9A-Za-z=>\\~|}])"
)
_ANSI_INCOMPLETE_RE = re.compile(
    r"(?:"
    r"\x1b\][^\x07\x1b\n]*\x1b?"
    r"|\x1b[PX^_][^\x1b\n]*\x1b?"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*"
    r"|\x1b[()*+\-./%#]?"
    r")$"
)

_DATA_URL_RE = re.compile(r"^data:([^;,]+);base64,(.+)$", re.DOTALL | re.IGNORECASE)
_ANTHROPIC_TOOL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ANTHROPIC_STOP_REASONS = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "tool_use": "tool_calls",
    "max_tokens": "length",
}


@dataclass(frozen=True)
class RemoteEndpoint:
    """Connection metadata for one custom HTTP endpoint. Never holds the API key."""

    id: str
    name: str
    protocol: EndpointProtocol
    base_url: str
    default_model: str
    keychain_ref: str


def _secret_variants(secret: str) -> list[str]:
    candidates = [secret]
    if "\n" in secret:
        candidates.extend(line for line in secret.splitlines() if len(line) >= _MIN_SECRET_LEN)
    stripped = secret.strip()
    if stripped and stripped != secret and len(stripped) >= _MIN_SECRET_LEN:
        candidates.append(stripped)
    variants: list[str] = []
    for item in candidates:
        if len(item) < _MIN_SECRET_LEN:
            continue
        variants.append(item)
        encoded = quote(item, safe="")
        variants.append(encoded)
        lowered = _PERCENT_ESCAPE_RE.sub(lambda m: m.group(0).lower(), encoded)
        if lowered != encoded:
            variants.append(lowered)
        if "/" in item:
            variants.append(item.replace("/", "\\/"))
        for ensure_ascii in (True, False):
            once = json.dumps(item, ensure_ascii=ensure_ascii)[1:-1]
            twice = json.dumps(once, ensure_ascii=ensure_ascii)[1:-1]
            variants.extend((once, twice))
            if "/" in once:
                slash_once = once.replace("/", "\\/")
                slash_twice = json.dumps(slash_once, ensure_ascii=ensure_ascii)[1:-1]
                variants.extend((slash_once, slash_twice))
    return [value for value in dict.fromkeys(variants) if len(value) >= _MIN_SECRET_LEN]


def _strip_ansi_with_map(text: str) -> tuple[str, list[int], int]:
    """Strip complete ANSI escapes while preserving newlines and mapping view indices to `text`."""
    view_chars: list[str] = []
    raw_indices: list[int] = []
    pos = 0
    for match in _ANSI_COMPLETE_RE.finditer(text):
        start, end = match.span()
        for idx in range(pos, start):
            view_chars.append(text[idx])
            raw_indices.append(idx)
        pos = end
    tail = text[pos:]
    inc = _ANSI_INCOMPLETE_RE.search(tail)
    tail_start = pos + inc.start() if inc else len(text)
    for idx in range(pos, tail_start):
        view_chars.append(text[idx])
        raw_indices.append(idx)
    return "".join(view_chars), raw_indices, tail_start


def _find_secret_spans(
    values: Values, text: str, *, only_whole: bool = False
) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for piece in values._longest_first:
        size = len(piece)
        half = size if only_whole else min(size, max(_PARTIAL_MIN_LEN, (size + 1) // 2))
        at = text.find(piece[:half])
        while at >= 0:
            same = len(os.path.commonprefix([text[at : at + size], piece]))
            spans.append((at, at + same))
            at = text.find(piece[:half], at + 1)
        if half < size:
            at = text.find(piece[-half:])
            while at >= 0:
                end = at + half
                same = len(
                    os.path.commonprefix([text[max(0, end - size) : end][::-1], piece[::-1]])
                )
                spans.append((end - same, end))
                at = text.find(piece[-half:], at + 1)
    if not spans:
        return []
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans, key=lambda item: (item[0], -item[1])):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _render_prefix(
    raw: str,
    raw_indices: list[int],
    tail_start: int,
    spans: list[tuple[int, int]],
    safe_view_end: int,
) -> tuple[str, int]:
    if safe_view_end <= 0:
        return "", 0
    raw_cut = raw_indices[safe_view_end] if safe_view_end < len(raw_indices) else tail_start
    parts: list[str] = []
    pos = 0
    for start, end in spans:
        if start >= safe_view_end:
            break
        raw_start = raw_indices[start]
        if raw_start > pos:
            parts.append(raw[pos:raw_start])
        parts.append(hidden(_KEY_LABEL))
        pos = raw_indices[end] if end < len(raw_indices) else tail_start
    if pos < raw_cut:
        parts.append(raw[pos:raw_cut])
    return "".join(parts), raw_cut


class _DeltaScrubber:
    """Streaming scrubber that catches ANSI-split, partial, and cross-chunk secrets."""

    def __init__(self, values: Values) -> None:
        self._values = values
        self._buf = ""

    def feed(self, delta: str) -> str:
        if delta:
            self._buf += delta
        if not self._buf:
            return ""
        if not self._values._longest_first:
            out, self._buf = self._buf, ""
            return out
        view, raw_indices, tail_start = _strip_ansi_with_map(self._buf)
        spans = _find_secret_spans(self._values, view, only_whole=False)
        hold_chars = max(0, len(self._values._longest_first[0]) - 1)
        safe_view_end = max(0, len(view) - hold_chars)
        prefix_at, _ = self._values.begins_at(view)
        safe_view_end = min(safe_view_end, prefix_at)
        for start, end in spans:
            if end > safe_view_end or end == len(view):
                safe_view_end = min(safe_view_end, start)
        if safe_view_end <= 0:
            return ""
        out, raw_cut = _render_prefix(self._buf, raw_indices, tail_start, spans, safe_view_end)
        self._buf = self._buf[raw_cut:]
        return out

    def flush(self) -> str:
        if not self._buf:
            return ""
        if not self._values._longest_first:
            out, self._buf = self._buf, ""
            return out
        raw, self._buf = self._buf, ""
        view, raw_indices, tail_start = _strip_ansi_with_map(raw)
        spans = _find_secret_spans(self._values, view, only_whole=False)
        out, _ = _render_prefix(raw, raw_indices, tail_start, spans, len(view))
        return out


def _scrub_tool_name(scrubber: SecretScrubber, raw_name: str) -> str | None:
    """Scrub a cumulative tool name, returning `None` while a split secret may still be arriving."""
    if not raw_name or not scrubber.values._longest_first:
        return raw_name
    view, raw_indices, tail_start = _strip_ansi_with_map(raw_name)
    if tail_start < len(raw_name):
        return None
    spans = _find_secret_spans(scrubber.values, view, only_whole=False)
    if spans:
        last_start, last_end = spans[-1]
        if last_end == len(view):
            matched = view[last_start:last_end]
            if any(
                len(piece) > len(matched) and piece.startswith(matched)
                for piece in scrubber.values._longest_first
            ):
                return None
        out, _ = _render_prefix(raw_name, raw_indices, tail_start, spans, len(view))
        return out
    prefix_at, _ = scrubber.values.begins_at(view)
    if prefix_at < len(view):
        return None
    if len(view) >= _MIN_SECRET_LEN:
        tail = view[-_MIN_SECRET_LEN:]
        if any(tail in piece for piece in scrubber.values._longest_first):
            return None
    return raw_name


class SecretScrubber:
    """Scrubs Keychain API key values directly, without relying on `.env` files on disk."""

    def __init__(self, *secrets: str | None) -> None:
        self.values = Values()
        for secret in secrets:
            if not secret:
                continue
            for variant in _secret_variants(secret):
                self.values._names.setdefault(variant, _KEY_LABEL)
        self.values._longest_first = sorted(self.values._names, key=len, reverse=True)

    def delta_scrubber(self) -> _DeltaScrubber:
        return _DeltaScrubber(self.values)

    def scrub(self, text: str) -> str:
        if not text or not self.values._longest_first:
            return text
        view, raw_indices, tail_start = _strip_ansi_with_map(text)
        spans = _find_secret_spans(self.values, view, only_whole=False)
        if not spans:
            return text
        scrubbed, _ = _render_prefix(text, raw_indices, tail_start, spans, len(view))
        return scrubbed

    def scrub_json(self, raw_json: str) -> str:
        if not raw_json:
            return raw_json
        try:
            parsed = json.loads(raw_json)
        except ValueError:
            return self.scrub(raw_json)
        return json.dumps(self._scrub_obj(parsed), ensure_ascii=False)

    def _scrub_obj(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.scrub(value)
        if isinstance(value, dict):
            return {self.scrub(str(k)): self._scrub_obj(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._scrub_obj(item) for item in value]
        return value


class _SecretStreamFilter:
    """Holds back partial and ANSI-split secrets so chunks and tool drafts never leak."""

    def __init__(self, scrubber: SecretScrubber) -> None:
        self._scrubber = scrubber
        self._content = _DeltaScrubber(scrubber.values)
        self._reasoning = _DeltaScrubber(scrubber.values)
        self._draft_text = _DeltaScrubber(scrubber.values)
        self._draft_tool_raw = ""
        self._draft_tool_safe: str | None = None
        self._draft_raw = ""
        self._draft_safe = ""

    def _flush_reasoning(self) -> list[StreamEvent]:
        if rest := self._reasoning.flush():
            return [StreamEvent(kind="reasoning_delta", text=rest)]
        return []

    def _flush_draft(self) -> list[StreamEvent]:
        tail = self._draft_text.flush()
        safe_name = self._draft_tool_safe
        self._draft_tool_raw = ""
        self._draft_tool_safe = None
        self._draft_raw = ""
        if tail:
            self._draft_safe += tail
        safe_text, self._draft_safe = self._draft_safe, ""
        if safe_name and tail:
            return [StreamEvent(kind="tool_draft", tool_name=safe_name, text=safe_text)]
        return []

    def _flush_all(self) -> list[StreamEvent]:
        out = self._flush_reasoning()
        if rest := self._content.flush():
            out.append(StreamEvent(kind="content_delta", text=rest))
        out.extend(self._flush_draft())
        return out

    def feed(self, event: StreamEvent) -> list[StreamEvent]:
        if event.kind == "reasoning_delta":
            safe = self._reasoning.feed(event.text)
            return [StreamEvent(kind="reasoning_delta", text=safe)] if safe else []
        if event.kind == "content_delta":
            out = self._flush_reasoning()
            if safe := self._content.feed(event.text):
                out.append(StreamEvent(kind="content_delta", text=safe))
            return out
        if event.kind == "tool_draft":
            out = self._flush_reasoning()
            same_call = (
                bool(self._draft_tool_raw or self._draft_raw)
                and event.tool_name.startswith(self._draft_tool_raw)
                and event.text.startswith(self._draft_raw)
            )
            if not same_call and (self._draft_tool_raw or self._draft_raw):
                out.extend(self._flush_draft())
                delta = event.text
            else:
                delta = event.text[len(self._draft_raw) :]
            self._draft_tool_raw = event.tool_name
            self._draft_raw = event.text
            self._draft_tool_safe = _scrub_tool_name(self._scrubber, event.tool_name)
            if safe_delta := self._draft_text.feed(delta):
                self._draft_safe += safe_delta
            if self._draft_tool_safe is not None and (safe_delta or not event.text):
                out.append(
                    StreamEvent(
                        kind="tool_draft",
                        tool_name=self._draft_tool_safe,
                        text=self._draft_safe,
                    )
                )
            return out
        if event.kind == "tool_calls":
            calls = [
                AccumulatedToolCall(
                    id=self._scrubber.scrub(call.id),
                    name=self._scrubber.scrub(call.name),
                    arguments_json=self._scrubber.scrub_json(call.arguments_json),
                )
                for call in event.tool_calls
            ]
            return [*self._flush_all(), StreamEvent(kind="tool_calls", tool_calls=calls)]
        if event.kind == "done":
            return [*self._flush_all(), event]
        return [event]


def resolve_endpoint(runner: AgentRunner, agent_id: str) -> RemoteEndpoint | None:
    """Return endpoint config when `agent_id` is registered with `kind == "api"`."""
    known_map = getattr(runner.agents, "_known", None)
    known = known_map.get(agent_id) if isinstance(known_map, dict) else None
    if known is None or known.info.kind != "api":
        return None
    info = known.info
    if info.protocol not in ("openai", "anthropic") or not info.base_url:
        raise AgentProblem(words.ENDPOINT_NOT_CONFIGURED)
    keychain_ref = getattr(known, "keychain_ref", None) or info.id
    return RemoteEndpoint(
        id=info.id,
        name=info.name,
        protocol=info.protocol,
        base_url=info.base_url,
        default_model=info.default_model,
        keychain_ref=str(keychain_ref),
    )


def build_remote_system_prompt(
    session: SessionSummary,
    *,
    agreed: Agreed | None = None,
    project_instructions: Instructions | None = None,
    scrub: Callable[[str], str] | None = None,
) -> str:
    """System prompt with workspace, mode, rules, project instructions, and agreed state."""
    from ..agent import build_system_prompt

    parts = [build_system_prompt(session), for_agent(session)]
    if project_instructions is not None and project_instructions.text:
        text = conversation.as_told(project_instructions)
        parts.append(scrub(text) if scrub is not None else text)
    if agreed_text := conversation.told_agreed(agreed, max_chars=conversation.AGREED_MAX_CHARS):
        parts.append(scrub(agreed_text) if scrub is not None else agreed_text)
    return "\n\n".join(parts)


def build_openai_messages(
    session: SessionSummary,
    history: list[ChatMessage],
    *,
    is_vision: bool = True,
    nudge: bool = False,
    agreed: Agreed | None = None,
    project_instructions: Instructions | None = None,
    scrub: Callable[[str], str] | None = None,
) -> list[dict[str, Any]]:
    """Build the full OpenAI message list from `history` without truncation."""
    from ..agent import EMPTY_REPLY_NUDGE

    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": build_remote_system_prompt(
                session,
                agreed=agreed,
                project_instructions=project_instructions,
                scrub=scrub,
            ),
        }
    ]
    for group in conversation.groups_of(history, is_vision=is_vision):
        for entry in group:
            copied = dict(entry)
            if "tool_calls" in copied:
                copied["tool_calls"] = [
                    {
                        **tc,
                        "function": {
                            **tc["function"],
                            "arguments": tc["function"].get("arguments") or "{}",
                        },
                    }
                    for tc in copied["tool_calls"]
                ]
            messages.append(copied)
    if nudge:
        messages.append({"role": "user", "content": EMPTY_REPLY_NUDGE})
    return messages


def _anthropic_tools() -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    for item in TOOL_DEFINITIONS:
        fn = item.get("function")
        if not isinstance(fn, dict) or not fn.get("name"):
            continue
        tools.append(
            {
                "name": str(fn["name"]),
                "description": str(fn.get("description") or ""),
                "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
            }
        )
    return tools


def _anthropic_user_blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    if not isinstance(content, list):
        return []
    blocks: list[dict[str, Any]] = []
    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text":
            text = str(part.get("text") or "")
            if text:
                blocks.append({"type": "text", "text": text})
        elif part.get("type") == "image_url":
            image_obj = part.get("image_url")
            url = str(image_obj.get("url") or "") if isinstance(image_obj, dict) else ""
            if match := _DATA_URL_RE.match(url):
                blocks.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": match.group(1).strip().lower(),
                            "data": match.group(2),
                        },
                    }
                )
            elif url.startswith(("https://", "http://")):
                blocks.append({"type": "image", "source": {"type": "url", "url": url}})
    return blocks


def _append_anthropic_message(
    messages: list[dict[str, Any]], role: str, blocks: list[dict[str, Any]]
) -> None:
    if not blocks:
        return
    if messages and messages[-1]["role"] == role:
        messages[-1]["content"].extend(blocks)
    else:
        messages.append({"role": role, "content": list(blocks)})


def build_anthropic_body(
    session: SessionSummary,
    history: list[ChatMessage],
    model: str,
    *,
    is_vision: bool = True,
    nudge: bool = False,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    agreed: Agreed | None = None,
    project_instructions: Instructions | None = None,
    scrub: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Build an Anthropic `/v1/messages` streaming body from the full `history`."""
    from ..agent import EMPTY_REPLY_NUDGE

    assistant_msgs = [
        msg for msg in history if msg.role == "assistant" and (msg.content or msg.tool_calls)
    ]
    assistant_idx = 0
    used_ids: set[str] = set()
    next_id = 1

    def allocate_tool_id(raw_id: str) -> str:
        nonlocal next_id
        if _ANTHROPIC_TOOL_ID_RE.fullmatch(raw_id) and raw_id not in used_ids:
            mapped = raw_id
        else:
            while f"toolu_{next_id}" in used_ids:
                next_id += 1
            mapped = f"toolu_{next_id}"
            next_id += 1
        used_ids.add(mapped)
        return mapped

    messages: list[dict[str, Any]] = []
    for group in conversation.groups_of(history, is_vision=is_vision):
        group_tool_ids: list[str] = []
        group_statuses: list[str] = []
        result_idx = 0
        for entry in group:
            role = entry.get("role")
            if role == "user":
                _append_anthropic_message(
                    messages, "user", _anthropic_user_blocks(entry.get("content"))
                )
            elif role == "assistant":
                if assistant_idx < len(assistant_msgs):
                    group_statuses = [tc.status for tc in assistant_msgs[assistant_idx].tool_calls]
                    assistant_idx += 1
                blocks: list[dict[str, Any]] = []
                text = str(entry.get("content") or "")
                if text:
                    blocks.append({"type": "text", "text": text})
                for tc in entry.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    raw_args = str(fn.get("arguments") or "{}")
                    try:
                        parsed = json.loads(raw_args)
                    except ValueError:
                        parsed = {}
                    if not isinstance(parsed, dict):
                        parsed = {}
                    mapped_id = allocate_tool_id(str(tc.get("id") or ""))
                    group_tool_ids.append(mapped_id)
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": mapped_id,
                            "name": str(fn.get("name") or ""),
                            "input": parsed,
                        }
                    )
                _append_anthropic_message(messages, "assistant", blocks)
            elif role == "tool":
                content = str(entry.get("content") or "")
                if "tool_call_id" in entry and result_idx < len(group_tool_ids):
                    block: dict[str, Any] = {
                        "type": "tool_result",
                        "tool_use_id": group_tool_ids[result_idx],
                        "content": content,
                    }
                    if result_idx < len(group_statuses) and group_statuses[result_idx] in (
                        "error",
                        "rejected",
                    ):
                        block["is_error"] = True
                    result_idx += 1
                    _append_anthropic_message(messages, "user", [block])
                elif content:
                    _append_anthropic_message(messages, "user", [{"type": "text", "text": content}])
    if nudge:
        _append_anthropic_message(messages, "user", [{"type": "text", "text": EMPTY_REPLY_NUDGE}])

    return {
        "model": model,
        "max_tokens": max_tokens,
        "system": build_remote_system_prompt(
            session,
            agreed=agreed,
            project_instructions=project_instructions,
            scrub=scrub,
        ),
        "messages": messages,
        "tools": _anthropic_tools(),
        "stream": True,
    }


class AnthropicAnswerReader:
    """Assembles streaming events from an Anthropic `/v1/messages` SSE response."""

    def __init__(self, source: str = "Anthropic endpoint") -> None:
        self.source = source
        self.finish_reason: str | None = None
        self.saw_done = False
        self._event_name: str | None = None
        self._data_lines: list[str] = []
        self._tools: dict[int, dict[str, Any]] = {}
        self._saw_reasoning = False

    def line(self, raw_line: str) -> list[StreamEvent]:
        if raw_line == "":
            return self._dispatch()
        if raw_line.startswith("event:"):
            self._event_name = raw_line[len("event:") :].strip()
        elif raw_line.startswith("data:"):
            self._data_lines.append(raw_line[len("data:") :].removeprefix(" "))
        return []

    def _dispatch(self) -> list[StreamEvent]:
        event_name, self._event_name = self._event_name, None
        data_lines, self._data_lines = self._data_lines, []
        if not data_lines:
            return []
        joined = "\n".join(data_lines).strip()
        if joined == "[DONE]":
            self.saw_done = True
            return []
        try:
            payload = json.loads(joined)
        except ValueError:
            # Omit raw JSON text because upstream slicing could leave an unscrubbed key prefix.
            raise RuntimeError("Invalid JSON in the response stream.") from None
        if not isinstance(payload, dict):
            raise RuntimeError("Malformed SSE JSON record: expected object")
        return self._record(event_name or str(payload.get("type") or ""), payload)

    def _record(self, event_name: str, payload: dict[str, Any]) -> list[StreamEvent]:
        if event_name == "message_stop":
            self.saw_done = True
            return []
        if event_name == "error" or ("error" in payload and payload["error"] is not None):
            err_obj = payload.get("error")
            if isinstance(err_obj, dict):
                err_msg = str(err_obj.get("message") or err_obj.get("detail") or err_obj)
            elif err_obj is not None:
                err_msg = str(err_obj)
            else:
                err_msg = str(payload.get("message") or payload.get("detail") or payload)
            raise RuntimeError(f"{self.source} stream error: {err_msg}")
        if event_name == "content_block_start":
            idx = int(payload.get("index", 0))
            block = payload.get("content_block") or {}
            if not isinstance(block, dict):
                return []
            btype = block.get("type")
            if btype == "text":
                text = block.get("text")
                return [StreamEvent(kind="content_delta", text=text)] if isinstance(text, str) and text else []
            if btype == "thinking":
                thinking = block.get("thinking")
                if isinstance(thinking, str) and thinking:
                    if not self._saw_reasoning:
                        thinking = thinking.lstrip()
                    if thinking:
                        self._saw_reasoning = True
                        return [StreamEvent(kind="reasoning_delta", text=thinking)]
                return []
            if btype == "tool_use":
                raw_input = block.get("input")
                buf = {
                    "id": str(block.get("id") or ""),
                    "name": str(block.get("name") or ""),
                    "arguments": "",
                    "initial_input": raw_input if isinstance(raw_input, dict) else {},
                    "has_initial_input": isinstance(raw_input, dict) and bool(raw_input),
                }
                self._tools[idx] = buf
                return [StreamEvent(kind="tool_draft", tool_name=buf["name"], text="")]
            return []
        if event_name == "content_block_delta":
            idx = int(payload.get("index", 0))
            delta = payload.get("delta") or {}
            if not isinstance(delta, dict):
                return []
            dtype = delta.get("type")
            if dtype == "text_delta":
                text = delta.get("text")
                return [StreamEvent(kind="content_delta", text=text)] if isinstance(text, str) and text else []
            if dtype == "thinking_delta":
                thinking = delta.get("thinking")
                if isinstance(thinking, str) and thinking:
                    if not self._saw_reasoning:
                        thinking = thinking.lstrip()
                    if thinking:
                        self._saw_reasoning = True
                        return [StreamEvent(kind="reasoning_delta", text=thinking)]
                return []
            if dtype == "input_json_delta":
                buf = self._tools.setdefault(
                    idx,
                    {
                        "id": "",
                        "name": "",
                        "arguments": "",
                        "initial_input": {},
                        "has_initial_input": False,
                    },
                )
                partial = delta.get("partial_json")
                if isinstance(partial, str):
                    buf["arguments"] += partial
                return [StreamEvent(kind="tool_draft", tool_name=buf["name"], text=buf["arguments"])]
            return []
        if event_name == "message_delta":
            delta = payload.get("delta") or {}
            if isinstance(delta, dict) and isinstance(stop_reason := delta.get("stop_reason"), str) and stop_reason:
                self.finish_reason = _ANTHROPIC_STOP_REASONS.get(stop_reason, stop_reason)
            return []
        return []

    def flush(self) -> list[StreamEvent]:
        return [] if self.saw_done else self._dispatch()

    def finish(self) -> list[StreamEvent]:
        if not self.saw_done and self.finish_reason is None:
            raise RuntimeError(
                f"{self.source} stream ended prematurely without completion marker or stop_reason."
            )
        pieces: list[dict[str, str]] = []
        for idx in sorted(self._tools):
            buf = self._tools[idx]
            args = buf["arguments"]
            if not args and buf["has_initial_input"]:
                args = json.dumps(buf["initial_input"], ensure_ascii=False)
            pieces.append({"id": buf["id"], "name": buf["name"], "arguments": args})
        assembled = assemble_tool_calls(pieces, self.finish_reason)
        events = [StreamEvent(kind="tool_calls", tool_calls=assembled)] if assembled else []
        return [*events, StreamEvent(kind="done", finish_reason=self.finish_reason)]


async def _read_bounded(response: httpx.Response, limit: int = _MAX_ERROR_BYTES) -> bytes:
    buf = bytearray()
    async for chunk in response.aiter_bytes():
        remaining = limit - len(buf)
        if remaining <= 0:
            break
        buf.extend(chunk[:remaining])
        if len(buf) >= limit:
            break
    return bytes(buf)


def extract_error_detail(raw_bytes: bytes, scrubber: SecretScrubber) -> str:
    """Decode an error body and scrub Keychain values before truncation."""
    text = raw_bytes.decode("utf-8", errors="replace")
    extracted = text
    try:
        payload = json.loads(text)
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict) and err.get("message"):
            extracted = str(err["message"])
        elif isinstance(err, str) and err:
            extracted = err
        elif payload.get("message"):
            extracted = str(payload["message"])
        elif payload.get("detail"):
            extracted = str(payload["detail"])
    return words.clean_error(scrubber.scrub(extracted))


def _events_from_json_response(
    payload: Any, *, is_anthropic: bool
) -> list[StreamEvent] | None:
    """Convert a non-streaming HTTP 200 completion body into StreamEvents, or None if unrecognized."""
    if not isinstance(payload, dict):
        return None
    if is_anthropic:
        content = payload.get("content")
        if not isinstance(content, list) or (
            payload.get("type") != "message" and "stop_reason" not in payload
        ):
            return None
        raw_stop = payload.get("stop_reason")
        finish_reason = (
            _ANTHROPIC_STOP_REASONS.get(raw_stop, raw_stop)
            if isinstance(raw_stop, str)
            else None
        )
        events: list[StreamEvent] = []
        pieces: list[dict[str, str]] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "thinking" and isinstance(thinking := block.get("thinking"), str) and thinking:
                events.append(StreamEvent(kind="reasoning_delta", text=thinking))
            elif btype == "text" and isinstance(text := block.get("text"), str) and text:
                events.append(StreamEvent(kind="content_delta", text=text))
            elif btype == "tool_use":
                raw_input = block.get("input")
                args = (
                    json.dumps(raw_input, ensure_ascii=False)
                    if isinstance(raw_input, dict)
                    else "{}"
                )
                pieces.append(
                    {
                        "id": str(block.get("id") or ""),
                        "name": str(block.get("name") or ""),
                        "arguments": args,
                    }
                )
        assembled = assemble_tool_calls(pieces, finish_reason)
        if assembled:
            events.append(StreamEvent(kind="tool_calls", tool_calls=assembled))
        events.append(StreamEvent(kind="done", finish_reason=finish_reason))
        return events

    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        return None
    finish_reason = (
        str(choice["finish_reason"]) if choice.get("finish_reason") is not None else None
    )
    events = []
    reasoning = message.get("reasoning_content")
    if reasoning is None:
        reasoning = message.get("reasoning")
    if isinstance(reasoning, str) and reasoning:
        events.append(StreamEvent(kind="reasoning_delta", text=reasoning))
    content = message.get("content")
    if isinstance(content, str) and content:
        events.append(StreamEvent(kind="content_delta", text=content))
    raw_calls = message.get("tool_calls")
    pieces = []
    for tc in raw_calls if isinstance(raw_calls, list) else []:
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
        pieces.append(
            {
                "id": str(tc.get("id") or ""),
                "name": str(fn.get("name") or ""),
                "arguments": str(fn.get("arguments") or "{}"),
            }
        )
    assembled = assemble_tool_calls(pieces, finish_reason)
    if assembled:
        events.append(StreamEvent(kind="tool_calls", tool_calls=assembled))
    events.append(StreamEvent(kind="done", finish_reason=finish_reason))
    return events


def _raise_endpoint_error(name: str, exc: Exception, scrubber: SecretScrubber) -> None:
    if isinstance(exc, AgentProblem):
        raise AgentProblem(scrubber.scrub(str(exc))) from None
    if isinstance(exc, httpx.ConnectError | httpx.ConnectTimeout):
        raise AgentProblem(words.endpoint_unreachable(name)) from None
    if isinstance(exc, httpx.TimeoutException | TimeoutError):
        raise AgentProblem(words.endpoint_timed_out(name)) from None
    if isinstance(exc, httpx.ReadError | httpx.RemoteProtocolError):
        raise AgentProblem(words.endpoint_disconnected(name)) from None
    raw_msg = str(exc)
    # AnswerReader in lmstudio.py includes a 200-char raw SSE slice before scrubbing can run.
    if isinstance(exc, RuntimeError) and raw_msg.startswith("Malformed SSE JSON payload:"):
        detail = "Invalid JSON in the response stream."
    else:
        detail = words.clean_error(scrubber.scrub(raw_msg))
    opening = f"{name} couldn’t finish replying."  # words: draft
    raise AgentProblem(words.program_failed(opening, detail, empty=opening)) from None


async def _stream_sse_request(
    *,
    name: str,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
    reader: AnswerReader | AnthropicAnswerReader,
    scrubber: SecretScrubber,
) -> AsyncIterator[StreamEvent]:
    timeout = httpx.Timeout(
        connect=_CONNECT_TIMEOUT,
        read=_READ_TIMEOUT,
        write=_WRITE_TIMEOUT,
        pool=_POOL_TIMEOUT,
    )
    stream_filter = _SecretStreamFilter(scrubber)
    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with client.stream("POST", url, json=body, headers=headers) as response:
                if 300 <= response.status_code < 400:
                    raise AgentProblem(words.endpoint_redirected(name, response.status_code))
                if response.status_code >= 400:
                    detail = extract_error_detail(await _read_bounded(response), scrubber)
                    raise AgentProblem(
                        words.endpoint_http_failed(name, response.status_code, detail)
                    )
                content_type = response.headers.get("content-type", "").lower()
                if "application/json" in content_type:
                    raw_body = await _read_bounded(response, _MAX_JSON_BYTES)
                    try:
                        payload = json.loads(raw_body.decode("utf-8", errors="replace"))
                    except ValueError:
                        payload = None
                    if isinstance(payload, dict) and payload.get("error") is not None:
                        detail = extract_error_detail(raw_body, scrubber)
                        raise AgentProblem(
                            words.endpoint_http_failed(name, response.status_code, detail)
                        )
                    parsed_events = _events_from_json_response(
                        payload, is_anthropic=isinstance(reader, AnthropicAnswerReader)
                    )
                    if parsed_events is None:
                        raise AgentProblem(words.endpoint_not_stream(name))
                    for event in parsed_events:
                        for safe_event in stream_filter.feed(event):
                            yield safe_event
                    return
                async for raw_line in response.aiter_lines():
                    for event in reader.line(raw_line):
                        for safe_event in stream_filter.feed(event):
                            yield safe_event
                    if reader.saw_done:
                        break
                for event in reader.flush():
                    for safe_event in stream_filter.feed(event):
                        yield safe_event
        for event in reader.finish():
            for safe_event in stream_filter.feed(event):
                yield safe_event
    except AgentProblem:
        raise
    except Exception as exc:
        _raise_endpoint_error(name, exc, scrubber)


def _endpoint_model(endpoint: RemoteEndpoint, session: SessionSummary) -> str:
    model = session.model_id if session.model_id not in ("", "default") else endpoint.default_model
    if not model or model == "default":
        raise AgentProblem(words.ENDPOINT_NO_MODEL)
    return model


async def stream_endpoint_turn(
    endpoint: RemoteEndpoint,
    api_key: str,
    session: SessionSummary,
    history: list[ChatMessage],
    *,
    scrubber: SecretScrubber,
    preview_ready: bool = False,
    side: tuple[str, str] | None = None,
    nudge: bool = False,
    agreed: Agreed | None = None,
    project_instructions: Instructions | None = None,
) -> AsyncIterator[StreamEvent]:
    """Stream one model response from an OpenAI or Anthropic custom HTTP endpoint."""
    model = _endpoint_model(endpoint, session)
    try:
        if endpoint.protocol == "openai":
            url = endpoint_api_url(endpoint.base_url, "/v1/chat/completions")
            headers = {
                "Accept": "text/event-stream",
                "Authorization": f"Bearer {api_key}",
            }
            body: dict[str, Any] = {
                "model": model,
                "messages": build_openai_messages(
                    session,
                    history,
                    is_vision=True,
                    nudge=nudge,
                    agreed=agreed,
                    project_instructions=project_instructions,
                    scrub=scrubber.scrub,
                ),
                "tools": TOOL_DEFINITIONS,
                "tool_choice": "auto",
                "stream": True,
            }
            reader: AnswerReader | AnthropicAnswerReader = AnswerReader(source=endpoint.name)
        elif endpoint.protocol == "anthropic":
            url = endpoint_api_url(endpoint.base_url, "/v1/messages")
            headers = {
                "Accept": "text/event-stream",
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": ANTHROPIC_VERSION,
            }
            body = build_anthropic_body(
                session,
                history,
                model,
                is_vision=True,
                nudge=nudge,
                agreed=agreed,
                project_instructions=project_instructions,
                scrub=scrubber.scrub,
            )
            reader = AnthropicAnswerReader(source=endpoint.name)
        else:
            raise AgentProblem(words.ENDPOINT_NOT_CONFIGURED)
        if side:
            system, prompt = map(scrubber.scrub, side)
            body = {"model": model, "stream": True, "messages": [{"role": "user", "content": prompt}]}
            if endpoint.protocol == "anthropic":
                body.update(system=system, max_tokens=2048)
            else:
                body["messages"].insert(0, {"role": "system", "content": system})
        elif not preview_ready:
            body["tools"] = [spec for spec in body["tools"]
                             if spec.get("function", spec).get("name") not in PREVIEW_TOOLS]
    except EndpointURLError as exc:
        raise AgentProblem(str(exc)) from None

    stream = _stream_sse_request(
        name=endpoint.name,
        url=url,
        headers=headers,
        body=body,
        reader=reader,
        scrubber=scrubber,
    )
    async with aclosing(stream) as events:  # type: ignore[type-var]
        async for event in events:
            yield event


async def side_answer(endpoint: RemoteEndpoint, session: SessionSummary, system: str, prompt: str) -> str | None:
    try:
        key = await asyncio.to_thread(KeychainStore().get, endpoint.keychain_ref)
        if not key:
            return None
        scrubber = SecretScrubber(key)
        answer = ""
        stream = stream_endpoint_turn(endpoint, key, session, [], scrubber=scrubber, side=(system, prompt))
        async with asyncio.timeout(40), aclosing(stream) as events:
            async for event in events:
                if event.kind == "content_delta" and event.text:
                    answer += event.text
                    if len(answer) >= 32000:
                        break
        return scrubber.scrub(answer[:32000]).strip()
    except Exception:
        return None


async def run_remote_api(
    runner: AgentRunner,
    session: SessionSummary,
    run_id: str,
    endpoint: RemoteEndpoint,
    *,
    keychain: KeychainStore | None = None,
) -> None:
    """Run a custom HTTP endpoint session through the shared tool and approval loop."""
    from ..agent import PreparedTurn

    store = keychain or KeychainStore()
    try:
        api_key = await asyncio.to_thread(store.get, endpoint.keychain_ref)
    except KeychainError as exc:
        raise AgentProblem(str(exc)) from None
    if not api_key:
        raise AgentProblem(words.endpoint_key_missing(endpoint.name))

    scrubber = SecretScrubber(api_key)

    async def prepare_step(
        fresh_session: SessionSummary, history: list[ChatMessage], nudge: bool
    ) -> PreparedTurn:
        agreed = await runner._prepare_agreed(fresh_session)
        project_instructions = await asyncio.to_thread(
            instructions.of_project,
            fresh_session.workspace_path,
            fresh_session.copy_of,
            room=_INSTRUCTIONS_ROOM,
        )
        return PreparedTurn(
            events=lambda: stream_endpoint_turn(
                endpoint,
                api_key,
                fresh_session,
                history,
                scrubber=scrubber,
                preview_ready=runner.preview_ready(fresh_session.id),
                nudge=nudge,
                agreed=agreed,
                project_instructions=project_instructions,
            ),
            status_detail="Thinking",
        )

    await runner.run_tool_loop(
        session.id,
        run_id,
        prepare_step=prepare_step,
        parse_fallback_calls=False,
        sanitize_error=scrubber.scrub,
        scrub_text=scrubber.scrub,
        delta_scrubber_factory=scrubber.delta_scrubber,
    )
