"""Products of a few tokens: right, and the same to the last bit however many tokens go along."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

mx = pytest.importorskip("mlx.core")
nn = pytest.importorskip("mlx.nn")

from hypergravity_server.localmodels.mlx_worker import rows  # noqa: E402


@pytest.fixture(autouse=True)
def _taught() -> Iterator[None]:
    if not mx.metal.is_available():
        pytest.skip("needs a graphics chip")
    device = mx.default_device()
    mx.set_default_device(mx.gpu)
    calls = nn.QuantizedLinear.__call__, nn.QuantizedEmbedding.as_linear
    rows._taught.clear()
    rows.teach_rows()
    mx.random.seed(5)
    yield
    nn.QuantizedLinear.__call__, nn.QuantizedEmbedding.as_linear = calls
    rows._taught.clear()
    mx.set_default_device(device)


def _layer(size: int, wide: int, bits: int = 4, group: int = 64, bias: bool = False) -> Any:
    layer = nn.QuantizedLinear.from_linear(nn.Linear(size, wide, bias=bias), group, bits)
    layer.set_dtype(mx.bfloat16)
    return layer


def _weights(layer: Any) -> Any:
    wide = [layer[name].astype(mx.float32) for name in ("scales", "biases")]
    return mx.dequantize(layer["weight"], *wide, group_size=layer.group_size, bits=layer.bits)


def _tokens(count: int, size: int) -> Any:
    return (mx.random.normal((1, count, size)) * 1.3).astype(mx.bfloat16)


# Very small; more groups of numbers than parts; fewer, and outputs that can't be taken 32 at a time; an odd number of groups.
@pytest.mark.parametrize(("size", "wide"), [(64, 8), (1152, 512), (256, 2056), (2112, 4096)])
@pytest.mark.parametrize("bits", [4, 8])
def test_each_token_comes_out_the_same_alone_and_with_others(size: int, wide: int, bits: int) -> None:
    layer, x = _layer(size, wide, bits), _tokens(rows.MOST, size)
    found, exact = layer(x), x.astype(mx.float32) @ _weights(layer).T
    assert found.dtype == mx.bfloat16 and found.shape == exact.shape
    assert (mx.linalg.norm(found.astype(mx.float32) - exact) / mx.linalg.norm(exact)).item() < 0.003
    for count in range(1, rows.MOST):
        begin = (count * 5) % (rows.MOST - count + 1)
        assert mx.array_equal(layer(x[:, begin : begin + count]), found[:, begin : begin + count]).item()


@pytest.mark.parametrize("count", [2, 7])
def test_several_layers_share_what_is_prepared(count: int) -> None:
    layers, x = [_layer(256, 512), _layer(256, 64), _layer(256, 128, 8)], _tokens(count, 256)
    for layer, found in zip(layers, rows.several(layers, x), strict=True):
        assert mx.array_equal(found, layer(x)).item()


def test_a_bias_and_words_as_a_last_layer() -> None:
    layer, x = _layer(128, 64, bias=True), _tokens(5, 128)
    exact = x.astype(mx.float32) @ _weights(layer).T + layer.bias
    assert mx.abs(layer(x) - exact).max().item() < 0.1
    words = nn.QuantizedEmbedding.from_embedding(nn.Embedding(96, 128), 64, 4)
    words.set_dtype(mx.bfloat16)
    exact = x.astype(mx.float32) @ _weights(words).T
    assert mx.abs(words.as_linear(x) - exact).max().item() < 0.1


def test_the_library_does_the_others() -> None:
    x = _tokens(4, 256)
    assert rows.fits(_layer(256, 64), x)
    for layer, tokens in (
        (_layer(256, 64), _tokens(17, 256)), (_layer(256, 64, 3), x), (_layer(256, 64, group=32), x),
        (_layer(256, 64), x.astype(mx.float16)), (_layer(256, 60), x),
    ):
        assert not rows.fits(layer, tokens)
        exact = tokens.astype(mx.float32) @ _weights(layer).T
        assert mx.abs(layer(tokens) - exact).max().item() < 0.2
