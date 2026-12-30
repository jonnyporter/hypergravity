"""Offline tests for the evidence and comparison report."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import perigee_duel as duel
import perigee_report as report


class Report(unittest.TestCase):
    def test_interrupted_round_isolated_and_verified(self):
        cases=["prose","edit","join"]
        prompts={case:dict(sha256=str(i)*64) for i,case in enumerate(cases)}
        order=list(duel.request_order(cases,1,2))
        self.assertEqual(cases,["prose","edit","join"])
        self.assertEqual(len(order),6)
        self.assertEqual(order,list(duel.request_order(cases,1,2)))
        for rep in (1,2):
            self.assertCountEqual([c for r,c in order if r==rep],cases)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            meta=dict(restarts=2, idle_mib=18300, idle_wait=12, reserve_mib=1280, cases=cases, repeat=2)
            args=SimpleNamespace(output=root, **meta)
            seen=[]
            def launch(a,config,round_id,position,inputs,decoder,log,rows,visible):
                seen.append(log)
                attempt=len(seen)
                ident=dict(config=config,round=round_id,position=position)
                visible[str(attempt)]=f'answer {attempt}'
                for rep,case in order:
                    rows.append(dict(**ident,case=case,repeat=rep,input_sha256=inputs[case]["sha256"],
                                     tokens_sha256=str(attempt)*64,wall_ms=30))
                    if attempt<=2 and len(rows)==attempt:
                        raise duel.gpu.WorkerInterrupted("the GPU memory reserve")
                return ident
            answers={}
            with patch.object(duel, "measure_launch", side_effect=launch),patch("builtins.print"):
                duel.run_position(args,"after",1,0,prompts,None,answers)
            self.assertEqual(len(set(seen)),3)
            self.assertEqual(answers,{"3":"answer 3"})
            self.assertEqual(json.loads((root/"visible.json").read_text()),answers)
            self.assertEqual([s["tokens_sha256"] for s in report.read_csv(root/"samples.csv")],["3"*64]*6)
            self.assertEqual([s["attempt"] for s in report.read_csv(root/"partial.csv")],["1","2","2"])
            loads=report.read_csv(root/"loads.csv")
            self.assertEqual([s["restarts"] for s in loads],["2"])
            report.verify_interruptions(root,meta,loads,prompts)
            for update in ({"restarts":1},{"idle_wait":0},{"reserve_mib":0}):
                with self.assertRaises(ValueError):
                    report.verify_interruptions(root,{**meta,**update},loads,prompts)
            for name,old,new in (("partial.csv","2"*64,"bad"),
                                 ("interruptions.csv","the GPU memory reserve","unknown")):
                file=root/name
                raw=file.read_bytes()
                file.write_bytes(raw.replace(old.encode(),new.encode(),1))
                with self.assertRaises(ValueError):
                    report.verify_interruptions(root,meta,loads,prompts)
                file.write_bytes(raw)
            (root/"partial.csv").unlink()
            with self.assertRaises(ValueError):
                report.verify_interruptions(root,meta,loads,prompts)

    def test_restarts_are_bounded_and_limited_to_competing_work(self):
        stop=duel.gpu.WorkerInterrupted
        for error,expected in ((stop("sustained background GPU use"),3),
                               (stop("the worker's shared GPU memory limit"),1),
                               (RuntimeError("engine failed"),1)):
            with tempfile.TemporaryDirectory() as folder:
                root=Path(folder)
                args=SimpleNamespace(output=root,restarts=2)
                with patch.object(duel,"measure_launch",side_effect=error) as run,patch("builtins.print"):
                    with self.assertRaises(type(error)):
                        duel.run_position(args,"after",1,0,{},None,{})
                self.assertEqual(run.call_count,expected)
                self.assertFalse((root/"samples.csv").exists())
                self.assertFalse((root/"loads.csv").exists())
                self.assertFalse((root/"visible.json").exists())
                self.assertFalse((root/"partial.csv").exists())

    def test_pass_totals_and_wrong_answers(self):
        meta = dict(configs=["a"], cases=["prose", "edit", "fixed128", "join"], rounds=1, repeat=3)
        rows=[]
        for rep,(a,b) in enumerate([(1,8),(5,1),(3,4)],1):
            for case,seconds in zip(meta['cases'],(70,a,50,b),strict=True):
                wrong = case=="join" and rep==2
                rows.append(dict(config="a",case=case,round=1,repeat=rep,wall_ms=1000*seconds,
                                 grade="wrong" if wrong else "exact"))
        cases, result = report.exact_suite(meta,rows)
        self.assertEqual(cases,["edit","join"])
        self.assertEqual(result["a"]["seconds"],[9,6,7])
        self.assertEqual(result["a"]["perfect"],2)
        self.assertEqual(result["a"]["correct"],5)
        self.assertAlmostEqual(result["a"]["correct_per_min"],5*60/22)
        with self.assertRaises(ValueError):
            report.exact_suite(meta,rows[:-1])
        with self.assertRaises(ValueError):
            report.exact_suite(meta,rows[:-1]+[rows[-3]])

    def test_background_peak(self):
        rows = [dict(config="old"), dict(config="none", other_engine_pct=""),
                dict(config="busy", other_engine_pct="22.5"),
                dict(config="busy", other_engine_pct="12.1"),
                dict(config="idle", other_engine_pct="0")]
        self.assertEqual(report.background_peak(rows), {"busy":22.5, "idle":0})
        for bad in ("-1","nan","inf"):
            with self.assertRaises(ValueError):
                report.background_peak([dict(config="c", other_engine_pct=bad)])

    def test_reduced_context_preserves_work_and_checks_warmup(self):
        lengths = dict(code=200,client=1332,prose30k=30720,rate16k=16384)
        duel.validate_context(lengths, ["client"], 6144)
        duel.validate_context(lengths, ["rate16k"], 18432)
        for case,limit in [("client",4096), ("prose30k",18432), ("rate16k",8192), ("client",6144.0)]:
            with self.assertRaises(ValueError):
                duel.validate_context(lengths, [case], limit)
        with self.assertRaisesRegex(ValueError,"Warmup"):
            duel.validate_context(dict(lengths,code=8100), ["client"], 8192)

    def test_candidate_options_are_isolated(self):
        args=SimpleNamespace(host_embeddings=True,prefill_chunk=1024)
        flags=['q8']
        self.assertEqual(duel.trial_flags(args,False,flags),('q8','host-embeddings','chunk=1024'))
        self.assertEqual(duel.trial_flags(args,True,flags),('q8',))
        self.assertEqual(duel.trial_flags(SimpleNamespace(llama_host_embeddings=True),False),())
        self.assertEqual(flags,['q8'])

    def test_memory_flags(self):
        rows = [dict(config=c, peak_shared_mib=v) for c, peaks in (
            ("missing", ("",)), ("quiet", ("96", "101")), ("intentional", ("892", "900")),
            ("high", ("1024",)), ("changed", ("24", "536"))) for v in peaks]
        self.assertEqual(report.memory_flags(rows), {"high", "changed"})
        for value in ("-1", "nan", "inf"):
            with self.assertRaises(ValueError):
                report.memory_flags([dict(config="x", peak_shared_mib=value)])

    def test_background_comparison_requires_matching_work(self):
        def point(pct, ms, **kwargs):
            return dict(dict(config="after", case="edit", input_sha256="a", tokens_sha256="b",
                             steps=11, proposed=20, wall_ms=ms, other_engine_pct=pct), **kwargs)
        rows = [point("0", 6), point("9.99", 8), point("10", 500),
                point("19.99", 700), point("20", 10), point("50", 12)]
        loads = [dict(config="after", peak_shared_mib="80")]
        # Never substitute similar visible answers, different prompts, missing
        # counters or different amounts of verification work for a matched run.
        for change in [dict(input_sha256="z"), dict(tokens_sha256="c"), dict(steps=10),
                       dict(proposed=19), dict(config="before"), dict(case="other")]:
            self.assertEqual(report.activity_comparison(rows[:-1]+[point("50", 1, **change)], loads), [])
        self.assertEqual(report.activity_comparison(rows[:-1]+[point("", 1)], loads), [])
        self.assertEqual(report.activity_comparison(rows, [dict(config="after", peak_shared_mib="1024")]), [])
        self.assertEqual(report.activity_comparison(rows, []), [])
        self.assertEqual(report.activity_comparison(rows+[point("", 1)], loads), [])
        pair, = report.activity_comparison(rows, loads)
        self.assertEqual((pair["quiet"], pair["busy"], pair["quiet_ms"], pair["busy_ms"]), (2, 2, 7, 11))

    def test_missing_telemetry_suppresses_only_affected_ratios(self):
        meta = dict(configs=["after", "before", "rocm15"], rounds=1, repeat=1, cases=["edit"],
                    context=8192)
        samples = [dict(config=c, round=1, repeat=1, case="edit", prompt=64, output=3, limit=4,
                        prompt_ms=25, decode_tps=200, wall_ms=36, input_sha256="a", tokens_sha256="b",
                        answer_sha256="c", grade="exact", other_engine_pct="0") for c in meta["configs"]]
        loads = [dict(config=c, round=1, peak_dedicated_mib="17920", peak_shared_mib="0",
                      process_ready_ms=3000) for c in meta["configs"]]
        samples[1]["other_engine_pct"] = ""
        result = report.summarize(meta, samples, loads)
        self.assertIn("Incomplete GPU measurements for `before`", result)
        self.assertIn("| edit | rocm15 | 1.000", result)
        self.assertNotIn("| edit | before | 1.000", result)
        self.assertIn("| edit | before | 64 |", result)
        loads[0]["peak_shared_mib"] = ""
        self.assertNotIn("relative to each", report.summarize(meta, samples, loads))

    def test_reference_ast(self):
        self.assertTrue(report.reference_ast(report.INITIALS.replace('""', "''")))
        self.assertFalse(report.reference_ast(report.INITIALS.replace("upper()", "lower()")))
        self.assertFalse(report.reference_ast(report.INITIALS + "\nprint(1)"))
        self.assertFalse(report.reference_ast("@other\n" + report.INITIALS))
        self.assertFalse(report.reference_ast("def "))

    def test_pairs_are_matched(self):
        def rows(wall):
            return [dict(round=1, repeat=i, input_sha256="a", limit=128, wall_ms=value,
                         decode_tps=100, prompt_ms=12, tokens_sha256="t", answer_sha256="")
                    for i, value in enumerate(wall)]
        now, then = rows([1, 2, 6]), rows([4, 3, 4])
        compared = report.pair(now, then[::-1])
        self.assertEqual(compared["wall_ratio"], 2)
        self.assertEqual(compared["faster"], 2)
        self.assertEqual(compared["answers_equal"], 0)
        self.assertEqual(compared["tokens_equal"], 3)
        with self.assertRaises(ValueError):
            report.pair(now, then[1:])
        then[0]["input_sha256"] = "b"
        with self.assertRaises(ValueError):
            report.pair(now, then)

    def test_incomplete_or_corrupt_run(self):
        with tempfile.TemporaryDirectory() as temp:
            here = Path(temp)
            inputs = {k: [200000, 1] for k in duel.CORE}
            for k in inputs:
                if k.endswith(("8k","30k")):
                    inputs[k] = [200000] + [1] * (8191 if k.endswith("8k") else 30719)
            meta = dict(configs=["after"], cases=["edit"], rounds=1, repeat=1,
                        temperature=0, seed=duel.SEED, context=duel.CONTEXT, cutoff=.25)
            text = duel.prompts.EXPECTED
            answer = hashlib.sha256(text.encode()).hexdigest()
            for name, value in [("settings",meta),("inputs",inputs),("visible",{answer:text})]:
                (here / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
            duel.append(here / "loads.csv",dict(config="after", round=1, position=0, exe_sha256="a"*64,
                        process_ready_ms=500,peak_dedicated_mib="",peak_shared_mib=""))
            r = dict(config="after", round=1, position=0, case="edit", repeat=1, prompt=2,
                     input_sha256=duel.prompts.fingerprint(inputs["edit"]),tokens_sha256="f"*64,
                     output=3, limit=1024, eos=1, answer_sha256=answer, grade="exact",
                     prompt_ms=6, decode_ms=10, decode_tps=200, wall_ms=18,
                     accepted=1, proposed=2, copies=0, lookup=0)
            path = here / "samples.csv"
            duel.append(path,r)
            self.assertIn("exact 1/1",report.summarize(*report.verify(here)))
            settings, measures, launches = report.verify(here)
            measures[0]["other_engine_pct"]="19.999"
            self.assertNotIn("Check background GPU",report.summarize(settings,measures,launches))
            measures[0]["other_engine_pct"]="20.0"
            self.assertIn("Check background GPU",report.summarize(settings,measures,launches))
            launches[0]["peak_shared_mib"]="1182.1"
            details=report.summarize(settings, measures, launches)
            self.assertIn("Check GPU memory placement",details)
            self.assertIn("| after | 1 | n/a | 1182.1 | 0.018 |",details)
            summary = here / "prompt_fingerprints.json"
            summary.write_text(json.dumps(report.prompt_fingerprints(inputs)))
            original = here / "original.json"
            (here/"inputs.json").rename(original)
            self.assertIn("against the archive",report.summarize(*report.verify(here)))
            self.assertNotIn("against the archive",report.summarize(*report.verify(here,original)))
            empty = here / "missing.json"
            with self.assertRaises(FileNotFoundError):
                report.verify(here,empty)
            changed=report.prompt_fingerprints(inputs)
            changed["code"]["tokens"]+=1
            summary.write_text(json.dumps(changed))
            for raw in (None,original):
                with self.assertRaises(ValueError):
                    report.verify(here,raw)
            summary.write_text(json.dumps(report.prompt_fingerprints(inputs)))
            duel.append(path,r)
            with self.assertRaises(ValueError):
                report.verify(here)
            for change in (dict(grade="wrong"),dict(answer_sha256=""),dict(input_sha256="0"*64),
                           dict(decode_tps=999),dict(eos=0),dict(wall_ms=float("nan"))):
                path.unlink()
                duel.append(path,r | change)
                with self.assertRaises(ValueError):
                    report.verify(here)


if __name__ == "__main__":
    unittest.main()
