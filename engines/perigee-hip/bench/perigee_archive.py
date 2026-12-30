"""Pack measured studies into an offline archive and check its contents.

No model files, generated reasoning, host paths, or Python library source.
Use SHA-256 for change detection. This is not a signature.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import hashlib
import itertools
import json
import math
from pathlib import Path, PureWindowsPath
import re
from statistics import median
import sys
import tempfile
import zipfile

from perigee_report import (grouped, telemetry_review,
                            prompt_fingerprints, require, summarize, verify, verify_guard_limits)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n", encoding="utf-8",newline="\n")


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def normalize_paths(data):
    if isinstance(data,dict):
        return {k:normalize_paths(v) for k,v in data.items()}
    if isinstance(data,list):
        return [normalize_paths(v) for v in data]
    if isinstance(data,str) and PureWindowsPath(data).is_absolute():
        p=PureWindowsPath(data)
        return (p.parent.name+"/" if p.suffix else "")+p.name
    return data


def records(path):
    with path.open(encoding="utf-8",newline="") as f:
        reader=csv.DictReader(f)
        data=list(reader)
        require(data and reader.fieldnames and len(set(reader.fieldnames))==len(reader.fieldnames),
                f"missing or repeated headings in {path}")
        require(all(None not in row and None not in row.values() for row in data),
                f"malformed rows in {path}")
    return data


def match_rate(seconds, rate, total, quantum=.00051):
    require(0<seconds<math.inf and 0<=rate<math.inf and
            abs(seconds*rate-total)<=quantum*(seconds+rate/1000)+1e-6,"inconsistent rate")


def check_library(meta,config,summary,rows):
    if not config.startswith('lib'):
        return
    import llama_native
    backend,_,_,sampler=llama_native.config(config)
    keys=['control',*(backend+'/'+name for name in ['llama.dll','ggml.dll','ggml-base.dll',
                    'ggml-hip.dll' if backend=='rocm-10.0' else 'ggml-vulkan.dll'])]
    require(all(re.fullmatch('[0-9a-f]{64}',meta['hashes'].get(k,'')) for k in keys)
            and 0<=int(summary['shared'])<min(int(r['prompt']) for r in rows),
            "native backend provenance or prefix")
    if 'labels' in meta:
        require(not sampler and all(int(r['output'])==1 and r['predicted'] and r['finish']=='stop'
                                    for r in rows),"invalid native letter")
    else:
        require(int(summary["steps"])>0,"empty native generation")


def check_slot_cache(meta,config,row):
    if config.startswith('car'):
        import carnelian
        if meta.get("car_context") is not None:
            require(meta["car_context"] in (1024,2048,4096,8192,16384,32768) and
                    int(row["prompt"])+int(row["output"])<=meta["car_context"],
                    "invalid Carnelian context")
        require(config in carnelian.BATCH and 0<=int(row['cached'])<=int(row['prompt'])
                and re.fullmatch(r'[0-9a-f]{64}',meta['hashes'].get('carnelian','')),
                "incorrect Carnelian batch configuration or prefix reuse")
        return
    if not config.startswith(('rocm','vk')) or 'cache_prompt' not in meta:
        return
    reused=int(row["cached"])
    require(0<=reused<int(row["prompt"]) and (meta["cache_prompt"] or reused==0),
            "incorrect llama.cpp slot reuse")


def check_queue_gpu(meta,row):
    minimum=meta.get('idle_mib',0)
    wait=meta.get('idle_wait',0)
    guard=meta.get('yield_mib',0)
    measured=meta.get('telemetry',False)
    require(type(measured) is bool and all(type(v) is int and v>=0 for v in (minimum,wait,guard))
            and (not wait or minimum) and (measured or not (minimum or guard)), 'invalid queue preflight')
    for col in ('gpu_samples','peak_shared_mib','peak_dedicated_mib','peak_adapter_mib','other_engine_pct'):
        require((col in row)==measured,'incomplete queue counters')
    for col in ('before_spare_mib','before_other_pct'):
        require((col in row)==bool(minimum),'incomplete queue preflight')
    if measured:
        require(int(row['gpu_samples'])>0 and 0<float(row['peak_dedicated_mib'])<math.inf
                and 0<float(row['peak_adapter_mib'])<math.inf
                and 0<=float(row['peak_shared_mib'])<math.inf
                and 0<=float(row['other_engine_pct'])<math.inf, 'invalid queue counters')
    if minimum:
        require(int(row['before_spare_mib'])>=minimum and 0<=float(row['before_other_pct'])<=5,
                'queue started on a busy GPU')


def check_pool_counters(meta,row,count):
    keys=('pool_rows','peak_pages','paused_rows','scheduled_width')
    if not any(k in row for k in keys):
        return  # Prior measurements did not save scheduling counters.
    require(all(k in row for k in keys),'missing queue pool counters')
    name=row['config']
    if not (name.startswith(('batch','draft')) and meta.get('batch_pool')):
        require(not any(row[k] for k in keys),'unexpected pool counters')
        return
    width=min(int(name[5:]),count)
    reserved,peak,paused=[int(row[k]) for k in keys[:3]]
    scheduled=int(row['scheduled_width'] or width)
    require(1<=scheduled<=width and (scheduled==width or
            (width>16 and (scheduled==16 or scheduled%32==0))) and
            (not row.get('active_width') or int(row['active_width'])==width) and
            0<=paused<=scheduled*int(row['steps']) and ((
                reserved==meta['batch_pool'] and 4352<=reserved<=524288 and
                peak>0 and peak*64+width<=reserved
            ) or (reserved==peak==paused==0 and scheduled==width)), 'invalid queue page counts')


def check_placement(meta,*,math=False):
    modes=('after',) if math else ('serial','hybrid')
    ctx=meta.get('perigee_context')
    host=meta.get('host_embeddings',False)
    require(type(host) is bool and (ctx is None or
            (type(ctx) is int and ctx in (1024,2048,4096,8192,16384,32768))) and
            (not (host or ctx) or any(c in modes or c.startswith(('batch','group','draft'))
                                     for c in meta['configs'])),'invalid queue allocation')
    return ctx


def check_batches(root,meta):
    groups=defaultdict(list)
    expected=set(itertools.product(meta["cases"],meta["configs"],range(1,meta["rounds"]+1)))
    def key(row):
        return row["case"],row["config"],int(row["round"])
    for item in records(root/"items.csv"):
        check_slot_cache(meta,item['config'],item)
        groups[key(item)].append(item)
    require(set(groups)==expected,"incomplete item grid")
    input_lengths={}
    expected_answers={}
    reverse=meta.get('reverse_jobs',False)
    require(type(reverse) is bool,'invalid queue order')
    ctx=check_placement(meta)
    if 'seed' in meta:
        from perigee_batch import cases
        for case in meta["cases"]:
            if case not in ('fixed','fields'):
                _,jobs=cases(case,meta["count"],meta["seed"],reverse=reverse)
                expected_answers[case]=[hashlib.sha256(answer.encode()).hexdigest() for _,answer in jobs]
    for row in records(root/"batches.csv"):
        check_queue_gpu(meta,row)
        k=key(row)
        require(k in expected,"duplicate or unexpected batch")
        expected.remove(k)
        items=sorted(groups[k],key=lambda r:int(r["index"]))
        n=meta["count"]
        require([int(r["index"]) for r in items]==list(range(n)) and int(row["jobs"])==n,
                f"bad job identity {k}")
        if ctx and (k[1] in ('serial','hybrid') or k[1].startswith(('batch','group','draft'))):
            require(all(int(r['prompt'])+int(r['output'])<=ctx for r in items),'queue exceeded its context')
        check_library(meta,k[1],row,items)
        check_pool_counters(meta,row,n)
        lengths=[int(r["prompt"]) for r in items]
        require(lengths==input_lengths.setdefault(k[0],lengths) and min(lengths)>0 and
                sum(lengths)==int(row["total_input"]), f"changed input lengths {k}")
        if k[1].startswith("group"):
            g,saved,actual=map(int,(row["groups"],row["saved"],row["active_width"]))
            require(1<=g<=n and 0<=saved<=sum(lengths)-n-max(lengths)+1 and
                    1<=actual<=min(n-g+1,int(k[1][5:])) and
                    (saved>0)==(g>1) and (g==1 or saved>=meta["group_cost"]*(g-1)),"invalid prefix groups")
        output=sum(int(r["output"]) for r in items)
        passed=sum(r["grade"] in ("exact","fixed") for r in items)
        require(output==int(row["output"]) and passed==int(row["passed"]) and
                sum(int(r["other_ticket"]) for r in items)==int(row["other_ticket"]),
                f"bad queue totals {k}")
        for r in items:
            if k[0] in expected_answers:
                correct=(r["answer_sha256"]==expected_answers[k[0]][int(r["index"])] and r["finish"]=="stop")
                require(correct==(r["grade"]=="exact") and (not correct or not int(r["other_ticket"])),
                        f"wrong batch answer digest {k}")
            require(0<int(r["output"])<=(128 if k[0]=="fixed" else 512)
                    and r["other_ticket"] in ("0","1") and
                    (r["grade"]!="exact" or (k[0]!="fixed" and r["finish"]=="stop")) and
                    (r["grade"]!="fixed" or (k[0]=="fixed" and int(r["output"])==128
                                                and r["finish"]=="length")), f"incorrect finish {k}")
        t=[float(r["elapsed_ms"]) for r in items]
        ms=float(row["queue_ms"])
        require(min(t)>0 and max(t)<=ms+1 and ms<=float(row["wall_ms"]) and
                abs(min(t)-float(row["first_ms"]))<.001 and
                abs(median(t)-float(row["median_ms"]))<.0011, f"bad elapsed time {k}")
        match_rate(ms/1000,float(row["output_per_s"]),output)
        match_rate(ms/1000,float(row["passed_per_minute"]),60*passed)
    require(not expected,"missing batch summaries")


def check_labels(root,meta):
    expected=set(itertools.product(range(1,meta["rounds"]+1),meta["configs"]))
    answers=defaultdict(dict)
    truth={}
    prompt={}
    names=set(meta["labels"])
    for r in records(root/"decisions.csv"):
        k=int(r["round"]),r["config"]
        i=int(r["index"])
        require(k in expected and 0<=i<meta["count"] and i not in answers[k],"label item identity")
        check_slot_cache(meta,k[1],r)
        answers[k][i]=r
        source=truth.setdefault(i,(r["expected"],r["group"]))
        require((r["expected"],r["group"])==source and r["expected"] in names and
                r["predicted"] in names|{""} and int(r["correct"])==int(r["predicted"]==r["expected"]),
                "label grade disagrees")
        n=int(r["prompt"])+(3 if k[1].startswith("generate") else 0)
        require(n>3 and prompt.setdefault((k[0],i),n)==n,"label input lengths differ")
        review=k[1].startswith("review")
        if "review_below" in meta:
            require(r["reviewed"] in ("0","1") and (review or r["reviewed"]=="0"),"unexpected review")
        if review:
            p=float(r["score"])
            selected=r["reviewed"]=="1"
            threshold=float(meta["review_below"])
            require(0<=float(r["runner_up"])<=p<=1 and p+float(r["runner_up"])<=1.000001 and
                    r["initial"] in names and (abs(p-threshold)<1e-6 or selected==(p<threshold)) and
                    ((selected and 0<int(r["output"])<=384) or
                     (not selected and int(r["output"])==0 and r["initial"]==r["predicted"])) and
                    ((r["finish"]=="choice" and r["predicted"]) or
                     (r["finish"] in ("invalid","length") and not r["predicted"])),
                    "invalid label review")
        elif k[1].startswith("direct"):
            require(r["finish"]=="choice" and r["predicted"] and int(r["output"])==0 and
                    0<=float(r["runner_up"])<=float(r["score"])<=1 and
                    float(r["runner_up"])+float(r["score"])<=1.000001,"invalid direct score")
        else:
            require(int(r["output"])>0 and (not r["predicted"] or r["finish"]=="stop"),
                    "invalid generation")
    for r in records(root/"labels.csv"):
        k=int(r["round"]),r["config"]
        require(k in expected and int(r["labels_reversed"])==(k[0]-1)%2,"label configuration")
        expected.remove(k)
        d=answers[k].values()
        check_library(meta,k[1],r,d)
        ms=float(r["queue_ms"])
        n=meta["count"]
        ok=sum(int(v["correct"]) for v in d)
        if "review_below" in meta:
            require(int(r["reviewed"])==sum(int(v["reviewed"]) for v in d),"review count")
        require(n==int(r["count"])==len(d) and int(r["correct"])==ok and
                int(r["invalid"])==sum(not v["predicted"] for v in d) and
                int(r["output"])==sum(int(v["output"]) for v in d) and
                0<ms<=float(r["wall_ms"]),"label totals")
        times=[float(v["elapsed_ms"]) for v in d]
        require(min(times)>0 and max(times)<=ms+1 and
                abs(median(times)-float(r["median_ms"]))<.001,"label timing")
        match_rate(ms/1000,float(r["items_per_s"]),n)
        match_rate(ms/1000,float(r["correct_per_s"]),ok)
    require(not expected,"missing label runs")


def check_retrieval(root,meta):
    args=meta["args"]
    verify_guard_limits(args)
    initial="resumed" if args.get("resume") else "cold"
    cases=[initial,"retry","begin","end"]
    checks={}
    if args.get("branches",False):
        cases+=["tail_edit","change_key","restored"]
    expected=set(itertools.product(args["lengths"],range(1,args["repeat"]+1),cases))
    for r in records(root/"retrieval.csv"):
        n=int(r["prompt"])
        case=r["question"]
        k=n,int(r["repeat"]),case
        require(k in expected,f"duplicate or unexpected answer {k}")
        expected.remove(k)
        read,kept=int(r["read"]),int(r["kept"])
        require(min(read,kept)>=0 and read+kept==n and int(r["context"])==args["context"]
                and 1<int(r["output"])<=int(r["context"])-n
                and r["exact"] in ("0","1") and (r["exact"]=="0" or r["eos"]=="1"),
                f"bad counts {k}")
        if "other_engine_pct" in r or args.get("stop_busy_pct") or args.get("reserve_mib"):
            require(args.get("telemetry") is True and int(r.get("gpu_samples",0))>0 and
                    all(0<=float(r.get(name,-1))<math.inf for name in
                        ("other_engine_pct","dedicated_mib","shared_mib","adapter_mib")),
                    "invalid retrieval telemetry")
        require(case!="cold" or kept==0, "cold measurement used prompt cache")
        require(case!="retry" or read==0, "full retry re-read the prompt")
        if case in ("begin","end","restored","resumed"):
            require(0<read<100,"question suffix was not reused")
        if case in ("tail_edit","change_key"):
            require(0<kept<=int(r["edit_position"])<n,"invalid rollback after edit")
        if "tokens_sha256" in r:
            for field in ("tokens_sha256","input_sha256"):
                require(re.fullmatch("[0-9a-f]{64}",r[field]) is not None,"invalid token digest")
            checks[k]=r
            match_rate(float(r["decode_ms"])/1000,float(r["decode_tps"]),int(r["output"])-1)
        require(0<float(r["ttft_ms"])<=float(r["client_wall_ms"]),"bad first-token time")
    require(not expected,"missing retrieval tests")
    for (n,rep,case),r in checks.items():
        if case=="retry":
            baseline=checks[n,rep,initial]
            require(r["input_sha256"]==baseline["input_sha256"],"retry prompt changed")
            same=r["tokens_sha256"]==baseline["tokens_sha256"]
            require(r["same_tokens"]==str(int(same)) and (not same or r["output"]==baseline["output"]),
                    "retry token match differs from hashes")
    if args.get("branches") or args.get("persist") or args.get("resume"):
        ops=["restore"] if args.get("resume") else []
        if args.get("persist"):
            ops.append("persist")
        if args.get("branches"):
            if not args.get("persist"):
                ops.append("save")
            ops.append("restore")
        wanted=[(n,rep,op) for n in args["lengths"] for rep in range(1,args["repeat"]+1) for op in ops]
        rows=records(root/"snapshots.csv")
        require([(int(r["prompt"]),int(r["repeat"]),r["operation"]) for r in rows]==wanted,
                "missing or reordered snapshot operations")
        saved=None
        for (n,rep,op),r in zip(wanted,rows,strict=True):
            require(n<=int(r["tokens"])<=args["context"] and int(r["bytes"])>0 and
                    0<float(r["engine_ms"])<=float(r["client_ms"])+.1,"bad snapshot size or time")
            if op in ("save","persist"):
                saved=r
            elif saved is None:
                require(int(r["tokens"])==n,"resumed snapshot boundary changed")
            else:
                require((saved["tokens"],saved["bytes"])==(r["tokens"],r["bytes"]),
                        "changed snapshot size after restore")
                saved=None


def check_ranges(row,code=False):
    """Test any matching definition, or all requested ledger records."""
    if 'ranges' not in row:
        return  # Older runs stored only the online check.
    spans=[]
    for token in row["ranges"].split("|") if row["ranges"] else ():
        a,b=map(int,token.split("-"))
        require(1<=a<=b and (not spans or a>=spans[-1][1]),"unordered source ranges")
        spans.append((a,b))
    lines=row["line" if code else "required"]
    if not lines:
        require(not code and row["coverage"]=="","absent case has no expected line")
        return
    hits=[any(a<=int(x)<=b for a,b in spans) for x in lines.split("/")]
    qualified=code and row.get("case")=="qualified"
    if qualified:
        require(len(hits)==2 and int(row["method"])==hits[1] and
                1<=int(lines.split("/")[0])<int(lines.split("/")[1]),"wrong owner or method evidence")
    require(int(row["coverage"])==(any(hits) if code and not qualified else all(hits)),"source evidence disagrees")


def check_startup(root,meta):
    import perigee_startup as startup
    verify_guard_limits(meta)
    questions=[list(r) for r in startup.QUESTIONS]
    require(type(meta['rounds']) is int and meta['rounds']>0 and meta['seed']==startup.SEED and
            meta['date']==startup.DATE and meta['questions']==questions and
            re.fullmatch('[a-f0-9]{64}',meta['exe_sha256']) and meta['context'] in (4096,8192,32768)
            and type(meta.get('host_embeddings',False)) is bool,'invalid startup settings')
    rows=records(root/'samples.csv')
    width=len(questions)+1
    require(len(rows)==2*width*meta['rounds'],'incomplete startup timing')
    for start in range(0,len(rows),width):
        r=start//(2*width)+1
        warm=bool((r-1+start//width)%2)
        ready=float(rows[start]['ready_ms'])
        common=int(rows[start]['kept'])
        require(0<ready<math.inf and (common>0 if warm else common==0),'startup mismatch')
        for i,s in enumerate(rows[start:start+width]):
            expected=questions[i%len(questions)][1]
            regular=i<len(questions)
            correct=s['why']=='stop' and s['answer']==expected
            require(int(s['round'])==r and s['mode']==('warm' if warm else 'plain')
                    and int(s['question'])==i and s['expected']==expected
                    and s['grade']==('exact' if correct else 'wrong') and s['exe_sha256']==meta['exe_sha256']
                    and s['effort']==('medium' if regular else 'low')
                    and int(s['read'])>0 and int(s['kept'])==(common if regular else 0)
                    and 0<int(s['written'])<=512,'invalid startup response')
            wall=float(s['wall_ms'])
            internal=float(s['ttft_ms'])
            visible=s['visible_ms']
            require(ready==float(s['ready_ms']) and 0<wall<math.inf and 0<internal<=wall+.1
                    and (internal-.1<=float(visible)<=wall if visible else not s['answer']) and
                    (s['launch_to_done_ms']=='' if i else
                     abs(float(s['launch_to_done_ms'])-wall-ready)<.003),'invalid startup timing')
            check_queue_gpu(meta,s)


def check_search(root,meta):
    rows=records(root/"samples.csv")
    if "corpus_sha256" in meta:
        n=meta["count"] if not meta.get("paraphrases_only") else 0
        groups=["identifier"]*n+["docstring"]*n
        if meta.get("qualified"):
            require(not any(meta.get(s) for s in ("transfer","challenge","paraphrases_only","skip_paraphrases")),
                    "invalid qualified search")
            groups=["qualified"]*n
        elif meta.get("transfer"):
            from perigee_code_search import TRANSFER
            groups+=["transfer"]*len(TRANSFER)
        elif not meta.get("skip_paraphrases"):
            groups+=["paraphrase"]*16
        if meta.get("challenge"):
            groups+=["challenge"]*32
        require(len(rows)==len(groups),"incomplete code search")
        for i,(r,kind) in enumerate(zip(rows,groups)):
            require(r["case"]==kind and int(r["i"])==i and r["coverage"] in ("0","1") and
                    0<=int(r["tokens"])<=meta["budget"] and float(r["wall_ms"])>0 and
                    re.fullmatch("[0-9a-f]{64}",r["query_sha256"]),"bad code search row")
            if not meta.get("expand",False):
                require(int(r.get("expanded",0))==0,"unexpected expansion")
            if meta.get("cpu"):
                require(not meta["expand"] and float(r["index_ms"])>=0 and float(r["ready_ms"])>0 and
                        (not int(r["tokens"]) or float(r["search_ms"])>=0),"invalid CPU search")
            if kind=="qualified":
                query=f"Where is the method {r['name']} defined?"
                require("." in r["name"] and hashlib.sha256(query.encode()).hexdigest()==r["query_sha256"]
                        and "ranges" in r,"changed method task")
            if kind=="transfer":
                text,target=TRANSFER[i-2*n]
                require(target==r["module"]+"."+r["name"] and
                        hashlib.sha256(text.encode()).hexdigest()==r["query_sha256"] and
                        int(r["symbols"]) in (0,1) and (not int(r["symbols"]) or
                            meta["expand"] and r["language"]=="Python"),"changed transfer task")
            check_ranges(r,True)
        return
    groups=["note"]*3+["dispatch"]*meta["count"]+["pair"]*meta["count"]+["absent"]
    modes=["selected","full"] if meta["full"] else ["selected"]
    grid=set(itertools.product(modes,range(1,meta["rounds"]+1),range(len(groups))))
    answers={}
    for r in rows:
        i=int(r["i"])
        k=(r["mode"],int(r["round"]),i)
        require(k in grid and groups[i]==r["case"],"unexpected search case")
        grid.remove(k)
        expected=r["expected"]
        ok=r["why"]=="stop" and r["answer"]==expected
        require(expected and answers.setdefault(i,expected)==expected and
                r["grade"]==("exact" if ok else "wrong") and int(r["read"])>0 and
                0<float(r["ttft_ms"])<=float(r["wall_ms"])+1,"wrong answer grade or time")
        require(r["coverage"] in (("0","1") if groups[i]!="absent" else ("",)),"coverage flag")
        if r["mode"]=="selected":
            require(0<int(r["source_tokens"])<=meta["budget"],"excerpt budget")
            check_ranges(r)
        else:
            require(not r["source_tokens"] and r["coverage"]!="0","incomplete full read")
    require(not grid,"missing search runs")
    if meta["coverage"]:
        extra=records(root/"coverage.csv")
        groups=["dispatch"]*meta["coverage"]+["pair"]*meta["coverage"]
        require(len(extra)==len(groups),"missing evidence checks")
        for i,r in enumerate(extra):
            require(int(r["i"])==i and r["case"]==groups[i] and r["coverage"] in ("0","1") and
                    0<int(r["source_tokens"])<=meta["budget"] and float(r["wall_ms"])>0,
                    "inconsistent evidence row")
            check_ranges(r)


def check_learned(root,meta):
    from perigee_learn import (metrics, LABELS, TRAIN_SHA, TREC_SHA, BANK_TRAIN_SHA, BANK_TEST_SHA,
                               bank_labels)
    labels=meta["labels"]
    if meta.get("banking"):
        require(not meta["dev"] and bank_labels(labels) and meta["train_sha256"]==BANK_TRAIN_SHA
                and meta["test_sha256"]==BANK_TEST_SHA and 77<=meta["count"]<=9941
                and meta["training"]==meta["count"] and meta["evaluation"]==3080,"BANKING77 split changed")
    else:
        require(meta["train_sha256"]==TRAIN_SHA and meta["test_sha256"]==TREC_SHA
                and labels==LABELS and meta["training"]==(1536 if meta["dev"] else meta["count"])
                and 6<=meta["training"]<=5365 and meta["evaluation"]==(512 if meta["dev"] else 500),
                "TREC split changed")
    cascade=meta.get("cascade",False)
    if cascade:
        from perigee_learn import check_route
        require(not meta.get("cpu") and not meta.get("lexical") and cascade is True
                and 0<meta["gpu_fraction"]<=1 and 0<=meta["text_weight"]<=16
                and re.fullmatch(r"[0-9a-fA-F]{64}",meta["text_sha256"]),"bad routing settings")
        fit,=records(root/"route_fit.csv")
        require(int(fit["examples"])==meta["training"] and int(fit["features"])>1
                and int(fit["file_bytes"])>0 and float(fit["save_ms"])>=0 and float(fit["train_ms"])>0
                and float(fit["train_ms"])+float(fit["save_ms"])<=float(fit["wall_ms"])+1,
                "bad routed CPU fit")
    if meta.get("cpu") or meta.get("lexical"):
        require(not (meta.get("cpu") and meta.get("lexical")),"ambiguous CPU model")
        require(meta["cost"]==4 and meta["epochs"]==100 and meta["threads"]==6,"CPU settings differ")
        fit,=records(root/"lexical_fit.csv")
        n=meta["evaluation"]
        reps=set(range(1,meta["rounds"]+1))
        data=defaultdict(dict)
        for r in records(root/"lexical_predictions.csv"):
            k=int(r["round"])
            i=int(r["index"])
            require(k in reps and 0<=i<n and i not in data[k],"unexpected TF-IDF item")
            if meta.get("lexical"):
                margin=float(r["margin"])
                require(math.isfinite(margin) and margin>=0,"invalid lexical margin")
            data[k][i]=r["expected"],r["predicted"]
        total=float(fit["train_ms"])
        require(total>0 and int(fit["features"])>1,"invalid TF-IDF fit")
        if meta.get("lexical"):
            require(float(fit["save_ms"])>=0 and int(fit["file_bytes"])>0 and float(fit["ready_ms"])>0
                    and total+float(fit["save_ms"])<=float(fit["train_wall_ms"])+1,"invalid CPU fit")
            if "file_sha256" in fit:
                require(re.fullmatch("[0-9a-f]{64}",fit["file_sha256"]),"invalid classifier digest")
            total=float(fit["train_wall_ms"])+float(fit["ready_ms"])
        for r in records(root/"lexical.csv"):
            k=int(r["round"])
            require(k in reps and n==len(data[k])==int(r["count"]) and data[k]==data[1]
                    and float(r["queue_ms"])>0,"missing or inconsistent TF-IDF answers")
            reps.remove(k)
            if meta.get("lexical"):
                require(float(r["queue_ms"])<=float(r["wire_ms"])+1,"invalid CPU timing")
                total+=float(r["wire_ms"])
                if "compact_ms" in r:
                    require(0<float(r["compact_ms"])<=float(r["compact_wire_ms"])+1,"bad compact timing")
                    total+=float(r["compact_wire_ms"])
            else:
                total+=float(r["queue_ms"])
            truth,pred=map(list,zip(*data[k].values()))
            ok,f1=metrics(truth,pred,labels)
            require(ok==int(r["correct"]) and math.isclose(f1,float(r["macro_f1"])),
                    "TF-IDF score mismatch")
        require(not reps and total<=float(fit["wall_ms"])+1,"incomplete or invalid TF-IDF timing")
        return
    depths=set(meta["layers"])
    require(depths and depths<=set(range(4,53,4)) and len(depths)==len(meta["layers"]),
            "invalid classifier depths")
    trained=set()
    for r in records(root/"fit.csv"):
        d=int(r["depth"])
        require(d in depths and d not in trained and r.get("solver","cpu") in ("cpu","gpu")
                and int(r["examples"])==meta["training"]
                and int(r["tokens"])>int(r["examples"]) and 0<int(r["file_bytes"])<=4*1024*1024
                and 0<float(r["extract_ms"]) and 0<float(r["fit_ms"])
                and float(r["extract_ms"])+float(r["fit_ms"])<=float(r["wall_ms"])+1,
                "invalid fit metadata")
        trained.add(d)
    n=meta["evaluation"]
    require(trained==depths,"missing training run")
    keys=set(itertools.product(range(1,meta["rounds"]+1),depths))
    def key(r):
        return int(r["round"]),int(r["depth"])
    data=defaultdict(dict)
    examples={}
    for r in records(root/"predictions.csv"):
        k=key(r)
        i=int(r["index"])
        entry=r["expected"],int(r["input_tokens"])
        require(k in keys and 0<=i<n and i not in data[k] and 0<=float(r["margin"])<math.inf
                and examples.setdefault(i,entry)==entry and (entry[1]>0 or cascade),"classifier sample identity")
        data[k][i]=r
    seen=set()
    for r in records(root/"learned.csv"):
        k=key(r)
        require(k in keys and k not in seen and len(data[k])==n==int(r["count"]),
                "missing classification")
        seen.add(k)
        truth=[v["expected"] for v in data[k].values()]
        pred=[v["predicted"] for v in data[k].values()]
        ok,f1=metrics(truth,pred,labels)
        require(ok==int(r["correct"]) and math.isclose(f1,float(r["macro_f1"])),"classifier score mismatch")
        if cascade:
            count=check_route([data[k][i] for i in range(n)],meta["gpu_fraction"])
            require(count==int(r["reviews"]),"bad routed GPU count")
        require(0<float(r["engine_ms"])<=float(r["queue_ms"])+1 and 0<float(r["ready_ms"]) and
                float(r["ready_ms"])+float(r["queue_ms"])<=float(r["wall_ms"])+1
                and int(r["device_mib"])>0 and all(0<float(v["finish_ms"])<=float(r["engine_ms"])+1
                and 0<=int(r["shared"]) and (int(r["shared"])<int(v["input_tokens"])
                     or (cascade and int(v["input_tokens"])==0)) for v in data[k].values()),
                "classifier timing mismatch")
    require(seen==keys,"missing classifier results")


def check_workers(root,meta):
    count=meta["count"]
    width=meta["width"]
    groups=count//width
    require(0<width<=64 and count==width*groups and groups>0,"invalid worker fixture")
    expected=set(itertools.product(range(1,meta["rounds"]+1),["worker","fresh"]))
    def key(r):
        return int(r["round"]),r["mode"]
    def index(file,field,limit):
        found={}
        for r in records(root/file):
            k=key(r),int(r[field])
            require(k[0] in expected and 0<=k[1]<limit and k not in found,"invalid worker identity")
            found[k]=r
        require(len(found)==len(expected)*limit,"missing worker rows")
        return found
    choices=index("choices.csv","index",count)
    times=index("groups.csv","group",groups)
    prompts={}
    results=set()
    for row in records(root/"workers.csv"):
        k=key(row)
        require(k in expected and k not in results,"invalid worker summary")
        results.add(k)
        ready=float(row["ready_ms"])
        require((ready>0 if k[1]=="worker" else ready==0),"incorrect worker startup")
        correct=0
        total=ready
        previous=0
        for j in range(groups):
            t=times[k,j]
            shared,reused=int(t["shared"]),int(t["reused"])
            require(0<=reused<=min(previous,shared) and (k[1]=="worker" or reused==0),
                    "impossible worker reuse")
            previous=shared
            require(0<float(t["engine_ms"])<=float(t["wall_ms"])+1,"invalid group duration")
            total+=float(t["wall_ms"])
            for i in range(j*width,(j+1)*width):
                r=choices[k,i]
                require(int(r["group"])==j and shared<int(r["input_tokens"])<=meta["context"]
                        and r["expected"] in meta["labels"] and r["predicted"] in meta["labels"]
                        and int(r["correct"])==int(r["predicted"]==r["expected"]),"invalid worker choice")
                item=r["expected"],r["input_tokens"]
                require(prompts.setdefault((k[0],i),item)==item,"worker prompt changed")
                correct+=int(r["correct"])
        require(correct==int(row["correct"]) and total<=float(row["total_ms"])+1
                and count==int(row["count"]) and groups==int(row["groups"]),"invalid worker totals")
    require(results==expected,"missing worker data")


def check_stats(row):
    nll,entropy,peak,uncertain=map(float,(row["mean_nll"],row["mean_entropy"],
                                           row["max_nll"],row["max_entropy"]))
    require(0<=int(row["below_half"])<=int(row["output"]) and 0<=nll<=peak<math.inf and
            0<=entropy<=uncertain<=math.log(202048)+1e-4,"invalid token statistics")


def check_votes(root,meta):
    from perigee_vote import vote
    from perigee_math import SHA,TRAIN_SHA
    import random
    policy=vote.Policy(**meta['policy'])
    train=meta['train']
    n=meta['count']
    total=7473 if train else 1319
    order=list(range(total))
    random.Random(meta['split_seed']).shuffle(order)
    require(policy.mode=='integer' and meta['fixture']==(TRAIN_SHA if train else SHA) and 0<n<=total,
            "invalid voting data")
    rounds=set(range(1,meta['rounds']+1))
    data=defaultdict(lambda:defaultdict(list))
    groups=defaultdict(list)
    shared={}
    for r in records(root/'attempts.csv'):
        rep,index,seq,group=(int(r[k]) for k in ('round','index','attempt','group'))
        require(rep in rounds and 0<=index<n and int(r['id'])==order[index] and group>0 and
                int(r['seed'])==vote.job_seed(policy.seed,index,seq) and
                seq==len(data[rep][index])<policy.samples,"invalid vote request")
        ref=(r['expected'],r['input_sha256'],int(r['prompt']))
        require(ref==shared.setdefault(index,ref) and ref[2]>0 and
                re.fullmatch('-?[0-9]+',ref[0]) and re.fullmatch('[a-f0-9]{64}',ref[1]) and
                re.fullmatch('[a-f0-9]{64}',r['visible_sha256']),"vote input mismatch")
        p=r['predicted']
        why=r['why']
        size=int(r['output'])
        require(why in ('stop','length','empty') and 0<size<=meta['max_tokens'] and
                (not p or why=='stop' and re.fullmatch('-?[0-9]+',p)) and
                (why!='length' or size==meta['max_tokens']),"invalid vote completion")
        g=('exact' if p==ref[0] else 'wrong' if p else 'format') if why=='stop' else why
        require(g==r['grade'],"invalid vote grade")
        check_stats(r)
        data[rep][index].append(dict(key=p,output_tokens=size,grade=g,
            below_half=int(r['below_half']),mean_nll=float(r['mean_nll']),
            mean_entropy=float(r['mean_entropy']),max_entropy=float(r['max_entropy'])))
        groups[rep,group].append(r)
    elapsed=defaultdict(float)
    queues=defaultdict(int)
    for r in records(root/'vote_queues.csv'):
        rep,group=int(r['round']),int(r['group'])
        rows=groups.pop((rep,group),[])
        t=float(r['queue_ms'])
        queues[rep]+=1
        require(rep in rounds and group==queues[rep] and 0<len(rows)==int(r['requests'])<=4096
                and int(r['output'])==sum(int(j['output']) for j in rows)
                and all(0<float(j['finish_ms'])<=t+1 and
                        float(r['temperature'])==(policy.temperature if int(j['attempt']) else 0)
                        for j in rows),"vote queue accounting")
        elapsed[rep]+=t
    require(not groups and set(data)==rounds,"missing vote queues")
    choices=defaultdict(dict)
    for r in records(root/'choices.csv'):
        rep,index=int(r['round']),int(r['index'])
        require(rep in rounds and 0<=index<n and index not in choices[rep],"duplicate vote")
        choices[rep][index]=r
    for summary in records(root/'votes.csv'):
        rep=int(summary['round'])
        require(rep in rounds and len(choices[rep])==len(data[rep])==n,"missing voting results")
        rounds.remove(rep)
        selected=set(vote.select([data[rep][i][0] for i in range(n)],policy))
        totals=dict(count=n,correct=0,initial=0,gained=0,lost=0,abstained=0,
                    retried=len(selected),attempts=0,output=0)
        for index,row in choices[rep].items():
            history=data[rep][index]
            expected=shared[index][0]
            samples=len(history)
            require(samples%2 and (samples>1)==(index in selected) and
                    all(vote.followup(history[:s],policy.samples) for s in range(3,samples,2))
                    and (samples==1 or not vote.followup(history,policy.samples)),
                    "vote selection or early stopping changed")
            winner,matches=vote.choose(history,policy.majority)
            predicted='' if winner is None else history[winner]['key']
            old=history[0]['grade']=='exact'
            correct=predicted==expected
            size=sum(r['output_tokens'] for r in history)
            grade=('exact' if correct else 'wrong') if predicted else 'abstain'
            require(int(row['id'])==order[index] and row['expected']==expected and
                    row['first']==history[0]['key'] and row['predicted']==predicted and row['grade']==grade and
                    int(row['samples'])==samples and int(row['matching'])==matches and
                    int(row['valid'])==sum(bool(r['key']) for r in history) and int(row['output_tokens'])==size and
                    row['selected']==('' if winner is None else str(winner)),"bad vote decision")
            totals['correct']+=correct
            totals['initial']+=old
            totals['gained']+=correct and not old
            totals['lost']+=old and not correct
            totals['abstained']+=winner is None
            totals['attempts']+=samples
            totals['output']+=size
        ms=float(summary['queue_ms'])
        require(all(int(summary[k])==v for k,v in totals.items()) and
                0<elapsed[rep]<=ms+1<=float(summary['wall_ms'])+2,"vote summary disagrees")
        match_rate(ms/1000,float(summary['correct_per_minute']),60*totals['correct'])
    require(not rounds,"missing vote summaries")


def check_math(root,meta):
    from perigee_math import SHA,TRAIN_SHA
    ctx=check_placement(meta,math=True)
    train=meta.get('train',False)
    require(meta['fixture']==(TRAIN_SHA if train else SHA) and
            0<meta['count']<=(7473 if train else 1319),"invalid math fixture")
    expected=set(itertools.product(range(1,meta['rounds']+1),meta["configs"]))
    grouped=defaultdict(list)
    for r in records(root/"problems.csv"):
        grouped[int(r["round"]),r["config"]].append(r)
    require(set(grouped)==expected,"incomplete math grid")
    truth={}
    for r in records(root/"math.csv"):
        check_queue_gpu(meta,r)
        key=(int(r["round"]),r["config"])
        require(key in expected,"duplicate math run")
        expected.remove(key)
        data=grouped[key]
        check_library(meta,key[1],r,data)
        n=meta["count"]
        check_pool_counters(meta,r,n)
        require(n==len(data)==int(r["count"])==len(set(d["id"] for d in data)) and
                sorted(int(d["index"]) for d in data)==list(range(n)),"incomplete math run")
        for d in data:
            x=(d["id"],d["input_sha256"],d["prompt"],d["expected"])
            require(truth.setdefault(d["index"],x)==x and 0<=int(d["id"])<(7473 if train else 1319) and
                    re.fullmatch("-?[0-9]+",d["expected"]) and re.fullmatch("[0-9a-f]{64}",d["input_sha256"])
                    and int(d["prompt"])>0,"changed math input")
            if ctx:
                require(int(d["prompt"])+meta["limit"]<=ctx,"math input exceeds the configured context")
            if meta.get("token_stats"): check_stats(d)
            complete=d["why"]=="stop"
            p=d["predicted"]
            require((not p or complete and re.fullmatch("-?[0-9]+",p)) and d["why"] in ("stop","empty","length")
                    and 0<int(d["output"])<=meta["limit"] and
                    (d["why"]!="length" or int(d["output"])==meta["limit"]),"invalid integer or truncation")
            grade=("exact" if p==d["expected"] else "wrong" if p else "format") if complete else d["why"]
            require(d["grade"]==grade,"bad numeric grade")
        ok=sum(x["grade"]=="exact" for x in data)
        require(int(r["correct"])==ok and int(r["wrong"])==sum(x["grade"]=="wrong" for x in data) and
                int(r["truncated"])==sum(x["grade"]=="length" for x in data) and
                int(r["invalid"])==sum(x["grade"] in ("format","empty") for x in data) and
                int(r["output"])==sum(int(x["output"]) for x in data) and
                math.isclose(float(r["accuracy"]),ok/n),"math total disagrees")
        t=[float(x["finish_ms"]) for x in data]
        ms=float(r["queue_ms"])
        require(0<min(t) and max(t)<=ms+1 and ms<=float(r["wall_ms"])+1 and
                math.isclose(min(t),float(r["first_ms"])) and math.isclose(median(t),float(r["median_ms"])),
                "math completion times")
        match_rate(ms/1000,float(r["correct_per_minute"]),60*ok)
    require(not expected,"missing math summaries")


def check_scores(root):
    for name in ("quality","depth"):
        path=root/f"{name}.csv"
        if not path.is_file():
            continue
        groups=defaultdict(dict)
        for r in records(path):
            key=(r.get("source"),r.get("first"),r.get("last"))
            g=groups[key]
            require(r["cache"] not in g,"duplicate score group")
            g[r["cache"]]=r
        for key,g in groups.items():
            require(set(g)=={"fp16","q8","q6","q4"}, f"incomplete precision grid {key}")
            ref=g["fp16"]
            require(float(ref["top1_agreement"])==1 and float(ref["mean_abs_nll_error"])==0,
                    "FP16 self-comparison failed")
            for r in g.values():
                require(r["input_sha256"]==ref["input_sha256"] and r["scored"]==ref["scored"] and
                        int(r["scored"])>0, f"unmatched score inputs {key}")
                require(0<=float(r["top1_agreement"])<=1 and 0<=float(r["next_token_accuracy"])<=1,
                        "invalid accuracy")
                require(math.isclose(math.exp(float(r["mean_nll"])),float(r["perplexity"])) and
                        math.isclose(float(r["relative_ppl"]),float(r["perplexity"])/float(ref["perplexity"])),
                        "incorrect perplexity")
    traces={}
    for name in ("fidelity","external"):
        path=root/f"{name}.csv"
        if not path.is_file():
            continue
        seen=set()
        for r in records(path):
            key=r["case"],r["config"]
            source=(r["input_sha256"],r["tokens_sha256"],r["output"])
            require(key not in seen and traces.setdefault(key,source)==source,"unmatched generated sequence")
            seen.add(key)
            n=int(r.get("checked",r["output"]))
            require(0<n<=int(r["output"]) and 0<=int(r["same_top1"])<=n and
                    math.isclose(int(r["same_top1"])/n,float(r["top1_agreement"])),
                    "incorrect agreement rate")
        require(seen==set(traces),"missing replay")


def check_links(root,meta):
    from perigee_links import chains, questions
    log,records_by_id=chains(meta["records"],meta["seed"])
    require(hashlib.sha256(log.encode()).hexdigest()==meta["log_sha256"] and len(log.encode())==meta["log_bytes"],
            "regenerated shipping log differs")
    numbers={s:i for i,s in enumerate(log.splitlines(),1)}
    jobs=list(questions(records_by_id,meta["count"],meta["seed"]+21))
    keys=set(itertools.product(range(1,meta["rounds"]+1),meta["configs"]))
    replies=defaultdict(dict)
    for r in records(root/"chains.csv"):
        k=(int(r["round"]),r["config"])
        i=int(r["index"])
        require(k in keys and 0<=i<len(jobs) and i not in replies[k],"wrong chain identity")
        kind,_,expected,needed=jobs[i]
        require(r["expected"]==expected and r["case"]==kind and
                r["required"]=='/'.join(str(numbers[s]) for s in needed),"chain reference mismatch")
        check_ranges(r)
        require(all(int(value.split('-')[1])<=len(numbers) for value in r["ranges"].split('|')),
                "invalid chain evidence")
        grade=r["finish"]=="stop" and r["answer"]==expected
        require(int(r["exact"])==grade and (r["finish"]=="plan")==meta["plan_only"] and
                (int(r["written"])==0)==meta["plan_only"] and 0<float(r["ms"]) and int(r["read"])>0,
                "invalid chain answer")
        if k[1] in ('literal','linked'):
            require(0<int(r["source_tokens"])<=meta["budget"] and
                    0<=int(r["depth"])<=(meta["hops"] if k[1]=="linked" else 0) and
                    0<=float(r["search_ms"])<=float(r["ms"])+1,"invalid linked search")
        else:
            require(k[1] in ('full','sections') and int(r["coverage"])==1 and
                    not r["source_tokens"] and not r["depth"],"invalid full chain")
        replies[k][i]=r
    for r in records(root/"links.csv"):
        k=(int(r["round"]),r["config"])
        items=replies[k].values()
        require(k in keys and len(items)==len(jobs)==int(r["count"]),"missing chain rows")
        keys.remove(k)
        queue=float(r["queue_ms"])
        require(int(r["coverage"])==sum(int(v["coverage"]) for v in items) and
                (not r["exact"] if meta["plan_only"] else
                  int(r["exact"])==sum(int(v["exact"]) for v in items)) and
                max(float(v["ms"]) for v in items)<=queue+1 and 0<queue<=float(r["wall_ms"])+1,
                "incorrect chain totals")
    require(not keys,"incomplete chains")


def check_sections(root,meta):
    from perigee_context import KEYS,UPDATED
    base={"cold","unchanged","begin","end","change_key","undo_key"}
    if meta["insert"]: base.update({"tail_edit","undo_tail","insert","delete"})
    if meta["rebuild"]: base.add("rebuilt_key")
    if meta["insert"] and meta["rebuild"]: base.add("rebuilt_insert")
    keys=set(itertools.product(meta["lengths"],range(1,meta["rounds"]+1),base))
    builds={}
    checksum={}
    def key(row):
        return int(row["length"]),int(row["round"]),row["event"]
    for r in records(root/"sections.csv"):
        k=key(r)
        require(k in keys and k not in builds and k[2] not in ("begin","end"),"duplicate section")
        n=int(r["read"])
        kept=int(r["kept"])
        fresh=k[2] in ("cold","rebuilt_insert","rebuilt_key")
        crc=(int(r["bytes"]),int(r["checksum"]))
        require(int(r["fresh"])==fresh and (not fresh or not kept) and
                (n==0)==(k[2]=="unchanged") and n>=0 and 0<=int(r["moved"])<=kept and
                0<=int(r["replay"])<512*int(r["count"]) and int(r["replay"])%512==0 and
                crc[0]>0 and 0<=crc[1]<2**32 and checksum.setdefault(r["prefix_sha256"],crc)==crc,
                "section rebuild mismatch")
        require(0<float(r["ms"]) and 0<float(r["save_ms"]) and
                float(r["ms"])+float(r["save_ms"])<=float(r["client_ms"])+1,
                "invalid section build time")
        builds[k]=r
    matched={}
    for r in records(root/"section_answers.csv"):
        k=key(r)
        require(k in keys,"bad section answer key")
        keys.remove(k)
        tag=k[2]
        zone={"begin":"A","end":"C"}.get(tag,"B")
        changed=tag in ("change_key","rebuilt_key","insert","rebuilt_insert","delete")
        prompt=int(r["prompt"])
        require((prompt>k[0] if tag in ("insert","rebuilt_insert") else prompt==k[0])
                and r["zone"]==zone and r["expected"]==(UPDATED if changed else KEYS[zone])
                and 0<=int(r["exact"])<=int(r["eos"])<=1 and int(r["output"])>0
                and int(r["read"])+int(r["kept"])==prompt and 0<int(r["read"])<=meta["tail"],
                "invalid section answer")
        built=saved=0.
        if tag not in ("begin","end"):
            b=builds.get(k)
            require(b and b["prefix_sha256"]==r["prefix_sha256"] and
                    int(b["kept"])+int(b["read"])==prompt-meta["tail"]==int(r["kept"]),
                    "incorrect section accounting")
            built,saved=float(b["ms"]),float(b["save_ms"])
        identity=(r["input_sha256"],r["prefix_sha256"])
        alias=dict(undo_tail="cold",unchanged="cold",undo_key="cold",delete="change_key",
                   rebuilt_key="change_key",rebuilt_insert="insert").get(tag,tag)
        require(matched.setdefault((k[0],alias),identity)==identity and r["prefix_sha256"] in checksum,
                "document changed during repeat")
        require(0<float(r["question_ms"])<=float(r["answer_ms"])+1 and
                abs(float(r["ttft_ms"])-built-float(r["question_ms"]))<.001 and
                saved==float(r["save_ms"]) and built+saved+float(r["answer_ms"])<=float(r["client_ms"])+2,
                "invalid section latency")
    require(not keys,"incomplete section study")


def check_pool(root,meta):
    from perigee_pool import WIDTH,BUDGET,CONTEXT,SEED
    modes=set(meta["modes"])
    require(modes and modes<={"fp16","q4","q6","q8"} and len(modes)==len(meta["modes"])
            and meta["width"]==WIDTH and meta["budget"]==BUDGET and meta["context"]==CONTEXT
            and meta["seed"]==SEED and meta["temperatures"]==[0,.7],"invalid memory pool study")
    grid=set(itertools.product(modes,[0,BUDGET],meta["temperatures"]))
    rows=defaultdict(dict)
    inputs={}
    answers={}
    def key(r):
        return r["mode"],int(r["budget"]),float(r["temperature"])
    for row in records(root/"pool_tokens.csv"):
        k=key(row)
        i=int(row["index"])
        x=row["input_hash"]
        n=int(row["count"])
        result=(n,row["output_hash"])
        require(k in grid and i not in rows[k] and 0<=i<WIDTH
                and 0<n<=int(row["limit"])==168+i%5 and int(row["equal"])==1
                and re.fullmatch("[0-9a-f]{64}",x) and re.fullmatch("[0-9a-f]{64}",result[1])
                and inputs.setdefault(i,x)==x and answers.setdefault((k[0],k[2],i),result)==result,
                "memory pool token mismatch")
        rows[k][i]=n
    for row in records(root/"pool.csv"):
        k=key(row)
        pages=int(row["peak_pages"])
        paused=int(row["paused_rows"])
        require(k in grid and len(rows[k])==WIDTH and int(row["changes"])==0
                and sum(rows[k].values())==int(row["output"])
                and 0<float(row["ms"])<math.inf and int(row["steps"])>=max(rows[k].values())
                and 0<float(row["vram_mib"])<math.inf and
                ((k[1] and paused>0 and 0<pages<=(k[1]-WIDTH)//64) or
                 (not k[1] and not paused and not pages)), "memory pool accounting error")
        grid.remove(k)
    require(not grid and len(set(inputs.values()))==WIDTH,"incomplete memory pool study")


def check_basalt(root,meta):
    verify_guard_limits(meta)
    from perigee_basalt import SOURCE, HASHES, SPECS, CONTEXT
    from perigee_duel import CONTROLS
    import carnelian
    backend=meta.get("backend","after")
    host=meta.get('host_embeddings',False)
    width=meta.get('series_rows')
    require(type(host) is bool and (not host or backend=="after") and
            (width is None or (backend=="after" and type(width) is int and width in (0,32,64,128,256,512))),
            "invalid Perigee community settings")
    if meta.get("gumbel"):
        require(backend=="after" and not meta["greedy"],"unsupported sampler comparison")
    context=66048 if backend in CONTROLS or meta.get("align_context") else CONTEXT
    load_mode,ubatch=meta.get("llama_load_mode"),meta.get("llama_draft_ubatch")
    require((load_mode is None or (backend in CONTROLS and load_mode in ("mmap","none")))
            and (ubatch is None or (backend in CONTROLS and CONTROLS[backend][2]
                 and ubatch in (64,128,256,512,1024))), "invalid llama.cpp loading options")
    require(backend in ("after",*CONTROLS,*carnelian.CONFIGS) and
            (backend not in carnelian.CONFIGS or (meta["car_source"]==carnelian.VERSION and meta["cache"]=="fp16")),
            "invalid community control")
    require(meta["source"]==SOURCE and meta["sha256"]==HASHES and meta["context"]==context
            and meta["top_k"]==20 and meta["top_p"]==.95 and meta["cache"] in {"fp16","q8"}
            and re.fullmatch("[a-f0-9]{64}",meta["binary"]) and 0<=meta["cutoff"]<=1
            and meta["rounds"]>0, "invalid community benchmark settings")
    cases=meta["cases"]
    require(len(cases)==len(set(cases)) and set(cases)<=set(SPECS)
            and (not meta["full_json"] or cases==["struct"]), "invalid community case list")
    expected=[(i,c) for i in range(1,meta["rounds"]+1) for c in SPECS if c in cases]
    counts=dict(conv=164,struct=223,prose=148,pp16=16546,pp64=65698)
    seen={}
    minimum=meta.get("idle_mib",0)
    wait=meta.get("idle_wait",0)
    require(type(minimum) is int and minimum>=0 and (not minimum or meta.get("telemetry"))
            and type(wait) is int and wait>=0 and (not wait or minimum),"invalid GPU preflight")
    rows=records(root/"basalt.csv")
    require(expected==[(int(r["rep"]),r["case"]) for r in rows], "missing, reordered or repeated workloads")
    for r in rows:
        case=r["case"]
        if meta.get('telemetry'):
            require(0<float(r["dedicated_mib"])<=float(r["capacity_mib"])
                    and 0<=float(r["shared_mib"])<math.inf and 0<=float(r["other_engine_pct"])<math.inf
                    and int(r["gpu_samples"])>0, "invalid GPU measurements")
        if minimum:
            require(int(r["spare_mib"])>=minimum and 0<=float(r["busy_pct"])<=5,
                    "GPU busy before launch")
        limit,temp=SPECS[case]
        if meta["full_json"]:
            limit=16384
        if meta["greedy"]:
            temp=0.
        p,n=int(r["prompt"]),int(r["output"])
        require(p==counts[case] and int(r["limit"])==limit and 0<n<=limit and float(r["temperature"])==temp
                and int(r["seed"])==meta["seed"]+int(r["rep"])-1 and int(r["kept"])==0
                and int(r["read"])==p and r["stopped"]=="False" and r["eog"] in ("True","False")
                and (r["eog"]=="True" or n==limit), "inconsistent community counts")
        for field in ("input_sha256","output_sha256","answer_sha256"):
            if field!="answer_sha256" or r[field]:
                require(re.fullmatch("[a-f0-9]{64}",r[field]), "invalid community digest")
        grade=r["grade"]
        if case.startswith("pp"):
            require(grade=="rate", "unexpected prefill grade")
        else:
            require(seen.setdefault(case,r["input_sha256"])==r["input_sha256"], "changed decode input")
            if grade=="capped":
                require(n==limit and r["eog"]=="False" and not r["answer_sha256"], "invalid capped reply")
            elif grade=="malformed":
                require(not r["answer_sha256"] and r["eog"]=="True", "unaccounted reply")
            else:
                require(r["eog"]=="True" and r["answer_sha256"] and
                        grade in (("exact","wrong") if case=="struct" else ("review",)), "invalid community grade")
        if case=="struct":
            require(0<=int(r["correct_rows"])<=200 and (grade!="exact" or int(r["correct_rows"])==200),
                    "invalid structured record count")
        else:
            require(not r["correct_rows"], "spurious structured record count")
        pre,dec=float(r["prefill_ms"]),float(r["decode_ms"])
        require(0<float(r["load_ms"])<math.inf and pre==float(r["ttft_ms"])
                and pre+dec<=float(r["wall_ms"])+1<=float(r["elapsed_ms"])+2<math.inf,
                "invalid community timings")
        match_rate(pre/1000,float(r["prefill_tps"]),p)
        if n>1:
            match_rate(dec/1000,float(r["decode_tps"]),n-1)
        else:
            require(dec==float(r["decode_tps"])==0, "single token has decode time")
        require(0<=int(r["accepted"])<=int(r["drafted"]) and
                0<=int(r.get("series_accepted",0))<=int(r["copies"])<=int(r["lookup"])
                and int(r.get("series_accepted",0))<=int(r.get("series_proposed",0))<=int(r["lookup"])
                and int(r["copies"])+int(r["accepted"])<n, "invalid acceptance counts")


def check_sampling(root,meta):
    from perigee_sampling import BASE_SEED, LIMIT, OPTIONS, PROMPTS, fingerprint, schedule
    verify_guard_limits(meta)
    context=meta.get('context',32768)
    require(context in (4096,8192,32768) and meta.get('prefill_chunk') in (None,512,1024,2048)
            and type(meta.get('host_embeddings',False)) is bool and
            ('context' not in meta or 'telemetry' in meta), "invalid sampler runtime settings")
    require(meta["seed"]==BASE_SEED and meta["limit"]==LIMIT and meta["options"]==OPTIONS
            and meta["rounds"]>0 and meta["top_k"]==20 and meta["top_p"]==.95
            and meta["prompt_sha256"]==fingerprint(PROMPTS) and re.fullmatch("[a-f0-9]{64}",meta["binary"]),
            "changed sampling study settings")
    rows=records(root/"sampling.csv")
    require(len(rows)==len(PROMPTS)*meta["rounds"]*len(OPTIONS),"missing sampling comparison")
    seen={}
    for row,expected in zip(rows,schedule(meta["rounds"]),strict=True):
        idx=int(row["idx"])
        require((int(row["rep"]),idx,row["kind"],int(row["seed"]),float(row["temperature"]),row["mode"])==expected,
                "sampling order or parameters changed")
        prompt=int(row["prompt"]),row["input_sha256"]
        if 'telemetry' in meta:
            check_queue_gpu(meta,row)
        require(0<prompt[0]<=context-LIMIT and seen.setdefault(idx,prompt)==prompt and
                all(re.fullmatch("[a-f0-9]{64}",row[k]) for k in ("input_sha256","output_sha256")),
                "sampling input or digest changed")
        count=int(row["output"])
        require(0<int(row["steps"])<count<=LIMIT and 0<=int(row["accepted"])<=int(row["proposed"])
                and int(row["eog"]) in (0,1) and (count==LIMIT or int(row["eog"]))
                and 0<float(row["decode_ms"])<=float(row["wall_ms"])<math.inf,"invalid sampled reply")
        match_rate(float(row["decode_ms"])/1000,float(row["decode_tps"]),count-1)


def check_variants(root,meta):
    from perigee_variants import CASES,WIDTHS,QUEUE,schedule,settings_for
    from perigee_duel import SEED
    expected=[]
    cases,windows=meta['cases'],meta['windows']
    digest=lambda s: re.fullmatch('[0-9a-f]{64}',s)
    require(meta['seed']==SEED and meta['rounds']>=1 and meta['width'] in {2,4,8,12,16,32,64} and digest(meta['binary'])
            and cases and len(set(cases))==len(cases) and set(cases)<=set(CASES)
            and set(meta['input_sha256'])==set(cases) and all(map(digest,meta['input_sha256'].values()))
            and len(set(windows))==len(windows) and set(windows)<={0,*WIDTHS},'invalid variant settings')
    context=meta.get("context")
    require(context is None or (type(context) is int and
            max(1024,meta.get("prefill_chunk") or 0)<=context<=131072),
            "invalid verifier context")
    private_records=meta.get('private_records',23)
    require(type(private_records) is int and 1<=private_records<=72, 'invalid number of private records')
    pool=meta.get("batch_pool",0)
    require(type(pool) is int and (pool==0 or (4352<=pool<=524288 and set(cases)<=set(QUEUE))) and
            meta.get("prefill_chunk") in (None,512,1024,2048) and type(meta.get("host_embeddings",False)) is bool,
            "invalid verifier allocation")
    use_draft=meta.get('batch_draft',False)
    require(type(use_draft) is bool and (not use_draft or
            (meta['width']<=8 and set(cases)<=set(QUEUE))), 'invalid draft queue')
    for queue in (False,True):
        for case in cases:
            if queue!=(case in QUEUE):
                continue
            plan=settings_for(case,windows)
            require(plan,'missing settings')
            for rep,order in schedule(plan,meta['rounds']):
                expected.extend((case,rep,i,setting) for i,setting in enumerate(order))
    rows=records(root/'variants.csv')
    grid=[(r['case'],int(r['rep']),int(r['slot']),int(r['setting'])) for r in rows]
    require(expected==grid,'incomplete or reordered experiment')
    first={}
    for r in rows:
        c=r['case']
        n=int(r['output'])
        check_queue_gpu(meta,r)
        key=(r['output_sha256'],n,r['grade'])
        diff=int(r['different'])
        require(digest(key[0]) and n>0 and 0<float(r['ms'])<math.inf and int(r['steps'])>0 and
                0<=int(r['accepted'])<=int(r['proposed']) and int(r['accepted'])<n and
                (key==first.setdefault(c,key))==(diff==0),'invalid variant measurements')
        if c in QUEUE:
            pages=int(r['peak_pages'])
            require(0<=pages<=pool//64 and int(r['paused_rows'])>=0 and
                    (pages or int(r['paused_rows'])==0), 'invalid page counts')
            require(r['grade']=='tokens' and diff==0 and not r['decode_ms'] and
                    (int(r['setting']) or not int(r['proposed'])), 'queue lost token identity')
        else:
            require(diff in (0,1) and r['grade'] in ('exact','wrong')
                    and 0<=float(r['decode_ms'])<=float(r['ms']),'invalid serial variant')


def check_projections(root):
    pairs=records(root/'projections.csv')
    require(len(pairs)==80,'incomplete projection timing')
    for i,r in enumerate(pairs):
        k=4096 if i<40 else 19968
        require(int(r['input'])==k and int(r['pair'])==i%40+1 and
                r['first']==('wide' if i%2 else 'narrow'),'unexpected projection order')
        require(int(r['iterations'])==(88 if k==4096 else 22) and
                int(r['channels_checked'])==11*16*6656,'unexpected projection size')
        require(all(0<float(r[key])<math.inf for key in ('wide_us','narrow_us')),
                'invalid projection timing')


def check_gates(root):
    pairs = records(root/"gates.csv")
    widths = (16,32,64,128,256,512,1024)
    require(len(pairs)==28*len(widths), "incomplete gate timing")
    for i,row in enumerate(pairs):
        m=widths[i//28]
        require(int(row["rows"])==m and int(row["pair"])==i%28+1 and
                row["first"]==("split" if i%2 else "fused"), "unexpected gate pair")
        iterations=20 if m<=32 else 10 if m<=128 else 5
        require(int(row["iterations"])==iterations and int(row["channels_checked"])==5*m*19968,
                "unexpected gate size")
        require(all(0<float(row[field])<math.inf for field in ("split_us","fused_us")),
                "invalid gate timing")


def audit(root, input_file=None):
    tables=sorted((p for p in root.iterdir() if p.is_file() and p.name.endswith(".csv")),
                  key=lambda p:p.name)
    require(tables, f"no results in {root}")
    count=sum(len(records(t)) for t in tables)
    if (root/"loads.csv").exists():
        verify(root,input_file)
    if (root/"gates.csv").exists():
        check_gates(root)
    if (root/'projections.csv').exists():
        check_projections(root)
    if (root/"sampling.csv").exists():
        check_sampling(root,read_json(root/"settings.json"))
    if (root/"variants.csv").exists():
        check_variants(root,read_json(root/"settings.json"))
    if (root/"basalt.csv").exists():
        check_basalt(root,read_json(root/"settings.json"))
    if (root/"pool.csv").exists():
        check_pool(root,read_json(root/"settings.json"))
    if (root/"links.csv").exists():
        check_links(root,read_json(root/"settings.json"))
    if (root/"sections.csv").exists():
        check_sections(root,read_json(root/"settings.json"))
    if (root/"batches.csv").exists():
        check_batches(root,read_json(root/"settings.json"))
    if (root/"learned.csv").exists() or (root/"lexical.csv").exists():
        check_learned(root,read_json(root/"settings.json"))
    if (root/"workers.csv").exists():
        check_workers(root,read_json(root/"settings.json"))
    if (root/"votes.csv").exists():
        check_votes(root,read_json(root/"settings.json"))
    if (root/"math.csv").exists():
        check_math(root,read_json(root/"settings.json"))
    if (root/"labels.csv").exists():
        check_labels(root,read_json(root/"settings.json"))
    if (root/"retrieval.csv").exists():
        check_retrieval(root,read_json(root/"settings.json"))
    if (root/"samples.csv").exists() and (root/"settings.json").exists():
        meta=read_json(root/"settings.json")
        if "corpus_sha256" in meta or "ledger_sha256" in meta:
            check_search(root,meta)
        elif "questions" in meta:
            check_startup(root,meta)
    check_scores(root)
    return count


def hashes(root):
    if isinstance(root,zipfile.Path):
        return {name:sha256(root/name) for name in sorted(root.root.namelist())
                if name!="archive.json" and not name.endswith("/")}
    return {p.relative_to(root).as_posix():sha256(p)
            for p in sorted(root.rglob("*")) if p.is_file() and p!=root/"archive.json"}


def pack(out, dirs):
    require(dirs and len(set(p.name for p in dirs))==len(dirs),"choose distinct studies")
    out.mkdir(parents=True,exist_ok=False)
    # Keep archived byte digests stable across Git checkouts on Windows.
    (out/".gitattributes").write_text("* text eol=lf\n",encoding="ascii",newline="\n")
    studies={}
    for src in dirs:
        require(src.is_dir() and re.fullmatch(r"[A-Za-z0-9_-]+",src.name),"invalid study directory")
        original=audit(src)
        dest=out/src.name
        dest.mkdir()
        for table in src.glob("*.csv"):
            # Archive as UTF-8 with LF line endings, including on Windows.
            dest.joinpath(table.name).write_text(table.read_text(encoding="utf-8"),
                                               encoding="utf-8",newline="\n")
        for name in ("settings.json","visible.json"):
            if (src/name).exists():
                data=read_json(src/name)
                write_json(dest/name,normalize_paths(data) if name=="settings.json" else data)
        if (src/"loads.csv").exists():
            prompts=prompt_fingerprints(read_json(src/"inputs.json"))
            write_json(dest/"prompt_fingerprints.json",prompts)
            (dest/"REPORT.md").write_text(summarize(*verify(dest)), encoding="utf-8",newline="\n")
        studies[src.name]=audit(dest)
        require(studies[src.name]==original,"row count changed")
    write_json(out/"archive.json",dict(version=1,studies=studies,files=hashes(out)))


def check(root,inputs=None):
    meta=read_json(root/"archive.json")
    require(meta["version"]==1 and meta["files"]==hashes(root),"archive file list or digest mismatch")
    names=sorted(p.name for p in root.iterdir() if p.is_dir())
    require(names and names==sorted(meta["studies"]),"study list changed")
    for name in names:
        require(audit(root/name,inputs)==meta["studies"][name], f"row count changed in {name}")
    return len(names),sum(meta["studies"].values())


def pack_zip(out, dirs, inputs=None):
    """Create a reproducible ZIP, preserving the loose archive's exact hashes."""
    with tempfile.TemporaryDirectory(prefix="perigee-runs-") as tmp:
        root=Path(tmp)/"results"
        pack(root,dirs)
        check(root,inputs)
        out.parent.mkdir(parents=True,exist_ok=True)
        with zipfile.ZipFile(out,"x",compression=zipfile.ZIP_DEFLATED) as z:
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    info=zipfile.ZipInfo(p.relative_to(root).as_posix())
                    info.create_system=3
                    info.external_attr=0o100644 << 16
                    z.writestr(info,p.read_bytes(),compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)


def zip_root(z):
    # Documents are read through zipfile.Path. Never extract a member to disk.
    files=z.infolist()
    require(len(files)<=4096 and sum(m.file_size for m in files)<=128*1024*1024,
            "unexpected archive size")
    leaf=r"[A-Za-z0-9_-]+/[A-Za-z0-9_-]+\.(?:csv|json|md)"
    names=set()
    for m in files:
        require(m.filename in (".gitattributes","archive.json") or re.fullmatch(leaf,m.filename),
                "unexpected member name")
        require(m.filename.casefold() not in names,"duplicate member")
        names.add(m.filename.casefold())
    return zipfile.Path(z)


def activity_records(root):
    """Report complete configurations, never drop a slow pass from a comparison."""
    if (root/"loads.csv").exists():
        timings=records(root/"samples.csv")
        launches=records(root/"loads.csv")
    elif (root/"sampling.csv").exists():
        timings=launches=[dict(r,config=r["mode"],peak_shared_mib=r.get("peak_shared_mib",r.get("shared_mib","")))
                          for r in records(root/"sampling.csv")]
    elif ((root/"samples.csv").exists() and (root/"settings.json").exists()
          and "questions" in read_json(root/"settings.json")):
        timings=launches=[dict(r,config=r["mode"]) for r in records(root/"samples.csv")]
    elif (root/"variants.csv").exists():
        timings=launches=[dict(r,config=f"{r['case']}-{r['setting']}") for r in records(root/"variants.csv")]
    elif (root/"retrieval.csv").exists():
        args=read_json(root/"settings.json")["args"]
        timings=launches=[dict(r,config=args["cache"],peak_shared_mib=r.get("shared_mib",""))
                          for r in records(root/"retrieval.csv")]
    elif (root/"basalt.csv").exists():
        meta=read_json(root/"settings.json")
        # Decode cases can share a process. Use the observed range across
        # every timed interval. Count intervals, not independent launches.
        timings=launches=[dict(r,config=meta.get("backend","after"),
                               peak_shared_mib=r.get("shared_mib",""))
                          for r in records(root/"basalt.csv")]
    else:
        table=next((root/t for t in ("batches.csv","math.csv") if (root/t).exists()),None)
        if not table:
            return
        timings=launches=records(table)

    for cfg,(count,busy,low,high,causes) in sorted(telemetry_review(timings,launches).items()):
        yield [root.name,cfg,count,busy if busy is not None else "",low,high,
               " + ".join(causes) or "within limits"]


def write_activity(directories):
    out=csv.writer(sys.stdout,lineterminator="\n")
    out.writerow(("study","config","intervals","other_pct_max","shared_mib_min",
                  "shared_mib_max","review"))
    for directory in directories:
        out.writerows(activity_records(directory))


def inspect_archive(path,inputs=None,study=None,*,listing=False,table=None,activity=False):
    def inspect(root):
        counts=check(root,inputs)
        require(not (listing and study) and not (table and not study),"choose a study before a table")
        require(not activity or not (listing or table),"activity is a separate view")
        if listing or study or activity:
            studies=read_json(root/"archive.json")["studies"]
            if study:
                require(study in studies,"study missing")
            names=[study] if study else sorted(studies)
            if activity:
                write_activity(root/name for name in names)
                return counts
            for name in names:
                directory=root/name
                report=directory/"REPORT.md"
                tables={p.name:p for p in directory.iterdir() if p.is_file() and p.name.endswith(".csv")}
                if table:
                    require(table in tables,"CSV missing from study")
                    print(tables[table].read_text(encoding="utf-8"),end="")
                elif study and report.is_file():
                    print(report.read_text(encoding="utf-8"))
                else:
                    print(f"{name}  {studies[name]} rows  {', '.join(sorted(tables))}")
        return counts
    if path.is_file():
        with zipfile.ZipFile(path) as z:
            return inspect(zip_root(z))
    return inspect(path)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("directory",type=Path,help="Study archive directory or .zip file")
    view=ap.add_mutually_exclusive_group()
    view.add_argument("--list",action="store_true",help="List verified studies and CSV names")
    view.add_argument("--study",help="Show one verified comparison report or its available CSV names")
    ap.add_argument("--activity",action="store_true",help="Export activity and memory checks as CSV across supported studies or one --study")
    ap.add_argument("--table",help="Print an entire verified CSV by file name, with --study")
    ap.add_argument("--pack",nargs="+",type=Path,help="Create a new archive from these study directories")
    ap.add_argument("--inputs",type=Path,help="Check all comparisons against a shared set of token IDs")
    args=ap.parse_args()
    if args.activity and (args.list or args.table):
        ap.error("--activity cannot be combined with --table or --list")
    if args.table is not None and (not args.table or not args.study):
        ap.error("--table needs a CSV file name and --study")
    if args.pack:
        if args.directory.suffix.lower()==".zip":
            pack_zip(args.directory,args.pack,args.inputs)
        else:
            pack(args.directory,args.pack)
    n,total=inspect_archive(args.directory,args.inputs,args.study,listing=args.list,table=args.table,activity=args.activity)
    if args.table or args.activity:
        return
    print(f"Verified file hashes and row counts for {n} studies with {total} CSV records.")
    print("Where present, checked comparison grades and timings, batch totals and full-read reuse counts.")


if __name__=="__main__":
    main()
