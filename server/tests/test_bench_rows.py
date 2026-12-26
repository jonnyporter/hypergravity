"""Tests for bench/rows.py using the tiny Muse model and made-up attention inputs."""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

mx = pytest.importorskip("mlx.core")

import numpy as np  # noqa: E402

BENCH = Path(__file__).resolve().parents[2] / "bench"
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

from hypergravity_server.localmodels.mlx_worker.networks import open_networks  # noqa: E402

open_networks()

import right  # noqa: E402
import rows  # noqa: E402
from hypergravity_server.localmodels.mlx_worker import machine as machines  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.model import Tokenizer  # noqa: E402

from test_mlx_machine import TINY, WORDS, words  # noqa: E402

TINY_FULL_SETTINGS: dict[str, Any] = {
    **TINY,
    "text_config": {
        **TINY["text_config"],
        "layer_types": ["sliding_attention", "full_attention"] * 3,
    },
}


@pytest.fixture(autouse=True)
def chip() -> Iterator[None]:
    if not mx.metal.is_available():
        pytest.skip("no graphics chip")
    before = mx.default_device()
    mx.set_default_device(mx.gpu)
    yield
    mx.set_default_device(before)


@pytest.fixture(scope="module")
def tiny_muse(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Any, Any, Path]]:
    if not mx.metal.is_available():
        pytest.skip("no graphics chip")
    from mlx.utils import tree_flatten
    from mlx_vlm.models.muse_glimmer import Model, ModelConfig
    from tokenizers import Tokenizer as HfTokenizer
    from tokenizers import pre_tokenizers
    from tokenizers.models import WordLevel

    before = mx.default_device()
    mx.set_default_device(mx.gpu)
    try:
        folder = tmp_path_factory.mktemp("tiny_muse_rows")
        (folder / "config.json").write_text(json.dumps(TINY_FULL_SETTINGS), "utf-8")
        mx.random.seed(7)
        net = Model(ModelConfig.from_dict(TINY_FULL_SETTINGS))
        named = {
            name: (mx.random.normal(a.shape) * (0.3 if a.ndim > 1 else 0.05)).astype(mx.float16)
            for name, a in tree_flatten(net.parameters())
        }
        mx.save_safetensors(str(folder / "model.safetensors"), named, {"format": "mlx"})

        vocab = {"<unk>": 0}
        for i in range(1, WORDS - 1):
            vocab[f"w{i}"] = i
        vocab["<|im_end|>"] = WORDS - 1
        hf = HfTokenizer(WordLevel(vocab, unk_token="<unk>"))
        hf.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
        hf.save(str(folder / "tokenizer.json"))
        (folder / "chat_template.jinja").write_text("{% for m in messages %}{{ m.content }}{% endfor %}", "utf-8")

        machine = machines.Machine(folder, lambda _: None)
        assert machine._quick is not None
        tokens = Tokenizer(folder)
        yield machine, tokens, folder
    finally:
        mx.set_default_device(before)


def test_select_full_layers_spreads_evenly() -> None:
    class _Stub:
        def __init__(self, sliding: bool) -> None:
            self.is_sliding = sliding
            self.self_attn = object()

    layers = [_Stub(i % 2 == 0) for i in range(12)]  # full layers: 1, 3, 5, 7, 9, 11
    assert rows.select_full_layers(layers, 1) == [1]
    assert rows.select_full_layers(layers, 2) == [1, 11]
    assert rows.select_full_layers(layers, 3) == [1, 7, 11]
    assert rows.select_full_layers(layers, 4) == [1, 5, 7, 11]
    assert rows.select_full_layers(layers, 10) == [1, 3, 5, 7, 9, 11]


def test_tiny_muse_files_shapes_types_and_agreement(
    tiny_muse: tuple[Any, Any, Path], tmp_path: Path
) -> None:
    machine, _, model_dir = tiny_muse
    seq = words(320, seed=1)
    ask = 64
    out_dir = tmp_path / "out"
    logs: list[str] = []

    facts = rows.run(
        machine,
        seq,
        out_dir,
        num_layers=2,
        ask=ask,
        seed=1,
        model_dir=model_dir,
        say=logs.append,
    )

    assert facts["family"] == "muse_glimmer"
    assert facts["layers"] == ["layer-01", "layer-05"]
    assert facts["heads"] == 4
    assert facts["key_heads"] == 2
    assert facts["head_size"] == 16
    assert facts["first_position"] == len(seq) - ask
    assert facts["tokens"] == len(seq)
    assert facts["ask"] == ask
    assert facts["mlx_version"] == mx.__version__

    saved_facts = json.loads((out_dir / "facts.json").read_text("utf-8"))
    assert saved_facts == facts

    for name in ("layer-01", "layer-05"):
        data = mx.load(str(out_dir / f"{name}.safetensors"))
        assert set(data) == {"queries", "keys", "values", "answers"}
        assert data["queries"].shape == (4, ask, 16)
        assert data["keys"].shape == (2, len(seq), 16)
        assert data["values"].shape == (2, len(seq), 16)
        assert data["answers"].shape == (4, ask, 16)
        assert data["queries"].dtype == mx.float16
        assert data["keys"].dtype == mx.float16
        assert data["values"].dtype == mx.float16
        assert data["answers"].dtype == mx.float32

        info = facts["spread"][name]
        assert info["max_row_rel_diff"] < 0.01
        where = info["where"]
        assert where["first_64"] + where["last_4096"] + where["rest"] == pytest.approx(1.0, abs=1e-4)
        for t in ("64", "256", "1024"):
            td = info["tiles"][t]
            assert 0.0 < td["99"]["mean"] <= td["99.9"]["mean"] <= td["99.99"]["mean"] <= 1.0
            assert td["99.9"]["mean"] <= td["group_99.9"]["mean"] + 1e-6

    joined = "\n".join(logs)
    assert "SOMETHING WAS CAUGHT AT THE WRONG PLACE" not in joined
    assert "layer-01" in joined and "layer-05" in joined
    assert "MAX ROW RELATIVE DIFF" in rows.format_diff_line("layer-01", 0.05)


def test_wrapping_leaves_model_unchanged(tiny_muse: tuple[Any, Any, Path]) -> None:
    machine, _, _ = tiny_muse
    probe = words(180, seed=5)
    layers = rows.model_layers(machine)
    orig_attns = [rows._raw_layer(layer).self_attn for layer in layers]

    state_before = machine.fresh()
    before = machine.read(state_before, probe, lambda _: None)
    assert before is not None
    mx.eval(before)

    rows.capture_layers(machine, words(260, seed=3), [1, 3, 5], ask=48, say=lambda _: None)

    for layer, orig in zip(layers, orig_attns, strict=True):
        assert rows._raw_layer(layer).self_attn is orig
    assert "_attend" not in machine._quick.__dict__

    # Duplicate layer indices must also wrap once and restore cleanly.
    dup_cap, _ = rows.capture_layers(machine, words(160, seed=6), [1, 1, 5, 1], ask=24, say=lambda _: None)
    assert list(dup_cap) == [1, 5]
    for layer, orig in zip(layers, orig_attns, strict=True):
        assert rows._raw_layer(layer).self_attn is orig
    assert "_attend" not in machine._quick.__dict__

    state_after = machine.fresh()
    after = machine.read(state_after, probe, lambda _: None)
    assert after is not None
    mx.eval(after)
    assert bool(mx.array_equal(before, after).item())


def test_standard_attention_wrapper_matches_quick_muse(
    tiny_muse: tuple[Any, Any, Path], tmp_path: Path
) -> None:
    """Also verifies the non-QuickMuse `layer.self_attn` wrapper path and model restoration."""
    machine, _, model_dir = tiny_muse
    seq = words(240, seed=4)
    ask = 40

    quick = machine._quick
    assert quick is not None
    cap_quick, _ = rows.capture_layers(machine, seq, [1, 5], ask=ask, say=lambda _: None)

    layers = rows.model_layers(machine)
    orig_attns = [rows._raw_layer(layer).self_attn for layer in layers]

    machine._quick = None
    machine.words.model = quick._model
    try:
        facts = rows.run(
            machine,
            seq,
            tmp_path / "plain",
            num_layers=2,
            ask=ask,
            seed=1,
            model_dir=model_dir,
            say=lambda _: None,
        )
    finally:
        machine._quick = quick
        machine.words.model = quick

    for layer, orig in zip(layers, orig_attns, strict=True):
        assert rows._raw_layer(layer).self_attn is orig

    for idx, name in ((1, "layer-01"), (5, "layer-05")):
        assert facts["spread"][name]["max_row_rel_diff"] < 0.01
        loaded = mx.load(str(tmp_path / "plain" / f"{name}.safetensors"))
        quick_answers = rows.plain_softmax_answers(
            cap_quick[idx]["queries"], cap_quick[idx]["keys"], cap_quick[idx]["values"],
            cap_quick[idx]["scale"], len(seq) - ask,
        )
        # Across 6 float16 layers, fused QuickMuse kernels and library ops drift slightly per row.
        rmse = float(
            mx.sqrt(mx.mean((loaded["answers"] - quick_answers) ** 2))
            / mx.sqrt(mx.mean(quick_answers ** 2))
        )
        assert rmse < 0.01
        assert rows.max_row_relative_diff(loaded["answers"], quick_answers) < 0.05


def test_nonfinite_diff_warns_in_capitals_and_writes_valid_json(
    tiny_muse: tuple[Any, Any, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nan = float("nan")
    inf = float("inf")
    cases = [
        (mx.array([[[1.0, 1.0]]], mx.float32), mx.array([[[nan, 1.0]]], mx.float32)),
        (mx.array([[[nan, 1.0]]], mx.float32), mx.array([[[nan, 1.0]]], mx.float32)),
        (mx.array([[[nan, 1.0]]], mx.float32), mx.array([[[1.0, 1.0]]], mx.float32)),
        (mx.array([[[inf, 1.0]]], mx.float32), mx.array([[[inf, 1.0]]], mx.float32)),
    ]
    for engine_out, answers in cases:
        diff = rows.max_row_relative_diff(engine_out, answers)
        assert math.isinf(diff)
        line = rows.format_diff_line("layer-01", diff)
        assert "MAX ROW RELATIVE DIFF" in line and "SOMETHING WAS CAUGHT AT THE WRONG PLACE" in line

    for bad in (nan, inf):
        line = rows.format_diff_line("layer-01", bad)
        assert "MAX ROW RELATIVE DIFF" in line and "SOMETHING WAS CAUGHT AT THE WRONG PLACE" in line

    # Non-finite diff in `run` prints capitals and writes strict RFC 8259 JSON without NaN/Infinity.
    machine, _, model_dir = tiny_muse
    orig_capture = rows.capture_layers

    def corrupt_capture(*args: Any, **kwargs: Any) -> tuple[dict[int, dict[str, Any]], int]:
        captured, first_pos = orig_capture(*args, **kwargs)
        first_idx = next(iter(captured))
        bad_out = captured[first_idx]["engine_out"].astype(mx.float32)
        bad_out = mx.where(mx.arange(bad_out.shape[-1]) == 0, mx.array(nan, mx.float32), bad_out)
        captured[first_idx]["engine_out"] = bad_out.astype(captured[first_idx]["queries"].dtype)
        return captured, first_pos

    monkeypatch.setattr(rows, "capture_layers", corrupt_capture)
    logs: list[str] = []
    out_dir = tmp_path / "nan_out"
    facts = rows.run(
        machine, words(160, seed=8), out_dir, num_layers=1, ask=32, seed=1, model_dir=model_dir, say=logs.append
    )
    raw_json = (out_dir / "facts.json").read_text("utf-8")
    assert "NaN" not in raw_json and "Infinity" not in raw_json
    assert facts["spread"]["layer-01"]["max_row_rel_diff"] is None
    assert any("MAX ROW RELATIVE DIFF" in line and "WRONG PLACE" in line for line in logs)


def test_spread_shares_for_single_tile_and_even_weights() -> None:
    tokens = 8192
    heads, key_heads, size = 4, 2, 16
    scale = 1.0

    # Case 1: one key in the middle holds virtually all the weight for every head.
    q = mx.ones((heads, 8, size), dtype=mx.float16)
    k_np = np.zeros((key_heads, tokens, size), dtype=np.float16)
    k_np[:, 500, :] = 10.0  # score 160 vs 0, so weight on key 500 is 1.0 in float32.
    k = mx.array(k_np)
    one_tile = rows.analyze_layer(q, k, scale=scale, first_pos=tokens - 8, seed=1)

    for t, n_tiles in ((64, 128), (256, 32), (1024, 8)):
        td = one_tile["tiles"][str(t)]
        expected = 1.0 / n_tiles
        for key in ("99", "99.9", "99.99", "group_99.9"):
            assert td[key]["mean"] == pytest.approx(expected, abs=1e-6)
            assert td[key]["worst_tenth"] == pytest.approx(expected, abs=1e-6)
    assert one_tile["where"]["first_64"] == pytest.approx(0.0, abs=1e-6)
    assert one_tile["where"]["last_4096"] == pytest.approx(0.0, abs=1e-6)
    assert one_tile["where"]["rest"] == pytest.approx(1.0, abs=1e-6)
    for key in ("ball", "rotated_16", "rotated_32", "rotated_64"):
        assert one_tile["safe_left_out"][key]["mean"] == pytest.approx(31 / 32, abs=1e-6)
        assert one_tile["safe_left_out"][key]["worst_tenth"] == pytest.approx(31 / 32, abs=1e-6)

    # Distinct tiles per head sharing a key head: each head needs 1 tile, the group needs 2.
    q_split = np.zeros((heads, 4, size), dtype=np.float16)
    q_split[0, :, 0] = 10.0
    q_split[1, :, 1] = 10.0
    q_split[2, :, 0] = 10.0
    q_split[3, :, 1] = 10.0
    k_split = np.zeros((key_heads, tokens, size), dtype=np.float16)
    k_split[:, 100, 0] = 10.0  # tile 1 of 64
    k_split[:, 300, 1] = 10.0  # tile 4 of 64
    split_stats = rows.analyze_layer(mx.array(q_split), mx.array(k_split), scale=1.0, first_pos=tokens - 4, seed=1)
    assert split_stats["tiles"]["64"]["99.9"]["mean"] == pytest.approx(1.0 / 128, abs=1e-6)
    assert split_stats["tiles"]["64"]["group_99.9"]["mean"] == pytest.approx(2.0 / 128, abs=1e-6)

    # Case 2: weight spread evenly across all 8,192 keys (single final row so every key is visible).
    q_even = mx.ones((heads, 1, size), dtype=mx.float16)
    k_even = mx.zeros((key_heads, tokens, size), dtype=mx.float16)
    even = rows.analyze_layer(q_even, k_even, scale=scale, first_pos=tokens - 1, seed=1)

    assert even["tiles"]["64"]["99"]["mean"] == pytest.approx(127 / 128, abs=1e-6)
    assert even["tiles"]["64"]["99.9"]["mean"] == pytest.approx(1.0, abs=1e-6)
    assert even["tiles"]["64"]["99.99"]["mean"] == pytest.approx(1.0, abs=1e-6)
    assert even["tiles"]["64"]["group_99.9"]["mean"] == pytest.approx(1.0, abs=1e-6)
    for t in ("256", "1024"):
        for key in ("99", "99.9", "99.99", "group_99.9"):
            assert even["tiles"][t][key]["mean"] == pytest.approx(1.0, abs=1e-6)
    assert even["where"]["first_64"] == pytest.approx(64 / tokens, abs=1e-6)
    assert even["where"]["last_4096"] == pytest.approx(4096 / tokens, abs=1e-6)
    assert even["where"]["rest"] == pytest.approx((tokens - 64 - 4096) / tokens, abs=1e-6)
    for key in ("ball", "rotated_16", "rotated_32", "rotated_64"):
        assert even["safe_left_out"][key]["mean"] == pytest.approx(0.0, abs=1e-6)
        assert even["safe_left_out"][key]["worst_tenth"] == pytest.approx(0.0, abs=1e-6)


def test_safe_bound_never_leaves_out_more_than_promised_weight() -> None:
    """Across 20 random seeds, neither rotated bounds nor ball bounds ever drop > 0.001 weight."""
    tokens = 2300  # non-multiple of 256 so partial last tiles are exercised too
    ask = 24
    first_pos = tokens - ask
    heads, key_heads, size = 4, 2, 128
    tile_size = rows.BOUND_TILE_SIZE
    num_tiles = (tokens + tile_size - 1) // tile_size
    pad = num_tiles * tile_size - tokens

    row_pos = mx.arange(first_pos, tokens, dtype=mx.int32)
    k_pos = mx.arange(tokens, dtype=mx.int32)
    causal_mask = k_pos[None, :] <= row_pos[:, None]
    tile_starts = mx.arange(num_tiles, dtype=mx.int32) * tile_size
    n_valid = mx.clip((row_pos[:, None] + 1) - tile_starts[None, :], 0, tile_size)
    tile_valid = n_valid > 0

    rot_dropped_any = False
    ball_dropped_any = False

    for seed in range(20):
        rng = np.random.default_rng(seed)
        scale = float(size**-0.5) if seed % 2 == 0 else 0.15

        if seed < 7:
            # Low-rank dominant directions with tile-level variation so rotated bounds prune strongly.
            dirs = rng.normal(size=(key_heads, 12, size)).astype(np.float32)
            dirs /= np.linalg.norm(dirs, axis=-1, keepdims=True)
            tile_coeff = rng.normal(size=(key_heads, num_tiles, 12)).astype(np.float32) * 4.0
            tile_coeff[:, 0, :] *= 2.5
            coeff = np.repeat(tile_coeff, tile_size, axis=1)[:, :tokens, :]
            coeff += rng.normal(size=(key_heads, tokens, 12)).astype(np.float32) * 0.8
            k_np = np.einsum("ktm,kmd->ktd", coeff, dirs) + rng.normal(size=(key_heads, tokens, size)).astype(np.float32) * 0.05
            q_np = np.einsum("hrm,hmd->hrd", rng.normal(size=(heads, ask, 12)).astype(np.float32) * 4.0, np.repeat(dirs, heads // key_heads, axis=0))
            q_np += rng.normal(size=(heads, ask, size)).astype(np.float32) * 0.05
        elif seed < 14:
            # Tight tile clusters with separated centers so center + radius prunes strongly too.
            centers = rng.normal(size=(key_heads, num_tiles, size)).astype(np.float32) * 2.5
            centers[:, 0, :] *= 2.0
            repeated = np.repeat(centers, tile_size, axis=1)[:, :tokens, :]
            k_np = repeated + rng.normal(size=(key_heads, tokens, size)).astype(np.float32) * 0.05
            q_np = rng.normal(size=(heads, ask, size)).astype(np.float32) * 2.5
        else:
            # Isotropic keys and queries with random scale spikes.
            k_np = rng.normal(size=(key_heads, tokens, size)).astype(np.float32)
            q_np = rng.normal(size=(heads, ask, size)).astype(np.float32) * (1.0 + (seed - 14))

        k_arr = mx.array(k_np, dtype=mx.float16)
        q_arr = mx.array(q_np, dtype=mx.float16)
        analyzed = rows.analyze_layer(q_arr, k_arr, scale=scale, first_pos=first_pos, seed=seed)

        per_kv = heads // key_heads
        valid_tiles_f = (row_pos // tile_size + 1).astype(mx.float32)
        ball_shares: list[np.ndarray] = []
        rot_shares: dict[int, list[np.ndarray]] = {d: [] for d in rows.ROTATED_DIMS}

        for kv_h in range(key_heads):
            k32 = k_arr[kv_h].astype(mx.float32)
            means, radius, tile_k_norm = rows.tile_ball_stats(k32, tile_size)
            basis = rows.key_eigenvectors(k32)
            k_rot = k32 @ basis
            rest_max = rows.rotated_tile_rest_max(k_rot, rows.ROTATED_DIMS, tile_size)

            h0, h1 = kv_h * per_kv, (kv_h + 1) * per_kv
            q32 = q_arr[h0:h1].astype(mx.float32)
            scores = (q32.reshape(per_kv * ask, size) @ k32.T).reshape(per_kv, ask, tokens) * scale
            masked = mx.where(causal_mask[None, :, :], scores, mx.array(-float("inf"), mx.float32))
            lse = mx.logsumexp(masked, axis=-1)
            weights = mx.exp(masked - lse[..., None])
            w_pad = weights if pad == 0 else mx.pad(weights, [(0, 0), (0, 0), (0, pad)])
            tile_w = w_pad.reshape(per_kv, ask, num_tiles, tile_size).sum(axis=-1)

            # Check center + radius bound via the shared helper used by `analyze_layer`.
            ball_drop = rows.ball_drop_mask(
                q32, means, radius, tile_k_norm, tile_w, lse, n_valid, scale, rows.SAFE_EPS
            )
            dropped_total = mx.sum(mx.where(ball_drop, tile_w, mx.array(0.0, mx.float32)), axis=-1)
            kept_total = mx.sum(mx.where(tile_valid[None, :, :] & (~ball_drop), tile_w, mx.array(0.0, mx.float32)), axis=-1)
            ball_share = mx.sum(ball_drop, axis=-1).astype(mx.float32) / valid_tiles_f[None, :]
            mx.eval(ball_drop, dropped_total, kept_total, ball_share)
            assert bool(mx.all(dropped_total < rows.SAFE_EPS * kept_total + 1e-7).item()), seed
            assert float(mx.max(dropped_total).item()) < rows.SAFE_EPS, seed
            ball_shares.append(np.asarray(ball_share, dtype=np.float64).ravel())
            if float(mx.mean(ball_drop.astype(mx.float32)).item()) > 0.2:
                ball_dropped_any = True

            # Check rotated bounds for 16, 32, 64 directions via the shared helper.
            q_rot = (q32.reshape(per_kv * ask, size) @ basis).reshape(per_kv, ask, size)
            for d in rows.ROTATED_DIMS:
                rot_drop = rows.rotated_drop_mask(
                    q_rot, k_rot, rest_max[d], tile_k_norm, causal_mask, tile_w, lse, n_valid, d, scale, tile_size, rows.SAFE_EPS
                )
                dropped_total = mx.sum(mx.where(rot_drop, tile_w, mx.array(0.0, mx.float32)), axis=-1)
                kept_total = mx.sum(mx.where(tile_valid[None, :, :] & (~rot_drop), tile_w, mx.array(0.0, mx.float32)), axis=-1)
                rot_share = mx.sum(rot_drop, axis=-1).astype(mx.float32) / valid_tiles_f[None, :]
                mx.eval(rot_drop, dropped_total, kept_total, rot_share)
                assert bool(mx.all(dropped_total < rows.SAFE_EPS * kept_total + 1e-7).item()), (seed, d)
                assert float(mx.max(dropped_total).item()) < rows.SAFE_EPS, (seed, d)
                rot_shares[d].append(np.asarray(rot_share, dtype=np.float64).ravel())
                if float(mx.mean(rot_drop.astype(mx.float32)).item()) > 0.2:
                    rot_dropped_any = True

        # Verify `analyze_layer` matches the verified drop masks directly.
        all_ball = np.concatenate(ball_shares)
        assert analyzed["safe_left_out"]["ball"]["mean"] == pytest.approx(float(np.mean(all_ball)), abs=1e-6)
        assert analyzed["safe_left_out"]["ball"]["worst_tenth"] == pytest.approx(float(np.percentile(all_ball, 10.0)), abs=1e-6)
        for d in rows.ROTATED_DIMS:
            all_rot = np.concatenate(rot_shares[d])
            assert analyzed["safe_left_out"][f"rotated_{d}"]["mean"] == pytest.approx(float(np.mean(all_rot)), abs=1e-6)
            assert analyzed["safe_left_out"][f"rotated_{d}"]["worst_tenth"] == pytest.approx(float(np.percentile(all_rot, 10.0)), abs=1e-6)

    assert rot_dropped_any
    assert ball_dropped_any


def test_cli_end_to_end(
    tiny_muse: tuple[Any, Any, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    machine, tokens, model_dir = tiny_muse
    sample_text = " ".join(f"w{(i % (WORDS - 10)) + 1}" for i in range(280))
    monkeypatch.setattr(right, "load_model", lambda m, h, say: (machine, tokens, None))
    monkeypatch.setattr(right, "build_text", lambda target, enc=None: (sample_text, [("sample.py", sample_text)]))

    out_dir = tmp_path / "cli_out"
    code = rows.main([
        str(model_dir), "--out", str(out_dir), "--tokens", "280", "--layers", "2", "--ask", "48", "--seed", "2",
    ])
    assert code == 0
    stdout = capsys.readouterr().out
    assert "layer-01" in stdout and "layer-05" in stdout
    assert "rot 16" in stdout and "ball" in stdout
    facts = json.loads((out_dir / "facts.json").read_text("utf-8"))
    assert facts["seed"] == 2
    assert facts["tokens"] == 280
    assert facts["ask"] == 48
    assert (out_dir / "layer-01.safetensors").is_file()
    assert (out_dir / "layer-05.safetensors").is_file()


def test_cli_closes_pair_after_mid_read_neural_fallback(
    tiny_muse: tuple[Any, Any, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    machine, tokens, model_dir = tiny_muse
    closed = {"runners": False, "filler": False, "rest": False}

    class _Pool:
        def __init__(self, key: str) -> None:
            self._key = key

        def shutdown(self, *, wait: bool = True) -> None:
            closed[self._key] = wait

    class _FakePair:
        def __init__(self) -> None:
            self._runners = _Pool("runners")
            self._filler = _Pool("filler")
            self._programs: dict[int, Any] = {512: object()}

        def takes(self, rows_count: int) -> bool:
            return False

        def rest(self) -> None:
            closed["rest"] = True

    fake_pair = _FakePair()
    quick = machine._quick
    assert quick is not None
    orig_read = machine.read

    def falling_back_read(state: Any, toks: Any, told: Any) -> Any:
        # Simulate `Machine._read_piece` clearing `quick.pair` on `NoNeural`.
        if quick.pair is not None:
            quick.pair = None
        return orig_read(state, toks, told)

    sample_text = " ".join(f"w{(i % (WORDS - 10)) + 1}" for i in range(160))
    monkeypatch.setattr(right, "load_model", lambda m, h, say: (machine, tokens, None))
    monkeypatch.setattr(right, "build_text", lambda target, enc=None: (sample_text, [("sample.py", sample_text)]))
    monkeypatch.setattr(machine, "read", falling_back_read)

    quick.pair = fake_pair
    try:
        code = rows.main([
            str(model_dir), "--out", str(tmp_path / "pair_out"), "--tokens", "160", "--layers", "1", "--ask", "32",
        ])
    finally:
        quick.pair = None

    assert code == 0
    assert closed == {"runners": True, "filler": True, "rest": True}
    assert fake_pair._programs == {}
