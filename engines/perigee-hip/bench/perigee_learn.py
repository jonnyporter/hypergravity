"""Train local text classifiers and independently score their predictions.

The development split is sampled from the cleaned training file only.
The default evaluation uses the original TREC 10 test split. Use --banking
for the original PolyAI BANKING77 CSVs. All model
files and text examples stay in a temporary directory.
"""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import random
import re
import statistics
import subprocess
import tempfile
import threading
import time

from perigee_batch import elapsed_ms
from perigee_duel import ENGINE, SEED, append, append_rows, digest
from perigee_labels import TREC_LABELS, TREC_SHA
from perigee_native import Protocol, command, require, serve, worker_result
import runtime


TRAIN_SHA='9e4c8bdcaffb96ed61041bd64b564183d52793a8e91d84fc3a8646885f466ec3'
LABELS=list(TREC_LABELS)


BANK_TRAIN_SHA='b06e26ac675513959a63135f11b94ea7786ed02da65db93a5650d8838cbc664b'
BANK_TEST_SHA='d12d6e3bc4c3103966ae786dc435913c0c563dfa328f5a3646d0e62cfeeb474d'
BANK_LABELS_SHA='e919f977c41df2c670c5f921b982da9f8dde8aa162f2413b30413188b68a3227'


def bank_labels(labels):
    return len(labels)==77 and sorted(set(labels))==labels and \
        hashlib.sha256('\n'.join(labels).encode()).hexdigest()==BANK_LABELS_SHA


def read_banking(file,sha):
    require(digest(file)==sha,'expected original PolyAI BANKING77 CSV')
    with file.open(encoding='utf-8',newline='') as src:
        rows=[(r['category'],r['text']) for r in csv.DictReader(src)]
    require(bank_labels(sorted({y for y,_ in rows})) and all(t.strip() for _,t in rows),
            'invalid banking data')
    return rows


def unique_train(train,test):
    def key(text):
        return re.sub(r'[^a-z0-9]','',text.lower())
    skip={key(t) for y,t in test}
    seen={}
    for y,text in train:
        k=key(text)
        if not k or k in skip:
            continue
        if k in seen and seen[k][0]!=y:
            seen[k]=(None,'')
        else:
            seen.setdefault(k,(y,text))
    valid=[row for row in seen.values() if row[0] is not None]
    random.Random(SEED).shuffle(valid)
    return valid


def splits(args):
    if getattr(args,'banking',False):
        train=read_banking(args.train,BANK_TRAIN_SHA)
        test=read_banking(args.test,BANK_TEST_SHA)
        cleaned=unique_train(train,test)
        require((len(train),len(cleaned),len(test))==(10003,9941,3080),'wrong BANKING77 dataset')
        return cleaned[:args.count],test
    def read(file,sha):
        require(digest(file)==sha,'expected original Li and Roth question files')
        rows=[]
        for line in file.read_text(encoding='latin-1').splitlines():
            fine,text=line.split(' ',1)
            label=fine.split(':')[0]
            require(label in LABELS and text.strip(),'invalid question')
            rows.append((label,text.strip()))
        return rows
    train=read(args.train,TRAIN_SHA)
    test=read(args.test,TREC_SHA)
    cleaned=unique_train(train,test)
    require((len(train),len(cleaned),len(test))==(5452,5365,500),'wrong dataset')
    if args.dev:
        return cleaned[:1536],cleaned[1536:2048]
    return cleaned[:args.count],test


def metrics(truth,predicted,labels=LABELS):
    pairs=list(zip(truth,predicted,strict=True))
    require(all(t in labels and p in labels for t,p in pairs),'unknown class')
    actual=Counter(truth)
    guessed=Counter(predicted)
    correct=Counter(t for t,p in pairs if t==p)
    require(set(actual)==set(labels),'missing test class')
    return sum(correct.values()),statistics.mean(2*correct[t]/(actual[t]+guessed[t]) for t in labels)


def train(exe,env,rows,folder,out,depth,width):
    labels={y for y,_ in rows}
    examples=folder/'train.jsonl'
    examples.write_text(''.join(json.dumps(dict(prompt=text,label=y))+'\n' for y,text in rows),
                        encoding='utf-8')
    path=folder/f'head-{depth}.pgl'
    args=command(exe,'--batch',examples,'--fit-labels',path,'--feature-layers',depth,
                 '--parallel',width,'--ctx',1024)
    plan=json.loads(subprocess.check_output([*args,'--plan'],env=env,timeout=30))
    require(plan['requests']==len(rows) and plan['feature_layers']==depth
            and set(plan['label_names'])==labels and not path.exists(),'invalid training plan')
    with (out/f'layer-{depth}-fit.log').open('wb') as log:
        start=time.perf_counter_ns()
        result=subprocess.run(args,env=env,stderr=log,stdout=subprocess.PIPE,check=True,timeout=1200)
        wall=elapsed_ms(start)
    info=json.loads(result.stdout)
    require(info['event']=='trained' and info['examples']==len(rows) and info['feature_layers']==depth
            and info['label_names']==plan['label_names'] and set(info['label_names'])==labels
            and 0<info['extract_ms']+info['fit_ms']<=wall+1 and path.is_file(),'training failed')
    append(out/'fit.csv',dict(depth=depth,examples=len(rows),tokens=info['input_tokens'],
        solver=info.get("solver","cpu"),extract_ms=info['extract_ms'],fit_ms=info['fit_ms'],wall_ms=round(wall,4),
        file_bytes=path.stat().st_size,plan_bytes=plan['device_estimate_bytes']))
    print(f'L{depth} trained on {len(rows)} in {wall/1000:.2f} s, file {path.stat().st_size} bytes',flush=True)
    return path,info['label_names']


def check_route(rows,fraction):
    """Independently reconstruct which items should have reached the GPU."""
    require(0<fraction<=1 and len(rows)>0,'bad routing fraction or empty batch')
    ranked=[]
    actual=set()
    for i,row in enumerate(rows):
        value=float(row['lexical_margin'])
        flag=int(row['reviewed'])
        tokens=int(row['input_tokens'])
        require(0<=value<math.inf and flag in (0,1) and tokens>=0
                and (tokens>0)==bool(flag),'invalid routing record')
        ranked.append((value,i))
        if flag:
            actual.add(i)
    expected={i for _,i in sorted(ranked)[:math.ceil(fraction*len(rows))]}
    require(actual==expected,'incorrect routing order or review count')
    return len(actual)


def train_text(exe,rows,labels,folder):
    examples=folder/'train.jsonl'
    examples.write_text(''.join(json.dumps(dict(prompt=text,label=y))+'\n' for y,text in rows),
                        encoding='utf-8')
    path=folder/'head.pgt'
    start=time.perf_counter_ns()
    fit=json.loads(subprocess.check_output([exe,'--batch',examples,'--fit-labels',path],timeout=300))
    wall=elapsed_ms(start)
    names=fit['label_names']
    require(fit['event']=='trained' and fit['examples']==len(rows) and fit['features']>1
            and set(names)==set(labels) and len(names)==len(labels) and path.is_file()
            and 0<fit['train_ms']+fit['save_ms']<=wall+1,'invalid lexical fit')
    print(f"Perigee CPU, {fit['features']} features in {fit['train_ms']/1000:.3f} s",flush=True)
    return path,fit,wall


def evaluate(args,env,test,depth,path,labels,rep,text_head=None):
    items=[dict(id=i,prompt=text) for i,(_,text) in enumerate(test)]
    flags=['--classifier',path,'--parallel',args.width,'--ctx',1024]
    if text_head:
        flags+=['--lexical-head',text_head,'--gpu-fraction',args.gpu_fraction,'--text-weight',args.text_weight]
    key=dict(round=rep,depth=depth)
    with (args.output/f'{rep}-layer-{depth}.log').open('wb') as log:
        start=time.perf_counter_ns()
        with serve(args.exe,env,None,*flags,batch=True,log=log,timeout=300) as (client,ready):
            init=elapsed_ms(start)
            require(ready['label_names']==labels and ready['feature_layers']==depth
                    and ready['parallel']==args.width,'wrong worker model')
            if text_head:
                require(math.isclose(ready['gpu_fraction'],args.gpu_fraction,rel_tol=1e-6)
                        and math.isclose(ready['text_weight'],args.text_weight,rel_tol=1e-6),
                        'wrong classifier settings')
            begin=time.perf_counter_ns()
            client.send(dict(cmd='batch',id=rep,jobs=items))
            results,done=worker_result(client,rep,len(items))
            queue=elapsed_ms(begin)
        wall=elapsed_ms(start)
    require(not done['incomplete'] and done['output_tokens']==done['reused_tokens']==0,'unexpected reuse')
    route={}
    if text_head:
        route['reviews']=check_route(results,args.gpu_fraction)
    predictions=[]
    for i,(row,(y,text)) in enumerate(zip(results,test,strict=True)):
        raw=row['raw_scores']
        top=row['choice']
        ranked=sorted(raw,reverse=True)
        require(row['id']==row['index']==i and row['finish_reason']=='choice' and row['output_tokens']==0
                and 0<=top<len(labels) and row['answer']==labels[top]
                and len(raw)==len(labels) and all(map(math.isfinite,raw)) and raw[top]==ranked[0]
                and math.isclose(ranked[0]-ranked[1],row['margin'],abs_tol=1e-5)
                and 0<row['elapsed_ms']<=queue+1,'invalid classifier output')
        audit=dict(reviewed=int(row['reviewed']),lexical_margin=row['lexical_margin']) if text_head else {}
        predictions.append(dict(**key,**audit,index=i,expected=y,predicted=row['answer'],
            margin=row['margin'],input_tokens=row['input_tokens'],finish_ms=row['elapsed_ms']))
    append_rows(args.output/'predictions.csv',predictions)
    correct,f1=metrics([y for y,_ in test],[row['answer'] for row in results],labels)
    append(args.output/'learned.csv',dict(**key,**route,count=len(test),correct=correct,macro_f1=f1,
        ready_ms=round(init,4),queue_ms=round(queue,4),engine_ms=done['elapsed_ms'],
        wall_ms=round(wall,4),device_mib=ready['vram_mib'],shared=done['shared_tokens']))
    print(f'{rep} L{depth} {correct}/{len(test)} macro F1 {f1:.4f}, '
          f'queue {queue:.1f} ms, wall {wall:.1f} ms, {ready["vram_mib"]} MiB',flush=True)


def cpu_control(args,rows,test,labels):
    # No test class IDs or class text are sent to the control process.
    def clean(s):
        return s.replace('\n',' ').replace('\r',' ')
    lines=[f'{len(rows)} {len(test)} {len(labels)} {args.rounds}']
    lines.extend(f'{labels.index(y)} {clean(text)}' for y,text in rows)
    lines.extend(clean(text) for _,text in test)
    data=('\n'.join(lines)+'\n').encode()
    start=time.perf_counter_ns()
    raw=subprocess.check_output([args.exe],input=data,timeout=600)
    wall=elapsed_ms(start)
    fit,*results=map(json.loads,raw.splitlines())
    require(len(results)==args.rounds and fit['features']>0 and fit['train_ms']>0,'invalid TF-IDF fit')
    append(args.output/'lexical_fit.csv',dict(**fit,wall_ms=wall))
    print(f"TF-IDF + linear SVM, {fit['features']} features in {fit['train_ms']/1000:.3f} s",flush=True)
    truth=[y for y,_ in test]
    for rep,item in enumerate(results,1):
        require(all(type(i) is int and 0<=i<len(labels) for i in item['choices'])
                and item['queue_ms']>0,'invalid TF-IDF prediction')
        predicted=[labels[i] for i in item['choices']]
        correct,f1=metrics(truth,predicted,labels)
        append_rows(args.output/'lexical_predictions.csv',(
            dict(round=rep,index=i,expected=y,predicted=guess)
            for i,(y,guess) in enumerate(zip(truth,predicted,strict=True))))
        append(args.output/'lexical.csv',dict(round=rep,count=len(test),correct=correct,
                                               macro_f1=f1,queue_ms=item['queue_ms']))
        print(f"{rep} CPU {correct}/{len(test)} macro F1 {f1:.4f}, queue {item['queue_ms']:.2f} ms",flush=True)


def lexical(args,rows,test,labels,folder):
    """Measure fitting, saving, initial load, raw prediction and JSON round trips."""
    job=dict(cmd='batch',jobs=[dict(id=i,prompt=t) for i,(_,t) in enumerate(test)])
    start=time.perf_counter_ns()
    path,fit,train_wall=train_text(args.exe,rows,labels,folder)
    names=fit['label_names']
    outputs=[]
    opened=time.perf_counter_ns()
    with subprocess.Popen([args.exe,'--classifier',path,'--batch-stdio'],stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,text=True,encoding='utf-8') as child:
        timer=threading.Timer(300,child.kill)
        timer.daemon=True
        timer.start()
        try:
            client=Protocol(child)
            ready=client.receive()
            ready_ms=elapsed_ms(opened)
            require(ready['event']=='ready' and ready['label_names']==names
                    and ready['features']==fit['features'],'reloaded the wrong model')
            compact=dict(cmd='classify',texts=[text for y,text in test])
            for rep in range(1,args.rounds+1):
                runs={}
                for label in (('jobs','compact') if rep%2 else ('compact','jobs')):
                    order=job if label=='jobs' else compact
                    request=time.perf_counter_ns()
                    client.send(dict(id=rep,**order))
                    result=client.receive()
                    runs[label]=result,elapsed_ms(request)
                item,wire=runs['jobs']
                short,compact_wire=runs['compact']
                require(short['event']=='choices' and short['id']==rep and short['choices']==item['choices']
                        and 0<short['predict_ms']<=compact_wire+1,'compact classifier mismatch')
                outputs.append((item,wire,short['predict_ms'],compact_wire))
            client.send(dict(cmd='quit'))
            require(child.wait(timeout=15)==0,'CPU worker failed')
        finally:
            timer.cancel()
            if child.poll() is None:
                child.kill()
    append(args.output/'lexical_fit.csv',dict(features=fit['features'],train_ms=fit['train_ms'],
           save_ms=fit['save_ms'],train_wall_ms=train_wall,file_bytes=path.stat().st_size,file_sha256=digest(path),
           ready_ms=ready_ms,wall_ms=elapsed_ms(start)))
    truth=[y for y,_ in test]
    for rep,(item,wire,compact_ms,compact_wire) in enumerate(outputs,1):
        require(item['event']=='results' and item['id']==rep and item['label_names']==names
                and item['ids']==list(range(len(test))) and len(item['margins'])==len(test)
                and all(math.isfinite(v) and v>=0 for v in item['margins'])
                and all(type(i) is int and 0<=i<len(names) for i in item['choices'])
                and item['answers']==[names[i] for i in item['choices']]
                and 0<item['predict_ms']<=wire+1,'invalid Perigee CPU output')
        predicted=item['answers']
        correct,f1=metrics(truth,predicted,labels)
        append_rows(args.output/'lexical_predictions.csv',(
            dict(round=rep,index=i,expected=y,predicted=guess,margin=item['margins'][i])
            for i,(y,guess) in enumerate(zip(truth,predicted,strict=True))))
        append(args.output/'lexical.csv',dict(round=rep,count=len(test),correct=correct,
               macro_f1=f1,queue_ms=item['predict_ms'],wire_ms=wire,
               compact_ms=compact_ms,compact_wire_ms=compact_wire))
        print(f"{rep} CPU {correct}/{len(test)} macro F1 {f1:.4f}, "
              f"predict {item['predict_ms']:.2f} ms, JSON {wire:.2f} ms, compact {compact_wire:.2f} ms",flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exe',type=Path)
    cpu=p.add_mutually_exclusive_group()
    cpu.add_argument('--lexical',action='store_true',help='Run the standalone Perigee CPU classifier')
    cpu.add_argument('--cascade',type=Path,metavar='PERIGEE_TEXT_EXE',
                     help='Fit a text model too and send low-margin items to the GPU')
    p.add_argument('--gpu-fraction',type=float)
    p.add_argument('--text-weight',type=float)
    cpu.add_argument('--cpu',action='store_true',help='Run the optional TF-IDF + linear SVM control')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--train',type=Path,required=True)
    p.add_argument('--test',type=Path,required=True)
    p.add_argument('--width',type=int,default=64)
    p.add_argument('--rounds',type=int,default=2)
    p.add_argument('--layers',nargs='+',type=int,choices=range(4,53,4),default=[16])
    p.add_argument('--banking',action='store_true')
    group=p.add_mutually_exclusive_group()
    group.add_argument('--dev',action='store_true')
    group.add_argument('--count',type=int)
    args=p.parse_args()
    if args.cascade:
        if args.gpu_fraction is None:
            args.gpu_fraction=.2
        if args.text_weight is None:
            args.text_weight=.25
        if not (0<args.gpu_fraction<=1 and 0<=args.text_weight<=16):
            p.error('expected a fraction in (0,1] and a weight in [0,16]')
    elif args.gpu_fraction is not None or args.text_weight is not None:
        p.error('routing options require --cascade')
    if args.exe is None:
        args.exe=ENGINE/'bin'/('text_control.exe' if args.cpu else 'perigee_text.exe' if args.lexical else 'perigee.exe')
    if (args.cpu or args.lexical) and args.layers!=[16]:
        p.error('TF-IDF does not use transformer layers')
    if args.dev and args.banking:
        p.error('--dev is a TREC-only split')
    size=9941 if args.banking else 5365
    if args.count is None:
        args.count=size
    if not 1<=args.width<=64 or len(set(args.layers))!=len(args.layers) or args.rounds<1 or not (77 if args.banking else 6)<=args.count<=size:
        p.error('check width, layers, rounds and count')
    rows,test=splits(args)
    labels=sorted({y for y,_ in test}) if args.banking else LABELS
    require({y for y,_ in rows}==set(labels),'use enough training items to represent every class')
    args.output.mkdir(parents=True)
    meta=dict(**vars(args),train_sha256=BANK_TRAIN_SHA if args.banking else TRAIN_SHA,
              test_sha256=BANK_TEST_SHA if args.banking else TREC_SHA,
              exe_sha256=digest(args.exe),labels=labels,seed=SEED,
              training=len(rows),evaluation=len(test),regularization=.08,iterations=48)
    if args.cascade:
        meta.update(cascade=True,text_sha256=digest(args.cascade))
    else:
        for k in ('cascade','gpu_fraction','text_weight'):
            del meta[k]
    if args.cpu or args.lexical:
        for k in ('layers','width','regularization','iterations'):
            del meta[k]
        meta.update(cost=4,epochs=100,threads=6)
    (args.output/'settings.json').write_text(json.dumps(meta,indent=2,default=str),encoding='utf-8')
    if args.cpu:
        return cpu_control(args,rows,test,labels)
    if args.lexical:
        with tempfile.TemporaryDirectory() as td:
            return lexical(args,rows,test,labels,Path(td))
    env=runtime.environment('rocm-10.0')
    with tempfile.TemporaryDirectory() as td:
        text_head=None
        if args.cascade:
            text_head,fit,wall=train_text(args.cascade,rows,labels,Path(td))
            append(args.output/'route_fit.csv',dict(features=fit['features'],train_ms=fit['train_ms'],
                save_ms=fit['save_ms'],file_bytes=text_head.stat().st_size,wall_ms=wall,examples=len(rows)))
        heads={d:train(args.exe,env,rows,Path(td),args.output,d,args.width) for d in args.layers}
        for rep in range(1,args.rounds+1):
            for d in (args.layers if rep%2 else reversed(args.layers)):
                evaluate(args,env,test,d,*heads[d],rep,text_head)


if __name__=='__main__':
    main()
