"""Our own attention against exact arithmetic. It needs MLX and a graphics chip, see test_mlx_machine.py."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

mx = pytest.importorskip("mlx.core")
pytest.importorskip("mlx_vlm")

from hypergravity_server.localmodels.mlx_worker import attention, window  # noqa: E402


@pytest.fixture(autouse=True)
def chip() -> Iterator[None]:
    if not mx.metal.is_available():
        pytest.skip("no graphics chip")
    before = mx.default_device()
    mx.set_default_device(mx.gpu)
    yield
    mx.set_default_device(before)


def off(one: Any, other: Any) -> float:
    return float(mx.abs(one.astype(mx.float32) - other.astype(mx.float32)).max())


@pytest.mark.parametrize("shape", [(32, 2, 128), (8, 2, 256), (32, 8, 128), (6, 2, 64)])
@pytest.mark.parametrize("length", [257, 1000, 2055])
def test_a_few_rows(shape: tuple[int, int, int], length: int) -> None:
    heads, shared, size = shape
    mx.random.seed(length)
    # Longer than they are asked for, as the buffers of a conversation are.
    k, v = (mx.random.normal((1, shared, length + 50, size)).astype(mx.bfloat16)[:, :, :length] for _ in range(2))
    scale = size**-0.5
    for rows in (1, 2, 3, 8, 11):
        q = (mx.random.normal((1, heads, rows, size)) * 3).astype(mx.bfloat16)
        layer = window.Window(length - rows + 1)
        layer._idx = layer.offset = length - rows
        band = layer.make_mask(rows, return_array=True)
        assert band.shape == (rows, length)
        for mask in (None, "causal", band):
            wanted = window._usual(*(a.astype(mx.float32) for a in (q, k, v)), scale=scale, mask=mask)
            ours, theirs = (f(q, k, v, scale=scale, mask=mask) for f in (window._attention, window._usual))
            assert off(ours, wanted) <= max(0.004, 1.5 * off(theirs, wanted)), (rows, mask is band)
            if 3 <= rows <= 8:
                last = {"causal": mask is not None, "window": length - rows + 1 if mask is band else 0}
                assert off(attention.few_rows(q, k, v, scale, **last), wanted) <= max(0.004, 1.5 * off(theirs, wanted))
        # Another mask is not ours to answer.
        other = mx.random.uniform(shape=(rows, length)) > 0.5
        assert off(*(f(q, k, v, scale=scale, mask=other) for f in (window._attention, window._usual))) == 0


def test_a_row_is_the_same_alone_and_with_others() -> None:
    k, v = (mx.random.normal((1, 2, 1500, 128)).astype(mx.bfloat16) for _ in range(2))
    q = mx.random.normal((1, 32, 8, 128)).astype(mx.bfloat16)
    whole = attention.few_rows(q, k, v, 0.1, causal=True, window=1400)
    for row in (0, 3, 7):
        end = 1500 - 7 + row
        # Cut into blocks of the same length, which holds for nearly all lengths.
        assert attention.blocks_for(end, 2) == attention.blocks_for(1500, 2)
        alone = attention.few_rows(q[:, :, row : row + 1], k[:, :, :end], v[:, :, :end], 0.1, causal=True, window=1400)
        assert off(alone, whole[:, :, row : row + 1]) == 0
