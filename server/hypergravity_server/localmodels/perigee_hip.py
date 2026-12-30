"""Runs Muse-Glimmer 1.5 GGUF models natively on AMD RDNA3 GPUs via Perigee-HIP (`perigee.exe --stdio`).

Mirrors `MlxEngine`'s clean JSON-lines `--stdio` process architecture while enforcing strict
Windows security and protocol bounds:
- Explicit CLI arguments (`--stdio --model <path> --ctx <n>` + `--draft <path>` or `--no-draft`),
  model-bounded contexts (up to 1048576 with a declared limit), and validated regular GGUF files (rejecting
  reparse points, symlinks, alternate data streams, path escapes, and non-GGUF headers).
- Minimal child-only environment (`SystemRoot`, `WINDIR`, scoped ROCm `PATH`, private `TEMP`/`TMP`)
  with zero parent `os.environ` mutation and zero inherited secrets.
- Dedicated Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) attached before execution via
  `CREATE_SUSPENDED` -> `AssignProcessToJobObject` -> `ResumeThread`, with clean shutdown
  (`{"cmd":"quit"}` -> close stdin -> drain -> wait -> `TerminateJobObject` + scratch cleanup).
- Bounded JSON-lines protocol reader (`MAX_EVENT_BYTES = 1 MiB`, strict UTF-8, `NaN`/`Infinity`
  rejection, schema/type/ID checks, bounded queues, serialized generation + cancellation lock,
  startup/silence/stop-ack deadlines).
- Disk `--cache-dir` KV persistence disabled by default unless explicitly opted in, using opaque
  hashed slot identifiers when enabled.
"""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import itertools
import json
import math
import os
import re
import secrets
import stat
import sys
import time
from collections.abc import AsyncGenerator, AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..config import GIB
from ..lmstudio import StreamEvent, assemble_tool_calls
from . import fit, words
from .find import Found
from .finish import finish
from .process import (
    Child,
    ConversationTooLong,
    Engine,
    EngineError,
    EngineStopped,
    Helper,
    InvalidCall,
    ProgressCallback,
    copy_file,
    reading,
    tokens_about,
)

# Policy & protocol bounds (Astra Section 3.4)
MIN_CONTEXT = 1024
MAX_CONTEXT = 131072  # fallback when model metadata has no declared context
MAX_MODEL_CONTEXT = 1_048_576
_KV_ROWS = {"FP16": 256, "Q8_0": 144, "Q6": 104, "Q4": 72}
KV_Q8_AFTER = 32768
MAX_INPUT_BYTES = 8 * 1024 * 1024
MAX_EVENT_BYTES = 1024 * 1024
MAX_TOOL_ARGS_BYTES = 256 * 1024
MAX_PENDING_EVENTS = 256
MAX_STDERR_BYTES = 64 * 1024
STARTUP_TIMEOUT = 120.0
SILENCE = 60.0
STOP_ACK_TIMEOUT = 5.0
SHUTDOWN_PATIENCE = 4.0

# Default Pinned Host-RAM KV snapshot pool budget matching `kv_pool.hpp` (8 GiB).
DEFAULT_KV_POOL_BYTES = 8 * GIB

DEFAULT_RUNTIME_DIR = Path(r"C:\Developer\hypergravity-runtime")
CANONICAL_BLOOD_PERIGEE = Path(r"C:\Developer\hypergravity-blood\perigee\bin\perigee.exe")
_REPO_ROOT = Path(__file__).resolve().parents[3]

_TERMINAL_EVENTS = frozenset({"done", "saved", "restored", "forgotten", "project_indexed", "error"})
_STARTUP_EVENTS = frozenset({"loading", "ready", "error"})
_RUNTIME_EVENTS = frozenset({
    "reading", "thought", "text", "call", "done",
    "saved", "restored", "forgotten", "project_indexed", "error",
})
_VALID_EFFORTS = frozenset({"low", "medium", "high", "xhigh"})
_GOODBYE = '{"cmd":"quit"}\n'
_RESERVED_DOS_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})
_CONTROL_RE = re.compile(r"[\x00-\x1f]")

Event = dict[str, Any]


class EngineProtocolError(EngineError):
    """The engine emitted a malformed, oversized, or protocol-violating frame."""


def reject_constant(value: str) -> Any:
    """`json.loads(..., parse_constant=reject_constant)` hook rejecting NaN and Infinity."""
    raise EngineProtocolError(f"Invalid numeric constant from engine: {value!r}")


def _is_windows_reparse_point(path: Path) -> bool:
    if sys.platform != "win32":
        return False
    try:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        return False
    if attrs == 0xFFFFFFFF:
        return False
    return bool(attrs & 0x0400)  # FILE_ATTRIBUTE_REPARSE_POINT


def _check_safe_path_syntax(raw: str) -> Path:
    if not raw or _CONTROL_RE.search(raw):
        raise ValueError("Path contains empty or control characters")
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise ValueError("UNC and device namespace paths are not permitted")
    # Reject Windows Alternate Data Streams (`:` anywhere after drive prefix like `C:\...`)
    rest = raw[2:] if (len(raw) >= 2 and raw[0].isalpha() and raw[1] == ":") else raw
    if ":" in rest:
        raise ValueError("Alternate data streams are not permitted")
    parts = re.split(r"[\\/]+", raw)
    for part in parts:
        if part == "..":
            raise ValueError("Path traversal segments ('..') are not permitted")
        if part and part[-1] in (" ", ".") and part not in (".",):
            raise ValueError("Trailing spaces or dots in path segment are not permitted")
        stem = part.split(".", 1)[0].upper()
        if stem in _RESERVED_DOS_NAMES:
            raise ValueError(f"Reserved DOS device name in path: {part!r}")
    return Path(raw)


def validate_context_length(context_length: int, *, model_context: int = 0) -> int:
    """Keep the conservative fallback when the GGUF does not declare its limit."""
    if isinstance(context_length, bool) or not isinstance(context_length, int):
        raise ValueError("Context length must be an integer")
    maximum = min(model_context or MAX_CONTEXT, MAX_MODEL_CONTEXT)
    if not (MIN_CONTEXT <= context_length <= maximum):
        raise ValueError(f"Unsupported context length {context_length}. Expected {MIN_CONTEXT} to {maximum}")
    return context_length


def _default_kv(length: int) -> str:
    if length > 524288:
        return "Q4"
    if length > 262144:
        return "Q6"
    return "Q8_0" if length > KV_Q8_AFTER else "FP16"


# One live local-attention ring (including the uncommitted tail), plus
# one lazy rollback copy without that tail. Other checkpoints are host RAM.
_RING_ROWS = 2048 + 512
_DEVICE_ROWS = _RING_ROWS * 2 + 512
_LOCAL_BYTES = 39 * 2 * 2 * 256
_DRAFT_BYTES = 5 * 8 * 2 * 256


def planning_model(found: Found, wished: int, *, host_embeddings: bool = False) -> Found:
    """Return the GPU allocation profile for a requested capacity.

    Account for the fixed rings once in the device allocation. Leaving them
    under windows would charge a second set of generic conversation copies.
    The generic workspace and helper margins still apply. Never alter the
    original library entry.
    """
    length = min(wished, context_limit(found))
    if not length:
        return found
    mapped = 202048 * (6656 // 256) * 144 if host_embeddings or length > 524288 else 0
    shape = found.shape | {
        "per_token": 13 * 2 * 2 * _KV_ROWS[_default_kv(length)],
        "pairs": False,
        "windows": {},
    }
    size = max(0, found.size - mapped) + _LOCAL_BYTES * _DEVICE_ROWS
    return replace(found, size=size, shape=shape, context=context_limit(found))


def planning_helper(found: Found | None, length: int, *, host_embeddings: bool = False) -> Found | None:
    if found is None or not length or found.family != "dflash":
        return found
    # The sparse BF16 selector tables follow the target input table.
    mapped = 2 * 202048 * 256 * 2 if host_embeddings or length > 524288 else 0
    size = max(0, found.size - mapped) + _DRAFT_BYTES * _DEVICE_ROWS
    return replace(found, size=size, shape=found.shape | {"windows": {}})


def with_helper_at(
    found: Found, helper: Found | None, length: int, *, host_embeddings: bool = False,
) -> Found:
    target = planning_model(found, length, host_embeddings=host_embeddings)
    if helper is None:
        return target
    return fit.together(target, planning_helper(helper, length, host_embeddings=host_embeddings))


def use_host_fallback(found: Found, helper: Found | None, length: int, room: fit.Room) -> bool:
    """Keep DFlash available on a busy desktop without changing the requested context.

    Only short and normal contexts are eligible. The long-context tiers
    have their own placement rules. Require enough RAM for the pinned
    tables (919 MiB), conversation state and other applications.
    """
    if not (helper and helper.family == "dflash" and found.family == "muse-glimmer"
            and 0 < length <= min(MAX_CONTEXT, context_limit(found))):
        return False
    if fit.fits(with_helper_at(found, helper, length), length, room) == "yes":
        return False
    compact = with_helper_at(found, helper, length, host_embeddings=True)
    if fit.fits(compact, length, room) != "yes":
        return False
    total, available, load_pct = fit.windows_memory_status()
    return total > 0 and available >= 4 * GIB and load_pct < 90


def context_limit(found: Found) -> int:
    return min(found.context or MAX_CONTEXT, MAX_MODEL_CONTEXT)


def automatic_length(found: Found, helper: Found | None, room: fit.Room, *, preferred: int = 0) -> int:
    """Evaluate each normal step with the cache layout it will actually use."""
    limit = context_limit(found)
    if preferred:
        # A change in cache precision can make a *larger* size cheaper.
        # Keep a fixed request as an upper bound even on fallback.
        limit = min(preferred, limit)
        if fit.fits(with_helper_at(found, helper, limit), limit, room) != "no":
            return limit
    steps = fit.automatic_steps(limit)
    for t in steps:
        if t >= min(limit, fit.USEFUL) and fit.fits(with_helper_at(found, helper, t), t, room) == "yes":
            return t
    if helper:
        # Preserve the usual device-resident choices first. If the helper
        # would be dropped, retry at the minimum useful chat capacity.
        minimum = min(limit, fit.USEFUL)
        return minimum if use_host_fallback(found, helper, minimum, room) else 0
    # Below the usual working length all capacities use FP16. Retain
    # the application's normal behavior under temporary memory pressure.
    return fit.longest(replace(planning_model(found, fit.LEAST), context=min(limit, fit.USEFUL)), room)


def possible_context(
    found: Found, helper: Found | None, room: fit.Room, *, ceiling: int = MAX_MODEL_CONTEXT,
    host_embeddings: bool = False,
) -> int:
    """Search each precision tier separately. Memory can drop at a switch."""
    limit = min(context_limit(found), ceiling)
    for lower, upper in ((524288, MAX_MODEL_CONTEXT), (262144, 524288),
                         (MAX_CONTEXT, 262144), (KV_Q8_AFTER, MAX_CONTEXT), (0, KV_Q8_AFTER)):
        top = min(limit, upper)
        if top <= lower:
            continue
        mapped = host_embeddings and top <= MAX_CONTEXT
        planned = replace(with_helper_at(found, helper, top, host_embeddings=mapped), context=top)
        possible = fit.most_possible(planned, room)
        if possible > lower:
            return possible
    return 0


def validate_model_path(
    path: Path | str,
    *,
    allowed_roots: Sequence[Path] | None = None,
) -> Path:
    """Validate that `path` is a safe regular GGUF file with no reparse point, ADS, or escape."""
    p = _check_safe_path_syntax(os.fspath(path))
    if not p.is_absolute():
        raise ValueError("Model path must be absolute")
    # Reject symlinks / Windows reparse points on the target file and any traversed ancestor.
    cur = p
    while True:
        if cur.is_symlink() or _is_windows_reparse_point(cur):
            raise ValueError(f"Symlinks and reparse points are not permitted: {cur}")
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    try:
        st = os.lstat(p)
    except OSError as exc:
        raise ValueError(f"Model file is not readable: {p}") from exc
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Model path is not a regular file: {p}")
    if st.st_size < 4:
        raise ValueError(f"Model file is empty or truncated: {p}")
    try:
        with p.open("rb") as fh:
            magic = fh.read(4)
    except OSError as exc:
        raise ValueError(f"Model file could not be opened: {p}") from exc
    if magic != b"GGUF":
        raise ValueError(f"Model file lacks GGUF magic header: {p}")
    resolved = p.resolve()
    if allowed_roots is not None:
        roots = [r.resolve() for r in allowed_roots]
        if not any(resolved.is_relative_to(r) for r in roots):
            raise ValueError(f"Model path escapes approved model roots: {resolved}")
    return resolved


def validate_cache_dir(path: Path | str) -> Path:
    """Validate an explicitly opted-in disk KV cache directory."""
    p = _check_safe_path_syntax(os.fspath(path))
    if not p.is_absolute():
        raise ValueError("Cache directory must be an absolute path")
    if p.exists():
        if p.is_symlink() or _is_windows_reparse_point(p):
            raise ValueError(f"Cache directory may not be a symlink or reparse point: {p}")
        if not p.is_dir():
            raise ValueError(f"Cache path is not a directory: {p}")
    return p


def opaque_slot_id(slot: str) -> str:
    """Convert any caller slot or conversation identifier into an opaque hex token for KV storage."""
    digest = hashlib.sha256(slot.encode("utf-8")).hexdigest()[:24]
    return f"slot_{digest}"


def supports_model(found: Found) -> bool:
    """Whether Perigee-HIP natively supports this discovered model (Muse-Glimmer 1.5 GGUF)."""
    if found.form != "gguf":
        return False
    family = found.family.lower()
    if family not in ("muse-glimmer", "muse_glimmer"):
        return False
    # The native loader expects the 30B Q4_K layout. Let another installed
    # engine handle known incompatible quantizations and model sizes.
    if found.quant and found.quant.upper().replace("-", "_") != "Q4_K":
        return False
    if found.params and found.params.upper().replace(" ", "") not in {"30B", "30.0B"}:
        return False
    haystack = f"{found.name} {Path(found.path).name} {found.made_from}".lower()
    if "muse" in haystack and "1.5" not in haystack and any(v in haystack for v in ("1.0", "2.0", "2.5", "3.0")):
        return False
    return True


def discover_perigee_exe(
    *,
    explicit: str | Path | None = None,
    repo_root: Path = _REPO_ROOT,
    blood_perigee: Path = CANONICAL_BLOOD_PERIGEE,
    runtime_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path | None:
    """Use an explicit selection first, then a packaged engine, then local builds.

    Only the installed helper owns a sibling engines directory. Never search
    the working directory or a generic Python installation for executables.
    """
    source_env = os.environ if env is None else env
    rt_root = runtime_root or Path(source_env.get("HYPERGRAVITY_RUNTIME") or DEFAULT_RUNTIME_DIR)
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_override = source_env.get("HYPERGRAVITY_PERIGEE", "").strip()
    if env_override:
        candidates.append(Path(env_override))
    helper = Path(sys.executable)
    if helper.name.casefold() == "hypergravity-helper.exe" and helper.is_absolute():
        candidates.append(helper.parent / "engines" / "perigee.exe")
    candidates.extend([
        repo_root / "engines" / "perigee-hip" / "bin" / "perigee.exe",
        blood_perigee,
        rt_root / "perigee" / "perigee.exe",
    ])
    for candidate in candidates:
        try:
            if candidate.is_file() and not candidate.is_symlink() and candidate.stat().st_size > 0:
                return candidate
        except OSError:
            continue
    return None


def local_perigee() -> Path | None:
    """Offer the bundled gfx1100 build only on a matching PC with its runtime.

    The same installer must keep working without an AMD GPU. Do not launch an
    executable to detect support or load a driver into the Python process.
    Explicit engine paths and developer builds may target other architectures.
    """
    program = discover_perigee_exe()
    helper = Path(sys.executable)
    if (
        program is None
        or helper.name.casefold() != "hypergravity-helper.exe"
        or program != helper.parent / "engines" / "perigee.exe"
        or program == Path(os.environ.get("HYPERGRAVITY_PERIGEE", "").strip())
    ):
        return program
    from .mac import _dxgi_gpu_memory

    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    roots = [system, program.parent, *(Path(folder) for folder in rocm_dll_dirs())]
    if not any(p.is_absolute() and (p / "amdhip64_7.dll").is_file() for p in roots):
        return None
    total, _ = _dxgi_gpu_memory(perigee=True)
    return program if total > 0 else None


def rocm_dll_dirs(
    *,
    runtime_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> list[str]:
    """Return ROCm DLL directories (`rocm_core`, `rocm_lib`, `ROCM_PATH`) for the child PATH only."""
    source_env = os.environ if env is None else env
    rt_root = runtime_root or Path(source_env.get("HYPERGRAVITY_RUNTIME") or DEFAULT_RUNTIME_DIR)
    raw_dirs: list[str] = []

    exec_json = rt_root / "executables.json"
    if exec_json.is_file():
        try:
            data = json.loads(exec_json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if isinstance(data, dict):
            for key in ("rocm_core", "rocm_lib"):
                val = str(data.get(key) or "").strip()
                if val:
                    raw_dirs.append(val)

    rocm_path = source_env.get("ROCM_PATH", "").strip()
    if rocm_path:
        rp = Path(rocm_path)
        for sub in (rp / "bin", rp / "lib", rp):
            if sub.is_dir():
                raw_dirs.append(str(sub))

    bundled_rocm = rt_root / "rocm-10.0"
    if bundled_rocm.is_dir():
        raw_dirs.append(str(bundled_rocm))

    seen: set[str] = set()
    result: list[str] = []
    for entry in raw_dirs:
        norm = os.path.normcase(os.path.normpath(entry))
        if norm not in seen and os.path.isdir(entry):
            seen.add(norm)
            result.append(entry)
    return result


def child_env(
    program: Path,
    *,
    runtime_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build the minimal child-only environment dict with ROCm DLL paths prepended to `PATH`.

    Never mutates `os.environ` in the parent process and never copies parent credentials.
    """
    dirs = rocm_dll_dirs(runtime_root=runtime_root, env=env)
    prog_dir = str(program.parent)
    if prog_dir and os.path.isdir(prog_dir):
        norm_prog = os.path.normcase(os.path.normpath(prog_dir))
        if all(os.path.normcase(os.path.normpath(d)) != norm_prog for d in dirs):
            dirs.append(prog_dir)
    if not dirs:
        return {}
    return {"PATH": os.pathsep.join(dirs)}


def _normalize_effort(effort: str) -> str:
    low = effort.strip().lower()
    if low in _VALID_EFFORTS:
        return low
    if low == "none":
        return "low"
    return "medium"


def _is_finite_number(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(val)


def _is_nonneg_int(val: Any, *, maximum: int = 10_000_000) -> bool:
    return not isinstance(val, bool) and isinstance(val, int) and 0 <= val <= maximum


def parse_event_bytes(raw: bytes, *, max_bytes: int = MAX_EVENT_BYTES) -> Event:
    """Strictly decode and validate a single bounded JSON-lines event frame."""
    if len(raw) > max_bytes:
        raise EngineProtocolError(f"Engine frame exceeded limit ({len(raw)} > {max_bytes} bytes)")
    try:
        text = raw.decode("utf-8", errors="strict").strip()
    except UnicodeDecodeError as exc:
        raise EngineProtocolError("Invalid UTF-8 in engine event") from exc
    if not text:
        raise EngineProtocolError("Empty engine event frame")
    try:
        event = json.loads(text, parse_constant=reject_constant)
    except EngineProtocolError:
        raise
    except (ValueError, RecursionError) as exc:
        raise EngineProtocolError("Malformed JSON from engine") from exc
    if not isinstance(event, dict):
        raise EngineProtocolError("Expected JSON object event from engine")
    return event


def _validate_event_schema(event: Event, *, ready_seen: bool) -> None:
    kind = event.get("event")
    if not isinstance(kind, str):
        raise EngineProtocolError("Missing or non-string 'event' field")
    allowed = _RUNTIME_EVENTS if ready_seen else _STARTUP_EVENTS
    if kind not in allowed:
        raise EngineProtocolError(f"Unexpected event {kind!r} (ready={ready_seen})")

    if kind == "loading":
        share = event.get("progress", event.get("share", 0.0))
        if not _is_finite_number(share) or not (-0.01 <= float(share) <= 1.01):
            raise EngineProtocolError(f"Invalid loading progress: {share!r}")
    elif kind == "ready":
        for key in ("context", "vram_mib"):
            if key in event and not _is_nonneg_int(event[key], maximum=16 * 1024 * 1024):
                raise EngineProtocolError(f"Invalid ready.{key}: {event[key]!r}")
        capacity = min(MAX_MODEL_CONTEXT, event.get("context", MAX_MODEL_CONTEXT))
        if "warmed_tokens" in event and not _is_nonneg_int(event["warmed_tokens"], maximum=capacity):
            raise EngineProtocolError("Invalid ready.warmed_tokens")
        if "prefill_chunk" in event and (
            type(event["prefill_chunk"]) is not int or event["prefill_chunk"] not in (512, 1024, 2048)
            or event["prefill_chunk"] > capacity
        ):
            raise EngineProtocolError("Invalid ready.prefill_chunk")
        for key in ("dflash", "host_embeddings", "kv_q8", "session_cache", "gumbel_default"):
            if key in event and not isinstance(event[key], bool):
                raise EngineProtocolError(f"Invalid ready.{key}")
        if "kv_format" in event and (
            not isinstance(event["kv_format"], str) or event["kv_format"] not in _KV_ROWS
        ):
            raise EngineProtocolError("Invalid ready.kv_format")
    elif kind == "reading":
        for key in ("kept", "done", "total"):
            if key in event and not _is_nonneg_int(event[key], maximum=MAX_MODEL_CONTEXT):
                raise EngineProtocolError(f"Invalid reading.{key}: {event[key]!r}")
        if "seconds" in event and (not _is_finite_number(event["seconds"]) or float(event["seconds"]) < 0):
            raise EngineProtocolError(f"Invalid reading.seconds: {event['seconds']!r}")
    elif kind in ("thought", "text"):
        payload = event.get("delta") if "delta" in event else event.get("text", "")
        if not isinstance(payload, str):
            raise EngineProtocolError(f"Expected string delta in {kind!r} event")
    elif kind == "call":
        name = event.get("name")
        if not isinstance(name, str) or not name.strip():
            raise EngineProtocolError("Invalid tool call name")
        args_val = event.get("arguments", "{}")
        if isinstance(args_val, dict):
            raw_args = json.dumps(args_val)
        elif isinstance(args_val, str):
            raw_args = args_val
        else:
            raise EngineProtocolError("Invalid tool call arguments type")
        if len(raw_args.encode("utf-8")) > MAX_TOOL_ARGS_BYTES:
            raise EngineProtocolError("Tool call arguments exceeded 256 KiB limit")
    elif kind == "done":
        if "why" in event and not isinstance(event["why"], str):
            raise EngineProtocolError("Invalid done.why field")
        for key in ("kept", "read", "written", "accepted", "proposed", "lookup_accepted"):
            maximum = MAX_MODEL_CONTEXT * (31 if key == "proposed" else 1)
            if key in event and not _is_nonneg_int(event[key], maximum=maximum):
                raise EngineProtocolError(f"Invalid done.{key}: {event[key]!r}")
        if "rewind_bytes" in event and not _is_nonneg_int(event["rewind_bytes"], maximum=16 * 148 * 1024**2):
            raise EngineProtocolError("Invalid done.rewind_bytes")
        if "pool_bytes" in event and not _is_nonneg_int(event["pool_bytes"], maximum=DEFAULT_KV_POOL_BYTES):
            raise EngineProtocolError("Invalid done.pool_bytes")
        for key in ("current", "stash_failed"):
            if key in event and not isinstance(event[key], bool):
                raise EngineProtocolError(f"Invalid done.{key}")
        if "resident" in event:
            slots = event["resident"]
            if (not isinstance(slots, list) or len(slots) > 512 or
                    any(not isinstance(s, str) or len(s) > 64 for s in slots)):
                raise EngineProtocolError("Invalid done.resident")
        for key in ("read_seconds", "write_seconds", "tok_s", "ttft_ms", "format_ms", "restore_ms", "stash_ms"):
            if key in event and (not _is_finite_number(event[key]) or float(event[key]) < 0):
                raise EngineProtocolError(f"Invalid done.{key}: {event[key]!r}")
    elif kind in ("saved", "restored"):
        if "tokens" in event and not _is_nonneg_int(event["tokens"], maximum=MAX_MODEL_CONTEXT):
            raise EngineProtocolError(f"Invalid {kind}.tokens: {event['tokens']!r}")
        if "ms" in event and (not _is_finite_number(event["ms"]) or float(event["ms"]) < 0):
            raise EngineProtocolError(f"Invalid {kind}.ms: {event['ms']!r}")
    elif kind == "error":
        if "message" in event and not isinstance(event["message"], str):
            raise EngineProtocolError("Invalid error.message field")


async def read_event(
    reader: asyncio.StreamReader,
    *,
    max_bytes: int = MAX_EVENT_BYTES,
) -> Event | None:
    """Read and validate one bounded JSON-lines event from `reader`, or return `None` on clean EOF."""
    try:
        raw = await reader.readuntil(b"\n")
    except asyncio.IncompleteReadError as exc:
        if not exc.partial:
            return None
        return parse_event_bytes(exc.partial, max_bytes=max_bytes)
    except asyncio.LimitOverrunError as exc:
        raise EngineProtocolError(
            f"Engine frame exceeded {max_bytes}-byte stream buffer limit"
        ) from exc
    return parse_event_bytes(raw, max_bytes=max_bytes)


class PerigeeHipEngine(Engine):
    """Native Perigee-HIP engine speaking the bounded `--stdio` JSON-lines protocol."""

    kind = "perigee_hip"
    version = "3"  # PKV3 includes cache row width and sliding-window history

    def __init__(
        self,
        program: Path,
        found: Found,
        context_length: int,
        *,
        base: Path,
        spare: int = 0,
        helper: Helper | None = None,
        cache_dir: Path | None = None,
        cache_budget_mib: int | None = None,
        kv_q8: bool | None = None,
        kv_format: str | None = None,
        n_draft: int | None = None,
        rewind_slots: int | None = None,
        prefill_chunk: int | None = None,
        host_embeddings: bool = False,
        warm_prefix: str | None = None,
        runtime_root: Path | None = None,
        env: Mapping[str, str] | None = None,
        prefix_args: Sequence[str] = (),
        allowed_model_roots: Sequence[Path] | None = None,
        startup_timeout: float = STARTUP_TIMEOUT,
        silence_timeout: float = SILENCE,
        stop_ack_timeout: float = STOP_ACK_TIMEOUT,
        shutdown_patience: float = SHUTDOWN_PATIENCE,
        max_event_bytes: int = MAX_EVENT_BYTES,
    ) -> None:
        validate_context_length(context_length, model_context=found.context)
        if n_draft is not None and not _is_nonneg_int(n_draft, maximum=15):
            raise ValueError("n_draft must be an integer from 0 to 15")
        if rewind_slots is not None and not _is_nonneg_int(rewind_slots, maximum=16):
            raise ValueError("rewind_slots must be an integer from 0 to 16")
        if prefill_chunk is not None and (
            type(prefill_chunk) is not int or prefill_chunk not in (512, 1024, 2048) or prefill_chunk > context_length
        ):
            raise ValueError("prefill_chunk must be 512, 1024 or 2048 and fit the context")
        if warm_prefix is not None and (not isinstance(warm_prefix, str) or warm_prefix not in _VALID_EFFORTS):
            raise ValueError("warm_prefix must name a reasoning effort")
        if kv_format is not None and (kv_format not in _KV_ROWS or kv_q8 is not None):
            raise ValueError("Pass either kv_q8 or one of FP16, Q8_0, Q6, Q4 as kv_format")
        model_raw = found.files[0] if found.files else found.path
        self._validated_model = validate_model_path(model_raw, allowed_roots=allowed_model_roots)
        self._validated_draft: Path | None = None
        if helper is not None and helper.path:
            self._validated_draft = validate_model_path(helper.path, allowed_roots=allowed_model_roots)
        # Disk KV persistence is DISABLED by default unless explicitly opted in via `cache_dir`.
        self._cache_dir: Path | None = validate_cache_dir(cache_dir) if cache_dir is not None else None
        if cache_budget_mib is not None and (
            self._cache_dir is None
            or not _is_nonneg_int(cache_budget_mib, maximum=2**31 - 1)
            or cache_budget_mib == 0
        ):
            raise ValueError("cache_budget_mib requires cache_dir and a positive 32-bit integer")
        self._cache_budget_mib = cache_budget_mib

        self._program = Path(os.path.realpath(program))
        self.kv_format = kv_format or (
            _default_kv(context_length) if kv_q8 is None else ("Q8_0" if kv_q8 else "FP16")
        )
        if type(host_embeddings) is not bool:
            raise ValueError("host_embeddings must be a boolean")
        self.host_embeddings = host_embeddings or context_length > 524288
        self._kv_q8 = self.kv_format == "Q8_0"
        self._n_draft = n_draft
        self._rewind_slots = rewind_slots
        self._prefill_chunk = prefill_chunk
        self._warm_prefix = warm_prefix
        self._prefix_args = list(prefix_args)
        self._runtime_root = runtime_root
        self._source_env = env
        self.startup_timeout = startup_timeout
        self.silence_timeout = silence_timeout
        self.stop_ack_timeout = stop_ack_timeout
        self.shutdown_patience = shutdown_patience
        self.max_event_bytes = max_event_bytes

        super().__init__(found, context_length, helper)

        self.ready_info: dict[str, Any] = {}
        self.vram_bytes: int = 0
        self.gpu_name: str = ""
        self.has_dflash: bool = False
        self.kv_q8: bool = self._kv_q8
        self.last_telemetry: dict[str, Any] = {}

        # Pinned host-RAM pool budget & held conversation tracking.
        self._room = DEFAULT_KV_POOL_BYTES
        self._held: dict[str, int] = {}
        self._left: set[str] = set()
        self._saved_slots: dict[str, int] = {}
        self._active_slot: str = ""

        self._numbers = itertools.count(1)
        self._orders: dict[int, asyncio.Queue[Event | None]] = {}
        self._listening: asyncio.Task[None] | None = None
        self._watching_exit: asyncio.Task[None] | None = None
        self._ready_seen = False
        self._closing = False
        self._protocol_error: EngineProtocolError | None = None
        self._heard = time.monotonic()
        self._tasks: set[asyncio.Task[None]] = set()
        self._pending_hints: dict[str, str] = {}
        self._projects_sent: dict[str, int] = {}
        self._conversation_project: dict[str, str] = {}

        # Serialize active generation and cancellation so global stop_flag cannot race queued work.
        self._gen_lock = asyncio.Lock()
        self._cancel_lock = asyncio.Lock()

        self.longest_answer = 0
        self.guesses = True

        self.child = Child(
            self._program,
            self._arguments,
            base=base,
            folders=[self._program.parent],
            files=[self._validated_model, *([self._validated_draft] if self._validated_draft else [])],
            env=child_env(self._program, runtime_root=runtime_root, env=env),
            line_limit=self.max_event_bytes,
            max_stderr_bytes=MAX_STDERR_BYTES,
            strict_env=True,
        )

    def _layout(self) -> str:
        kv_tag = {"FP16": "f16", "Q8_0": "q8"}.get(self.kv_format, self.kv_format.lower())
        draft_tag = "dflash" if self._validated_draft else "nodraft"
        chunk_tag = f"-p{self._prefill_chunk}" if self._prefill_chunk not in (None, 512) else ""
        return f"{kv_tag}-{draft_tag}{chunk_tag}"

    def _arguments(self, own: Path) -> list[str]:
        args: list[str] = [
            *self._prefix_args,
            "--stdio",
            "--model",
            str(self._validated_model),
        ]
        if self._validated_draft is not None:
            args += ["--draft", str(self._validated_draft)]
            if self._n_draft is not None:
                args += ["--n-draft", str(self._n_draft)]
        else:
            args.append("--no-draft")
        args += ["--ctx", str(self.context_length)]
        if self._prefill_chunk is not None:
            args += ["--prefill-chunk", str(self._prefill_chunk)]
        if self._warm_prefix is not None:
            args += ["--warm-prefix", "--effort", self._warm_prefix]
        if self._rewind_slots is not None:
            args += ["--rewind-slots", str(self._rewind_slots)]
        if self._cache_dir is not None:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            args += ["--cache-dir", str(self._cache_dir)]
            if self._cache_budget_mib is not None:
                args += ["--cache-budget-mib", str(self._cache_budget_mib)]
        if self.kv_format != "FP16" or self.context_length > MAX_CONTEXT:
            args.append("--kv-" + ("q8" if self._kv_q8 else self.kv_format.lower()))
        if self.host_embeddings:
            args.append("--host-embeddings")
        return args

    def pkv_path_for(self, slot: str) -> Path | None:
        """Return the opaque on-disk `.pkv` path for `slot` when disk persistence is opted in."""
        if self._cache_dir is None:
            return None
        return self._cache_dir / f"{opaque_slot_id(slot)}.pkv"

    # --- Beginning and end ---

    async def start(self, progress: ProgressCallback) -> None:
        assert self.child
        self._closing = False
        self._ready_seen = False
        self._protocol_error = None
        await self.child.start()
        self._orders[0] = coming = asyncio.Queue(maxsize=MAX_PENDING_EVENTS)
        self._listening = asyncio.create_task(self._listen(self.child))
        self._watching_exit = asyncio.create_task(self._watch_exit(self.child))
        load_error = ""
        try:
            async with asyncio.timeout(self.startup_timeout):
                while (event := await coming.get()) is not None:
                    kind = event["event"]
                    if kind == "loading":
                        share = float(event.get("progress", event.get("share", 0.0)))
                        await progress(min(0.99, max(0.0, share)))
                    elif kind == "ready":
                        self.ready_info = dict(event)
                        self.vram_bytes = int(event.get("vram_mib") or 0) * 1024 * 1024
                        self.gpu_name = str(event.get("gpu") or "")
                        self.has_dflash = bool(event.get("dflash", False))
                        actual = event.get("kv_format", "Q8_0" if event.get("kv_q8") else "FP16")
                        if (
                            actual != self.kv_format
                            or event.get("host_embeddings", False) != self.host_embeddings
                            or event.get("context", self.context_length) != self.context_length
                            or event.get("prefill_chunk", 512) != (self._prefill_chunk or 512)
                        ):
                            raise EngineProtocolError("Engine returned a different cache layout or context")
                        await progress(1.0)
                        return
                    elif kind == "error":
                        load_error = str(event.get("message") or "")
                        break
        except EngineProtocolError:
            await self.stop()
            raise
        except TimeoutError as exc:
            await self.stop()
            raise EngineError(words.ENGINE_SILENT) from exc
        finally:
            self._orders.pop(0, None)
        if self._protocol_error is not None:
            err = self._protocol_error
            await self.stop()
            raise err
        await self.child.wait()
        if self.child.ran_out_of_memory():
            raise EngineError(words.OUT_OF_MEMORY)
        if load_error and load_error.lower() != "failed to load model":
            raise EngineError(words.model_refused(load_error[:200]))
        raise EngineError(words.damaged(self.found.name))

    @property
    def alive(self) -> bool:
        return (
            not self._closing
            and self._protocol_error is None
            and super().alive
            and not (self._listening is not None and self._listening.done())
        )

    def memory_bytes(self) -> int:
        if not self.alive:
            return 0
        if self.vram_bytes > 0:
            return self.vram_bytes
        return super().memory_bytes()

    def why_ended(self) -> EngineError:
        if self._protocol_error is not None:
            return self._protocol_error
        return super().why_ended()

    def _wake_all_waiters(self) -> None:
        for queue in list(self._orders.values()):
            try:
                queue.put_nowait(None)
            except asyncio.QueueFull:
                with suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
                with suppress(asyncio.QueueFull):
                    queue.put_nowait(None)

    async def _listen(self, child: Child) -> None:
        """Bounded, strict JSON-lines reader validating every event before dispatching."""
        reader = child.stdout_reader
        if reader is None:
            self._wake_all_waiters()
            return
        try:
            while True:
                event = await read_event(reader, max_bytes=self.max_event_bytes)
                if event is None:
                    return
                self._heard = time.monotonic()
                _validate_event_schema(event, ready_seen=self._ready_seen)
                kind = event["event"]
                if not self._ready_seen:
                    event_id = event.get("id", 0)
                    if event_id != 0:
                        raise EngineProtocolError(f"Unexpected startup event id: {event_id!r}")
                    if kind == "ready":
                        self._ready_seen = True
                    queue = self._orders.get(0)
                else:
                    if "id" not in event:
                        raise EngineProtocolError(f"Missing request id on {kind!r} event")
                    event_id = event["id"]
                    queue = self._orders.get(event_id)
                    if queue is None:
                        raise EngineProtocolError(f"Unknown request id: {event_id!r}")
                if queue is not None:
                    try:
                        queue.put_nowait(event)
                    except asyncio.QueueFull as exc:
                        raise EngineProtocolError("Engine pending event queue overflow") from exc
        except EngineProtocolError as exc:
            self._protocol_error = exc
            child.kill()
        except (OSError, ValueError) as exc:
            if not self._closing:
                self._protocol_error = EngineProtocolError(f"Engine stream read failure: {exc}")
                child.kill()
        finally:
            self._wake_all_waiters()

    async def _watch_exit(self, child: Child) -> None:
        """If the leader exits while descendants still hold pipes open, kill the job tree so EOF arrives."""
        try:
            await child.wait_leader_exit()
        except asyncio.CancelledError:
            return
        # Terminate any surviving grandchildren holding stdout/stderr open.
        child.kill(descendants=True)

    async def stop(self) -> None:
        """Graceful shutdown: reject new orders, send quit, close stdin, drain, wait, force kill job."""
        self._closing = True
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        # Keep `_listening` alive during `child.end()` so stdout continues draining cleanly.
        if self.child is not None:
            await self.child.end(goodbye=_GOODBYE, patience=self.shutdown_patience)
        for task in (self._watching_exit, self._listening):
            if task is not None:
                if not task.done():
                    task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        self._wake_all_waiters()

    # --- Orders ---

    @asynccontextmanager
    async def _order(
        self, cmd: str, *, wait_stop: bool = True, **payload: Any
    ) -> AsyncIterator[AsyncIterator[Event]]:
        """Send an order and yield its events up to a terminal event. Leaving early sends `stop`."""
        assert self.child
        if self._closing:
            raise EngineStopped(words.ENGINE_STOPPED)
        number, queue = next(self._numbers), asyncio.Queue[Event | None](maxsize=MAX_PENDING_EVENTS)
        self._orders[number] = queue
        has_ended = False

        async def events() -> AsyncIterator[Event]:
            nonlocal has_ended
            while not has_ended:
                event = await self._next(queue)
                if event is None:
                    has_ended = True
                    if self._protocol_error is not None:
                        err = self._protocol_error
                        await finish(self.stop())
                        raise err
                    await self._settle()
                    raise self.why_ended()
                has_ended = event.get("event") in _TERMINAL_EVENTS
                yield event

        try:
            await self._send(cmd=cmd, id=number, **payload)
            yield events()
        finally:
            try:
                if not has_ended and self.alive:
                    await finish(self._stop_order(queue, wait_stop))
            finally:
                self._orders.pop(number, None)

    async def _stop_order(self, queue: asyncio.Queue[Event | None], wait: bool) -> None:
        async with self._cancel_lock:
            if not self.alive:
                return
            try:
                await self._send(cmd="stop")
            except EngineError:
                await self.stop()
                return
            if not wait:
                return
            deadline = time.monotonic() + self.stop_ack_timeout
            while (left := deadline - time.monotonic()) > 0:
                try:
                    event = await asyncio.wait_for(queue.get(), left)
                except TimeoutError:
                    # Engine failed to acknowledge stop within 5s -> force full tree termination.
                    await self.stop()
                    return
                if event is None or event.get("event") in _TERMINAL_EVENTS:
                    return
            await self.stop()

    async def _next(self, queue: asyncio.Queue[Event | None]) -> Event | None:
        while True:
            try:
                return await asyncio.wait_for(queue.get(), self.silence_timeout)
            except TimeoutError:
                if time.monotonic() - self._heard < self.silence_timeout:
                    continue
                await self.stop()
                raise EngineError(words.ENGINE_SILENT) from None

    async def _send(self, **order: Any) -> None:
        assert self.child
        if not self.alive:
            raise self.why_ended()
        wire = json.dumps(order, separators=(",", ":"), allow_nan=False, ensure_ascii=False) + "\n"
        if len(wire.encode("utf-8")) > MAX_INPUT_BYTES:
            raise EngineProtocolError(f"Engine input order exceeded {MAX_INPUT_BYTES}-byte limit")
        await self.child.write(wire)

    async def stop_generation(self) -> None:
        """Instantly stop the active generation while keeping the model warm in VRAM."""
        async with self._cancel_lock:
            if self.alive:
                with suppress(EngineError):
                    await self._send(cmd="stop")

    def _session(self, name: str) -> dict[str, str]:
        return {"session": opaque_slot_id(name)} if self.ready_info.get("session_cache") else {}

    # --- Answers ---

    async def answer(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        conversation: str,
        effort: str = "",
        *,
        max_tokens: int | None = None,
        seed: int | None = None,
        top_k: int | None = None,
        top_p: float | None = None,
        gumbel: bool | None = None,
        hint: str | None = None,
        project: str | None = None,
    ) -> AsyncIterator[StreamEvent]:
        async with self._gen_lock:
            calls: list[dict[str, str]] = []
            done: Event = {}

            if top_k is not None and (not _is_nonneg_int(top_k, maximum=64) or top_k == 0):
                raise ValueError("top_k must be an integer from 1 to 64")
            if top_p is not None and (not _is_finite_number(top_p) or not 0 < top_p <= 1):
                raise ValueError("top_p must be in (0, 1]")
            if gumbel is not None and not isinstance(gumbel, bool):
                raise ValueError("gumbel must be a boolean")
            if gumbel and "gumbel_default" not in self.ready_info:
                raise EngineError("This Perigee build does not support Gumbel sampling")
            hint_text = hint if hint is not None else self._pending_hints.pop(conversation, "")
            proj_key = project if project is not None else self._conversation_project.get(conversation, "")
            max_tok = max_tokens if max_tokens is not None else (
                self.longest_answer if self.longest_answer > 0 else min(self.context_length, 8192)
            )
            req_seed = seed if seed is not None else secrets.randbits(30)

            payload: dict[str, Any] = {
                "messages": messages,
                "effort": _normalize_effort(effort),
                "max_tokens": max_tok,
                "temperature": temperature,
                "seed": req_seed,
                **self._session(conversation),
            }
            if top_k is not None:
                payload["top_k"] = top_k
            if top_p is not None:
                payload["top_p"] = top_p
            if gumbel is not None:
                payload["gumbel"] = gumbel
            if tools:
                payload["tools"] = tools
            if not self.guesses:
                payload["n_draft"] = 0
            elif self._n_draft is not None:
                payload["n_draft"] = self._n_draft
            if hint_text:
                payload["hint"] = hint_text
            if proj_key and (project is not None or proj_key in self._projects_sent):
                payload["project"] = proj_key

            async with self._order("answer", wait_stop=True, **payload) as events:
                async for event in events:
                    kind = event["event"]
                    if kind == "reading":
                        yield reading(
                            int(event.get("kept") or 0),
                            int(event.get("done") or 0),
                            int(event.get("total") or 0),
                            float(event.get("seconds") or 0.0),
                        )
                    elif kind == "thought":
                        delta = event.get("delta") if "delta" in event else event.get("text", "")
                        if delta:
                            yield StreamEvent(kind="reasoning_delta", text=delta)
                    elif kind == "text":
                        delta = event.get("delta") if "delta" in event else event.get("text", "")
                        if delta:
                            yield StreamEvent(kind="content_delta", text=delta)
                    elif kind == "call":
                        name = str(event["name"])
                        raw_args = event.get("arguments")
                        args_str = json.dumps(raw_args) if isinstance(raw_args, dict) else (
                            str(raw_args) if raw_args is not None else "{}"
                        )
                        call_id = str(event.get("call_id") or "")
                        calls.append({"id": call_id, "name": name, "arguments": args_str})
                        yield StreamEvent(kind="tool_draft", tool_name=name, text=args_str)
                    elif kind == "error":
                        msg = str(event.get("message") or "")
                        if "context limit" in msg.lower() or "too long" in msg.lower():
                            raise ConversationTooLong(tokens_about(messages, tools), self.context_length)
                        raise EngineError(words.model_refused(msg[:200]))
                    elif kind == "done":
                        done = event

            kept_n = int(done.get("kept") or 0)
            read_n = int(done.get("read") or 0)
            written_n = int(done.get("written") or 0)
            accepted_n = int(done.get("accepted") or 0)
            proposed_n = int(done.get("proposed") or 0)
            lookup_acc = int(done.get("lookup_accepted") or 0)
            figures: dict[str, Any] = {
                "kept": kept_n,
                "read": read_n,
                "read_seconds": float(done.get("read_seconds") or 0.0),
                "written": written_n,
                "write_seconds": float(done.get("write_seconds") or 0.0),
                "guessed": accepted_n,
                "tok_s": float(done.get("tok_s") or 0.0),
                "ttft_ms": float(done.get("ttft_ms") or 0.0),
                "format_ms": float(done.get("format_ms") or 0.0),
                "restore_ms": float(done.get("restore_ms") or 0.0),
                "stash_ms": float(done.get("stash_ms") or 0.0),
                "pool_bytes": int(done.get("pool_bytes") or 0),
                "stash_failed": bool(done.get("stash_failed")),
                "rewind_bytes": int(done.get("rewind_bytes") or 0),
                "accepted": accepted_n,
                "proposed": proposed_n,
                "lookup_accepted": lookup_acc,
            }
            self.last_telemetry = dict(figures)
            total_tokens = kept_n + read_n + written_n
            if done.get("current", True):
                self._held.pop(conversation, None)
                self._held[conversation] = total_tokens
                self._left.discard(conversation)
                self._active_slot = conversation
            if "resident" in done:
                # Reconcile LRU evictions and failed optional allocations.
                resident = set(done["resident"])
                for name in list(self._held):
                    if name != self._active_slot and opaque_slot_id(name) not in resident:
                        self._held.pop(name)
                        self._left.discard(name)
                        self._saved_slots.pop(name, None)

            yield StreamEvent(kind="speed", figures=figures)
            why = str(done.get("why") or "stop")
            reason = "tool_calls" if calls and why in ("stop", "tool_calls") else why
            if calls:
                try:
                    whole = assemble_tool_calls(calls, reason)
                except RuntimeError as exc:
                    raise InvalidCall(words.model_refused(str(exc)[:200])) from exc
                if whole:
                    yield StreamEvent(kind="tool_calls", tool_calls=whole)
            yield StreamEvent(kind="done", finish_reason=reason)

    # --- Speculative hints, project indexing, and background prefill ---

    def hint(self, conversation: str, path: str, text: str) -> None:
        if text:
            self._pending_hints[conversation] = text

    def set_project(self, conversation: str, project: str, files: list[tuple[str, str]]) -> None:
        if not project or not files or not self.alive:
            return
        self._conversation_project[conversation] = project
        marker = id(files)
        if self._projects_sent.get(project) == marker:
            return
        self._projects_sent[project] = marker
        task = asyncio.create_task(self._send_project(project, files))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send_project(self, project: str, files: list[tuple[str, str]]) -> None:
        with suppress(EngineError):
            await self.index_project(project, files)

    async def index_project(self, project: str, files: list[tuple[str, str]]) -> dict[str, Any] | None:
        """Index project files inside `perigee.exe` for hybrid lookup speculative decoding."""
        if not project or not files:
            return None
        result: dict[str, Any] | None = None
        async with self._order(
            "project", wait_stop=False, project=project, files=[[p, t] for p, t in files]
        ) as events:
            async for event in events:
                if event["event"] == "project_indexed":
                    self._projects_sent[project] = id(files)
                    result = event
                elif event["event"] == "error":
                    return None
        return result

    async def read_ahead(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        conversation: str,
        effort: str = "",
    ) -> AsyncGenerator[StreamEvent, None]:
        """Fire-and-forget preemptible background prefill (`cmd: "ahead"`).

        `perigee.exe` executes `ahead` asynchronously on its worker thread and preempts it
        immediately whenever the next `answer` or control order arrives (emitting no terminal event).
        """
        payload: dict[str, Any] = {
            "cmd": "ahead",
            **self._session(conversation),
            "id": next(self._numbers),
            "messages": messages,
            "effort": _normalize_effort(effort),
        }
        if tools:
            payload["tools"] = tools
        if not self._gen_lock.locked():
            await self._send(**payload)
        if False:  # pragma: no cover - preserves AsyncGenerator return type
            yield StreamEvent(kind="reading")

    # --- KV snapshot pool & opt-in disk persistence (save / restore / forget) ---

    async def save_slot(
        self, slot: str, *, disk: bool = False, owned: bool = False,
    ) -> dict[str, Any] | None:
        """Snapshot live GPU KV state into Pinned Host RAM (and opaque `.pkv` if disk opted in)."""
        persist_disk = bool(disk) and self._cache_dir is not None
        wire_slot = opaque_slot_id(slot)
        result: dict[str, Any] | None = None
        owner = self._session(slot) if owned else {}
        if owned and not owner and self._active_slot != slot:
            return None
        async with self._order("save", wait_stop=False, slot=wire_slot, disk=persist_disk, **owner) as events:
            async for event in events:
                if event["event"] == "saved":
                    tokens = int(event.get("tokens") or 0)
                    self._saved_slots[slot] = tokens
                    self._held.pop(slot, None)
                    self._held[slot] = tokens
                    result = event
                elif event["event"] == "error":
                    return None
        return result

    async def restore_slot(self, slot: str) -> dict[str, Any] | None:
        """DMA-restore a KV snapshot from Pinned Host RAM (or opted-in `.pkv`) into GPU VRAM."""
        wire_slot = opaque_slot_id(slot)
        result: dict[str, Any] | None = None
        async with self._order("restore", wait_stop=False, slot=wire_slot, **self._session(slot)) as events:
            async for event in events:
                if event["event"] == "restored":
                    tokens = int(event.get("tokens") or 0)
                    self._held.pop(slot, None)
                    self._held[slot] = tokens
                    self._left.discard(slot)
                    self._active_slot = slot
                    result = event
                elif event["event"] == "error":
                    return None
        return result

    async def forget_slot(self, slot: str) -> bool:
        """Evict a KV snapshot from both Pinned Host RAM and opted-in `--cache-dir`."""
        wire_slot = opaque_slot_id(slot)
        ok = False
        async with self._order("forget", wait_stop=False, slot=wire_slot) as events:
            async for event in events:
                if event["event"] == "forgotten":
                    ok = True
        self._held.pop(slot, None)
        self._left.discard(slot)
        self._saved_slots.pop(slot, None)
        if self._active_slot == slot:
            self._active_slot = ""
        return ok

    def holds(self, conversation: str) -> bool:
        return conversation in self._held and conversation not in self._left

    def _snapshot_bytes(self, tokens: int) -> int:
        per_token = 52 * _KV_ROWS[self.kv_format]
        ring = _LOCAL_BYTES + (_DRAFT_BYTES if self._validated_draft is not None else 0)
        return tokens * (per_token + 4) + min(tokens, _RING_ROWS) * ring + 202048 * 4

    def gives_up_for(self, coming: str, tokens: int = 0) -> list[str]:
        others = [name for name in self._held if name != coming and name not in self._left]
        taken = sum(self._snapshot_bytes(self._held[name]) for name in others)
        needed = self._snapshot_bytes(max(tokens, self._held.get(coming, 0)))
        room = self._room - needed
        going: list[str] = []
        for name in others:
            if taken <= room:
                break
            taken -= self._snapshot_bytes(self._held[name])
            going.append(name)
        return going

    def let_go(self, conversation: str) -> None:
        if conversation in self._held:
            self._left.add(conversation)

    async def erase(self, conversation: str) -> None:
        self._left.discard(conversation)
        self._conversation_project.pop(conversation, None)
        self._pending_hints.pop(conversation, None)
        if self.ready_info.get("session_cache") or conversation in self._held or conversation in self._saved_slots:
            await self.forget_slot(conversation)

    def knows_beginning(self, coming: str) -> bool:
        # Perigee-HIP performs automatic live + Pinned-RAM prefix matching in `prefill_incremental`.
        return True

    async def save(self, conversation: str) -> Path | None:
        """Disk KV persistence is disabled unless `cache_dir` was explicitly opted in."""
        assert self.child
        if self._cache_dir is None:
            return None
        res = await self.save_slot(conversation, disk=True, owned=True)
        if res is None:
            return None
        pkv = self.pkv_path_for(conversation)
        if pkv is None or not pkv.is_file() or pkv.stat().st_size == 0:
            return None
        staged = self.child.own / f"{secrets.token_hex(8)}.pkv"
        try:
            await finish(asyncio.to_thread(copy_file, pkv, staged))
        except OSError:
            staged.unlink(missing_ok=True)
            return None
        return staged

    async def restore(self, conversation: str, file: Path | None = None) -> bool:
        assert self.child
        self._left.discard(conversation)
        if file is None:
            return (await self.restore_slot(conversation)) is not None
        if conversation in self._saved_slots and (await self.restore_slot(conversation)) is not None:
            return True
        if self._cache_dir is None:
            return False
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        staged = self.pkv_path_for(conversation)
        assert staged is not None
        try:
            await finish(asyncio.to_thread(copy_file, file, staged))
            return (await self.restore_slot(conversation)) is not None
        except OSError:
            return False
