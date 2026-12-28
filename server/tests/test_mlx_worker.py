"""The MLX program without MLX: what it reads, keeps and says, with a model that is a simple rule."""

from __future__ import annotations

import io
import json
import os
import random
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.conversation import as_told, beginnings
from hypergravity_server.localmodels.mlx_worker import wire as wires
from hypergravity_server.localmodels.mlx_worker.drafts import (
    NOTHING,
    Costs,
    Guesser,
    Lookup,
    ProjectIndex,
)
from hypergravity_server.localmodels.mlx_worker.kept import places
from hypergravity_server.localmodels.mlx_worker.prompt import Piece, Refused, Template, common, fit, shared
from hypergravity_server.localmodels.mlx_worker.wire import Wire
from hypergravity_server.localmodels.mlx_worker.work import Known, Opened, Worker, _asked
from hypergravity_server.models import Instructions
from support.fake_mlx import Chat, Rule, Words

TOOLS = [{
    "type": "function",
    "function": {"name": "read_file", "description": "Reads", "parameters": {
        "type": "object", "properties": {"path": {"type": "string"}},
    }},
}]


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
        if "messages" in order:
            order = {"begins": beginnings(order["messages"]), **order}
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


def test_picture_progress_precedes_the_first_vision_layer() -> None:
    bench = Bench(helpful)
    talk = bench.worker._kept.open("one", "A window")
    bench.worker._eyes = object()
    tokens = [*talk.tokens, -2, -3]

    def before_reading() -> None:
        first = json.loads(bench.said.getvalue())
        assert first["event"] == "reading" and first["picture"] and first["done"] == 0

    bench.brain.each = before_reading
    bench.worker._read({}, Opened(talk, tokens, ()), lambda: False)
    bench.brain.each = lambda: None
    bench.worker._read({}, Opened(talk, [*tokens, 0], ()), lambda: False)
    assert not json.loads(bench.said.getvalue().splitlines()[-1])["picture"]
    talk.pieces = [Piece([*tokens, 0], "A window")]
    bench.worker._measure({"conversation": "one"})
    assert not bench.brain.measured


def test_prepare_for_a_picture_only_when_the_model_asks_for_one() -> None:
    class Eyes:
        ready = False

        def prepare(self) -> None:
            self.ready = True

    bench = Bench(lambda _: "OK.</think>\n\nOK.<|im_end|>")
    eyes = Eyes()
    bench.worker._eyes = eyes
    bench.worker._eyes.look = lambda messages: messages
    bench.worker._eyes.encode = lambda text, encode: encode(text)
    asked = [SYSTEM, {"role": "user", "content": "What colour is it?"}]
    bench.answer(asked)
    assert not eyes.ready
    bench.brain.rule = lambda _: "Look.</think>\n\n<tool_call>\n<function=app_picture>\n</function>\n</tool_call><|im_end|>"
    tool = {"type": "function", "function": {"name": "app_picture", "parameters": {"type": "object"}}}
    order = {"do": "answer", "conversation": "one", "messages": asked, "tools": [tool]}
    coming = [order, None]
    bench.wire.next = lambda _: coming.pop(0)  # type: ignore[method-assign]
    bench.worker.run()
    assert json.loads(bench.said.getvalue().splitlines()[-1])["why"] == "stop"
    assert eyes.ready and not bench.brain.measured


@pytest.mark.parametrize("sums_up", [False, True])
def test_a_whole_run_reads_nothing_twice(sums_up: bool) -> None:
    bench = Bench(helpful, sums_up=sums_up)
    messages = [SYSTEM, {"role": "user", "content": "Is all well?"}]
    news = 0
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
def test_what_a_project_asks_for_is_read_once(sums_up: bool) -> None:
    def rules(project: str) -> str:
        return as_told(Instructions(files=["AGENTS.md"], text=f"Of {project}:\n\n- Test all of it.\n- No tabs.\n" * 9)) + "\n\n"

    def asked(project: str, words: str) -> list[dict[str, Any]]:
        return [SYSTEM, {"role": "user", "content": rules(project) + words}]

    bench = Bench(helpful, sums_up=sums_up)
    for n, beginning in enumerate(beginnings(asked("Red", "Is all well?"))):
        bench.do({"do": "ahead", "messages": beginning, "tools": TOOLS, "conversation": f"beginning {n}"})
    # The project's part was read up to its very end, and nothing of the rest again.
    assert bench.brain.reads[-1] == bench.count(rules("Red"))
    bench.answer(asked("Red", "Is all well?"))
    assert bench.brain.reads[-1] == bench.count(f"Is all well?<|im_end|>\n{BEGIN}")

    # Without that a session leaves the same places behind by itself.
    for name in list(bench.worker._kept.talks):
        if name != "one":
            bench.do({"do": "forget", "conversation": name})
    bench.answer(asked("Red", "Something else"), conversation="two")
    assert bench.brain.reads[-1] == bench.count(f"Something else<|im_end|>\n{BEGIN}")
    # Another project still knows the instructions and the tools.
    bench.answer(asked("Blue", "Is all well?"), conversation="three")
    new = bench.count(f"{rules('Blue')}Is all well?<|im_end|>\n{BEGIN}")
    assert bench.brain.reads[-1] == (new if sums_up else new - bench.count("<project_instructions>\nOf "))


@pytest.mark.parametrize("sums_up", [False, True])
def test_what_it_begins_with_goes_on_as_this_conversation(sums_up: bool) -> None:
    """There is no room for others, so the beginning that was read just before has to go. It used to
    be thrown away first, and then all of it was read once more."""
    asks = as_told(Instructions(files=["AGENTS.md"], text="- Test all of it.\n- No tabs.\n" * 9)) + "\n\n"
    asked = [SYSTEM, {"role": "user", "content": f"{asks}Is all well?"}]
    bench, spare = Bench(helpful, sums_up=sums_up), []
    for n, beginning in enumerate(beginnings(asked)):
        events = bench.do({
            "do": "ahead", "messages": beginning, "tools": TOOLS, "conversation": f"beginning {n}",
            "spare": spare, "room": 0,
        })
        spare = [f"beginning {n}"]
        assert set(events[-1]["held"]) == set(spare)
    assert bench.brain.reads[-1] == bench.count(asks)
    events = bench.answer(asked, spare=spare, room=0)
    assert bench.brain.reads[-1] == bench.count(f"Is all well?<|im_end|>\n{BEGIN}")
    assert set(events[-1]["held"]) == {"one"}
    # It is a whole conversation of its own, and goes on like one that never had to make room.
    other = Bench(helpful, sums_up=sums_up)
    other.answer(asked)
    asked += [message_of(events), {"role": "user", "content": "Good"}]
    assert message_of(bench.answer(asked, spare=["beginning 1"], room=0)) == message_of(other.answer(asked))
    assert bench.brain.reads[-1] == other.brain.reads[-1]


def test_only_as_many_go_as_have_to() -> None:
    bench = Bench(helpful)
    for name in ("old", "middle", "new"):
        bench.answer([SYSTEM, {"role": "user", "content": f"This is the {name} one"}], conversation=name)
    held = bench.answer([SYSTEM, {"role": "user", "content": "Hello"}])[-1]["held"]
    room = held["old"] + held["middle"] + held["new"]
    ask = [SYSTEM, {"role": "user", "content": "Hello again"}]
    assert set(bench.answer(ask, spare=["old", "middle", "new"], room=room)[-1]["held"]) == {"old", "middle", "new", "one"}
    assert set(bench.answer(ask, spare=["old", "middle", "new"], room=room - 1)[-1]["held"]) == {"middle", "new", "one"}
    # What the person still needs stays, also when there is too little room, and what is gone already does no harm.
    assert set(bench.answer(ask, spare=["old", "middle"], room=0)[-1]["held"]) == {"new", "one"}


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


def test_steps_are_measured_when_nobody_waits(tmp_path: Path) -> None:
    def run(bench: Bench, *orders: dict[str, Any]) -> Costs:
        """All of these, one after the other, and nothing after them."""
        coming = [*({"id": n, "conversation": "one", **order} for n, order in enumerate(orders)), None]
        bench.wire.next = lambda _: coming.pop(0)  # type: ignore[method-assign]
        bench.wire.waiting = lambda: len(coming) > 1  # type: ignore[method-assign]
        bench.worker.run()
        return bench.worker._costs

    ask = {"do": "answer", "messages": [SYSTEM, {"role": "user", "content": "Is all well?"}], "tools": TOOLS}
    first, file = Bench(helpful), str(tmp_path / "kept")
    costs = run(first, ask, ask)
    assert first.brain.measured == 1 and costs.of(5) == 0.04 and costs.of(5, helped=True) == 0.045
    run(first, ask, {"do": "save", "file": file})
    assert first.brain.measured == 1

    # It is the same model on the same Mac after a pause.
    second = Bench(helpful)
    second.words = second.brain.words = second.worker._tokens = first.words
    second.worker._kept._encode = first.words.encode
    costs = run(second, {"do": "restore", "file": file}, ask)
    assert second.brain.measured == 0 and costs.of(8) == 0.04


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
    assert not events[-1].get("invalid_call")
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
    assert plan.source == "text" and plan.count >= 7 and plan.tokens[0] == 140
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
    tried = 0
    for _ in range(200):
        plan = guesser.plan(100)
        guesser.learn(plan, 0, 0.06)
        tried += plan is not NOTHING
    assert 0 < tried < 12
    # It is tried now and then, and comes back when it is right again.
    for _ in range(80):
        plan = guesser.plan(100)
        guesser.learn(plan, plan.count, 0.06)
    assert guesser.plan(100).count > 4


def test_the_helper_waits_for_its_turn() -> None:
    """The next token may be on its way already when the turn comes. Then the plan is made again after it."""
    guesser = Guesser(Lookup(), Costs(), 15)
    while (plan := guesser.plan(100)) is not NOTHING:
        guesser.learn(plan, 0, 0.06)
    while (plan := guesser.plan(100)) is NOTHING:
        guesser.learn(plan, 0, 0.05)
    assert guesser.plan(100) == plan and plan.source == "helper"
    guesser.learn(plan, 0, 0.06)
    assert guesser.plan(100) is NOTHING


def test_a_slow_mac_is_no_reason_against_guesses() -> None:
    """Hot, or busy with something else: one token takes longer too."""
    for slower in (1.0, 2.5, 5.0):
        guesser, costs = Guesser(Lookup(), Costs(), 15), Costs()
        dice, made = random.Random(4), []
        for _ in range(200):
            plan = guesser.plan(100)
            right = next((n for n in range(plan.count) if dice.random() > 0.85), plan.count)
            guesser.learn(plan, right, slower * costs.of(plan.count + 1, plan.source == "helper"))
            made.append(plan.count)
        assert sum(count >= 5 for count in made) > 190


@pytest.mark.parametrize("style", ["qwen", "json"])
def test_a_file_is_found_as_it_looks_inside_a_call(style: str) -> None:
    bench = Bench(lambda _: "All is well.\n</think>\n\nYes.<|im_end|>")
    bench.worker._known = replace(bench.worker._known, style=style)
    file = 'print("one")\nprint("two")\n'
    bench.answer([SYSTEM, {"role": "user", "content": "Read it"}, {"role": "tool", "content": file}])
    lookup, inside = bench.worker._kept.talks["one"].lookup, json.dumps(file)[1:-1] if style == "json" else file
    words = bench.words.encode(inside)
    lookup.begin(words[:6])
    assert lookup.guess(4)[0] == words[6:10]


def test_orders_and_stops() -> None:
    lines = [
        {"do": "answer", "id": 1}, {"do": "hint", "conversation": "a", "path": "x.py", "text": "x = 1\n"},
        {"do": "stop", "id": 1},
    ]
    wire = Wire(io.StringIO("".join(json.dumps(line) + "\n" for line in lines) + "nonsense\n"), io.StringIO())
    order = wire.next()
    assert order and order["id"] == 1 and wire.next() is None
    assert wire.stopped(order) and wire.hints == {"a": ("x.py", "x = 1\n")}


def test_memory_goes_back_when_nobody_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Once, after a while without work. The next order comes as always."""
    monkeypatch.setattr(wires, "SILENCE", 0.01)
    given, orders = os.pipe()
    wire, rested = Wire(os.fdopen(given), io.StringIO()), threading.Event()

    def ask() -> None:
        assert rested.wait(5)
        with os.fdopen(orders, "w") as line:
            line.write('{"id": 1, "do": "answer"}\n')

    threading.Thread(target=ask).start()
    order = wire.next(rested.set)
    assert rested.is_set() and order and order["id"] == 1 and wire.next() is None


def test_pairs_in_the_mixture_keep_the_longest_context_and_the_latest_tie() -> None:
    lookup = Lookup(pairs=True)
    lookup.add([7, 1, 2, 3, 4, 5, 1, 2, 6])
    lookup.begin([1, 2])
    assert lookup.guess(1) == ([6], 2)
    lookup.begin([7, 1, 2])
    assert lookup.guess(2) == ([3, 4], 3)
    lookup.add([9, 10], apart=True)
    lookup.add([11, 12, 13], apart=True)
    lookup.begin([9, 10])
    assert lookup.guess(2)[0] == []
    lookup.begin([10, 11])
    assert lookup.guess(2)[0] == []
    lookup.said([15, 16, 17, 15, 16])
    assert lookup.guess(1)[0] == [17]
    dense = Lookup()
    dense.add([1, 2, 6])
    dense.begin([1, 2])
    assert dense.guess(1) == ([], 0)


def test_mixture_reuses_widths_and_stays_in_the_exact_layers() -> None:
    costs = Costs(mixture=True)
    lookup = Lookup(pairs=True)
    lookup.add(range(100))
    guesser = Guesser(lookup, costs)
    for length, count in [(2, 1), (3, 3), (10, 7)]:
        lookup.begin(list(range(20 - length, 20)))
        plan = guesser.plan(31)
        assert plan.count == count
        assert plan.tokens == tuple(range(20, 20 + count))
    assert guesser.plan(0) is NOTHING
    assert guesser.plan(2).count == 1
    assert guesser.plan(5, [101, 102, 103, 104]).tokens == (101, 102, 103)
    assert guesser.plan(99, list(range(31))).count == 7
    assert Guesser(lookup, costs, on=False).plan(20) is NOTHING
    assert Guesser(lookup, costs, on=False).plan(20, [101]).tokens == (101,)
    assert costs.of(8) > 2 * costs.of(1)
    assert Costs().of(8) < 2 * Costs().of(1)


def test_a_partial_measurement_uses_its_largest_size_for_longer_steps() -> None:
    costs = Costs()
    costs.take([(1, 0.01, 0.0), (4, 0.02, 0.01), (8, 0.03, 0.02)])
    assert costs.of(3) == costs.of(4)
    assert costs.of(32) == costs.of(8)
    assert costs.of(64, helped=True) == costs.of(8, helped=True)
    costs.learn(24, 0.04, helped=True)
    assert costs.of(24, helped=True) == costs.of(8, helped=True)


def test_measured_prices_can_rule_out_a_mixture_copy() -> None:
    costs = Costs(mixture=True)
    lookup = Lookup(pairs=True)
    lookup.add(range(40))
    lookup.begin([3, 4])
    guesser = Guesser(lookup, costs)
    assert guesser.plan(7).count == 1
    costs.take([(1, 0.01, 0), (2, 0.02, 0.01), (4, 0.04, 0.01), (8, 0.05, 0.01)])
    assert guesser.plan(7) is NOTHING
    assert guesser.plan(7, [5]).tokens == (5,)
    costs.take([(1, 0.01, 0), (2, 0.016, 0.01), (4, 0.017, 0.01), (8, 0.05, 0.01)])
    assert guesser.plan(7).count == 3
    assert costs.of(32) >= costs.of(8)


def test_the_mixture_uses_the_helper_for_weak_matches_and_rests_when_it_misses() -> None:
    costs = Costs(mixture=True)
    lookup = Lookup(pairs=True)
    lookup.add(range(100))
    guesser = Guesser(lookup, costs, 7)
    lookup.begin([18, 19])
    assert guesser.plan(7).source == "helper"
    assert guesser.plan(7, [10]).tokens == (10,)
    assert guesser.plan(2).source != "helper"
    lookup.begin(list(range(20)))
    assert guesser.plan(7).tokens == tuple(range(20, 27))
    lookup.begin([])
    probes = []
    for step in range(100):
        plan = guesser.plan(7)
        if plan.count:
            assert plan.source == "helper" and plan.count == 3
            probes.append(step)
        guesser.learn(plan, 0, costs.of(plan.count + 1, helped=bool(plan.count)))
    assert len(probes) < 10
    assert probes[2] - probes[1] > 8
    assert probes[-1] > 50
    lookup.begin([18, 19])
    assert guesser.plan(7).tokens == (20,)


def test_project_file_lookup_requires_six_tokens_and_tracks_recent_file() -> None:
    def encode(text: str) -> list[int]:
        return [ord(ch) for ch in text]

    index = ProjectIndex.build(
        [
            ("a.py", "def alpha(x): return x + 1\n"),
            ("b.py", "def alpha(x): return x + 2\n"),
        ],
        encode,
    )
    matcher = index.matcher()
    # Five tokens is below the strict 6-token threshold.
    matcher.begin(encode("def a"))
    assert matcher.guess(8) == ([], 0)
    # Six or more tokens matches cleanly.
    matcher.begin(encode("def alpha(x):"))
    found, length = matcher.guess(8)
    assert length == 12 and found == encode(" return ")
    # Once b.py is marked used on a unique suffix, ties prefer b.py.
    matcher.begin(encode("return x + 2"))
    matcher.guess(4)
    matcher.mark_hit(1)
    matcher.begin(encode("def alpha(x): return x + "))
    found, _ = matcher.guess(2)
    assert found == encode("2\n")

    # Guesser uses project lookup when conversation lookup has nothing.
    guesser = Guesser(Lookup(), Costs(), project=matcher)
    matcher.begin(encode("def alpha(x):"))
    plan = guesser.plan(10)
    assert plan.source == "project" and plan.count >= 4 and plan.tokens[:4] == tuple(encode(" ret"))


def test_wire_accepts_project_files_and_worker_builds_index() -> None:
    lines = [
        {"do": "project", "project": "/repo", "files": [["a.py", "def compute_total(items):\n    return sum(items)\n"]]},
        {"do": "answer", "id": 1},
    ]
    wire = Wire(io.StringIO("".join(json.dumps(line) + "\n" for line in lines)), io.StringIO())
    order = wire.next()
    assert order and order["id"] == 1
    assert wire.projects == {"/repo": [("a.py", "def compute_total(items):\n    return sum(items)\n")]}


async def test_project_files_collect_skips_secrets_and_binaries(tmp_path: Path) -> None:
    from hypergravity_server.localmodels import project_files

    (tmp_path / "app.py").write_text("def hello():\n    return 'world'\n", encoding="utf-8")
    (tmp_path / ".env").write_text("API_KEY=secret123\n", encoding="utf-8")
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01\x02binary")
    files = await project_files.collect(str(tmp_path))
    names = {path for path, _ in files}
    assert "app.py" in names
    assert ".env" not in names
    assert "blob.bin" not in names


@pytest.mark.parametrize(("name", "key", "value"), [
    ("app_press", "stakes", "changes!CH_se!tting"),
    ("app_press", "times", "1!2"),
    ("app_press", "sta!kes", "sends"),
    ("app_press", "times", "true"),
    ("work_list", "state", "do!ne"),
    ("app_do", "steps", '[{"do":"press","thing":"e47","stakes":"bu!ys"}]'),
    ("app_do", "steps", '[{"do":"pre!ss","thing":"e47"}]'),
    ("app_pre!ss", "thing", "e47"),
])
def test_a_call_without_a_grammar_still_has_to_fit(name: str, key: str, value: str) -> None:
    from hypergravity_server.computer.tools import DEFINITIONS

    call = f"<function={name}><parameter={key}>{value}</parameter></function>"
    bench = Bench(lambda _: f"</think>\n<tool_call>{call}</tool_call><|im_end|>", context=10000)
    events = bench.answer([SYSTEM, {"role": "user", "content": "Try"}], tools=DEFINITIONS)
    assert events[-1]["why"] == "refused"
    assert events[-1]["invalid_call"]
    assert not any(event["event"] in ("call", "arguments") for event in events)


def test_valid_calls_keep_their_order_and_free_text_without_a_grammar() -> None:
    from hypergravity_server.computer.tools import DEFINITIONS

    calls = (
        "<function=app_write><parameter=text>a!b</parameter></function>"
        "<function=app_press><parameter=times>2</parameter><parameter=stakes>changes_setting</parameter></function>"
        "<function=read_file><parameter=path>x</parameter></function>"
    )
    bench = Bench(lambda _: f"</think>\n<tool_call>{calls}</tool_call><|im_end|>", context=10000)
    events = bench.answer([SYSTEM, {"role": "user", "content": "Try"}], tools=[*DEFINITIONS, *TOOLS])
    assert events[-1]["why"] == "stop"
    functions = [call["function"] for call in message_of(events)["tool_calls"]]
    assert [(call["name"], json.loads(call["arguments"])) for call in functions] == [
        ("app_write", {"text": "a!b"}), ("app_press", {"times": 2, "stakes": "changes_setting"}), ("read_file", {"path": "x"}),
    ]


_WISH = [SYSTEM, {"role": "user", "content": "Check the colours."}]
_CYCLE = 'The wish says "Show the colours." Check the toggle. Is it already on? '


@pytest.mark.parametrize("sums_up", [False, True])
def test_end_a_looping_thought_then_call_and_read_the_result(sums_up: bool, tmp_path: Path) -> None:
    kept = "I need the file. " + _CYCLE.strip()
    prompts: list[str] = []

    def rule(prompt: str) -> str:
        prompts.append(prompt)
        if "<|im_start|>tool" in prompt:
            return "Now I know.\n</think>\n\nBlue.<|im_end|>"
        if prompt.endswith("</think>\n\n"):
            return "<tool_call>\n<function=read_file>\n<parameter=path>\npaint\n</parameter>\n</function>\n</tool_call><|im_end|>"
        return "I need the file. " + _CYCLE * 50

    bench = Bench(rule, sums_up=sums_up)
    events = bench.answer(_WISH)
    reply = message_of(events)
    assert events[-1]["why"] == "stop"
    assert reply["reasoning_content"] == kept
    assert json.loads(reply["tool_calls"][0]["function"]["arguments"]) == {"path": "paint"}
    assert prompts[1] == prompts[0] + kept + "\n</think>\n\n"
    file = str(tmp_path / "state")
    assert bench.do({"do": "save", "file": file})[-1]["why"] == "stop"
    other = Bench(rule, sums_up=sums_up)
    other.brain.words = other.worker._tokens = bench.words
    assert other.do({"do": "restore", "file": file})[-1]["why"] == "stop"
    events = other.answer([*_WISH, reply, {"role": "tool", "content": "blue"}])
    assert message_of(events)["content"] == "Blue."
    assert prompts[2].count(_CYCLE.strip()) == 1


@pytest.mark.parametrize(("style", "opened", "close", "answer"), [
    *((style, "<think>", "\n</think>\n\n", "") for style in
      ("plain", "json", "qwen", "glm", "kimi", "deepseek", "minimax")),
    ("mistral", "[THINK]", "[/THINK]", ""),
    ("gemma", "<|channel>thought", "<channel|>", ""),
    ("inkling", "<|message_model|><|content_thinking|>", "<|end_message|><|message_model|>", "<|content_text|>"),
    ("muse", "<|start|>assistant to=self<|message|>", "<|eom|><|start|>assistant", " to=user<|message|>"),
    ("harmony", "<|start|>assistant<|channel|>analysis<|message|>", "<|end|><|start|>assistant", "<|channel|>final<|message|>"),
])
def test_a_loop_yields_to_an_answer_in_each_family(style: str, opened: str, close: str, answer: str) -> None:
    class ChatOf(Chat):
        def text(self, messages: Any, tools: Any, settings: Any, answer: bool = True) -> str:
            return "Question." + (opened if answer else "")

    def rule(prompt: str) -> str:
        return answer + "Blue.<|im_end|>" if prompt.endswith(close) else _CYCLE * 20

    bench = Bench(rule)
    bench.worker._known = replace(bench.worker._known, template=ChatOf(), style=style)  # type: ignore[arg-type]
    events = bench.answer(_WISH)
    reply = message_of(events)
    assert events[-1]["why"] == "stop"
    assert reply["reasoning_content"] == _CYCLE.strip()
    assert reply["content"] == "Blue."


@pytest.mark.parametrize("first_thought", [True, False])
def test_repeated_answer_ends_with_a_sentence_even_after_a_loop(first_thought: bool) -> None:
    def rule(prompt: str) -> str:
        if prompt.endswith("</think>\n\n"):
            return _CYCLE * 50
        return ("" if first_thought else "Done.\n</think>\n\n") + _CYCLE * 50

    bench = Bench(rule)
    events = bench.answer(_WISH)
    assert events[-1]["why"] == "stop"
    assert message_of(events)["content"] == _CYCLE.strip() + "\n\nI started repeating myself, so I stopped."
    assert bench.do({"do": "save", "file": ""})[-1]["why"] == "missing"


def test_a_thought_that_names_things_goes_in_circles_too() -> None:
    circle = 'Wait, "03_Harbor.jpg" (e3).\nThey want more light.\n"Warm / Soft" (e44).\n\nI will press "Warm / Soft" (e44).\n\n'
    first = 'The panel has "Warm / Soft" (e44) and "Cold" (e45).\n\n'
    bench = Bench(lambda prompt: "Blue.<|im_end|>" if prompt.endswith("</think>\n\n") else first + circle * 200)
    reply = message_of(bench.answer(_WISH))
    assert reply["content"] == "Blue." and reply["reasoning_content"].count("Harbor") <= 2
    # A list of alike lines is no circle, and three times the same is not one yet.
    rows = "".join(f'"Row {n % 7}" (e{n}).\n' for n in range(300)) + circle * 3
    bench = Bench(lambda prompt: first + rows + "Done.\n</think>\n\nBlue.<|im_end|>")
    assert message_of(bench.answer(_WISH))["reasoning_content"].count("Row") == 300


def test_the_same_sentence_fifty_times_when_somebody_wants_it() -> None:
    wanted = "I will read the whole sentence again.\n" * 50
    bench = Bench(lambda prompt: "Done.\n</think>\n\n" + wanted + "<|im_end|>")
    events = bench.answer([{"role": "user", "content": "Write “i will read the whole sentence again” fifty times."}])
    assert message_of(events)["content"].strip() == wanted.strip()
    parts = [{"type": "text", "text": "Read this."}, {"type": "image", "name": "a.png"}]
    assert _asked([{"role": "user", "content": parts}, {"role": "assistant", "content": "Yes."}]).strip() == "Read this."


@pytest.mark.parametrize("line", [
    "    Repeat this whole sentence.",
    "- Repeat this whole sentence.",
    "| Repeat this whole sentence. | Again. |",
    'print("Repeat this whole sentence.")',
    "A\tRepeat this whole sentence.",
    "Repeat this whole sentence.\nMore to come.",
])
def test_leave_the_whole_file_in_code_and_in_a_call(line: str) -> None:
    body = "\n".join([line] * 300)
    text = f"```text\n{body}\n```" if "\n" in line else body
    raw = f"OK.\n</think>\n\n{text}\n<tool_call>\n<function=read_file>\n<parameter=path>\n{body}\n</parameter>\n</function>\n</tool_call><|im_end|>"
    events = Bench(lambda _: raw, context=60000).answer(_WISH)
    reply = message_of(events)
    assert events[-1]["why"] == "stop"
    assert reply["content"] == text.strip()
    assert json.loads(reply["tool_calls"][0]["function"]["arguments"]) == {"path": body}


def test_a_second_loop_in_a_reopened_thought_stops() -> None:
    prompts: list[str] = []

    def rule(prompt: str) -> str:
        prompts.append(prompt)
        return "<|channel>thought\n" + _CYCLE * 20

    bench = Bench(rule)
    bench.worker._known = replace(bench.worker._known, style="gemma")
    events = bench.answer(_WISH)
    assert len(prompts) == 2
    assert events[-1]["why"] == "stop"
    assert message_of(events)["content"] == "I started repeating myself, so I stopped."


def test_similar_lines_short_refrains_and_false_starts_survive() -> None:
    text = _CYCLE * 2 + "The wish says something else.\n"
    text += "".join(f"Item {i} is on. This is the same note.\n" for i in range(300))
    text += "Blue. Blue. Blue. A different colour."
    events = Bench(lambda _: "OK.\n</think>\n\n" + text + "<|im_end|>", context=30000).answer(_WISH)
    assert message_of(events)["content"] == text


@pytest.mark.parametrize("sums_up", [True, False])
def test_limit_only_the_thought_and_keep_the_whole_call(sums_up: bool) -> None:
    prompts: list[str] = []
    thought = "I see the detail. " + "".join(f"Look at control {i}. " for i in range(40))
    path = "blue/" * 100 + "file.txt"

    def rule(prompt: str) -> str:
        prompts.append(prompt)
        if prompt.endswith("</think>\n\n"):
            return f"<tool_call>\n<function=read_file>\n<parameter=path>\n{path}\n</parameter>\n</function>\n</tool_call><|im_end|>"
        return thought + "\n</think>\n\nAll done.<|im_end|>"

    bench = Bench(rule, sums_up=sums_up)
    events = bench.answer(_WISH, thought_limit=600)
    reply = message_of(events)
    assert events[-1]["why"] == "stop"
    assert reply["reasoning_content"] == thought[:600].strip()
    assert prompts[1] == prompts[0] + thought[:600] + "\n</think>\n\n"
    assert json.loads(reply["tool_calls"][0]["function"]["arguments"]) == {"path": path}
    assert message_of(bench.answer(_WISH))["reasoning_content"] == thought.strip()


def test_a_short_thought_leaves_the_answer_unlimited() -> None:
    text = " ".join(f"Colour {i}." for i in range(70))
    bench = Bench(lambda _: "Blue.\n</think>\n\n" + text + "<|im_end|>")
    reply = message_of(bench.answer(_WISH, thought_limit=6))
    assert reply == {"role": "assistant", "reasoning_content": "Blue.", "content": text}


@pytest.mark.parametrize("sums_up", [True, False])
def test_limited_app_thought_keeps_the_models_last_sentence(sums_up: bool) -> None:
    from hypergravity_server.computer.tools import DEFINITIONS

    thought = "I should use 2.5 for the slider."
    prompts = []

    def rule(prompt: str) -> str:
        prompts.append(prompt)
        if prompt.endswith("</think>\n\n"):
            return '<tool_call><function=app_write><parameter=thing>e11</parameter><parameter=text>2.5</parameter></function></tool_call><|im_end|>'
        return thought + " More thoughts follow.\n</think>\n\nNo.<|im_end|>"

    bench = Bench(rule, sums_up=sums_up, context=20000)
    reply = message_of(bench.answer(_WISH, tools=DEFINITIONS, thought_limit=8))
    assert reply["reasoning_content"] == thought
    assert prompts == [prompts[0], prompts[0] + thought + "\n</think>\n\n"]
    assert json.loads(reply["tool_calls"][0]["function"]["arguments"]) == {"thing": "e11", "text": "2.5"}


def test_thought_ending_uses_the_room_its_tokens_need() -> None:
    close = "\n</think>\n\n"
    bench = Bench(lambda prompt: "Y<|im_end|>" if prompt.endswith(close) else "I should think about this.")
    events = bench.answer(_WISH, thought_limit=8, longest=8 + bench.count(close) + 2)
    assert events[-1]["why"] == "stop"
    assert message_of(events)["content"] == "Y"
