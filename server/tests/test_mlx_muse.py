"""The quick layers of Muse Glimmer against the library's own, with a tiny model of random numbers.

They need MLX and a graphics chip, see test_mlx_machine.py.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

mx = pytest.importorskip("mlx.core")
pytest.importorskip("mlx_vlm")

from hypergravity_server.localmodels.mlx_worker import machine, muse  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.networks import open_networks  # noqa: E402

from test_mlx_machine import TINY, words  # noqa: E402


@pytest.fixture(autouse=True)
def chip() -> Iterator[None]:
    if not mx.metal.is_available():
        pytest.skip("no graphics chip")
    before = mx.default_device()
    mx.set_default_device(mx.gpu)
    open_networks()
    yield
    mx.set_default_device(before)


def equal(one: Any, other: Any) -> float:
    """The share of numbers that are the very same."""
    return float(mx.mean(one == other))


@pytest.mark.parametrize("rows", [1, 8, 40])
def test_each_step_rounds_like_the_library(rows: int) -> None:
    from mlx_vlm.models.muse_glimmer.language import CenteredRMSNorm, RMSNormNoScale, _prepare_mlp_input
    from mlx_vlm.models.rope_utils import EagerRoPE

    mx.random.seed(rows)
    size, half = 6656, mx.bfloat16
    before, found = (mx.random.normal((1, rows, size)).astype(half) * 3 for _ in range(2))
    one, other = CenteredRMSNorm(size, 1e-8), CenteredRMSNorm(size, 1e-5)
    one.weight, other.weight = ((mx.random.normal((size,)) * 0.2).astype(half) for _ in range(2))
    theirs = _prepare_mlp_input(before, found, one.weight, other.weight, one.eps, other.eps)
    ours = muse.add_and_norm(before, found, one, other)
    assert min(equal(a, b) for a, b in zip(theirs, ours, strict=True)) > 0.999

    norm, rope = RMSNormNoScale(1e-5), EagerRoPE(128, base=500000.0)
    x = mx.random.normal((1, rows, 32 * 128)).astype(half) * 2
    for turned in (True, False):
        queries = norm(x.reshape(1, rows, 32, 128))
        queries = (queries.astype(mx.float32) * 3.87).astype(half).transpose(0, 2, 1, 3)
        theirs = rope(queries, offset=5000) if turned else queries
        turns = rope._frequencies if turned else None
        ours = muse.heads(x, 32, eps=1e-5, turns=turns, position=5000, scale=3.87)
        assert equal(theirs, ours) > 0.999


def test_the_quick_layers_say_the_same() -> None:
    from mlx.utils import tree_map
    from mlx_vlm.models.muse_glimmer import Model, ModelConfig

    mx.random.seed(3)
    network = Model(ModelConfig.from_dict(TINY)).language_model
    network.update(tree_map(lambda a: mx.random.normal(a.shape) * (0.3 if a.ndim > 1 else 0.05), network.parameters()))
    watch = machine._Watch(len(network.model.layers))
    said: list[Any] = []
    kept: list[Any] = []
    for quick in (False, True):
        if quick:
            network.model.layers = [machine._Layer(layer, n, watch) for n, layer in enumerate(network.model.layers)]
            assert muse.fits(network.model)
            network.model = muse.QuickMuse(network.model)
        cache = network.make_cache()
        # A long piece, single tokens, and a few at once, past the end of the window.
        tokens, out, at = words(90), [], 0
        for size in (50, 1, 1, 8, 30):
            out.append(network(mx.array([tokens[at : at + size]]), cache=cache).logits[0])
            at += size
        said.append(mx.concatenate(out))
        kept.append([a for layer in cache for a in layer.state])
    assert max(float(mx.abs(a - b).max() / mx.abs(a).max()) for a, b in zip(*kept, strict=True)) < 1e-4
    assert float(mx.abs(said[0] - said[1]).max()) < 1e-3
