"""Writes the conversation of a session out for one of our own engines.

It only grows at its end. What a model has read once stays valid then, and it reads only what is
new: the beginning is the same for all sessions, and nothing in the middle changes later. The
folder and the mode are therefore told with the messages of the person, not at the beginning.
What the project asks for stands before them, because it is the same for all sessions there.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from .files.hiding import looks_secret
from .models import ChatMessage, Instructions, SessionSummary

# So many names of files that a person changed by hand are told. The rest is a number.
_MOST_NAMES = 30

Group = list[dict[str, Any]]

BEGINNING = (
    "You are Hypergravity, a local-first agentic coding and macOS workspace assistant.\n\n"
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
_NO_INSTRUCTIONS = "This project has no instructions of its own any more."

# The most that an answer may take, in tokens, when there is room.
_ANSWER = 8192
# How much of a request stays when the conversation has grown far beyond it, in letters.
_REMINDER = 6000


def groups_of(
    history: list[ChatMessage], *, is_vision: bool = True, with_thoughts: bool = False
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
            groups.append([entry, *results])
        elif msg.role == "tool":
            groups.append([{"role": "tool", "content": msg.content}])
    return groups


def as_told(instructions: Instructions) -> str:
    """What the project asks for, as the model reads it."""
    return f"{INSTRUCTIONS_BEGIN}\n{instructions.text or _NO_INSTRUCTIONS}\n{INSTRUCTIONS_END}"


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
    text = _below_each_other(told_by_hand(msg), text)
    if msg.instructions is not None:
        text = _below_each_other(as_told(msg.instructions), text)
    if not msg.image_data_urls:
        return text
    if not is_vision:
        note = f"[Omitted {len(msg.image_data_urls)} image(s): active model does not support vision]"
        return f"{text}\n{note}".strip()
    parts: list[dict[str, Any]] = [{"type": "text", "text": text}] if text else []
    return [*parts, *({"type": "image_url", "image_url": {"url": u}} for u in msg.image_data_urls)]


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


def write_out(
    session: SessionSummary,
    history: list[ChatMessage],
    *,
    modes: Mapping[str, str],
    room: int,
    stretch: float = 1.0,
    is_vision: bool = True,
) -> Group:
    """`room` is the longest conversation in tokens, `stretch` how many real tokens there are for
    each one that is estimated here, and `modes` what to tell the model about each mode."""
    groups = groups_of(history, is_vision=is_vision, with_thoughts=True)
    beginning = {"role": "system", "content": BEGINNING}
    reserve = max(512, min(_ANSWER, room // 4))
    available = max(256, int((room - reserve) / stretch) - estimate([beginning]))
    first, reminder = 0, min(_REMINDER, room // 2)
    said = [m for m in history if m.role in ("user", "steer")]
    if sum(map(estimate, groups)) > available:
        _forget_old_thoughts(groups)
        # What the project asks for is told again when it was cut off.
        again = last_told(history)
        kept_free = reminder // 4 + 200 + (len(again.text) // 4 if again else 0)
        first = first_that_fits(groups, max(256, available - kept_free))
    kept = _with_notes(session, groups, said, modes, first, reminder)
    return [beginning, *(entry for group in kept for entry in group)]


def last_told(history: list[ChatMessage]) -> Instructions | None:
    """What the project asks for, as far as the model knows."""
    told = next((m.instructions for m in reversed(history) if m.instructions is not None), None)
    return told if told is not None and told.text else None


def _forget_old_thoughts(groups: list[Group]) -> None:
    """Leaves out what the model thought before the last message of a person."""
    asked = [i for i, group in enumerate(groups) if group[0]["role"] == "user"]
    for group in groups[: asked[-1]] if asked else []:
        group[0].pop("reasoning_content", None)


def _with_notes(
    session: SessionSummary, groups: list[Group], said: list[ChatMessage],
    modes: Mapping[str, str], first: int, reminder: int,
) -> list[Group]:
    """Tells the folder and the mode where they are new, and what was asked if that was cut off."""
    kept, told, number = [], None, -1
    asks: Instructions | None = None
    for index, group in enumerate(groups):
        if group[0]["role"] != "user":
            if index >= first:
                kept.append(group)
            continue
        number += 1
        own = said[number].instructions
        asks = asks if own is None else own
        is_last = number == len(said) - 1
        mode = session.agent_mode if is_last else said[number].agent_mode or told or session.agent_mode
        if index < first:
            if is_last:
                # The model works on this right now, so it must not forget it.
                again = as_told(asks) if asks and asks.text else ""
                kept.append(_reminder(group, again, _note(session, mode, modes, True), reminder))
            continue
        if told is None and first > 0 and own is None and asks and asks.text:
            group = _headed(group, as_told(asks))
        if told is None or mode != told:
            group = _headed(group, _note(session, mode, modes, first > 0 and told is None))
            told = mode
        kept.append(group)
    return kept


def _note(session: SessionSummary, mode: str, modes: Mapping[str, str], was_cut: bool) -> str:
    cut = "\nEarlier parts of this conversation were left out to save room." if was_cut else ""
    return (
        f"<session>\nActive workspace directory: {session.workspace_path}\n"
        f"{modes.get(mode, modes['agent'])}{cut}\n</session>"
    )


def _headed(group: Group, note: str) -> Group:
    """With a note before the words of the person. What the project asks for stays before that."""
    entry = dict(group[0])
    content = entry["content"]
    if isinstance(content, str):
        told, words = _apart(content)
        entry["content"] = _below_each_other(told, note, words)
    else:
        told, words = _apart(str(content[0].get("text", "")))
        rest = [{"type": "text", "text": words}, *content[1:]] if told and words else content[1:] if told else content
        entry["content"] = [{"type": "text", "text": _below_each_other(told, note)}, *rest]
    return [entry, *group[1:]]


def _reminder(group: Group, again: str, note: str, longest: int) -> Group:
    content = group[0]["content"]
    if not isinstance(content, str):
        content = "\n".join(part["text"] for part in content if part.get("type") == "text")
    content = _apart(content)[1]
    if len(content) > longest:
        content = f"{content[: longest // 2]}\n[…]\n{content[-longest // 2 :]}"
    return [{"role": "user", "content": _below_each_other(again, note, content)}]
