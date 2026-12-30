"""Our own kernels against exact arithmetic. They need MLX and a graphics chip, see test_mlx_machine.py."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

mx = pytest.importorskip("mlx.core")

from hypergravity_server.localmodels.mlx_worker.networks import open_networks  # noqa: E402

open_networks()

from hypergravity_server.localmodels.mlx_worker import attention, helper, window  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.best import best  # noqa: E402

from test_mlx_machine import HELPER  # noqa: E402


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


def test_fits_targets_shapes_where_few_rows_beats_mlx() -> None:
    def check(heads: int, shared: int, tokens: int, size: int, *, window: bool) -> bool:
        q = mx.zeros((1, heads, tokens, size), mx.bfloat16)
        k = mx.zeros((1, shared, 512, size), mx.bfloat16)
        return attention.fits(q, k, k, window=window)

    # Head dim <= 128: wins on windowed attention with >= 48 rows/KV-head and full attention with < 48.
    assert check(32, 2, 4, 128, window=True)
    assert check(32, 4, 8, 128, window=True)
    assert check(32, 8, 8, 128, window=False)
    assert check(16, 4, 4, 64, window=False)
    assert not check(32, 2, 4, 128, window=False)
    assert not check(16, 4, 4, 128, window=True)
    # Head dim > 128 splits across two SIMD groups and loses to MLX 0.33 SDPA.
    assert not check(24, 4, 8, 256, window=False)
    assert not check(32, 16, 8, 256, window=True)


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


@pytest.mark.parametrize("rows", [1, 7])
@pytest.mark.parametrize("count", [16, 64])
def test_the_best_words(rows: int, count: int) -> None:
    mx.random.seed(rows)
    x = (mx.random.normal((rows, 50000)) * 3).astype(mx.bfloat16)
    ids, values = best(x, count)
    # Many are equal in 16 bits. Of those the first come first.
    exact = mx.argsort(-(x.astype(mx.float32) - mx.arange(50000) * 1e-7), axis=-1)[:, :count]
    assert mx.all(mx.take_along_axis(x, exact, axis=-1) == values) and mx.all(mx.take_along_axis(x, ids, axis=-1) == values)
    big = mx.abs(values) > 4
    assert mx.all(mx.where(big, ids == exact, True))
    # All the same, which real models never say.
    ids, values = best(mx.zeros((rows, 50000), mx.bfloat16), count)
    assert all(len(set(row)) == count for row in ids.tolist())


def test_the_helper_goes_the_way_of_the_library() -> None:
    from mlx_vlm.speculative.drafters.dflash2.config import DFlash2Config
    from mlx_vlm.speculative.drafters.dflash2.dflash2 import DFlash2DraftModel

    net = DFlash2DraftModel(DFlash2Config.from_dict(HELPER | {"vocab_size": 5000}))
    selector = net.candidate_selector
    for part in ("predecessor_codebook", "successor_codebook", "hidden_projection"):
        layer = getattr(selector, part)
        layer.weight = mx.random.normal(layer.weight.shape).astype(mx.bfloat16)
    ours = helper.Helper.__new__(helper.Helper)
    ours._net = net
    for places in (1, 2, 7):
        hidden = mx.random.normal((1, places, 64)).astype(mx.bfloat16)
        logits = (mx.random.normal((1, places, 5000)) * 3).astype(mx.bfloat16)
        token = mx.array([17])
        theirs = selector.select(hidden, logits, token, lambda scores: mx.argmax(scores, axis=-1))[0]
        assert ours._path(hidden, logits, token).tolist() == theirs.tolist()


def test_whole_groups_of_mixture_heads_give_identical_attention(monkeypatch: pytest.MonkeyPatch) -> None:
    mx.random.seed(21)
    q = mx.random.normal((1, 1025, 16, 256)).astype(mx.bfloat16).transpose(0, 2, 1, 3)
    k, v = (mx.random.normal((1, 2, 9216, 256)).astype(mx.bfloat16)[:, :, :8241] for _ in range(2))
    usual = window._usual
    calls = []

    def record(x: Any, *args: Any, **kw: Any) -> Any:
        calls.append(x.shape[1])
        return usual(x, *args, **kw)

    monkeypatch.setattr(window, "_usual", record)
    expected = usual(q, k, v, scale=0.0625, mask="causal")
    mx.eval(expected)
    actual = window._mixture_attention(q, k, v, scale=0.0625, mask="causal")
    assert calls == [8, 8]
    assert mx.array_equal(actual, expected)
    window._mixture_attention(q[:, :, :729], k, v, scale=0.0625, mask="causal")
    assert calls[-1] == 16


@pytest.mark.parametrize("length", [2048, 4096, 4171])
def test_full_mixture_piece_matches_the_library(length: int) -> None:
    mx.random.seed(length)
    q = mx.random.normal((1, 2048, 16, 256)).astype(mx.bfloat16).transpose(0, 2, 1, 3)
    k, v = (mx.random.normal((1, 2, length + 64, 256)).astype(mx.bfloat16)[:, :, :length] for _ in range(2))
    expected = window._usual(q, k, v, scale=0.0625, mask="causal")
    mx.eval(expected)
    actual = window._mixture_attention(q, k, v, scale=0.0625, mask="causal", sinks=None)
    assert mx.array_equal(actual, expected)


@pytest.mark.parametrize("rows, length", [(17, 4096), (64, 8192), (256, 4517), (512, 6144), (513, 6144)])
def test_short_mixture_read_keeps_both_groups_together(rows: int, length: int) -> None:
    mx.random.seed(rows)
    q = mx.random.normal((1, rows, 16, 256)).astype(mx.bfloat16).transpose(0, 2, 1, 3)
    k, v = (mx.random.normal((1, 2, length, 256)).astype(mx.bfloat16) for _ in range(2))
    expected = window._usual(q, k, v, scale=0.0625, mask="causal")
    mx.eval(expected)
    actual = window._mixture_attention(q, k, v, scale=0.0625, mask="causal")
    assert mx.array_equal(actual, expected)


@pytest.mark.parametrize("dtype", [mx.bfloat16, mx.float16])
@pytest.mark.parametrize("count", [16, 20, 64])
def test_sparse_and_tied_rows_keep_the_best_words(count: int, dtype: Any) -> None:
    from hypergravity_server.localmodels.mlx_worker.writing import Taste

    # The first row has only five legal continuations of "changes".
    scores = mx.full((3, 248321), -mx.inf, dtype)
    scores[0, mx.array([62, 625, 2516, 3343, 19696])] = mx.array([13.5, 13.688, 12.062, 11.375, 27.625])
    scores[1, -1] = 30
    # Even without a grammar, more than a thousand words can tie below the winner.
    scores[2] = 0
    scores[2, -2] = 40
    ids, values = best(scores, count)
    exact = mx.argsort(-scores.astype(mx.float32), axis=-1)[:, :count]
    assert ids.tolist() == exact.tolist()
    assert mx.array_equal(values, mx.take_along_axis(scores, exact, axis=-1))
    for seed in (0, 7):
        assert Taste(0.7, 0.95, count, seed)(scores, 129).tolist() == [19696, 248320, 248319]


@pytest.mark.parametrize("words", [1024, 202048, 202055])
def test_half_precision_draft_matches_the_full_sort(words: int) -> None:
    mx.random.seed(11)
    scores = mx.random.normal((7, words)).astype(mx.float16)
    scores[0, -1] = 20
    scores[1, :256] = 12
    ids, values = best(scores, 16)
    exact = mx.argsort(-scores.astype(mx.float32), axis=-1)[:, :16]
    assert mx.array_equal(ids, exact)
    assert mx.array_equal(values, mx.take_along_axis(scores, exact, axis=-1))
