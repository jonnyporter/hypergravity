"""The experts' own kernel for long texts, taught to the layers of a mixture model.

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
from hypergravity_server.localmodels.mlx_worker.watch import Watch  # noqa: E402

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
    if not mx.metal.is_available():
        pytest.skip("no graphics chip")
    before = mx.default_device()
    mx.set_default_device(mx.gpu)
    yield
    mx.set_default_device(before)


def _packed(bits: int = 4) -> Any:
    def predicate(layer_name: str, module: Any) -> Any:
        if not hasattr(module, "to_quantized"):
            return False
        return {"group_size": 64, "bits": 8 if layer_name.endswith(("mlp.gate", "shared_expert_gate")) else bits}

    return predicate


def _dice(name: str, a: Any) -> Any:
    if name.endswith("A_log"):
        return mx.log(mx.random.uniform(0.5, 12, a.shape))
    if name.endswith("dt_bias"):
        return mx.random.uniform(-5, -1, a.shape)
    if a.ndim == 1:
        return mx.random.uniform(0.6, 1.4, a.shape)
    if name.endswith("conv1d.weight"):
        return mx.random.normal(a.shape) * 0.5
    return mx.random.normal(a.shape) * (2.0 if name.endswith("mlp.gate.weight") else 1.0) * a.shape[-1] ** -0.5


def make_words(seed: int = 11, bits: int = 4) -> Any:
    """A small language model of this family with random weights in 32 bits."""
    import mlx.nn as nn
    from mlx.utils import tree_map_with_path
    from mlx_vlm.models.qwen3_5_moe import Model, ModelConfig

    mx.random.seed(seed)
    network = Model(ModelConfig.from_dict(TINY)).language_model
    network.update(tree_map_with_path(_dice, network.parameters()))
    nn.quantize(network, group_size=64, bits=bits, class_predicate=_packed(bits))
    network.eval()
    mx.eval(network.parameters())
    return network


@pytest.fixture(scope="module")
def pair() -> tuple[Any, Any]:
    """Two copies with the same weights: the library's own, and one taught with Watch."""
    plain, taught = make_words(11), make_words(11)
    Watch(taught.model.layers)
    assert experts.teach(taught.model.layers)
    return plain, taught


def off(one: Any, true: Any) -> float:
    """How far this is from what is true, as a share of how large that is."""
    one, true = one.astype(mx.float32), true.astype(mx.float32)
    return float(mx.sqrt(mx.mean((one - true) ** 2) / mx.mean(true**2)))


def some(count: int, seed: int = 1) -> list[int]:
    dice = random.Random(seed)
    return [dice.randrange(WORDS - 10) for _ in range(count)]


def vectors(count: int, seed: int = 1, size: int = 128) -> Any:
    mx.random.seed(seed)
    return mx.random.normal((1, count, size)) * 2


def read_pieces(network: Any, ids: list[int], pieces: list[int]) -> Any:
    cache, at, last = network.make_cache(), 0, None
    for size in pieces:
        positions = mx.broadcast_to(mx.arange(at, at + size, dtype=mx.int32), (3, 1, size))
        last = network(mx.array([ids[at : at + size]]), cache=cache, position_ids=positions).logits[0, -1]
        at += size
    mx.eval(last)
    return last


def _spy(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, ...]]:
    seen: list[tuple[int, ...]] = []
    usual = experts.answers

    def tracked(mlp: Any, x: mx.array) -> mx.array:
        seen.append(x.shape)
        return usual(mlp, x)

    monkeypatch.setattr(experts, "answers", tracked)
    return seen


def test_long_text_in_pieces_matches_the_library(pair: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    plain, taught = pair
    ids = some(1000, seed=3)
    pieces = [64, 17, 127, 1, 65, 63, 211, 16, 436]
    assert sum(pieces) == 1000
    seen = _spy(monkeypatch)
    expected = read_pieces(plain, ids, pieces)
    assert not seen
    found = read_pieces(taught, ids, pieces)
    assert off(found, expected) < 2e-5
    long_pieces = [size for size in pieces if size >= experts.LEAST]
    assert [shape[1] for shape in seen] == [size for size in long_pieces for _ in range(len(taught.model.layers))]
    # Also all 1,000 tokens in a single piece.
    seen.clear()
    assert off(read_pieces(taught, ids, [1000]), read_pieces(plain, ids, [1000])) < 2e-5
    assert seen == [(1, 1000, 128)] * len(taught.model.layers)


def test_a_token_does_not_depend_on_its_neighbours(pair: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    plain, taught = pair
    plain_mlp, fast_mlp = plain.model.layers[1].mlp, taught.model.layers[1].mlp
    seen = _spy(monkeypatch)
    token = vectors(1, seed=21)
    alone = plain_mlp(token)[0, 0]
    assert not seen
    for place in (0, 37, experts.LEAST - 1):
        short_in = vectors(experts.LEAST, seed=30 + place)
        short_in[0, place] = token[0, 0]
        long_in = vectors(700, seed=60 + place)
        spot = (place * 11) % 700
        long_in[0, spot] = token[0, 0]
        seen.clear()
        short_out = fast_mlp(short_in)[0, place]
        long_out = fast_mlp(long_in)[0, spot]
        assert seen == [(1, experts.LEAST, 128), (1, 700, 128)]
        assert off(short_out, long_out) < 2e-5
        assert off(short_out, alone) < 2e-5
        assert off(long_out, alone) < 2e-5


@pytest.mark.parametrize("count", [64, 65, 127, 1000, 2048])
def test_lengths_match_the_library(pair: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch, count: int) -> None:
    plain, taught = pair
    seen = _spy(monkeypatch)
    x = vectors(count, seed=count)
    expected = plain.model.layers[1].mlp(x)
    assert not seen
    found = taught.model.layers[1].mlp(x)
    assert seen == [(1, count, 128)]
    assert found.shape == expected.shape and found.dtype == expected.dtype
    assert off(found, expected) < 2e-5


def test_eight_bit_experts_also_work(monkeypatch: pytest.MonkeyPatch) -> None:
    plain, taught = make_words(17, bits=8), make_words(17, bits=8)
    assert experts.teach(taught.model.layers)
    seen = _spy(monkeypatch)
    x = vectors(65, seed=9)
    expected = plain.model.layers[1].mlp(x)
    assert not seen
    found = taught.model.layers[1].mlp(x)
    assert seen == [(1, 65, 128)]
    assert off(found, expected) < 2e-5


def _set_gate_wishes(mlp: Any, wishes: list[float]) -> None:
    """Makes the gate return `sum(x) * wishes[e]` for each expert e."""
    gate = mlp.gate
    gate.weight = mx.zeros_like(gate.weight)
    gate.scales = mx.zeros_like(gate.scales)
    gate.biases = mx.repeat(mx.array(wishes, mx.float32)[:, None], gate.biases.shape[1], axis=1)
    mx.eval(gate.weight, gate.scales, gate.biases)


def _positive_vectors(count: int, seed: int) -> Any:
    x = vectors(count, seed=seed)
    return x - mx.mean(x, axis=-1, keepdims=True) + 1.0


def test_equal_wishes_are_settled_consistently(monkeypatch: pytest.MonkeyPatch) -> None:
    plain, taught = make_words(13), make_words(13)
    assert experts.teach(taught.model.layers)
    plain_mlp, fast_mlp = plain.model.layers[1].mlp, taught.model.layers[1].mlp
    seen = _spy(monkeypatch)
    x = _positive_vectors(65, seed=4)

    # Two pairs tied inside top-4, including two experts (5 and 37) in the same SIMD lane.
    inside = [-0.02] * 40
    inside[3] = inside[11] = 0.02
    inside[5] = inside[37] = 0.01
    _set_gate_wishes(plain_mlp, inside)
    _set_gate_wishes(fast_mlp, inside)
    expected_inside = plain_mlp(x)
    assert not seen
    found_inside = fast_mlp(x)
    assert seen == [(1, 65, 128)]
    assert off(found_inside, expected_inside) < 2e-5

    # Two experts (7 and 39, same lane) tied at the 4th slot: the lower number wins.
    boundary = [-0.02] * 40
    boundary[1], boundary[2], boundary[3] = 0.02, 0.015, 0.01
    boundary[7] = boundary[39] = 0.005
    _set_gate_wishes(fast_mlp, boundary)
    wishes = fast_mlp.gate(x)
    chosen = mx.broadcast_to(mx.array([1, 2, 3, 7]), (1, 65, 4))
    shares = mx.softmax(mx.take_along_axis(wishes, chosen, axis=-1), axis=-1)
    shared = mx.sigmoid(fast_mlp.shared_expert_gate(x)) * fast_mlp.shared_expert(x)
    expected = (fast_mlp.switch_mlp(x, chosen) * shares[..., None]).sum(axis=-2) + shared
    seen.clear()
    found = fast_mlp(x)
    assert seen == [(1, 65, 128)]
    assert off(found, expected) < 2e-5
    other = mx.broadcast_to(mx.array([1, 2, 3, 39]), (1, 65, 4))
    wrong = (fast_mlp.switch_mlp(x, other) * shares[..., None]).sum(axis=-2) + shared
    assert off(found, wrong) > 1e-2

    # All experts wished for equally: the first four win with equal shares.
    _set_gate_wishes(fast_mlp, [0.0] * 40)
    first = mx.broadcast_to(mx.arange(4), (1, 65, 4))
    expected_all = fast_mlp.switch_mlp(x, first).mean(axis=-2) + shared
    seen.clear()
    found_all = fast_mlp(x)
    assert seen == [(1, 65, 128)]
    assert off(found_all, expected_all) < 2e-5


@pytest.mark.parametrize("count", [65, 2048])
def test_all_tokens_for_the_same_experts(monkeypatch: pytest.MonkeyPatch, count: int) -> None:
    plain, taught = make_words(15), make_words(15)
    assert experts.teach(taught.model.layers)
    plain_mlp, fast_mlp = plain.model.layers[1].mlp, taught.model.layers[1].mlp
    seen = _spy(monkeypatch)
    wishes = [-0.02] * 40
    wishes[0], wishes[1], wishes[2], wishes[3] = 0.02, 0.015, 0.01, 0.005
    _set_gate_wishes(plain_mlp, wishes)
    _set_gate_wishes(fast_mlp, wishes)
    x = _positive_vectors(count, seed=count + 2)
    expected = plain_mlp(x)
    assert not seen
    found = fast_mlp(x)
    assert seen == [(1, count, 128)]
    assert off(found, expected) < 2e-5


def test_experts_that_nobody_wants(monkeypatch: pytest.MonkeyPatch) -> None:
    plain, taught = make_words(19), make_words(19)
    assert experts.teach(taught.model.layers)
    plain_mlp, fast_mlp = plain.model.layers[1].mlp, taught.model.layers[1].mlp
    seen = _spy(monkeypatch)
    unwanted = (0, 19, 39)
    for mlp in (plain_mlp, fast_mlp):
        gate = mlp.gate
        weight, scales, biases = gate.weight + 0, gate.scales + 0, gate.biases + 0
        for index in unwanted:
            weight[index] = 0
            scales[index] = 0
            biases[index] = -1.0
        gate.weight, gate.scales, gate.biases = weight, scales, biases
        mx.eval(gate.weight, gate.scales, gate.biases)
    x = _positive_vectors(127, seed=8)
    picked = set(mx.argpartition(-plain_mlp.gate(x), kth=3, axis=-1)[..., :4].reshape(-1).tolist())
    assert picked.isdisjoint(unwanted) and len(picked) > 10
    expected = plain_mlp(x)
    assert not seen
    found = fast_mlp(x)
    assert seen == [(1, 127, 128)]
    assert off(found, expected) < 2e-5


def test_library_handles_short_batched_pictures_and_training(pair: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    plain, taught = pair
    plain_mlp, fast_mlp = plain.model.layers[1].mlp, taught.model.layers[1].mlp
    seen = _spy(monkeypatch)

    # Fewer tokens, more than one batch, 4D picture (with shape[1] >= LEAST), and 2D tensors stay with the library.
    for x in (
        vectors(experts.LEAST - 1, seed=1),
        vectors(experts.LEAST * 2, seed=2).reshape(2, experts.LEAST, 128),
        vectors(experts.LEAST * 2, seed=3).reshape(1, experts.LEAST, 2, 128),
        vectors(experts.LEAST, seed=5)[0],
        vectors(1, seed=6)[0],
    ):
        seen.clear()
        assert off(fast_mlp(x), plain_mlp(x)) < 2e-5
        assert not seen

    # Training also stays with the library, and eval turns the kernel back on.
    x = vectors(experts.LEAST, seed=4)
    try:
        fast_mlp.train()
        seen.clear()
        assert off(fast_mlp(x), plain_mlp(x)) < 2e-5
        assert not seen
    finally:
        fast_mlp.eval()
    seen.clear()
    assert off(fast_mlp(x), plain_mlp(x)) < 2e-5
    assert seen == [(1, experts.LEAST, 128)]


def test_another_form_changes_nothing_and_other_models_keep_their_class() -> None:
    import mlx.nn as nn
    from mlx.utils import tree_flatten

    first, second = make_words(23), make_words(24)
    original = type(first.model.layers[0].mlp)
    assert type(second.model.layers[0].mlp) is original
    assert not experts.teach([])

    # One layer with another form: none of the layers is changed.
    saved = first.model.layers[5].mlp
    for bad in (nn.Linear(128, 128), saved.shared_expert):
        first.model.layers[5].mlp = bad
        before = [type(layer.mlp) for layer in first.model.layers]
        assert not experts.teach(first.model.layers)
        assert [type(layer.mlp) for layer in first.model.layers] == before
    first.model.layers[5].mlp = saved

    saved.norm_topk_prob = False
    assert not experts.teach(first.model.layers)
    assert all(type(layer.mlp) is original for layer in first.model.layers)
    saved.norm_topk_prob = True

    down = saved.switch_mlp.down_proj
    saved.switch_mlp.down_proj = nn.Linear(64, 128)
    assert not experts.teach(first.model.layers)
    assert all(type(layer.mlp) is original for layer in first.model.layers)
    saved.switch_mlp.down_proj = down

    # Teaching the first model keeps weights in place and leaves the second model untouched.
    before_ids = [id(a) for _, a in tree_flatten(first.parameters())]
    assert experts.teach(first.model.layers)
    assert [id(a) for _, a in tree_flatten(first.parameters())] == before_ids
    taught_cls = type(first.model.layers[0].mlp)
    assert taught_cls is not original and issubclass(taught_cls, original)
    assert all(type(layer.mlp) is taught_cls for layer in first.model.layers)
    assert all(type(layer.mlp) is original for layer in second.model.layers)
    # Teaching again is a no-op.
    assert experts.teach(first.model.layers)
    assert all(type(layer.mlp) is taught_cls for layer in first.model.layers)


def _in_use() -> int:
    mx.synchronize()
    time.sleep(0.05)
    mx.clear_cache()
    return int(mx.get_active_memory())


def test_machine_uses_experts_for_long_texts_and_mixture_for_short(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import mlx.nn as nn
    from mlx.utils import tree_flatten, tree_map_with_path
    from mlx_vlm.models.qwen3_5_moe import Model, ModelConfig

    mx.random.seed(29)
    whole = Model(ModelConfig.from_dict(TINY))
    whole.language_model.update(tree_map_with_path(_dice, whole.language_model.parameters()))
    nn.quantize(whole, group_size=64, bits=4, class_predicate=lambda name, module: "vision" not in name and _packed(4)(name, module))
    named = {name: a.astype(mx.float32) if mx.issubdtype(a.dtype, mx.floating) else a for name, a in tree_flatten(whole.parameters())}
    bits: dict[str, Any] = {"group_size": 64, "bits": 4, "mode": "affine"}
    for name, layer in whole.named_modules():
        if getattr(layer, "bits", 0) == 8:
            bits[name] = {"group_size": 64, "bits": 8, "mode": "affine"}
    (tmp_path / "config.json").write_text(json.dumps({**TINY, "quantization": bits, "quantization_config": bits}))
    mx.save_safetensors(str(tmp_path / "model.safetensors"), named, {"format": "mlx"})

    machine = machines.Machine(tmp_path, lambda share: None)
    assert machine._few is not None
    assert not machine.words.training

    seen = _spy(monkeypatch)
    short_calls = 0
    usual_ask = mixture.ask

    def count_ask(*args: Any, **kwargs: Any) -> Any:
        nonlocal short_calls
        short_calls += 1
        return usual_ask(*args, **kwargs)

    monkeypatch.setattr(mixture, "ask", count_ask)

    # Warm up once, then check that short, medium, and long pieces take the right path and leave nothing behind.
    state = machine.fresh()
    machine.read(state, some(80, seed=1), lambda done: None)
    assert seen == [(1, 80, 128)] * len(machine.words.model.layers) and short_calls == 0

    seen.clear()
    short_calls = 0
    machine.read(state, some(12, seed=2), lambda done: None)
    assert short_calls > 0 and not seen

    seen.clear()
    short_calls = 0
    machine.read(state, some(30, seed=3), lambda done: None)
    assert short_calls == 0 and not seen

    del state
    before = _in_use()
    state = machine.fresh()
    machine.read(state, some(200, seed=4), lambda done: None)
    del state
    assert _in_use() - before < 256 * 1024
