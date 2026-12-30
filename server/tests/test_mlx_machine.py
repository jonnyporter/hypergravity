"""The parts of the MLX program that compute, with a tiny model of random numbers.

They need MLX, which the helper itself does not have. Run them with the engine's packages:
PYTHONPATH=<engine>/lib/python3.13/site-packages python -m pytest tests/test_mlx_machine.py
"""

from __future__ import annotations

import json
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

mx = pytest.importorskip("mlx.core")

from hypergravity_server.localmodels.mlx_worker.networks import open_networks  # noqa: E402

open_networks()

from hypergravity_server.localmodels.mlx_worker import helper as helpers  # noqa: E402
from hypergravity_server.localmodels.mlx_worker import machine as machines  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.drafts import Costs, Guesser, Lookup  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.state import State  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.work import How  # noqa: E402

WORDS = 300
TINY: dict[str, Any] = {
    "model_type": "muse_glimmer",
    "image_token_id": 298, "video_token_id": 297, "out_hidden_size": 128, "projector_hidden_size": 32,
    "text_config": {
        "model_type": "muse_glimmer_text", "vocab_size": WORDS, "hidden_size": 64, "intermediate_size": 96,
        "num_hidden_layers": 6, "num_attention_heads": 4, "num_key_value_heads": 2, "head_dim": 16,
        "sliding_window": 64, "eos_token_id": 299,
    },
    "vision_config": {
        "hidden_size": 32, "intermediate_size": 32, "num_attention_heads": 2, "num_hidden_layers": 1,
        "video_compression_ratio": 4,
    },
}

HELPER: dict[str, Any] = {
    "architectures": ["DFlash2DraftModel"], "model_type": "qwen3", "hidden_size": 64, "intermediate_size": 96,
    "num_hidden_layers": 2, "num_attention_heads": 4, "num_key_value_heads": 2, "head_dim": 16, "rms_norm_eps": 1e-5,
    "rope_parameters": {"rope_theta": 500000.0, "rope_type": "default"}, "vocab_size": WORDS,
    "max_position_embeddings": 4096, "hidden_act": "silu", "is_causal": False, "num_target_layers": 6,
    "sliding_window": 64, "layer_types": ["sliding_attention"] * 2,
    "dflash_config": {
        "block_size": 8, "mask_token_id": 296, "target_layer_ids": [1, 3, 4], "conv_kernel_size": 2,
        "conv_group_size": 16, "selector_rank": 8, "selector_top_k": 4,
    },
}


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> Any:
    from mlx.utils import tree_flatten

    mx.set_default_device(mx.cpu)
    folder = tmp_path_factory.mktemp("tiny")
    (folder / "config.json").write_text(json.dumps(TINY))
    from mlx_vlm.models.muse_glimmer import Model, ModelConfig

    mx.random.seed(7)
    network = Model(ModelConfig.from_dict(TINY))
    named = {name: mx.random.normal(a.shape) * (0.3 if a.ndim > 1 else 0.05) for name, a in tree_flatten(network.parameters())}
    mx.save_safetensors(str(folder / "model.safetensors"), named, {"format": "mlx"})
    return machines.Machine(folder, lambda share: None)


@pytest.fixture(scope="module")
def helped(tiny: Any, tmp_path_factory: pytest.TempPathFactory) -> Any:
    """The same model with a helper of random numbers, which guesses badly."""
    from mlx.utils import tree_flatten
    from mlx_vlm.speculative.drafters.dflash2.config import DFlash2Config
    from mlx_vlm.speculative.drafters.dflash2.dflash2 import DFlash2DraftModel

    folder = tmp_path_factory.mktemp("helper")
    (folder / "config.json").write_text(json.dumps(HELPER))
    network = DFlash2DraftModel(DFlash2Config.from_dict(HELPER))
    named = {name: mx.random.normal(a.shape) * 0.3 for name, a in tree_flatten(network.parameters())}
    mx.save_safetensors(str(folder / "model.safetensors"), named, {"format": "mlx"})
    machine = machines.Machine.__new__(machines.Machine)
    machine.__dict__.update(tiny.__dict__)
    machine.add_helper(folder)
    yield machine
    tiny.watch.wanted = ()


def words(count: int, seed: int = 1) -> list[int]:
    dice = random.Random(seed)
    return [dice.randrange(WORDS - 10) for _ in range(count)]


def plain(tiny: Any, tokens: list[int]) -> Any:
    """What the library says after all of these, read at once and with nothing kept."""
    out = tiny.words(mx.array([tokens]), cache=tiny.words.make_cache()).logits[0]
    mx.eval(out)
    return out


def same(one: Any, other: Any) -> bool:
    return bool(mx.abs(one - other).max().item() < 2e-3)


def read(tiny: Any, state: State, tokens: list[int]) -> Any:
    return tiny.read(state, tokens, lambda done: None)[-1]


def test_read_keeps_last_score_when_model_ignores_logits_to_keep(tiny: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    tokens = words(6)
    expected = plain(tiny, tokens)
    state = tiny.fresh()
    original = tiny.words

    def all_rows(ids: Any, **kwargs: Any) -> Any:
        kwargs.pop("logits_to_keep", None)
        return original(ids, **kwargs)

    monkeypatch.setattr(tiny, "words", all_rows)
    scores = tiny.read(state, tokens, lambda _: None)
    assert scores.shape == (1, WORDS)
    assert same(scores, expected[-1:])
    assert tiny.step(state, mx.array([4, 5])).shape == (2, WORDS)


def test_reading_in_pieces_is_the_same(tiny: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(machines, "AT_ONCE", 100)
    tokens, state = words(730), tiny.fresh()
    last = read(tiny, state, tokens)
    assert state.length == 730
    assert same(last, plain(tiny, tokens)[-1])


def test_going_back(tiny: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(machines, "AT_ONCE", 100)
    tokens, state = words(700), tiny.fresh()
    read(tiny, state, tokens)
    for back in (1, 40, 200):
        assert state.can_go_back_to(state.length - back)
        place = state.length - back
        state.go_back_to(place)
        other = words(90, seed=back)
        tokens = [*tokens[:place], *other]
        assert same(read(tiny, state, other), plain(tiny, tokens)[-1])
    assert not state.can_go_back_to(100)


def test_marks_and_copies(tiny: Any) -> None:
    tokens, state = words(900), tiny.fresh()
    read(tiny, state, tokens[:400])
    mark = state.mark()
    assert mark.back
    read(tiny, state, tokens[400:])
    other = words(120, seed=5)
    for at in (400, 400 - mark.back // 2):
        copy = state.branch(mark, at)
        assert same(read(tiny, copy, other), plain(tiny, [*tokens[:at], *other])[-1])
    # The first one goes on as if nothing had happened, also after coming back to the mark.
    more = words(30, seed=6)
    assert same(read(tiny, state, more), plain(tiny, [*tokens, *more])[-1])
    state.return_to(mark)
    assert same(read(tiny, state, other), plain(tiny, [*tokens[:400], *other])[-1])


def test_on_the_disk(tiny: Any, tmp_path: Path) -> None:
    tokens, state = words(600), tiny.fresh()
    read(tiny, state, tokens[:300])
    first = state.mark()
    read(tiny, state, tokens[300:])
    file = tmp_path / "kept.safetensors"
    state.write(file, {"hello": "you"}, [first, state.mark()])
    again = tiny.fresh()
    notes, marks = again.read(file)
    assert notes["hello"] == "you" and [mark.length for mark in marks] == [300, 600]
    assert [mark.back for mark in marks] == [first.back, state.mark().back] != [0, 0]
    other = words(50, seed=3)
    assert same(read(tiny, again, other), plain(tiny, [*tokens, *other])[-1])
    again.return_to(marks[0])
    assert same(read(tiny, again, other), plain(tiny, [*tokens[:300], *other])[-1])


def test_rows_that_are_taken_back(tiny: Any) -> None:
    tokens, state = words(500), tiny.fresh()
    read(tiny, state, tokens)
    for kept in (1, 3, 8, 2, 8, 8, 5):
        rows = words(8, seed=len(tokens))
        state.try_rows(8)
        logits = tiny.step(state, mx.array(rows))
        assert same(logits, plain(tiny, [*tokens, *rows])[-8:])
        state.keep_rows(kept, 8)
        tokens += rows[:kept]
        assert state.length == len(tokens)


def test_stopping_in_the_middle(tiny: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    class Enough(Exception):
        pass

    monkeypatch.setattr(machines, "AT_ONCE", 100)
    tokens, state = words(450), tiny.fresh()

    def told(done: int) -> None:
        if done > 330:
            raise Enough

    with pytest.raises(Enough):
        tiny.read(state, tokens, told)
    assert state.length == 300
    assert same(read(tiny, state, tokens[300:]), plain(tiny, tokens)[-1])


def test_helper_guesses_like_the_library(helped: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(machines, "AT_ONCE", 100)
    net, tokens = helped.helper._net, words(430)
    for length in (30, 230, 430):
        whole = helped.words(
            mx.array([tokens[:length]]), cache=helped.words.make_cache(), capture_layer_ids=list(helped.helper.wanted)
        ).hidden_states
        theirs = net.draft_block(17, mx.concatenate(whole, axis=-1), net.make_cache(), 8, lambda a: mx.argmax(a, axis=-1))
        state = helped.fresh()
        helped.read(state, tokens[:length], lambda done: None)
        ours = helped.helper.guess(state, mx.array([17]), 7)
        assert ours.tolist() == theirs[0].tolist()


def test_a_sum_too_large_for_16_bits_does_not_spoil_a_guess(helped: Any, tmp_path: Path) -> None:
    from mlx.utils import tree_flatten

    named = {
        name: a * (helpers._SMALLER if name.endswith(("o_proj.weight", "down_proj.weight")) else 1)
        for name, a in tree_flatten(helped.helper._net.parameters()) if not name.startswith(("embed_tokens", "lm_head"))
    }
    named["layers.1.mlp.down_proj.weight"] *= 60000
    (tmp_path / "config.json").write_text(json.dumps(HELPER))
    mx.save_safetensors(str(tmp_path / "model.safetensors"), named, {"format": "mlx"})
    state, table = helped.fresh(), helped.helper._net.embed_tokens
    helped.read(state, words(99), lambda done: None)
    exact, guesses = table.weight, []
    try:
        for kind in (mx.float32, mx.float16):
            table.weight = exact.astype(kind)
            helper = helpers.Helper(tmp_path, helped.network)
            for cache in state.helper:
                cache.keys, cache.values = cache.keys.astype(kind), cache.values.astype(kind)
            guesses.append([helper.guess(state, mx.array([token]), 7).tolist() for token in range(5)])
    finally:
        table.weight = exact
    assert guesses[0] == guesses[1]


def written(machine: Any, tokens: list[int], *, guesser: Guesser, most: int = 150, **how: Any) -> tuple[list[int], Any]:
    state = machine.fresh()
    first = machine.read(state, tokens, lambda done: None)
    guesser.lookup.add(tokens)
    guesser.lookup.begin(tokens[-32:])
    writer = machine.write(state, first, How(guesser, frozenset(), most, lambda: False, **how))
    new = [token for some in writer.run() for token in some]
    # All but the last one were read.
    assert state.length == len(tokens) + len(new) - 1
    more = words(20, seed=9)
    assert same(read(machine, state, [new[-1], *more]), plain(machine, [*tokens, *new, *more])[-1])
    return new, writer


def test_measuring_leaves_a_conversation_as_it_is(helped: Any) -> None:
    tokens, state = words(200), helped.fresh()
    helped.read(state, tokens, lambda done: None)
    measured = helped.measure(state, tokens, lambda: False)
    assert [size for size, _, _ in measured] == list(Costs.SIZES)
    assert all(alone > 0 and (helper > 0) == (1 < size <= 8) for size, alone, helper in measured)
    more = words(20, seed=9)
    assert state.length == 200 and guesses_after(helped, [*tokens, 7], 5) == helped.helper.guess(state, mx.array([7]), 5).tolist()
    assert same(read(helped, state, more), plain(helped, [*tokens, *more])[-1])
    assert helped.measure(state, tokens, lambda: True) == []


def test_freed_memory_has_a_limit(tiny: Any) -> None:
    """While it writes there is room for a second copy of the conversation, and while it reads there is not."""
    usual = mx.set_cache_limit(0)
    try:
        state = tiny.fresh()
        read(tiny, state, words(300))
        assert mx.set_cache_limit(0) == machines._HELD_BACK
        tiny.write(state, mx.zeros((1, 300)), How(Guesser(Lookup(), Costs(), 0), frozenset(), 10, lambda: False))
        assert mx.set_cache_limit(0) == machines._HELD_BACK + state.bytes
    finally:
        mx.set_cache_limit(usual)


def test_a_stop_while_the_next_token_is_on_its_way(tiny: Any) -> None:
    tokens, state, new = words(200), tiny.fresh(), []
    first = tiny.read(state, tokens, lambda done: None)
    how = How(Guesser(Lookup(), Costs(), on=False), frozenset(), 50, lambda: len(new) >= 4)
    for some in tiny.write(state, first, how).run():
        new += some
    assert len(new) == 4 and state.length == len(tokens) + 3
    more = words(20, seed=9)
    assert same(read(tiny, state, [new[-1], *more]), plain(tiny, [*tokens, *new, *more])[-1])


def test_how_a_word_is_chosen() -> None:
    from hypergravity_server.localmodels.mlx_worker.writing import Taste

    logits = mx.random.normal((6, WORDS), key=mx.random.key(3)) * 2
    assert Taste(0.8, top_p=0.0)(logits, 0).tolist() == mx.argmax(logits, axis=-1).tolist()
    # A place has the same luck whether its row comes alone or with others.
    for taste in (Taste(0.8, seed=5), Taste(1.0, 0.7, 20, seed=1 << 40)):
        assert taste(logits, 7).tolist() == [taste(logits[row : row + 1], 7 + row).item() for row in range(6)]
    # Each word comes as often as its chance says.
    row = mx.array([[1.0, 0.0, 2.0, -1.0, 0.5, -30.0]])
    many = mx.concatenate([Taste(0.7, seed=2)(mx.repeat(row, 1000, axis=0), 1000 * n) for n in range(20)])
    found = [(many == word).mean().item() for word in range(6)]
    assert max(abs(a - b) for a, b in zip(found, mx.softmax(row[0] / 0.7).tolist(), strict=True)) < 0.012


def cheap() -> Costs:
    """Guesses cost nothing, so there are always some."""
    costs = Costs()
    costs._share = costs._helped = {size: 1.0 for size, _ in Costs._USUAL}
    costs.learn = lambda *_, **__: None  # type: ignore[method-assign]
    return costs


class Never(Guesser):
    def plan(self, room: int, sure: Any = ()) -> Any:
        from hypergravity_server.localmodels.mlx_worker.drafts import NOTHING

        return NOTHING


@pytest.mark.parametrize("temperature", [0.0, 0.9])
def test_guesses_change_nothing(tiny: Any, helped: Any, temperature: float) -> None:
    tokens = words(90)
    how = {"temperature": temperature, "top_p": 0.9, "top_k": 40, "seed": 11}
    alone, writer = written(tiny, tokens, guesser=Guesser(Lookup(), Costs()), most=1, **how)
    assert len(alone) == 1

    alone, writer = written(tiny, tokens, guesser=Never(Lookup(), Costs()), **how)
    assert len(alone) == 150 and writer.guessed == 0
    # A text that says it all already, with some wrong words in it.
    lookup = Lookup()
    lookup.add([5, 6, 7, *tokens[-10:], *alone[:60], 1, 2, 3, *alone[63:]])
    with_text, writer = written(tiny, tokens, guesser=Guesser(lookup, cheap()), **how)
    assert with_text == alone and writer.guessed > 100
    with_helper, writer = written(helped, tokens, guesser=Guesser(Lookup(), cheap(), 7), **how)
    assert with_helper == alone


def guesses_after(machine: Any, tokens: list[int], count: int) -> list[int]:
    """What the helper says behind these when all but the last one were just read."""
    state = machine.fresh()
    machine.read(state, tokens[:-1], lambda done: None)
    return machine.helper.guess(state, mx.array(tokens[-1:]), count).tolist()


def test_a_mark_has_buffers_of_its_own() -> None:
    """A part of an old one would keep all of that in memory."""
    from hypergravity_server.localmodels.mlx_worker.state import _copy

    whole = mx.random.normal((1, 1, 4000, 256))
    mx.eval(whole)
    part = _copy(whole[..., :10, :])
    mx.eval(part)
    before = mx.get_active_memory()
    del whole
    mx.synchronize()
    time.sleep(0.05)
    assert before - mx.get_active_memory() > 4000 * 256 * 4 * 0.9


def test_the_helper_keeps_what_it_has_seen(helped: Any) -> None:
    """Also when the answer ends while a token that nobody needs is on its way."""
    tokens, state, new = words(90), helped.fresh(), []
    first = helped.read(state, tokens, lambda done: None)
    how = How(Guesser(Lookup(), Costs(), on=False), frozenset(), 50, lambda: len(new) >= 4)
    for some in helped.write(state, first, how).run():
        new += some
    assert helped.helper.guess(state, mx.array(new[-1:]), 7).tolist() == guesses_after(helped, [*tokens, *new], 7)


def test_it_ends_where_the_model_ends(tiny: Any) -> None:
    tokens = words(90)
    alone, _ = written(tiny, tokens, guesser=Guesser(Lookup(), Costs()), most=40)
    end = alone[20]
    where = alone.index(end)
    for guesser in (Guesser(Lookup(), Costs()), Guesser(Lookup(), cheap())):
        state = tiny.fresh()
        first = tiny.read(state, tokens, lambda done: None)
        guesser.lookup.add([*tokens[-5:], *alone])
        guesser.lookup.begin(tokens[-32:])
        writer = tiny.write(state, first, How(guesser, frozenset({end}), 100, lambda: False))
        new = [token for some in writer.run() for token in some]
        assert new == alone[: where + 1]
        assert state.length == len(tokens) + where


# --- Calls that can't be broken ------------------------------------------------------------------

_PIECES = ("<tool_call>", "</tool_call>", "<function=", "</function>", "<parameter=", "</parameter>", ">\n", "\n<", "true", "colour")
_TOOLS = [{"type": "function", "function": {"name": name, "parameters": {
    "type": "object", "required": needed, "additionalProperties": False, "properties": {
        "colour": {"enum": ["red", "blue", "green"]}, "often": {"type": "boolean"},
        "sizes": {"type": "array", "items": {"enum": [1, 22, 333]}},
    },
}}} for name, needed in (("paint", ["colour", "often"]), ("measure", ["sizes"]))]


class _Vocabulary:
    """Every byte, some pieces of calls, and the end of an answer."""

    size = WORDS

    def __init__(self) -> None:
        self.parts = [*(bytes([n]) for n in range(256)), *(piece.encode() for piece in _PIECES)]
        self.parts += [b"~"] * (WORDS - 1 - len(self.parts)) + [b"<|im_end|>"]

    def bytes_of(self, token: int) -> bytes:
        return self.parts[token]

    def encode(self, text: str) -> list[int]:
        found = re.findall("|".join([*map(re.escape, _PIECES), "(?s:.)"]), text)
        return [self.parts.index(one.encode()) for one in found]


_VOCABULARY = _Vocabulary()


def _call(machine: Any, how: How, begun: str) -> tuple[list[int], list[tuple[str, dict[str, Any]]]]:
    """What it writes after these first words of a call, and the calls the app gets from that."""
    from hypergravity_server.localmodels.mlx_worker.speech import Speech

    state = machine.fresh()
    how.rules.took(_VOCABULARY.encode(begun))  # type: ignore[union-attr]
    first = read(machine, state, words(90))
    tokens = [token for new in machine.write(state, first[None], how).run() for token in new]
    speech, calls = Speech("qwen", _TOOLS), []
    text = begun + b"".join(map(_VOCABULARY.bytes_of, tokens)).decode("utf-8", "ignore")
    for event in speech.feed(text) + speech.end():
        if event[0] == "call":
            calls.append([event[2], ""])
        elif event[0] == "arguments":
            calls[event[1]][1] += event[2]
    return tokens, [(name, json.loads(given)) for name, given in calls]


@pytest.mark.parametrize("begun", ["<tool_call>", "<tool_call>\n<function=paint>\n<parameter=colour>\n"])
def test_calls_are_never_broken(tiny: Any, helped: Any, begun: str) -> None:
    from hypergravity_server.localmodels.mlx_worker.grammar import Grammar

    ends, most = frozenset([WORDS - 1]), 150
    names = set()
    # With the last two it happens to finish a call.
    for seed in (0, 1, 5, 9):
        answers = []
        for machine, guess in ((tiny, False), (tiny, True), (helped, True)):
            guesser = Guesser(Lookup(), cheap(), machine.helper_most, on=guess)
            guesser.lookup.add(_VOCABULARY.encode(begun + "green\n</parameter>\n<parameter=often>\nTrue\n</parameter>\n</function>"))
            rules = Grammar("qwen", _TOOLS, _VOCABULARY, "", ends)
            how = How(guesser, ends, most, lambda: False, temperature=1.0, seed=seed, rules=rules)
            answers.append(_call(machine, how, begun))
        tokens, calls = answers[0]
        # The guesses change nothing.
        assert all(answer == answers[0] for answer in answers)
        assert calls or len(tokens) == most
        # The last one may be cut there.
        for name, given in calls if len(tokens) < most else calls[:-1]:
            names.add(name)
            needed = next(tool["function"]["parameters"]["required"] for tool in _TOOLS if tool["function"]["name"] == name)
            assert set(needed) <= set(given)
            assert given.get("colour", "red") in ("red", "blue", "green") and given.get("often", True) in (True, False)
            assert set(given.get("sizes", ())) <= {1, 22, 333}
    # From nothing but its first mark a model of random numbers seldom gets to the end of a call.
    assert "paint" in names or "paint" not in begun


@pytest.mark.parametrize("temperature", [0.0, 0.8])
def test_a_fixed_spelling_can_still_have_several_tokenizations(tiny: Any, temperature: float) -> None:
    from hypergravity_server.localmodels.mlx_worker.grammar import Grammar

    vocab = _Vocabulary()
    # The encoder spells this one byte at a time. The model can also take it in one token.
    vocab.parts[-2] = b"unction"
    answers = []
    for choice in (Never, Guesser):
        rules = Grammar("qwen", _TOOLS, vocab, "", frozenset([WORDS - 1]))
        rules.took(vocab.encode("<tool_call>\n<"))
        guesser = choice(Lookup(pairs=True), Costs(mixture=True))
        tokens, _ = written(tiny, words(90), guesser=guesser, most=10, temperature=temperature, seed=7, rules=rules)
        answers.append(tokens)
    assert answers[1] == answers[0]


def test_an_end_does_not_cut_a_call(tiny: Any) -> None:
    from hypergravity_server.localmodels.mlx_worker.grammar import Grammar

    begun = "<tool_call>\n<function=paint>\n<parameter="
    whole = begun + "colour>\nred blue green\n</parameter>\n<parameter=often>\ntrue false\n</parameter>\n</function>\n</tool_call>"
    whole += "<parameter=sizes>\n[1, 22, 333]"
    # Every token with a byte that such a call does not need ends an answer.
    ends = frozenset(token for token in range(WORDS) if set(_VOCABULARY.bytes_of(token)) - set(whole.encode()))
    finished = 0
    for seed in range(4):
        for rules in (None, Grammar("qwen", _TOOLS, _VOCABULARY, "", ends)):
            how = How(Guesser(Lookup(), cheap()), ends, 200, lambda: False, temperature=1.0, seed=seed, rules=rules)
            if rules is None:
                state = tiny.fresh()
                first = read(tiny, state, words(90))
                assert len([token for new in tiny.write(state, first[None], how).run() for token in new]) < 40
                continue
            tokens, calls = _call(tiny, how, begun)
            assert calls[0][0] == "paint"
            if len(tokens) < 200:
                finished += 1
                assert tokens[-1] in ends and not rules.inside and set(calls[0][1]) >= {"colour", "often"}
    assert finished


def test_it_starts_without_the_packages_that_the_app_leaves_out(tmp_path: Path) -> None:
    """The app brings mlx-vlm along, but not all that mlx-vlm asks for at its front door."""
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel

    without, model = tmp_path / "without", tmp_path / "model"
    without.mkdir()
    model.mkdir()
    Tokenizer(WordLevel({"a": 0}, unk_token="a")).save(str(model / "tokenizer.json"))
    for name in ("requests", "transformers", "huggingface_hub", "mlx_lm", "mlx_audio"):
        (without / f"{name}.py").write_text("raise ImportError('not in the app')\n")
    options = {
        "packages": [str(without), str(Path(mx.__file__).parents[1])], "model": str(model),
        "context": 4096, "helper": "", "marks": 2,
    }
    start = str(Path(machines.__file__).with_name("start.py"))
    # It ends by itself when nobody holds its input open.
    with subprocess.Popen(
        [sys.executable, "-I", "-B", start, json.dumps(options)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    ) as program:
        assert program.stderr
        told = program.stderr.read()
    # It comes as far as looking for the weights, which are not there.
    assert "in load_model" in told and "not in the app" not in told, told[-900:]


@pytest.mark.parametrize("fault", ["empty", "rejected", "no score", "no rules"])
def test_a_word_without_a_score_or_permission_cannot_leave_the_writer(tiny: Any, fault: str) -> None:
    from hypergravity_server.localmodels.mlx_worker.prompt import Refused

    class Rules:
        def take(self, token: int) -> bool:
            return token == 1 and fault == "no score"

        def allowed(self) -> Any:
            return [False, fault != "empty"]

        def certain(self, most: int) -> list[int]:
            return []

    first = mx.array([[3.0, -mx.inf]] if fault != "no rules" else [[-mx.inf, -mx.inf]])
    how = How(Guesser(Lookup(), Costs()), frozenset(), 1, lambda: False, rules=None if fault == "no rules" else Rules())
    with pytest.raises(Refused):
        list(tiny.write(tiny.fresh(), first, how).run())


@pytest.mark.parametrize(("family", "prefix"), [
    ("qwen", "<tool_call><function=app_press><parameter=stakes>changes"),
    ("muse", '<atem:function_calls><atem:invoke name="app_press"><atem:parameter name="stakes">changes'),
])
def test_a_fixed_value_on_dense_models(family: str, prefix: str, tmp_path: Path) -> None:
    from hypergravity_server.computer.tools import DEFINITIONS
    from hypergravity_server.localmodels.mlx_worker.grammar import Grammar
    from support.tiny_mlx import machine

    mx.set_default_device(mx.cpu)
    model = machine(tmp_path / family, family)
    prompt = _VOCABULARY.encode(prefix)
    expected = _VOCABULARY.encode("_setting")
    for guess in (Never, Guesser):
        rules = Grammar(family, DEFINITIONS, _VOCABULARY)
        rules.took(prompt)
        state = model.fresh()
        first = model.read(state, prompt, lambda done: None)
        how = How(guess(Lookup(), Costs()), frozenset(), len(expected), lambda: False, 0.7, 0.95, 20, rules=rules)
        assert [word for row in model.write(state, first, how).run() for word in row] == expected
