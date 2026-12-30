"""Run or summarize a Perigee smoke test and label the historical baselines.

Use perigee_duel.py for comparisons on identical input tokens and budgets.
The optional LM Studio CLI probe only checks feature availability.
The default Markdown output is PERIGEE-SMOKE.md.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
from statistics import mean
import subprocess
import sys
import time
from typing import Callable, Iterable, Optional

_HERE = Path(__file__).resolve().parent
BENCH_DIR = _HERE / "bench" if _HERE.name == "perigee-hip" else _HERE
REPO_ROOT = BENCH_DIR.parent
_WORKSPACE = REPO_ROOT.parents[2] if REPO_ROOT.name == "perigee-hip" else REPO_ROOT.parent
DEFAULT_RUNTIME = Path(os.environ.get("PERIGEE_RUNTIME") or _WORKSPACE / "hypergravity-runtime")
CANONICAL_PERIGEE = Path(r"C:\Developer\hypergravity-blood\perigee\bin\perigee.exe")
DEFAULT_REPORT = BENCH_DIR / "PERIGEE-SMOKE.md"
FIXTURE_SESSION_LIST = BENCH_DIR / "fixtures" / "session_list.py"

SEED = 19770423
CODE_SHORT_PROMPT = (
    "Write a Python function named initials(name) that returns the first letter of each "
    "whitespace-separated word in uppercase, joined without spaces. Return only the function."
)
FOLLOW_PROMPT = (
    "If limit is zero, what does recent_sessions return? Answer with only the Python literal."
)


def load_edit_fixture(fixture_path: Path = FIXTURE_SESSION_LIST) -> tuple[str, str, str]:
    """Return (original_source, expected_updated_source, edit_prompt)."""
    original = fixture_path.read_text(encoding="utf-8")
    expected = original.replace(
        "    shown = []",
        "    if limit <= 0:\n        return []\n    shown = []",
    )
    prompt = (
        'Edit session_list.py. Insert exactly two lines immediately before the line "    shown = []". '
        'Insert "    if limit <= 0:" and then "        return []". Preserve the rest of the file, '
        "including spacing and the docstring. Return the complete updated file as plain text, "
        "without Markdown or explanation.\n\n" + original
    )
    return original, expected, prompt


@dataclass
class BackendBaseline:
    backend: str
    draft: int
    prefill_8k_tps: Optional[float] = None
    prefill_30k_tps: Optional[float] = None
    code_long_tps: Optional[float] = None
    code_short_tps: Optional[float] = None
    prose_long_tps: Optional[float] = None
    edit_tps: Optional[float] = None
    exact_edits: int = 0
    edit_trials: int = 0
    followup_warm_ttft_ms: Optional[float] = None
    peak_vram_gib: Optional[float] = None
    accepted: int = 0
    drafted: int = 0

    @property
    def accept_pct(self) -> Optional[float]:
        if self.drafted <= 0:
            return None
        return 100.0 * self.accepted / self.drafted


@dataclass
class SlotBaseline:
    tokens_saved: int = 0
    size_bytes: int = 0
    save_ms: Optional[float] = None
    restore_ms: Optional[float] = None
    restored_ttft_ms: Optional[float] = None
    warm_ttft_ms: Optional[float] = None
    cold_ttft_ms: Optional[float] = None
    reused_restored: int = 0
    reused_warm: int = 0


@dataclass
class BaselineSuite:
    rocm_d0: BackendBaseline
    rocm_d10: BackendBaseline
    rocm_d15: BackendBaseline
    vulkan_d0: BackendBaseline
    vulkan_d10: BackendBaseline
    rocm_slot: SlotBaseline


@dataclass
class PerigeeMetrics:
    available: bool = False
    exe_path: str = ""
    source: str = "pending"
    gpu: str = "AMD Radeon RX 7900 XTX"
    dflash: bool = True
    base_decode_tps: Optional[float] = None
    base_decode_ttft_ms: Optional[float] = None
    code_dflash_tps: Optional[float] = None
    code_accepted: int = 0
    code_proposed: int = 0
    code_exact_greedy_match: Optional[bool] = None
    edit_tps: Optional[float] = None
    edit_ttft_ms: Optional[float] = None
    edit_accepted: int = 0
    edit_proposed: int = 0
    edit_lookup_accepted: int = 0
    edit_exact_match: Optional[bool] = None
    prefill_8k_tps: Optional[float] = None
    prefill_8k_ms: Optional[float] = None
    post_8k_decode_tps: Optional[float] = None
    warm_followup_ttft_ms: Optional[float] = None
    warm_followup_kept: int = 0
    ram_restored_ttft_ms: Optional[float] = None
    ram_restored_kept: int = 0
    ram_save_ms: Optional[float] = None
    ram_restore_ms: Optional[float] = None
    peak_vram_mib: Optional[float] = None
    notes: list[str] = field(default_factory=list)

    @property
    def peak_vram_gib(self) -> Optional[float]:
        if self.peak_vram_mib is None or self.peak_vram_mib <= 0:
            return None
        return self.peak_vram_mib / 1024.0


@dataclass
class LmStudioStatus:
    cli_found: bool = False
    cli_path: str = ""
    version: str = ""
    running: bool = False
    dflash2_supported: bool = False
    note: str = (
        "LM Studio was not tested. Vulkan measurements came from llama.cpp b13741."
    )


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _summarize_backend(
    samples: list[dict[str, str]],
    replies: list[dict[str, str]],
    backend: str,
    draft: int,
) -> BackendBaseline:
    rows = [r for r in samples if r["backend"] == backend and int(r["n"]) == draft]
    short_rows = [r for r in replies if r["backend"] == backend and int(r["n"]) == draft]
    out = BackendBaseline(backend=backend, draft=draft)
    if rows:
        def avg(task: str, col: str) -> Optional[float]:
            vals = [float(r[col]) for r in rows if r["task"] == task and r.get(col)]
            return mean(vals) if vals else None

        out.prefill_8k_tps = avg("code", "pp")
        out.prefill_30k_tps = avg("prose", "pp")
        out.code_long_tps = avg("code", "tg")
        out.prose_long_tps = avg("prose", "tg")
        out.edit_tps = avg("edit", "tg")
        out.followup_warm_ttft_ms = avg("follow", "ttft_ms")
        edit_rows = [r for r in rows if r["task"] == "edit"]
        out.edit_trials = len(edit_rows)
        out.exact_edits = sum(1 for r in edit_rows if r.get("exact_edit", "").lower() == "true")
        peaks = [int(r["run_peak_bytes"]) for r in rows if r.get("run_peak_bytes")]
        if peaks:
            out.peak_vram_gib = max(peaks) / (1024 ** 3)
        out.accepted = sum(int(r["accepted"]) for r in rows if r.get("accepted"))
        out.drafted = sum(int(r["drafted"]) for r in rows if r.get("drafted"))
    if short_rows:
        vals = [float(r["tg"]) for r in short_rows if r["task"] == "code" and r.get("tg")]
        if vals:
            out.code_short_tps = mean(vals)
    return out


def parse_slot_baseline_from_results(results_md: str) -> SlotBaseline:
    """Parse the ROCm disk slot save/restore measurements from bench/RESULTS.md."""
    slot = SlotBaseline()
    m_saved = re.search(
        r"restored\s+([\d,]+)\s+tokens\s+in\s+([\d,]+)\s+bytes\.\s+"
        r"Saving averaged\s+([\d.]+)\s+s,\s+restoring\s+([\d.]+)\s+s\.\s+"
        r"First token averaged\s+([\d.]+)\s+s after restore,\s+([\d.]+)\s+s warm,\s+and\s+([\d.]+)\s+s cold",
        results_md,
    )
    if m_saved:
        slot.tokens_saved = int(m_saved.group(1).replace(",", ""))
        slot.size_bytes = int(m_saved.group(2).replace(",", ""))
        slot.save_ms = float(m_saved.group(3)) * 1000.0
        slot.restore_ms = float(m_saved.group(4)) * 1000.0
        slot.restored_ttft_ms = float(m_saved.group(5)) * 1000.0
        slot.warm_ttft_ms = float(m_saved.group(6)) * 1000.0
        slot.cold_ttft_ms = float(m_saved.group(7)) * 1000.0
    m_reused = re.search(
        r"reused\s+([\d,]+)\s+prompt tokens after restoring and\s+([\d,]+)\s+warm",
        results_md,
    )
    if m_reused:
        slot.reused_restored = int(m_reused.group(1).replace(",", ""))
        slot.reused_warm = int(m_reused.group(2).replace(",", ""))
    return slot


def load_llama_baselines(bench_dir: Path = BENCH_DIR) -> BaselineSuite:
    """Load measured llama.cpp b13741 ROCm & Vulkan baselines from CSV + RESULTS.md."""
    samples = _read_csv_rows(bench_dir / "samples.csv")
    replies = _read_csv_rows(bench_dir / "replies.csv")
    results_path = bench_dir / "RESULTS.md"
    results_md = results_path.read_text(encoding="utf-8") if results_path.is_file() else ""
    return BaselineSuite(
        rocm_d0=_summarize_backend(samples, replies, "rocm-10.0", 0),
        rocm_d10=_summarize_backend(samples, replies, "rocm-10.0", 10),
        rocm_d15=_summarize_backend(samples, replies, "rocm-10.0", 15),
        vulkan_d0=_summarize_backend(samples, replies, "vulkan", 0),
        vulkan_d10=_summarize_backend(samples, replies, "vulkan", 10),
        rocm_slot=parse_slot_baseline_from_results(results_md),
    )


def discover_perigee_exe(
    explicit: Optional[str] = None,
    repo_root: Path = REPO_ROOT,
    runtime_root: Path = DEFAULT_RUNTIME,
    env: Optional[dict[str, str]] = None,
    canonical: Path = CANONICAL_PERIGEE,
) -> Optional[Path]:
    """Locate perigee.exe using the exact Blood client precedence order."""
    source_env = os.environ if env is None else env
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_override = source_env.get("HYPERGRAVITY_PERIGEE", "").strip()
    if env_override:
        candidates.append(Path(env_override))
    if repo_root.name == "perigee-hip":
        candidates.append(repo_root / "bin" / "perigee.exe")
    candidates.append(repo_root / "perigee" / "bin" / "perigee.exe")
    candidates.append(canonical)
    candidates.append(runtime_root / "perigee" / "perigee.exe")
    for path in candidates:
        if path.is_file() and path.stat().st_size > 0:
            return path
    return None


def perigee_env(runtime_root: Path = DEFAULT_RUNTIME, base_env: Optional[dict[str, str]] = None) -> dict[str, str]:
    """Build child environment with ROCm rocm_core (amdhip64_7.dll) prepended to PATH."""
    env = dict(os.environ if base_env is None else base_env)
    extra_dirs: list[str] = []
    exec_json = runtime_root / "executables.json"
    if exec_json.is_file():
        try:
            data = json.loads(exec_json.read_text(encoding="utf-8"))
            for key in ("rocm_core", "rocm_lib"):
                val = str(data.get(key, "")).strip()
                if val and val not in extra_dirs:
                    extra_dirs.append(val)
        except (OSError, ValueError):
            pass
    if extra_dirs:
        current = env.get("PATH", env.get("Path", ""))
        env["PATH"] = os.pathsep.join(extra_dirs + ([current] if current else []))
    return env


def verify_session_list_edit(output_text: str, expected: Optional[str] = None) -> bool:
    """Return True iff output_text matches the exact 2-line session_list.py edit."""
    if expected is None:
        _, expected, _ = load_edit_fixture()
    def canonical(text: str) -> str:
        return text.replace("\r\n", "\n").removesuffix("\n")
    return bool(expected) and canonical(output_text) == canonical(expected)


def parse_perigee_bench_output(text: str, exe_path: str = "", source: str = "live-bench") -> PerigeeMetrics:
    """Parse stdout from `perigee.exe --bench` into structured PerigeeMetrics."""
    m = PerigeeMetrics(available=True, exe_path=exe_path, source=source)

    def _record_vram(val_str: str) -> None:
        val = float(val_str)
        if m.peak_vram_mib is None or val > m.peak_vram_mib:
            m.peak_vram_mib = val

    # GPU name if printed during startup
    g = re.search(r"(?:GPU|Device)\s*[:=]\s*([^\r\n(]+)", text)
    if g:
        gpu_name = g.group(1).strip()
        if gpu_name:
            m.gpu = gpu_name

    # [1] Base Decode (draft=0)
    b1 = re.search(
        r"Base Decode:\s*(\d+)\s*tok\s*\|\s*decode=([\d.]+)\s*ms\s*\(([\d.]+)\s*tok/s\)"
        r"\s*\|\s*TTFT=([\d.]+)\s*ms\s*\|\s*VRAM=([\d.]+)\s*MiB",
        text,
    )
    if b1:
        m.base_decode_tps = float(b1.group(3))
        m.base_decode_ttft_ms = float(b1.group(4))
        _record_vram(b1.group(5))

    # [2] DFlash-2 / Hybrid Code
    b2 = re.search(
        r"(?:DFlash-2 Decode|Hybrid Code):\s*(\d+)\s*tok\s*\|\s*decode=([\d.]+)\s*ms\s*\(([\d.]+)\s*tok/s\)"
        r"\s*\|\s*accepted=(\d+)/(\d+)\s*\(([\d.]+)%[^)]*\).*?exact_greedy_match=(YES|DIFF)",
        text,
    )
    if b2:
        m.code_dflash_tps = float(b2.group(3))
        m.code_accepted = int(b2.group(4))
        m.code_proposed = int(b2.group(5))
        m.code_exact_greedy_match = b2.group(7) == "YES"

    # [3] File Edit (Lookup + DFlash-2 / Phase 2 Hybrid Edit)
    b3 = re.search(
        r"(?:Edit\s+(?:Lookup\+)?DFlash-2|Hybrid Edit):\s*(\d+)\s*tok\s*\|\s*decode=([\d.]+)\s*ms\s*\(([\d.]+)\s*tok/s\)"
        r"\s*\|\s*accepted=(\d+)/(\d+)\s*\(([\d.]+)%[^)]*\)(?:.*?lookup(?:_accepted)?=(\d+))?",
        text,
    )
    if b3:
        m.edit_tps = float(b3.group(3))
        m.edit_accepted = int(b3.group(4))
        m.edit_proposed = int(b3.group(5))
        if b3.group(7):
            m.edit_lookup_accepted = int(b3.group(7))
        b3_ttft = re.search(r"(?:Edit\s+(?:Lookup\+)?DFlash-2|Hybrid Edit):[^\r\n]*?TTFT=([\d.]+)\s*ms", text)
        if b3_ttft:
            m.edit_ttft_ms = float(b3_ttft.group(1))
        b3_lkp = re.search(r"Hybrid Edit:[^\r\n]*?lookup=(\d+)", text)
        if b3_lkp and not m.edit_lookup_accepted:
            m.edit_lookup_accepted = int(b3_lkp.group(1))

    checks = re.findall(r"(?:Edit correctness check \(exact 2-line insertion\):\s*|\bfile_exact=)(PASS|FAIL|CHECK|YES|NO)\b", text)
    if checks:
        m.edit_exact_match = all(x in ("PASS", "YES") for x in checks)
    elif "edit_check=" in text:
        m.notes.append("Legacy edit_check searched for a fragment. Full file unverified.")

    # [4] 8K Cold Prefill
    b4 = re.search(
        r"8K(?:\s+Cold)?\s+Prefill:\s*([\d.]+)\s*ms\s*\(([\d.]+)\s*tok/s\)\s*\|\s*Post-8K Decode:\s*([\d.]+)\s*tok/s"
        r"\s*\|\s*VRAM:\s*([\d.]+)\s*MiB",
        text,
    )
    if b4:
        m.prefill_8k_ms = float(b4.group(1))
        m.prefill_8k_tps = float(b4.group(2))
        m.post_8k_decode_tps = float(b4.group(3))
        _record_vram(b4.group(4))

    # [5] Optional Warm / RAM-Restored Follow-up lines from Phase 2 --bench
    b_save = re.search(r"Pinned Host-RAM Save\s*\([^)]*\):\s*([\d.]+)\s*ms", text)
    if b_save:
        m.ram_save_ms = float(b_save.group(1))

    b_warm = re.search(
        r"Warm Follow-up:\s*TTFT=([\d.]+)\s*ms(?:\s*\|\s*kept=(\d+))?",
        text,
    )
    if b_warm:
        m.warm_followup_ttft_ms = float(b_warm.group(1))
        if b_warm.group(2):
            m.warm_followup_kept = int(b_warm.group(2))
    else:
        b_warm2 = re.search(
            r"Warm 8K Follow-up\s*\([^)]*\):\s*kept=(\d+)\s+read=\d+\s*\|\s*TTFT=([\d.]+)\s*ms",
            text,
        )
        if b_warm2:
            m.warm_followup_kept = int(b_warm2.group(1))
            m.warm_followup_ttft_ms = float(b_warm2.group(2))

    b_rest = re.search(
        r"RAM-Restored Follow-up:\s*TTFT=([\d.]+)\s*ms(?:\s*\|\s*kept=(\d+))?"
        r"(?:\s*\|\s*save=([\d.]+)\s*ms)?(?:\s*\|\s*restore=([\d.]+)\s*ms)?",
        text,
    )
    if b_rest:
        m.ram_restored_ttft_ms = float(b_rest.group(1))
        if b_rest.group(2):
            m.ram_restored_kept = int(b_rest.group(2))
        if b_rest.group(3):
            m.ram_save_ms = float(b_rest.group(3))
        if b_rest.group(4):
            m.ram_restore_ms = float(b_rest.group(4))
    else:
        b_rest2 = re.search(
            r"Pinned Host-RAM 8K Restore \+ Follow-up:\s*DMA_restore=([\d.]+)\s*ms"
            r"\s*\|\s*delta_prefill=([\d.]+)\s*ms\s*\|\s*Total TTFT=([\d.]+)\s*ms"
            r"\s*\(kept=(\d+)\s+read=\d+\)",
            text,
        )
        if b_rest2:
            m.ram_restore_ms = float(b_rest2.group(1))
            m.ram_restored_ttft_ms = float(b_rest2.group(3))
            m.ram_restored_kept = int(b_rest2.group(4))

    # Catch any extra VRAM=X MiB report
    for vram_hit in re.findall(r"VRAM[:=]\s*([\d.]+)\s*MiB", text):
        _record_vram(vram_hit)

    return m


def parse_perigee_stdio_trace(lines: Iterable[str]) -> dict:
    """Parse JSON-lines stdout from a `perigee.exe --stdio` session."""
    ready: dict = {}
    turns: dict[int, dict] = {}
    saved: dict[str, dict] = {}
    restored: dict[str, dict] = {}
    errors: list[dict] = []

    for raw in lines:
        s = raw.strip()
        if not s.startswith("{"):
            continue
        try:
            ev = json.loads(s)
        except json.JSONDecodeError:
            continue
        kind = ev.get("event", "")
        if kind == "ready":
            ready = ev
        elif kind == "saved":
            saved[str(ev.get("slot", ""))] = ev
        elif kind == "restored":
            restored[str(ev.get("slot", ""))] = ev
        elif kind == "error":
            errors.append(ev)
        elif kind in ("reading", "thought", "text", "token", "call", "done"):
            req_id = int(ev.get("id", 0))
            rec = turns.setdefault(
                req_id,
                {"thought": [], "text": [], "calls": [], "reading": [], "done": None},
            )
            if kind == "reading":
                rec["reading"].append(ev)
            elif kind == "thought":
                rec["thought"].append(str(ev.get("delta", "")))
            elif kind in ("text", "token"):
                rec["text"].append(str(ev.get("delta", ev.get("text", ""))))
            elif kind == "call":
                rec["calls"].append(ev)
            elif kind == "done":
                rec["done"] = ev

    return {
        "ready": ready,
        "turns": turns,
        "saved": saved,
        "restored": restored,
        "errors": errors,
    }


def metrics_from_stdio_trace(
    trace: dict,
    *,
    code_id: int = 1,
    edit_id: int = 2,
    warm_id: int = 3,
    restored_id: int = 4,
    prefill_8k_id: int = 5,
    expected_edit: Optional[str] = None,
    exe_path: str = "",
) -> PerigeeMetrics:
    """Convert parsed `--stdio` trace turns into PerigeeMetrics."""
    ready = trace.get("ready", {})
    turns = trace.get("turns", {})
    m = PerigeeMetrics(
        available=bool(ready or turns),
        exe_path=exe_path,
        source="live-stdio",
        gpu=str(ready.get("gpu") or "AMD Radeon RX 7900 XTX"),
        dflash=bool(ready.get("dflash", True)),
    )
    if ready.get("vram_mib"):
        m.peak_vram_mib = float(ready["vram_mib"])

    if code_id in turns and turns[code_id].get("done"):
        d = turns[code_id]["done"]
        m.code_dflash_tps = float(d.get("tok_s", d.get("decode_tps", 0.0))) or None
        m.code_accepted = int(d.get("accepted", 0))
        m.code_proposed = int(d.get("proposed", 0))

    if edit_id in turns and turns[edit_id].get("done"):
        d = turns[edit_id]["done"]
        m.edit_tps = float(d.get("tok_s", d.get("decode_tps", 0.0))) or None
        m.edit_ttft_ms = float(d.get("ttft_ms", 0.0)) or None
        m.edit_accepted = int(d.get("accepted", 0))
        m.edit_proposed = int(d.get("proposed", 0))
        m.edit_lookup_accepted = int(d.get("lookup_accepted", 0))
        edit_text = "".join(turns[edit_id]["text"])
        m.edit_exact_match = (d.get("why") == "stop" and not turns[edit_id].get("calls")
                              and verify_session_list_edit(edit_text, expected_edit))
    elif edit_id in turns or trace.get("errors"):
        m.edit_exact_match = False

    if warm_id in turns and turns[warm_id].get("done"):
        d = turns[warm_id]["done"]
        m.warm_followup_ttft_ms = float(d.get("ttft_ms", 0.0)) or None
        m.warm_followup_kept = int(d.get("kept", 0))

    if restored_id in turns and turns[restored_id].get("done"):
        d = turns[restored_id]["done"]
        m.ram_restored_ttft_ms = float(d.get("ttft_ms", 0.0)) or None
        m.ram_restored_kept = int(d.get("kept", 0))

    saved_map = trace.get("saved", {})
    if saved_map:
        first_save = next(iter(saved_map.values()))
        if "seconds" in first_save:
            m.ram_save_ms = float(first_save["seconds"]) * 1000.0
        elif "ms" in first_save:
            m.ram_save_ms = float(first_save["ms"])
    restored_map = trace.get("restored", {})
    if restored_map:
        first_rest = next(iter(restored_map.values()))
        if "seconds" in first_rest:
            m.ram_restore_ms = float(first_rest["seconds"]) * 1000.0
        elif "ms" in first_rest:
            m.ram_restore_ms = float(first_rest["ms"])
        if m.ram_restored_ttft_ms is not None and m.ram_restore_ms is not None:
            m.ram_restored_ttft_ms += m.ram_restore_ms

    if prefill_8k_id in turns and turns[prefill_8k_id].get("done"):
        d = turns[prefill_8k_id]["done"]
        read_toks = int(d.get("read", d.get("prompt_tokens", 0)))
        read_s = float(d.get("read_seconds", 0.0))
        if read_toks > 0 and read_s > 0:
            m.prefill_8k_tps = read_toks / read_s
            m.prefill_8k_ms = read_s * 1000.0
        elif d.get("prefill_tps"):
            m.prefill_8k_tps = float(d["prefill_tps"])
        if d.get("tok_s"):
            m.post_8k_decode_tps = float(d["tok_s"])

    return m


def merge_perigee_metrics(primary: PerigeeMetrics, secondary: PerigeeMetrics) -> PerigeeMetrics:
    """Fill missing fields on primary (--bench) from secondary (--stdio) without clobbering 8K bench results."""
    merged = PerigeeMetrics(**primary.__dict__)
    merged.notes = list(primary.notes)
    for attr in (
        "base_decode_tps",
        "base_decode_ttft_ms",
        "code_dflash_tps",
        "code_exact_greedy_match",
        "edit_tps",
        "edit_ttft_ms",
        "prefill_8k_tps",
        "prefill_8k_ms",
        "post_8k_decode_tps",
        "warm_followup_ttft_ms",
        "ram_restored_ttft_ms",
        "ram_save_ms",
        "ram_restore_ms",
    ):
        cur = getattr(merged, attr)
        val = getattr(secondary, attr)
        if cur is None and val is not None:
            setattr(merged, attr, val)
    # Never attach an unrelated successful answer to a timed edit. Keep
    # speed and correctness from the same trial, and surface any conflict.
    if primary.edit_tps is None and secondary.edit_tps is not None:
        merged.edit_exact_match = secondary.edit_exact_match
    if False in (primary.edit_exact_match, secondary.edit_exact_match):
        merged.edit_exact_match = False
        merged.notes.append("At least one edit check failed. Do not claim an exact edit.")
    for attr in ("code_accepted", "code_proposed", "edit_accepted", "edit_proposed",
                 "edit_lookup_accepted", "warm_followup_kept", "ram_restored_kept"):
        cur = getattr(merged, attr)
        val = getattr(secondary, attr)
        if cur <= 0 and val > 0:
            setattr(merged, attr, val)
    if secondary.peak_vram_mib is not None:
        if merged.peak_vram_mib is None or secondary.peak_vram_mib > merged.peak_vram_mib:
            merged.peak_vram_mib = secondary.peak_vram_mib
    if secondary.available:
        merged.available = True
    for note in secondary.notes:
        if note not in merged.notes:
            merged.notes.append(note)
    return merged


ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def extract_lms_version(output: str) -> str:
    """Extract a clean version/commit identifier from `lms version` (ignoring ASCII banners)."""
    clean = strip_ansi(output)
    m_commit = re.search(r"CLI commit:\s*([0-9a-fA-F]+)", clean)
    if m_commit:
        return f"CLI commit {m_commit.group(1)}"
    m_ver = re.search(r"\blms\s+v?(\d+\.\d+\.\d+[^\r\n]*)", clean, re.I)
    if m_ver:
        return f"lms {m_ver.group(1).strip()}"
    for line in clean.splitlines():
        s = line.strip()
        if s and any(ch.isalnum() for ch in s) and not set(s) <= set(" _/|\\-,`.'()"):
            return s
    return ""


def check_lmstudio_cli(
    runner: Optional[Callable[[list[str]], tuple[int, str]]] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
) -> LmStudioStatus:
    """Safely probe LM Studio's `lms` CLI without failing if absent or stopped."""
    status = LmStudioStatus()
    cli = which_fn("lms")
    if not cli:
        home_cli = Path.home() / ".lmstudio" / "bin" / "lms.exe"
        if home_cli.is_file():
            cli = str(home_cli)
    if not cli:
        status.note = (
            "LM Studio CLI (`lms`) not found in PATH or ~/.lmstudio/bin; "
            "using measured llama.cpp b13741 Vulkan baseline from bench/RESULTS.md."
        )
        return status

    status.cli_found = True
    status.cli_path = cli

    def _default_run(cmd: list[str]) -> tuple[int, str]:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            return proc.returncode, (proc.stdout + "\n" + proc.stderr).strip()
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 1, str(exc)

    run_cmd = runner or _default_run
    rc_ver, out_ver = run_cmd([cli, "version"])
    if rc_ver == 0 and out_ver:
        status.version = extract_lms_version(out_ver)

    rc_stat, out_stat = run_cmd([cli, "status"])
    clean_stat = strip_ansi(out_stat)
    status.running = rc_stat == 0 and ("ON" in clean_stat or "running" in clean_stat.lower())

    rc_help, out_help = run_cmd([cli, "load", "--help"])
    status.dflash2_supported = rc_help == 0 and ("dflash" in strip_ansi(out_help).lower())
    if status.dflash2_supported:
        status.note = f"LM Studio CLI detected ({status.version or 'installed'}) with DFlash-2 flag."
    else:
        status.note = (
            f"LM Studio CLI detected ({status.version or 'installed'}), "
            f"server={'running' if status.running else 'stopped'}; "
            "DFlash-2 (`draft-dflash2`) is not exposed by `lms load`, so matched Vulkan rows are shown."
        )
    return status


def run_perigee_live_bench(
    exe: Path,
    runtime_root: Path = DEFAULT_RUNTIME,
    *,
    ctx: int = 32768,
    n_draft: int = 10,
    timeout_s: int = 600,
) -> tuple[PerigeeMetrics, str]:
    """Run `perigee.exe --bench` and return (PerigeeMetrics, raw_stdout)."""
    model = runtime_root / "models" / "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf"
    draft = runtime_root / "models" / "dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf"
    cmd = [
        str(exe),
        "--bench",
        "--model", str(model),
        "--draft", str(draft),
        "--n-draft", str(n_draft),
        "--ctx", str(ctx),
    ]
    proc = subprocess.run(
        cmd,
        env=perigee_env(runtime_root),
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
    combined = proc.stdout + ("\n" + proc.stderr if proc.stderr else "")
    metrics = parse_perigee_bench_output(combined, exe_path=str(exe), source="live-bench")
    if proc.returncode != 0:
        raise RuntimeError(f"perigee.exe --bench exited with code {proc.returncode}")
    return metrics, combined


def run_perigee_stdio_bench(
    exe: Path,
    runtime_root: Path = DEFAULT_RUNTIME,
    *,
    ctx: int = 32768,
    timeout_s: int = 300,
) -> tuple[PerigeeMetrics, list[str]]:
    """Drive `perigee.exe --stdio` for multi-turn warm & RAM-restored follow-up + exact edit."""
    model = runtime_root / "models" / "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf"
    draft = runtime_root / "models" / "dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf"
    _, expected_edit, edit_prompt = load_edit_fixture()
    cmd = [
        str(exe),
        "--stdio",
        "--model", str(model),
        "--draft", str(draft),
        "--ctx", str(ctx),
    ]
    proc = subprocess.Popen(
        cmd,
        env=perigee_env(runtime_root),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.stdin is not None and proc.stdout is not None
    lines: list[str] = []
    deadline = time.monotonic() + timeout_s

    def read_until(predicate: Callable[[dict], bool]) -> dict:
        while time.monotonic() < deadline:
            line = proc.stdout.readline()  # type: ignore[union-attr]
            if not line:
                raise RuntimeError("perigee.exe --stdio closed stdout unexpectedly")
            lines.append(line.rstrip("\r\n"))
            s = line.strip()
            if not s.startswith("{"):
                continue
            try:
                ev = json.loads(s)
            except json.JSONDecodeError:
                continue
            if predicate(ev):
                return ev
        raise TimeoutError("Timed out waiting for perigee.exe --stdio event")

    def send(obj: dict) -> None:
        proc.stdin.write(json.dumps(obj, separators=(",", ":")) + "\n")  # type: ignore[union-attr]
        proc.stdin.flush()  # type: ignore[union-attr]

    try:
        read_until(lambda e: e.get("event") == "ready")
        # Turn 1: Code (DFlash-2)
        send({
            "cmd": "answer", "id": 1,
            "messages": [{"role": "user", "content": CODE_SHORT_PROMPT}],
            "tools": [], "effort": "medium", "max_tokens": 1024, "temperature": 0.0, "seed": SEED,
        })
        read_until(lambda e: e.get("event") in ("done", "error") and int(e.get("id", 0)) == 1)

        # Turn 2: File Edit (session_list.py exact match)
        edit_msgs = [{"role": "user", "content": edit_prompt}]
        send({
            "cmd": "answer", "id": 2,
            "messages": edit_msgs,
            "tools": [], "effort": "medium", "max_tokens": 1024, "temperature": 0.0, "seed": SEED,
        })
        read_until(lambda e: e.get("event") in ("done", "error") and int(e.get("id", 0)) == 2)

        # Save KV slot after File Edit for RAM-restored follow-up test
        send({"cmd": "save", "slot": "bench-edit"})
        read_until(lambda e: e.get("event") in ("saved", "error"))

        # Turn 3: Warm Follow-up immediately extending the edit turn
        follow_msgs = [
            {"role": "user", "content": edit_prompt},
            {"role": "assistant", "content": expected_edit},
            {"role": "user", "content": FOLLOW_PROMPT},
        ]
        send({
            "cmd": "answer", "id": 3,
            "messages": follow_msgs,
            "tools": [], "effort": "medium", "max_tokens": 128, "temperature": 0.0, "seed": SEED,
        })
        read_until(lambda e: e.get("event") in ("done", "error") and int(e.get("id", 0)) == 3)

        # Restore saved KV slot from RAM, then run Turn 4: RAM-Restored Follow-up
        send({"cmd": "restore", "slot": "bench-edit"})
        read_until(lambda e: e.get("event") in ("restored", "error"))
        send({
            "cmd": "answer", "id": 4,
            "messages": follow_msgs,
            "tools": [], "effort": "medium", "max_tokens": 128, "temperature": 0.0, "seed": SEED,
        })
        read_until(lambda e: e.get("event") in ("done", "error") and int(e.get("id", 0)) == 4)

        send({"cmd": "forget", "slot": "bench-edit"})
        send({"cmd": "quit"})
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

    trace = parse_perigee_stdio_trace(lines)
    if trace["errors"] or proc.returncode:
        raise RuntimeError(f"Perigee stdio failed ({proc.returncode}): {trace['errors']}")
    metrics = metrics_from_stdio_trace(trace, expected_edit=expected_edit, exe_path=str(exe))
    return metrics, lines


def _fmt_num(val: Optional[float], unit: str = "", digits: int = 1) -> str:
    if val is None:
        return "—"
    suffix = f" {unit}" if unit else ""
    return f"{val:.{digits}f}{suffix}"


def render_comparison_report(
    baselines: BaselineSuite,
    perigee: PerigeeMetrics,
    lmstudio: LmStudioStatus,
    *,
    timestamp_utc: Optional[str] = None,
) -> str:
    """Legacy logs have incompatible inputs and timings. Present them without ratios."""
    ts = timestamp_utc or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    p = perigee
    check = {True: "exact", False: "failed", None: "unverified"}[p.edit_exact_match]
    lines = [
        "# Perigee-HIP smoke test", "", f"{ts} · {p.gpu}", "",
        "These measurements use different prompts, generation limits, cache states and timing boundaries. "
        "Use the fixed-input trials for speed comparisons.", "",
        "## Perigee-HIP (RX 7900 XTX native)", "",
        "| Workload | Measurement |", "|---|---:|",
        f"| Base decode | {_fmt_num(p.base_decode_tps, 'tok/s')} |",
        f"| Code | {_fmt_num(p.code_dflash_tps, 'tok/s')} |",
        f"| File edit | {_fmt_num(p.edit_tps, 'tok/s')} ({check}) |",
        f"| Accepted lookup tokens | {p.edit_lookup_accepted} |",
        f"| Prompt processing | {_fmt_num(p.prefill_8k_tps, 'tok/s')} |",
        f"| Warm first token | {_fmt_num(p.warm_followup_ttft_ms, 'ms')} |",
        f"| Restored first token including restore | {_fmt_num(p.ram_restored_ttft_ms, 'ms')} |",
        f"| RAM save / restore | {_fmt_num(p.ram_save_ms, 'ms')} / {_fmt_num(p.ram_restore_ms, 'ms')} |",
        f"| HIP reported usage | {_fmt_num(p.peak_vram_gib, 'GiB', digits=2)} |", "",
        "## Historical llama.cpp b13741 measurements", "",
        "| Backend | Draft | Short code | Edit | Exact edits | 8K prompt |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, n, b in (("ROCm", 0, baselines.rocm_d0), ("ROCm", 10, baselines.rocm_d10),
                       ("Vulkan", 0, baselines.vulkan_d0), ("Vulkan", 10, baselines.vulkan_d10)):
        lines.append(f"| llama.cpp b13741 {name} | {n} | {_fmt_num(b.code_short_tps, 'tok/s')} "
                     f"| {_fmt_num(b.edit_tps, 'tok/s')} | {b.exact_edits}/{b.edit_trials} "
                     f"| {_fmt_num(b.prefill_8k_tps, 'tok/s')} |")
    lines += ["", "The Vulkan rows use llama.cpp. No LM Studio timings were collected.", ""]
    if lmstudio.cli_found:
        lines += [lmstudio.note, ""]
    return "\n".join(lines + p.notes) + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run a Perigee-HIP smoke test and show separate historical llama.cpp measurements."
    )
    parser.add_argument("--perigee", type=str, default=None, help="Explicit path to perigee.exe")
    parser.add_argument("--runtime", type=Path, default=DEFAULT_RUNTIME, help="Hypergravity runtime root")
    parser.add_argument("--bench-dir", type=Path, default=BENCH_DIR, help="Directory with samples.csv and RESULTS.md")
    parser.add_argument("--out", type=Path, default=DEFAULT_REPORT, help="Output Markdown report path")
    parser.add_argument("--from-log", type=Path, default=None, help="Parse captured `perigee.exe --bench` log offline")
    parser.add_argument("--from-stdio", type=Path, default=None, help="Parse captured `perigee.exe --stdio` JSONL trace offline")
    parser.add_argument("--mode", choices=("both", "bench", "stdio"), default="both", help="Live Perigee execution mode")
    parser.add_argument("--baseline-only", action="store_true", help="Do not launch perigee.exe; emit baseline comparison template")
    parser.add_argument("--skip-lmstudio", action="store_true", help="Skip live `lms` CLI check")
    args = parser.parse_args(argv)

    baselines = load_llama_baselines(args.bench_dir)
    lmstudio = LmStudioStatus() if args.skip_lmstudio else check_lmstudio_cli()
    perigee = PerigeeMetrics()

    if args.from_log is not None:
        raw = args.from_log.read_text(encoding="utf-8", errors="replace")
        perigee = parse_perigee_bench_output(raw, exe_path=str(args.from_log), source="captured-log")
    if args.from_stdio is not None:
        trace = parse_perigee_stdio_trace(args.from_stdio.read_text(encoding="utf-8", errors="replace").splitlines())
        stdio_metrics = metrics_from_stdio_trace(trace, exe_path=str(args.from_stdio))
        perigee = merge_perigee_metrics(perigee, stdio_metrics) if perigee.available else stdio_metrics

    if not args.baseline_only and args.from_log is None and args.from_stdio is None:
        exe = discover_perigee_exe(args.perigee, repo_root=REPO_ROOT, runtime_root=args.runtime)
        if exe is not None:
            if args.mode in ("both", "bench"):
                bench_m, _ = run_perigee_live_bench(exe, runtime_root=args.runtime)
                perigee = bench_m
            if args.mode in ("both", "stdio"):
                stdio_m, _ = run_perigee_stdio_bench(exe, runtime_root=args.runtime)
                perigee = merge_perigee_metrics(perigee, stdio_m) if perigee.available else stdio_m
        else:
            perigee.notes.append("perigee.exe not found in HYPERGRAVITY_PERIGEE, perigee/bin/perigee.exe, or runtime/perigee/perigee.exe.")

    report = render_comparison_report(baselines, perigee, lmstudio)
    args.out.write_text(report, encoding="utf-8")
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
