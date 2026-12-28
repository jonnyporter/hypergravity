"""What the program does with each order: it reads a conversation, writes the answer, and keeps
what it has read for the next one."""

from __future__ import annotations

import json
import re
import shutil
import time
from collections.abc import Callable, Generator, Iterable
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol

from .drafts import Costs, Guesser, Lookup, ProjectIndex, ProjectMatcher
from .kept import Kept, Talk, places
from .prompt import Message, Piece, Refused, Said, Template, Unreadable, common, shared, whole, without_pictures
from .prose import Prose
from .speech import Speech, end_thought
from .speech.check import valid
from .speech.stream import parameters
from .wire import Wire

# Marks while a long text is read, so that a conversation can also be shortened in the middle.
_EVERY = 8192
_SENTENCE = re.compile(r'\w[.?!。？！]["”]?\s*$')

Order = dict[str, Any]


class Stopped(Exception):
    """Somebody wanted it to stop in the middle of reading."""


class BadCall(Refused):
    """The answer was invalid. The prompt itself was accepted."""


class Tokens(Protocol):
    def encode(self, text: str) -> list[int]: ...
    def reader(self) -> Callable[[int], str]:
        """Turns tokens into text, one after another. A letter may need several of them."""


class Brain(Protocol):
    """The model. `machine.Machine`, or a simple rule in tests."""

    helper_most: int
    # `pictures.Eyes`, if it can see.
    eyes: Any

    def fresh(self) -> Any: ...
    def read(self, state: Any, tokens: list[int], told: Callable[[int], None]) -> Any: ...
    def write(self, state: Any, first: Any, how: How) -> Writing: ...
    def measure(self, state: Any, tokens: list[int], halt: Callable[[], bool]) -> list[tuple[int, float, float]]: ...
    def rest(self) -> None: ...


class Rules(Protocol):
    """What may stand in the calls of an answer. `grammar.Grammar`."""

    def take(self, token: int) -> bool: ...
    def allowed(self) -> Any: ...
    def certain(self, most: int) -> list[int]: ...


def _asked(messages: list[Message]) -> str:
    """What the person said last."""
    content = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
    if isinstance(content, list):
        return " ".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return str(content or "")


class Writing(Protocol):
    guessed: int
    steps: int

    def run(self) -> Generator[list[int], None, None]: ...


@dataclass(frozen=True)
class How:
    """How an answer is to be written."""

    guesser: Guesser
    ends: frozenset[int]
    most: int
    stopped: Callable[[], bool]
    temperature: float = 0.0
    top_p: float = 1.0
    top_k: int = 0
    seed: int = 0
    rules: Rules | None = None


@dataclass(frozen=True)
class Known:
    """What the files of a model say about it."""

    template: Template
    style: str
    ends: frozenset[int]
    top_p: float = 1.0
    top_k: int = 0
    # Makes them for these tools and the first words of an answer.
    rules: Callable[[list[dict[str, Any]], str], Rules] | None = None


@dataclass(frozen=True)
class Opened:
    """A conversation that is to go on, back at the last place that is still the same."""

    talk: Talk
    tokens: list[int]
    # Places in it, in tokens, where another conversation or the next step may go on differently.
    forks: tuple[int, ...]
    # The first words of the answer, which the template has written.
    begun: str = ""


class Worker:
    def __init__(
        self, brain: Brain, tokens: Tokens, known: Known, wire: Wire, *, context: int, marks: int = 4
    ) -> None:
        self._brain, self._tokens, self._known, self._wire = brain, tokens, known, wire
        self._context, self._marks = context, marks
        self._eyes = brain.eyes
        self._kept = Kept(brain.fresh, self._encode)
        self._costs = Costs(mixture=getattr(brain, "mixture", False))
        self._project_indexes: dict[str, ProjectIndex] = {}

        self._orders: dict[str, Callable[[Order], dict[str, Any]]] = {
            "answer": self._answer, "ahead": self._ahead, "save": self._save, "restore": self._restore,
            "forget": self._forget,
        }

    def run(self) -> None:
        while (order := self._wire.next(self._brain.rest)) is not None:
            waiting_for_picture = self.do(order)
            if order["do"] == "answer" and not waiting_for_picture and not self._costs.measured and not self._wire.waiting():
                self._measure(order)

    def do(self, order: Order) -> bool:
        """True while waiting for a picture. Measuring a step then can hold up its arrival."""
        try:
            if self._wire.stopped(order):
                raise Stopped
            if "messages" in order:
                look = self._eyes.look if self._eyes else without_pictures
                order = {**order, "messages": look(order["messages"])}
            end = self._orders[order["do"]](order)
        except Stopped:
            end = {"why": "stopped"}
        except Unreadable:
            end = {"why": "unreadable"}
        except Refused as why:
            end = {"why": "refused", "text": str(why)}
            if isinstance(why, BadCall):
                end["invalid_call"] = True
        expects_picture = end.pop("expects_picture", False)
        self._wire.say(order, event="end", held=self._kept.sizes(), **end)
        if expects_picture and self._eyes:
            self._eyes.prepare()
            return True
        return False

    def _measure(self, order: Order) -> None:
        """How long steps take with this model on this Mac. A matter of seconds, and any order comes first."""
        talk = self._kept.talks.get(order["conversation"])
        if talk is not None:
            tokens = talk.tokens[: talk.state.length]
            # The writer can only repeat words, never picture positions.
            if any(token < 0 for token in tokens[-max(Costs.SIZES):]):
                return
            self._costs.take(self._brain.measure(talk.state, tokens, self._wire.waiting))

    # --- Orders ---

    def _answer(self, order: Order) -> dict[str, Any]:
        opened = self._open(order)
        talk, tokens = opened.talk, opened.tokens
        if len(tokens) >= self._context:
            return {"why": "too_long", "used": len(tokens)}
        kept, began = talk.state.length, time.monotonic()
        if order["messages"][-1]["role"] == "user":
            talk.turn = max([fork for fork in opened.forks if self._needs_mark(opened, fork)], default=len(tokens))
        first = self._read(order, opened, lambda: self._wire.stopped(order))
        talk.remember(self._marks)
        self._look_into(talk, tokens, kept, order["messages"])
        project_matcher = self._project_matcher(order.get("project"), tokens)
        halfway = time.monotonic()

        room, tools = self._context - len(tokens), order.get("tools")
        how = How(
            Guesser(
                talk.lookup,
                self._costs,
                self._brain.helper_most,
                on=order.get("guess", True),
                project=project_matcher,
            ),
            self._known.ends, min(room, order.get("longest") or room), lambda: self._wire.stopped(order),
            order.get("temperature", 0.0), self._known.top_p, self._known.top_k, order.get("seed", 0),
            self._known.rules(tools, opened.begun) if self._known.rules and tools else None,
        )
        result = self._write(order, opened, how, first)
        return {
            **result, "kept": kept, "read": len(tokens) - kept, "read_seconds": round(halfway - began, 3),
            "write_seconds": round(time.monotonic() - halfway, 3),
        }

    def _write(self, order: Order, opened: Opened, how: How, first: Any) -> dict[str, Any]:
        talk = opened.talk
        tools = order.get("tools")
        speech, reader = Speech(self._known.style, tools, opened.begun), self._tokens.reader()
        schemas = parameters(tools)
        said = Said()
        written, whole = Piece([], "", said), 0
        talk.pieces.append(written)

        # Files and commands have live previews. Hold structured arguments
        # until checked, and keep subsequent calls in their original order.
        shown = 0
        prose, asked = Prose(""), _asked(order["messages"])
        limit = order.get("thought_limit", 0)
        close = end_thought(self._known.style)
        # With app tools, let the model finish its own sentence before closing the thought.
        finish_sentence = bool(limit and "app_do" in schemas)
        until = 0

        def say(kind: str, text: str) -> None:
            if text:
                setattr(said, kind, getattr(said, kind) + text)
                self._wire.say(order, event=kind, text=text)

        def tell(events: Iterable[tuple[Any, ...]]) -> bool:
            """True when generation should break here, before the rest of a speculative step."""
            nonlocal shown, prose, until
            for kind, *rest in events:
                if kind != prose.kind and prose.kind:
                    say(prose.kind, prose.flush())
                    prose = Prose("")
                if kind == "call":
                    index, name = rest
                    if name not in schemas:
                        raise BadCall("The model asked for an unknown tool.")  # words: draft
                    said.calls.append([name, ""])
                    props = schemas[name].get("properties", {})
                    text_only = all(p.get("type") == "string" and "enum" not in p for p in props.values())
                    if index == shown and (text_only or how.rules and name == "run_command"):
                        self._wire.say(order, event="call", index=index, name=name)
                        shown += 1
                elif kind == "arguments":
                    index, part = rest
                    said.calls[index][1] += part
                    if index < shown:
                        self._wire.say(order, event="arguments", index=index, text=part)
                else:
                    if not prose.kind:
                        prose = Prose(kind, asked)
                        if kind == "thought" and limit and not resumed:
                            until = len(written.tokens) - 1 + limit
                    say(kind, prose.feed(rest[0]))
                    if prose.cut:
                        # The parser may also have kept space or part of a mark.
                        end = written.text.rfind(rest[0]) + len(rest[0])
                        written.text = written.text[:end - prose.cut]
                        return True
                    # Stop on a complete thought token, never inside a mark or a call.
                    if (
                        kind == "thought" and until and whole >= until and not finish_sentence
                        and written.text.rstrip().endswith(rest[0])
                        and whole + len(self._tokens.encode(close)) < how.most
                    ):
                        say(kind, prose.flush())
                        return True
            return False

        guessed = steps = count = 0
        resumed = False
        try:
            while True:
                cut = False
                writing = self._brain.write(talk.state, first, how)
                with closing(writing.run()) as chunks:
                    for new in chunks:
                        count += len(new)
                        for token in new:
                            written.tokens.append(token)
                            if text := reader(token):
                                # Look ahead one token so a decimal point cannot end a sentence.
                                if (finish_sentence and until and whole >= until and prose.kind == "thought"
                                        and (text[0].isspace() or written.text[-1].isspace())
                                        and _SENTENCE.search(written.text[-32:])
                                        and whole + len(self._tokens.encode(close)) < how.most):
                                    del written.tokens[whole:]
                                    say("thought", prose.flush())
                                    cut = True
                                    break
                                written.text += text
                                whole = len(written.tokens)
                                if token not in how.ends and tell(speech.feed(text)):
                                    cut = True
                                    break
                        if cut:
                            break
                        self._take_hint(order, talk)
                guessed += writing.guessed
                steps += writing.steps
                if not cut and not tell(speech.end(cut=how.stopped())):
                    say(prose.kind, prose.flush())
                    ended = bool(written.tokens) and written.tokens[-1] in how.ends
                    break

                if how.stopped():
                    raise Stopped
                again = None
                if prose.kind == "thought" and not resumed:
                    kept = self._tokens.encode(written.text) if prose.cut else written.tokens
                    again = self._resume(order, opened, how, written, kept, close)
                if again is None:
                    self._forget(order)
                    note = "I started repeating myself, so I stopped."  # words: draft
                    say("text", ("\n\n" if said.text else "") + note)
                    ended = True
                    break
                first, how = again
                resumed, whole, until = True, len(written.tokens), 0
                prose, reader = Prose(""), self._tokens.reader()
                speech.feed(close)

            if said.calls and not how.stopped():
                if not ended or any(not valid(raw, schemas[name]) for name, raw in said.calls):
                    raise BadCall("The model could not complete a valid tool call.")  # words: draft
                for index, (name, raw) in enumerate(said.calls[shown:], shown):
                    self._wire.say(order, event="call", index=index, name=name)
                    self._wire.say(order, event="arguments", index=index, text=raw)
            return {
                "why": "stop" if ended else "stopped" if how.stopped() else "length",
                "written": count, "guessed": guessed, "steps": steps,
                "expects_picture": ended and any(name == "app_picture" for name, _ in said.calls),
            }
        except (Refused, Stopped):
            # A rejected token can leave a speculative step ahead of the text.
            self._forget(order)
            raise
        finally:
            talk.looked = len(opened.tokens) + len(written.tokens)
            # Half a letter at the end has no text, and so it is not there.
            del written.tokens[whole:]

    def _resume(
        self, order: Order, opened: Opened, how: How, written: Piece, kept: list[int], close: str,
    ) -> tuple[Any, How] | None:
        """Keep just the useful thought in the model's memory and its guesses, then read its ending."""
        talk, tools = opened.talk, order.get("tools")
        ending = self._tokens.encode(close)
        if len(kept) + len(ending) >= how.most:
            return None
        talk.go_back(*talk.reach(len(opened.tokens) + shared(written.tokens, kept)))
        written.tokens = kept + ending
        written.text += close
        tokens = opened.tokens + written.tokens
        talk.lookup, talk.looked, talk.files = Lookup(), 0, set()
        self._look_into(talk, tokens, 0, order["messages"])
        first = self._read(order, Opened(talk, tokens, ()), how.stopped)
        return first, replace(
            how, most=how.most - len(written.tokens),
            guesser=Guesser(talk.lookup, self._costs, self._brain.helper_most, on=order.get("guess", True)),
            rules=self._known.rules(tools, close) if self._known.rules and tools else None,
        )

    def _ahead(self, order: Order) -> dict[str, Any]:
        """Reads what is sure to come, while nobody waits for anything."""
        opened = self._open_ahead(order)
        if opened.talk.state.length < len(opened.tokens) < self._context:
            self._read(order, opened, lambda: self._wire.waiting() or self._wire.stopped(order))
            opened.talk.remember(self._marks)
        return {"why": "stop"}

    def _save(self, order: Order) -> dict[str, Any]:
        talk = self._kept.talks.get(order["conversation"])
        if talk is None or not talk.state.length:
            return {"why": "missing"}
        talk.remember(self._marks)
        marks = [m for m in talk.marks if m.length == talk.turn or m in talk.marks[-2:]] or [talk.state.mark()]
        pieces = [[piece.tokens, piece.text, piece.said and vars(piece.said)] for piece in talk.pieces]
        notes = {
            "pieces": json.dumps(pieces, separators=(",", ":"), ensure_ascii=False),
            "turn": str(talk.turn), "costs": json.dumps(self._costs.measured),
        }
        file = Path(order["file"])
        parts = Path(order["parts"]) if "parts" in order else None

        def check() -> None:
            if self._wire.stopped(order):
                raise Stopped

        try:
            if parts is not None and getattr(talk.state, "supports_parts", False):
                talk.state.write(file, notes, marks, parts=parts, have=order.get("have") or (), check=check)
            else:
                check()
                talk.state.write(file, notes, marks)
        except Stopped:
            file.unlink(missing_ok=True)
            if parts is not None:
                shutil.rmtree(parts, ignore_errors=True)
            raise
        except (OSError, RuntimeError):
            file.unlink(missing_ok=True)
            if parts is not None:
                shutil.rmtree(parts, ignore_errors=True)
            return {"why": "missing"}
        return {"why": "stop"}

    def _restore(self, order: Order) -> dict[str, Any]:
        name, state = order["conversation"], self._brain.fresh()

        def check() -> None:
            if self._wire.stopped(order):
                raise Stopped

        try:
            if "parts" in order and getattr(state, "supports_parts", False):
                notes, marks = state.read(Path(order["file"]), parts=Path(order["parts"]), check=check)
            else:
                check()
                notes, marks = state.read(Path(order["file"]))
            check()
            pieces = [
                Piece(tokens, text, Said(**said) if said else None)
                for tokens, text, said in json.loads(notes["pieces"])
            ]
            turn = int(notes["turn"])
            if not self._costs.measured:
                self._costs.take(json.loads(notes.get("costs", "[]")))
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            return {"why": "missing"}
        self._kept.talks[name] = Talk(name, state, pieces, marks if state.needs_marks else [], turn)
        return {"why": "stop"}

    def _forget(self, order: Order) -> dict[str, Any]:
        self._kept.talks.pop(order["conversation"], None)
        return {"why": "stop"}

    # --- Reading ---

    def _open(self, order: Order) -> Opened:
        messages = order["messages"]
        text = self._text(order, messages, answer=True)
        cuts = self._beginnings(order, text)
        # A fork can replace the last request. Keep the answer before it, including the
        # template's closing tokens, for models that can only branch at saved marks.
        if len(messages) > 2 and messages[-1]["role"] == "user" and isinstance(messages[-1].get("content"), str):
            other = [*messages[:-1], {**messages[-1], "content": "\u2060"}]
            try:
                cuts.append(common(text, self._text(order, other)))
            except Refused:
                pass
        cuts.append(common(text, self._text(order, messages)))
        return self._back_to(order, text, cuts, text[cuts[-1] :])

    def _open_ahead(self, order: Order) -> Opened:
        """More may come at the end of the last message, or something else instead of it."""
        *before, last = order["messages"]
        text = self._text(order, order["messages"])
        content = last.get("content")
        # Where its words begin, and how far they stay the same when more words come.
        begins, end = (
            common(text, self._text(order, [*before, {**last, "content": other}]))
            for other in (("\u2060", f"{content}\u2060") if isinstance(content, str) else ("\u2060", "\u2060"))
        )
        # A word at the end may become a longer one, and then it has other tokens. So does a line
        # break. A new line that begins with a word is a safe place.
        lines = [found.end() for found in _NEW_LINE.finditer(text, begins, end)]
        cuts = [*self._beginnings(order, text), begins]
        return self._back_to(order, text[: max([*cuts, *lines])], cuts)

    def _back_to(self, order: Order, text: str, cuts: list[int], begun: str = "") -> Opened:
        messages = order["messages"]

        def find(piece: Piece, at: int) -> Piece | None:
            """An answer of ours, as the template writes it. Now and then it has other spaces."""
            assert piece.said
            for n in range(len(messages) - 1, -1, -1):
                if not piece.said.is_in(messages[n]):
                    continue
                start, end = (common(text, self._text(order, messages[:m])) for m in (n, n + 1))
                # The mark at its end belongs to it, white space behind that does not.
                mark = self._tokens.reader()(piece.tokens[-1])
                end = text.rfind(mark, at, end) + len(mark)
                if start <= at < end and piece.said.thought.strip() in text[at:end]:
                    return Piece(piece.tokens, text[at:end], piece.said)
            return None

        talk = self._kept.open(order["conversation"], text, cuts, find, order.get("spare", ()), order.get("room"))
        return Opened(talk, talk.tokens, _in_tokens(talk.pieces, cuts), begun)

    def _text(self, order: Order, messages: list[Message], answer: bool = False) -> str:
        return self._known.template.text(messages, order.get("tools"), order.get("settings") or {}, answer)

    def _beginnings(self, order: Order, text: str) -> list[int]:
        """How much of it stands in other conversations too: the instructions and the tools, and
        what the project asks for. In place of a question each of these has a dot at its end."""
        found = []
        for *before, last in order.get("begins", ()):
            try:
                one, other = (
                    self._text(order, [*before, {**last, "content": last["content"][:-1] + word}]) for word in "ab"
                )
            except Refused:
                continue
            size = common(one, other)
            if text.startswith(one[:size]):
                found.append(size)
        return found

    def _needs_mark(self, opened: Opened, fork: int) -> bool:
        """Close to the end the mark there is enough, when one can go back a little from it."""
        return len(opened.tokens) - fork > opened.talk.state.back

    def _read(self, order: Order, opened: Opened, halt: Callable[[], bool]) -> Any:
        """Reads what is new, and gives back what the model thinks comes next."""
        talk, total = opened.talk, len(opened.tokens)
        kept, began, said, first = talk.state.length, time.monotonic(), 0.0, None
        forks = [fork for fork in opened.forks if self._needs_mark(opened, fork)]
        for stop in places(kept, total, forks, _EVERY):
            start, stop = talk.state.length, whole(opened.tokens, stop)
            if start == stop:
                continue
            part = opened.tokens[start:stop]
            picture = self._eyes is not None and min(part) < 0

            def told(done: int, start: int = start) -> None:
                nonlocal said
                if halt():
                    raise Stopped
                if time.monotonic() - said > 0.2:
                    said = time.monotonic()
                    self._wire.say(
                        order, event="reading", kept=kept, done=start + done, total=total,
                        seconds=round(said - began, 3), picture=picture,
                    )

            if picture:
                # The first picture also brings the vision weights into memory.
                said = 0.0
                told(0)
            first = self._brain.read(talk.state, part, told)
            if stop != total:
                talk.remember(self._marks)
        return first

    # --- Small things ---

    def _encode(self, text: str) -> list[int]:
        return self._eyes.encode(text, self._tokens.encode) if self._eyes else self._tokens.encode(text)

    def _look_into(self, talk: Talk, tokens: list[int], kept: int, messages: list[Message]) -> None:
        """What the answer may repeat: all that was said, and files as they would look inside a call."""
        if len(talk.lookup) > 6 * self._context or self._costs.mixture and not len(talk.lookup):
            talk.lookup, talk.looked, talk.files = Lookup(pairs=self._costs.mixture), 0, set()
        talk.lookup.add(tokens[min(talk.looked, kept) :], apart=kept < talk.looked)
        talk.looked = len(tokens)
        for message in messages if self._known.style in _ESCAPED else ():
            content = message.get("content")
            several = message["role"] == "tool" and isinstance(content, str) and "\n" in content
            if several and (mark := hash(content)) not in talk.files:
                talk.files.add(mark)
                talk.lookup.add(self._tokens.encode(self._as_written(content)), apart=True)
        talk.lookup.begin(tokens[-32:])

    def _project_matcher(self, project: Any, tokens: list[int]) -> ProjectMatcher | None:
        if not isinstance(project, str) or not project:
            return None
        incoming = self._wire.projects.pop(project, None)
        if incoming is not None:
            self._project_indexes.pop(project, None)
            if incoming:
                self._project_indexes[project] = ProjectIndex.build(incoming, self._tokens.encode)
                while len(self._project_indexes) > 2:
                    self._project_indexes.pop(next(iter(self._project_indexes)))
        index = self._project_indexes.get(project)
        if index is None or not len(index):
            return None
        matcher = index.matcher()
        matcher.begin(tokens[-32:])
        return matcher

    def _take_hint(self, order: Order, talk: Talk) -> None:
        hint = self._wire.hints.pop(order["conversation"], None)
        if hint is not None:
            talk.lookup.follow(self._tokens.encode(self._as_written(hint[1])))

    def _as_written(self, text: str) -> str:
        """How the text of a file looks inside a call of this family."""
        return json.dumps(text, ensure_ascii=False)[1:-1] if self._known.style in _ESCAPED else text


# Families that write the arguments of a call as JSON. In the others a file stands there as it is.
_ESCAPED = ("json", "inkling", "harmony", "mistral", "kimi", "plain")
_NEW_LINE = re.compile(r"\n(?=\w)")


def _in_tokens(pieces: list[Piece], places: list[int]) -> tuple[int, ...]:
    """These places in the text, counted in tokens, as far as a piece begins or ends there."""
    found, at, count = [0] * len(places), 0, 0
    for piece in pieces:
        at += len(piece.text)
        count += len(piece.tokens)
        found = [count if place == at else old for place, old in zip(places, found, strict=True)]
    return tuple(found)


def main(options: dict[str, Any]) -> None:
    wire = Wire()
    from .model import load

    brain, tokens, known = load(options, lambda share: wire.say(event="loading", share=round(share, 3)))
    wire.say(event="ready", template=known.template.source)
    Worker(brain, tokens, known, wire, context=options["context"], marks=options.get("marks", 4)).run()
