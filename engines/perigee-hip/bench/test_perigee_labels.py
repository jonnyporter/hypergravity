"""Synthetic classification scores and input controls."""
import unittest

import perigee_labels as l


class LabelTests(unittest.TestCase):
    def test_scoring(self):
        labels=['first','second']
        row=dict(output_tokens=0,input_tokens=4,answer='second',finish_reason='choice',
                 choice=1,scores=[.25,.75],elapsed_ms=.6,index=0,id=0)
        self.assertEqual(l.direct_answer(row,labels),'B')
        for bad in [dict(scores=[.3,.3]),dict(scores=[-1,2]),dict(scores=[1.,float('nan')]),
                    dict(choice=2),dict(answer='first'),dict(choice=False),dict(output_tokens=1),
                    dict(scores=[.8,.2]),dict(finish_reason='stop')]:
            with self.assertRaises(AssertionError):
                l.direct_answer(row|bad,labels)
        jobs=[('test','second','fr')]
        self.assertEqual(l.grade([row],labels,jobs,'direct',1)[0]['correct'],1)
        for answer,stop,ok in [('B','stop',1),('A','stop',0),(' B.','stop',0),('B','length',0)]:
            r=dict(row,answer=answer,finish_reason=stop)
            self.assertEqual(l.grade([r],labels,jobs,'generate',1)[0]['correct'],ok)
        with self.assertRaises(AssertionError):
            l.grade([dict(row,id=1)],labels,jobs,'direct',1)

    def test_review(self):
        labels=['dog','cat']
        row=dict(output_tokens=37,input_tokens=12,review_input_tokens=9,answer='dog',
                 choice=0,scores=[.35,.65],reviewed=True,initial_choice=1,finish_reason='choice')
        self.assertEqual(l.review_answer(row,labels),'A')
        self.assertEqual(l.review_answer(row|dict(finish_reason='length',choice=-1,answer=''),labels),'')
        fast=row|dict(reviewed=False,scores=[.85,.15],initial_choice=0,output_tokens=0)
        self.assertEqual(l.review_answer(fast,labels),'A')
        for bad in [dict(initial_choice=0),dict(answer='cat'),dict(reviewed=False),
                    dict(review_input_tokens=8),dict(scores=[.1,.9]),dict(output_tokens=0),
                    dict(finish_reason='invalid')]:
            with self.assertRaises(AssertionError):
                l.review_answer(row|bad,labels)

    def test_inputs_and_order(self):
        labels,entries=l.tickets()
        self.assertEqual((len(labels),len(entries)),(8,96))
        for name in labels:
            self.assertEqual(sum(y==name for _,y,_ in entries),12)
        for order in (labels,labels[::-1]):
            g=l.jobs_for(order,entries)
            d=l.jobs_for(order,entries,True)
            for (gen,y),(direct,z) in zip(g,d,strict=True):
                self.assertEqual(y,z)
                self.assertEqual(gen['id'],direct['id'])
                self.assertEqual(gen['prompt'],l.question(order,direct['prompt']))
        self.assertTrue(l.question(labels,'a\nb').endswith('"a\\nb"'))


if __name__=='__main__':
    unittest.main()
