"""The MLX program without MLX: what it reads, keeps and says, with a model that is a simple rule."""

from __future__ import annotations

import io
import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.localmodels.mlx_worker.drafts import (
    NOTHING,
    Costs,
    Guesser,
    Lookup,
    without_numbers,
)
from hypergravity_server.localmodels.mlx_worker.kept import places
from hypergravity_server.localmodels.mlx_worker.prompt import Piece, Refused, Template, common, fit, shared
from hypergravity_server.localmodels.mlx_worker.wire import Wire
from hypergravity_server.localmodels.mlx_worker.work import Known, Worker


class Chat:
    """Writes a conversation like the template of qwen: thoughts go once the next question comes."""

    source = ""

    def text(self, messages: list[dict[str, Any]], tools: Any, settings: dict[str, Any], answer: bool = True) -> str:
        parts = ["<|im_start|>system\n", messages[0]["content"], *(f"\n{json.dumps(tool)}" for tool in tools), "<|im_end|>\n"]
        last = max((n for n, message in enumerate(messages) if message["role"] == "user"), default=0)
        for n, message in enumerate(messages[1:], 1):
            role, content = message["role"], message["content"]
            if role == "odd":
                raise Refused("This model knows no odd messages.")
            parts.append(f"<|im_start|>{role}\n")
            if role == "assistant" and n > last:
                parts.append(f"<think>\n{message['reasoning_content']}\n</think>\n\n")
            parts.append(content)
            for call in message.get("tool_calls", []):
                given = json.loads(call["function"]["arguments"])
                values = "".join(f"\n<parameter={key}>\n{value}\n</parameter>" for key, value in given.items())
                parts.append(f"\n<tool_call>\n<function={call['function']['name']}>{values}\n</function>\n</tool_call>")
            parts.append("<|im_end|>\n")
        return "".join(parts) + ("<|im_start|>assistant\n<think>\n" if answer else "")


TOOLS = [{
    "type": "function",
    "function": {"name": "read_file", "description": "Reads", "parameters": {
        "type": "object", "properties": {"path": {"type": "string"}},
    }},
}]


class Words:
    """A tokenizer of whole words. The model writes letter by letter, as real ones do at times."""

    def __init__(self) -> None:
        self.known: dict[str, int] = {}
        self.texts: list[str] = []

    def number(self, text: str) -> int:
        if text not in self.known:
            self.known[text] = len(self.texts)
            self.texts.append(text)
        return self.known[text]

    def encode(self, text: str) -> list[int]:
        return [self.number(part) for part in re.findall(r"<\|\w+\|>|\w+|\W", text)]

    def letters(self, text: str) -> list[int]:
        return [self.number(part) for part in re.findall(r"<\|\w+\|>|(?s:.)", text)]

    def text(self, tokens: list[int]) -> str:
        return "".join(self.texts[token] for token in tokens)

    def reader(self) -> Callable[[int], str]:
        return lambda token: self.texts[token]


class Mark:
    bytes = 10

    def __init__(self, tokens: list[int]) -> None:
        self.tokens, self.length, self.back = list(tokens), len(tokens), 0


class State:
    """What was read. `sums_up` is for models that can go back only to a mark."""

    def __init__(self, sums_up: bool) -> None:
        self.tokens: list[int] = []
        self.sums_up = self.needs_marks = sums_up
        self.back = 0 if sums_up else 1 << 40
        self.bytes = 100

    @property
    def length(self) -> int:
        return len(self.tokens)

    def can_go_back_to(self, length: int) -> bool:
        return length == self.length or length < self.length and not self.sums_up

    def go_back_to(self, length: int) -> None:
        assert self.can_go_back_to(length)
        del self.tokens[length:]

    def mark(self) -> Mark:
        return Mark(self.tokens)

    def return_to(self, mark: Mark) -> None:
        self.tokens = list(mark.tokens)

    def branch(self, mark: Mark, at: int) -> State:
        other = State(self.sums_up)
        other.return_to(mark)
        other.go_back_to(at)
        return other

    def write(self, file: Path, notes: dict[str, str], marks: list[Mark]) -> None:
        file.write_text(json.dumps([notes, [mark.tokens for mark in marks]]))

    def read(self, file: Path) -> tuple[dict[str, str], list[Mark]]:
        notes, marks = json.loads(file.read_text())
        self.tokens = list(marks[-1])
        return notes, [Mark(tokens) for tokens in marks]


class Rule:
    """A model that answers by a rule from the whole text it has read."""

    helper_most = 0

    def __init__(self, words: Words, rule: Callable[[str], str], sums_up: bool) -> None:
        self.words, self.rule, self.sums_up = words, rule, sums_up
        # How many tokens it had to read, for each answer or each look ahead.
        self.reads: list[int] = []
        self.each: Callable[[], None] = lambda: None

    def fresh(self) -> State:
        return State(self.sums_up)

    def read(self, state: State, tokens: list[int], told: Callable[[int], None]) -> str:
        for done in range(0, len(tokens), 50):
            self.each()
            told(done)
            state.tokens += tokens[done : done + 50]
        self.reads[-1] += len(tokens)
        return self.words.text(state.tokens)

    def write(self, state: State, first: str, how: Any) -> Any:
        rule, words, each = self.rule, self.words, self.each

        class Writing:
            guessed = steps = 0

            def run(self) -> Iterator[list[int]]:
                tokens = words.letters(rule(first))[: how.most]
                for n, token in enumerate(tokens):
                    each()
                    if how.stopped():
                        return
                    if n:
                        state.tokens.append(tokens[n - 1])
                    yield [token]

        return Writing()


class Bench:
    def __init__(self, rule: Callable[[str], str], *, sums_up: bool = False, context: int = 5000) -> None:
        self.words, self.said = Words(), io.StringIO()
        self.wire = Wire(io.StringIO(""), self.said)
        assert self.wire.next() is None
        self.brain = Rule(self.words, rule, sums_up)
        ends = frozenset([self.words.number("<|im_end|>")])
        known = Known(Chat(), "qwen", ends)  # type: ignore[arg-type]
        self.worker = Worker(self.brain, self.words, known, self.wire, context=context)
        self._count = 0

    def do(self, order: dict[str, Any]) -> list[dict[str, Any]]:
        self._count += 1
        self.brain.reads.append(0)
        at = self.said.tell()
        self.worker.do({"id": self._count, "conversation": "one", **order})
        self.said.seek(at)
        events = [json.loads(line) for line in self.said]
        assert all(event["id"] == self._count for event in events)
        return events

    def count(self, text: str) -> int:
        return len(self.words.encode(text))

    def answer(self, messages: list[dict[str, Any]], **more: Any) -> list[dict[str, Any]]:
        return self.do({"do": "answer", "messages": messages, "tools": TOOLS, **more})


def message_of(events: list[dict[str, Any]]) -> dict[str, Any]:
    """The answer as the app would keep it, and send it with the next question."""
    def joined(kind: str) -> str:
        return "".join(event["text"] for event in events if event["event"] == kind)

    calls = [event for event in events if event["event"] == "call"]
    message: dict[str, Any] = {"role": "assistant", "content": joined("text"), "reasoning_content": joined("thought")}
    if calls:
        message["tool_calls"] = [
            {"id": "x", "type": "function", "function": {"name": call["name"], "arguments": "".join(
                event["text"] for event in events if event["event"] == "arguments" and event["index"] == call["index"]
            )}}
            for call in calls
        ]
    return message


def helpful(text: str) -> str:
    """Reads two files, then answers."""
    seen = text.rsplit("<|im_start|>user", 1)[1].count("<|im_start|>tool")
    if seen < 2:
        path = f"src/file {seen}.py"
        return f"I need file {seen}.\n</think>\n\n<tool_call>\n<function=read_file>\n<parameter=path>\n{path}\n</parameter>\n</function>\n</tool_call><|im_end|>"
    return "Now I know.\n</think>\n\nAll is well.<|im_end|>"


BEGIN = "<|im_start|>assistant\n<think>\n"
SYSTEM = {"role": "system", "content": "You help. " * 30}


@pytest.mark.parametrize("sums_up", [False, True])
def test_a_whole_run_reads_nothing_twice(sums_up: bool) -> None:
    bench = Bench(helpful, sums_up=sums_up)
    messages = [SYSTEM, {"role": "user", "content": "Is all well?"}]
    for number in range(2):
        events = bench.answer(messages)
        reply = message_of(events)
        assert reply["reasoning_content"] == f"I need file {number}."
        assert json.loads(reply["tool_calls"][0]["function"]["arguments"]) == {"path": f"src/file {number}.py"}
        assert events[-1]["why"] == "stop"
        output = f"line {number}\n" * 20
        messages += [reply, {"role": "tool", "content": output}]
        if number:
            assert events[-1]["read"] == bench.brain.reads[-1] == news
        # Only the last mark of the answer, the file, and the beginning of the next answer.
        news = bench.count(f"<|im_end|>\n<|im_start|>tool\n{output}<|im_end|>\n{BEGIN}")
    events = bench.answer(messages)
    assert message_of(events)["content"] == "All is well." and bench.brain.reads[-1] == news
    messages += [message_of(events), {"role": "user", "content": "And now?"}]

    # Now the template leaves out all the thoughts, so everything after the question is new.
    bench.answer(messages)
    text = Chat().text(messages, TOOLS, {})
    assert bench.words.text(bench.worker._kept.talks["one"].tokens).startswith(text)
    changed = bench.count(text[text.index("<|im_start|>assistant") :])
    assert bench.brain.reads[-1] == (changed if sums_up else changed - 3)


@pytest.mark.parametrize("sums_up", [False, True])
def test_a_new_session_shares_the_beginning(sums_up: bool) -> None:
    bench = Bench(helpful, sums_up=sums_up)
    bench.answer([SYSTEM, {"role": "user", "content": "Is all well?"}])
    whole = bench.brain.reads[-1]
    events = bench.answer([SYSTEM, {"role": "user", "content": "Something else"}], conversation="two")
    assert bench.brain.reads[-1] == bench.count(f"Something else<|im_end|>\n{BEGIN}") < whole / 5
    assert set(events[-1]["held"]) == {"one", "two"}
    # The first one is as it was.
    bench.answer([SYSTEM, {"role": "user", "content": "Is all well?"}])
    assert bench.brain.reads[-1] == (bench.count(BEGIN) if sums_up else 1)
    events = bench.do({"do": "forget", "conversation": "two"})
    assert set(events[-1]["held"]) == {"one"}


@pytest.mark.parametrize("sums_up", [False, True])
def test_reading_ahead(sums_up: bool) -> None:
    bench = Bench(helpful, sums_up=sums_up)
    messages = [SYSTEM, {"role": "user", "content": "Is all well?"}]
    reply = message_of(bench.answer(messages))
    lines = [f"line {n} of a long file\n" for n in range(30)]
    messages += [reply, {"role": "tool", "content": "".join(lines[:20])}]
    bench.do({"do": "ahead", "messages": messages, "tools": TOOLS})
    messages[-1] = {"role": "tool", "content": "".join(lines)}
    events = bench.answer(messages)
    # It had read all but the last line, which could have gone on.
    assert bench.brain.reads[-1] == bench.count("".join(lines[19:]) + f"<|im_end|>\n{BEGIN}")

    # And what comes before a question that nobody has asked yet.
    messages += [message_of(events), {"role": "user", "content": "."}]
    bench.do({"do": "ahead", "messages": messages, "tools": TOOLS})
    messages[-1] = {"role": "user", "content": "What next?"}
    bench.answer(messages)
    assert bench.brain.reads[-1] == bench.count(f"What next?<|im_end|>\n{BEGIN}")


def test_the_shared_beginning_from_the_disk(tmp_path: Path) -> None:
    file = tmp_path / "kept"
    first = Bench(helpful, sums_up=True)
    first.do({"do": "ahead", "messages": [SYSTEM, {"role": "user", "content": "."}], "tools": TOOLS})
    assert first.do({"do": "save", "file": str(file)})[-1]["why"] == "stop"
    assert first.do({"do": "save", "file": str(file), "conversation": "none"})[-1]["why"] == "missing"

    second = Bench(helpful, sums_up=True)
    second.words = second.brain.words = second.worker._tokens = first.words
    second.worker._kept._encode = first.words.encode
    assert second.do({"do": "restore", "file": str(file), "conversation": "shared"})[-1]["why"] == "stop"
    second.answer([SYSTEM, {"role": "user", "content": "Is all well?"}])
    assert second.brain.reads[-1] == second.count(f"Is all well?<|im_end|>\n{BEGIN}")
    (tmp_path / "bad").write_text("nothing")
    assert second.do({"do": "restore", "file": str(tmp_path / "bad")})[-1]["why"] == "missing"


def test_stopping() -> None:
    bench = Bench(helpful)
    messages = [SYSTEM, {"role": "user", "content": "Is all well? " * 40}]

    def after(count: int) -> Callable[[], None]:
        left = iter(range(count))

        def each() -> None:
            if next(left, None) is None:
                bench.wire._stopped.add(bench._count)

        return each

    bench.brain.each = after(3)
    events = bench.answer(messages)
    assert events[-1]["why"] == "stopped" and not any(event["event"] == "thought" for event in events)
    bench.brain.each = after(60)
    events = bench.answer(messages)
    assert events[-1]["why"] == "stopped" and events[-1]["written"] > 5
    bench.brain.each = lambda: None
    messages += [message_of(events), {"role": "user", "content": "Go on"}]
    assert bench.answer(messages)[-1]["why"] == "stop"


def test_what_does_not_work() -> None:
    bench = Bench(helpful, context=400)
    events = bench.answer([SYSTEM, {"role": "user", "content": "word " * 400}])
    assert events[-1]["why"] == "too_long" and events[-1]["used"] > 800
    events = bench.answer([SYSTEM, {"role": "odd", "content": "word"}])
    assert events[-1]["why"] == "refused" and "odd messages" in events[-1]["text"]
    events = bench.answer([SYSTEM, {"role": "user", "content": "word"}], longest=5)
    assert events[-1]["why"] == "length" and events[-1]["written"] == 5


# --- The parts ---


def test_pieces_keep_their_tokens() -> None:
    words = Words()
    old = [Piece(words.encode("one two "), "one two "), Piece(words.letters("three"), "three")]
    same = fit(old, "one two three four", words.encode)
    assert same[:2] == old and same[2].text == " four"
    other = fit(old, "one two thrice", words.encode, cuts=[8, 100])
    assert [piece.text for piece in other] == ["one two ", "thrice"]
    assert shared([1, 2, 3], [1, 2, 4]) == 2 and shared([1], [1, 2]) == 1 and shared([], [1]) == 0
    assert common("abc", "abd") == 2 and common("abc", "abcd") == 3 and common("x", "y") == 0


def test_places_to_stop_at() -> None:
    assert places(0, 30, (10, 0, 40), 100) == [10, 30]
    assert places(0, 1000, (), 300) == [300, 600, 1000]
    assert places(5, 5, (5,), 300) == [5]


def test_the_template_is_run_like_everywhere() -> None:
    pytest.importorskip("jinja2")
    template = Template("{% for m in messages %}{{ m.content | tojson }}{% if m.last %}{% break %}{% endif %}{% endfor %}{{ bos_token }}{{ extra }}", {"bos_token": "<s>"})
    text = template.text([{"content": "\u00fc<", "last": 1}, {"content": 2}], None, {"extra": 1})
    assert text == '"\u00fc<"<s>1'
    with pytest.raises(Refused, match="no"):
        Template("{{ raise_exception('no') }}", {}).text([], None, {})
    with pytest.raises(Refused):
        Template("{{ messages.pop() }}", {}).text([{"role": "user", "content": ""}], None, {})


def test_looking_things_up() -> None:
    lookup = Lookup()
    lookup.add([*range(100, 200), 1, 2, 3])
    lookup.begin([1, 2, 3])
    assert lookup.guess(4) == ([], 0)
    lookup.said([110, 111, 112])
    assert lookup.guess(4)[0] == [113, 114, 115, 116]
    # A changed word, and it goes on behind it.
    lookup.said([113, 114, 7])
    lookup.said([116])
    assert lookup.guess(3)[0] == [117, 118, 119]
    # At the end of a text there is nothing more to say.
    lookup.said([197, 198, 199])
    assert lookup.guess(3)[0] == [1, 2, 3]


def test_a_file_that_is_about_to_be_written() -> None:
    lookup = Lookup()
    lookup.add([1, 2, 3])
    lookup.begin([1, 2, 3])
    lookup.follow([50, 51, 52, 53, 54])
    assert lookup.guess(3)[0] == [50, 51, 52]
    lookup.said([50, 51])
    assert lookup.guess(9)[0] == [52, 53, 54]
    # The hint comes a little late.
    lookup.said([60, 61])
    lookup.follow([60, 61, 62, 63])
    assert lookup.guess(9)[0] == [62, 63]


def test_guessing_only_where_it_pays() -> None:
    lookup, costs = Lookup(), Costs()
    lookup.add([*range(100, 200)])
    lookup.begin([])
    lookup.said([*range(110, 140)])
    guesser = Guesser(lookup, costs)
    plan = guesser.plan(100)
    assert plan.source == "text" and plan.count > 8 and plan.tokens[0] == 140
    assert guesser.plan(2).count <= 2
    assert Guesser(lookup, costs, on=False).plan(100) is NOTHING
    # Its guesses are wrong all the time.
    for _ in range(60):
        if (plan := guesser.plan(100)) is NOTHING:
            break
        guesser.learn(plan, 0, 0.06)
    assert guesser.plan(100) is NOTHING


def test_the_helper_rests_where_it_is_of_no_use() -> None:
    guesser = Guesser(Lookup(), Costs(), 15)
    assert guesser.plan(100).source == "helper"
    for _ in range(100):
        plan = guesser.plan(100)
        guesser.learn(plan, 0, 0.06)
    tried = sum(guesser.plan(100) is not NOTHING for _ in range(200))
    assert 0 < tried < 12
    # It is tried now and then, and comes back when it is right again.
    for _ in range(2000):
        plan = guesser.plan(100)
        guesser.learn(plan, plan.count, 0.06)
    assert guesser.plan(100).count > 4


def test_line_numbers_go() -> None:
    text = "\n".join(f"{n}: line {n}" for n in range(1, 9))
    assert without_numbers(text) == "\n".join(f"line {n}" for n in range(1, 9))
    assert without_numbers("no\nnumbers\nin\nthis\nfile\n") == ""


def test_orders_and_stops() -> None:
    lines = [
        {"do": "answer", "id": 1}, {"do": "hint", "conversation": "a", "path": "x.py", "text": "x = 1\n"},
        {"do": "stop", "id": 1},
    ]
    wire = Wire(io.StringIO("".join(json.dumps(line) + "\n" for line in lines) + "nonsense\n"), io.StringIO())
    order = wire.next()
    assert order and order["id"] == 1 and wire.next() is None
    assert wire.stopped(order) and wire.hints == {"a": ("x.py", "x = 1\n")}
