"""Stands in for an MLX model: a simple rule says what it answers, and no MLX is needed.

Run as a program it is the whole engine but for the model. The file `rule.json` in the model's
folder says how it behaves.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

if __name__ == "__main__":
    options = json.loads(sys.argv[1])
    sys.path[:0] = options["packages"]
    from mlx_worker.prompt import Refused  # type: ignore[import-not-found]
    from mlx_worker.wire import Wire  # type: ignore[import-not-found]
    from mlx_worker.work import Known, Worker  # type: ignore[import-not-found]
else:
    from hypergravity_server.localmodels.mlx_worker.prompt import Refused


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
    eyes = None

    def __init__(self, words: Words, rule: Callable[[str], str], sums_up: bool) -> None:
        self.words, self.rule, self.sums_up = words, rule, sums_up
        # How many tokens it had to read, for each answer or each look ahead.
        self.reads: list[int] = [0]
        self.measured = 0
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


    def rest(self) -> None:
        pass

    def measure(self, state: State, tokens: list[int], halt: Callable[[], bool]) -> list[tuple[int, float, float]]:
        assert tokens == state.tokens
        self.measured += 1
        return [] if halt() else [(1, 0.01, 0.0), (8, 0.04, 0.005), (32, 0.09, 0.0)]


def acting(acts: dict[str, Any]) -> Callable[[str], str]:
    """Answers with `says`, or by what stands in the person's question."""

    def rule(text: str) -> str:
        asked = text.rsplit("<|im_start|>user\n", 1)[1].split("<|im_end|>")[0]
        if "end now" in asked:
            print(asked, file=sys.stderr, flush=True)
            os._exit(3)
        if "read it" in asked and "<|im_start|>tool" not in text.rsplit("<|im_start|>user", 1)[1]:
            call = "<function=read_file>\n<parameter=path>\nsrc/a \"b\".py\n</parameter>\n</function>"
            return f"A file.\n</think>\n\nOne moment.\n\n<tool_call>\n{call}\n</tool_call><|im_end|>"
        return f"Hm.\n</think>\n\n{acts.get('says', 'You said: ' + asked)}<|im_end|>"

    return rule


def main() -> None:
    acts = json.loads((Path(options["model"]) / "rule.json").read_text())
    wire, words = Wire(), Words()
    if "breaks" in acts:
        sys.exit(acts["breaks"])
    for share in (0.0, 0.5):
        wire.say(event="loading", share=share)
    wire.say(event="ready", template="a template")
    if "babbles" in acts:
        wire._going.write(acts["babbles"])
    brain = Rule(words, acting(acts), False)
    brain.each = lambda: time.sleep(acts.get("pause", 0))
    known = Known(Chat(), "qwen", frozenset([words.number("<|im_end|>")]))
    Worker(brain, words, known, wire, context=options["context"], marks=options["marks"]).run()


if __name__ == "__main__":
    main()
