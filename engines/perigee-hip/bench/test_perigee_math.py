"""Strict final-line grading for the local GSM8K driver."""
import unittest

from perigee_math import grade, account


class WordProblemTests(unittest.TestCase):
    def test_memory_controls(self):
        import argparse
        import perigee_batch as batch
        from perigee_archive import check_placement
        parser=argparse.ArgumentParser()
        batch.placement_flags(parser)
        opts=parser.parse_args(['--host-embeddings','--perigee-context','2048'])
        opts.configs=['draft8','librocm8b512s']
        self.assertEqual(batch.placement_args(parser,opts),['--host-embeddings','--ctx',2048])
        self.assertEqual(check_placement(vars(opts),math=True),2048)
        for change in [dict(perigee_context=100),dict(host_embeddings=1),dict(configs=['rocm15'])]:
            with self.assertRaises(ValueError):
                check_placement(vars(opts)|change,math=True)
        self.assertIsNone(check_placement(dict(configs=['rocm15']),math=True))

    def test_grade(self):
        for text,truth,g in [('#### 40','40','exact'),('text\n#### -2\n','-2','exact'),
                ('#### 1,012','1012','exact'),('#### 3,1','31','format'),
                ('#### 10\n#### 11','10','wrong'),('#### 10\nmore','10','format'),
                ('value #### 5','5','format'),('#### 4.0','4','format'),('','7','format')]:
            self.assertEqual(grade(dict(answer=text,finish_reason='stop'),truth)[0],g)
        self.assertEqual(grade(dict(answer='#### 40',finish_reason='length'),'40'),('length',''))

    def test_incomplete_or_swapped(self):
        row=dict(id=75,index=0,input_tokens=2,output_tokens=5,elapsed_ms=1,
                 answer='#### 7',finish_reason='stop')
        args=([(dict(id=75,max_tokens=10),'7')],[[1,2]],1)
        self.assertEqual(list(account([row],*args))[0]['grade'],'exact')
        for result in [[],[row,row],[row|dict(id=55)],[row|dict(input_tokens=3)],
                       [row|dict(finish_reason='length')]]:
            with self.assertRaises(AssertionError):
                list(account(result,*args))


if __name__=='__main__':
    unittest.main()
