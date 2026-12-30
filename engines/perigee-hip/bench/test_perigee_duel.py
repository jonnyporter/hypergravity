"""Offline integrity tests for the live benchmark. No model or GPU needed."""
import json
import unittest
from dataclasses import replace

import perigee_duel as d


class Cases(unittest.TestCase):
    def test_control_loading_and_batching(self):
        cmd=d.runtime.flags("rocm-10.0",15,12345,build="b13802",load_mode="none",draft_ubatch=256)
        self.assertEqual(cmd[cmd.index("--load-mode")+1],"none")
        self.assertEqual(cmd[cmd.index("--spec-draft-n-ubatch")+1],"256")
        with self.assertRaises(ValueError):
            d.runtime.flags("rocm-10.0",0,12345,draft_ubatch=512)
        with self.assertRaises(ValueError):
            d.runtime.flags("rocm-10.0",15,12345,load_mode="other")

    def test_edit_is_whole_file(self):
        for task, expected in [('client', d.make_client()[1]), ('edit',d.prompts.EXPECTED)]:
            self.assertEqual(d.grade(task,expected),'exact')
            self.assertEqual(d.grade(task,expected.replace('\n','\r\n')),'exact')
            for wrong in ('', ' ', expected+'X', ' '+expected, expected[:-4], expected+'\n\n'):
                self.assertNotEqual(d.grade(task,wrong),'exact')

    def test_held_out(self):
        self.assertEqual(len(d.perigee_tasks.TASKS),6)
        for name, task in d.perigee_tasks.TASKS.items():
            answer = (task.expected if isinstance(task.expected,str)
                      else json.dumps(task.expected,ensure_ascii=False,indent=2,sort_keys=True))
            self.assertEqual(d.grade(name,answer),'exact')
            for corrupted in (answer+'!',answer.removesuffix('\n')[:-4],answer+'\n\ndone',None):
                self.assertNotEqual(d.grade(name,corrupted),'exact')
        totals = d.perigee_tasks.TASKS['ledger'].expected
        for bad in [dict(totals, east=True),dict(totals, north=float(totals['north'])),dict(totals, west=None)]:
            self.assertEqual(d.grade('ledger',json.dumps(bad)),'wrong')
        duplicate = '{"east":1234,'+json.dumps(totals)[1:]
        self.assertEqual(d.grade('ledger',duplicate),'wrong')
        self.assertEqual(d.grade('patch',d.perigee_tasks.TASKS['patch'].prompt),'wrong')

    def test_no_execution(self):
        self.assertEqual(d.grade('code','def initials(name):\n    raise Exception()'),'syntax+signature')
        self.assertEqual(d.grade('code','def initials(name):'),'syntax-error')
        self.assertEqual(d.grade('code','def other(name): pass'),'wrong-signature')
        self.assertEqual(d.grade('fixed128',None),'capped')

    def test_strict_channels(self):
        decoder = d.MuseDecoder.__new__(d.MuseDecoder)
        decoder.pieces = [b''] * 200024
        decoder.pieces[0:6] = [b' to=self<|message|>',b'not part of the answer',b'<|eom|>',
                               b'<|start|>assistant',b' to=user<|message|>',b'answer']
        self.assertEqual(decoder.answer([0,1,2,3,4,5,200008]),'answer')
        self.assertEqual(decoder.answer([4,5,200001]),'answer')
        for bad in ([0,1,200008], [4,5], [4,5,2,3,4,5,200008], [4,5,200008,5,200008]):
            self.assertIsNone(decoder.answer(bad))

    def test_reject_reuse_partial_or_inconsistent_counts(self):
        out = d.Output([52,200008],True,2,0,10,10,1,1)
        for invalid in (replace(out,cached=1),replace(out,read=1),replace(out,eos=False),
                        replace(out,accepted=2),replace(out,tokens=[1,3],eos=False),
                        replace(out,tokens=[1]*1100),replace(out,decode_ms=0)):
            with self.assertRaises(ValueError):
                d.measure_one(lambda ids,n: invalid,'after','edit',[200000,1],None,{})
        for config,case in [('after-base','edit'),('rocm-base','code'),('after','fixed128')]:
            with self.assertRaises(ValueError):
                d.measure_one(lambda ids,n: out,config,case,[200000,1],None,{})

    def test_rdna_fast_arguments(self):
        self.assertEqual(d.CONTROLS['rdna15'],('rocm-10.0',d.runtime.RDNA,15,'draft'))
        for n in (0,15):
            args=d.runtime.flags('rocm-10.0',n,12345,build=d.runtime.RDNA,ubatch=1024)
            def opt(key):
                return args[args.index(key)+1]
            self.assertEqual(opt('--host'),'127.0.0.1')
            self.assertEqual(opt('--spec-type'),'draft-dflash' if n else 'none')
            self.assertEqual(opt('--ubatch-size'),'1024')
            self.assertEqual('--spec-draft-model' in args,bool(n))
            if n:
                self.assertEqual(opt('--spec-draft-sampling'),'greedy')
                self.assertEqual(opt('--spec-draft-n-ubatch'),'256')
            else:
                self.assertNotIn('--spec-draft-sampling',args)
        env=d.runtime.environment('rocm-10.0',d.runtime.RDNA)
        self.assertEqual(env['GGML_CUDA_NO_PINNED'],'1')
        with self.assertRaises(ValueError):
            d.runtime.server_exe('vulkan',d.runtime.RDNA)

    def test_transform_references(self):
        for key in d.TRANSFORMS:
            prompt,text=d.transform(key)
            self.assertTrue(prompt and text)
            self.assertEqual(d.grade(key,text),'exact')
            self.assertEqual(d.grade(key,text.replace('\n','\r\n')),'exact')
            self.assertEqual(d.grade(key,' '+text),'wrong')
            self.assertEqual(d.grade(key,text[:-8]),'wrong')
        self.assertEqual(d.transform('shipping')[1].splitlines()[-1],'BC-0977')
        self.assertEqual(d.transform('schedule')[1].splitlines()[-1],'64,2575,2600,gold')
        self.assertEqual(d.transform('storage')[1].count('write_timeout = 15'),28)
        self.assertEqual(d.transform('badges')[1].count('INSERT INTO badges'),72)

    def test_identical_inputs(self):
        inputs = {k:[200000,4] for k in d.CLASSIC}
        for k in inputs:
            if k.endswith('8k') or k.endswith('30k'):
                inputs[k] = [200000]+[4]*(8191 if k.endswith('8k') else 30719)
        d.validate_cases(inputs)
        inputs=d.include_rates(inputs,['rate4k'])
        self.assertEqual([len(inputs[k]) for k in d.RATE_INPUTS],[4096,16384])
        d.validate_cases(inputs)
        with self.assertRaises(ValueError):
            d.validate_cases({**inputs,'rate16k':[200000]+[1]*16383})
        for patch in ({'fixed128':[200000,9]}, {'edit':[200000,200000]},
                      {'prose':[True]}, {'client':[200000,-1]}, {'needle30k':[200000]}):
            with self.assertRaises(ValueError):
                d.validate_cases({**inputs,**patch})


if __name__=='__main__':
    unittest.main()
