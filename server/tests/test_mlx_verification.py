"""Verify complete greedy paths, including branches which are not contiguous in the cache."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

mx = pytest.importorskip("mlx.core")
from hypergravity_server.localmodels.mlx_worker.networks import open_networks  # noqa: E402

open_networks()
from hypergravity_server.localmodels.mlx_worker import verification as verify  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.writing import Taste  # noqa: E402


@pytest.fixture(autouse=True)
def gpu() -> Iterator[None]:
    if not mx.metal.is_available():
        pytest.skip("no Metal device")
    before = mx.default_device()
    mx.set_default_device(mx.gpu)
    yield
    mx.set_default_device(before)


@pytest.mark.parametrize("dtype", [mx.float16, mx.bfloat16, mx.float32])
@pytest.mark.parametrize("rows,width", [(2, 7), (4, 8193), (8, 202048), (16, 32000), (32, 511)])
def test_exact_verify_matches_target_including_ties(rows: int, width: int, dtype: Any) -> None:
    mx.random.seed(15)
    logits = mx.random.normal((rows, width)).astype(dtype)
    logits[0, 2] = logits[0, -1] = 30
    correct = Taste()(logits, 0).tolist()
    assert correct[0] == 2
    tokens = mx.array([0, *correct[:-1]])
    path, chosen = verify.accept(logits, tokens, frozenset())
    assert path == list(range(rows))
    assert chosen == correct
    assert verify.accept(logits, tokens, frozenset([2])) == ([0], [2])
    tokens[1] = 3
    assert verify.accept(logits, tokens, frozenset()) == ([0], [2])


def test_no_invalid_or_off_path_scores() -> None:
    # The target takes the second child, then its child, then supplies a correction.
    parents = mx.array([-1, 0, 0, 1, 2, 4, 4, 3])
    tokens = mx.array([1, 11, 12, 13, 14, 15, 16, 17])
    logits = mx.full((8, 64), -mx.inf)
    logits[0, 12] = logits[2, 14] = logits[4, 32] = 1
    assert verify.accept(logits, tokens, frozenset(), parents) == ([0, 2, 4], [12, 14, 32])
    assert verify.accept(logits, tokens, frozenset([14]), parents) == ([0, 2], [12, 14])
    logits[4] = -mx.inf
    assert verify.accept(logits, tokens, frozenset(), parents)[1][-1] == -1


def test_expansion_keeps_ancestry_and_siblings() -> None:
    words = mx.arange(7 * 16, dtype=mx.uint32).reshape(7, 16)
    alone = mx.full((7, 16), -30.0)
    alone[:, :2] = mx.array([1.0, 0.9])
    draft = verify.expand(mx.array([500]), words, alone, mx.zeros((16,)), mx.zeros((6, 16, 16)))
    parents, depth = draft.parents.tolist(), draft.depth.tolist()
    assert parents[:3] == [-1, 0, 0]
    assert depth[:3] == [0, 1, 1]
    assert draft.tokens.tolist()[:3] == [500, 0, 1]
    for i in range(1, 8):
        assert 0 <= parents[i] < i
        assert depth[i] == depth[parents[i]] + 1
        assert sum(draft.mask(11, 1)[i].tolist()) == 1
    assert draft.mask(11, 0)[2].tolist() == [True] * 4 + [False, True] + [False] * 5
    # At a window of two, the second child must still see its parent.
    assert draft.mask(11, 2)[2].tolist() == [False] * 3 + [True, False, True] + [False] * 5
    assert draft.mask(11, 3)[2].tolist() == [False, False, True, True, False, True] + [False] * 5


@pytest.mark.parametrize("prefix", [11, 63, 78, 254])
def test_selected_path_and_next_decode_match_separate_causal_reads(prefix: int) -> None:
    from mlx.utils import tree_map
    from mlx_vlm.models.muse_glimmer import Model, ModelConfig

    from hypergravity_server.localmodels.mlx_worker import muse
    from hypergravity_server.localmodels.mlx_worker.state import State
    from hypergravity_server.localmodels.mlx_worker.watch import Watch
    from test_mlx_machine import TINY, words

    mx.random.seed(4)
    kinds = ["sliding_attention", "full_attention"] * 3
    config = {**TINY, "text_config": {**TINY["text_config"], "layer_types": kinds}}
    net = Model(ModelConfig.from_dict(config)).language_model
    net.update(tree_map(lambda a: mx.random.normal(a.shape) * (0.3 if a.ndim > 1 else 0.05), net.parameters()))
    watch = Watch(net.model.layers)
    watch.wanted = (1, 2, 4)
    net.model = quick = muse.QuickMuse(net.model)
    tree = verify.Tree(
        mx.array([7, 12, 24, 25, 30, 31, 33, 99]), mx.array([-1, 0, 0, 1, 2, 2, 4, 5]),
        mx.array([0, 1, 1, 2, 2, 2, 3, 3]), mx.array([1, 3, 5, 11, 21, 37, 85, 165]),
    )
    actual, expected = State(net.make_cache), State(net.make_cache)
    for state in (actual, expected):
        mx.eval(net(mx.array([words(prefix)]), cache=state.caches).logits)
        state.length = prefix
        watch.taken()
    path = [0, 2, 4, 6]
    chosen = mx.array(path)
    quick.tree = tree
    output = net(tree.tokens[None], cache=actual.caches).logits
    quick.tree = None
    actual.length += 8
    selected = actual.keep_path(path, 8, watch.taken())
    good = net(tree.tokens[chosen][None], cache=expected.caches).logits
    expected.length += len(path)
    assert actual.length == expected.length
    assert mx.allclose(output[:, chosen], good, atol=0.003)
    for found, wanted in zip(selected, watch.taken(), strict=True):
        assert mx.allclose(found, wanted, atol=0.003)
    for a, b in zip(actual.caches, expected.caches, strict=True):
        assert a.offset == b.offset == prefix + len(path)
        for first, second in zip(a.state, b.state, strict=True):
            assert mx.allclose(first, second, atol=0.003)
    after = mx.array([[42, 50]])
    a, b = (net(after, cache=state.caches).logits for state in (actual, expected))
    assert mx.allclose(a, b, atol=0.003)


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_invalid_winner_cannot_escape(bad: float) -> None:
    scores = mx.zeros((2, 9000))
    scores[0, 8541] = bad
    assert verify.accept(scores, mx.array([0, 0]), frozenset()) == ([0], [-1])


@pytest.fixture
def metal_machine(tmp_path: Path) -> Any:
    import json

    from mlx.utils import tree_flatten
    from mlx_vlm.models.muse_glimmer import Model, ModelConfig
    from mlx_vlm.speculative.drafters.dflash2.config import DFlash2Config
    from mlx_vlm.speculative.drafters.dflash2.dflash2 import DFlash2DraftModel

    from hypergravity_server.localmodels.mlx_worker.machine import Machine
    from test_mlx_machine import HELPER, TINY

    mx.random.seed(88)
    config = {**TINY, "text_config": {
        **TINY["text_config"], "layer_types": ["sliding_attention", "full_attention"] * 3,
    }}
    draft = {**HELPER, "dflash_config": {**HELPER["dflash_config"], "selector_top_k": 16}}
    for name, settings, net in [
        ("target", config, Model(ModelConfig.from_dict(config))),
        ("draft", draft, DFlash2DraftModel(DFlash2Config.from_dict(draft))),
    ]:
        folder = tmp_path / name
        folder.mkdir()
        (folder / "config.json").write_text(json.dumps(settings))
        weights = {k: mx.random.normal(w.shape) * (0.3 if w.ndim > 1 else 0.05)
                   for k, w in tree_flatten(net.parameters())}
        mx.save_safetensors(str(folder / "model.safetensors"), weights, {"format": "mlx"})
    machine = Machine(tmp_path / "target", lambda _: None, 2048)
    machine.add_helper(tmp_path / "draft")
    return machine


def test_helper_generation_and_fallbacks(metal_machine: Any) -> None:
    from hypergravity_server.localmodels.mlx_worker.drafts import Costs, Guesser, Lookup
    from hypergravity_server.localmodels.mlx_worker.work import How
    from test_mlx_machine import words

    machine = metal_machine

    def generate(mode: str, temperature: float = 0, ends: frozenset[int] = frozenset()) -> tuple[list[int], Any]:
        machine.verification = mode
        state = machine.fresh()
        first = machine.read(state, words(59), lambda *_: None)
        guesser = Guesser(Lookup(), Costs(), machine.helper_most, on=mode != "off")
        writer = machine.write(state, first, How(guesser, ends, 24, lambda: False, temperature=temperature))
        out = [t for chunk in writer.run() for t in chunk]
        assert state.length == 59 + len(out) - 1
        assert all(c.offset == state.length for c in [*state.caches, *state.helper])
        assert machine._quick.tree is None
        return out, writer

    expected, _ = generate("off")
    for mode in ("reference", "metal", "auto", "tree"):
        out, writer = generate(mode)
        assert out == expected
        assert bool(writer.metal_steps) == (mode != "reference")
        assert bool(writer.tree_steps) == (mode in ("auto", "tree"))
    end = expected[1]
    out, _ = generate("tree", ends=frozenset([end]))
    assert out == expected[:expected.index(end) + 1]
    _, sampled = generate("tree", temperature=0.8)
    assert sampled.metal_steps == sampled.tree_steps == 0


def test_extend_only_a_reliable_affordable_draft() -> None:
    from hypergravity_server.localmodels.mlx_worker.drafts import Costs, Guesser, Lookup, Plan

    short = Plan("helper", (), 7, (1.0,) * 7)
    guesser = Guesser(Lookup(), Costs(), 15)
    for right in (6, 7, 7):
        assert guesser.widen(short, 15) == short
        guesser.learn(short, right, 0.08)
    wide = guesser.widen(short, 15)
    assert wide == Plan("helper", (), 15, (1.0,) * 15)
    assert guesser.widen(short, 14) == short
    guesser.costs.take([(1, 0.05, 0), (8, 0.06, 0.01), (16, 0.13, 0.02)])
    assert guesser.widen(short, 15) == short
    guesser.costs.take([(1, 0.05, 0), (8, 0.06, 0.01), (16, 0.10, 0.01)])
    assert guesser.widen(short, 15) == wide
    guesser.learn(wide, 1, 0.11)
    assert guesser.widen(short, 15) == short


def test_failed_verification_does_not_commit_a_branch(metal_machine: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.localmodels.mlx_worker.drafts import Costs, Guesser, Lookup
    from hypergravity_server.localmodels.mlx_worker.prompt import Refused
    from hypergravity_server.localmodels.mlx_worker.work import How
    from test_mlx_machine import words

    m = metal_machine
    state = m.fresh()
    first = m.read(state, words(63), lambda *_: None)
    guesser = Guesser(Lookup(), Costs(), m.helper_most)
    stream = m.write(state, first, How(guesser, frozenset(), 24, lambda: False)).run()
    assert len(next(stream)) == 1
    monkeypatch.setattr(verify, "accept", lambda *_: ([0], [-1]))
    with pytest.raises(Refused):
        next(stream)
    assert m._quick.tree is None
    assert state.length == 63
    assert all(c.offset == 63 for c in [*state.caches, *state.helper])


def test_grammar_checks_still_run_on_every_word(metal_machine: Any) -> None:
    from hypergravity_server.localmodels.mlx_worker.drafts import Costs, Guesser, Lookup
    from hypergravity_server.localmodels.mlx_worker.work import How
    from test_mlx_machine import words

    seen = []

    class Record:
        def certain(self, room: int) -> list[int]:
            return []

        def take(self, token: int) -> bool:
            seen.append(token)
            return True

    m = metal_machine
    state = m.fresh()
    first = m.read(state, words(63), lambda *_: None)
    guesser = Guesser(Lookup(), Costs(), m.helper_most)
    rules: Any = Record()
    writer = m.write(state, first, How(guesser, frozenset(), 24, lambda: False, rules=rules))
    assert [t for chunk in writer.run() for t in chunk] == seen
    assert len(seen) == 24
    assert writer.tree_steps == writer.metal_steps == 0


def test_only_linear_and_standard_sliding_caches_can_branch(metal_machine: Any) -> None:
    from hypergravity_server.localmodels.mlx_worker.long import Long
    from hypergravity_server.localmodels.mlx_worker.window import SinkWindow

    state = metal_machine.fresh()
    assert metal_machine.can_branch(state)
    for cache in (Long(), SinkWindow(64)):
        state.caches[0] = cache
        assert not metal_machine.can_branch(state)
