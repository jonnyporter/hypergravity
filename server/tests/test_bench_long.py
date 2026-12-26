"""Tests for `bench/long.py` with the tiny Muse model."""

from __future__ import annotations

import importlib.util
import json
import signal
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

mx = pytest.importorskip("mlx.core")

from hypergravity_server.localmodels.mlx_worker.networks import open_networks  # noqa: E402

open_networks()

_BENCH = Path(__file__).resolve().parents[2] / "bench"
_SPEC = importlib.util.spec_from_file_location("bench_long", _BENCH / "long.py")
assert _SPEC and _SPEC.loader
bench_long = importlib.util.module_from_spec(_SPEC)
sys.modules["bench_long"] = bench_long
_SPEC.loader.exec_module(bench_long)

import mac  # noqa: E402
from hypergravity_server.localmodels.mlx_worker import long as kv_long, machine as machines  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.drafts import Costs, Guesser, Lookup  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.long import Long  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.state import _leaves  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.window import SinkWindow, Window  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.work import How  # noqa: E402

from test_mlx_machine import TINY, words  # noqa: E402


class _FakeClock:
    def begin(self) -> None:
        pass

    def end(self) -> dict[str, float]:
        return {"mhz": 1200, "busy": 0.9, "watts": 15.0}


@pytest.fixture(scope="module")
def chip() -> Iterator[None]:
    if not mx.metal.is_available():
        pytest.skip("no graphics chip")
    before = mx.default_device()
    mx.set_default_device(mx.gpu)
    yield
    mx.set_default_device(before)


@pytest.fixture(scope="module")
def tiny(chip: None, tmp_path_factory: pytest.TempPathFactory) -> machines.Machine:
    from mlx.utils import tree_flatten
    from mlx_vlm.models.muse_glimmer import Model, ModelConfig

    settings = {
        **TINY,
        "text_config": {**TINY["text_config"], "layer_types": ["sliding_attention", "full_attention"] * 3},
    }
    folder = tmp_path_factory.mktemp("tiny_muse")
    (folder / "config.json").write_text(json.dumps(settings), "utf-8")
    mx.random.seed(7)
    network = Model(ModelConfig.from_dict(settings))
    named = {
        name: mx.random.normal(a.shape) * (0.3 if a.ndim > 1 else 0.05)
        for name, a in tree_flatten(network.parameters())
    }
    mx.save_safetensors(str(folder / "model.safetensors"), named, {"format": "mlx"})
    machine = machines.Machine(folder, lambda _: None)
    assert machine._quick is not None
    return machine


def test_lengths_are_read_from_words() -> None:
    assert bench_long.parse_length("1M") == 1024 * 1024
    assert bench_long.parse_length("745K") == 745 * 1024
    assert bench_long.parse_length("0.5M") == 512 * 1024
    assert bench_long.parse_length("300000") == 300000
    assert bench_long.parse_length("32K") == 32 * 1024
    assert bench_long.parse_length("128K") == 128 * 1024
    assert bench_long.parse_length(" 1m ") == 1024 * 1024
    assert bench_long.parse_length("745k") == 745 * 1024

    assert bench_long.parse_lengths("1M,32K,0.5M,745K,300000") == [
        32 * 1024, 300000, 512 * 1024, 745 * 1024, 1024 * 1024,
    ]
    for bad in ("", "0", "-5K", "abc", "1.5", "2G", "K"):
        with pytest.raises(ValueError):
            bench_long.parse_length(bad)

    assert not bench_long.use_long_for(128 * 1024, None)
    assert bench_long.use_long_for(128 * 1024 + 1, None)
    assert not bench_long.use_long_for(256 * 1024, None, can_long=False)
    assert bench_long.use_long_for(32 * 1024, "long")
    assert not bench_long.use_long_for(1024 * 1024, "usual")
    with pytest.raises(ValueError):
        bench_long.use_long_for(32 * 1024, "long", can_long=False)


def test_memory_thresholds_match_decimal_gb_and_use_no_subprocesses(monkeypatch: pytest.MonkeyPatch) -> None:
    assert bench_long.FREE_MARGIN == int(2 * mac.GB)
    assert bench_long.LOW_FREE == int(1.5 * mac.GB)

    # Free memory check on macOS must read Mach counters in-process without spawning subprocesses.
    def no_subprocess(*_: Any, **__: Any) -> Any:
        raise AssertionError("free_memory_bytes must not spawn subprocesses")

    monkeypatch.setattr(subprocess, "run", no_subprocess)
    assert bench_long.free_memory_bytes() > 0


@pytest.mark.parametrize("use_long", [False, True])
@pytest.mark.parametrize("seed_len", [30, 100])
def test_all_positions_are_right_after_filling(
    tiny: machines.Machine, use_long: bool, seed_len: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(kv_long, "PART", 256)
    monkeypatch.setattr(kv_long, "LATE", 64)

    state = bench_long.fresh_state(tiny, use_long)
    tiny.read(state, words(seed_len, seed=1), lambda _: None)
    mx.eval(state.arrays())
    first_full = next(cache for cache in _leaves(state.caches) if bench_long._is_full(cache))
    original_k = (first_full._open_k if isinstance(first_full, Long) else first_full.keys)[..., :seed_len, :] + 0
    mx.eval(original_k)

    target = 1000
    bench_long.fill_state(state, target, piece_size=128)

    assert state.length == target
    for cache in _leaves(state.caches):
        assert cache.offset == target
        if isinstance(cache, Window):
            assert cache._idx == 64
        elif isinstance(cache, Long):
            assert len(cache._parts) == 3
            assert sum(part.k.shape[2] for part in cache._parts) + cache._open == target
            assert cache.keys is not None and cache.keys.shape[2] == target
        else:
            k, v = cache.state
            assert k is not None and v is not None
            assert k.shape[2] == target and v.shape[2] == target

    if not use_long:
        filled_k = first_full.state[0]
        assert mx.array_equal(filled_k[..., :seed_len, :], original_k).item()
        assert mx.array_equal(filled_k[..., seed_len : 2 * seed_len, :], original_k).item()

    # Model continues cleanly from the filled positions for both reading and writing.
    more = words(32, seed=2)
    first = tiny.read(state, more, lambda _: None)
    assert first is not None and bool(mx.all(mx.isfinite(first)).item())
    how = How(Guesser(Lookup(), Costs(), on=False), frozenset(), 8, lambda: False)
    writer = tiny.write(state, first, how)
    written = [token for chunk in writer.run() for token in chunk]
    assert len(written) == 8 and writer.guessed == 0
    expected = target + len(more) + len(written) - 1
    assert state.length == expected
    assert all(cache.offset == expected for cache in _leaves(state.caches))

    # Growing again from the current length moves every layer up cleanly.
    bench_long.fill_state(state, 1800, piece_size=128)
    assert state.length == 1800
    assert all(cache.offset == 1800 for cache in _leaves(state.caches))


def test_sliding_caches_shrink_when_target_is_below_window(tiny: machines.Machine) -> None:
    # Two lengths closer than read+question+write (52) and both below tiny's sliding_window (64).
    tokens = words(400, seed=19)
    results, stopped = bench_long.run_lengths(
        tiny, tokens, [30, 50], rows="usual",
        read_tokens=32, question_tokens=16, write_tokens=4, piece_size=64,
        free_memory=lambda: bench_long.FREE_MARGIN + 200_000_000,
        clock=_FakeClock(),
    )
    assert stopped is None and [entry["tokens"] for entry in results] == [30, 50]

    # Directly verify Window and SinkWindow shrink _idx (and SinkWindow clears its trailing sink row).
    state = bench_long.fresh_state(tiny, False)
    tiny.read(state, words(80, seed=20), lambda _: None)
    mx.eval(state.arrays())
    pieces = bench_long._extract_full(state.caches, 50)
    bench_long._install_full(state.caches, pieces, False)
    state.length = 50
    bench_long.fill_state(state, 50, piece_size=64)
    for cache in _leaves(state.caches):
        assert cache.offset == 50
        if isinstance(cache, Window):
            assert cache._idx == 50

    sink = SinkWindow(64)
    k = mx.ones((1, 2, 80, 16), mx.float32)
    v = mx.ones((1, 2, 80, 16), mx.float32)
    sink.update_and_fetch(k, v)
    bench_long._fill_window(sink, 50, lambda: None)
    assert sink.offset == 50 and sink._idx == 50 and sink._written == 50
    assert sink.keys is not None and bool(mx.all(sink.keys[..., 50:51, :] == 0).item())
    assert sink.values is not None and bool(mx.all(sink.values[..., 50:51, :] == 0).item())


def test_length_that_does_not_fit_is_refused(tiny: machines.Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    tokens = words(600, seed=3)
    notes: list[str] = []

    # 5 MB above the 2 GB margin: 400 tokens fit (~0.3 MB), 50,000 tokens do not (~38 MB).
    results, stopped = bench_long.run_lengths(
        tiny, tokens, [400, 50000], rows="usual",
        read_tokens=32, question_tokens=16, write_tokens=4, piece_size=128,
        free_memory=lambda: bench_long.FREE_MARGIN + 5_000_000,
        clock=_FakeClock(), on_stop=notes.append,
    )
    assert [entry["tokens"] for entry in results] == [400]
    assert results[0]["read"]["tokens"] == 32
    assert results[0]["question"]["tokens"] == 16
    assert results[0]["write"]["tokens"] == 4
    assert results[0]["write"]["steps"] == 4
    assert stopped is not None and notes == [stopped] and "50000" in stopped and "keeps 2.0 GB" in stopped

    # Refusing a mode switch must happen before tearing down existing caches.
    extracted = 0
    real_extract = bench_long._extract_full

    def counted_extract(*args: Any, **kwargs: Any) -> Any:
        nonlocal extracted
        extracted += 1
        return real_extract(*args, **kwargs)

    monkeypatch.setattr(bench_long, "_extract_full", counted_extract)
    none_results, none_stopped = bench_long.run_lengths(
        tiny, tokens, [10000], rows="long",
        read_tokens=32, question_tokens=16, write_tokens=4, piece_size=128,
        free_memory=lambda: bench_long.FREE_MARGIN + 1000,
        clock=_FakeClock(),
    )
    assert none_results == [] and none_stopped is not None and extracted == 0


def test_low_memory_in_the_middle_stops_run(tiny: machines.Machine) -> None:
    tokens = words(600, seed=4)
    calls = 0

    def dropping() -> int:
        nonlocal calls
        calls += 1
        # Generous for initial seed and fit check, then falls under 1.5 GB while filling.
        if calls <= 10:
            return bench_long.FREE_MARGIN + 100_000_000
        return bench_long.LOW_FREE - 1

    with pytest.raises(bench_long.LowMemory, match="under 1.5 GB"):
        bench_long.run_lengths(
            tiny, tokens, [2000], rows="usual",
            read_tokens=32, question_tokens=16, write_tokens=4, piece_size=64,
            free_memory=dropping, guard_every=0.0, clock=_FakeClock(),
        )
    assert calls >= 11

    # Dropping during single-token writing must exit via Writer.stopped and roll back any prefetched token.
    state = bench_long.fresh_state(tiny, False)
    tiny.read(state, words(100, seed=8), lambda _: None)
    write_calls = 0

    def drop_during_write() -> int:
        nonlocal write_calls
        write_calls += 1
        # Passes read (7 checks), pre-question force (1), question (7), pre-write force (1), and 2 write tokens.
        if write_calls <= 18:
            return bench_long.FREE_MARGIN + 100_000_000
        return bench_long.LOW_FREE - 1

    guard = bench_long._MemoryGuard(drop_during_write, every=0.0)
    with pytest.raises(bench_long.LowMemory, match="under 1.5 GB"):
        bench_long.measure_at(
            tiny, state, words(32, seed=9), words(16, seed=10),
            write_tokens=16, clock=_FakeClock(), guard=guard, free_memory=drop_during_write,
        )
    assert 100 + 32 + 16 < state.length < 100 + 32 + 16 + 16
    assert all(cache.offset == state.length for cache in _leaves(state.caches))


def test_non_quick_muse_refuses_long_and_stays_usual_by_default(
    tiny: machines.Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert tiny._quick is not None
    monkeypatch.setattr(tiny.words, "model", tiny._quick._model)
    monkeypatch.setattr(tiny, "_quick", None)
    monkeypatch.setattr(machines, "_LONG", 500)
    tokens = words(600, seed=6)

    with pytest.raises(ValueError, match="QuickMuse"):
        bench_long.fresh_state(tiny, True)
    with pytest.raises(ValueError, match="QuickMuse"):
        bench_long.run_lengths(
            tiny, tokens, [400], rows="long",
            read_tokens=32, question_tokens=16, write_tokens=4,
            free_memory=lambda: bench_long.FREE_MARGIN + 200_000_000, clock=_FakeClock(),
        )
    with pytest.raises(ValueError, match="QuickMuse"):
        bench_long.check_quality(tiny, words(400, seed=7), compare=50, part=128, late=32)

    results, stopped = bench_long.run_lengths(
        tiny, tokens, [400, 1000], rows=None,
        read_tokens=32, question_tokens=16, write_tokens=4, piece_size=128,
        free_memory=lambda: bench_long.FREE_MARGIN + 200_000_000, clock=_FakeClock(),
    )
    assert stopped is None
    assert [(entry["tokens"], entry["rows"]) for entry in results] == [(400, "usual"), (1000, "usual")]


def test_run_lengths_switches_default_rows_above_threshold(
    tiny: machines.Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(machines, "_LONG", 500)
    monkeypatch.setattr(kv_long, "PART", 256)
    monkeypatch.setattr(kv_long, "LATE", 64)

    tokens = words(600, seed=5)
    results, stopped = bench_long.run_lengths(
        tiny, tokens, [400, 1000], rows=None,
        read_tokens=32, question_tokens=16, write_tokens=4, piece_size=128,
        free_memory=lambda: bench_long.FREE_MARGIN + 200_000_000,
        clock=_FakeClock(),
    )
    assert stopped is None
    assert [(entry["tokens"], entry["rows"]) for entry in results] == [(400, "usual"), (1000, "long")]
    for entry in results:
        assert entry["read"]["tok_s"] > 0
        assert entry["question"]["first_seconds"] > 0
        assert entry["write"]["tok_s"] > 0
        assert entry["memory"]["peak_gb"] >= entry["memory"]["active_gb"] >= 0


def test_check_gives_100_percent_for_same_rows_twice(
    tiny: machines.Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    tokens = words(1200, seed=13)
    part_before, late_before = kv_long.PART, kv_long.LATE

    class _ForbidPair:
        def read(self, *_: Any, **__: Any) -> Any:
            raise AssertionError("Neural Engine pair must be disabled during check_quality")

    sentinel = _ForbidPair()
    assert tiny._quick is not None
    monkeypatch.setattr(tiny._quick, "pair", sentinel)

    same_usual = bench_long.check_quality(
        tiny, tokens, compare=100, part=256, late=64, rows=("usual", "usual"), step_size=40,
    )
    assert same_usual["same_top1"] == 1.0
    assert same_usual["mean_logp_diff"] == 0.0
    assert same_usual["max_logp_diff"] == 0.0
    assert tiny._quick.pair is sentinel

    same_long = bench_long.check_quality(
        tiny, tokens, compare=100, part=256, late=64, rows=("long", "long"), step_size=40,
    )
    assert same_long["closed_parts"] > 0
    assert same_long["same_top1"] == 1.0
    assert same_long["mean_logp_diff"] == 0.0
    assert same_long["max_logp_diff"] == 0.0
    assert tiny._quick.pair is sentinel

    # Real comparison between usual and packed 8-bit long rows.
    packed = bench_long.check_quality(tiny, tokens, compare=100, part=256, late=64, step_size=40)
    assert packed["closed_parts"] > 0
    assert 0.0 <= packed["same_top1"] <= 1.0
    assert 0.0 <= packed["mean_logp_diff"] <= packed["max_logp_diff"]
    assert kv_long.PART == part_before and kv_long.LATE == late_before
    assert tiny._quick.pair is sentinel


def test_main_cleans_up_watch_and_signal_on_load_interruption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    finished = 0

    class _FakeWatch:
        def __init__(self, _pids: Any) -> None:
            pass

        def base(self) -> int:
            return 0

        def finish(self) -> dict[str, float]:
            nonlocal finished
            finished += 1
            return {"most_gb": 0.0, "swapped_out_gb": 0.0}

    prior = signal.getsignal(signal.SIGTERM)
    monkeypatch.setattr(mac, "MemoryWatch", _FakeWatch)
    monkeypatch.setattr(bench_long, "Tokenizer", lambda _: None)
    monkeypatch.setattr(bench_long, "Machine", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))

    assert bench_long.main([str(tmp_path), "--lengths", "1K"]) == 75
    assert finished == 1
    assert signal.getsignal(signal.SIGTERM) is prior

    monkeypatch.setattr(bench_long, "Machine", lambda *_: (_ for _ in ()).throw(RuntimeError("bad weights")))
    with pytest.raises(RuntimeError, match="bad weights"):
        bench_long.main([str(tmp_path), "--lengths", "1K"])
    assert finished == 2
    assert signal.getsignal(signal.SIGTERM) is prior


def test_repo_tokens_uses_repository_files() -> None:
    tokens, info = bench_long.repo_tokens(lambda text: [ord(ch) % 250 for ch in text], 500)
    again, info_again = bench_long.repo_tokens(lambda text: [ord(ch) % 250 for ch in text], 500)
    assert len(tokens) == 500
    assert tokens == again
    assert info["files"] >= 1 and info == info_again
