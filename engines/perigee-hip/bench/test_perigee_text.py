"""End-to-end tests of the standalone CPU classifier. No model download."""
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from perigee_duel import ENGINE

EXE=Path(os.environ.get('PERIGEE_TEXT_EXE',ENGINE/'bin/perigee_text.exe'))


def valid_crc(data):
    # Independent portable Castagnoli calculation. Exercise the reader's
    # structural checks even when the checksum is consistent.
    crc=0xffffffff
    for byte in data[:-4]:
        crc^=byte
        for _ in range(8):
            crc=(crc>>1)^(0x82f63b78 if crc&1 else 0)
    return data[:-4]+struct.pack('<I',crc^0xffffffff)


def expand_coefficients(data):
    """Decode the compact body independently and reconstruct PGTEXT1."""
    if data[:8]!=b'PGTEXT2\0':
        raise ValueError("expected compressed coefficients")
    c,d=struct.unpack_from('<II',data,8)
    stride=(c+7)//8*8
    header=bytearray(b'PGTEXT1\0'+data[8:16])
    p=16
    for _ in range(c+d-1):
        n=struct.unpack_from('<H',data,p)[0]
        header+=struct.pack('<I',n)+data[p+2:p+2+n]
        p+=2+n
    start=p
    rows=struct.unpack_from('<I',data,p)[0]
    fmt=f'<{d}'+('H' if rows<=65536 else 'I')
    ids=struct.unpack_from(fmt,data,p+4)
    p+=4+struct.calcsize(fmt)
    masks=p+4
    matrix=[]
    scales=[]
    for _ in range(rows):
        scales.append(data[p:p+4])
        p+=4
        a=int.from_bytes(data[p:p+stride//8],'little')
        p+=stride//8
        values=bytearray(stride*4)
        for i in range(c):
            if a&(1<<i):
                values[i*4:i*4+4]=data[p:p+4]
                p+=4
        matrix.append(values)
    if p!=len(data)-4:
        raise ValueError('unexpected file size')
    dense=bytes(header)+b''.join(scales[i] for i in ids)+b''.join(matrix[i] for i in ids)
    return dense,start,masks


@unittest.skipUnless(EXE.is_file(),'Build -Target lexical or set PERIGEE_TEXT_EXE')
class TextTests(unittest.TestCase):
    @staticmethod
    def rows(path,items):
        path.write_text('\n'.join(json.dumps(row,ensure_ascii=False) for row in items),encoding='utf-8')

    def run_cli(self,*args,stdin=None,ok=True):
        result=subprocess.run([EXE,*args],input=stdin,capture_output=True,timeout=20)
        self.assertEqual(result.returncode==0,ok,result.stderr.decode(errors='replace'))
        if ok:
            return [json.loads(row) for row in result.stdout.splitlines()]
        self.assertFalse(result.stdout)
        self.assertTrue(result.stderr)
        return []

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/'local-\u03bb'
        self.root.mkdir()
        self.train=self.root/'train.jsonl'
        self.model=self.root/'model.pgt'
        self.query=self.root/'in.jsonl'
        self.data=[dict(label=label,prompt=t) for label,items in [
            ('supply',['order milk bread eggs','need eggs and milk','need bread']),
            ('calendar',['schedule the meeting','lunch date time','move lunch meeting']),
            ('\u732b',['\u732b\u548c\u72d7','kitten cat','a small kitten'])] for t in items]
        self.rows(self.train,self.data)
        self.rows(self.query,[dict(prompt=r['prompt'],id=f'item {i}') for i,r in enumerate(self.data)])
        fit,=self.run_cli('--fit-labels',self.model,'--batch',self.train)
        self.assertEqual((fit['event'],fit['examples']),('trained',9))
        self.assertEqual(fit['label_names'],['supply','calendar','\u732b'])
        self.assertEqual(valid_crc(self.model.read_bytes()),self.model.read_bytes())

    def test_file_and_parallel(self):
        items=self.data*8
        self.rows(self.query,[dict(prompt=r['prompt']) for r in items])
        results=[]
        for count in ('1','6'):
            out,=self.run_cli('--batch',self.query,'--classifier',self.model,'--scores','--threads',count)
            self.assertEqual(out['answers'],[r['label'] for r in items])
            self.assertEqual(out['ids'],list(range(len(items))))
            for i,row in enumerate(out['raw_scores']):
                self.assertEqual(row.index(max(row)),out['choices'][i])
                best,second,*_=sorted(row,reverse=True)
                self.assertAlmostEqual(best-second,out['margins'][i],places=5)
            results.append(out['raw_scores'])
        self.assertEqual(*results)

    def test_worker_mixed_sizes_and_reuse(self):
        # Cross the serial threshold and reuse thread-local feature counts
        # with different queue shapes and word frequencies on every request.
        requests=[]
        for i,n in enumerate((1,16,17,32,63,64,72,127,513,201,15,19)*4):
            texts=[self.data[(j+i)%9]['prompt']+' bread'*(j%5) for j in range(n)]
            if i%3:
                requests.append(dict(cmd='classify',texts=texts,id=i))
            else:
                requests.append(dict(cmd='batch',jobs=[dict(prompt=x) for x in texts],id=i))
        raw=b''.join(json.dumps(q).encode()+b'\n' for q in requests+[dict(cmd='quit')])
        responses=[]
        for workers in ('1','2','6','12'):
            ready,*events=self.run_cli('--batch-stdio','--classifier',self.model,'--threads',workers,stdin=raw)
            self.assertEqual(ready['event'],'ready')
            self.assertEqual([x['id'] for x in events],list(range(len(requests))))
            for event in events:
                self.assertIn(event['event'],('results','choices'))
                del event['predict_ms']
            responses.append(events)
        self.assertTrue(all(r==responses[0] for r in responses))

    def test_invalid_and_recovery(self):
        texts=['NEED BREAD','lunch meeting','kitten','!!!','a'*4096,'new tokens','\u732b\u548c\u72d7']
        jobs=[dict(prompt=s,id=f'i{n}') for n,s in enumerate(texts)]
        invalid=[
            dict(cmd='batch',jobs=[]),dict(cmd='batch',jobs=[dict(prompt=None)]),
            dict(cmd='batch',jobs=[dict(prompt='ok',label='x')]),
            dict(cmd='batch',jobs=[dict(prompt='a'*4097)]),
            dict(cmd='classify',texts=[1]),dict(cmd='batch',jobs=jobs,id=[]),
            dict(cmd='batch',jobs=[dict(prompt='q',temperature=.9)])]
        orders=[*invalid,dict(id=15,cmd='batch',jobs=jobs),dict(cmd='classify',texts=texts),
                dict(cmd='quit')]
        wire=b'{"cmd":\xff}\n'+('\n'.join(map(json.dumps,orders))+'\n').encode()
        ready,*errors,full,compact=self.run_cli('--classifier',self.model,'--batch-stdio',stdin=wire)
        self.assertEqual(ready['event'],'ready')
        self.assertEqual([v['event'] for v in errors],['error']*(1+len(invalid)))
        self.assertEqual(full['id'],15)
        self.assertEqual(full['ids'],[r['id'] for r in jobs])
        self.assertEqual(full['choices'],compact['choices'])
        self.assertEqual(full['choices'][:3],[0,1,2])
        self.assertEqual(full['choices'][-1],2)

    def test_compact_coefficients_and_legacy_reader(self):
        data=self.model.read_bytes()
        dense,start,mask=expand_coefficients(data)
        self.assertLess(len(data),len(dense)+4)
        legacy=self.root/'old.pgt'
        legacy.write_bytes(valid_crc(dense+bytes(4)))
        def run(path):
            result,=self.run_cli('--classifier',path,'--batch',self.query,'--scores')
            return result['raw_scores'],result['choices'],result['answers']
        self.assertEqual(run(legacy),run(self.model))
        bad=self.root/'bad.pgt'
        for pos,value in [(start,0),(start,2**32-1),(start+4,1),(start+8,2**32-1),
                          (start+6,0),(mask-4,0x7f800000)]:
            bad.write_bytes(valid_crc(data[:pos]+struct.pack('<I',value)+data[pos+4:]))
            self.run_cli('--classifier',bad,'--batch',self.query,ok=False)
        # Nonexistent class in the mask, extra bytes, truncation.
        for changed in (data[:mask]+bytes([data[mask]|128])+data[mask+1:],
                        data[:-4]+b'x'+data[-4:],data[:-5]):
            bad.write_bytes(valid_crc(changed))
            self.run_cli('--classifier',bad,'--batch',self.query,ok=False)

    def test_corruption(self):
        saved=self.model.read_bytes()
        attack=self.root/'invalid.pgt'
        for data in [saved[:-1],saved[:15],saved+b' ',b'Bad magic'+saved[9:],
                     valid_crc(saved[:8]+b'\xff'*8+saved[16:]),
                     valid_crc(saved[:16]+b'\xff'*4+saved[20:]),
                     valid_crc(saved[:18]+b'\xff'+saved[19:]),
                     valid_crc(saved[:-8]+struct.pack('<f',float('nan'))+saved[-4:])]:
            attack.write_bytes(data)
            self.run_cli('--batch',self.query,'--classifier',attack,ok=False)
        self.assertEqual(saved,self.model.read_bytes())

    def test_fit_limits_and_no_overwrite(self):
        saved=self.model.read_bytes()
        self.run_cli('--fit-labels',self.model,'--batch',self.train,ok=False)
        self.assertEqual(saved,self.model.read_bytes())
        other=self.root/'unused.pgt'
        for invalid in [[],self.data[:3],[dict(prompt='ok',label='')]+self.data,
                        [dict(prompt='ok',label=3)]+self.data,
                        [dict(prompt='x'*4097,label='too long')]+self.data,
                        [dict(prompt=str(i),label=str(i)) for i in range(129)]]:
            self.rows(self.train,invalid)
            self.run_cli('--fit-labels',other,'--batch',self.train,ok=False)
            self.assertFalse(other.exists())
        for arg in ('0','65','1.5','9z'):
            self.run_cli('--classifier',self.model,'--batch',self.query,'--threads',arg,ok=False)

    def test_wide_dictionary_index(self):
        # One more distinct row than fits in uint16, plus an alias of
        # the last row. The bias and term 1 must remain separate.
        n=65537
        data=bytearray(struct.pack('<8sII',b'PGTEXT2\0',2,n+1))
        for i in range(n+2):
            name=(b'left' if i==0 else b'right' if i==1 else f'wword{i-1}'.encode())
            data+=struct.pack('<H',len(name))+name
        data+=struct.pack('<I',n)+struct.pack(f'<{n}I',*range(n))+struct.pack('<I',n-1)
        data+=struct.pack('<fB',0,0)
        for i in range(1,n):
            data+=struct.pack('<fBf',i,1 if i==1 else 2,float(i))
        head=self.root/'wide.pgt'
        head.write_bytes(valid_crc(data+bytes(4)))
        self.rows(self.query,[dict(prompt=f'word{i}') for i in (1,n-1,n)])
        result,=self.run_cli('--batch',self.query,'--classifier',head,'--scores')
        self.assertEqual(result['choices'],[0,1,1])
        self.assertEqual(result['raw_scores'],[[1,0],[0,n-1],[0,n-1]])

    def test_high_label_count(self):
        other=self.root/'large.pgt'
        rows=[dict(prompt=f'Example {100+i}',label=f'L{i}') for i in range(128)]
        self.rows(self.train,rows)
        self.rows(self.query,[dict(prompt=t['prompt']) for t in rows])
        self.run_cli('--batch',self.train,'--fit-labels',other)
        result,=self.run_cli('--batch',self.query,'--classifier',other,'--scores')
        self.assertEqual(result['choices'],list(range(128)))
        self.assertEqual([len(r) for r in result['raw_scores']],[128]*128)


if __name__=='__main__':
    unittest.main()
