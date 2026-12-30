"""CPU checks for voting, including deliberate split votes and fabricated bad output."""
import unittest
from unittest.mock import patch

from perigee_vote import vote


class VoteTest(unittest.TestCase):
    def test_exact_or_structured(self):
        def normalize(text,kind='integer',why='stop'):
            return vote.normalize(dict(answer=text,finish_reason=why),kind)
        self.assertEqual('word',normalize(' word\n','exact'))
        self.assertEqual('',normalize('word','exact','length'))
        self.assertEqual('7006',normalize('this\n #### 7,006 '))
        self.assertEqual('',normalize('#### 1\nor not'))
        self.assertEqual('',normalize('#### 10.00'))
        self.assertEqual('',normalize('#### 5',why='empty'))
        self.assertEqual('{"a":[1,true,null],"b":-0.50}',
                         normalize('  {"b":-0.50, "a": [1, true ,null]}','json'))
        for text in ('{"a":0,"a":0}','[Infinity]','[NaN]','{','[1] text','"ok"','12','["\\udcff"]'):
            self.assertEqual('',normalize(text,'json'))
        self.assertNotEqual(normalize('[1.000000000000000001]','json'),normalize('[1.0]','json'))

    def test_strict_majority(self):
        def choose(s,majority):
            return vote.choose([dict(key=c.strip()) for c in s],majority)
        self.assertEqual(choose('abb',False),(1,2))
        self.assertEqual(choose('abb',True),(1,2))
        self.assertEqual(choose(' ab',True),(None,1))
        self.assertEqual(choose('abc',False),(0,1))
        self.assertEqual(choose('   ',False),(None,0))
        self.assertEqual(choose('a  ',True),(None,1))
        for policy in [dict(top_k=99),dict(seed=-1),dict(fraction=-.1),dict(fraction=1.01),
                       dict(temperature=float('nan')),dict(samples=4),dict(samples=15)]:
            with self.assertRaises(ValueError):
                vote.Policy(**policy)

    def test_stepped(self):
        jobs=[dict(prompt='test',id=str(i),max_tokens=10) for i in range(4)]
        candidates=['ABBCD','ABBBC','ZXXXX','DFDDD']
        seen=[]
        def run(order):
            self.assertEqual(order['temperature'],0 if order['id']==1 else .6)
            items=[]
            for j,job in enumerate(order['jobs']):
                seen.append(job)
                i,a=divmod(job['id'],16)
                text=candidates[i][a]
                items.append(dict(index=j,id=job['id'],input_tokens=100,output_tokens=10,
                      finish_reason='length' if i==2 and not a else 'stop',answer=text,
                      mean_nll=[.9,.5,.1,.2][i],mean_entropy=.25,max_entropy=1,below_half=0))
            return items
        rows=vote.vote(jobs,vote.Policy(samples=5,fraction=.75),run)
        # Invalid then high-surprise greedy answers are revisited first.
        self.assertEqual([r['key'] for r in rows],['B','B','X','D'])
        self.assertEqual([r['matching'] for r in rows],[2,3,4,1])
        self.assertEqual([r['valid'] for r in rows],[5,5,4,1])
        self.assertEqual([r['samples'] for r in rows],[5,5,5,1])
        self.assertEqual(len(set(j['seed'] for j in seen[4:])),12)
        self.assertEqual([r['id'] for r in rows],list('0123'))
        self.assertEqual([r['output_tokens'] for r in rows],[50,50,50,10])
        rows=vote.vote(jobs,vote.Policy(samples=5,fraction=.75,majority=True),run)
        self.assertEqual(rows[0]['finish_reason'],'abstain')
        self.assertEqual(rows[0]['answer'],'')
        self.assertEqual(rows[0]['selected'],None)
        self.assertEqual(rows[0]['matching'],2)
        rows=vote.vote(jobs,vote.Policy(samples=1),run)
        self.assertEqual([r['samples'] for r in rows],[1]*4)
        self.assertEqual([r['key'] for r in rows],['A','A','','D'])

    def test_batch_boundaries(self):
        jobs=[dict(prompt='test',max_tokens=50) for _ in range(13)]
        counter=[]
        def run(order):
            counter.extend(q['id'] for q in order['jobs'])
            return [dict(index=i,id=q['id'],input_tokens=1,output_tokens=3,answer='7',finish_reason='stop',
                         mean_nll=0,mean_entropy=0,max_entropy=0,below_half=0) for i,q in enumerate(order['jobs'])]
        with patch.object(vote,'MAX_JOBS',3):
            result=vote.vote(jobs,vote.Policy(samples=9),run)
        self.assertEqual(len(counter),len(set(counter)))
        self.assertEqual(len(counter),39)
        self.assertTrue(all(r['samples']==3 and r['matching']==3 for r in result))
        with patch.object(vote,'MAX_WIRE',350):
            parts=list(vote.groups([dict(s='a'*20)]*8))
            self.assertEqual(sum(map(len,parts)),8)
            self.assertGreater(len(parts),1)
            with self.assertRaises(ValueError):
                list(vote.groups([dict(s='b'*100)]))

    def test_rejection(self):
        valid=dict(prompt='x',max_tokens=1)
        for item in [{},1,valid|{'label':'x'},valid|{'max_tokens':True},valid|{'id':[]},valid|{'prompt':'\0'}]:
            with self.assertRaises(ValueError):
                vote.vote([item],vote.Policy(),self.fail)
        with self.assertRaises(RuntimeError):
            vote.vote([valid],vote.Policy(),lambda order:[dict(index=1,id=5)])
        self.assertLess(vote.job_seed(2**63-1,30000,6),2**63)
        with self.assertRaises(ValueError):
            vote.strict_json('{"prompt":1,"prompt":2}')
        with self.assertRaises(ValueError):
            vote.strict_json('[1e400]')


if __name__=='__main__':
    unittest.main()
