"""The tests. Each engine gets the same messages, the same tools and temperature 0.

Every conversation starts with a line of its own, so that no engine can have read it before. Where
a test is about what an engine kept, the first part of the test lets it read that.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol

from hypergravity_server.conversation import BEGINNING, as_told
from hypergravity_server.models import Instructions
from hypergravity_server.tools import TOOL_DEFINITIONS as TOOLS

import texts
from answer import Answer

Messages = list[dict[str, Any]]
Result = tuple[str, Answer, dict[str, Any]]


class Tested(Protocol):
    family: str

    async def ask(self, messages: Messages, tools: list[dict[str, Any]] | None, longest: int, name: str) -> Answer: ...

    async def pause(self) -> None:
        """Takes the model out of memory, as after some minutes without work."""

    async def wake(self) -> None:
        """Puts it back, with whatever the engine kept."""


def system(run: str, more: str = "") -> dict[str, Any]:
    """Short thinking, so that the tests see how fast it writes what was asked for."""
    return {"role": "system", "content": (
        f"Session {run}.\nReasoning strength: 8.\n\n"
        "You are a careful programmer who works in a workspace with tools. Paths are relative to the workspace. "
        "Do exactly what is asked, without extra steps, and keep explanations short." + more
    )}


def user(text: str) -> dict[str, Any]:
    return {"role": "user", "content": text}


def result(answer: Answer, text: str) -> Messages:
    """What a tool gave back, or the same as a message where the model called none."""
    if not answer.calls:
        return [user(f"Output:\n{text}")]
    first, *others = answer.calls
    return [
        {"role": "tool", "tool_call_id": first["id"], "content": text},
        *({"role": "tool", "tool_call_id": c["id"], "content": "Done."} for c in others),
    ]


# --- A: reading --------------------------------------------------------------------------------


async def reading(engine: Tested, run: str, turn: int) -> AsyncIterator[Result]:
    talk = [system(run), user(texts.code(engine.family, 8000, turn) + "\n\nWhat is the first class in this code? One word.")]
    yield "A read 8K", await engine.ask(talk, None, 12, f"a{run}"), {}


# --- B: writing new code -----------------------------------------------------------------------

_NEW = (
    "Write a new module `interval_map.py`: a class that maps half-open intervals of integers to values, with "
    "`set(start, end, value)`, `get(point)`, `delete(start, end)` and iteration in order. Type hints and short "
    "docstrings. Only the code.",
    "Write a new module `retry.py`: a decorator for async functions that tries again with growing pauses and "
    "jitter, a limit of tries and of time, a list of exceptions to catch, and a callback before each pause. Type "
    "hints and short docstrings. Only the code.",
    "Write a new module `ledger.py`: a small double-entry ledger on sqlite3 with accounts, transactions of several "
    "lines that must add up to zero, balances at a date, and an export to CSV. Type hints and short docstrings. "
    "Only the code.",
)


async def writing(engine: Tested, run: str, turn: int) -> AsyncIterator[Result]:
    for name, tokens in (("B write after 2K", 2000), ("B write after 16K", 16000)):
        talk = [
            system(f"{run}-{tokens}"),
            user(f"Some code of the project, for its style:\n\n{texts.code(engine.family, tokens, turn + 3)}\n\n{_NEW[turn % 3]}"),
        ]
        yield name, await engine.ask(talk, None, 400, f"b{run}{tokens}"), {}


# --- C and D: a file it knows, with a small change -----------------------------------------------

_CHANGES = (
    ("TopologicalSorter", "DependencySorter", "Rename the class `TopologicalSorter` to `DependencySorter` everywhere."),
    ("ZipAppError", "ArchiveError", "Rename the exception `ZipAppError` to `ArchiveError` everywhere."),
    ("get_token", "next_token", "Rename the method `get_token` to `next_token` everywhere."),
)


def _changed(turn: int) -> tuple[str, str, str]:
    """The file, what was asked for, and how it should look afterwards."""
    old, new, wish = _CHANGES[turn % 3]
    text = texts.file(texts.SMALL[turn % 3])
    return text, wish, text.replace(old, new)


def _same_lines(got: str, wanted: str) -> float:
    """The share of the wanted lines that are there, in order."""
    lines, at, found = got.splitlines(), 0, 0
    for line in (wish := wanted.splitlines()):
        try:
            at = lines.index(line, at) + 1
            found += 1
        except ValueError:
            continue
    return round(found / max(1, len(wish)), 3)


async def giving_back(engine: Tested, run: str, turn: int) -> AsyncIterator[Result]:
    text, wish, wanted = _changed(turn)
    name = texts.SMALL[turn % 3]
    talk = [system(run), user(f"This is {name}:\n\n```python\n{text}```\n\n{wish} Give back the whole file in one block of code, and nothing else.")]
    answer = await engine.ask(talk, None, 6000, f"c{run}")
    yield "C give back a file", answer, {"right": _same_lines(answer.text, wanted)}


async def calling(engine: Tested, run: str, turn: int) -> AsyncIterator[Result]:
    """It has just read the file with a tool. Only the two tools it needs are there, or it may edit instead."""
    text, wish, wanted = _changed(turn)
    name = texts.SMALL[turn % 3]
    tools = [tool for tool in TOOLS if tool["function"]["name"] in ("read_file", "write_file")]
    looked = {"id": "call_1", "type": "function", "function": {
        "name": "read_file", "arguments": json.dumps({"path": name}),
    }}
    talk = [
        system(run), user(f"{wish} It is all in `{name}`. Read the file, then write the whole changed file with `write_file`."),
        {"role": "assistant", "content": "", "tool_calls": [looked]},
        {"role": "tool", "tool_call_id": "call_1", "content": texts.numbered(name, 1, text.count("\n") + 1)},
    ]
    answer = await engine.ask(talk, tools, 6000, f"d{run}")
    given = max((c["arguments"] for c in answer.calls), key=len, default="")
    yield "D the same as a call", answer, {"right": _same_lines(_argument(given, "content"), wanted)}


def _argument(arguments: str, name: str) -> str:
    try:
        return str(json.loads(arguments).get(name, ""))
    except (ValueError, AttributeError):
        return ""


# --- A, E, F: a long conversation, its next step, and a pause -------------------------------------


async def long_talk(engine: Tested, run: str, turn: int) -> AsyncIterator[Result]:
    name, small = f"e{run}", texts.SMALL[turn % 3]
    talk: Messages = [system(run), user(
        f"{texts.code(engine.family, 29000, turn)}\n\nThat was the code so far. Now read lines 1 to 125 of "
        f"`{small}` with `read_file`."
    )]
    answer = await engine.ask(talk, TOOLS, 400, name)
    yield "A read 30K", answer, {}
    talk += [answer.message(), *result(answer, texts.numbered(small, 1, 125))]
    answer = await engine.ask(talk, TOOLS, 60, name)
    yield "E next step after 30K", answer, {}
    talk += [answer.message(), *result(answer, "Done."), user("Thanks. Say only the word yes.")]
    await engine.pause()
    began = time.monotonic()
    await engine.wake()
    loaded = time.monotonic() - began
    answer = await engine.ask(talk, TOOLS, 20, name)
    answer.first, answer.seconds = answer.first + loaded, answer.seconds + loaded
    yield "F after a pause, 30K", answer, {"loading": round(loaded, 2)}


# --- G: a new session with the same instructions --------------------------------------------------


def instructions(family: str) -> str:
    """With the tools about 6,000 tokens that all sessions of a project share."""
    return "\n\nThe rules of this project, with an example of its style:\n\n" + texts.code(family, 4200, 6)


async def new_session(engine: Tested, run: str, turn: int) -> AsyncIterator[Result]:
    shared = system(run, instructions(engine.family))
    first = await engine.ask([shared, user("Which language is the example written in? One word.")], TOOLS, 30, f"g{run}1")
    yield "G instructions, first time", first, {}
    second = await engine.ask([shared, user("How many functions does the example have? One number.")], TOOLS, 30, f"g{run}2")
    yield "G new session", second, {}
    await engine.pause()
    await engine.wake()
    third = await engine.ask([shared, user("Is the example easy to read? Yes or no.")], TOOLS, 30, f"g{run}3")
    yield "G new session after a pause", third, {}


# --- P: what a project asks for in its AGENTS.md ---------------------------------------------------


async def project(engine: Tested, run: str, turn: int) -> AsyncIterator[Result]:
    """The app tells it before the first words of the person, so it is the same in all sessions of
    a project. With the tools and the words that all projects share it is about 6,000 tokens."""
    def session(rules: int, question: str) -> Messages:
        asks = Instructions(files=["AGENTS.md"], text=f"# AGENTS.md\n\n{texts.code(engine.family, 4400, rules)}")
        where = "<session>\nActive workspace directory: /work/graphs\n</session>"
        return [{"role": "system", "content": f"{BEGINNING}\n\nSession {run}."}, user(f"{as_told(asks)}\n\n{where}\n\n{question}")]

    first = await engine.ask(session(7, "Which language is the example written in? One word."), TOOLS, 30, f"p{run}1")
    yield "P first session of a project", first, {}
    second = await engine.ask(session(7, "How many functions does the example have? One number."), TOOLS, 30, f"p{run}2")
    yield "P second session of a project", second, {}
    third = await engine.ask(session(8, "Is the example easy to read? Yes or no."), TOOLS, 30, f"p{run}3")
    yield "P session of another project", third, {}


def all_tests() -> dict[str, Callable[[Tested, str, int], AsyncIterator[Result]]]:
    from agent_run import agent_run

    return {
        "read": reading, "write": writing, "file": giving_back, "call": calling,
        "long": long_talk, "new": new_session, "project": project, "run": agent_run,
    }
