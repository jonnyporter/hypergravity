"""Offline unit tests for bench/compare_perigee.py (no GPU or perigee.exe required)."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import compare_perigee as cp


SAMPLE_BENCH_LOG = """
[Perigee-HIP] GPU: AMD Radeon RX 7900 XTX
================ PERIGEE-HIP REAL MODEL BENCHMARK ================

[1] Short Code Prompt (182 tokens) — Base Decode (draft=0, HIP Graph=ON)
  Base Decode: 160 tok | decode=2758.6 ms (57.64 tok/s) | TTFT=118.4 ms | VRAM=16120.5 MiB

[2] Short Code Prompt (182 tokens) — DFlash-2 (n_draft=10, p_min=0.25)
  DFlash-2 Decode: 160 tok | decode=1180.0 ms (134.75 tok/s) | accepted=122/210 (58.1%) | draft_ms=210.0 verify_ms=970.0 | exact_greedy_match=YES

[3] File Edit Prompt (308 tokens) — DFlash-2 (n_draft=10, p_min=0.25)
  Edit Lookup+DFlash-2: 345 tok | decode=1380.0 ms (249.28 tok/s) | accepted=318/380 (83.7%) | lookup_accepted=192 | draft_ms=120.0 verify_ms=1260.0 | TTFT=185.2 ms
  Edit correctness check (exact 2-line insertion): PASS

[4] Cold 8,192-Token Prefill + 64-Token Decode Benchmark
  8K Prefill: 5912.5 ms (1385.5 tok/s) | Post-8K Decode: 121.40 tok/s | VRAM: 18940.0 MiB

[5] Multi-turn Follow-up Benchmark
  Warm Follow-up: TTFT=142.3 ms | kept=8192
  RAM-Restored Follow-up: TTFT=168.5 ms | kept=8188 | save=48.2 ms | restore=36.4 ms
==================================================================
"""


class ComparePerigeeTests(unittest.TestCase):
    def test_load_llama_baselines_matches_published_results(self):
        suite = cp.load_llama_baselines(cp.BENCH_DIR)
        self.assertAlmostEqual(suite.rocm_d0.prefill_8k_tps, 1099.7, places=1)
        self.assertAlmostEqual(suite.rocm_d0.code_short_tps, 44.7, places=1)
        self.assertAlmostEqual(suite.rocm_d0.followup_warm_ttft_ms, 270.9, places=1)
        self.assertAlmostEqual(suite.rocm_d0.peak_vram_gib, 16.31, places=2)

        self.assertAlmostEqual(suite.rocm_d10.prefill_8k_tps, 1074.1, places=1)
        self.assertAlmostEqual(suite.rocm_d10.code_long_tps, 98.7, places=1)
        self.assertAlmostEqual(suite.rocm_d10.code_short_tps, 104.2, places=1)
        self.assertAlmostEqual(suite.rocm_d10.edit_tps, 175.5, places=1)
        self.assertEqual(suite.rocm_d10.exact_edits, 2)
        self.assertAlmostEqual(suite.rocm_d10.followup_warm_ttft_ms, 288.3, places=1)
        self.assertAlmostEqual(suite.rocm_d10.peak_vram_gib, 18.94, places=2)

        self.assertAlmostEqual(suite.vulkan_d0.prefill_8k_tps, 877.7, places=1)
        self.assertAlmostEqual(suite.vulkan_d10.edit_tps, 95.5, places=1)

        self.assertEqual(suite.rocm_slot.tokens_saved, 8523)
        self.assertAlmostEqual(suite.rocm_slot.save_ms, 1155.0, places=1)
        self.assertAlmostEqual(suite.rocm_slot.restore_ms, 462.0, places=1)
        self.assertAlmostEqual(suite.rocm_slot.restored_ttft_ms, 398.0, places=1)
        self.assertEqual(suite.rocm_slot.reused_restored, 8187)
        self.assertEqual(suite.rocm_slot.reused_warm, 8193)

    def test_parse_perigee_bench_output(self):
        m = cp.parse_perigee_bench_output(SAMPLE_BENCH_LOG, exe_path="perigee.exe")
        self.assertTrue(m.available)
        self.assertEqual(m.gpu, "AMD Radeon RX 7900 XTX")
        self.assertAlmostEqual(m.base_decode_tps, 57.64, places=2)
        self.assertAlmostEqual(m.base_decode_ttft_ms, 118.4, places=1)
        self.assertAlmostEqual(m.code_dflash_tps, 134.75, places=2)
        self.assertEqual((m.code_accepted, m.code_proposed), (122, 210))
        self.assertTrue(m.code_exact_greedy_match)
        self.assertAlmostEqual(m.edit_tps, 249.28, places=2)
        self.assertEqual(m.edit_lookup_accepted, 192)
        self.assertTrue(m.edit_exact_match)
        self.assertAlmostEqual(m.prefill_8k_tps, 1385.5, places=1)
        self.assertAlmostEqual(m.warm_followup_ttft_ms, 142.3, places=1)
        self.assertEqual(m.warm_followup_kept, 8192)
        self.assertAlmostEqual(m.ram_restored_ttft_ms, 168.5, places=1)
        self.assertAlmostEqual(m.ram_save_ms, 48.2, places=1)
        self.assertAlmostEqual(m.ram_restore_ms, 36.4, places=1)
        self.assertAlmostEqual(m.peak_vram_mib, 18940.0, places=1)

    def test_parse_phase2_bench_output(self):
        phase2_log = """
[1] Short Code Prompt (182 tokens) — Base Decode (draft=0, HIP Graph=ON, KV=FP16)
  Base Decode: 160 tok | decode=3140.0 ms (50.64 tok/s) | TTFT=110.2 ms | VRAM=17699.4 MiB

[2] Short Code Prompt (182 tokens) — Hybrid Guesser (Lookup + Adaptive DFlash-2)
  Hybrid Code: 160 tok | decode=939.4 ms (169.25 tok/s) | accepted=130/240 (54.2%, lookup=8, dflash=122) | draft_ms=140.0 verify_ms=799.4 | exact_greedy_match=YES

[3b] File Edit Prompt (308 tokens) — Phase 2 Hybrid Guesser (Lookup + hint + DFlash-2)
  Hybrid Edit: 345 tok | decode=1088.6 ms (315.99 tok/s) | accepted=318/380 (83.7%, lookup=154, dflash=164) | draft_ms=80.0 verify_ms=1008.6 | exact_match=YES | edit_check=PASS

[4a] Cold 8,192-Token Prefill + 64-Token Decode Benchmark
  8K Cold Prefill: 7286.0 ms (1124.4 tok/s) | Post-8K Decode: 112.50 tok/s | VRAM: 17699.4 MiB
  Pinned Host-RAM Save (slot='bench-8k', 8256 tok): 32.50 ms (pool=480.0 MiB)
[4b] Warm 8K Follow-up (live KV rollback/reuse): kept=8192 read=14 | TTFT=48.3 ms (restore=0.0 ms)
[4c] Pinned Host-RAM 8K Restore + Follow-up: DMA_restore=19.1 ms | delta_prefill=46.4 ms | Total TTFT=65.5 ms (kept=8192 read=14)
"""
        m = cp.parse_perigee_bench_output(phase2_log, exe_path="perigee.exe")
        self.assertAlmostEqual(m.base_decode_tps, 50.64, places=2)
        self.assertAlmostEqual(m.code_dflash_tps, 169.25, places=2)
        self.assertAlmostEqual(m.edit_tps, 315.99, places=2)
        self.assertEqual(m.edit_lookup_accepted, 154)
        self.assertIsNone(m.edit_exact_match)
        self.assertAlmostEqual(m.prefill_8k_tps, 1124.4, places=1)
        self.assertAlmostEqual(m.warm_followup_ttft_ms, 48.3, places=1)
        self.assertEqual(m.warm_followup_kept, 8192)
        self.assertAlmostEqual(m.ram_save_ms, 32.5, places=1)
        self.assertAlmostEqual(m.ram_restore_ms, 19.1, places=1)
        self.assertAlmostEqual(m.ram_restored_ttft_ms, 65.5, places=1)
        self.assertEqual(m.ram_restored_kept, 8192)

    def test_parse_stdio_trace_and_verify_exact_session_list_edit(self):
        _, expected, _ = cp.load_edit_fixture()
        import json

        lines = [
            json.dumps({
                "event": "ready", "engine": "perigee-hip", "model": "Muse-Glimmer-1.5-30B",
                "dflash": True, "context": 32768, "vram_mib": 18800.0, "gpu": "AMD Radeon RX 7900 XTX",
            }),
            json.dumps({"event": "thought", "id": 1, "delta": "Plan initials."}),
            json.dumps({"event": "text", "id": 1, "delta": "def initials(name): ..."}),
            json.dumps({
                "event": "done", "id": 1, "why": "stop", "kept": 0, "read": 182,
                "read_seconds": 0.14, "written": 160, "write_seconds": 1.2,
                "tok_s": 133.3, "ttft_ms": 140.0, "accepted": 115, "proposed": 200, "lookup_accepted": 0,
            }),
            json.dumps({"event": "text", "id": 2, "delta": expected[:80]}),
            json.dumps({"event": "text", "id": 2, "delta": expected[80:]}),
            json.dumps({
                "event": "done", "id": 2, "why": "stop", "kept": 0, "read": 308,
                "read_seconds": 0.19, "written": 345, "write_seconds": 1.35,
                "tok_s": 255.6, "ttft_ms": 190.0, "accepted": 310, "proposed": 360, "lookup_accepted": 204,
            }),
            json.dumps({"event": "saved", "slot": "bench-edit", "tokens": 8192, "seconds": 0.042}),
            json.dumps({
                "event": "done", "id": 3, "why": "stop", "kept": 8192, "read": 137,
                "read_seconds": 0.12, "written": 20, "write_seconds": 0.15,
                "tok_s": 133.0, "ttft_ms": 124.5, "accepted": 16, "proposed": 20, "lookup_accepted": 0,
            }),
            json.dumps({"event": "restored", "slot": "bench-edit", "tokens": 8192, "seconds": 0.031}),
            json.dumps({
                "event": "done", "id": 4, "why": "stop", "kept": 8188, "read": 141,
                "read_seconds": 0.15, "written": 20, "write_seconds": 0.15,
                "tok_s": 132.5, "ttft_ms": 152.0, "accepted": 16, "proposed": 20, "lookup_accepted": 0,
            }),
            json.dumps({
                "event": "done", "id": 5, "why": "stop", "kept": 0, "read": 8192,
                "read_seconds": 6.0, "written": 64, "write_seconds": 0.5,
                "tok_s": 128.0, "ttft_ms": 6010.0, "accepted": 48, "proposed": 80, "lookup_accepted": 0,
            }),
        ]
        trace = cp.parse_perigee_stdio_trace(lines)
        m = cp.metrics_from_stdio_trace(trace, expected_edit=expected)
        self.assertTrue(m.available)
        self.assertTrue(m.edit_exact_match)
        self.assertEqual(m.edit_lookup_accepted, 204)
        self.assertAlmostEqual(m.warm_followup_ttft_ms, 124.5, places=1)
        self.assertAlmostEqual(m.ram_restored_ttft_ms, 183.0, places=1)
        self.assertAlmostEqual(m.ram_save_ms, 42.0, places=1)
        self.assertAlmostEqual(m.ram_restore_ms, 31.0, places=1)
        self.assertAlmostEqual(m.prefill_8k_tps, 8192 / 6.0, places=1)
        self.assertFalse(cp.verify_session_list_edit("wrong output", expected))
        self.assertFalse(cp.verify_session_list_edit(f"```python\n{expected}\n```", expected))
        self.assertTrue(cp.verify_session_list_edit(expected.replace("\n", "\r\n"), expected))
        self.assertFalse(cp.verify_session_list_edit(" " + expected, expected))
        self.assertFalse(cp.verify_session_list_edit(expected + "# extra\n", expected))
        trace["turns"][2]["done"]["why"] = "length"
        self.assertFalse(cp.metrics_from_stdio_trace(trace).edit_exact_match)
        trace["turns"][2]["done"]["why"] = "stop"
        trace["turns"][2]["text"] = []
        self.assertFalse(cp.metrics_from_stdio_trace(trace).edit_exact_match)

    def test_fragment_or_conflicting_evidence_cannot_pass(self):
        old = cp.parse_perigee_bench_output("exact_match=YES | edit_check=PASS")
        self.assertIsNone(old.edit_exact_match)
        good = cp.parse_perigee_bench_output("file_exact=PASS | pure_file_exact=FAIL")
        bad = cp.parse_perigee_bench_output("file_exact=FAIL | pure_file_exact=PASS")
        self.assertTrue(good.edit_exact_match)
        self.assertFalse(bad.edit_exact_match)
        self.assertFalse(cp.merge_perigee_metrics(good, bad).edit_exact_match)
        self.assertFalse(cp.merge_perigee_metrics(bad, good).edit_exact_match)
        old.edit_tps = 100
        self.assertIsNone(cp.merge_perigee_metrics(old, good).edit_exact_match)

    def test_discover_perigee_exe_precedence(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_exe = root / "env" / "perigee.exe"
            repo_exe = root / "repo" / "perigee" / "bin" / "perigee.exe"
            canon_exe = root / "canon" / "perigee.exe"
            rt_exe = root / "rt" / "perigee" / "perigee.exe"
            for p in (env_exe, repo_exe, canon_exe, rt_exe):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"MZ-fake")

            # 1. HYPERGRAVITY_PERIGEE wins over sibling, canonical, runtime
            self.assertEqual(
                cp.discover_perigee_exe(
                    repo_root=root / "repo",
                    runtime_root=root / "rt",
                    env={"HYPERGRAVITY_PERIGEE": str(env_exe)},
                    canonical=canon_exe,
                ),
                env_exe,
            )
            # 2. Sibling perigee/bin/perigee.exe wins over canonical & runtime
            self.assertEqual(
                cp.discover_perigee_exe(
                    repo_root=root / "repo",
                    runtime_root=root / "rt",
                    env={},
                    canonical=canon_exe,
                ),
                repo_exe,
            )
            # 3. Canonical wins over runtime when sibling absent
            repo_exe.unlink()
            self.assertEqual(
                cp.discover_perigee_exe(
                    repo_root=root / "repo",
                    runtime_root=root / "rt",
                    env={},
                    canonical=canon_exe,
                ),
                canon_exe,
            )
            # 4. Runtime fallback when canonical absent
            canon_exe.unlink()
            self.assertEqual(
                cp.discover_perigee_exe(
                    repo_root=root / "repo",
                    runtime_root=root / "rt",
                    env={},
                    canonical=canon_exe,
                ),
                rt_exe,
            )

    def test_lmstudio_cli_probe_and_markdown_report(self):
        def fake_runner(cmd):
            if "version" in cmd:
                return 0, "\x1b[38;5;166m   __   __  ___\x1b[0m\nCLI commit: f2451dc\n"
            if "status" in cmd:
                return 0, "Server: OFF"
            return 0, "Usage: lms load [model] --gpu max"

        lms = cp.check_lmstudio_cli(runner=fake_runner, which_fn=lambda _: r"C:\lms.exe")
        self.assertTrue(lms.cli_found)
        self.assertFalse(lms.running)
        self.assertFalse(lms.dflash2_supported)
        self.assertEqual(lms.version, "CLI commit f2451dc")
        self.assertEqual(cp.extract_lms_version("lms 0.3.14 (Vulkan 2.90.0)"), "lms 0.3.14 (Vulkan 2.90.0)")

        baselines = cp.load_llama_baselines(cp.BENCH_DIR)
        perigee = cp.parse_perigee_bench_output(SAMPLE_BENCH_LOG, exe_path="perigee.exe")
        md = cp.render_comparison_report(baselines, perigee, lms, timestamp_utc="2026-12-29 00:00 UTC")
        self.assertIn("Perigee-HIP (RX 7900 XTX native)", md)
        self.assertIn("llama.cpp b13741 ROCm", md)
        self.assertIn("llama.cpp b13741 Vulkan", md)
        self.assertIn("249.3 tok/s (exact)", md)
        self.assertIn("1385.5 tok/s", md)
        self.assertIn("142.3 ms", md)
        self.assertIn("168.5 ms", md)
        self.assertIn("Accepted lookup tokens | 192", md)
        self.assertNotIn("1.42x", md)

        # Offline CLI round-trip writing report file
        with TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "bench.log"
            out_file = Path(tmp) / "PERIGEE-RESULTS.md"
            log_file.write_text(SAMPLE_BENCH_LOG, encoding="utf-8")
            rc = cp.main(["--from-log", str(log_file), "--out", str(out_file), "--skip-lmstudio"])
            self.assertEqual(rc, 0)
            self.assertTrue(out_file.is_file())
            self.assertIn("249.3 tok/s (exact)", out_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
