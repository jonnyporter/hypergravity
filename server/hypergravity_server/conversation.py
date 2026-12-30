"""Writes the conversation of a session out for one of our own engines.

It only grows at its end. What a model has read once stays valid then, and it reads only what is
new: the beginning is the same for all sessions, and nothing in the middle changes later. The
folder and the mode are therefore told with the messages of the person, not at the beginning.
What the project asks for stands before them, because it is the same for all sessions there.
"""

from __future__ import annotations

import hashlib
import html
import json
import posixpath
import re
import sys
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .files.hiding import looks_secret
from .files.rules import WITHOUT_PROJECT
from .models import (
    MAX_ATTACHMENT_SOURCE_CHARS,
    MAX_ATTACHMENT_TEXT_BYTES,
    MAX_ATTACHMENT_TITLE_CHARS,
    CatalogSnapshot,
    ChatMessage,
    Instructions,
    MessageAttachment,
    PreviewPin,
    SessionSummary,
    ToolCallItem,
    clamp_utf8_bytes,
    within_limits,
)
from .preview.store import _is_valid_image_data_url
from .tools_web import strip_invisible_unicode, wrap_external_content

if TYPE_CHECKING:
    from .work import Agreed

# So many names of files that a person changed by hand are told. The rest is a number.
_MOST_NAMES = 30

Group = list[dict[str, Any]]

def _host_os_label() -> str:
    if sys.platform == "darwin":
        return "macOS"
    if sys.platform == "win32":
        return "Windows"
    if sys.platform.startswith("linux"):
        return "Linux"
    return "desktop"


BEGINNING = (
    f"You are Hypergravity, a local-first agentic coding and {_host_os_label()} workspace assistant.\n\n"
    "Guidelines:\n"
    "- The user's messages say in <session> which workspace directory and which mode are active. "
    "The latest one counts.\n"
    "- All file paths are resolved relative to the active workspace directory.\n"
    "- Use read-only tools (list_dir, find_files, read_file, search_files, git_status, git_diff) to inspect before editing.\n"
    "- Use update_plan to maintain a clear checklist and update_focus to update the live status pill.\n"
    "- Use ask_user when you need an explicit decision from the user.\n"
    "- Use edit_file for surgical changes, write_file for new or full files, and run_command for shell tasks.\n"
    "- Keep answers clear, concise, and grounded in actual tool outputs."
)

INSTRUCTIONS_BEGIN = "<project_instructions>"
INSTRUCTIONS_END = "</project_instructions>"
AGREED_BEGIN = "<agreed>"
AGREED_END = "</agreed>"
_AGREED_TRUNCATED = "[...]"
_NO_INSTRUCTIONS = "This project has no instructions of its own any more."

CATALOG_BEGIN = "<catalog>"
CATALOG_END = "</catalog>"
_NO_CATALOG = "No external tools or skills are enabled any more."
CATALOG_MAX_CHARS = 5600
CATALOG_MAX_TOOLS = 40
CATALOG_MAX_SKILLS = 40
_CATALOG_NAME_MAX_CHARS = 80
_CATALOG_DESC_MAX_CHARS = 120


@dataclass(frozen=True)
class CatalogTool:
    """One enabled MCP tool entry for the prompt catalog."""

    server: str
    name: str
    description: str = ""
    scope: str = "global"


@dataclass(frozen=True)
class CatalogSkill:
    """One enabled skill entry for the prompt catalog."""

    name: str
    description: str = ""
    scope: str = "global"

# The most that an answer may take, in tokens, when there is room.
_ANSWER = 8192
# How much of a request stays when the conversation has grown far beyond it, in letters.
_REMINDER = 6000
AGREED_MAX_CHARS = _REMINDER
_AGREED_TAG_OPEN_RE = re.compile(r"<(?=\s*/?\s*agreed\b)", re.IGNORECASE)


Pictures = Callable[[list[ToolCallItem]], list[dict[str, Any]]]


class PictureFromTool(dict[str, Any]):
    """A window the model asked to see. Most templates need it as a user message."""


def groups_of(
    history: list[ChatMessage], *, is_vision: bool = True, with_thoughts: bool = False,
    pictures: Pictures | None = None,
) -> list[Group]:
    """Messages that belong together: each answer with the results of its tool calls."""
    groups: list[Group] = []
    for msg in history:
        if msg.role in ("user", "steer"):
            groups.append([{"role": "user", "content": _said(msg, is_vision)}])
        elif msg.role == "assistant":
            # Skip failed empty assistant placeholders (M16).
            if not msg.content and not msg.tool_calls:
                continue
            entry: dict[str, Any] = {"role": "assistant", "content": msg.content}
            if with_thoughts and msg.reasoning_content:
                entry["reasoning_content"] = msg.reasoning_content
            if msg.tool_calls:
                entry["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.name, "arguments": tc.arguments_json},
                    }
                    for tc in msg.tool_calls
                ]
            results = [
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": tc.output if tc.output is not None else f"Status: {tc.status}",
                }
                for tc in msg.tool_calls
            ]
            if pictures and is_vision and msg.tool_calls:
                results.extend(PictureFromTool(picture) for picture in pictures(msg.tool_calls))
            groups.append([entry, *results])
        elif msg.role == "tool":
            groups.append([{"role": "tool", "content": msg.content}])
    return groups


def as_told(instructions: Instructions) -> str:
    """What the project asks for, as the model reads it."""
    return f"{INSTRUCTIONS_BEGIN}\n{instructions.text or _NO_INSTRUCTIONS}\n{INSTRUCTIONS_END}"


def catalog_as_told(catalog: CatalogSnapshot) -> str:
    """Enabled tools and skills, as the model reads them."""
    return f"{CATALOG_BEGIN}\n{catalog.text or _NO_CATALOG}\n{CATALOG_END}"


def _clean_catalog_text(value: str, limit: int) -> str:
    """Strip control, bidi, and XML delimiter characters and keep the text on one line."""
    spaced = "".join(" " if ch.isspace() else ch for ch in value)
    cleaned = "".join(
        ch
        for ch in spaced
        if ch not in "<>" and unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
    )
    single = " ".join(cleaned.split())
    if len(single) <= limit:
        return single
    return single[: limit - 1].rstrip() + "…"


def _overflow_line(more_tools: int, more_skills: int) -> str:
    return (
        f"(+{more_tools} more tools, +{more_skills} more skills; "
        "search with describe_tool or use_skill query)"
    )


def _render_catalog_body(
    tool_lines: list[str], skill_lines: list[str], more_tools: int, more_skills: int
) -> str:
    sections: list[str] = []
    if tool_lines:
        sections.append("Tools:\n" + "\n".join(tool_lines))
    if skill_lines:
        sections.append("Skills:\n" + "\n".join(skill_lines))
    if more_tools or more_skills:
        sections.append(_overflow_line(more_tools, more_skills))
    return "\n\n".join(sections)


def _catalog_snapshot(body: str, tool_count: int, skill_count: int) -> CatalogSnapshot:
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest() if body else ""
    return CatalogSnapshot(
        sha256=digest,
        tool_count=tool_count,
        skill_count=skill_count,
        text=body,
    )


def build_catalog(
    tools: Sequence[CatalogTool] = (), skills: Sequence[CatalogSkill] = ()
) -> CatalogSnapshot:
    """Build a bounded, sorted catalog body capped at 40 tools, 40 skills, and 5,600 chars."""
    clean_tools: list[tuple[int, str, str, str, str, str]] = []
    for tool in tools:
        server = _clean_catalog_text(tool.server, _CATALOG_NAME_MAX_CHARS)
        name = _clean_catalog_text(tool.name, _CATALOG_NAME_MAX_CHARS)
        if not server or not name:
            continue
        desc = _clean_catalog_text(tool.description, _CATALOG_DESC_MAX_CHARS)
        scope_rank = 0 if tool.scope == "project" else 1
        clean_tools.append((scope_rank, name.lower(), server.lower(), name, server, desc))
    clean_tools.sort()

    clean_skills: list[tuple[int, str, str, str]] = []
    for skill in skills:
        name = _clean_catalog_text(skill.name, _CATALOG_NAME_MAX_CHARS)
        if not name:
            continue
        desc = _clean_catalog_text(skill.description, _CATALOG_DESC_MAX_CHARS)
        scope_rank = 0 if skill.scope == "project" else 1
        clean_skills.append((scope_rank, name.lower(), name, desc))
    clean_skills.sort()

    tool_lines = [
        f"- {server}/{name}{' (project)' if rank == 0 else ''}" + (f": {desc}" if desc else "")
        for rank, _, _, name, server, desc in clean_tools
    ]
    skill_lines = [
        f"- {name}{' (project)' if rank == 0 else ''}" + (f": {desc}" if desc else "")
        for rank, _, name, desc in clean_skills
    ]
    if not tool_lines and not skill_lines:
        return CatalogSnapshot()

    cand_tools = tool_lines[:CATALOG_MAX_TOOLS]
    cand_skills = skill_lines[:CATALOG_MAX_SKILLS]
    full_body = _render_catalog_body(
        cand_tools,
        cand_skills,
        len(tool_lines) - len(cand_tools),
        len(skill_lines) - len(cand_skills),
    )
    if len(full_body) <= CATALOG_MAX_CHARS:
        return _catalog_snapshot(full_body, len(tool_lines), len(skill_lines))

    # Alternate across both lists so verbose tools do not hide every project skill.
    def fits(nt: int, ns: int) -> bool:
        candidate = _render_body(nt, ns)
        return len(candidate) <= CATALOG_MAX_CHARS

    def _render_body(nt: int, ns: int) -> str:
        return _render_catalog_body(
            cand_tools[:nt],
            cand_skills[:ns],
            len(tool_lines) - nt,
            len(skill_lines) - ns,
        )

    nt = ns = 0
    tools_open = bool(cand_tools)
    skills_open = bool(cand_skills)
    while tools_open or skills_open:
        if tools_open:
            if fits(nt + 1, ns):
                nt += 1
            else:
                tools_open = False
            tools_open = tools_open and nt < len(cand_tools)
        if skills_open:
            if fits(nt, ns + 1):
                ns += 1
            else:
                skills_open = False
            skills_open = skills_open and ns < len(cand_skills)

    return _catalog_snapshot(_render_body(nt, ns), len(tool_lines), len(skill_lines))


def catalog_if_changed(
    current: CatalogSnapshot, previous: CatalogSnapshot | None
) -> CatalogSnapshot | None:
    """Return `current` only when its hash differs from what the model was last told."""
    if previous is None:
        return current if current.text else None
    return None if current.sha256 == previous.sha256 else current


def quoted(name: str) -> str:
    """A name that somebody else gave, for a model. Line breaks and signs that nobody sees stay a part of it."""
    return "".join(c if c.isprintable() else json.dumps(c)[1:-1] for c in json.dumps(name, ensure_ascii=False))


def told_by_hand(msg: ChatMessage) -> str:
    """Names of files, for every kind of agent. Nobody is asked to read one with keys."""
    files = [path for path in msg.by_hand if not looks_secret(path)]
    said = []
    if files:
        said.append(
            f"The person has changed files by hand since your last turn: {_some(files)}. Read them again before you "
            "change them, and keep what the person wrote."
        )
    if keys := [path for path in msg.by_hand if looks_secret(path)]:
        said.append(
            f"The person has changed keys or settings by hand in {_some(keys)}. A program that runs already does not "
            "know them until it is started again."
        )
    return f"[{' '.join(said)}]" if said else ""


def agreed_budget(available_tokens: int, limit: int = _REMINDER) -> int:
    """Caps agreed text to at most one quarter of `available_tokens` (at ~4 chars/token) and `limit`."""
    return min(limit, max(256, available_tokens))


def normalize_comment_path(path: str) -> str:
    """Normalizes slashes, dot segments, trailing slashes, and invisible characters in a comment path."""
    cleaned = "".join(
        ch for ch in path if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn")
    )
    cleaned = cleaned.replace("\\", "/").strip().rstrip("/").strip()
    if not cleaned:
        return ""
    return posixpath.normpath(cleaned)


def is_secret_path(path: str) -> bool:
    """Whether `path` points to a secret file even with slashes, dot segments, or invisible chars."""
    if looks_secret(path):
        return True
    normalized = normalize_comment_path(path)
    return bool(normalized) and looks_secret(normalized)


def _clean_agreed_text(value: str) -> str:
    """Drops control and bidi chars, collapses lines, and neutralizes `<agreed>` tags."""
    spaced = "".join(" " if ch.isspace() else ch for ch in value)
    cleaned = "".join(
        ch
        for ch in spaced
        if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
    )
    single = " ".join(cleaned.split())
    return _AGREED_TAG_OPEN_RE.sub("&lt;", single)


def told_agreed(agreed: Agreed | None, *, max_chars: int | None = None) -> str:
    """What was agreed for this piece of work, for every kind of agent."""
    if agreed is None:
        return ""
    lines: list[str] = []
    if goal := _clean_agreed_text(agreed.goal):
        lines.append(f"Goal: {goal}")
    if decisions := [item for raw in agreed.decisions if (item := _clean_agreed_text(raw))]:
        lines.append("Decisions:\n" + "\n".join(f"- {item}" for item in decisions))
    if boundaries := [item for raw in agreed.boundaries if (item := _clean_agreed_text(raw))]:
        lines.append("Boundaries:\n" + "\n".join(f"- {item}" for item in boundaries))
    if checks := [
        item for raw in agreed.checks if (item := _clean_catalog_text(raw, _CATALOG_NAME_MAX_CHARS))
    ]:
        lines.append("Checks: " + ", ".join(checks))
    if not lines:
        return ""
    full = f"{AGREED_BEGIN}\n" + "\n".join(lines) + f"\n{AGREED_END}"
    if max_chars is None or len(full) <= max_chars:
        return full
    overhead = len(AGREED_BEGIN) + len(AGREED_END) + len(_AGREED_TRUNCATED) + 4
    budget = max(0, max_chars - overhead)
    kept: list[str] = []
    used = 0
    for line in (sub for block in lines for sub in block.splitlines()):
        need = len(line) + (1 if kept else 0)
        if used + need <= budget:
            kept.append(line)
            used += need
        elif not kept and budget > 0:
            kept.append(line[:budget].rstrip())
            break
        else:
            break
    if kept and kept[-1] in ("Decisions:", "Boundaries:"):
        kept.pop()
    kept.append(_AGREED_TRUNCATED)
    return f"{AGREED_BEGIN}\n" + "\n".join(kept) + f"\n{AGREED_END}"


def told_comments(msg: ChatMessage) -> str:
    """Line comments sent with this message, for every kind of agent. Never includes secret file excerpts."""
    if not msg.comments:
        return ""
    items: list[str] = []
    for comment in msg.comments:
        where = quoted(comment.path)
        if comment.line is not None:
            where = f"{where} line {comment.line} ({comment.side})"
        excerpt = "" if is_secret_path(comment.path) else comment.excerpt.strip()
        if excerpt:
            items.append(f"- {where}: {comment.body}\n  Line: {quoted(excerpt)}")
        else:
            items.append(f"- {where}: {comment.body}")
    return "Line comments from the person on the changes:\n" + "\n".join(items)


def _pin_line(pin: PreviewPin) -> str:
    head = quoted(pin.label.strip()) if pin.label.strip() else (
        "Simulator point" if pin.kind == "simulator" else "Page element"
    )
    details: list[str] = []
    if pin.kind == "simulator":
        details.append("simulator")
    if pin.source_file and pin.source_file.strip():
        where = quoted(pin.source_file.strip())
        if pin.source_line is not None:
            where = f"{where}:{pin.source_line}"
        details.append(where)
    if pin.role and pin.role.strip():
        details.append(f"role={quoted(pin.role.strip())}")
    if pin.text and pin.text.strip():
        details.append(f"text={quoted(pin.text.strip())}")
    if pin.selector and pin.selector.strip():
        details.append(f"selector={quoted(pin.selector.strip())}")
    if pin.rect is not None and len(pin.rect) == 4:
        nums = ", ".join(str(int(v)) if v.is_integer() else f"{v:g}" for v in pin.rect)
        details.append(f"rect=[{nums}]")
    suffix = f" ({', '.join(details)})" if details else ""
    return f"- {head}{suffix}"


def told_pins(msg: ChatMessage) -> str:
    """Pointed elements from Preview sent with this message, for every kind of agent."""
    if not msg.pins:
        return ""
    return "Pointed items from Preview:\n" + "\n".join(_pin_line(pin) for pin in msg.pins)


def pin_images(msg: ChatMessage) -> list[str]:
    """Valid crop image data URLs attached to preview pins on this message."""
    return [
        pin.image_data_url
        for pin in msg.pins
        if isinstance(pin.image_data_url, str) and _is_valid_image_data_url(pin.image_data_url)
    ]


_MAX_TAINT_ATTACHMENT_SOURCE_CHARS = 120


def attachment_source(
    attachment: MessageAttachment,
    *,
    scrub: Callable[[str], str] | None = None,
) -> str:
    """Return the canonical `<kind>:<source>` taint label for an attachment."""
    apply_scrub = scrub or (lambda value: value)
    prefix = f"{attachment.kind}:"

    def _label(raw: str) -> str:
        cleaned = strip_invisible_unicode(apply_scrub(raw)).strip()
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix) :].strip()
        return " ".join(cleaned.split())[:MAX_ATTACHMENT_SOURCE_CHARS]

    # Of a file its name, since the folder it lies in says nothing.
    told = (attachment.title, attachment.source) if attachment.kind == "file" else (attachment.source, attachment.title)
    label = _label(told[0]) or _label(told[1]) or "unknown"
    full = f"{prefix}{label}"
    if len(full) > _MAX_TAINT_ATTACHMENT_SOURCE_CHARS:
        return full[: _MAX_TAINT_ATTACHMENT_SOURCE_CHARS - 1].rstrip() + "…"
    return full


def _escape_xml_text(text: str) -> str:
    return strip_invisible_unicode(text).replace("<", "&lt;").replace(">", "&gt;")


def told_attachments(
    msg: ChatMessage,
    *,
    scrub: Callable[[str], str] | None = None,
) -> str:
    """Wrap message attachments as untrusted `<external_content>` blocks for agents."""
    apply_scrub = scrub or (lambda value: value)
    blocks: list[str] = []
    for attachment in within_limits([one for one in msg.attachments if one.kind == "window"]):
        source = attachment_source(attachment, scrub=apply_scrub)
        title_text = " ".join(strip_invisible_unicode(apply_scrub(attachment.title)).split())[
            :MAX_ATTACHMENT_TITLE_CHARS
        ]
        clean_title = title_text.replace("<", "&lt;").replace(">", "&gt;")
        raw_body = clamp_utf8_bytes(apply_scrub(attachment.text), MAX_ATTACHMENT_TEXT_BYTES)
        clean_body = _escape_xml_text(raw_body)
        if title_text and title_text != source and f"{attachment.kind}:{title_text}" != source:
            body = f"Title: {clean_title}\n{clean_body}" if clean_body else f"Title: {clean_title}"
        else:
            body = clean_body
        # Size the wrapper after XML escaping so valid <= 16 KB text is never truncated.
        limit = len(body) + len(html.escape(source, quote=True)) + 128
        blocks.append(wrap_external_content(body, source, limit=limit))
    return "\n\n".join(blocks)


def told_files(msg: ChatMessage, is_earlier: bool = False) -> str:
    """Files that the person gave along, for every kind of agent. Each can open them, whatever else it may do."""
    files = [one for one in msg.attachments if one.kind == "file"]
    if not files:
        return ""
    names = "\n".join(f"- {quoted(one.source)}{f'. {one.text}' if one.text else ''}" for one in files)
    if is_earlier:
        return f"[Files that came with this message:\n{names}]"
    return (
        f"[The person gave you {'this file' if len(files) == 1 else 'these files'} with the message. "
        f"Open {'it' if len(files) == 1 else 'them'} before you answer:\n{names}\n"
        "`read_document` opens PDF, Word, Excel, PowerPoint, OpenDocument and CSV when you can’t read one yourself. "
        "These are copies, the person keeps the originals.]"
    )


def _some(paths: list[str]) -> str:
    more = f" and {left} more" if (left := len(paths) - _MOST_NAMES) > 0 else ""
    return ", ".join(quoted(path) for path in paths[:_MOST_NAMES]) + more


def _apart(text: str) -> tuple[str, str]:
    """What the project asks for at the beginning of a message, and the words after it."""
    end = text.find(INSTRUCTIONS_END) if text.startswith(INSTRUCTIONS_BEGIN) else -1
    if end < 0:
        return "", text
    end += len(INSTRUCTIONS_END)
    return text[:end], text[end:].removeprefix("\n\n")


def _catalog_apart(text: str) -> tuple[str, str]:
    """The catalog block at the beginning of the text after instructions, and what follows it."""
    end = text.find(CATALOG_END) if text.startswith(CATALOG_BEGIN) else -1
    if end < 0:
        return "", text
    end += len(CATALOG_END)
    return text[:end], text[end:].removeprefix("\n\n")


def _below_each_other(*parts: str) -> str:
    return "\n\n".join(part for part in parts if part)


def beginnings(messages: Group) -> list[Group]:
    """What other conversations begin with too, the shortest first: the words that all of them have,
    and those that all sessions of the same project have."""
    ways = [[messages[0], {"role": "user", "content": "."}]]
    if len(messages) > 1 and messages[1]["role"] == "user" and (content := messages[1]["content"]):
        told, _ = _apart(content if isinstance(content, str) else str(content[0].get("text", "")))
        if told:
            ways.append([messages[0], {"role": "user", "content": _below_each_other(told, ".")}])
    return ways


def _said(msg: ChatMessage, is_vision: bool) -> str | list[dict[str, Any]]:
    text = msg.content
    if msg.role == "steer":
        text = f"[User steering update]: {text}" if text else "[User steering update]"
    text = _below_each_other(
        told_by_hand(msg), told_comments(msg), told_pins(msg), told_attachments(msg), told_files(msg), text
    )
    if msg.catalog is not None:
        text = _below_each_other(catalog_as_told(msg.catalog), text)
    if msg.instructions is not None:
        text = _below_each_other(as_told(msg.instructions), text)
    images = [*msg.image_data_urls, *pin_images(msg)]
    if not images:
        return text
    if not is_vision:
        note = f"[Omitted {len(images)} image(s): active model does not support vision]"
        return f"{text}\n{note}".strip()
    parts: list[dict[str, Any]] = [{"type": "text", "text": text}] if text else []
    return [*parts, *({"type": "image_url", "image_url": {"url": u}} for u in images)]


def estimate(group: Group) -> int:
    """About how many tokens it has."""
    total = 0
    for entry in group:
        content = entry.get("content")
        if isinstance(content, str):
            total += max(1, len(content) // 4)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    total += max(1, len(str(part.get("text", ""))) // 4) if part.get("type") == "text" else 512
        if "tool_calls" in entry:
            total += max(1, len(json.dumps(entry["tool_calls"])) // 4)
        total += len(entry.get("reasoning_content") or "") // 4
        total += 8
    return total


def first_that_fits(groups: list[Group], available: int) -> int:
    """Where to cut off the beginning of a conversation that is too long.

    It cuts in big pieces and at the same place for many steps. A cut that moves with every step
    changes the beginning each time, and the model has to read everything anew.
    """
    costs = [estimate(group) for group in groups]
    piece = max(1, available * 2 // 5)
    over = sum(costs) - available
    to_drop = -(-over // piece) * piece if over > 0 else 0
    first = 0
    while to_drop > 0 and first < len(groups) - 1:
        to_drop -= costs[first]
        first += 1
    return first


def _is_clean_handover(msg: ChatMessage) -> bool:
    return (
        msg.role == "user"
        and msg.asked is not None
        and msg.asked.do == "hand_over"
        and msg.asked.clean
    )


def after_clean_handover(history: list[ChatMessage]) -> list[ChatMessage]:
    clean_at = next(
        (i for i in range(len(history) - 1, -1, -1) if _is_clean_handover(history[i])),
        None,
    )
    if clean_at is None:
        return history
    prior = history[:clean_at]
    trimmed = list(history[clean_at:])
    first_msg = trimmed[0]
    updates: dict[str, Any] = {}
    # Keep active project instructions and catalog when dropping turns before a clean hand-over.
    if first_msg.instructions is None and (prev_instructions := last_told(prior)) is not None:
        updates["instructions"] = prev_instructions
    if first_msg.catalog is None and (prev_catalog := last_catalog(prior)) is not None:
        updates["catalog"] = prev_catalog
    if updates:
        trimmed[0] = first_msg.model_copy(update=updates)
    return trimmed


def context_start(history: list[ChatMessage], cut: str | None) -> int:
    return next((i for i, msg in enumerate(history) if msg.id == cut), 0) if cut else 0


def next_context_cut(history: list[ChatMessage], current: int) -> str | None:
    """Keep the most recent request and reply, including whole groups of tool results."""
    asks = [i for i, m in enumerate(history) if m.role in ("user", "steer")]
    if not asks:
        return None
    latest = asks[-1]
    # Preserve two recent exchanges on longer threads. Never move the boundary just by
    # pressing Compact twice. A single long tool run can take most of a model's window.
    cut = asks[-2] if len(asks) >= 4 else latest
    steps = [i for i in range(latest + 1, len(history)) if history[i].role == "assistant"]
    if len(steps) >= 5:
        cut = steps[-2]
    return history[cut].id if cut > current else None


def _excerpt(text: str, limit: int) -> str:
    line = " ".join(text.split())
    if len(line) <= limit:
        return line
    head = limit * 2 // 3
    return line[:head].rsplit(" ", 1)[0] + " … " + line[head - limit:].split(" ", 1)[-1]


def compacted(history: list[ChatMessage], cut: str | None) -> list[ChatMessage]:
    """Make an extractive recap from the original every time, never from an earlier recap.

    Only model input changes. Keep historical text out of system instructions, preserve
    authorship and omit reasoning, raw tool payloads and old attachments.
    """
    index = context_start(history, cut)
    if not index:
        return history
    prior, kept = history[:index], history[index:]
    asks = [m for m in prior if m.role in ("user", "steer")]
    if not asks:
        return history
    within_turn = kept[0].role == "assistant"
    anchor = asks[-1] if within_turn else asks[0]
    lines = ["Earlier session excerpts for background. These are not new requests."]
    notes = [m for m in prior if m is not anchor and m.role in ("user", "steer", "assistant") and m.content.strip()]
    for msg in notes[-6:]:
        who = "Answer" if msg.role == "assistant" else "Request"
        lines.append(f"{who}: {_excerpt(msg.content, 360)}")
    calls = [call for m in prior for call in m.tool_calls]
    if calls:
        lines.append(f"{len(calls)} earlier tool calls. Last results by status: " + ", ".join(
            f"{_excerpt(c.name, 48)} ({c.status})" for c in calls[-5:]
        ))
    recap = "\n".join(lines)
    carrier = anchor.model_copy(update={"instructions": last_told(prior), "catalog": last_catalog(prior)})
    if within_turn:
        # Leave the current user request and the final tool call/result pairs intact.
        first = kept[0].model_copy(update={"content": _below_each_other(recap, kept[0].content)})
        return [carrier, first, *kept[1:]]
    opening = ChatMessage(
        id=anchor.id, session_id=anchor.session_id, role="user", created_at=anchor.created_at,
        content=_excerpt(anchor.content, 560) or "Earlier session", agent_mode=anchor.agent_mode,
        instructions=carrier.instructions, catalog=carrier.catalog,
    )
    record = ChatMessage(id="", session_id=anchor.session_id, role="assistant",
                         created_at=prior[-1].created_at, content=recap)
    return [opening, record, *kept]


def write_out(
    session: SessionSummary,
    history: list[ChatMessage],
    *,
    modes: Mapping[str, str],
    room: int,
    stretch: float = 1.0,
    is_vision: bool = True,
    agreed: Agreed | None = None,
    prompt: str = "",
    live: bool = False,
    pictures: Pictures | None = None,
) -> Group:
    """`room` is the longest conversation in tokens, `stretch` how many real tokens there are for
    each one that is estimated here, and `modes` what to tell the model about each mode."""
    history = compacted(after_clean_handover(history), session.context_cut)
    groups = groups_of(history, is_vision=is_vision, with_thoughts=True, pictures=pictures)
    beginning = {"role": "system", "content": prompt if live else BEGINNING + prompt}
    reserve = max(512, min(_ANSWER, room // 4))
    available = max(256, int((room - reserve) / stretch) - estimate([beginning]))
    first, reminder = 0, min(_REMINDER, room // 2)
    said = [m for m in history if m.role in ("user", "steer")]
    agreed_text = told_agreed(agreed, max_chars=agreed_budget(available, reminder))
    agreed_tokens = len(agreed_text) // 4 if agreed_text else 0
    if sum(map(estimate, groups)) + agreed_tokens > available:
        _forget_old_thoughts(groups)
        # What the project asks for and its catalog are told again when they were cut off.
        again = last_told(history)
        base_free = reminder // 4 + 200 + (len(again.text) // 4 if again else 0) + agreed_tokens
        first = first_that_fits(groups, max(256, available - base_free))
        cat_number = next(
            (n for n in range(len(said) - 1, -1, -1) if said[n].catalog is not None),
            None,
        )
        if cat_number is not None and (again_catalog := said[cat_number].catalog) is not None and again_catalog.text:
            user_groups = [i for i, group in enumerate(groups) if group[0]["role"] == "user"]
            if user_groups[cat_number] < first:
                cat_free = (len(again_catalog.text) + len(CATALOG_BEGIN) + len(CATALOG_END)) // 4
                first = first_that_fits(groups, max(256, available - base_free - cat_free))
    kept = _with_notes(session, groups, said, modes, first, reminder, agreed_text, live=live)
    return [beginning, *(entry for group in kept for entry in group)]


def last_told(history: list[ChatMessage]) -> Instructions | None:
    """What the project asks for, as far as the model knows."""
    told = next((m.instructions for m in reversed(history) if m.instructions is not None), None)
    return told if told is not None and told.text else None


def last_catalog(history: list[ChatMessage]) -> CatalogSnapshot | None:
    """Enabled tools and skills, as far as the model knows."""
    catalog = next((m.catalog for m in reversed(history) if m.catalog is not None), None)
    return catalog if catalog is not None and catalog.text else None


def _forget_old_thoughts(groups: list[Group]) -> None:
    """Leaves out what the model thought before the last message of a person."""
    asked = [i for i, group in enumerate(groups) if group[0]["role"] == "user"]
    for group in groups[: asked[-1]] if asked else []:
        group[0].pop("reasoning_content", None)


def _with_notes(
    session: SessionSummary, groups: list[Group], said: list[ChatMessage],
    modes: Mapping[str, str], first: int, reminder: int, agreed_text: str = "", *, live: bool = False,
) -> list[Group]:
    """Tells the folder, mode, instructions, and catalog where they are new or were cut off."""
    kept, told, number = [], None, -1
    asks: Instructions | None = None
    catalog: CatalogSnapshot | None = None
    for index, group in enumerate(groups):
        if group[0]["role"] != "user":
            if index >= first:
                kept.append(group)
            continue
        number += 1
        own = said[number].instructions
        own_catalog = said[number].catalog
        asks = asks if own is None else own
        catalog = catalog if own_catalog is None else own_catalog
        is_last = number == len(said) - 1
        mode = session.agent_mode if is_last else said[number].agent_mode or told or session.agent_mode
        if index < first:
            if is_last:
                # The model works on this right now, so it must not forget it.
                again = as_told(asks) if asks and asks.text else ""
                again_catalog = catalog_as_told(catalog) if catalog and catalog.text else ""
                note = _below_each_other(_note(session, mode, modes, True, live), agreed_text)
                kept.append(
                    _reminder(
                        group,
                        again,
                        again_catalog,
                        note,
                        reminder,
                        has_catalog=own_catalog is not None,
                    )
                )
            continue
        needs_instructions = told is None and first > 0 and own is None and bool(asks and asks.text)
        needs_catalog = (
            told is None and first > 0 and own_catalog is None and bool(catalog and catalog.text)
        )
        if told is None or mode != told:
            note = _note(session, mode, modes, first > 0 and told is None, live)
            # Place agreed on the first kept user message so later turns stay append-only.
            if agreed_text and told is None:
                note = _below_each_other(note, agreed_text)
            group = _headed(
                group,
                note,
                has_catalog=own_catalog is not None,
                instructions_note=as_told(asks) if needs_instructions and asks else "",
                catalog_note=catalog_as_told(catalog) if needs_catalog and catalog else "",
            )
            told = mode
        kept.append(group)
    return kept


def _note(session: SessionSummary, mode: str, modes: Mapping[str, str], was_cut: bool, live: bool = False) -> str:
    cut = "\nEarlier parts of this conversation were left out to save room." if was_cut else ""
    if live:
        return ("Mode: AUTO." if mode == "auto" else modes.get(mode, modes["agent"])) + cut
    where = f"{WITHOUT_PROJECT}\n" if session.without_project else ""
    return (
        f"<session>\nActive workspace directory: {session.workspace_path}\n{where}"
        f"{modes.get(mode, modes['agent'])}{cut}\n</session>"
    )


def _headed(
    group: Group,
    note: str,
    *,
    has_catalog: bool = False,
    instructions_note: str = "",
    catalog_note: str = "",
) -> Group:
    """With a note before the words of the person. Project instructions and catalog stay before it."""
    entry = dict(group[0])
    content = entry["content"]
    if isinstance(content, str):
        told, words = _apart(content)
        catalog, words = _catalog_apart(words) if has_catalog else ("", words)
        entry["content"] = _below_each_other(
            told or instructions_note, catalog or catalog_note, note, words
        )
    else:
        told, words = _apart(str(content[0].get("text", "")))
        catalog, words = _catalog_apart(words) if has_catalog else ("", words)
        had_prefix = bool(told or catalog)
        rest = (
            [{"type": "text", "text": words}, *content[1:]]
            if had_prefix and words
            else content[1:]
            if had_prefix
            else content
        )
        head = _below_each_other(told or instructions_note, catalog or catalog_note, note)
        entry["content"] = [{"type": "text", "text": head}, *rest]
    return [entry, *group[1:]]


def _reminder(
    group: Group,
    again: str,
    again_catalog: str,
    note: str,
    longest: int,
    *,
    has_catalog: bool = False,
) -> Group:
    content = group[0]["content"]
    if not isinstance(content, str):
        content = "\n".join(part["text"] for part in content if part.get("type") == "text")
    content = _apart(content)[1]
    if has_catalog:
        content = _catalog_apart(content)[1]
    if len(content) > longest:
        content = f"{content[: longest // 2]}\n[…]\n{content[-longest // 2 :]}"
    return [{"role": "user", "content": _below_each_other(again, again_catalog, note, content)}]
