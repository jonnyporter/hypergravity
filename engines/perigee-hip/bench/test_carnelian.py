"""Check the upstream Carnelian protocol independently of a GPU."""
from unittest import TestCase

import carnelian as car


class ControlTests(TestCase):
    def test_yield_behavior(self):
        from unittest.mock import patch
        with patch.object(car.runtime,'environment',side_effect=lambda _:{}):
            for width in (4,8,16,32,64):
                for prefix,value in (('carbatch','1'),('carbulk','0')):
                    config=prefix+str(width)
                    self.assertEqual(car.BATCH[config],width)
                    self.assertEqual(car.batch_environment(config)['GLIMMER_PREFILL_YIELD_STEPS'],value)
            with self.assertRaises(ValueError):
                car.batch_environment('car15')

    def test_launch(self):
        args=car.command('engine','car-base',32768)
        self.assertNotIn('--draft',args)
        self.assertEqual(args[args.index('--suffix')+1],'0')
        args=car.command('engine','car15',32768)
        self.assertIn('--serve-stdio',args)
        self.assertEqual(args[args.index('--draft-k')+1],'15')
        self.assertEqual(args[args.index('--suffix')+1],'1')

    def test_placement(self):
        log=('[glimmer] ready: arch=rdna3 kv_global=fp16 kv_swa=fp16 ctx=32768 parallel=1 '
             'chunk=512 swa_ring=2560 draft=1(host_sel=0,ring=2560) suffix=1 fp8_pf=0 '
             'nvfp4_pf=0 gpu_emb=1 cpu_ffn=0/0 paged_pages=0\nrank 0 device bytes 18000000000 (16.8 GiB)\n')
        car.check_log(log,'car15',32768,512)
        for token in ['fp16','32768','cpu_ffn','draft=1','512','host_sel=0','rdna3','suffix=1','18000000000']:
            with self.assertRaises(ValueError):
                car.check_log(log.replace(token,'1'),'car15',32768,512)

    def test_continuous_batch(self):
        from io import StringIO
        from types import SimpleNamespace
        wire=('PP 2 2 4 500\nT 1\nDONE 1 2 4 0 continue 0 0 0\nBADM 0 1\n'
              'BT 0 3\nT 5\nDONE 1 2 4 0 continue 0 0 0\nBADM 1 1\n'
              'BT 0 10\nBDONE 0 3 stop 2\nBT 1 6\nBT 1 7\nBDONE 1 3 length 4\n'
              'RESUME 1\nT 10\nDONE 1 2 3 0 stop 0 0 1\nBADM 0 0\n')
        def parse(data):
            proc=SimpleNamespace(stdin=StringIO(),stdout=StringIO(data))
            jobs=[(dict(max_tokens=3,seed=i),None) for i in range(3)]
            result=car.collect(proc,[[1,2],[1,3],[1,4]],jobs,2,{10},lambda:13)
            self.assertEqual(proc.stdin.getvalue().count('BGEN'),3)
            return result
        ids,done,cached=parse(wire)
        self.assertEqual(ids,[[1,3,10],[5,6,7],[10]])
        self.assertEqual([status for status,_ in done],['stop','length','stop'])
        self.assertEqual(cached,[0,0,1])
        for start,end in [('BADM 0 1','BADM 1 1'),('T 5','T 10'),('stop 2','length 2'),
                          ('RESUME 1','RESUME 2'),('DONE 1 2','DONE 1 3'),('BDONE 0 3','BDONE 0 2')]:
            with self.assertRaises(ValueError):
                parse(wire.replace(start,end,1))

    def test_decode(self):
        def parse(**changes):
            r=dict(ids=[4,5,27],rounds=2,n=4096,cached_tokens=0,pp_s=2.51,setup_s=.01,
                   seconds=.01,wall_s=2.53,tok_s=200)
            return car.decode({**r,**changes},4096,16,False,{27})
        result=parse()
        self.assertTrue(result["eos"])
        self.assertAlmostEqual(result["prompt_ms"],2520)
        self.assertAlmostEqual(result["decode_ms"],10)
        for patch in [dict(ids=[4,27,27]),dict(ids=[4,5,6]),dict(ids=[4,200001]),
                      dict(rounds=4),dict(n=4097),dict(tok_s=300),dict(cached_tokens=2),
                      dict(seconds=-1),dict(wall_s=float('inf'))]:
            with self.assertRaises(ValueError):
                parse(**patch)
