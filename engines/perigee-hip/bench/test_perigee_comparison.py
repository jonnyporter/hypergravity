"""Offline checks for input identity, the independent grader and launch settings."""
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import carnelian
from perigee_basalt import correct_rows,read_data,setup
from perigee_batch import token_crc,verify_plan


def job(i):
    return dict(id=i, name=f'item_{i}', category=('alpha','beta','gamma','delta')[(i-1)%4],
                value=7*i, active=not i%2, tags=['t1','t2'])


class TestComparison(unittest.TestCase):
    def test_complete(self):
        values=[job(i+1) for i in range(200)]
        data=json.dumps(values)
        self.assertEqual(correct_rows(data),(200,True))
        self.assertEqual(correct_rows(data[:-1]),(200,False))
        self.assertEqual(correct_rows(data+' more'),(200,False))
        self.assertEqual(correct_rows(json.dumps(values+[job(201)])),(200,False))
        self.assertEqual(correct_rows(json.dumps(values[:73])[:-1]+',{'),(73,False))

    def test_not_just_valid_json(self):
        values=[job(i+1) for i in range(200)]
        for bad in (dict(id=True),dict(value=7.),dict(active=0),dict(name='abc'),dict(extra=1)):
            self.assertEqual(correct_rows(json.dumps([{**job(1),**bad}]+values[1:])),(0,False))
        values[1]=dict(reversed(list(job(2).items())))
        self.assertEqual(correct_rows(json.dumps(values)),(1,False))
        self.assertEqual(correct_rows(json.dumps(values).replace('"id": 1','"id": 0,"id": 1',1)),(0,False))

    def test_external_input(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td)/'conv.ids').write_text('1,2,3\n')
            with self.assertRaises(ValueError):
                read_data(Path(td))
        mock={'prefill':[[1],[2]*16384,[3]], 'conv':[[4]],'struct':[[5]],'prose':[[6]]}
        a=setup(mock,11)
        self.assertEqual(a,setup(mock,11))
        self.assertNotEqual(a['pp64'],setup(mock,12)['pp64'])
        self.assertEqual(len(a['pp64']),65542)
        self.assertEqual(len(a['pp16']),16390)
        self.assertEqual(a['conv'],[4])

    def test_token_identity(self):
        self.assertEqual(token_crc([0]*8),0x8a9136aa)
        ids=[[1,2],[3,4]]
        info={'requests':2,'input_crc32c':list(map(token_crc,ids))}
        with patch("perigee_batch.subprocess.run",return_value=SimpleNamespace(stdout=json.dumps(info))):
            verify_plan(['perigee'],{},ids)
            with self.assertRaises((RuntimeError,ValueError,AssertionError)):
                verify_plan(['perigee'],{},[[1,2],[4,3]])


    def test_reverse_pairs_and_hashes(self):
        import perigee_variants as test
        from perigee_archive import check_variants
        from perigee_duel import SEED,append
        from unittest.mock import Mock
        windows=(32,64,128,256,512)
        self.assertEqual(test.settings_for('struct',[0,256,512]),[0,256,512])
        self.assertEqual(test.settings_for('client',[0,256,512]),[256])
        pairs=list(test.schedule(windows,4))
        for (k,a),(n,b) in zip(pairs[::2],pairs[1::2]):
            self.assertEqual(n,k+1)
            self.assertEqual(sorted(a),list(windows))
            self.assertEqual(a,b[::-1])
        call=Mock()
        call.exchange.return_value=dict(tokens=[1,2],read=1,eog=False,kept=0,stopped=False,
                    lookup=1,copies=1,wall_ms=40,decode_ms=20,steps=1)
        serial,ids=test.single(call,dict(ids=[1],limit=2),'struct',64,Mock(answer=lambda _: '[]'))
        self.assertEqual(ids,[[1,2]])
        self.assertEqual(serial['grade'],'wrong')
        self.assertEqual(call.exchange.call_args.args[0]['series_rows'],64)
        call.exchange.return_value=dict(tokens=[[1,2]],ms=30,steps=2,output=2,proposed=0,
                                       accepted=0,paused_rows=0,peak_pages=0)
        cohort,out=test.queue(call,[dict(limit=2)],'sample',0)
        for case in ('private','shared-private'):
            self.assertEqual(test.settings_for(case,[256,512]),[0,1])
            rows,outputs=test.queue(call,[dict(limit=2)],case,1)
            self.assertEqual(rows,cohort)
            self.assertEqual(outputs,out)
            self.assertTrue(call.exchange.call_args.args[0]['lookahead'])
            self.assertEqual(call.exchange.call_args.args[0]['temperature'],.8)
        self.assertEqual(ids,out)
        self.assertEqual(list(cohort),list(serial))
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            meta=dict(seed=SEED,rounds=2,width=16,cases=['struct','sample'],binary='3'*64,
                      windows=windows,input_sha256={'struct':'1'*64,'sample':'2'*64})
            p=root/'variants.csv'
            for case,grid,result in [('struct',windows,serial),('sample',(0,1),cohort)]:
                for rep,order in test.schedule(grid,2):
                    for i,w in enumerate(order):
                        append(p,dict(case=case,rep=rep,slot=i,setting=w,different=0,
                                      output_sha256='4'*64,**result))
            check_variants(root,meta)
            for changes in (dict(batch_pool=4352),dict(telemetry=True),dict(prefill_chunk=123),
                            dict(host_embeddings='False'),dict(context=512),dict(context=1024,prefill_chunk=2048),
                            dict(private_records=0),dict(private_records=True),dict(private_records=73)):
                with self.assertRaises(ValueError):
                    check_variants(root,dict(meta,**changes))
            original=p.read_text()
            p.write_text(original.replace('4'*64,'5'*64,1))
            with self.assertRaises(ValueError):
                check_variants(root,meta)
            p.write_text(original.rsplit('\n',2)[0]+'\n')
            with self.assertRaises(ValueError):
                check_variants(root,meta)

    def test_car_chunk(self):
        args=carnelian.command(Path('car.exe'),'car-base',2048,512)
        self.assertEqual(args[args.index('--prefill-chunk')+1],'512')
