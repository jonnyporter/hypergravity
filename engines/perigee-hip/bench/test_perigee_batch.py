"""Offline verification of batch tasks, grade rules and launch parameters."""
import json
import unittest

import perigee_batch as batch
import perigee_documents as documents
import runtime


class BatchTests(unittest.TestCase):
    def test_pressure_counters(self):
        from perigee_archive import check_pool_counters
        meta=dict(batch_pool=24576)
        info='[Perigee pool] budget=24576 peak_pages=373 paused_rows=42'
        row=dict(config='batch256',steps='281',active_width='256')
        def check(s):
            check_pool_counters(meta,{**row,**{k:str(v) if v is not None else '' for k,v in s.items()}},256)
        old=batch.pool_counters(info)
        self.assertIsNone(old['scheduled_width'])
        check(old)
        current=batch.pool_counters(info+' scheduled_width=128')
        self.assertEqual(current['scheduled_width'],128)
        check(current)
        for change in (dict(peak_pages=381),dict(peak_pages=0),dict(paused_rows=-1),
                       dict(scheduled_width=0),dict(scheduled_width=130),dict(pool_rows=24575)):
            with self.assertRaises(ValueError):
                check(current|change)
        check(batch.pool_counters('[Perigee pool] budget=0 peak_pages=0 paused_rows=0 scheduled_width=256'))

    def test_token_preparation_is_cpu_only(self):
        args=runtime.tokenizer_flags(22222)
        for flag,value in (('--host','127.0.0.1'),('--port','22222'),('--device','none'),
                           ('--gpu-layers','0'),('--load-mode','mmap')):
            self.assertEqual(args[args.index(flag)+1],value)
        self.assertTrue({'--offline','--no-webui','--no-kv-offload','--no-op-offload',
                         '--no-repack','--no-warmup','--jinja'}.issubset(args))
        self.assertNotIn('--override-tensor',args)
        timed=runtime.flags('rocm-10.0',0,22222)
        self.assertEqual(timed[timed.index('--gpu-layers')+1],'all')
        self.assertNotIn('--no-warmup',timed)

    def test_reverse_changes_only_submission_order(self):
        for kind in batch.CASES:
            doc,jobs=batch.cases(kind,16,123)
            changed,other=batch.cases(kind,16,123,reverse=True)
            self.assertEqual((doc,jobs),(changed,other[::-1]))

    def test_distinct_requests_and_out_of_order_arrival(self):
        for kind in batch.CASES:
            header,jobs=batch.cases(kind,32,42)
            self.assertEqual(len(set(job['id'] for job,_ in jobs)),32)
            self.assertEqual(bool(header),kind=='shared')
            rows=[]
            for i,(job,expected) in enumerate(jobs):
                text=json.dumps(expected) if isinstance(expected,dict) else expected
                rows.append(dict(index=i,id=job['id'],answer=text or '',input_tokens=100,
                                 output_tokens=110 if text else 128,elapsed_ms=10,
                                 finish_reason='stop' if text else 'length'))
            checked=batch.queue_results(jobs,rows[::-1],11)
            self.assertTrue(all(r['grade'] in ('exact','fixed') and not r['other_ticket'] for r in checked))
            with self.assertRaises(AssertionError):
                batch.queue_results(jobs,rows[1:]+rows[-1:],11)
            with self.assertRaises(AssertionError):
                batch.queue_results(jobs,rows[:-1],11)
            if kind!='fixed':
                rows[5]['answer']=rows[4]['answer']
                wrong=batch.queue_results(jobs,rows,11)[5]
                self.assertEqual(wrong['grade'],'wrong')
                self.assertTrue(wrong['other_ticket'])
                rows[4]['finish_reason']='length'
                with self.assertRaises(AssertionError):
                    batch.queue_results(jobs,rows,11)

    def test_uneven_lengths(self):
        header,jobs=batch.cases('mixed',64,42)
        self.assertFalse(header)
        prompts=[job['prompt'] for job,_ in jobs]
        self.assertEqual(sum(p.count('Dispatch ')==112 for p in prompts),4)
        self.assertGreater(len({len(p) for p in prompts}),12)
        for job,expected in jobs:
            self.assertIn(expected,job['prompt'])
            self.assertEqual(job['prompt'].count('TK-'),1)

    def test_interleaved_folders_need_the_right_version(self):
        header,rows=batch.cases('folders',19,42)
        self.assertEqual(header,'')
        documents={}
        for i,(job,code) in enumerate(rows):
            doc,q=job["prompt"].split("\n\nWhich release ticket")
            self.assertEqual(doc,documents.setdefault(i%4,doc))
            zone=101+i//4
            self.assertIn(f"assigned to zone {zone}?",q)
            self.assertIn(f"Zone {zone} has release ticket {code}.",doc)
            self.assertTrue(doc.startswith(f"Building {1+i%4}."))
            self.assertEqual(doc.count("Dispatch "),96)
            self.assertNotIn(code,q)
        self.assertEqual(len(set(documents.values())),4)
        for i,(_,code) in enumerate(rows):
            self.assertEqual([k for k,d in documents.items() if code in d],[i%4])

    def test_grading(self):
        expected=dict(ticket='TK-123456',units=21,route='garden')
        for s in ['21.0','"21"','21,"units":21','true']:
            raw='{"units":'+s+',"ticket":"TK-123456","route":"garden"}'
            self.assertEqual(batch.grade(dict(finish_reason='stop',answer=raw),expected),'wrong')
        self.assertEqual(batch.grade(dict(finish_reason='length',answer='TK-123456'),'TK-123456'),'incomplete')
        self.assertEqual(batch.grade(dict(finish_reason='stop',answer='TK-123456.'),'TK-123456'),'wrong')
        self.assertEqual(batch.grade(dict(finish_reason='length',output_tokens=127),None),'short')

    def test_document_change(self):
        for n in (16,320,1050):
            rows=documents.tasks(n)
            self.assertEqual(rows['build'][:3],rows['retry'][:3])
            self.assertEqual(rows['ask'][0],rows['build'][0])
            self.assertEqual(rows['edit'][1],rows['ask'][1])
            self.assertNotEqual(rows['edit'][2],rows['ask'][2])
            self.assertEqual(rows['edit'][:3],rows['cold_edit'][:3])

    def test_slot_count_and_budget(self):
        args=runtime.flags('rocm-10.0',0,5000,parallel=16,context=32768)
        self.assertEqual(args[args.index('--parallel')+1],'16')
        self.assertEqual(args[args.index('--ctx-size')+1],'32768')
        for w,n in [(0,1024),(16,3000),(65,131072)]:
            with self.assertRaises(ValueError):
                runtime.flags('rocm-10.0',0,5000,parallel=w,context=n)


if __name__=='__main__':
    unittest.main()
