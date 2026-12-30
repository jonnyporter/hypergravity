"""Protocol and placement checks for the optional b13741 control."""
import unittest

import llama_headers
import llama_native as native
from perigee_duel import EOG


class NativeTests(unittest.TestCase):
    def test_config(self):
        self.assertEqual(native.config('libvk32b256s'),('vulkan',32,256,True))
        self.assertEqual(native.config('librocm8b512'),('rocm-10.0',8,512,False))
        self.assertEqual(native.config('librocm2b512s'),('rocm-10.0',2,512,True))
        self.assertEqual(native.config('libvk4b128'),('vulkan',4,128,False))
        self.assertFalse(any(c.endswith('s') for c in native.LABEL_CONFIGS))
        with self.assertRaises(AssertionError):
            native.config('librocm64b513')
        with self.assertRaises(ValueError):
            llama_headers.check('llama.h',b'wrong revision')

    def test_payload(self):
        p=native.payload([[77,83,45],[77,78]],[1,1],[1,7])
        self.assertEqual(p,b'2 2 1 7 1 3 77 83 45 1 2 77 78\n')
        with self.assertRaises(ValueError):
            native.payload([[4]],[],[])

    def test_log(self):
        log=('using device ROCm0 (AMD Radeon RX 7900 XTX)\noffloaded 53/53 layers to GPU\n'
             'ROCm0 model buffer size = 14225.66 MiB\n'+
             'ROCm0 KV buffer size = 26.00 MiB\nK (f16): 13.00 MiB, V (f16): 13.00 MiB\n'*2+
             'llama_context: n_ctx = 2048\nllama_context: n_seq_max = 64\n'
             'llama_context: n_batch = 512\nllama_context: n_ubatch = 512\n'
             'llama_context: flash_attn = enabled\nllama_context: kv_unified = true\n')
        native.check_log(log,'ROCm0',64,512,2048)
        for a,b in [('V (f16)','V (q8_0)'),('ROCm0 KV','CPU KV'),('53/53','52/53'),
                    ('n_batch = 512','n_batch = 5120'),('enabled','disabled'),('true','false')]:
            with self.assertRaises(AssertionError):
                native.check_log(log.replace(a,b,1),'ROCm0',64,512,2048)

    def test_outputs(self):
        ids=[[5,7,8],[5,7,9]]
        jobs=[(dict(id=i,max_tokens=2),None) for i in range(2)]
        def check(choices=None,**edits):
            info=dict(queue_ms=10,ready_ms=20,width=2,shared=2,steps=2,
                      tokens=[[12],[25]],finished=[5,9])
            info.update(edits)
            return native.rows(info,ids,jobs,16,32,choices=choices,
                               decoder=type('Fixture',(),dict(answer=lambda _,x:'ok'))())[0]
        letters={12:'A',25:'B'}
        self.assertEqual([r['answer'] for r in check(letters)],['A','B'])
        for fail in (dict(shared=3),dict(shared=1),dict(steps=0),dict(queue_ms=16),
                     dict(finished=[1,100]),dict(tokens=[[12],[13]]),dict(width=16)):
            with self.assertRaises(AssertionError):
                check(letters,**fail)
        eos=next(iter(EOG))
        res=check(tokens=[[12,eos],[65,9]])
        self.assertEqual([(r['finish_reason'],r['answer']) for r in res],[('stop','ok'),('length','')])
        with self.assertRaises(AssertionError):
            check(tokens=[[eos,3],[12,eos]])


if __name__=='__main__':
    unittest.main()
