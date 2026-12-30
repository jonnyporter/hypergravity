"""Validate published experiments and detect stale or malformed data."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import hashlib
import unittest
import zipfile

import perigee_archive as archive
import perigee_duel as duel


class ArchiveTests(unittest.TestCase):
    def test_queue_accounting_and_integrity(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            src=root/"tasks"
            src.mkdir()
            folder=root/"public"
            archive.write_json(src/"settings.json",dict(exe=r"C:\Users\alice\local\run\engine.exe",
                        rounds=1,count=2,cases=["tags"],configs=["batch4"]))
            key=dict(case="tags",config="batch4",round=1)
            for i in range(2):
                duel.append(src/"items.csv",dict(**key,index=i,prompt=80,output=10,finish="stop",grade="exact",
                           other_ticket=0,elapsed_ms=450+50*i))
            duel.append(src/"batches.csv",dict(**key,jobs=2,passed=2,other_ticket=0,output=20,total_input=160,
                       first_ms=450,median_ms=475,queue_ms=500,wall_ms=1520,output_per_s=40,passed_per_minute=240))
            archive.pack(folder,[src])
            self.assertEqual(archive.check(folder),(1,3))
            zipped=root/"study.zip"
            archive.pack_zip(zipped,[src])
            self.assertEqual(archive.inspect_archive(zipped),(1,3))
            for collection in (folder,zipped):
                out=StringIO()
                with redirect_stdout(out):
                    archive.inspect_archive(collection,listing=True)
                    archive.inspect_archive(collection,study="tasks")
                self.assertEqual(out.getvalue(), "tasks  3 rows  batches.csv, items.csv\n"*2)
                out=StringIO()
                with redirect_stdout(out):
                    archive.inspect_archive(collection,study="tasks",table="items.csv")
                self.assertEqual(out.getvalue(),(src/"items.csv").read_text(encoding="utf-8"))
                out=StringIO()
                with redirect_stdout(out):
                    archive.inspect_archive(collection,activity=True,study="tasks")
                self.assertIn("tasks,batch4,1,,,,activity missing + memory missing",out.getvalue())
                with self.assertRaises(ValueError):
                    archive.inspect_archive(collection,activity=True,listing=True)
                for bad in ("../tasks/items.csv", "settings.json", "other.csv"):
                    with self.assertRaises(ValueError):
                        archive.inspect_archive(collection,study="tasks",table=bad)
            with self.assertRaises(FileExistsError):
                archive.pack_zip(zipped,[src])
            second=root/"other.zip"
            archive.pack_zip(second,[src])
            self.assertEqual(zipped.read_bytes(),second.read_bytes())
            with zipfile.ZipFile(second,"a") as f:
                f.writestr("tasks/extra.csv","id\\n1\\n")
            with self.assertRaisesRegex(ValueError,"digest"):
                archive.inspect_archive(second)
            meta=archive.read_json(folder/src.name/"settings.json")
            self.assertEqual(meta["exe"],"run/engine.exe")
            with self.assertRaises(FileExistsError):
                archive.pack(folder,[src])
            src_items=folder/src.name/"items.csv"
            content=src_items.read_text()
            src_items.write_text(content.replace("10,stop","9,stop"))
            with self.assertRaisesRegex(ValueError,"digest"):
                archive.check(folder)
            with self.assertRaisesRegex(ValueError,"queue totals"):
                archive.audit(folder/src.name)
            src_items.write_text(content+content.splitlines()[1]+"\n")
            with self.assertRaisesRegex(ValueError,"identity"):
                archive.audit(folder/src.name)

    def test_startup_warmup_and_latency(self):
        import perigee_startup as startup
        meta=dict(rounds=1,seed=startup.SEED,date=startup.DATE,context=8192,
                  exe_sha256='f'*64,questions=[list(q) for q in startup.QUESTIONS])
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            path=root/'samples.csv'
            for mode in ('plain','warm'):
                for i,(_,a) in enumerate((*startup.QUESTIONS,startup.QUESTIONS[0])):
                    duel.append(path,dict(round=1,mode=mode,question=i,grade='exact',answer=a,
                        why='stop',expected=a,exe_sha256=meta['exe_sha256'],effort='medium' if i<4 else 'low',
                        ready_ms=300,kept=149 if mode=='warm' and i<4 else 0,read=17,written=81,
                        ttft_ms=44,visible_ms=258,wall_ms=276,launch_to_done_ms='' if i else 576))
            archive.check_startup(root,meta)
            src=path.read_text(encoding='utf-8')
            for a,b in [(',149,',',0,'),(',576',',515'),(',258,',',290,'),('plain,','warm,')]:
                path.write_text(src.replace(a,b,1),encoding='utf-8')
                with self.assertRaises(ValueError):
                    archive.check_startup(root,meta)

    def test_projection_order_and_coverage(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            path=root/'projections.csv'
            for k in (4096,19968):
                for i in range(40):
                    duel.append(path,dict(input=k,pair=i+1,first='wide' if i%2 else 'narrow',
                        iterations=88 if k==4096 else 22,channels_checked=11*16*6656,
                        wide_us=91,narrow_us=87))
            self.assertEqual(archive.audit(root),80)
            src=path.read_text(encoding='utf-8')
            for before,after in [('narrow,','wide,'),(',88,',',87,'),(',91,',',nan,'),('19968,','19969,')]:
                path.write_text(src.replace(before,after,1),encoding='utf-8')
                with self.assertRaises(ValueError):
                    archive.audit(root)
            path.write_text(src[:src.rstrip().rfind('\n')+1],encoding='utf-8')
            with self.assertRaises(ValueError):
                archive.audit(root)

    def test_gate_order_and_coverage(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            path=root/"gates.csv"
            for m in (16,32,64,128,256,512,1024):
                for j in range(28):
                    duel.append(path,dict(rows=m,pair=j+1,first="split" if j%2 else "fused",
                        iterations=20 if m<=32 else 10 if m<=128 else 5,channels_checked=5*m*19968,
                        split_us=300,fused_us=290))
            self.assertEqual(archive.audit(root),196)
            src=path.read_text(encoding="utf-8")
            for before,after in [("fused,","split,"),("1597440","1597441"),(",300,",",nan,")]:
                path.write_text(src.replace(before,after,1),encoding="utf-8")
                with self.assertRaises(ValueError):
                    archive.audit(root)
            path.write_text(src[:src.rstrip().rfind("\n")+1],encoding="utf-8")
            with self.assertRaises(ValueError):
                archive.audit(root)

    def test_activity_thresholds(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"queues"
            root.mkdir()
            for config,a,b,p in (("pass",511.9,1023.8,19.999),
                                 ("both",512,1024,20),
                                 ("range",0,512,0),
                                 ("peak",1024,1024,0),
                                 ("noise",0,0,20)):
                for before,score in [(a,0),(b,p)]:
                    duel.append(root/"math.csv",dict(config=config,peak_shared_mib=before,
                                                      other_engine_pct=score))
            actual={row[1]:row[2:] for row in archive.activity_records(root)}
            self.assertEqual(actual["pass"],[2,19.999,511.9,1023.8,"within limits"])
            self.assertEqual(actual["both"][-1],"activity + shared memory")
            self.assertEqual(actual["range"][-1],"shared memory")
            self.assertEqual(actual["peak"][-1],"shared memory")
            self.assertEqual(actual["noise"][-1],"activity")

    def test_activity_separate_launches(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"paired"
            root.mkdir()
            for mem in (80,1868):
                duel.append(root/"loads.csv",dict(config="a",peak_shared_mib=mem))
            for pct in (0,10,19,2):
                duel.append(root/"samples.csv",dict(config="a",other_engine_pct=pct))
            self.assertEqual(list(archive.activity_records(root)),
                             [["paired","a",4,19,80,1868,"shared memory"]])
            community=Path(td)/"community"
            community.mkdir()
            archive.write_json(community/"settings.json",dict(backend="example"))
            for pct in (1,21):
                duel.append(community/"basalt.csv",dict(shared_mib=92,other_engine_pct=pct))
            self.assertEqual(list(archive.activity_records(community)),
                             [["community","example",2,21,92,92,"activity"]])

    def test_zip_names_and_case_collisions(self):
        with tempfile.TemporaryDirectory() as td:
            for i,names in enumerate((("../unsafe.csv",),("run/a.csv","run/A.csv"))):
                p=Path(td)/f"{i}.zip"
                with zipfile.ZipFile(p,"w") as z:
                    for name in names:
                        z.writestr(name,"id\n1\n")
                with self.assertRaisesRegex(ValueError,"member"):
                    archive.inspect_archive(p)
            self.assertFalse((Path(td)/"unsafe.csv").exists())

    def test_resident_groups(self):
        with tempfile.TemporaryDirectory() as td:
            src=Path(td)
            archive.write_json(src/"settings.json",dict(rounds=1,width=1,count=2,labels=["A","B"],context=320))
            for mode in ["worker","fresh"]:
                key=dict(round=1,mode=mode)
                for i in range(2):
                    duel.append(src/"choices.csv",dict(**key,index=i,group=i,input_tokens=40,
                        expected="A",predicted="A" if i else "B",correct=i))
                    duel.append(src/"groups.csv",dict(**key,group=i,shared=30,
                        reused=30 if mode=="worker" and i else 0,wall_ms=200,engine_ms=178))
                duel.append(src/"workers.csv",dict(**key,count=2,correct=1,
                    ready_ms=2100 if mode=="worker" else 0,total_ms=2700,groups=2))
            self.assertEqual(archive.audit(src),10)
            p=src/"groups.csv"
            original=p.read_text()
            p.write_text(original.replace(",30,30,",",30,31,"))
            with self.assertRaisesRegex(ValueError,"reuse"):
                archive.audit(src)
            p.write_text(original)
            p=src/"choices.csv"
            p.write_text(p.read_text().replace(",A,B,0",",A,B,1"))
            with self.assertRaisesRegex(ValueError,"choice"):
                archive.audit(src)

    def test_qualified_search(self):
        name="Cache.read"
        query=f"Where is the method {name} defined?"
        row=dict(case="qualified",name=name,line="7/123",ranges="7-7|122-124",coverage="1",method="1",
                 i=0,tokens=50,wall_ms=.15,search_ms=.04,ready_ms=210,index_ms=34,
                 query_sha256=hashlib.sha256(query.encode()).hexdigest())
        meta=dict(count=1,qualified=True,corpus_sha256="1"*64,budget=64,expand=False,cpu=True)
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            duel.append(p/"samples.csv",row)
            archive.check_search(p,meta)
            with self.assertRaisesRegex(ValueError,"invalid CPU"):
                archive.check_search(p,dict(meta,expand=True))
        for fields in [dict(ranges="7-7"),dict(method="0"),dict(ranges="123-123"),dict(line="123/7")]:
            with self.assertRaises(ValueError):
                archive.check_ranges(dict(row,**fields),True)
        archive.check_ranges(dict(row,ranges="123-123",coverage="0"),True)

    def test_method_set(self):
        from perigee_code_search import method_tasks
        rows=[("m",f"Group{i}","load",i*10+1,i*10+3) for i in range(20)]
        rows.extend([("m","Common","load",250,251),("m","Common","load",265,270),
                     ("m","Different","_load",300,303),("m","Single","close",340,343)])
        a=list(method_tasks(rows,10,123))
        self.assertEqual(a,list(method_tasks(rows,10,123)))
        self.assertEqual(len({r[2] for r in a}),10)
        self.assertTrue(all(r[2].startswith("Group") and r[3][1]==r[3][0]+2 for r in a))
        with self.assertRaises(ValueError):
            list(method_tasks(rows,11,123))

    def test_retrieval(self):
        with tempfile.TemporaryDirectory() as td:
            src=Path(td)
            archive.write_json(src/"settings.json",dict(args=dict(context=32768,lengths=[8192],
                                                                branches=False,repeat=1)))
            for question in ["cold","retry","begin","end"]:
                kept={"cold":0,"retry":8192}.get(question,8100)
                duel.append(src/"retrieval.csv",dict(question=question,context=32768,repeat=1,prompt=8192,
                            read=8192-kept,kept=kept,output=48,exact=1,eos=1,ttft_ms=2,client_wall_ms=300))
            self.assertEqual(archive.audit(src),4)
            data=src/"retrieval.csv"
            original=data.read_text()
            data.write_text(original.replace(",8192,0,48",",8191,1,48"))
            with self.assertRaisesRegex(ValueError,"cold"):
                archive.audit(src)
            data.write_text(original.replace("48,1,1","48,1,0"))
            with self.assertRaisesRegex(ValueError,"counts"):
                archive.audit(src)

    def test_resumed_session_requires_snapshot_and_suffix(self):
        with tempfile.TemporaryDirectory() as td:
            src=Path(td)
            meta=dict(args=dict(context=32768,lengths=[8192],resume="run",repeat=1))
            for q in ("resumed","retry","begin","end"):
                count=0 if q=="retry" else 19
                duel.append(src/"retrieval.csv",dict(question=q,context=32768,repeat=1,prompt=8192,
                            read=count,kept=8192-count,output=48,exact=1,eos=1,
                            ttft_ms=3,client_wall_ms=840,input_sha256="e"*64,tokens_sha256="f"*64,
                            same_tokens="1" if q=="retry" else "",decode_ms=800,decode_tps=47/.8))
            table=src/"snapshots.csv"
            duel.append(table,dict(prompt=8192,repeat=1,operation="restore",tokens=8192,
                                   bytes=231000,engine_ms=13.44,client_ms=13.57))
            archive.check_retrieval(src,meta)
            table.write_text(table.read_text().replace("restore,8192","restore,8193"))
            with self.assertRaisesRegex(ValueError,"boundary"):
                archive.check_retrieval(src,meta)

    def test_label_grades(self):
        with tempfile.TemporaryDirectory() as td:
            src=Path(td)
            meta=dict(configs=["direct4","generate4"],rounds=1,count=2,labels=["blue","red"])
            for cfg in meta['configs']:
                direct=cfg=="direct4"
                for i in range(2):
                    duel.append(src/"decisions.csv",dict(round=1,config=cfg,index=i,expected="blue",
                        predicted=meta['labels'][i],group="test",correct=1-i,score=".8" if direct else "",
                        runner_up=".2" if direct else "",finish="choice" if direct else "stop",
                        output=0 if direct else 16,prompt=144 if direct else 141,elapsed_ms=400+i*100))
                duel.append(src/"labels.csv",dict(round=1,config=cfg,count=2,correct=1,invalid=0,
                    labels_reversed=0,output=0 if direct else 32,queue_ms=500,wall_ms=3100,
                    items_per_s=4,correct_per_s=2,median_ms=450))
            archive.check_labels(src,meta)
            table=src/"decisions.csv"
            data=table.read_text()
            table.write_text(data.replace(",red,test,0",",red,test,1"))
            with self.assertRaisesRegex(ValueError,"grade"):
                archive.check_labels(src,meta)
            table.write_text(data.replace(",141,",",139,"))
            with self.assertRaisesRegex(ValueError,"input"):
                archive.check_labels(src,meta)

    def test_empty_and_measurements(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                archive.audit(Path(td))
        for empty in [[],["a","a"]]:
            with self.assertRaises(ValueError):
                archive.pack(Path("archive"),[Path(p) for p in empty])
        for rate in (float("nan"),-1,20.001):
            with self.assertRaises(ValueError):
                archive.match_rate(2,rate,40)
        archive.match_rate(2,20,40)


if __name__=="__main__":
    unittest.main()
