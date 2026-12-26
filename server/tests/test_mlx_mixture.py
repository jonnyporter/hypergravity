"""The quick layers of the mixture family against the library's own, with a tiny model of random numbers.

They need MLX and a graphics chip, see test_mlx_machine.py.
"""

from __future__ import annotations

import json
import random
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

mx = pytest.importorskip("mlx.core")

from hypergravity_server.localmodels.mlx_worker.networks import open_networks  # noqa: E402

open_networks()

from hypergravity_server.localmodels.mlx_worker import experts, mixture  # noqa: E402
from hypergravity_server.localmodels.mlx_worker import machine as machines  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.drafts import NOTHING, Costs, Guesser, Lookup  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.watch import Watch  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.work import How  # noqa: E402

WORDS = 320
TINY: dict[str, Any] = {
    "model_type": "qwen3_5_moe", "image_token_id": 318, "video_token_id": 317, "vision_start_token_id": 316, "vision_end_token_id": 315,
    "text_config": {
        "model_type": "qwen3_5_moe_text", "vocab_size": WORDS, "hidden_size": 128, "num_hidden_layers": 8, "full_attention_interval": 4,
        "linear_num_key_heads": 2, "linear_num_value_heads": 4, "linear_key_head_dim": 32, "linear_value_head_dim": 32,
        "linear_conv_kernel_dim": 4, "num_attention_heads": 16, "num_key_value_heads": 2, "head_dim": 32, "num_experts": 40,
        "num_experts_per_tok": 4, "moe_intermediate_size": 64, "shared_expert_intermediate_size": 64, "rms_norm_eps": 1e-6,
        "max_position_embeddings": 4096, "tie_word_embeddings": False, "attention_bias": False,
        "rope_parameters": {
            "mrope_interleaved": True, "mrope_section": [2, 1, 1], "partial_rotary_factor": 0.25, "rope_theta": 10000000, "rope_type": "default",
        },
    },
    "vision_config": {"model_type": "qwen3_5_moe", "depth": 1, "hidden_size": 32, "intermediate_size": 32, "out_hidden_size": 128, "num_heads": 2},
}


@pytest.fixture(scope="module", autouse=True)
def chip() -> Iterator[None]:
    """For the whole module, because its model has to be made for this chip too."""
    if not mx.metal.is_available():
        pytest.skip("no graphics chip")
    before = mx.default_device()
    mx.set_default_device(mx.gpu)
    yield
    mx.set_default_device(before)


def packed(layer_name: str, module: Any) -> Any:
    if not hasattr(module, "to_quantized"):
        return False
    return {"group_size": 64, "bits": 8 if layer_name.endswith(("mlp.gate", "shared_expert_gate")) else 4}


@pytest.fixture(scope="module")
def words() -> Any:
    """The language part of a tiny model, packed as the large one is."""
    import mlx.nn as nn
    from mlx.utils import tree_map_with_path
    from mlx_vlm.models.qwen3_5_moe import Model, ModelConfig

    mx.random.seed(11)
    network = Model(ModelConfig.from_dict(TINY)).language_model

    def dice(name: str, a: Any) -> Any:
        if name.endswith("A_log"):
            return mx.log(mx.random.uniform(0.5, 12, a.shape)).astype(mx.bfloat16)
        if name.endswith("dt_bias"):
            return mx.random.uniform(-5, -1, a.shape).astype(mx.bfloat16)
        if a.ndim == 1:
            return mx.random.uniform(0.6, 1.4, a.shape).astype(mx.bfloat16)
        if name.endswith("conv1d.weight"):
            return (mx.random.normal(a.shape) * 0.5).astype(mx.bfloat16)
        return (mx.random.normal(a.shape) * (2.0 if name.endswith("mlp.gate.weight") else 1.0) * a.shape[-1] ** -0.5).astype(mx.bfloat16)

    network.update(tree_map_with_path(dice, network.parameters()))
    nn.quantize(network, group_size=64, bits=4, class_predicate=packed)
    mx.eval(network.parameters())
    Watch(network.model.layers)
    assert mixture.fits(network)
    return network


@pytest.fixture(scope="module")
def exact(words: Any) -> Any:
    """The same model, computed with 32 bits throughout."""
    import mlx.nn as nn
    from mlx.utils import tree_flatten, tree_unflatten
    from mlx_vlm.models.qwen3_5_moe import Model, ModelConfig

    network = Model(ModelConfig.from_dict(TINY)).language_model
    nn.quantize(network, group_size=64, bits=4, class_predicate=packed)
    names = {name for name, _ in tree_flatten(network.parameters())}
    given = [(name.replace(".layer.", "."), a) for name, a in tree_flatten(words.parameters())]
    given += [(f"model.layers.{n}.{name}", a) for n, layer in enumerate(words.model.layers) for name, a in tree_flatten(layer.layer.parameters())]
    assert {name for name, _ in given} >= names
    network.update(tree_unflatten([(name, a.astype(mx.float32) if a.dtype == mx.bfloat16 else a) for name, a in given if name in names]))
    return network


def off(one: Any, true: Any) -> float:
    """How far this is from what is true, as a share of how large that is."""
    one, true = one.astype(mx.float32), true.astype(mx.float32)
    return float(mx.sqrt(mx.mean((one - true) ** 2) / mx.mean(true**2)))


def tokens(count: int, size: int = 128, seed: int = 1) -> Any:
    mx.random.seed(seed)
    return (mx.random.normal((count, size)) * 3).astype(mx.bfloat16)


ROWS = [1, 2, 3, 5, 8, 16]
WIDE_ROWS = [17, 24, 31, 32]


def test_each_packed_weight_is_unpacked_exactly(words: Any, exact: Any) -> None:
    """Select every input in turn, including both halves of each packed word."""
    basis = mx.eye(TINY["text_config"]["hidden_size"], dtype=mx.bfloat16)
    for find in (lambda w: w.model.layers[0].mlp.gate, lambda w: w.lm_head):
        expected = find(exact)(basis.astype(mx.float32))
        assert mx.array_equal(mixture.product(basis, find(words)), expected)
        for i in range(8):
            assert mx.array_equal(mixture.product(basis[i : i + 1], find(words)), expected[i : i + 1])


@pytest.mark.parametrize("rows", ROWS + WIDE_ROWS)
def test_a_product_is_what_the_library_makes_of_it(words: Any, exact: Any, rows: int) -> None:
    x = tokens(rows)
    for find in (lambda w: w.model.layers[0].mlp.gate, lambda w: w.model.layers[0].linear_attn.in_proj_qkv, lambda w: w.lm_head):
        layer, true = find(words), find(exact)(x.astype(mx.float32))
        assert off(mixture.product(x, layer), true) < 1e-5
        assert off(mixture.product(x, layer, x.dtype), true) <= off(layer(x), true) * 1.02


@pytest.mark.parametrize("rows", ROWS)
def test_the_experts_say_the_same(words: Any, exact: Any, rows: int) -> None:
    layer, following = words.model.layers[1], words.model.layers[2].input_layernorm
    x = tokens(rows, seed=rows)
    norm = layer.post_attention_layernorm
    other = exact.model.layers[1]
    true = x.astype(mx.float32) + other.mlp(other.post_attention_layernorm(x.astype(mx.float32))[None])[0]
    theirs = x + layer.mlp(norm(x)[None])[0]
    ours = mixture.ask(mixture.prepare(x, norm), layer.mlp, norm.eps, following)
    assert off(ours.now, true) <= off(theirs, true) * 1.05
    # What the next layer begins with.
    again = mixture.prepare(ours.now, following)
    assert mx.array_equal(ours.next, again.next) and mx.array_equal(ours.parts, again.parts)


@pytest.mark.parametrize("rows", WIDE_ROWS)
def test_expert_tiles_match_the_serial_route(words: Any, rows: int) -> None:
    """A near tie can change experts in float32. Even then every serial bit must agree."""
    layer, following = words.model.layers[1], words.model.layers[2].input_layernorm
    norm = layer.post_attention_layernorm
    x = tokens(rows, seed=rows)

    def answers(batch: Any) -> Any:
        return mixture.ask(mixture.prepare(batch, norm), layer.mlp, norm.eps, following)

    serial = [answers(x[i : i + 1]) for i in range(rows)]
    batch = answers(x)
    for part in ("now", "next", "parts"):
        assert mx.array_equal(getattr(batch, part), mx.concatenate([getattr(one, part) for one in serial]))


@pytest.mark.parametrize("rows", [1, 7, 33, 64, 300, 1000])
@pytest.mark.parametrize("alike", [0.0, 0.9])
def test_the_experts_say_the_same_to_many_tokens(words: Any, exact: Any, rows: int, alike: float) -> None:
    """Also when nearly all of them ask the same ones, and others are asked by nobody."""
    x = (tokens(rows, seed=rows).astype(mx.float32) * (1 - alike) + tokens(1, seed=99).astype(mx.float32) * alike).astype(mx.bfloat16)
    mine, other = words.model.layers[1].mlp, exact.model.layers[1].mlp
    true = other(x.astype(mx.float32)[None])
    assert off(experts.answers(other, x.astype(mx.float32)[None]), true) < 2e-6
    ours, theirs = experts.answers(mine, x[None]), mine(x[None])
    assert ours.shape == true.shape
    # With 16 bits two experts can be wished for equally, and who of them is asked is chance: these tokens don't count.
    wishes = mx.sort(mine.gate(x), axis=-1)
    clear = mx.array([n for n, (last, after) in enumerate(zip(wishes[:, -4].tolist(), wishes[:, -5].tolist(), strict=True)) if last != after])
    assert off(ours[0][clear], true[0][clear]) <= off(theirs[0][clear], true[0][clear]) * 1.05


def test_who_reads_beside_a_token_changes_nothing_for_it(words: Any) -> None:
    mlp, x = words.model.layers[1].mlp, tokens(200)
    together = experts.answers(mlp, x)
    order = mx.array(random.Random(4).sample(range(200), 200))
    assert mx.array_equal(experts.answers(mlp, x[order]), together[order])
    assert mx.array_equal(experts.answers(mlp, x[50:123]), together[50:123])


def test_equal_wishes_are_settled_and_nothing_is_asked_that_is_not_there(words: Any) -> None:
    layer = words.model.layers[1]
    gate, x = layer.mlp.gate, tokens(3)
    before = gate.scales, gate.biases
    gate.scales, gate.biases = (mx.zeros_like(a) for a in before)
    norm = layer.post_attention_layernorm
    ours = mixture.ask(mixture.prepare(x, norm), layer.mlp, norm.eps, norm)
    asked = mx.broadcast_to(mx.arange(4), (3, 4))
    y = norm(x)
    theirs = x + layer.mlp.switch_mlp(y[None], asked[None])[0].mean(axis=1) + mx.sigmoid(layer.mlp.shared_expert_gate(y)) * layer.mlp.shared_expert(y)
    assert off(ours.now, theirs) < 0.01
    bad = mixture.ask(mixture.prepare(x * mx.nan, norm), layer.mlp, norm.eps, norm)
    mx.eval(bad.now)
    gate.scales, gate.biases = before


@pytest.mark.parametrize("pieces", [[1] * 9, [3, 1, 5], [8, 16, 1], [2, 2, 2, 2]])
def test_the_delta_rule_says_the_same(words: Any, exact: Any, pieces: list[int]) -> None:
    from mlx_vlm.models.cache import ArraysCache

    layer, other = words.model.layers[1], exact.model.layers[1]
    norm, how = layer.input_layernorm, layer.linear_attn
    x = tokens(sum(pieces) + 20, seed=5)
    true_layer, true_norm = other.linear_attn, other.input_layernorm
    true_kept, their_kept, our_kept = ArraysCache(2), ArraysCache(2), mixture.Summary(how)
    # They begin with something read by the library, in our cache too.
    for kept, one, before, y in ((true_kept, true_layer, true_norm, x.astype(mx.float32)), (their_kept, how, norm, x), (our_kept, how, norm, x)):
        one(before(y[:20])[None], cache=kept)
    at = 20
    for rows in pieces:
        y = x[at : at + rows]
        at += rows
        true = y.astype(mx.float32) + true_layer(true_norm(y.astype(mx.float32))[None], cache=true_kept)[0]
        theirs = y + how(norm(y)[None], cache=their_kept)[0]
        token = mixture.prepare(y, norm)
        found, total = mixture.summed(how, our_kept.places(x.dtype), our_kept.now(tokens=rows), token, norm.eps)
        our_kept.wrote(rows, total)
        ours = mixture.leave(found, how.out_proj, y, layer.post_attention_layernorm)
        assert off(ours.now, true) <= off(theirs, true) * 1.1
    # What is kept, in the library's form.
    for mine, theirs_, true_ in zip(our_kept.cache, their_kept.cache, true_kept.cache, strict=True):
        assert mine.shape == true_.shape
        assert off(mine, true_) <= off(theirs_, true_) * 1.1


@pytest.mark.parametrize("pieces", [[1] * 5, [3, 1, 5], [8, 16, 1]])
@pytest.mark.parametrize("begin", [20, 600])
def test_looking_back_finds_the_same(words: Any, exact: Any, pieces: list[int], begin: int) -> None:
    from mlx_vlm.models.cache import KVCache

    layer, other = words.model.layers[3], exact.model.layers[3]
    norm, how = layer.input_layernorm, layer.self_attn
    x = tokens(sum(pieces) + begin, seed=6)
    true_layer, true_norm = other.self_attn, other.input_layernorm
    kept_by = (KVCache(), KVCache(), mixture.Kept())
    for kept, one, before, y in zip(kept_by, (true_layer, how, how), (true_norm, norm, norm), (x.astype(mx.float32), x, x), strict=True):
        one(before(y[:begin])[None], cache=kept, mask="causal")
    at = begin
    for rows in pieces:
        y = x[at : at + rows]
        mask = "causal" if rows > 1 else None
        true = y.astype(mx.float32) + true_layer(true_norm(y.astype(mx.float32))[None], cache=kept_by[0], mask=mask)[0]
        theirs = y + how(norm(y)[None], cache=kept_by[1], mask=mask)[0]
        kept_by[2].make_room(rows, 2, 32, x.dtype)
        now = mx.array([at, at, 0, 0, 0, 0, 0, 0], mx.int32)
        found, written_down = mixture.looked_up(how, kept_by[2].places(x.dtype), now, mixture.prepare(y, norm), norm.eps)
        kept_by[2].wrote(rows, written_down)
        ours = mixture.leave(found, how.o_proj, y, layer.post_attention_layernorm)
        assert off(ours.now, true) <= off(theirs, true) * 1.1
        at += rows
    assert kept_by[2].offset == at
    for mine, true_ in zip(kept_by[2].state, kept_by[0].state, strict=True):
        assert off(mine, true_) < 0.01


def told(words: Any, sizes: list[int], quick: Any, cache: list[Any], ids: list[int], at: int = 0) -> list[Any]:
    out = []
    for size in sizes:
        out.append(quick(mx.array(ids[at : at + size]), cache, at))
        at += size
    mx.eval(out)
    return out


def test_a_plan_does_not_depend_on_the_previous_width(words: Any) -> None:
    traced = []

    class Counted(mixture.QuickMixture):
        def _pass(self, tokens: Any, now: Any, kept: list[Any], last_only: int) -> Any:
            traced.append(tokens.size)
            return super()._pass(tokens, now, kept, last_only)

    quick = Counted(words)
    out = told(words, [1, 4, 1, 1, 4, 4], quick, quick.make_cache(), some(15))
    assert traced == [1, 4]
    alone = told(words, [1] * 15, quick, quick.make_cache(), some(15))
    assert mx.array_equal(mx.concatenate(out), mx.concatenate(alone))


def test_a_token_gets_the_same_numbers_alone_and_among_others(words: Any) -> None:
    quick = mixture.QuickMixture(words)
    dice = random.Random(3)
    ids = [dice.randrange(WORDS - 10) for _ in range(700)]
    said = []
    for sizes in ([1] * 40, [16, 16, 8], [32, 8], [24, 16], [31, 9], [3, 7, 1, 1, 12, 16], [5] * 8):
        cache = quick.make_cache()
        words(mx.array([ids[:300]]), cache=cache)
        out = mx.concatenate(told(words, sizes, quick, cache, ids, 300))
        said.append((out, [a for kept in cache for a in kept.state]))
    for out, kept in said[1:]:
        assert mx.array_equal(out, said[0][0])
        assert all(mx.array_equal(a, b) for a, b in zip(kept, said[0][1], strict=True))


# --- As a whole model -----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def tiny(words: Any, tmp_path_factory: pytest.TempPathFactory) -> Any:
    """The same model from a folder, the way the engine loads it. With 32 bits: with fewer the library's own
    results depend on how a text is cut, because another expert is asked now and then."""
    import mlx.nn as nn
    from mlx.utils import tree_flatten
    from mlx_vlm.models.qwen3_5_moe import Model, ModelConfig

    mx.set_default_device(mx.gpu)
    whole = Model(ModelConfig.from_dict(TINY))
    nn.quantize(whole, group_size=64, bits=4, class_predicate=lambda name, module: "vision" not in name and packed(name, module))
    mine = {name.replace(".layer.", "."): a for name, a in tree_flatten(words.parameters())}
    for number, layer in enumerate(words.model.layers):
        mine |= {f"model.layers.{number}.{name}": a for name, a in tree_flatten(layer.layer.parameters())}
    named = {name: mine.get(name.removeprefix("language_model."), a) for name, a in tree_flatten(whole.parameters())}
    named = {name: a.astype(mx.float32) if mx.issubdtype(a.dtype, mx.floating) else a for name, a in named.items()}
    bits: dict[str, Any] = {"group_size": 64, "bits": 4, "mode": "affine"}
    for name, layer in whole.named_modules():
        if getattr(layer, "bits", 0) == 8:
            bits[name] = {"group_size": 64, "bits": 8, "mode": "affine"}
    folder = tmp_path_factory.mktemp("mixture")
    (folder / "config.json").write_text(json.dumps({**TINY, "quantization": bits, "quantization_config": bits}))
    mx.save_safetensors(str(folder / "model.safetensors"), named, {"format": "mlx"})
    machine = machines.Machine(folder, lambda share: None)
    assert machine._few
    return machine


def some(count: int, seed: int = 1) -> list[int]:
    dice = random.Random(seed)
    return [dice.randrange(WORDS - 10) for _ in range(count)]


def plain(tiny: Any, tokens: list[int]) -> Any:
    """What the library says after all of these, read at once and with nothing kept."""
    tiny.words._rope_deltas = tiny.words._position_ids = None
    out = tiny.words(mx.array([tokens]), cache=tiny.words.make_cache()).logits[0]
    mx.eval(out)
    return out


def close(one: Any, other: Any) -> bool:
    return off(one, other) < 1e-3


def read(tiny: Any, state: Any, tokens: list[int]) -> Any:
    return tiny.read(state, tokens, lambda done: None)[-1]


def test_long_and_short_pieces_in_turns(tiny: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(machines, "AT_ONCE", 100)
    tokens, state, at = some(1500), tiny.fresh(), 0
    for size in (330, 1, 1, 7, 100, 16, 17, 3, 250, 1, 12, 500):
        last = read(tiny, state, tokens[at : at + size])
        at += size
        assert state.length == at and close(last, plain(tiny, tokens[:at])[-1])


@pytest.mark.parametrize("length, stops", [(5, [5]), (9, [8, 9]), (15, [8, 12, 14, 15]), (16, [8, 16])])
def test_short_reads_reuse_writing_widths(tiny: Any, length: int, stops: list[int]) -> None:
    tokens = some(length)
    whole, split = tiny.fresh(), tiny.fresh()
    expected = tiny._read_piece(whole, tokens, lambda _: None, True)
    done: list[int] = []
    actual = tiny.read(split, tokens, done.append)
    assert done == stops and split.length == whole.length == length
    assert mx.array_equal(actual, expected)
    for left, right in zip(whole.caches, split.caches, strict=True):
        assert all(mx.array_equal(a, b) for a, b in zip(left.state, right.state, strict=True))


def test_rows_that_are_taken_back(tiny: Any) -> None:
    tokens, state = some(300), tiny.fresh()
    read(tiny, state, tokens)
    for rows, kept in ((8, 1), (8, 3), (2, 2), (8, 8), (16, 2), (24, 5), (8, 8), (16, 16), (3, 1), (32, 30), (4, 4)):
        new = some(rows, seed=len(tokens))
        state.try_rows(rows)
        assert close(tiny.step(state, mx.array(new)), plain(tiny, [*tokens, *new])[-rows:])
        state.keep_rows(kept, rows)
        tokens += new[:kept]
        assert state.length == len(tokens)
    assert close(read(tiny, state, some(40, seed=2)), plain(tiny, [*tokens, *some(40, seed=2)])[-1])


@pytest.mark.parametrize("before", [0, 5])
def test_marks_copies_and_files(tiny: Any, tmp_path: Path, before: int) -> None:
    """Also a mark that is taken while the sum is some tokens behind."""
    tokens, state = some(300), tiny.fresh()
    read(tiny, state, tokens)
    if before:
        state.try_rows(8)
        tiny.step(state, mx.array(some(8, seed=4)))
        state.keep_rows(before, 8)
        tokens += some(8, seed=4)[:before]
    mark, more, other = state.mark(), some(33, seed=6), some(9, seed=5)
    for token in more:
        tiny.step(state, mx.array([token]))
    expected = plain(tiny, [*tokens, *other])[-1]
    assert close(read(tiny, state.branch(mark, len(tokens)), other), expected)
    state.write(tmp_path / "kept.safetensors", {}, [mark, state.mark()])
    again = tiny.fresh()
    _, marks = again.read(tmp_path / "kept.safetensors")
    for going_on in (state, again):
        assert close(read(tiny, going_on, other), plain(tiny, [*tokens, *more, *other])[-1])
    for place, back in ((state, mark), (again, marks[0])):
        place.return_to(back)
        assert close(read(tiny, place, other), expected)


def test_two_long_drafts_can_wrap_the_ring(words: Any) -> None:
    quick = mixture.QuickMixture(words)
    ids = some(250, seed=6)
    caches = quick.make_cache()
    alone = quick.make_cache()
    for state in (caches, alone):
        mx.eval(quick(mx.array(ids[:8]), state, 0))
    at = 8
    for keep in (32, 31, 32, 3, 32, 1):
        for cache in caches:
            if isinstance(cache, mixture.Summary):
                cache.start_speculation(32)
        batch = quick(mx.array(ids[at : at + 32]), caches, at)
        serial = mx.concatenate(told(words, [1] * keep, quick, alone, ids, at))
        assert mx.array_equal(batch[:keep], serial)
        for cache in caches:
            if isinstance(cache, mixture.Summary):
                cache.commit_speculation([keep], 32)
            else:
                cache.trim(32 - keep)
        at += keep
    assert mx.array_equal(quick(mx.array([7]), caches, at), quick(mx.array([7]), alone, at))


def test_only_the_convolution_tail_stays_in_memory(words: Any) -> None:
    cache = mixture.Summary(words.model.layers[0].linear_attn)
    x = mx.arange(1024 * 512).reshape(1, 1024, 512)
    tail = cache.update_window(0, x, 3)
    mx.synchronize()
    assert mx.get_array_buffer_size(tail) < x.nbytes // 10
    assert mx.array_equal(tail, x[:, -3:])
    assert mx.array_equal(cache.update_window(0, x, 3, lengths=mx.array([100])), x[:, 100:103])


def test_the_mixture_does_not_reserve_an_extra_copy(tiny: Any) -> None:
    previous = mx.set_cache_limit(0)
    try:
        state = tiny.fresh()
        first = tiny.read(state, some(50), lambda done: None)
        assert mx.set_cache_limit(0) == machines._MIXTURE_CACHE
        tiny.write(state, first, How(Guesser(Lookup(), Costs(mixture=True)), frozenset(), 10, lambda: False))
        assert mx.set_cache_limit(0) == machines._MIXTURE_CACHE
    finally:
        mx.set_cache_limit(previous)


def test_a_mark_keeps_little(tiny: Any) -> None:
    """Three tokens and the sum, not the whole piece that was read last."""
    read(tiny, tiny.fresh(), some(1000))
    before, state = in_use(), tiny.fresh()
    read(tiny, state, some(1000))
    mark = state.mark()
    assert mark.bytes == 6 * (3 * 256 * 4 + 4 * 32 * 32 * 4)
    del state
    assert in_use() - before < 1.5 * mark.bytes


def test_stopping_in_the_middle(tiny: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    class Enough(Exception):
        pass

    monkeypatch.setattr(machines, "AT_ONCE", 100)
    tokens, state = some(450), tiny.fresh()
    read(tiny, state, tokens[:37])
    for token in tokens[37:50]:
        tiny.step(state, mx.array([token]))

    def told(done: int) -> None:
        if done > 230:
            raise Enough

    with pytest.raises(Enough):
        tiny.read(state, tokens[50:], told)
    assert state.length == 250
    assert close(read(tiny, state, tokens[250:]), plain(tiny, tokens)[-1])


def in_use() -> int:
    """How much memory MLX has given away, after everything that runs has ended."""
    mx.synchronize()
    time.sleep(0.05)
    mx.clear_cache()
    return int(mx.get_active_memory())


def cheap() -> Costs:
    """Guesses cost nothing, so there are always some."""
    costs = Costs()
    costs._share = costs._helped = {size: 1.0 for size, _ in Costs._USUAL}
    costs.learn = lambda *_, **__: None  # type: ignore[method-assign]
    return costs


class Never(Guesser):
    def plan(self, room: int, sure: Any = ()) -> Any:
        return NOTHING


def written(machine: Any, tokens: list[int], guesser: Guesser, most: int = 150, **how: Any) -> tuple[list[int], Any]:
    state = machine.fresh()
    first = machine.read(state, tokens, lambda done: None)
    guesser.lookup.add(tokens)
    guesser.lookup.begin(tokens[-32:])
    writer = machine.write(state, first, How(guesser, frozenset(), most, lambda: False, **how))
    new = [token for part in writer.run() for token in part]
    # All but the last one were read.
    assert state.length == len(tokens) + len(new) - 1
    more = some(20, seed=9)
    assert close(read(machine, state, [new[-1], *more]), plain(machine, [*tokens, *new, *more])[-1])
    return new, writer


@pytest.mark.parametrize("temperature", [0.0, 0.9])
def test_guesses_change_nothing(tiny: Any, monkeypatch: pytest.MonkeyPatch, temperature: float) -> None:
    from hypergravity_server.localmodels.mlx_worker import drafts, writing

    # More rows than these go through the library's layers, whose last digits are others.
    monkeypatch.setattr(drafts, "MOST", mixture.MOST - 1)
    monkeypatch.setattr(writing, "MOST", mixture.MOST - 1)
    tokens, how = some(90), {"temperature": temperature, "top_p": 0.9, "top_k": 40, "seed": 11}
    alone, writer = written(tiny, tokens, Never(Lookup(), Costs()), **how)
    assert len(alone) == 150 and writer.guessed == 0
    # A text that says it all already, with some wrong words in it.
    lookup = Lookup()
    lookup.add([5, 6, 7, *tokens[-10:], *alone[:60], 1, 2, 3, *alone[63:]])
    with_text, writer = written(tiny, tokens, Guesser(lookup, cheap()), **how)
    assert with_text == alone and writer.guessed > 100


@pytest.mark.parametrize("temperature", [0.0, 0.7, 1.3])
def test_mixture_copy_policy_keeps_the_serial_answer(tiny: Any, temperature: float) -> None:
    prompt = some(70)
    how = {"temperature": temperature, "top_p": 0.9, "top_k": 32, "seed": 567}
    alone, _ = written(tiny, prompt, Never(Lookup(), Costs()), most=85, **how)
    lookup = Lookup(pairs=True)
    lookup.add([*prompt[-10:], *alone[:31], 1, 2, 3, *alone[34:]])
    copied, writer = written(tiny, prompt, Guesser(lookup, Costs(mixture=True)), most=85, **how)
    assert copied == alone and writer.guessed > 55


def test_a_stop_while_the_next_token_is_on_its_way(tiny: Any) -> None:
    tokens, state, new = some(200), tiny.fresh(), []
    first = tiny.read(state, tokens, lambda done: None)
    how = How(Never(Lookup(), Costs()), frozenset(), 50, lambda: len(new) >= 4)
    for part in tiny.write(state, first, how).run():
        new += part
    assert len(new) == 4 and state.length == len(tokens) + 3
    more = some(20, seed=9)
    assert close(read(tiny, state, [new[-1], *more]), plain(tiny, [*tokens, *new, *more])[-1])


def test_packing_a_helper_leaves_the_target_and_its_answers_alone(tiny: Any, tmp_path: Path) -> None:
    from mlx.utils import tree_flatten
    from mlx_vlm.speculative.drafters.dflash2.config import DFlash2Config
    from mlx_vlm.speculative.drafters.dflash2.dflash2 import DFlash2DraftModel

    config = {
        "architectures": ["DFlash2DraftModel"], "model_type": "qwen3", "hidden_size": 128, "intermediate_size": 256,
        "num_hidden_layers": 2, "num_attention_heads": 4, "num_key_value_heads": 2, "head_dim": 32, "rms_norm_eps": 1e-5,
        "rope_parameters": {"rope_theta": 500000.0, "rope_type": "default"}, "vocab_size": WORDS,
        "max_position_embeddings": 4096, "hidden_act": "silu", "is_causal": False, "num_target_layers": 8,
        "sliding_window": 64, "layer_types": ["sliding_attention"] * 2,
        "dflash_config": {
            "block_size": 8, "mask_token_id": 319, "target_layer_ids": [1, 3, 4], "conv_kernel_size": 2,
            "conv_group_size": 16, "selector_rank": 8, "selector_top_k": 4,
        },
    }
    net = DFlash2DraftModel(DFlash2Config.from_dict(config))
    (tmp_path / "config.json").write_text(json.dumps(config))
    mx.save_safetensors(str(tmp_path / "model.safetensors"), dict(tree_flatten(net.parameters())), {"format": "mlx"})
    prompt = some(75)
    head, table = tiny.words.lm_head, tiny.words.model.embed_tokens
    how = {"most": 40, "temperature": 0.7, "seed": 9}
    alone, _ = written(tiny, prompt, Never(Lookup(), Costs()), **how)
    try:
        tiny.add_helper(tmp_path)
        assert tiny.helper._net.layers[0].self_attn.q_proj.bits == 4
        assert tiny.words.lm_head is head and tiny.words.model.embed_tokens is table
        guesser = Guesser(Lookup(pairs=True), Costs(mixture=True), tiny.helper_most)
        assert guesser.plan(7).source == "helper"
        helped, _ = written(tiny, prompt, guesser, **how)
        assert helped == alone
    finally:
        tiny.helper = None
        tiny.watch.wanted = ()
