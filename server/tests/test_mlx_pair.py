"""Reading text with the graphics chip and Apple's Neural Engine together.

They need MLX, which the helper itself does not have. Run them with the engine's packages:
PYTHONPATH=<engine>/lib/python3.13/site-packages python -m pytest tests/test_mlx_pair.py
"""

from __future__ import annotations

import ctypes
import gc
import json
import random
import shutil
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import Future, wait
from pathlib import Path
from typing import Any

import pytest

np = pytest.importorskip("numpy")
mx = pytest.importorskip("mlx.core")
nn = pytest.importorskip("mlx.nn")

from hypergravity_server.localmodels.mlx_worker.networks import open_networks  # noqa: E402

open_networks()

from hypergravity_server.localmodels.mlx_worker import machine as machines  # noqa: E402
from hypergravity_server.localmodels.mlx_worker import neural, pair  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.programs import Program  # noqa: E402

WORDS = 300
SMALL: dict[str, Any] = {
    "model_type": "muse_glimmer",
    "image_token_id": 298, "video_token_id": 297, "out_hidden_size": 128, "projector_hidden_size": 32,
    "text_config": {
        "model_type": "muse_glimmer_text", "vocab_size": WORDS, "hidden_size": 1024, "intermediate_size": 7168,
        "num_hidden_layers": 6, "num_attention_heads": 8, "num_key_value_heads": 4, "head_dim": 128,
        "sliding_window": 64, "eos_token_id": 299,
    },
    "vision_config": {
        "hidden_size": 32, "intermediate_size": 32, "num_attention_heads": 2, "num_hidden_layers": 1,
        "video_compression_ratio": 4,
    },
}


def _words(count: int, seed: int = 1) -> list[int]:
    dice = random.Random(seed)
    return [dice.randrange(WORDS - 10) for _ in range(count)]


def _error(found: mx.array, exact: mx.array) -> float:
    diff = mx.linalg.norm((found - exact).reshape(-1))
    base = mx.linalg.norm(exact.reshape(-1))
    return float((diff / base).item())


def _varint(data: bytes, at: int) -> tuple[int, int]:
    value, shift = 0, 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, at
        shift += 7


def _fields(data: bytes) -> list[tuple[int, int | bytes]]:
    found: list[tuple[int, int | bytes]] = []
    at = 0
    while at < len(data):
        tag, at = _varint(data, at)
        number, wire = tag >> 3, tag & 7
        if wire == 0:
            value, at = _varint(data, at)
            found.append((number, value))
        elif wire == 2:
            size, at = _varint(data, at)
            found.append((number, data[at : at + size]))
            at += size
        else:
            raise AssertionError(f"unexpected wire type {wire}")
    return found


def _all_bytes(fields: list[tuple[int, int | bytes]], number: int) -> list[bytes]:
    out: list[bytes] = []
    for tag, value in fields:
        if tag == number:
            assert isinstance(value, bytes)
            out.append(value)
    return out


def _one_int(fields: list[tuple[int, int | bytes]], number: int) -> int:
    values = [value for tag, value in fields if tag == number]
    assert len(values) == 1 and isinstance(values[0], int)
    return values[0]


def _one_bytes(fields: list[tuple[int, int | bytes]], number: int) -> bytes:
    values = _all_bytes(fields, number)
    assert len(values) == 1
    return values[0]


def _packed_ints(data: bytes) -> tuple[int, ...]:
    values: list[int] = []
    at = 0
    while at < len(data):
        value, at = _varint(data, at)
        values.append(value)
    return tuple(values)


def _describe_feature(raw: bytes) -> tuple[str, tuple[int, ...]]:
    feature = _fields(raw)
    name = _one_bytes(feature, 1).decode("utf-8")
    feature_type = _fields(_one_bytes(feature, 3))
    array_type = _fields(_one_bytes(feature_type, 5))
    return name, _packed_ints(_one_bytes(array_type, 1))


def _simulate_layers(
    share: pair.Share,
    *,
    neural_time: float,
    graphics_time: float,
    part: float,
    rows: int,
    padded: int,
    rng: random.Random,
    layers: int = 60,
) -> tuple[int, float]:
    """Feeds `layers` simulated layers to `share` and returns the best tile count and hit rate on the last 40."""
    most = share.most
    best = min(range(1, most + 1), key=lambda tiles: max(neural_time * tiles, graphics_time * (1.0 - part * tiles)))

    def measure(tiles: int) -> tuple[float, float]:
        neural_part = neural_time * tiles * (1.0 + rng.uniform(-0.05, 0.05))
        graphics_part = graphics_time * (1.0 - part * tiles) * (1.0 + rng.uniform(-0.05, 0.05))
        seconds = max(neural_part, graphics_part)
        return seconds, seconds - neural_part

    picks: list[int] = []
    for _ in range(layers):
        chosen = share.tiles(rows, padded, most)
        seconds, idle = measure(chosen)
        share.learn(rows, padded, chosen, seconds, idle)
        picks.append(chosen)
    recent = picks[-40:]
    return best, sum(chosen == best for chosen in recent) / len(recent)


@pytest.fixture(scope="module", autouse=True)
def on_the_graphics_chip() -> Iterator[None]:
    """Other tests compute with the processor and leave it at that."""
    if not mx.metal.is_available():
        pytest.skip("there is no graphics chip")
    before = mx.default_device()
    mx.set_default_device(mx.gpu)
    yield
    mx.set_default_device(before)


@pytest.fixture(scope="module")
def neural_lib(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Builds libneural.dylib into a temporary folder and puts it first on sys.path."""
    if shutil.which("xcrun") is None:
        pytest.skip("xcrun is not available")
    source = Path(__file__).resolve().parents[2] / "mac" / "engines" / "neural" / "neural.m"
    if not source.is_file():
        pytest.skip(f"{source} is not present")
    folder = tmp_path_factory.mktemp("neural")
    built = folder / "libneural.dylib"
    result = subprocess.run(
        [
            "xcrun", "clang", "-O3", "-fobjc-arc", "-fvisibility=hidden", "-mmacosx-version-min=15.0",
            "-arch", "arm64", "-dynamiclib", "-install_name", "@rpath/libneural.dylib",
            "-framework", "CoreML", "-framework", "CoreVideo", "-framework", "Foundation",
            "neural.m", "-o", str(built),
        ],
        cwd=source.parent, capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        pytest.skip(f"could not build libneural.dylib: {result.stderr.strip()}")
    entry = str(folder)
    sys.path.insert(0, entry)
    neural._library.cache_clear()
    try:
        yield folder
    finally:
        gc.collect()
        if entry in sys.path:
            sys.path.remove(entry)
        neural._library.cache_clear()


@pytest.fixture(scope="module")
def small_folder(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Writes a small 4-bit Muse Glimmer network of random numbers once for the module.

    As in the file people use, the scales of its packed weights are float16 and its norms bfloat16.
    """
    from mlx.utils import tree_flatten, tree_unflatten
    from mlx_vlm.models.muse_glimmer import Model, ModelConfig

    folder = tmp_path_factory.mktemp("small")
    config = {**SMALL, "quantization": {"group_size": 64, "bits": 4}}
    (folder / "config.json").write_text(json.dumps(config))
    mx.random.seed(7)
    network = Model(ModelConfig.from_dict(SMALL))
    named = [
        (
            name,
            (mx.random.normal(a.shape) * (a.shape[-1] ** -0.5 if a.ndim > 1 else 0.05)).astype(mx.bfloat16),
        )
        for name, a in tree_flatten(network.parameters())
    ]
    network.update(tree_unflatten(named))
    nn.quantize(
        network,
        group_size=64,
        bits=4,
        class_predicate=lambda _, module: hasattr(module, "to_quantized") and module.weight.shape[-1] % 64 == 0,
    )
    weights = {
        name: a.astype(mx.float16) if name.endswith((".scales", ".biases")) else a
        for name, a in tree_flatten(network.parameters())
    }
    mx.eval(weights)
    mx.save_safetensors(str(folder / "model.safetensors"), weights, {"format": "mlx"})
    return folder


@pytest.fixture(scope="module")
def small(small_folder: Path, neural_lib: Path) -> Iterator[machines.Machine]:
    """Loads the small network once with both chips ready."""
    del neural_lib
    machine = machines.Machine(small_folder, lambda share: None)
    assert machine._quick is not None and machine._quick.pair is not None
    wait(machine._quick.pair._programs.values())
    try:
        yield machine
    finally:
        both = machine._quick.pair
        if both is not None:
            both._runners.shutdown(wait=True)
            both._filler.shutdown(wait=True)
            both._programs.clear()
            both.rest()


@pytest.mark.parametrize(
    ("graphics_per_row",),
    [(112e-6,), (148e-6,)],
    ids=["quick-graphics", "hot-graphics"],
)
def test_share_finds_the_best_split(graphics_per_row: float) -> None:
    """Share settles on the fastest tile count for both a quick and a hot graphics chip."""
    rows, padded, part, most = 1024, 1024, 0.05, 8
    share = pair.Share(part, most)
    rng = random.Random(1)
    _, hit_rate = _simulate_layers(
        share,
        neural_time=20e-6 * padded,
        graphics_time=graphics_per_row * rows,
        part=part,
        rows=rows,
        padded=padded,
        rng=rng,
    )
    assert hit_rate >= 0.85


def test_share_follows_a_changing_graphics_chip() -> None:
    """Share adapts when the graphics chip slows down and later speeds back up."""
    rows, padded, part, most = 1024, 1024, 0.05, 8
    neural_time = 20e-6 * padded
    quick_time, slow_time = 112e-6 * rows, 148e-6 * rows
    share = pair.Share(part, most)
    rng = random.Random(1)

    best_quick, quick_rate = _simulate_layers(
        share, neural_time=neural_time, graphics_time=quick_time, part=part, rows=rows, padded=padded, rng=rng,
    )
    best_slow, slow_rate = _simulate_layers(
        share, neural_time=neural_time, graphics_time=slow_time, part=part, rows=rows, padded=padded, rng=rng,
    )
    best_again, again_rate = _simulate_layers(
        share, neural_time=neural_time, graphics_time=quick_time, part=part, rows=rows, padded=padded, rng=rng,
    )

    assert best_quick != best_slow
    assert best_again == best_quick
    assert quick_rate >= 0.85
    assert slow_rate >= 0.85
    assert again_rate >= 0.85


def test_program_writes_valid_coreml_fields() -> None:
    """Program writes version 8, input and output shapes, main, CoreML7, and operations in order."""
    program = Program()
    left = program.take("left", 1, 4, 8)
    right = program.take("right", 1, 4, 8)
    added = program("add", (1, 4, 8), x=left, y=right)
    scaled = program("mul", (1, 4, 8), name="out", x=added, y=right)
    program.give(scaled)

    top = _fields(program.written())
    assert _one_int(top, 1) == 8

    description = _fields(_one_bytes(top, 2))
    inputs = [_describe_feature(raw) for raw in _all_bytes(description, 1)]
    outputs = [_describe_feature(raw) for raw in _all_bytes(description, 10)]
    assert inputs == [("left", (1, 4, 8)), ("right", (1, 4, 8))]
    assert outputs == [("out", (1, 4, 8))]

    ml_program = _fields(_one_bytes(top, 502))
    fn_entry = _fields(_one_bytes(ml_program, 2))
    assert _one_bytes(fn_entry, 1).decode("utf-8") == "main"

    function = _fields(_one_bytes(fn_entry, 2))
    assert _one_bytes(function, 2).decode("utf-8") == "CoreML7"
    block_entry = _fields(_one_bytes(function, 3))
    assert _one_bytes(block_entry, 1).decode("utf-8") == "CoreML7"

    block = _fields(_one_bytes(block_entry, 2))
    block_outputs = [raw.decode("utf-8") for raw in _all_bytes(block, 2)]
    operations = [_one_bytes(_fields(step), 1).decode("utf-8") for step in _all_bytes(block, 3)]
    assert block_outputs == ["out"]
    assert operations == ["add", "mul"]


@pytest.mark.parametrize("kind", ["float16", "bfloat16"])
def test_unpacked_weights_match_exact_math(neural_lib: Path, kind: str) -> None:
    """Weights unpacked by the library match 32-bit dequantization rounded to float16."""
    del neural_lib
    rows, columns, scale = 128, 192, 8.0
    mx.random.seed(11)
    linear = nn.Linear(columns, rows, bias=False)
    linear.weight = mx.random.normal((rows, columns))
    layer = nn.QuantizedLinear.from_linear(linear, group_size=64, bits=4)
    layer.scales, layer.biases = layer.scales.astype(getattr(mx, kind)), layer.biases.astype(getattr(mx, kind))
    mx.eval(layer.parameters())

    program = Program()
    x = program.take("x", 1, columns, rows)
    w = program.take("w", 1, columns, rows)
    program.give(program("add", (1, columns, rows), name="y", x=x, y=w))

    ready = neural.Ready(program)
    weights = neural.Memory(columns, rows)
    into = neural.Memory(columns, rows)
    out = neural.Memory(columns, rows)
    call = ready.call(x=into, w=weights, y=out)
    way = neural.Way([call], into, out)
    packed = neural.Packed(layer)

    given = np.zeros((columns, rows), dtype=np.float16)
    found = np.empty((columns, rows), dtype=np.float16)
    board = neural.Board(1, 1)
    try:
        assert board.fill(0, -1, [packed.part(0, rows, 0, columns, scale, weights)], 2)
        board.chain(0, way, given, found)
    finally:
        board.end()

    raw = np.array(layer.weight, dtype=np.uint32)
    shifts = np.arange(0, 32, 4, dtype=np.uint32)
    nibbles = ((raw[:, :, None] >> shifts) & 0xF).reshape(rows, columns).astype(np.float32)
    scales = np.repeat(np.array(layer.scales.astype(mx.float32)), 64, axis=1)
    biases = np.repeat(np.array(layer.biases.astype(mx.float32)), 64, axis=1)
    expected = (np.float32(scale) * (nibbles * scales + biases)).T.astype(np.float16)

    assert np.array_equal(found, expected)


@pytest.mark.parametrize("length", [2048, 1500, 769, 513, 300, 257])
def test_reading_with_both_chips_matches_usual_way(small: machines.Machine, length: int) -> None:
    """Reading behind 300 tokens with both chips stays close to the usual pass on the last token and watched layers."""
    quick = small._quick
    assert quick is not None and quick.pair is not None
    both = quick.pair
    ids = mx.array([_words(300 + length)])
    embed_bf16 = quick.embed_norm(quick.embed_tokens(ids))
    mx.eval(embed_bf16)

    outs: list[list[mx.array]] = []
    try:
        quick.last_only = True
        small.watch.wanted = (1, 3)
        for way in ("exact", "usual", "pair"):
            quick.pair = both if way == "pair" else None
            state = small.fresh()
            embed = embed_bf16.astype(mx.float32) if way == "exact" else embed_bf16
            out = mx.array(0)
            seen: list[mx.array] = []
            for start, stop in ((0, 300), (300, 300 + length)):
                out = quick(None, state.caches, inputs_embeds=embed[:, start:stop])
                seen = small.watch.taken()
                mx.eval(out, seen, state.arrays())
            outs.append([part.astype(mx.float32) for part in (out, *seen)])
    finally:
        quick.pair = both
        small.watch.wanted = ()
        quick.last_only = False

    exact_out, usual_out, pair_out = outs
    assert [part.shape for part in pair_out] == [part.shape for part in usual_out]
    for usual_part, pair_part, exact_part in zip(usual_out, pair_out, exact_out, strict=True):
        assert _error(pair_part, exact_part) <= 1.5 * _error(usual_part, exact_part) + 0.002


@pytest.mark.parametrize("place", [0, 1000, 1600])
def test_stopping_in_the_middle_keeps_the_state(small: machines.Machine, place: int) -> None:
    """Stopping mid-read restores the state and all caches so reading again matches a fresh state."""
    class Halt(Exception):
        pass

    quick = small._quick
    assert quick is not None and quick.pair is not None
    tokens = _words(2348)
    state = small.fresh()
    small.read(state, tokens[:300], lambda done: None)

    def halt(done: int) -> None:
        if done > place:
            raise Halt

    with pytest.raises(Halt):
        small.read(state, tokens[300:2348], halt)

    assert state.length == 300
    assert {cache.offset for cache in state.caches} == {300}
    assert quick.pair is not None

    again = small.read(state, tokens[300:2348], lambda done: None)
    assert again is not None
    assert state.length == 2348

    fresh = small.fresh()
    small.read(fresh, tokens[:300], lambda done: None)
    expected = small.read(fresh, tokens[300:2348], lambda done: None)
    assert expected is not None
    mx.eval(again, expected)

    assert again.shape == expected.shape
    assert _error(again.astype(mx.float32), expected.astype(mx.float32)) < 0.02


def test_nobody_waits_for_programs_that_are_not_ready(small: machines.Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    """macOS can take long to build them. Until then the graphics chip reads alone, and then both do."""
    quick = small._quick
    assert quick is not None and quick.pair is not None
    both, tokens, used = quick.pair, _words(2048), []
    ready, coming = both._programs, {high: Future[neural.Ready]() for high in (pair.HIGH, pair.LOW)}
    usual = both.read
    monkeypatch.setattr(both, "read", lambda *given: used.append(given[0].shape[1]) or usual(*given))
    monkeypatch.setattr(both, "_programs", coming)
    small.read(small.fresh(), tokens, lambda done: None)
    assert used == []
    # The one for short pieces is ready first.
    coming[pair.LOW].set_result(ready[pair.LOW].result())
    small.read(small.fresh(), tokens, lambda done: None)
    small.read(small.fresh(), tokens[:600], lambda done: None)
    assert used == [600]
    coming[pair.HIGH].set_result(ready[pair.HIGH].result())
    small.read(small.fresh(), tokens, lambda done: None)
    assert used == [600, 2048]


def test_numbers_too_large_fall_back_to_graphics_chip(small: machines.Machine) -> None:
    """Values that overflow 16-bit neural math fall back to the exact usual result and turn off the second chip."""
    quick = small._quick
    assert quick is not None
    saved_pair = quick.pair
    up = quick.layers[2].mlp.up_proj
    saved_scales, saved_biases = up.scales, up.biases
    temp_pair: pair.Pair | None = None
    try:
        up.scales, up.biases = saved_scales * 4000, saved_biases * 4000
        mx.eval(up.scales, up.biases)
        tokens = _words(2248)

        quick.pair = None
        usual_state = small.fresh()
        small.read(usual_state, tokens[:200], lambda done: None)
        expected = small.read(usual_state, tokens[200:], lambda done: None)
        assert expected is not None
        mx.eval(expected)

        temp_pair = pair.Pair(quick.layers)
        wait(temp_pair._programs.values())
        quick.pair = temp_pair
        state = small.fresh()
        small.read(state, tokens[:200], lambda done: None)
        assert quick.pair is temp_pair
        got = small.read(state, tokens[200:], lambda done: None)
        assert got is not None
        mx.eval(got)

        assert mx.all(mx.isfinite(got)).item()
        assert mx.array_equal(got, expected).item()
        assert state.length == 2248
        assert quick.pair is None
    finally:
        up.scales, up.biases = saved_scales, saved_biases
        quick.pair = saved_pair
        if temp_pair is not None:
            temp_pair._runners.shutdown(wait=True)
            temp_pair._filler.shutdown(wait=True)
            temp_pair._programs.clear()
            temp_pair.rest()


def test_a_file_with_two_kinds_of_numbers_is_read_by_the_library(small_folder: Path, tmp_path: Path) -> None:
    """The quick network needs one kind of numbers from all products. Others are still read, only slower."""
    weights = mx.load(str(small_folder / "model.safetensors"))
    for name in [name for name in weights if "embed_tokens" in name and name.endswith((".scales", ".biases"))]:
        weights[name] = weights[name].astype(mx.bfloat16)
    mx.save_safetensors(str(tmp_path / "model.safetensors"), weights, {"format": "mlx"})
    shutil.copy(small_folder / "config.json", tmp_path)
    machine = machines.Machine(tmp_path, lambda share: None)
    assert machine._quick is None
    state = machine.fresh()
    found = machine.read(state, _words(600), lambda done: None)
    assert found is not None and mx.all(mx.isfinite(found)).item() and state.length == 600


def test_a_library_of_another_build_is_refused(neural_lib: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When the library and Python don't agree on how a part of the weights is described, it isn't used."""
    del neural_lib

    class Older(ctypes.Structure):
        _fields_ = neural._Part._fields_[:-1]

    neural._library.cache_clear()
    monkeypatch.setattr(neural, "_Part", Older)
    with pytest.raises(neural.NoNeural, match="another build"):
        neural._library()
    monkeypatch.undo()
    neural._library.cache_clear()


def test_missing_library_falls_back_to_graphics_chip(
    small_folder: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without libneural.dylib, reading 600 tokens succeeds with the exact usual result and disables the second chip."""
    monkeypatch.setattr(pair, "fits", lambda layers: False)
    machine = machines.Machine(small_folder, lambda share: None)
    monkeypatch.undo()
    quick = machine._quick
    assert quick is not None and quick.pair is None

    tokens = _words(600)
    usual_state = machine.fresh()
    expected = machine.read(usual_state, tokens, lambda done: None)
    assert expected is not None
    mx.eval(expected)

    saved_path = sys.path[:]
    missing_pair: pair.Pair | None = None
    try:
        sys.path[:] = [str(tmp_path)]
        neural._library.cache_clear()
        missing_pair = pair.Pair(quick.layers)
        wait(missing_pair._programs.values())
        quick.pair = missing_pair
        state = machine.fresh()
        got = machine.read(state, tokens, lambda done: None)
        assert got is not None
        mx.eval(got)
        pair_after = quick.pair
        missing_pair._runners.shutdown(wait=True)
        missing_pair._filler.shutdown(wait=True)
        missing_pair._programs.clear()
    finally:
        sys.path[:] = saved_path
        neural._library.cache_clear()

    assert mx.array_equal(got, expected).item()
    assert state.length == 600
    assert pair_after is None


def test_qwen35_reads_with_both_chips_and_falls_back(neural_lib: Path, tmp_path: Path) -> None:
    """Dense 4-bit Qwen3.5 models use both chips for prefill, match GPU-only output, and fall back cleanly."""
    del neural_lib
    from mlx.utils import tree_flatten, tree_unflatten
    from mlx_vlm.models.qwen3_5 import Model, ModelConfig, TextConfig, VisionConfig

    qwen_cfg: dict[str, Any] = {
        "model_type": "qwen3_5",
        "text_config": {
            "model_type": "qwen3_5_text", "vocab_size": WORDS, "hidden_size": 1024, "intermediate_size": 7168,
            "num_hidden_layers": 4, "num_attention_heads": 8, "num_key_value_heads": 2, "head_dim": 128,
            "full_attention_interval": 4, "linear_num_key_heads": 4, "linear_num_value_heads": 8,
            "linear_key_head_dim": 64, "linear_value_head_dim": 64, "linear_conv_kernel_dim": 4,
            "rms_norm_eps": 1e-6, "max_position_embeddings": 4096, "eos_token_id": 299,
        },
        "vision_config": {
            "depth": 1, "hidden_size": 32, "intermediate_size": 32, "num_heads": 2, "out_hidden_size": 1024,
        },
    }
    folder = tmp_path / "small_qwen35"
    folder.mkdir()
    (folder / "config.json").write_text(json.dumps({**qwen_cfg, "quantization": {"group_size": 64, "bits": 4}}))
    mx.random.seed(13)
    cfg = ModelConfig.from_dict(qwen_cfg)
    cfg.text_config = TextConfig.from_dict(qwen_cfg["text_config"])
    cfg.vision_config = VisionConfig.from_dict(qwen_cfg["vision_config"])
    network = Model(cfg)
    named = [
        (
            name,
            (
                mx.random.normal(a.shape) * (a.shape[-1] ** -0.5)
                if a.ndim > 1
                else 1.0 + mx.random.normal(a.shape) * 0.05
            ).astype(mx.bfloat16),
        )
        for name, a in tree_flatten(network.parameters())
    ]
    network.update(tree_unflatten(named))
    nn.quantize(
        network,
        group_size=64,
        bits=4,
        class_predicate=lambda _, module: hasattr(module, "to_quantized") and module.weight.shape[-1] % 64 == 0,
    )
    weights = {
        name: a.astype(mx.float16) if name.endswith((".scales", ".biases")) else a
        for name, a in tree_flatten(network.parameters())
    }
    mx.eval(weights)
    mx.save_safetensors(str(folder / "model.safetensors"), weights, {"format": "mlx"})

    machine = machines.Machine(folder, lambda share: None)
    assert machine._quick is None and machine._pair_model is not None and machine._pair_model.pair is not None
    both = machine._pair_model.pair
    wait(both._programs.values())
    try:
        tokens = _words(1100, seed=5)
        # GPU-only reference across two chunks
        machine._pair_model.pair = None
        ref_state = machine.fresh()
        machine.read(ref_state, tokens[:200], lambda done: None)
        ref = machine.read(ref_state, tokens[200:], lambda done: None)
        assert ref is not None
        mx.eval(ref)

        # Dual-chip ANE+GPU path
        machine._pair_model.pair = both
        used: list[int] = []
        orig_read = both.read
        both.read = lambda *given, **kw: used.append(given[0].shape[1]) or orig_read(*given, **kw)  # type: ignore[method-assign]
        pair_state = machine.fresh()
        machine.read(pair_state, tokens[:200], lambda done: None)
        got = machine.read(pair_state, tokens[200:], lambda done: None)
        assert got is not None
        mx.eval(got)
        assert used == [900]
        assert pair_state.length == 1100
        assert _error(got.astype(mx.float32), ref.astype(mx.float32)) < 0.02

        # Next decode token after dual-chip prefill also matches GPU-only
        next_tok = mx.array([_words(1, seed=9)[0]])
        ref_next = machine.step(ref_state, next_tok)
        got_next = machine.step(pair_state, next_tok)
        mx.eval(ref_next, got_next)
        assert _error(got_next.astype(mx.float32), ref_next.astype(mx.float32)) < 0.02

        # NoNeural fallback restores ArraysCache + KVCache cleanly
        both.read = lambda *given, **kw: (_ for _ in ()).throw(neural.NoNeural("test"))  # type: ignore[method-assign]
        fb_state = machine.fresh()
        machine.read(fb_state, tokens[:200], lambda done: None)
        fb = machine.read(fb_state, tokens[200:], lambda done: None)
        assert fb is not None
        mx.eval(fb)
        assert machine._pair_model.pair is None
        assert mx.array_equal(fb, ref).item()
    finally:
        both._runners.shutdown(wait=True)
        both._filler.shutdown(wait=True)
        both._programs.clear()
        both.rest()


def test_gemma4_reads_with_both_chips_and_falls_back(neural_lib: Path, tmp_path: Path) -> None:
    """Dense 4-bit Gemma 4 models use both chips (GeGLU) for prefill, match GPU-only output, and fall back cleanly."""
    del neural_lib
    from mlx.utils import tree_flatten, tree_unflatten
    from mlx_vlm.models.gemma4 import Model, ModelConfig, TextConfig, VisionConfig

    gemma_cfg: dict[str, Any] = {
        "model_type": "gemma4",
        "hidden_size": 1024,
        "vocab_size": WORDS,
        "text_config": {
            "model_type": "gemma4_text", "vocab_size": WORDS, "hidden_size": 1024, "intermediate_size": 7168,
            "num_hidden_layers": 4, "num_attention_heads": 8, "num_key_value_heads": 4,
            "num_global_key_value_heads": 2, "head_dim": 128, "global_head_dim": 128,
            "sliding_window": 128, "sliding_window_pattern": 2, "num_kv_shared_layers": 0,
            "hidden_size_per_layer_input": 0, "use_double_wide_mlp": False, "enable_moe_block": False,
            "hidden_activation": "gelu_pytorch_tanh", "rms_norm_eps": 1e-6, "max_position_embeddings": 4096,
        },
        "vision_config": {
            "model_type": "gemma4_vision", "hidden_size": 64, "intermediate_size": 128,
            "num_hidden_layers": 1, "num_attention_heads": 2, "num_key_value_heads": 2,
            "head_dim": 32, "global_head_dim": 32,
        },
    }
    folder = tmp_path / "small_gemma4"
    folder.mkdir()
    (folder / "config.json").write_text(json.dumps({**gemma_cfg, "quantization": {"group_size": 64, "bits": 4}}))
    mx.random.seed(17)
    cfg = ModelConfig.from_dict(gemma_cfg)
    cfg.text_config = TextConfig.from_dict(gemma_cfg["text_config"])
    cfg.vision_config = VisionConfig.from_dict(gemma_cfg["vision_config"])
    network = Model(cfg)
    named = [
        (
            name,
            (
                mx.random.normal(a.shape) * (a.shape[-1] ** -0.5)
                if a.ndim > 1
                else 1.0 + mx.random.normal(a.shape) * 0.05
            ).astype(mx.bfloat16),
        )
        for name, a in tree_flatten(network.parameters())
    ]
    network.update(tree_unflatten(named))
    nn.quantize(
        network,
        group_size=64,
        bits=4,
        class_predicate=lambda _, module: hasattr(module, "to_quantized") and module.weight.shape[-1] % 64 == 0,
    )
    weights = {
        name: a.astype(mx.float16) if name.endswith((".scales", ".biases")) else a
        for name, a in tree_flatten(network.parameters())
    }
    mx.eval(weights)
    mx.save_safetensors(str(folder / "model.safetensors"), weights, {"format": "mlx"})

    machine = machines.Machine(folder, lambda share: None)
    assert machine._quick is None and machine._pair_model is not None and machine._pair_model.pair is not None
    both = machine._pair_model.pair
    wait(both._programs.values())
    try:
        tokens = _words(1100, seed=7)
        machine._pair_model.pair = None
        ref_state = machine.fresh()
        machine.read(ref_state, tokens[:200], lambda done: None)
        ref = machine.read(ref_state, tokens[200:], lambda done: None)
        assert ref is not None
        mx.eval(ref)

        machine._pair_model.pair = both
        used: list[int] = []
        orig_read = both.read
        both.read = lambda *given, **kw: used.append(given[0].shape[1]) or orig_read(*given, **kw)  # type: ignore[method-assign]
        pair_state = machine.fresh()
        machine.read(pair_state, tokens[:200], lambda done: None)
        got = machine.read(pair_state, tokens[200:], lambda done: None)
        assert got is not None
        mx.eval(got)
        assert used == [900]
        assert pair_state.length == 1100
        assert _error(got.astype(mx.float32), ref.astype(mx.float32)) < 0.02

        next_tok = mx.array([_words(1, seed=11)[0]])
        ref_next = machine.step(ref_state, next_tok)
        got_next = machine.step(pair_state, next_tok)
        mx.eval(ref_next, got_next)
        assert _error(got_next.astype(mx.float32), ref_next.astype(mx.float32)) < 0.02

        both.read = lambda *given, **kw: (_ for _ in ()).throw(neural.NoNeural("test"))  # type: ignore[method-assign]
        fb_state = machine.fresh()
        machine.read(fb_state, tokens[:200], lambda done: None)
        fb = machine.read(fb_state, tokens[200:], lambda done: None)
        assert fb is not None
        mx.eval(fb)
        assert machine._pair_model.pair is None
        assert mx.array_equal(fb, ref).item()
    finally:
        both._runners.shutdown(wait=True)
        both._filler.shutdown(wait=True)
        both._programs.clear()
        both.rest()
