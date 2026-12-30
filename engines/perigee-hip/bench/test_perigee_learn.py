"""Tests for supervised split hygiene and prediction accounting."""
import tempfile
from pathlib import Path
import unittest

import perigee_learn as learn
import perigee_archive as archive
from perigee_duel import append


class LearnTests(unittest.TestCase):
    def test_no_duplicate_leakage(self):
        train=[('A','same'),('A','Same!'),('B','dupe'),('A','dupe'),('B','DUPE'),
               ('A','empty?'),('B','...'),('C','New-York'),('A','What Day?')]
        test=[('A','what day'),('D','New York!')]
        self.assertEqual(set(learn.unique_train(train,test)),{('A','same'),('A','empty?')})

    def test_macro_f1(self):
        labels=learn.LABELS
        count,f1=learn.metrics(labels,labels[1:]+labels[:1])
        self.assertEqual((count,f1),(0,0))
        count,f1=learn.metrics(labels,[labels[0]]*len(labels))
        self.assertEqual(count,1)
        self.assertAlmostEqual(f1,2/7/6)
        with self.assertRaises(AssertionError):
            learn.metrics(labels,['unknown']*len(labels))

    def test_check_route(self):
        # Round up to two reviews, then break ties by input order.
        rows=[dict(lexical_margin=m,reviewed=v,input_tokens=v*4)
              for m,v in ((.2,0),(.1,1),(.1,0),(.05,1))]
        self.assertEqual(learn.check_route(rows,.3),2)
        for fraction in [0,1.1,float('nan'),.25,1]:
            with self.assertRaises(AssertionError):
                learn.check_route(rows,fraction)
        for change in [dict(lexical_margin=float('nan')),dict(input_tokens=1),
                       dict(reviewed=1),dict(lexical_margin=.09)]:
            with self.assertRaises(AssertionError):
                learn.check_route([dict(rows[0],**change),*rows[1:]],.3)

    def test_more_than_64_classes(self):
        names=[f'group-{i}' for i in range(77)]
        self.assertEqual(learn.metrics(names,names,names),(77,1))
        self.assertEqual(learn.metrics(names,names[::-1],names),(1,1/77))
        self.assertFalse(learn.bank_labels(names))
        self.assertFalse(learn.bank_labels([names[0]]*77))
        with self.assertRaises(AssertionError):
            learn.metrics(names[:-1],names[:-1],names)

    def test_independent_scores(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            archive.write_json(root/'settings.json',dict(labels=learn.LABELS,
                train_sha256=learn.TRAIN_SHA,test_sha256=learn.TREC_SHA,training=1536,evaluation=512,
                dev=True,layers=[16],rounds=1))
            append(root/'fit.csv',dict(depth=16,examples=1536,tokens=4096,file_bytes=20000,
                   extract_ms=5500,fit_ms=300,wall_ms=6736))
            key=dict(round=1,depth=16)
            for i in range(512):
                y=learn.LABELS[i%6]
                append(root/'predictions.csv',dict(**key,index=i,expected=y,predicted=y,
                       input_tokens=16,margin=.45,finish_ms=i+2))
            append(root/'learned.csv',dict(**key,count=512,correct=512,macro_f1=1,
                   wall_ms=8200,ready_ms=2000,queue_ms=6100,engine_ms=6000,device_mib=5080,shared=3))
            self.assertEqual(archive.audit(root),514)
            p=root/'predictions.csv'
            p.write_text(p.read_text().replace('ABBR,ABBR','ABBR,ENTY',1))
            with self.assertRaisesRegex(ValueError,'score mismatch'):
                archive.audit(root)


if __name__=='__main__':
    unittest.main()
