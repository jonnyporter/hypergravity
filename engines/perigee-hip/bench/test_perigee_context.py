"""Offline checks for prompt construction and scoring arithmetic."""
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import perigee_context as c
from perigee_fidelity import compare, positions, probability_row, external_summary


class ContextTests(unittest.TestCase):
    def test_three_keys_shared_prefix(self):
        decoder = SimpleNamespace(pieces={i: bytes([i]) for i in range(128)})

        def encode(text, chat, special):
            return list(text.encode('ascii'))

        for n in (1024,8192,30720):
            questions, positions = c.inventory(encode,decoder,n)
            self.assertEqual(positions,sorted(positions))
            for key,ids in questions.items():
                self.assertEqual(len(ids),n)
                self.assertEqual(ids[0],200000)
                self.assertEqual(ids[:-100],questions['A'][:-100])
                s = bytes(ids[1:]).decode()
                self.assertIn('zone '+key+' specify?',s)
                for v in c.KEYS.values():
                    self.assertEqual(s.count(v),1)
                for pos in positions:
                    self.assertTrue(s[pos-1:].startswith('\n\nInventory note'))
        with self.assertRaises(ValueError):
            c.inventory(encode,decoder,5)

    def test_change_answer_is_length_preserving(self):
        pieces = {i: bytes([i]) for i in range(128)} | {300: b'456', 301: b'457'}
        decoder = SimpleNamespace(pieces=pieces)

        def encode(text, chat, special):
            if text=='457':
                return [301]
            return list(text.encode('ascii'))

        q, p = c.inventory(encode,decoder,8192)
        q['B'][-919] = 300
        original = q['B'].copy()
        tail, middle = c.edit_examples(encode,decoder,q,p)
        self.assertEqual(original,q['B'])
        self.assertEqual(tail[2][-919],301)
        self.assertEqual(tail[3],c.KEYS['B'])
        for item in (tail,middle):
            self.assertEqual(len(item[2]),8192)
            self.assertEqual(item[2][:item[4]],original[:item[4]])
            self.assertNotEqual(item[2][item[4]],original[item[4]])
        message = b''.join(pieces[i] for i in middle[2][1:]).decode()
        self.assertEqual(message.count(c.UPDATED),1)
        self.assertNotIn(c.KEYS['B'],message)

    def test_memory_changes(self):
        self.assertFalse(list(c.memory_changes([],7,0,1,2)))
        def sample(when,local,adapter):
            return (when,dict(local={"pid_7_L":local*c.MIB,"pid_70_L":90*c.MIB},
                              shared={"pid_7_L":2*c.MIB},adapter={"all":adapter*c.MIB}))
        samples=[sample(i,900 if i<6 else 800,1400 if i==3 else 1200) for i in range(12)]
        rows=list(c.memory_changes(samples,7,.2,8.2,10.5))
        self.assertEqual([r['elapsed_ms'] for r in rows],[800,2800,4800,5800,7800,8800,9800])
        self.assertEqual([r['phase'] for r in rows],['reading']*5+['generation']*2)
        self.assertEqual(max(r['dedicated_mib'] for r in rows),900)
        self.assertEqual(max(r['adapter_mib'] for r in rows),1400)
        self.assertTrue(all(r['shared_mib']==2 for r in rows))

    def test_resume_checks_exact_input(self):
        with tempfile.TemporaryDirectory() as td:
            folder=Path(td)
            ids=[1,2,3]
            with self.assertRaisesRegex(ValueError,'No trial.pkv'):
                c.validate_checkpoint(folder,len(ids),'q4',ids)
            (folder/'trial.pkv').touch()
            row=dict(question='end',prompt=3,input_sha256=c.prompts.fingerprint(ids),cache='q4')
            c.append(folder/'retrieval.csv',row)
            c.validate_checkpoint(folder,len(ids),'q4',ids)
            for n,bits,data in ((3,'q6',ids),(2,'q4',ids),(3,'q4',[1,2,0])):
                with self.assertRaisesRegex(ValueError,'changed'):
                    c.validate_checkpoint(folder,n,bits,data)
            c.append(folder/'retrieval.csv',row)
            with self.assertRaisesRegex(ValueError,'changed'):
                c.validate_checkpoint(folder,3,'q4',ids)

    def test_external_positions_cover_both_ends(self):
        self.assertEqual(list(positions(7,0)),list(range(7)))
        self.assertEqual(list(positions(7,3)),[0,3,6])
        self.assertEqual(list(positions(7,1)),[0])
        for n in range(1,64):
            for limit in range(2,65):
                p = list(positions(n,limit))
                self.assertEqual(p,sorted(set(p)))
                self.assertEqual((p[0],p[-1],len(p)),(0,n-1,min(n,limit)))

    def test_external_rejects_invalid_scores_and_counts_missing_labels(self):
        row = dict(id=2,top_logprobs=[dict(id=2,logprob=-.7),dict(id=5,logprob=-1.1)])
        r = dict(tokens=[2],timings=dict(cache_n=11,prompt_n=6,predicted_n=1),
                 completion_probabilities=[row])
        ref = probability_row(r,17)
        report = external_summary([(2,*ref),(5,*ref),(7,*ref)])
        self.assertEqual(report['outside_top16'],1)
        self.assertAlmostEqual(report['top1_agreement'],1/3)
        self.assertAlmostEqual(report['mean_known_gap'],.2)
        self.assertAlmostEqual(report['max_known_gap'],.4)
        with self.assertRaises(ValueError):
            probability_row(r,18)
        with self.assertRaises(ValueError):
            probability_row(dict(r,truncated=True),17)
        for val in (float('nan'),-.5,.9):
            row['top_logprobs'][1]['logprob'] = val
            with self.assertRaises(ValueError):
                probability_row(r,17)

    def test_fidelity_scores_only_completion_labels(self):
        ids = [1,2,3]
        tokens = [5,6,7,8]
        s = dict(top1=[2,3,5,1,1,8],gap=[4,7,0,.25,0,0],nll=[4,7,.4,.9,.8,.4])
        row = compare(ids,tokens,s)
        self.assertEqual(row['same_top1'],2)
        self.assertEqual(row['tied_other'],1)
        self.assertEqual(row['above_0_1'],1)
        self.assertEqual(row['above_1'],0)
        self.assertEqual(row['mean_gap'],.25/4)
        self.assertEqual(row['max_gap'],.25)
        for bad in (dict(top1=[1]),dict(gap=[.1]*6),dict(nll=[0]*6),dict(nll=[math.nan]*6)):
            with self.assertRaises(ValueError):
                compare(ids,tokens,s|bad)

    def test_depth_segments_count_each_label_once(self):
        tokens = [200000]+list(range(1,130048))
        ref = dict(nll=[.1]*(len(tokens)-1),top1=tokens[1:])
        altered = dict(nll=ref['nll'].copy(),top1=ref['top1'].copy())
        altered['top1'][32767] = 1
        rows = list(c.depth_scores(tokens,altered,ref))
        self.assertEqual(sum(r['scored'] for r in rows[1:]),129792)
        self.assertEqual(rows[0]['scored'],129792)
        self.assertEqual(rows[1]['next_token_accuracy'],1.)
        self.assertEqual(rows[2]['next_token_accuracy'],1.-1/32768)
        self.assertEqual(rows[2]['first'],32769)
        self.assertAlmostEqual(rows[0]['top1_agreement'],1.-1/129792)
        self.assertEqual(rows[-1]['last'],len(tokens))

    def test_conditioning_and_denominator(self):
        ref = dict(nll=[99.]*255+[math.log(2)]*4,top1=[8]*259)
        test = dict(nll=[0.]*255+[math.log(4)]*4,top1=[8]*258+[7])
        row = c.compare_predictions([7]*259,test,ref)
        self.assertEqual(row['scored'],4)
        self.assertEqual(row['top1_agreement'],.75)
        self.assertEqual(row['next_token_accuracy'],.25)
        self.assertAlmostEqual(row['relative_ppl'],2)
        self.assertAlmostEqual(row['perplexity'],4)
        for invalid in ([1],[-.1]*259,[math.inf]*259,[math.nan]*259):
            with self.assertRaises(ValueError):
                c.compare_predictions([1]*259,dict(test,nll=invalid),ref)
        with self.assertRaises(ValueError):
            c.compare_predictions([1]*259,dict(test,top1=[202048]*259),ref)


if __name__ == '__main__':
    unittest.main()
