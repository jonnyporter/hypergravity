"""From a conversation to tokens, the way the model's own template writes it."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

Message = dict[str, Any]

# For a model that can't see. The app writes the same, where it knows that before.
NO_PICTURE = "[Omitted 1 image(s): active model does not support vision]"
# Stands in the text where a picture is, until its name comes there.
_PICTURE = "\ue000\ue002\ue001"


# The tokens of a picture are numbers below zero, see `pictures`: which one it is times this, and
# the place in it. No family gives more tokens to one. Minus one is a gap in `drafts`.
PLACES = 1 << 16
FIRST = 2


class Refused(ValueError):
    """The template does not accept this conversation. The text is its own."""


class Unreadable(ValueError):
    """Not a picture, or one of a kind that can't be opened here."""


class Template:
    """A chat template, run like the common libraries run it, without importing them."""

    def __init__(self, source: str, marks: dict[str, str], picture: str = "") -> None:
        """`picture` is what this template writes for one."""
        import jinja2
        import jinja2.ext
        import jinja2.sandbox

        class Generation(jinja2.ext.Extension):
            """`{% generation %}` marks what a model wrote, for training. Here it changes nothing."""

            tags = {"generation"}

            def parse(self, parser: Any) -> Any:
                line = next(parser.stream).lineno
                inside = parser.parse_statements(("name:endgeneration",), drop_needle=True)
                return jinja2.nodes.Scope(inside, lineno=line)

        room = jinja2.sandbox.ImmutableSandboxedEnvironment(
            trim_blocks=True, lstrip_blocks=True, extensions=[Generation, jinja2.ext.loopcontrols]
        )

        def refuse(why: str) -> None:
            raise Refused(why)

        def as_json(value: Any, ensure_ascii: bool = False, indent: Any = None, separators: Any = None, sort_keys: bool = False) -> str:
            return json.dumps(value, ensure_ascii=ensure_ascii, indent=indent, separators=separators, sort_keys=sort_keys)

        room.filters["tojson"] = as_json
        room.globals |= {"raise_exception": refuse, "strftime_now": lambda form: datetime.now().strftime(form)}
        self._wrong = jinja2.TemplateError
        self._template = room.from_string(source.replace(picture, _PICTURE) if picture else source)
        self._marks = marks
        self.source = source

    def text(self, messages: list[Message], tools: list[dict[str, Any]] | None, settings: dict[str, Any], answer: bool = True) -> str:
        try:
            text = self._template.render(
                messages=[ready(message) for message in messages], tools=tools or None, documents=None,
                add_generation_prompt=answer, **self._marks, **settings,
            )
        except (self._wrong, TypeError, KeyError, AttributeError) as why:
            raise Refused(str(why)) from why
        before, *after = text.split(_PICTURE)
        names = _names(messages)
        if len(names) != len(after):
            raise Refused("It has no place for a picture there.")
        return before + "".join(f"\ue000{name}\ue001{part}" for name, part in zip(names, after, strict=True))


def _names(messages: list[Message]) -> list[str]:
    """Of all pictures, in their order. `pictures.Eyes.look` has given them."""
    return [
        part["name"] for message in messages if isinstance(message.get("content"), list)
        for part in message["content"] if isinstance(part, dict) and part.get("type") == "image"
    ]


def ready(message: Message) -> Message:
    """Templates want the arguments of old calls as an object, not as JSON in a string."""
    if not message.get("tool_calls"):
        return message
    calls = []
    for call in message["tool_calls"]:
        function = call["function"]
        given = _as_object(function.get("arguments") or "{}")
        if not isinstance(given, dict):
            given = {"": given}
        calls.append({**call, "function": {**function, "arguments": given}})
    return {**message, "tool_calls": calls}


def without_pictures(messages: list[Message]) -> list[Message]:
    """For a model that has no eyes."""
    def told(part: Any) -> Any:
        return {"type": "text", "text": NO_PICTURE} if isinstance(part, dict) and part.get("type") == "image_url" else part

    return [
        {**message, "content": [told(part) for part in message["content"]]}
        if isinstance(message.get("content"), list) else message for message in messages
    ]


def whole(tokens: Sequence[int], place: int) -> int:
    """This place, or where the picture begins that it is in the middle of."""
    return place - (-tokens[place] - FIRST) % PLACES if place < len(tokens) and tokens[place] < 0 else place


@dataclass
class Piece:
    """Some tokens that a model has read or written, and how the template writes them."""

    tokens: list[int]
    text: str
    # For an answer: what it said.
    said: Said | None = None


@dataclass
class Said:
    """An answer in its parts, as the app got them."""

    thought: str = ""
    text: str = ""
    # Name and arguments of each call.
    calls: list[list[str]] = field(default_factory=list)

    def is_in(self, message: Message) -> bool:
        """Whether this old message is the same answer. White space does not count."""
        if message.get("role") != "assistant" or (message.get("content") or "").strip() != self.text.strip():
            return False
        calls = [call["function"] for call in message.get("tool_calls") or []]
        return len(calls) == len(self.calls) and all(
            call["name"] == name and _as_object(call["arguments"]) == _as_object(arguments)
            for call, (name, arguments) in zip(calls, self.calls, strict=True)
        )


def _as_object(arguments: Any) -> Any:
    if not isinstance(arguments, str):
        return arguments
    try:
        return json.loads(arguments or "{}")
    except ValueError:
        return arguments


def fit(
    pieces: list[Piece], text: str, encode: Callable[[str], list[int]], cuts: Iterable[int] = (),
    find: Callable[[Piece, int], Piece | None] = lambda piece, at: None,
) -> list[Piece]:
    """The tokens of `text`, with the old tokens wherever the old text still stands.

    A model does not always write a word with the tokens a tokenizer would choose. Read again they
    would be other tokens, and everything after them would have to be read again too. So a piece
    keeps its tokens as long as its whole text is there. `find` looks for an answer that the
    template writes a little differently than the model did. New text is cut at `cuts`, so that
    these places can be come back to.
    """
    same: list[Piece] = []
    at = 0
    for piece in pieces:
        if not text.startswith(piece.text, at):
            found = find(piece, at) if piece.said else None
            if found is None:
                break
            piece = found
        same.append(piece)
        at += len(piece.text)
    for cut in [*sorted(c for c in cuts if at < c < len(text)), len(text)]:
        if cut > at:
            same.append(Piece(encode(text[at:cut]), text[at:cut]))
            at = cut
    return same


def shared(old: list[int], new: list[int]) -> int:
    """How many tokens at the beginning are the same."""
    size = min(len(old), len(new))
    if old[:size] == new[:size]:
        return size
    low, high = 0, size
    while high - low > 1:  # old[:low] is the same, old[:high] is not
        middle = (low + high) // 2
        if old[low:middle] == new[low:middle]:
            low = middle
        else:
            high = middle
    return low


def common(one: str, other: str) -> int:
    """How many characters at the beginning are the same."""
    size = min(len(one), len(other))
    if one[:size] == other[:size]:
        return size
    low, high = 0, size
    while high - low > 1:
        middle = (low + high) // 2
        if one[low:middle] == other[low:middle]:
            low = middle
        else:
            high = middle
    return low
