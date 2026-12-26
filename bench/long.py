"""Measures reading, writing and memory at conversation lengths up to a million tokens.

    python bench/long.py <model folder> [--lengths 32K,128K,256K,512K,745K,1M] [--rows long|usual] [--out file.json]
    python bench/long.py <model folder> --check

How long a step takes depends on how many rows are kept, not on what they say. After reading a
short real text from this repository, the layers that keep everything are filled in pieces by
repeating those rows, and all positions are moved up to the length being measured.
"""

from __future__ import annotations

import argparse
import ctypes
import gc
import hashlib
import json
import os
import re
import signal
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
for _folder in (str(REPO / "server"), str(HERE)):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import mlx.core as mx  # noqa: E402

from hypergravity_server.config import GIB, get_memory_telemetry  # noqa: E402
from hypergravity_server.localmodels import fit  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.networks import open_networks  # noqa: E402
from hypergravity_server.localmodels.process import own_memory  # noqa: E402

open_networks()

from mlx_vlm.models.cache import CacheList, KVCache, RotatingKVCache  # noqa: E402

from hypergravity_server.localmodels.mlx_worker import long as kv_long, machine as machines  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.drafts import Costs, Guesser, Lookup  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.long import Long  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.machine import Machine  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.model import Tokenizer  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.state import State, _copy, _leaves  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.window import SinkWindow, Window  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.work import How  # noqa: E402

import mac  # noqa: E402
from gpu import GPUWatch  # noqa: E402

DEFAULT_LENGTHS = "32K,128K,256K,512K,745K,1M"
SEED_TOKENS = 8192
READ_TOKENS = 2048
QUESTION_TOKENS = 200
WRITE_TOKENS = 64
PIECE_TOKENS = 8192

CHECK_TOKENS = 40000
CHECK_COMPARE = 2000
CHECK_PART = 2048
CHECK_LATE = 512
CHECK_STEP = 256

FREE_MARGIN = int(2 * mac.GB)
LOW_FREE = int(1.5 * mac.GB)

_LENGTH_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kKmM]?)\s*$")
_SKIP_DIRS = frozenset({
    ".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".build", "build", "DerivedData", "node_modules",
})
_SOURCE_EXTS = frozenset({".py", ".swift"})
_SLOT = object()


class LowMemory(RuntimeError):
    """Free memory dropped below the safety floor during a run."""


@dataclass(frozen=True)
class _LayerSpec:
    """Shape and element sizes of one full-attention layer's cache."""

    batch: int
    heads: int
    k_dim: int
    v_dim: int
    k_bytes: int
    v_bytes: int
    scale_bytes: int


class _VmStats64(ctypes.Structure):
    """Mach `vm_statistics64_data_t` from `<mach/vm_statistics.h>`."""

    _fields_ = [
        ("free_count", ctypes.c_uint32),
        ("active_count", ctypes.c_uint32),
        ("inactive_count", ctypes.c_uint32),
        ("wire_count", ctypes.c_uint32),
        ("zero_fill_count", ctypes.c_uint64),
        ("reactivations", ctypes.c_uint64),
        ("pageins", ctypes.c_uint64),
        ("pageouts", ctypes.c_uint64),
        ("faults", ctypes.c_uint64),
        ("cow_faults", ctypes.c_uint64),
        ("lookups", ctypes.c_uint64),
        ("hits", ctypes.c_uint64),
        ("purges", ctypes.c_uint64),
        ("purgeable_count", ctypes.c_uint32),
        ("speculative_count", ctypes.c_uint32),
        ("decompressions", ctypes.c_uint64),
        ("compressions", ctypes.c_uint64),
        ("swapins", ctypes.c_uint64),
        ("swapouts", ctypes.c_uint64),
        ("compressor_page_count", ctypes.c_uint32),
        ("throttled_count", ctypes.c_uint32),
        ("external_page_count", ctypes.c_uint32),
        ("internal_page_count", ctypes.c_uint32),
        ("total_uncompressed_pages_in_compressor", ctypes.c_uint64),
    ]


_HOST_VM_INFO64 = 4
_HOST_VM_INFO64_COUNT = ctypes.sizeof(_VmStats64) // ctypes.sizeof(ctypes.c_uint32)


def parse_length(word: str) -> int:
    """Turns a length such as '1M', '745K', '0.5M' or '300000' into a token count."""
    match = _LENGTH_RE.fullmatch(word)
    if not match:
        raise ValueError(f"invalid length: {word!r}")
    raw, unit = match.group(1), match.group(2).upper()
    if not unit and "." in raw:
        raise ValueError(f"invalid length: {word!r}")
    scale = 1024 * 1024 if unit == "M" else 1024 if unit == "K" else 1
    tokens = round(float(raw) * scale)
    if tokens <= 0:
        raise ValueError(f"length must be positive: {word!r}")
    return tokens


def parse_lengths(text: str) -> list[int]:
    """Comma-separated lengths, sorted from short to long without duplicates."""
    parts = [part for part in text.split(",") if part.strip()]
    if not parts:
        raise ValueError("at least one length is required")
    return sorted(dict.fromkeys(parse_length(part) for part in parts))


def format_length(tokens: int) -> str:
    if tokens % (1024 * 1024) == 0:
        return f"{tokens // (1024 * 1024)}M"
    if tokens % 1024 == 0:
        return f"{tokens // 1024}K"
    return str(tokens)


def use_long_for(length: int, rows: str | None, *, can_long: bool = True) -> bool:
    """Whether this length uses 8-bit `Long` rows. Default switches above 131,072 when supported."""
    if rows == "long":
        if not can_long:
            raise ValueError("8-bit long rows require a QuickMuse model on the GPU")
        return True
    if rows == "usual":
        return False
    return can_long and length > machines._LONG


# --- Repository text -------------------------------------------------------------------------


def repo_files(root: Path = REPO) -> list[Path]:
    """Source files of this repository in deterministic order."""
    found: list[Path] = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        for name in sorted(names):
            path = Path(folder) / name
            if path.suffix in _SOURCE_EXTS:
                found.append(path)
    return found


def repo_tokens(encode: Callable[[str], list[int]], count: int, root: Path = REPO) -> tuple[list[int], dict[str, Any]]:
    """Encodes repository files until `count` tokens are gathered, as `bench/texts.py` formats them."""
    files = repo_files(root)
    if not files:
        raise RuntimeError(f"no source files found under {root}")
    tokens: list[int] = []
    digest = hashlib.sha256()
    used = 0
    while len(tokens) < count:
        before = len(tokens)
        for path in files:
            rel = path.relative_to(root).as_posix()
            try:
                body = path.read_text("utf-8", "replace")
            except OSError:
                continue
            piece = f"# File: {rel}\n{body}\n\n"
            ids = encode(piece)
            if not ids:
                continue
            need = count - len(tokens)
            digest.update(piece.encode("utf-8"))
            used += 1
            if len(ids) >= need:
                tokens.extend(ids[:need])
                break
            tokens.extend(ids)
        if len(tokens) == before:
            raise RuntimeError("encoder returned no tokens for repository files")
    return tokens, {"files": used, "tokens": len(tokens), "sha256": digest.hexdigest()[:16]}


# --- Memory checks and estimates -------------------------------------------------------------


@lru_cache(maxsize=1)
def _mach() -> tuple[Any, int, int, int] | None:
    """Cached `(libc, host_port, page_size, total_bytes)` so memory checks avoid spawning subprocesses."""
    try:
        lib = ctypes.CDLL(None)
        lib.mach_host_self.restype = ctypes.c_uint32
        lib.host_statistics64.argtypes = [
            ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32),
        ]
        lib.host_statistics64.restype = ctypes.c_int
        lib.sysctlbyname.argtypes = [
            ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t,
        ]
        lib.sysctlbyname.restype = ctypes.c_int
        host = int(lib.mach_host_self())
        page_size = int(os.sysconf("SC_PAGE_SIZE"))
        total = ctypes.c_uint64(0)
        size = ctypes.c_size_t(ctypes.sizeof(total))
        if lib.sysctlbyname(b"hw.memsize", ctypes.byref(total), ctypes.byref(size), None, 0) != 0 or not total.value:
            return None
        return lib, host, page_size, int(total.value)
    except (OSError, AttributeError, ValueError):
        return None


@lru_cache(maxsize=1)
def _metal_limit_bytes() -> int | None:
    if not mx.metal.is_available():
        return None
    return int(mx.device_info()["max_recommended_working_set_size"])


def _available_ram_bytes() -> int:
    """Available RAM in bytes via Mach `host_statistics64`, matching `config.get_memory_telemetry`."""
    mach = _mach()
    if mach is not None:
        lib, host, page_size, total = mach
        stats = _VmStats64()
        count = ctypes.c_uint32(_HOST_VM_INFO64_COUNT)
        if lib.host_statistics64(host, _HOST_VM_INFO64, ctypes.byref(stats), ctypes.byref(count)) == 0:
            app_pages = max(0, stats.internal_page_count - stats.purgeable_count)
            used_bytes = (app_pages + stats.wire_count + stats.compressor_page_count) * page_size
            return max(0, total - used_bytes)
    return int(get_memory_telemetry()["memory_available_gb"] * GIB)


def free_memory_bytes() -> int:
    """Bytes available without pushing other apps out of memory or passing Metal's working set."""
    if fit.is_memory_critical():
        return 0
    ram_free = _available_ram_bytes()
    limit = _metal_limit_bytes()
    if limit is not None:
        return min(ram_free, max(0, limit - mx.get_active_memory()))
    return ram_free


class _MemoryGuard:
    """Stops a run as soon as free memory falls under `floor`."""

    def __init__(self, free_memory: Callable[[], int], floor: int = LOW_FREE, every: float = 0.25) -> None:
        self._free = free_memory
        self._floor = floor
        self._every = every
        self._last = 0.0
        self.tripped = False
        self.reason = ""

    def check(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and self._every > 0 and now - self._last < self._every:
            return
        self._last = now
        free = self._free()
        if free < self._floor:
            self.tripped = True
            self.reason = f"Stopped: free memory fell to {free / mac.GB:.2f} GB (under {self._floor / mac.GB:.1f} GB)"
            raise LowMemory(self.reason)

    def stopped(self) -> bool:
        if self.tripped:
            return True
        now = time.monotonic()
        if self._every > 0 and now - self._last < self._every:
            return False
        self._last = now
        free = self._free()
        if free < self._floor:
            self.tripped = True
            self.reason = f"Stopped: free memory fell to {free / mac.GB:.2f} GB (under {self._floor / mac.GB:.1f} GB)"
        return self.tripped


def _is_full(cache: Any) -> bool:
    return isinstance(cache, KVCache) and not isinstance(cache, Window | RotatingKVCache)


def _caches_for(machine: Machine, use_long: bool) -> Callable[[], list[Any]]:
    if use_long and machine._quick is None:
        raise ValueError("8-bit long rows require a QuickMuse model on the GPU")

    def make() -> list[Any]:
        caches = machine.words.make_cache()
        if not use_long:
            return caches
        assert machine._quick is not None
        return [
            cache if layer.is_sliding else Long()
            for layer, cache in zip(machine._quick.layers, caches, strict=True)
        ]

    return make


def fresh_state(machine: Machine, use_long: bool) -> State:
    return State(_caches_for(machine, use_long))


def _cache_specs(state: State) -> list[_LayerSpec]:
    specs: list[_LayerSpec] = []
    for cache in _leaves(state.caches):
        if not _is_full(cache):
            continue
        if isinstance(cache, Long):
            if cache._open_k is not None and cache._open_v is not None:
                k_arr, v_arr = cache._open_k, cache._open_v
                dtype = cache._dtype or k_arr.dtype
            elif cache._parts:
                k_arr, v_arr = cache._parts[0].k, cache._parts[0].v
                dtype = cache._dtype or cache._parts[0].ks.dtype
            else:
                continue
            scale_dtype = dtype if dtype in (mx.float16, mx.bfloat16) else mx.bfloat16
            specs.append(_LayerSpec(
                k_arr.shape[0], k_arr.shape[1], k_arr.shape[3], v_arr.shape[3],
                dtype.size, dtype.size, scale_dtype.size,
            ))
        elif cache.keys is not None and cache.values is not None:
            dtype = cache.keys.dtype
            scale_dtype = dtype if dtype in (mx.float16, mx.bfloat16) else mx.bfloat16
            specs.append(_LayerSpec(
                cache.keys.shape[0], cache.keys.shape[1], cache.keys.shape[3], cache.values.shape[3],
                cache.keys.dtype.size, cache.values.dtype.size, scale_dtype.size,
            ))
    return specs


def _full_bytes(state: State) -> int:
    return sum(cache.nbytes for cache in _leaves(state.caches) if _is_full(cache))


def estimate_bytes(
    specs: Sequence[_LayerSpec],
    target: int,
    *,
    use_long: bool,
    extra: int = 0,
    piece_size: int = PIECE_TOKENS,
) -> int:
    """Bytes needed for all full-attention layers at `target` tokens plus one working piece."""
    total = 0
    one_piece = 0
    for spec in specs:
        row_bytes = spec.batch * spec.heads * (spec.k_dim * spec.k_bytes + spec.v_dim * spec.v_bytes)
        one_piece = max(one_piece, row_bytes * min(target, piece_size))
        if use_long:
            tokens = target + extra
            part_len, late_len = kv_long.PART, kv_long.LATE
            open_room = part_len + late_len + kv_long._EXTRA
            closed = (tokens - late_len - 1) // part_len if tokens > part_len + late_len else 0
            part_bytes = spec.batch * spec.heads * part_len * (spec.k_dim + spec.v_dim + 2 * spec.scale_bytes)
            total += closed * part_bytes + row_bytes * open_room
        else:
            alloc = -(-(target + extra) // 256) * 256 if extra else target
            total += row_bytes * alloc
    return total + one_piece


def fits_in_memory(
    specs: Sequence[_LayerSpec],
    target: int,
    *,
    use_long: bool,
    free: int,
    current_bytes: int = 0,
    reusing: bool = True,
    extra: int = 0,
    piece_size: int = PIECE_TOKENS,
    margin: int = FREE_MARGIN,
) -> tuple[bool, int]:
    """Whether rows for `target` fit into `free - margin`, and how many additional bytes are needed."""
    target_bytes = estimate_bytes(specs, target, use_long=use_long, extra=extra, piece_size=piece_size)
    delta = max(0, target_bytes - current_bytes) if reusing else target_bytes - current_bytes
    return delta <= free - margin, max(0, delta)


# --- Filling caches in pieces and updating all positions -------------------------------------


def _cache_piece(cache: Any, piece_size: int) -> tuple[mx.array, mx.array]:
    if isinstance(cache, Long):
        if cache._open > 0 and cache._open_k is not None and cache._open_v is not None:
            take = min(cache._open, piece_size)
            piece_k, piece_v = _copy(cache._open_k[..., :take, :]), _copy(cache._open_v[..., :take, :])
        elif cache._parts:
            part = cache._parts[0]
            dtype = cache._dtype or part.ks.dtype
            take = min(part.k.shape[2], piece_size)
            piece_k = kv_long.unpack(part.k[..., :take, :], part.ks[..., :take, :], dtype)
            piece_v = kv_long.unpack(part.v[..., :take, :], part.vs[..., :take, :], dtype)
        else:
            raise ValueError("cannot fill an empty cache")
        mx.eval(piece_k, piece_v)
        return piece_k, piece_v
    if cache.offset <= 0 or cache.keys is None or cache.values is None:
        raise ValueError("cannot fill an empty cache")
    take = min(cache.offset, piece_size)
    piece_k, piece_v = _copy(cache.keys[..., :take, :]), _copy(cache.values[..., :take, :])
    mx.eval(piece_k, piece_v)
    return piece_k, piece_v


def _extract_full(
    caches: list[Any], piece_size: int, guard: Callable[[], None] = lambda: None
) -> list[tuple[mx.array, mx.array] | None]:
    """Takes one piece from each full-attention cache, dropping each old buffer before moving on."""
    pieces: list[tuple[mx.array, mx.array] | None] = []

    def take_one(cache: Any) -> tuple[mx.array, mx.array]:
        guard()
        # Move KVCache buffers directly when they already match a single piece with no excess rows.
        if (
            type(cache) is KVCache
            and cache.keys is not None
            and cache.values is not None
            and 0 < cache.offset <= piece_size
            and cache.keys.shape[2] == cache.offset
        ):
            return cache.keys, cache.values
        return _cache_piece(cache, piece_size)

    def clear_container(container: list[Any], assign: Callable[[int, Any], None]) -> None:
        for index in range(len(container)):
            cache = container[index]
            if isinstance(cache, CacheList):
                inner = list(cache.caches)

                def set_inner(pos: int, value: Any, inner: list[Any] = inner, box: Any = cache) -> None:
                    inner[pos] = value
                    box.caches = tuple(inner)

                clear_container(inner, set_inner)
            elif _is_full(cache):
                pieces.append(take_one(cache))
                assign(index, _SLOT)
                del cache
                mx.clear_cache()

    clear_container(caches, caches.__setitem__)
    gc.collect()
    mx.clear_cache()
    return pieces


def _install_full(
    caches: list[Any],
    pieces: list[tuple[mx.array, mx.array] | None],
    use_long: bool,
    guard: Callable[[], None] = lambda: None,
) -> None:
    """Replaces extracted full-attention slots with fresh `Long` or `KVCache` instances one by one."""
    cursor = 0

    def put_container(container: list[Any], assign: Callable[[int, Any], None]) -> None:
        nonlocal cursor
        for index in range(len(container)):
            cache = container[index]
            if isinstance(cache, CacheList):
                inner = list(cache.caches)

                def set_inner(pos: int, value: Any, inner: list[Any] = inner, box: Any = cache) -> None:
                    inner[pos] = value
                    box.caches = tuple(inner)

                put_container(inner, set_inner)
            elif cache is _SLOT:
                guard()
                pair = pieces[cursor]
                pieces[cursor] = None
                cursor += 1
                assert pair is not None
                piece_k, piece_v = pair
                del pair
                if use_long:
                    fresh: Any = Long()
                    fresh.add(piece_k, piece_v)
                    mx.eval(fresh.arrays())
                    del piece_k, piece_v
                else:
                    fresh = KVCache()
                    fresh.keys, fresh.values, fresh.offset = piece_k, piece_v, piece_k.shape[2]
                assign(index, fresh)
                mx.clear_cache()

    put_container(caches, caches.__setitem__)


def _fill_long(cache: Long, target: int, piece_size: int, guard: Callable[[], None]) -> None:
    if cache.offset >= target:
        return
    if cache.offset <= 0:
        raise ValueError("cannot fill an empty cache")
    piece_k, piece_v = _cache_piece(cache, piece_size)
    step = piece_k.shape[2]
    try:
        while cache.offset < target:
            guard()
            take = min(target - cache.offset, step)
            chunk_k = piece_k if take == step else piece_k[..., :take, :]
            chunk_v = piece_v if take == step else piece_v[..., :take, :]
            cache.add(chunk_k, chunk_v)
            mx.eval(cache.arrays())
            mx.clear_cache()
    finally:
        del piece_k, piece_v
        mx.clear_cache()


def _repeat_buffer(piece: mx.array, target: int, alloc: int, guard: Callable[[], None]) -> mx.array:
    step = piece.shape[2]
    buf = mx.zeros((*piece.shape[:2], alloc, piece.shape[3]), piece.dtype)
    mx.eval(buf)
    for at in range(0, target, step):
        guard()
        end = min(at + step, target)
        chunk = piece if end - at == step else piece[..., : end - at, :]
        buf[..., at:end, :] = chunk
        mx.eval(buf)
    return buf


def _fill_plain(cache: Any, target: int, piece_size: int, extra: int, guard: Callable[[], None]) -> None:
    if cache.offset >= target and (not extra or (cache.keys is not None and cache.keys.shape[2] >= target + extra)):
        return
    if cache.offset <= 0 or cache.keys is None or cache.values is None:
        raise ValueError("cannot fill an empty cache")
    piece_k, piece_v = _cache_piece(cache, min(piece_size, target))
    # Drop old full buffers before allocating larger ones so peak memory never doubles the cache.
    cache.keys = None
    cache.values = None
    cache.offset = 0
    mx.clear_cache()

    alloc = -(-(target + extra) // 256) * 256 if extra else target
    try:
        new_k = _repeat_buffer(piece_k, target, alloc, guard)
        del piece_k
        mx.clear_cache()
        new_v = _repeat_buffer(piece_v, target, alloc, guard)
        del piece_v
        mx.clear_cache()
        cache.keys, cache.values, cache.offset = new_k, new_v, target
    finally:
        mx.clear_cache()


def _fill_window(cache: Any, target: int, guard: Callable[[], None]) -> None:
    if cache.offset <= 0:
        raise ValueError("cannot fill an empty cache")
    want = min(target, cache.max_size)
    if isinstance(cache, Window):
        if cache._idx > want:
            cache._idx = want
            if isinstance(cache, SinkWindow):
                if cache.keys is not None and cache.values is not None:
                    cache.keys[..., want : want + 1, :] = 0
                    cache.values[..., want : want + 1, :] = 0
                    mx.eval(cache.keys, cache.values)
                cache._written = want
        elif cache._idx < want and cache.keys is not None and cache.values is not None:
            piece_k = _copy(cache.keys[..., : cache._idx, :])
            piece_v = _copy(cache.values[..., : cache._idx, :])
            mx.eval(piece_k, piece_v)
            step = piece_k.shape[2]
            while cache._idx < want:
                guard()
                take = min(want - cache._idx, step)
                cache.update_and_fetch(piece_k[..., :take, :], piece_v[..., :take, :])
            mx.eval(cache.keys, cache.values)
        cache.offset = target
        return
    if target < cache.max_size and cache.offset > want:
        k, v = cache.state
        if k is not None and v is not None:
            cache.keys = _copy(k[..., :want, :])
            cache.values = _copy(v[..., :want, :])
            mx.eval(cache.keys, cache.values)
        if hasattr(cache, "_idx"):
            cache._idx = want
    elif cache.offset < want:
        k, v = cache.state
        if k is not None and v is not None:
            piece_k, piece_v = _copy(k), _copy(v)
            mx.eval(piece_k, piece_v)
            step = piece_k.shape[2]
            while cache.offset < want:
                guard()
                take = min(want - cache.offset, step)
                cache.update_and_fetch(piece_k[..., :take, :], piece_v[..., :take, :])
            mx.eval(cache.keys, cache.values)
    cache.offset = target


def fill_state(
    state: State,
    target: int,
    *,
    piece_size: int = PIECE_TOKENS,
    extra: int = 0,
    guard: Callable[[], None] = lambda: None,
) -> None:
    """Extends full-attention caches to `target` in pieces and sets all layer positions to `target`."""
    if target < state.length:
        raise ValueError(f"target {target} is shorter than current length {state.length}")
    for cache in _leaves(state.caches):
        guard()
        if isinstance(cache, Long):
            _fill_long(cache, target, piece_size, guard)
        elif _is_full(cache):
            _fill_plain(cache, target, piece_size, extra, guard)
        elif isinstance(cache, Window | RotatingKVCache):
            _fill_window(cache, target, guard)
        elif hasattr(cache, "offset"):
            cache.offset = target
    state.length = target
    mx.eval(state.arrays())
    mx.clear_cache()


# --- Measuring one length and sweeping lengths -----------------------------------------------


def measure_at(
    machine: Machine,
    state: State,
    read_tokens: Sequence[int],
    question_tokens: Sequence[int],
    *,
    write_tokens: int = WRITE_TOKENS,
    clock: Any,
    guard: _MemoryGuard,
    free_memory: Callable[[], int] = free_memory_bytes,
    swapouts_start: float = 0.0,
) -> dict[str, Any]:
    """Times reading, first word after a question, and single-token writing at the current state."""
    heat_before = mac.heat()

    mx.synchronize()
    clock.begin()
    began = time.perf_counter()
    machine.read(state, read_tokens, lambda _: guard.check())
    mx.synchronize()
    read_s = time.perf_counter() - began
    read_gpu = clock.end()

    guard.check(force=True)
    mx.synchronize()
    clock.begin()
    began = time.perf_counter()
    first = machine.read(state, question_tokens, lambda _: guard.check())
    assert first is not None
    how = How(Guesser(Lookup(), Costs(mixture=getattr(machine, "mixture", False)), on=False), frozenset(), write_tokens + 1, guard.stopped)
    writer = machine.write(state, first, how)
    stream = writer.run()
    next(stream)
    mx.synchronize()
    first_s = time.perf_counter() - began
    first_gpu = clock.end()
    if guard.tripped:
        raise LowMemory(guard.reason)

    guard.check(force=True)
    clock.begin()
    began = time.perf_counter()
    written = 0
    for chunk in stream:
        written += len(chunk)
    mx.synchronize()
    write_s = time.perf_counter() - began
    write_gpu = clock.end()
    if guard.tripped:
        raise LowMemory(guard.reason)

    heat_after = mac.heat()
    return {
        "when": time.strftime("%Y-%m-%d %H:%M"),
        "heat": [heat_before, heat_after],
        "read": {
            "tokens": len(read_tokens),
            "seconds": round(read_s, 4),
            "tok_s": round(len(read_tokens) / read_s, 2) if read_s > 0 else 0.0,
            "gpu": read_gpu,
        },
        "question": {
            "tokens": len(question_tokens),
            "first_seconds": round(first_s, 4),
            "gpu": first_gpu,
        },
        "write": {
            "tokens": written,
            "steps": writer.steps,
            "seconds": round(write_s, 4),
            "tok_s": round(written / write_s, 2) if write_s > 0 else 0.0,
            "gpu": write_gpu,
        },
        "memory": {
            "active_gb": round(mx.get_active_memory() / mac.GB, 3),
            "peak_gb": round(mx.get_peak_memory() / mac.GB, 3),
            "cache_gb": round(state.bytes / mac.GB, 3),
            "own_gb": round(own_memory(os.getpid()) / mac.GB, 3),
            "mac_free_gb": round(free_memory() / mac.GB, 3),
            "free_share": mac.free_share(),
            "swap_gb": mac.swap_gb(),
            "swapped_out_gb": round(mac.swapped_out_gb() - swapouts_start, 3),
        },
    }


def format_line(entry: dict[str, Any]) -> str:
    read, question, write, mem = entry["read"], entry["question"], entry["write"], entry["memory"]
    return (
        f"{entry['label']} ({entry['rows']}): "
        f"read {read['tok_s']:.1f} tok/s ({read['gpu']['mhz']} MHz, {read['gpu']['watts']} W), "
        f"first {question['first_seconds']:.3f}s ({question['gpu']['mhz']} MHz, {question['gpu']['watts']} W), "
        f"write {write['tok_s']:.1f} tok/s ({write['gpu']['mhz']} MHz, {write['gpu']['watts']} W), "
        f"mem {mem['active_gb']:.2f}/{mem['peak_gb']:.2f} GB (free {mem['mac_free_gb']:.2f} GB)"
    )


def run_lengths(
    machine: Machine,
    tokens: Sequence[int],
    lengths: Sequence[int],
    *,
    rows: str | None = None,
    read_tokens: int = READ_TOKENS,
    question_tokens: int = QUESTION_TOKENS,
    write_tokens: int = WRITE_TOKENS,
    piece_size: int = PIECE_TOKENS,
    free_memory: Callable[[], int] = free_memory_bytes,
    margin: int = FREE_MARGIN,
    floor: int = LOW_FREE,
    guard_every: float = 0.25,
    clock: Any = None,
    on_result: Callable[[dict[str, Any]], None] | None = None,
    on_stop: Callable[[str], None] | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Reads an initial seed once, then fills and measures each length from short to long."""
    can_long = machine._quick is not None
    if rows == "long" and not can_long:
        raise ValueError("8-bit long rows require a QuickMuse model on the GPU")
    ordered = sorted(lengths)
    if not ordered:
        return [], None
    seed_len = min(SEED_TOKENS, ordered[0], len(tokens) - read_tokens - question_tokens)
    if seed_len <= 0:
        raise ValueError("not enough tokens for seed, read chunk and question")
    seed = list(tokens[:seed_len])
    more_read = list(tokens[seed_len : seed_len + read_tokens])
    question = list(tokens[seed_len + read_tokens : seed_len + read_tokens + question_tokens])

    guard = _MemoryGuard(free_memory, floor=floor, every=guard_every)
    clock = GPUWatch() if clock is None else clock
    swapouts_start = mac.swapped_out_gb()
    extra = read_tokens + question_tokens + write_tokens

    # Start with plain caches for the short seed so Long open buffers are not allocated before checking fit.
    state: State | None = fresh_state(machine, False)
    state_long = False
    results: list[dict[str, Any]] = []
    stopped: str | None = None
    pieces: list[tuple[mx.array, mx.array] | None] | None = None
    try:
        guard.check(force=True)
        machine.read(state, seed, lambda _: guard.check())
        mx.eval(state.arrays())
        mx.clear_cache()
        specs = _cache_specs(state)

        for target in ordered:
            want_long = use_long_for(target, rows, can_long=can_long)
            label = format_length(target)
            mode = "long" if want_long else "usual"
            reusing = state_long == want_long and state.length <= target
            mx.clear_cache()
            free = free_memory()
            current = _full_bytes(state)
            fits, needed = fits_in_memory(
                specs, target, use_long=want_long, free=free, current_bytes=current,
                reusing=reusing, extra=extra, piece_size=piece_size, margin=margin,
            )
            if not fits:
                stopped = (
                    f"Stopped before {label} ({mode}): needs {needed / mac.GB:.2f} GB more, "
                    f"{free / mac.GB:.2f} GB free (keeps {margin / mac.GB:.1f} GB)"
                )
                if on_stop:
                    on_stop(stopped)
                break
            mx.reset_peak_memory()
            if not reusing:
                pieces = _extract_full(state.caches, min(piece_size, target), guard=guard.check)
                installed = pieces[0][0].shape[2] if pieces and pieces[0] is not None else min(state.length, target)
                _install_full(state.caches, pieces, want_long, guard=guard.check)
                pieces = None
                state._fresh = _caches_for(machine, want_long)
                state_long = want_long
                state.length = installed
            fill_state(state, target, piece_size=piece_size, extra=extra, guard=guard.check)
            measured = measure_at(
                machine, state, more_read, question, write_tokens=write_tokens, clock=clock,
                guard=guard, free_memory=free_memory, swapouts_start=swapouts_start,
            )
            entry = {"label": label, "tokens": target, "rows": mode} | measured
            results.append(entry)
            if on_result:
                on_result(entry)
    finally:
        pieces = None
        state = None
        gc.collect()
        mx.clear_cache()
    return results, stopped


# --- 8-bit quality check ---------------------------------------------------------------------


def _score_pass(
    machine: Machine,
    tokens: Sequence[int],
    compare: int,
    use_long: bool,
    *,
    step_size: int = CHECK_STEP,
    guard: Callable[[], None] = lambda: None,
) -> tuple[mx.array, mx.array, int]:
    """Reads `tokens` and returns `(top_token, target_logp, closed_parts)` for the last `compare` places."""
    if compare <= 0 or len(tokens) < compare + 1:
        raise ValueError(f"need at least {compare + 1} tokens to compare {compare} places")
    start = len(tokens) - compare - 1
    state = fresh_state(machine, use_long)
    try:
        if start > 0:
            machine.read(state, tokens[:start], lambda _: guard())
        tops: list[mx.array] = []
        logps: list[mx.array] = []
        for offset in range(0, compare, step_size):
            guard()
            end = min(offset + step_size, compare)
            chunk = mx.array(tokens[start + offset : start + end], dtype=mx.int32)
            targets = mx.array(tokens[start + offset + 1 : start + end + 1], dtype=mx.int32)
            logits = machine.step(state, chunk)
            logits32 = logits.astype(mx.float32)
            top = mx.argmax(logits32, axis=-1)
            chosen = mx.take_along_axis(logits32, targets[:, None], axis=-1)[:, 0]
            logp = chosen - mx.logsumexp(logits32, axis=-1)
            mx.eval(top, logp, state.arrays())
            tops.append(top)
            logps.append(logp)
            del logits, logits32
            mx.clear_cache()
        closed = sum(len(cache._parts) for cache in _leaves(state.caches) if isinstance(cache, Long))
        return mx.concatenate(tops), mx.concatenate(logps), closed
    finally:
        del state
        gc.collect()
        mx.clear_cache()


def check_quality(
    machine: Machine,
    tokens: Sequence[int],
    *,
    compare: int = CHECK_COMPARE,
    part: int = CHECK_PART,
    late: int = CHECK_LATE,
    rows: tuple[str, str] = ("usual", "long"),
    step_size: int = CHECK_STEP,
    guard: Callable[[], None] = lambda: None,
) -> dict[str, Any]:
    """Reads `tokens` twice and compares the last `compare` places."""
    if "long" in rows and machine._quick is None:
        raise ValueError("8-bit long rows require a QuickMuse model on the GPU")
    old_part, old_late = kv_long.PART, kv_long.LATE
    old_pair = machine._quick.pair if machine._quick is not None else None
    kv_long.PART, kv_long.LATE = part, late
    # Keep both passes on identical GPU MLP arithmetic so ANE split drift never enters the comparison.
    if machine._quick is not None:
        machine._quick.pair = None
    try:
        top_a, logp_a, parts_a = _score_pass(machine, tokens, compare, rows[0] == "long", step_size=step_size, guard=guard)
        top_b, logp_b, parts_b = _score_pass(machine, tokens, compare, rows[1] == "long", step_size=step_size, guard=guard)
    finally:
        kv_long.PART, kv_long.LATE = old_part, old_late
        if machine._quick is not None:
            machine._quick.pair = old_pair
    same = float(mx.mean(top_a == top_b).item())
    diffs = mx.abs(logp_a - logp_b)
    return {
        "tokens": len(tokens),
        "compare": compare,
        "part": part,
        "late": late,
        "rows": list(rows),
        "closed_parts": max(parts_a, parts_b),
        "same_top1": same,
        "mean_logp_diff": float(mx.mean(diffs).item()),
        "max_logp_diff": float(mx.max(diffs).item()),
    }


def format_check(result: dict[str, Any]) -> str:
    return (
        f"check ({result['tokens']} tokens, last {result['compare']} places, PART={result['part']}): "
        f"same top word {result['same_top1'] * 100:.2f}%, "
        f"mean log-prob diff {result['mean_logp_diff']:.5f}, "
        f"max log-prob diff {result['max_logp_diff']:.5f}"
    )


# --- CLI -------------------------------------------------------------------------------------


def _write_json(path: Path | None, payload: dict[str, Any]) -> None:
    if path is not None:
        path.write_text(json.dumps(payload, indent=1), "utf-8")


def _model_info(folder: Path) -> dict[str, Any]:
    config = json.loads((folder / "config.json").read_text("utf-8"))
    family = str(config.get("model_type") or (config.get("text_config") or {}).get("model_type") or "")
    bits = (config.get("quantization") or {}).get("bits")
    return {"name": folder.name, "family": family, "bits": bits}


def main(argv: Sequence[str] | None = None) -> int:
    ask = argparse.ArgumentParser(description="Measures reading, writing and memory at long conversation lengths.")
    ask.add_argument("model", type=Path, help="folder of an MLX model")
    ask.add_argument("--lengths", default=DEFAULT_LENGTHS, help="comma-separated lengths such as 32K,128K,1M")
    ask.add_argument("--rows", choices=("long", "usual"), default=None, help="row cache kind; default switches above 131,072")
    ask.add_argument("--out", type=Path, default=None, help="JSON file to write results to")
    ask.add_argument("--check", action="store_true", help="compare usual and packed 8-bit rows on about 40,000 tokens")
    choice = ask.parse_args(argv)

    lengths = [] if choice.check else parse_lengths(choice.lengths)
    os.environ.setdefault("MLX_METAL_RESIDENCY_REFRESH_INTERVAL_MS", "500")
    if mx.metal.is_available():
        mx.set_wired_limit(int(mx.device_info()["max_recommended_working_set_size"]))

    def _stop_signal(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    old_sigterm = signal.getsignal(signal.SIGTERM)
    watch: mac.MemoryWatch | None = None
    before = 0
    report: dict[str, Any] = {
        "mac": mac.about(),
        "rows": choice.rows or "auto",
        "memory": {},
    }
    exit_code = 0
    try:
        signal.signal(signal.SIGTERM, _stop_signal)
        watch = mac.MemoryWatch(lambda: [os.getpid()])
        before = watch.base()
        began = time.perf_counter()
        tokenizer = Tokenizer(choice.model)
        machine = Machine(choice.model, lambda _: None)
        loaded_s = time.perf_counter() - began
        loaded_gb = round((watch.base() - before) / mac.GB, 2)
        print(f"{choice.model.name}: loaded in {loaded_s:.1f} s ({loaded_gb:.2f} GB)", flush=True)

        report |= {
            "model": _model_info(choice.model),
            "loaded_s": round(loaded_s, 2),
            "memory": {"loaded_gb": loaded_gb},
        }
        if (choice.check or choice.rows == "long") and machine._quick is None:
            raise ValueError("8-bit long rows require a QuickMuse model on the GPU")
        if choice.check:
            tokens, text_info = repo_tokens(tokenizer.encode, CHECK_TOKENS)
            report["text"] = text_info
            guard = _MemoryGuard(free_memory_bytes)
            result = check_quality(machine, tokens, guard=guard.check)
            report["check"] = result
            print(format_check(result), flush=True)
            _write_json(choice.out, report)
        else:
            want = min(SEED_TOKENS, lengths[0]) + READ_TOKENS + QUESTION_TOKENS
            tokens, text_info = repo_tokens(tokenizer.encode, want)
            report["text"] = text_info
            report["lengths"] = []

            def on_result(entry: dict[str, Any]) -> None:
                report["lengths"].append(entry)
                print(format_line(entry), flush=True)
                _write_json(choice.out, report)

            def on_stop(reason: str) -> None:
                report["stopped"] = reason
                print(reason, flush=True)
                _write_json(choice.out, report)

            run_lengths(
                machine, tokens, lengths, rows=choice.rows,
                on_result=on_result, on_stop=on_stop,
            )
    except ValueError as why:
        report["stopped"] = str(why)
        print(why, file=sys.stderr, flush=True)
        exit_code = 2
    except LowMemory as why:
        report["stopped"] = str(why)
        print(why, flush=True)
        exit_code = 75
    except KeyboardInterrupt:
        report["stopped"] = "Interrupted"
        exit_code = 75
    finally:
        signal.signal(signal.SIGTERM, old_sigterm)
        if watch is not None:
            seen = watch.finish()
            report["memory"] |= {
                "most_gb": round(max(0.0, seen["most_gb"] - before / mac.GB), 2),
                "swapped_out_gb": seen["swapped_out_gb"],
            }
        mx.clear_cache()
        _write_json(choice.out, report)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
