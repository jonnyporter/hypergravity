"""Check linked evidence, section reuse and large repeated batches."""
import hashlib
from pathlib import Path
import tempfile
from unittest import TestCase

import perigee_archive as archive
from perigee_batch import cases
from perigee_context import KEYS,UPDATED
from perigee_duel import append
from perigee_links import chains,questions


class StudyTests(TestCase):
    def test_sampling_pair_inputs_and_rates(self):
        import perigee_sampling as s
        order=list(s.schedule(2))
        half=len(order)//2
        self.assertEqual(order[0][1],order[half][1])
        self.assertEqual(order[0][-1],order[half+2][-1])
        self.assertNotEqual(order[0][3],order[half][3])
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            meta=dict(rounds=2,seed=s.BASE_SEED,binary="d"*64,top_k=20,top_p=.95,limit=s.LIMIT,
                      prompt_sha256=s.fingerprint(s.PROMPTS),options=s.OPTIONS)
            path=p/"sampling.csv"
            for rep,idx,kind,seed,temp,mode in order:
                append(path,dict(rep=rep,idx=idx,kind=kind,seed=seed,temperature=temp,mode=mode,
                                 prompt=118,input_sha256="e"*64,output=301,output_sha256="c"*64,
                                 steps=100,accepted=200,proposed=1500,eog=1,decode_ms=2000,
                                 wall_ms=2110,decode_tps=150.0))
            archive.check_sampling(p,meta)
            limits=dict(context=8192, telemetry=False, host_embeddings=True, prefill_chunk=1024)
            archive.check_sampling(p,dict(meta,**limits))
            for invalid in (dict(context=200),dict(telemetry=True),dict(reserve_mib=100),
                            dict(host_embeddings=1),dict(prefill_chunk=123)):
                with self.assertRaises(ValueError):
                    archive.check_sampling(p,meta|limits|invalid)
            text=path.read_text()
            for good,bad in [("e"*64,"a"*64),("150.0","153.0"),("coupled","cdf"),(",118,",",32767,")]:
                path.write_text(text.replace(good,bad,1))
                with self.assertRaises(ValueError):
                    archive.check_sampling(p,meta)

    def test_sections_must_restore_correct_version(self):
        with tempfile.TemporaryDirectory() as td:
            folder=Path(td)
            meta=dict(lengths=[8192],rounds=1,tail=20,insert=False,rebuild=True)
            for index,event in enumerate(['cold','unchanged','begin','end','change_key','rebuilt_key','undo_key']):
                changed=event in ('change_key','rebuilt_key')
                zone=dict(begin='A',end='C').get(event,'B')
                digest=('a' if changed else 'b')*64
                prefix='f'*64 if changed else 'e'*64
                crc=51 if changed else 50
                base=dict(length=8192,round=1,event=event,prefix_sha256=prefix)
                save=build=0
                if event not in ('begin','end'):
                    fresh=int(event in ('cold','rebuilt_key'))
                    n=8172 if fresh else 0 if event=='unchanged' else 4096
                    save=21
                    build=100
                    append(folder/'sections.csv',dict(**base,fresh=fresh,kept=8172-n,read=n,count=2,
                           replay=512 if fresh else 0,moved=0,checksum=crc,bytes=123455,ms=build,
                           save_ms=save,client_ms=build+save+10))
                append(folder/'section_answers.csv',dict(**base,zone=zone,prompt=8192,
                       expected=UPDATED if changed else KEYS[zone],exact=1,eos=1,output=11,read=20,kept=8172,
                       input_sha256=digest,question_ms=10,answer_ms=220,ttft_ms=build+10,save_ms=save,
                       tokens_sha256=digest,client_ms=build+save+230))
            archive.check_sections(folder,meta)
            p=folder/'sections.csv'
            old=p.read_text()
            p.write_text(old.replace(',51,123455',',91,123455',1))
            with self.assertRaisesRegex(ValueError,'rebuild'):
                archive.check_sections(folder,meta)
            p.write_text(old)
            answers=folder/'section_answers.csv'
            answers.write_text(answers.read_text().replace(UPDATED,KEYS['B'],1))
            with self.assertRaisesRegex(ValueError,'answer'):
                archive.check_sections(folder,meta)

    def test_link_references_and_exact_answers(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            text,records=chains(12,42)
            meta=dict(count=1,rounds=1,records=12,seed=42,configs=['linked'],plan_only=False,
                      hops=3,budget=256,log_bytes=len(text),log_sha256=hashlib.sha256(text.encode()).hexdigest())
            rows=text.splitlines()
            self.assertEqual(len(set(rows)),48)
            for i,(task,msg,target,needed) in enumerate(questions(records,1,63)):
                self.assertNotIn(target,msg)
                self.assertEqual(len(needed),[1,2,3,4,8][i])
                numbers=[rows.index(line)+1 for line in needed]
                append(p/'chains.csv',dict(round=1,index=i,config='linked',case=task,expected=target,
                       required='/'.join(map(str,numbers)),ranges='|'.join(f'{n}-{n}' for n in sorted(numbers)),
                       read=404,written=11,ms=410,search_ms=.4,coverage=1,source_tokens=194,
                       depth=min(i,3),answer=target,exact=1,finish='stop'))
            append(p/'links.csv',dict(round=1,config='linked',count=5,coverage=5,exact=5,
                   shared=0,queue_ms=2100,wall_ms=6400))
            archive.check_links(p,meta)
            file=p/'chains.csv'
            old=file.read_text()
            file.write_text(old.replace(',1,stop',',0,stop',1))
            with self.assertRaisesRegex(ValueError,'answer'):
                archive.check_links(p,meta)
            file.write_text(old.replace(',1,194,',',0,194,',1))
            with self.assertRaisesRegex(ValueError,'evidence'):
                archive.check_links(p,meta)

    def test_group_savings_and_correct_ticket(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            meta=dict(cases=['folders'],configs=['group16'],count=16,rounds=1,seed=5,group_cost=1024)
            key=dict(case='folders',config='group16',round=1)
            for i,(_,ticket) in enumerate(cases('folders',16,5)[1]):
                digest=hashlib.sha256(ticket.encode()).hexdigest()
                append(p/'items.csv',dict(**key,index=i,output=20,prompt=2000,grade='exact',finish='stop',
                                          elapsed_ms=500+i,other_ticket=0,answer_sha256=digest))
            append(p/'batches.csv',dict(**key,jobs=16,passed=16,other_ticket=0,output=320,
                   total_input=32000,first_ms=500,median_ms=507.5,queue_ms=1000,wall_ms=2000,
                   output_per_s=320,passed_per_minute=960,groups=4,saved=20876,active_width=4))
            archive.check_batches(p,meta)
            summary=p/'batches.csv'
            old=summary.read_text()
            for incorrect in ['100','37215']:
                summary.write_text(old.replace('20876',incorrect))
                with self.assertRaisesRegex(ValueError,'groups'):
                    archive.check_batches(p,meta)
            summary.write_text(old)
            rows=p/'items.csv'
            rows.write_text(rows.read_text().replace(digest,'6'*64))
            with self.assertRaisesRegex(ValueError,'answer digest'):
                archive.check_batches(p,meta)
