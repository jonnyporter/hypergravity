"""Offline guard tests. All log fragments here are fixtures, never measurements."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import measure
import prompts
import runtime


def example(draft=False):
    text = '''using device Vulkan0 (AMD Radeon RX 7900 XTX)
offloaded 53/53 layers to GPU
Vulkan0 model buffer size = 14900.00 MiB
n_ctx_slot = 32768
Vulkan0 KV buffer size = 300 MiB
K (f16): 150 MiB, V (f16): 150 MiB
'''
    if draft:
        text += '''offloaded 6/6 layers to GPU
Vulkan0 model buffer size = 1775.00 MiB
'''
    return text


class Tests(unittest.TestCase):
    def test_memory_placement_is_explicit(self):
        args = runtime.flags('vulkan', 10, 9000, host_embeddings=True, ubatch=128)
        self.assertEqual(args[args.index('--override-tensor')+1], 'token_embd.weight=CPU')
        self.assertEqual(args[args.index('--ubatch-size')+1], '128')
        with self.assertRaises(ValueError):
            runtime.flags('vulkan', 15, 9000, ubatch=31)
        held = example(True).replace('14900.00','14178.58')+'CPU_Mapped model buffer size = 721.42 MiB'
        self.assertEqual(measure.check_load(held,'Vulkan0',10,host_embeddings=True)['cpu_mib'],[721.42])
        with self.assertRaises(ValueError):
            measure.check_load(held,'Vulkan0',10)
        for bad in (example(True),held.replace('721.42','821.42'),held.replace('Vulkan0 KV','CPU KV')):
            with self.assertRaises(ValueError):
                measure.check_load(bad,'Vulkan0',10,host_embeddings=True)

    def test_pinned_host_tables_are_counted_as_cpu_memory(self):
        for device in ('ROCm','Vulkan'):
            log=example(True).replace('Vulkan',device).replace('14900.00','14178.58')
            log+=f'{device}_Host model buffer size = 721.42 MiB'
            self.assertEqual(measure.check_load(log,device+'0',10,host_embeddings=True)['cpu_mib'],[721.42])
            with self.assertRaises(ValueError):
                measure.check_load(log,device+'0',10)
            with self.assertRaises(ValueError):
                measure.check_load(log+f'\n{device}_Host KV buffer size = 10 MiB',device+'0',10,host_embeddings=True)

    def test_pinned_alternatives(self):
        import perigee_duel as duel
        self.assertEqual(duel.CONTROLS['rocm-new7-mix'],('rocm-10.0','b13802',7,'mixed'))
        self.assertEqual(duel.CONTROLS['vk-lms3'],('vulkan','lms290',3,'draft'))
        self.assertEqual(duel.CONTROLS['vk15'],('vulkan','b13741',15,'draft'))
        self.assertNotIn('rocm-lms3',duel.CONTROLS)
        self.assertEqual(len(set(duel.CONFIGS)),len(duel.CONFIGS))
        args=runtime.flags('rocm-10.0',7,9000,build='b13802',mixed=True,kv='q8_0',draft_kv='q8_0')
        self.assertEqual(args[args.index('--spec-type')+1],'ngram-simple,draft-dflash2')
        self.assertIn('llama-b13802',args[0])
        self.assertEqual(args.count('q8_0'),4)
        for opts in (dict(build='unknown'),dict(kv='q2'),dict(mixed=True),dict(draft_kv='q8_0')):
            with self.assertRaises(ValueError):
                runtime.flags('vulkan',0,9000,**opts)
        with self.assertRaises(ValueError):
            runtime.server_exe('rocm-10.0','lms290')

    def test_draft_cache_independently_validated(self):
        log=example(True)+'K (f16): 1 MiB, V (f16): 1 MiB\n'+2*'K (q8_0): 1 MiB, V (q8_0): 1 MiB\n'
        measure.check_load(log,'Vulkan0',7,draft_type='q8_0')
        for text in (log.replace('q8_0','f16',1),log.replace('f16','q8_0',1),example(True)):
            with self.assertRaises(ValueError):
                measure.check_load(text,'Vulkan0',7,draft_type='q8_0')

    def test_backend_flags(self):
        for backend, (dev, _) in runtime.BUILDS.items():
            for n in measure.COUNTS:
                flags = runtime.flags(backend, n, 9033)
                def flag(name):
                    return flags[flags.index('--' + name) + 1]
                self.assertEqual(flag('host'), '127.0.0.1')
                self.assertEqual(flag('device'), dev)
                self.assertEqual(flag('fit'), 'off')
                self.assertEqual(flag('gpu-layers'), 'all')
                self.assertEqual(flag('ctx-size'), '32768')
                self.assertEqual(flag('reasoning-effort'), 'medium')
                self.assertEqual(flag('cache-type-k'), 'f16')
                self.assertEqual(flag('cache-type-v'), 'f16')
                self.assertEqual(flag('spec-type'), 'draft-dflash2' if n else 'none')
                self.assertNotIn('--spec-draft-p-min', flags)
                if n:
                    self.assertEqual(flag('spec-draft-n-max'), str(n))
                    self.assertEqual(flag('spec-draft-ngl'), 'all')
                    self.assertEqual(flag('spec-draft-device'), dev)
                else:
                    self.assertNotIn('--spec-draft-model', flags)

    def test_optional_server_features_have_no_effect_on_the_baseline(self):
        slot = Path('local-slot')
        base = runtime.flags('vulkan', 0, 9000)
        self.assertNotIn('--slot-save-path', base)
        save = runtime.flags('vulkan', 0, 9000, slot_path=slot)
        self.assertEqual(save[save.index('--slot-save-path')+1], str(slot))
        lookup = runtime.flags('vulkan', 0, 9000, lookup=True)
        self.assertIn('ngram-simple', lookup)
        self.assertNotIn('--spec-draft-model', lookup)
        cutoff = runtime.flags('vulkan', 10, 9000, p_min=0.35)
        self.assertEqual(cutoff[cutoff.index('--spec-draft-p-min')+1], '0.35')
        self.assertIn('draft-dflash2', cutoff)
        for n, kwargs in [(5, dict(lookup=True)), (0, dict(p_min=0.3)), (15, dict(p_min=2))]:
            with self.assertRaises(ValueError):
                runtime.flags('vulkan', n, 9000, **kwargs)

    def test_desktop_only_allows_verified_compositor_3d_within_idle_range(self):
        stats = {'other_avg_pct': {'pid_3_x_engtype_3D': 7.6}, 'compositor_pids': [3],
                 'compositor_avg_pct': 7.6}
        measure.guard_gpu(stats)
        for changes in [{'compositor_pids': [5]}, {'compositor_avg_pct': 14.0},
                        {'other_avg_pct': {'pid_3_x_engtype_Compute': 0.25}},
                        {'other_avg_pct': {'pid_8_x_engtype_3D': 2.01}}]:
            with self.assertRaises(RuntimeError):
                measure.guard_gpu({**stats, **changes})

    def test_exclude_fallbacks(self):
        text = example(True)
        placement = measure.check_load(text, 'Vulkan0', 5)
        self.assertEqual(placement['layers'], [(53, 53), (6, 6)])
        for before, after in [('53/53', '52/53'), ('6/6', '5/6'), ('32768', '8192'),
                              ('K (f16)', 'K (q4_0)'), ('Vulkan0 KV', 'CPU KV'),
                              ('Vulkan0', 'ROCm0'), ('14900.00', '4600.00'),
                              ('6/6', '0/0'), ('V (f16)', 'V (q8_0)')]:
            with self.assertRaises(ValueError, msg=after):
                measure.check_load(text.replace(before, after), 'Vulkan0', 5)
        with self.assertRaises(ValueError):
            measure.check_load(text + 'CPU_Mapped model buffer size = 400 MiB', 'Vulkan0', 5)
        with self.assertRaises(ValueError):
            measure.check_load(example(), 'Vulkan0', 10)

    def test_acceptance(self):
        log = 'draft acceptance = 0.75000 (   21 accepted /    28 generated), mean len = 4.00'
        timing = dict(predicted_n=29, draft_n=28, draft_n_accepted=21)
        self.assertEqual(measure.check_acceptance(log, timing, 5), (21, 28))
        for bad in ('', log + log, log.replace('21', '22'), log.replace('750', '790')):
            with self.assertRaises(ValueError):
                measure.check_acceptance(bad, timing, 5)
        with self.assertRaises(ValueError):
            measure.check_acceptance(log, timing, 0)
        with self.assertRaises(ValueError):
            measure.check_acceptance('', {'predicted_n': 512}, 15)

    def test_token_arrays_include_a_single_leading_bos(self):
        self.assertEqual(prompts.start_tokens([7, 8]), [200000, 7, 8])
        self.assertEqual(prompts.start_tokens([200000, 7]), [200000, 7])
        for ids in ([], [7, 200000], [200000, 7, 200000]):
            with self.assertRaises(ValueError):
                prompts.start_tokens(ids)

    def test_short_reply_templates_pin_medium_without_fetching_a_corpus(self):
        def render(_, route, payload):
            if route == '/apply-template':
                self.assertEqual(payload['reasoning_effort'], 'medium')
                return {'prompt': 'Reasoning strength: 32.<|start|>assistant'}
            self.assertEqual(route, '/tokenize')
            self.assertTrue(payload['parse_special'])
            return {'tokens': [1, 2, 3]}

        with patch.object(prompts, 'post', side_effect=render):
            self.assertEqual(prompts.make_prompts(None, short=True),
                             {task: [200000, 1, 2, 3] for task in ('code', 'prose')})
            with self.assertRaises(ValueError):
                prompts.make_prompts(None, short=True, slot=True)

    def test_real_text_and_known_edit(self):
        code, prose = prompts.corpus()
        self.assertGreater(len(set(code.split())), 1000)
        self.assertGreater(len(set(prose.split())), 1000)
        self.assertEqual(prompts.EXPECTED.count('if limit <= 0:'), 1)
        self.assertEqual(prompts.EXPECTED.replace('    if limit <= 0:\n        return []\n', ''),
                         prompts.ORIGINAL)

    def test_ignore_ping_and_empty_events(self):
        events = BytesIO(b': keepalive\n\ndata: {"content":""}\n\n'
                         b'data: {"tokens":[4],"content":"Hello"}\n\n'
                         b'data: {"stop":true,"timings":{"predicted_n":1}}\n')
        with patch('measure.time.perf_counter', return_value=1.25) as timer:
            first, _, text = measure.read_stream(events, 1)
            timer.assert_called_once()
        self.assertEqual((first, text), (250, 'Hello'))
        with self.assertRaises(ValueError):
            measure.read_stream(BytesIO(b'data: {"content":"Hi"}\n'), time.perf_counter())

    def test_cache_replay_from_the_last_sliding_window_checkpoint(self):
        measure.check_reuse(303, 308)
        measure.check_reuse(8191, 8192)
        for cached in (0, 127, 302):
            with self.assertRaises(ValueError):
                measure.check_reuse(cached, 308)

    def test_measurement_parameters(self):
        for task in ['code', 'prose', 'edit', 'follow']:
            body = measure.sample_body(task, [1])
            self.assertEqual(body['seed'], measure.SEED)
            self.assertEqual(body['n_predict'], 512)
            self.assertEqual(body['temperature'], float(task == 'prose'))
            self.assertEqual(body['cache_prompt'], task == 'follow')
            self.assertEqual(body['reasoning_effort'], 'medium')

    def test_reject_cache_on_cold_prompt(self):
        with TemporaryDirectory() as folder:
            log = Path(folder) / 'test.log'
            log.touch()
            def reply(*args):
                log.write_text('prompt eval time = 10.00 ms\n')
                return BytesIO(b'data: {"tokens":[1],"content":"a"}\n'
                               b'data: {"stop":true,"timings":{"prompt_n":1,"predicted_n":1,"cache_n":1}}\n')
            with patch('measure.request', side_effect=reply):
                with self.assertRaisesRegex(ValueError, 'prefix reuse'):
                    measure.measure('', 'code', [1, 2], log, 0, time.monotonic() + 5)

    def test_complete_edit_stream_and_log(self):
        with TemporaryDirectory() as folder:
            log = Path(folder) / 'test.log'
            log.write_text('draft acceptance = 0.90000 (9 accepted / 10 generated)\n')
            def event(fields):
                return b'data: ' + json.dumps(fields).encode() + b'\n\n'
            def reply(base, route, body, timeout):
                self.assertEqual(route, '/completion')
                self.assertEqual(body['prompt'], [1, 2])
                with log.open('a') as f:
                    f.write('prompt eval time = 1.00 ms\n')
                    f.write('draft acceptance = 0.50000 (40 accepted / 80 generated)\n')
                timing = dict(prompt_n=2, cache_n=0, predicted_n=64, draft_n=80,
                              draft_n_accepted=40, prompt_per_second=2000, predicted_per_second=25)
                return BytesIO(event({'content': ' to=user<|message|>', 'tokens': [4]}) +
                               event({'content': prompts.EXPECTED}) +
                               event({'stop': True, 'stop_type': 'eos', 'timings': timing}))
            with patch('measure.request', side_effect=reply):
                row, _ = measure.measure('', 'edit', [1, 2], log, 5, time.monotonic() + 5)
            self.assertTrue(row['exact_edit'])
            self.assertEqual((row['accepted'], row['drafted'], row['tg']), (40, 80, 25))

    def test_gpu_guard(self):
        stats = dict(process_bytes=15000 * measure.MIB, shared_bytes=0,
                     other_avg_pct={}, max_engine_pct=88)
        placement = measure.check_load(example(), 'Vulkan0', 0)
        measure.guard_gpu(stats, placement)
        for change in [dict(shared_bytes=1024 * measure.MIB), dict(max_engine_pct=0),
                       dict(process_bytes=12 * measure.MIB), dict(other_avg_pct={'engtype_Compute': 1})]:
            with self.assertRaises(RuntimeError):
                measure.guard_gpu({**stats, **change}, placement)


if __name__ == '__main__':
    unittest.main()
