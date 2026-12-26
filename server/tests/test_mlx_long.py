"""Long 8-bit KV cache and its attention kernel on the graphics chip."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

mx = pytest.importorskip("mlx.core")

from hypergravity_server.localmodels.mlx_worker.networks import open_networks  # noqa: E402

open_networks()

from hypergravity_server.localmodels.mlx_worker import attention, long, machine as machines  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.drafts import Costs, Guesser, Lookup  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.long import Long, pack  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.state import State  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.window import Window  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.work import How  # noqa: E402

from test_mlx_machine import TINY, cheap, words  # noqa: E402


@pytest.fixture(autouse=True)
def chip() -> Iterator[None]:
    if not mx.metal.is_available():
        pytest.skip("no graphics chip")
    before = mx.default_device()
    mx.set_default_device(mx.gpu)
    yield
    mx.set_default_device(before)


@pytest.fixture(autouse=True)
def small_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(long, "PART", 512)
    monkeypatch.setattr(long, "LATE", 128)


def off(one: Any, other: Any) -> float:
    return float(mx.abs(one.astype(mx.float32) - other.astype(mx.float32)).max())


def _fill(length: int, shared: int, size: int, seed: int, dtype: Any = mx.bfloat16) -> tuple[Long, mx.array, mx.array]:
    mx.random.seed(seed)
    k = mx.random.normal((1, shared, length, size)).astype(dtype)
    v = mx.random.normal((1, shared, length, size)).astype(dtype)
    cache = Long()
    cache.add(k, v)
    return cache, k, v


@pytest.mark.parametrize("dtype", [mx.bfloat16, mx.float16])
def test_codes_stay_within_half_a_step(dtype: Any) -> None:
    mx.random.seed(1)
    scales = mx.array([0.0, 1e-4, 0.2, 3.0, 40.0, 0.0, 1.0, 12.0], dtype=mx.float32)[:, None]
    x = (mx.random.normal((1, 2, 8, 128)) * scales).astype(dtype)
    codes, factors = pack(x)
    assert codes.dtype == mx.int8
    assert factors.dtype == dtype
    # Rows of zeros get factor 1 and code 0.
    for zero_row in (0, 5):
        assert mx.all(factors[:, :, zero_row, :] == 1).item()
        assert mx.all(codes[:, :, zero_row, :] == 0).item()
    rebuilt = codes.astype(mx.float32) * factors.astype(mx.float32)
    err = mx.abs(rebuilt - x.astype(mx.float32))
    limit = 0.5 * factors.astype(mx.float32) * (1.0 + 1e-5)
    assert bool(mx.all(err <= limit).item())
    # Factors must stay tight, not inflated to pass the half-step bound trivially.
    top = mx.max(mx.abs(x.astype(mx.float32)), axis=-1, keepdims=True)
    raw = (top / 127.0).astype(dtype)
    up = mx.view(mx.view(raw, mx.uint16) + mx.array(1, mx.uint16), dtype)
    assert bool(mx.all(mx.where(top > 0, factors <= up, True)).item())


@pytest.mark.parametrize("shape", [(32, 2, 128), (8, 2, 256)])
def test_find_matches_exact_attention(shape: tuple[int, int, int], monkeypatch: pytest.MonkeyPatch) -> None:
    heads, shared, size = shape
    length = 3 * 512 + 320
    cache, _, _ = _fill(length, shared, size, seed=size)
    assert len(cache._parts) == 3 and cache._open == 320
    k_full, v_full = cache.keys, cache.values
    assert k_full is not None and v_full is not None and k_full.shape == (1, shared, length, size)
    scale = size**-0.5

    for rows in (1, 3, 8, 11, 300, 321):
        q = (mx.random.normal((1, heads, rows, size)) * 3).astype(mx.bfloat16)
        mask = "causal" if rows > 1 else None
        wanted = mx.fast.scaled_dot_product_attention(*(a.astype(mx.float32) for a in (q, k_full, v_full)), scale=scale, mask=mask)
        theirs = mx.fast.scaled_dot_product_attention(q, k_full, v_full, scale=scale, mask=mask)
        ours = cache.find(q, scale)
        assert off(ours, wanted) <= max(0.004, 1.5 * off(theirs, wanted)), (shape, rows)
        assert off(cache.find(q, scale, last=True), ours[:, :, -1:]) == 0

    # Chunking a part across multiple steps changes nothing.
    q = (mx.random.normal((1, heads, 11, size)) * 3).astype(mx.bfloat16)
    monkeypatch.setattr(attention, "_LONG_BLOCK", 256)
    whole = cache.find(q, scale)
    monkeypatch.setattr(attention, "_STEP_BYTES", 1024)
    stepped = cache.find(q, scale)
    assert off(whole, stepped) == 0


def test_model_like_rows_stay_within_one_percent() -> None:
    heads, shared, size, length = 32, 2, 128, 3 * 512 + 320
    mx.random.seed(11)
    # Eight strong random directions plus isotropic noise, with equal-length keys and queries.
    strong = mx.random.normal((8, size)) / (size**0.5)

    def model_rows(shape: tuple[int, ...]) -> mx.array:
        return mx.random.normal((*shape[:-1], 8)) @ strong * 4.0 + mx.random.normal(shape) * 0.5

    def rms_norm(a: mx.array) -> mx.array:
        return a * mx.rsqrt(mx.mean(a * a, axis=-1, keepdims=True) + 1e-5)

    k = rms_norm(model_rows((1, shared, length, size))).astype(mx.bfloat16)
    v = model_rows((1, shared, length, size)).astype(mx.bfloat16)
    q = rms_norm(model_rows((1, heads, 16, size))).astype(mx.bfloat16)
    scale = size**-0.5

    cache = Long()
    cache.add(k, v)
    assert len(cache._parts) == 3
    ours = cache.find(q, scale).astype(mx.float32)
    exact = mx.fast.scaled_dot_product_attention(*(a.astype(mx.float32) for a in (q, k, v)), scale=scale, mask="causal")
    rel = float(mx.sqrt(mx.mean((ours - exact) ** 2)) / mx.sqrt(mx.mean(exact**2)))
    assert rel < 0.01


def test_a_row_is_the_same_alone_and_with_others() -> None:
    heads, shared, size = 32, 2, 128
    base = 3 * 512 + 300
    mx.random.seed(5)
    k = mx.random.normal((1, shared, base + 300, size)).astype(mx.bfloat16)
    v = mx.random.normal((1, shared, base + 300, size)).astype(mx.bfloat16)
    scale = size**-0.5

    for rows, picks in ((11, (0, 3, 7, 8, 10)), (300, (0, 7, 8, 123, 299))):
        q = (mx.random.normal((1, heads, rows, size)) * 2).astype(mx.bfloat16)
        many = Long()
        many.add(k[:, :, : base + rows], v[:, :, : base + rows])
        whole = many.find(q, scale)
        for row in picks:
            end = base + row + 1
            single = Long()
            single.add(k[:, :, :end], v[:, :, :end])
            alone = single.find(q[:, :, row : row + 1], scale)
            assert off(alone, whole[:, :, row : row + 1]) == 0, (rows, row)


def test_going_back() -> None:
    heads, shared, size = 32, 2, 128
    mx.random.seed(19)
    k_all = mx.random.normal((1, shared, 2000, size)).astype(mx.bfloat16)
    v_all = mx.random.normal((1, shared, 2000, size)).astype(mx.bfloat16)
    k_new = mx.random.normal((1, shared, 300, size)).astype(mx.bfloat16)
    v_new = mx.random.normal((1, shared, 300, size)).astype(mx.bfloat16)
    q = (mx.random.normal((1, heads, 11, size)) * 2).astype(mx.bfloat16)
    scale = size**-0.5

    # Inside buffer (1700), exact buffer start (1536), inside closed part 1 (700), and beginning (0).
    for target in (1700, 1536, 700, 0):
        cache = Long()
        cache.add(k_all, v_all)
        assert len(cache._parts) == 3 and cache._open == 464
        cache.trim(cache.offset - target)
        assert cache.offset == target
        if target == 1536:
            assert len(cache._parts) == 3 and cache._open == 0
        elif target == 700:
            assert len(cache._parts) == 1 and cache._open == 188
        elif target == 0:
            assert len(cache._parts) == 0 and cache._open == 0

        cache.add(k_new, v_new)
        ours = cache.find(q, scale)

        fresh = Long()
        if target:
            fresh.add(k_all[:, :, :target], v_all[:, :, :target])
        fresh.add(k_new, v_new)
        theirs = fresh.find(q, scale)

        if target == 700:
            # Rows 512..700 passed through 8-bit packing before trim unpacked them.
            rel = float(mx.sqrt(mx.mean((ours.astype(mx.float32) - theirs.astype(mx.float32)) ** 2)) / mx.sqrt(mx.mean(theirs.astype(mx.float32) ** 2)))
            assert rel < 0.01
        else:
            assert off(ours, theirs) == 0, target


def test_branch_shares_closed_parts() -> None:
    heads, shared, size = 32, 2, 128
    mx.random.seed(23)
    k = mx.random.normal((1, shared, 1800, size)).astype(mx.bfloat16)
    v = mx.random.normal((1, shared, 1800, size)).astype(mx.bfloat16)
    k_a = mx.random.normal((1, shared, 700, size)).astype(mx.bfloat16)
    v_a = mx.random.normal((1, shared, 700, size)).astype(mx.bfloat16)
    k_b = mx.random.normal((1, shared, 700, size)).astype(mx.bfloat16)
    v_b = mx.random.normal((1, shared, 700, size)).astype(mx.bfloat16)
    q = (mx.random.normal((1, heads, 8, size)) * 2).astype(mx.bfloat16)
    scale = size**-0.5

    state = State(lambda: [Long(), Window(64)])
    state.caches[0].add(k, v)
    state.caches[1].update_and_fetch(k, v)
    state.length = 1800
    mx.eval(state.arrays())
    mark = state.mark()

    other = state.branch(mark, 1700)
    orig_long, copy_long = state.caches[0], other.caches[0]
    assert len(orig_long._parts) == len(copy_long._parts) == 3
    assert all(a is b for p1, p2 in zip(orig_long._parts, copy_long._parts, strict=True) for a, b in zip(p1, p2, strict=True))
    assert orig_long._open_k is not copy_long._open_k

    # Change both conversations in different ways, including trimming into a closed part on one.
    orig_long.trim(1100)
    orig_long.add(k_a, v_a)
    copy_long.add(k_b, v_b)
    mx.eval(state.arrays(), other.arrays())

    fresh_b = Long()
    fresh_b.add(k[:, :, :1700], v[:, :, :1700])
    fresh_b.add(k_b, v_b)
    assert off(copy_long.find(q, scale), fresh_b.find(q, scale)) == 0


def test_written_to_file_and_read_again(tmp_path: Path) -> None:
    heads, shared, size = 32, 2, 128
    mx.random.seed(29)
    k = mx.random.normal((1, shared, 1800, size)).astype(mx.bfloat16)
    v = mx.random.normal((1, shared, 1800, size)).astype(mx.bfloat16)
    k_more = mx.random.normal((1, shared, 200, size)).astype(mx.bfloat16)
    v_more = mx.random.normal((1, shared, 200, size)).astype(mx.bfloat16)
    q = (mx.random.normal((1, heads, 8, size)) * 2).astype(mx.bfloat16)
    scale = size**-0.5

    state = State(lambda: [Long(), Window(64)])
    state.caches[0].add(k, v)
    state.caches[1].update_and_fetch(k, v)
    state.length = 1800
    mx.eval(state.arrays())
    mark = state.mark()

    file = tmp_path / "long.safetensors"
    state.write(file, {"tag": "v1"}, [mark])

    # Closed parts must be written as int8 without unpacking, and open tail under distinct keys.
    raw = mx.load(str(file))
    for n in range(3):
        assert raw[f"all.0.p.{n}.k"].dtype == mx.int8
        assert raw[f"all.0.p.{n}.v"].dtype == mx.int8
        assert raw[f"all.0.p.{n}.ks"].dtype == mx.bfloat16
    assert "all.0.0" not in raw and "all.0.open.0" in raw

    again = State(lambda: [Long(), Window(64)])
    notes, marks = again.read(file)
    assert notes["tag"] == "v1" and marks[0].length == 1800
    assert len(again.caches[0]._parts) == 3 and again.caches[0]._open == 264
    assert off(state.caches[0].find(q, scale), again.caches[0].find(q, scale)) == 0

    # Plain KVCache must refuse a packed file rather than loading only the open tail.
    from mlx_vlm.models.cache import KVCache

    with pytest.raises(ValueError):
        State(lambda: [KVCache(), Window(64)]).read(file)

    # Exact PART boundary (no open tail) must also be rejected by plain KVCache.
    exact_file = tmp_path / "exact.safetensors"
    exact_state = State(lambda: [Long(), Window(64)])
    exact_state.caches[0].add(k[:, :, :1536], v[:, :, :1536])
    exact_state.caches[1].update_and_fetch(k[:, :, :1536], v[:, :, :1536])
    exact_state.length = 1536
    exact_state.write(exact_file, {"tag": "exact"}, [exact_state.mark()])
    with pytest.raises(ValueError):
        State(lambda: [KVCache(), Window(64)]).read(exact_file)

    # A file saved from plain KVCache still loads into Long.
    plain_file = tmp_path / "plain.safetensors"
    plain_state = State(lambda: [KVCache(), Window(64)])
    plain_state.caches[0].update_and_fetch(k, v)
    plain_state.caches[1].update_and_fetch(k, v)
    plain_state.length = 1800
    plain_state.write(plain_file, {"tag": "plain"}, [plain_state.mark()])
    from_plain = State(lambda: [Long(), Window(64)])
    from_plain.read(plain_file)
    assert len(from_plain.caches[0]._parts) == 3 and from_plain.caches[0]._open == 264
    assert off(state.caches[0].find(q, scale), from_plain.caches[0].find(q, scale)) == 0

    # Continuing after restore gives identical answers.
    state.caches[0].add(k_more, v_more)
    again.caches[0].add(k_more, v_more)
    assert off(state.caches[0].find(q, scale), again.caches[0].find(q, scale)) == 0


def test_stale_nonfinite_tail_does_not_poison_output() -> None:
    heads, shared, size = 32, 2, 128
    mx.random.seed(31)
    k = mx.random.normal((1, shared, 700, size)).astype(mx.bfloat16)
    v = mx.random.normal((1, shared, 700, size)).astype(mx.bfloat16)
    nan_rows = mx.full((1, shared, 16, size), float("nan"), dtype=mx.bfloat16)
    inf_rows = mx.full((1, shared, 16, size), float("inf"), dtype=mx.bfloat16)
    bad_k = mx.concatenate([nan_rows, inf_rows], axis=2)
    bad_v = mx.concatenate([inf_rows, nan_rows], axis=2)
    q = (mx.random.normal((1, heads, 11, size)) * 2).astype(mx.bfloat16)
    scale = size**-0.5

    # Simulate a Neural Engine overflow rolled back via trim, leaving NaN/inf past `_open`.
    cache = Long()
    cache.add(k[:, :, :640], v[:, :, :640])
    cache.add(bad_k, bad_v)
    cache.trim(32)
    cache.add(k[:, :, 640:645], v[:, :, 640:645])
    assert cache._open % 16 != 0

    clean = Long()
    clean.add(k[:, :, :645], v[:, :, :645])
    for rows in (1, 11):
        ours = cache.find(q[:, :, :rows], scale)
        assert bool(mx.all(mx.isfinite(ours)).item())
        assert off(ours, clean.find(q[:, :, :rows], scale)) == 0


def test_peak_memory_for_long_chunk() -> None:
    heads, shared, size = 52, 2, 128
    mx.random.seed(37)
    k = mx.random.normal((1, shared, 3 * 512 + 600, size)).astype(mx.bfloat16)
    v = mx.random.normal((1, shared, 3 * 512 + 600, size)).astype(mx.bfloat16)
    q = mx.random.normal((1, heads, 2048, size)).astype(mx.bfloat16)
    cache = Long()
    cache.add(k, v)
    del k, v
    mx.eval(cache.arrays(), q)
    mx.synchronize()
    # What earlier tests left there would be used again, and counts with its whole size.
    mx.clear_cache()
    mx.reset_peak_memory()
    before = mx.get_active_memory()
    out = cache.find(q, size**-0.5)
    mx.eval(out)
    extra = mx.get_peak_memory() - before
    assert out.shape == q.shape and bool(mx.all(mx.isfinite(out)).item())
    assert extra + q.nbytes <= 300_000_000, extra + q.nbytes


def test_update_and_fetch_unpacks_once(monkeypatch: pytest.MonkeyPatch) -> None:
    cache, k, v = _fill(700, 2, 128, seed=41)
    calls = 0
    real_whole = Long._whole

    def counted(self: Long, which: int) -> mx.array | None:
        nonlocal calls
        calls += 1
        return real_whole(self, which)

    monkeypatch.setattr(Long, "_whole", counted)
    out_k, out_v = cache.update_and_fetch(k[:, :, :4], v[:, :, :4])
    assert calls == 2 and out_k.shape[2] == 704 and out_v.shape[2] == 704


def test_tiny_muse_with_long(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from mlx.utils import tree_flatten
    from mlx_vlm.models.muse_glimmer import Model, ModelConfig

    monkeypatch.setattr(mx.fast, "scaled_dot_product_attention", mx.fast.scaled_dot_product_attention)

    settings = {**TINY, "text_config": {**TINY["text_config"], "layer_types": ["sliding_attention", "full_attention"] * 3}}
    folder = tmp_path / "tiny"
    folder.mkdir()
    (folder / "config.json").write_text(json.dumps(settings))
    mx.random.seed(7)
    network = Model(ModelConfig.from_dict(settings))
    # Keep float32 like test_mlx_muse.py: MLX bfloat16 SDPA for head_dim 16 is too coarse for exact checks.
    named = {
        name: mx.random.normal(a.shape) * (0.3 if a.ndim > 1 else 0.05)
        for name, a in tree_flatten(network.parameters())
    }
    mx.save_safetensors(str(folder / "model.safetensors"), named, {"format": "mlx"})

    usual = machines.Machine(folder, lambda _: None)
    at_limit = machines.Machine(folder, lambda _: None, length=131072)
    long_machine = machines.Machine(folder, lambda _: None, length=200000)

    assert long_machine._quick is not None
    assert [layer.is_sliding for layer in long_machine._quick.layers] == [True, False, True, False, True, False]
    assert not any(isinstance(c, Long) for c in usual.fresh().caches)
    assert not any(isinstance(c, Long) for c in at_limit.fresh().caches)
    assert [isinstance(c, Long) for c in long_machine.fresh().caches] == [False, True, False, True, False, True]

    prompt = words(1700, seed=3)
    pieces = (413, 17, 650, 3, 617)

    def read_pieces(machine: machines.Machine) -> tuple[State, mx.array]:
        state = machine.fresh()
        first, at = None, 0
        for size in pieces:
            first = machine.read(state, prompt[at : at + size], lambda _: None)
            at += size
        assert first is not None
        return state, first

    def write(machine: machines.Machine, guesser: Guesser) -> tuple[list[int], Any, State]:
        state, first = read_pieces(machine)
        guesser.lookup.add(prompt)
        guesser.lookup.begin(prompt[-32:])
        writer = machine.write(state, first, How(guesser, frozenset(), 200, lambda: False))
        out = [token for some in writer.run() for token in some]
        return out, writer, state

    plain_words, _, _ = write(usual, Guesser(Lookup(), Costs(), on=False))
    assert len(plain_words) == 200

    usual_state, usual_scores = read_pieces(usual)
    long_state, long_scores = read_pieces(long_machine)
    assert all(len(c._parts) == 3 and c._open == 164 for c in long_state.caches if isinstance(c, Long))

    worst_diff, top2_hits = 0.0, 0
    for index, word in enumerate(plain_words):
        u_row = usual_scores[0].astype(mx.float32)
        l_row = long_scores[0].astype(mx.float32)
        assert int(mx.argmax(u_row).item()) == word
        std = mx.sqrt(mx.mean((u_row - mx.mean(u_row)) ** 2))
        rel = float((mx.mean(mx.abs(l_row - u_row)) / std).item())
        worst_diff = max(worst_diff, rel)
        top2_hits += int(word in mx.argsort(-l_row)[:2].tolist())
        if index + 1 < len(plain_words):
            token = mx.array([word])
            usual_scores = usual.step(usual_state, token)
            long_scores = long_machine.step(long_state, token)
            mx.eval(usual_scores, long_scores, usual_state.arrays(), long_state.arrays())

    top2_share = top2_hits / len(plain_words)
    print(f"long vs usual: max mean diff / std = {worst_diff:.4f}, top-2 agreement = {top2_share:.3f}")
    assert worst_diff <= 0.05
    assert top2_share >= 0.95

    long_words, _, long_written = write(long_machine, Guesser(Lookup(), Costs(), on=False))
    assert len(long_words) == 200
    # No part closes while writing so guesses and plain steps see the same packed parts.
    assert all(len(c._parts) == 3 for c in long_written.caches if isinstance(c, Long))
    wrong = [(long_words[120] + 1) % 200, (long_words[121] + 1) % 200]
    lookup = Lookup()
    lookup.add([*prompt[-10:], *long_words[:120], *wrong, *long_words[123:]])
    guessed_words, writer, _ = write(long_machine, Guesser(lookup, cheap(), on=True))
    assert guessed_words == long_words
    assert writer.guessed > 100

    monkeypatch.setattr(long, "PART", 4096)
    unpacked_words, _, unpacked_state = write(long_machine, Guesser(Lookup(), Costs(), on=False))
    assert all(len(c._parts) == 0 for c in unpacked_state.caches if isinstance(c, Long))
    assert unpacked_words == plain_words
