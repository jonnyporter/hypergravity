"""Exercise the production executable. Default checks are CPU only. --live uses one GPU."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import threading

import fetch
import runtime
from perigee_duel import DATE, ENGINE, make_client


def require(ok, message):
    if not ok:
        raise AssertionError(message)


@dataclass(frozen=True)
class LiveEngine:
    """Allow the protocol suite to exercise a second placement of the same weights."""
    path: Path
    host_embeddings: bool = False

    def __fspath__(self):
        return str(self.path)


def command(exe, *flags):
    if isinstance(exe, LiveEngine):
        if exe.host_embeddings:
            flags=('--host-embeddings',*flags)
        exe=exe.path
    return [exe, "--model", fetch.ROOT / fetch.MODEL, "--draft", fetch.ROOT / ("dflash-" + fetch.MODEL),
            *map(str, flags)]


def malformed_models():
    def head(tensors=0, items=0):
        return struct.pack("<4sIQQ", b"GGUF", 3, tensors, items)

    def string(s):
        encoded = s.encode()
        return struct.pack("<Q", len(encoded)) + encoded

    def data(header):
        return header + bytes((-len(header)) % 32) + bytes(64)

    def tensor(name="w", dims=(1,), kind=0, offset=0):
        return (string(name) + struct.pack("<I",len(dims)) +
                b"".join(struct.pack("<Q",d) for d in dims) + struct.pack("<IQ",kind,offset))

    item = string("key") + struct.pack("<II",4,17)
    return {
        "short": b"GGUF", "tensor-count": head(2**60), "metadata-count": head(items=2**60),
        "huge-string": head(items=1) + struct.pack("<Q",2**64-1),
        "duplicate": data(head(items=2) + item + item),
        "bad-array": head(items=1) + string("array") + struct.pack("<IIQ",9,4,2**61),
        "bad-alignment": data(head(items=1) + string("general.alignment") + struct.pack("<II",4,7)),
        "zero": data(head(1) + tensor(dims=(0,))),
        "overflow": data(head(1) + tensor(dims=(2**63,2))),
        "rank": data(head(1)+tensor(dims=(1,)*5)),
        "duplicate-tensor": data(head(2) + tensor() + tensor(offset=32)),
        "overlap": data(head(2) + tensor() + tensor("b")),
        "type": data(head(1) + tensor(kind=9999)),
        "truncated": data(head(1) + tensor(dims=(17,))),
        "out-of-range": data(head(1) + tensor(offset=2**63)),
        "other-architecture": data(head(1) + tensor()),
    }


def offline(exe, env, directory):
    def invoke(*args, status=0):
        result = subprocess.run(command(exe,"--plan",*args), env=env, capture_output=True, timeout=20)
        require(result.returncode == status,
                f"bad status {result.returncode} for {args}, expected {status}. {result.stderr[-300:]!r}")
        return json.loads(result.stdout) if status == 0 else result.stderr

    for text in ("--ctx 123x", "--ctx 0", "--ctx 1048577", "--temp nan", "--temp inf",
                 "--seed 13.4", "--top-k 0", "--top-k 65", "--top-p 0", "--top-p 1.1",
                 "--gumbel --gumbel", "--gumbel --batch-stdio", "--gumbel --bench",
                 "--n-draft 16", "--max-tokens 0", "--no-grahp", "--p-min -0.25", "--p-min 1.1",
                 "--max-tokens", "--kv-q8 --kv-q6", "--kv-fp16 --kv-q4",
                 "--rewind-slots 17", "--rewind-slots 2.5", "--rewind-slots -1",
                 "--document", "--raw-prompt example --answer-only", "--warm-prefix",
                 "--host-embeddings --device-embeddings"):
        invoke(*text.split(), status=2)
    require(invoke("--prompt","test","--gumbel","--temp",0.8).get("gumbel") is True,
            "missing sampler in plan")
    document = directory / "📄 世界.txt"
    for invalid in (b'',b'\x00abc',b'\x80',b'\xc0\x80',b'\xef\xbb\xbf'):
        document.write_bytes(invalid)
        invoke("--document", document, status=2)
    # Only a literal --document path may seed the excerpt index.
    document.write_bytes(b"Green shelves.\r\n7 books.\n")
    search = ("--document",document,"--search-tokens","64")
    hit = invoke(*search,"--prompt","How many books?")
    require(hit["sources"]==[dict(first_line=1,last_line=2,begin=0,end=24)] and
            0<hit["source_tokens"]<=64 and hit["indexed_passages"]==2, "bad search sources")
    preview=invoke(*search,"--search-expand","--prompt","How many books?")
    require(preview["sources"]==hit["sources"] and not preview["expanded"] and preview["expansion_preview"],
            "plan must preview literal search without running the model")
    for flags in (("--search-expand","--prompt","books"),(*search,"--search-expand","--search-expand","--prompt","books"),
                  ("--search-tokens",128,"--prompt","books"), (*search,),
                  (*search,"--raw-prompt","books"), (*search,"--prompt","missing"),
                  (*search,"--prompt","books","--search-tokens",255),
                  ("--document",document,"--search-tokens",63,"--prompt","books"),
                  ("--document",document,"--search-tokens",16385,"--prompt","books"),
                  (*search,"--prompt","books","--cache-dir",directory,"--document-cache","search")):
        invoke(*flags,status=2)
    for depth in (0,1,3,6):
        r=invoke(*search,"--prompt","How many books?","--search-hops",depth)
        require(r["linked_passages"]==r["linked_depth"]==0 and
                r["search_hops"]==depth and
                r["sources"]==([dict(first_line=2,last_line=2,begin=16,end=24)] if depth else hit["sources"]),
                "unexpected linked text")
    for bad in [(*search,"--search-hops",2),("--document",document),()]:
        invoke(*bad,"--prompt","books","--search-hops",1,status=2)
    for bad in (-1,7,.5,"a"):
        invoke(*search,"--prompt","books","--search-hops",bad,status=2)
    body = "A shelf of books. こんにちは 世界!\n" * 125
    question = "What is on the shelf?"
    document.write_bytes(body.encode('utf-8-sig'))
    combined = invoke("--document",document,"--prompt",question,"--date",DATE)
    inline = invoke("--prompt",body+"\n\n"+question,"--date",DATE)
    require(combined==inline and combined["fits_requested_output"],"document and prompt disagree")
    for flags in [("--document-cache","name"), ("--cache-dir",directory,"--document-cache","../no"),
                  ("--cache-dir",directory,"--document-cache"," "), ("--cache-dir",directory,"--document-cache","")]:
        invoke("--document",document,*flags,status=2)
    for flags in [("--cache-dir",directory,"--document-cache","x"), ("--document-cache","x")]:
        invoke(*flags,status=2)
    plan = invoke("--document",document,"--prompt",question,"--date",DATE,
                  "--cache-dir",directory,"--document-cache","example")
    require(0<plan["document_cache_tokens"]<plan["input_tokens"]==combined["input_tokens"] and
            plan["document_cache_bytes"]>0 and not (directory/"doc-example.pkv").exists(),
            "plan changed input or wrote a file")
    cached=("--document",document,"--prompt",question,"--date",DATE,
            "--cache-dir",directory,"--document-cache","example")
    for value in (0,-1,"1.5",2147483648,"xyz"):
        invoke(*cached,"--cache-budget-mib",value,status=2)
    invoke("--cache-budget-mib",100,status=2)
    invoke(*cached,"--cache-budget-mib",32,"--cache-budget-mib",16,status=2)
    # The plan includes the current version when replacing a slot.
    size=plan["document_cache_bytes"]
    limit=(size>>20)+1
    shadow=(directory/"doc-example.pkv")
    left=(limit<<20)-size
    shadow.write_bytes(b"x"*left)
    limit_flags=(*cached,"--cache-budget-mib",limit)
    fit=invoke(*limit_flags)
    require(fit["cache_used_bytes"]==left and fit["cache_budget_bytes"]==limit<<20
            and fit["cache_save_fits"],"cache budget boundary")
    (directory/"other.PKV").write_bytes(b"y")
    over=invoke(*limit_flags)
    require(over["cache_used_bytes"]==left+1 and not over["cache_save_fits"]
            and shadow.read_bytes()==b"x"*left,"cache budget missed atomic staging")
    # Charge the temporary files from interrupted saves. Unrelated files
    # in this private folder don't count. Planning must leave both intact.
    stale=directory/"PkV3D5F.tMp"
    unrelated=directory/"other.tmp"
    stale.write_bytes(b"interrupted")
    unrelated.write_bytes(b"external")
    paused=invoke(*limit_flags)
    require(paused["cache_used_bytes"]==left+1+len(b"interrupted") and
            not paused["cache_save_fits"] and stale.read_bytes()==b"interrupted" and
            unrelated.read_bytes()==b"external","staging file accounting")
    page=("--document",document,"--prompt",question,"--date",DATE)
    for size in (4096,8192,9728,65536):
        p=invoke(*page,"--section-tokens",size,"--cache-dir",directory,"--document-cache","x")
        require(p["section_tokens"]==size and p["section_overlap"]==512 and
                p["section_document_tokens"]==plan["document_cache_tokens"] and
                p["input_tokens"]==combined["input_tokens"] and
                p["document_cache_bytes"]==plan["document_cache_bytes"] and
                not (directory/f"pages-{size}-x.pkv").exists(),"incorrect section plan")
    for bad in (-1,0,1,3584,4100,65537,66048,'4096.0'):
        invoke(*page,"--section-tokens",bad,status=2)
    for bad in (("--prompt","abc"),(*page,"--search-tokens",64),(*page,"--section-tokens",4096),
                ("--batch-stdio","--document",document)):
        invoke(*bad,"--section-tokens",4096,status=2)
    for bad in [0,1,768,3072,"512x"]:
        invoke("--prefill-chunk",bad,status=2)
    invoke("--prefill-chunk",2048,"--ctx",1024,status=2)
    # The local KV allocation includes the prompt ring and the
    # separate uncommitted verifier tail. Check both against the engine.
    base_stride=2048+512+512
    require(combined["sliding_kv_bytes"]==base_stride*(39+20)*1024,"default sliding allocation")
    for chunk in [512,1024,2048]:
        info=invoke("--prefill-chunk",chunk,"--document",document,"--prompt",question,"--date",DATE)
        require(info["input_tokens"]==combined["input_tokens"] and
                info["prefill_chunk"]==chunk and info["sliding_kv_bytes"]==
                (2048+chunk+512)*(39+20)*1024,"chunk changed input or memory plan")
    quick=invoke("--direct-answer","--document",document,"--prompt",question,"--date",DATE)
    require(quick["direct_answer"] and quick["input_tokens"]>combined["input_tokens"],
            "missing direct prefix")
    for args in [("--raw-prompt","hello"),("--stdio",),("--direct-answer",)]:
        invoke("--direct-answer",*args,status=2)
    n = combined["input_tokens"]
    jobs = directory / "組.jsonl"
    base = "--batch", jobs
    valid = json.dumps(dict(id="例",prompt=question,seed=325),ensure_ascii=False).encode()
    jobs.write_bytes(b'\xef\xbb\xbf'+valid+b'\r\n'+valid)
    batched = invoke(*base,"--parallel",32,"--date",DATE,"--document",document)
    require(batched["shared_tokens"]+1==combined["input_tokens"] and batched["parallel"]==2
            and batched["requests"]==2 and not batched["dflash"] and not batched["rewind_host_limit_bytes"],
            "identical batch requests need private answer slots")
    require(batched["sliding_kv_bytes"]==(base_stride+2*256)*39*1024,"private ring allocation")
    grouping=invoke(*base,"--document",document,"--date",DATE,"--group-prefixes",64)
    require(grouping["prefix_groups"]==1 and grouping["group_saved_tokens"]==0 and
            grouping["shared_tokens"]==batched["shared_tokens"],"split identical prompts")
    for bad in [-1,0,1048577,.5]:
        invoke(*base,"--group-prefixes",bad,status=2)
    for flags in [("--prompt","x"),(*base,"--group-prefixes",10),
                  (*base,"--document",document,"--section-tokens",8192)]:
        invoke(*flags,"--group-prefixes",32,status=2)
    sections=invoke(*base,"--document",document,"--section-tokens",8192,"--date",DATE)
    require(sections["section_document_tokens"]==plan["document_cache_tokens"] and
            sections["shared_tokens"]==batched["shared_tokens"] and
            "document_cache_bytes" not in sections,"incorrect section batch plan")
    stats=invoke(*base,"--token-stats")
    require(stats["token_stats"] and stats["requests"]==2,"missing stats plan")
    invoke("--token-stats","--prompt","Hello",status=2)
    invoke(*base,"--token-stats","--token-stats",status=2)
    disk_batch=invoke(*base,"--document",document,"--document-cache","x","--cache-dir",directory,"--date",DATE)
    require(disk_batch["document_cache_tokens"]==plan["document_cache_tokens"]
            and disk_batch["document_cache_bytes"]<plan["document_cache_bytes"]
            and not (directory/"doc-x.pkv").exists(),"wrong batch snapshot plan")
    categories=directory/"labels.json"
    classify=("--classify",categories)
    categories.write_text('["mail","direct"]',encoding="utf-8-sig")
    model=directory/'classifier.pgl'
    training=directory/'train.jsonl'
    train=('--batch',training,'--fit-labels',model)
    training.write_text('{"prompt":"a","label":"east"}\n{"prompt":"b","label":"west"}',encoding='utf-8')
    learn=invoke(*train)
    require(learn['feature_layers']==16 and learn['labels']==2 and learn['training_feature_bytes']==2*6656*4
            and not learn['dflash'] and not model.exists(),'incorrect label training plan')
    require(learn['weights_bytes']<invoke(*train,'--feature-layers',52)['weights_bytes']<
            invoke(*base)['weights_bytes'],'unused transformer weights retained')
    for extra in [('--feature-layers',-1),('--feature-layers',13),('--feature-layers',56),
                  ('--feature-layers',8,'--feature-layers',8),('--temp','.4'),('--kv-q8',),
                  ('--classifier',model),('--document',document),classify,('--batch-stdio',)]:
        invoke(*train,*extra,status=2)
    invoke(*base,'--feature-layers',8,status=2)
    invoke(*base,'--classifier',model,status=2)
    for malformed in ([dict(prompt='a')],[dict(prompt='a',label='a')],
                      [dict(prompt='a',label='a'),dict(prompt='b',label='a')],
                      [dict(prompt='a',label=3),dict(prompt='b',label='a')],
                      [dict(prompt='a',label=' a'),dict(prompt='b',label='b')],
                      [dict(prompt='a',label='x',seed=3),dict(prompt='b',label='b')],
                      [dict(prompt=str(i),label=str(i)) for i in range(129)]):
        training.write_text('\n'.join(map(json.dumps,malformed)),encoding='utf-8')
        invoke(*train,status=2)
    require(not model.exists(),'training plan wrote a file')
    invoke(*base,*classify,"--group-prefixes",64,status=2)
    invoke(*base,*classify,"--direct-answer",status=2)
    invoke(*base,*classify,"--batch-pool",65536,status=2)
    invoke(*base,*classify,"--token-stats",status=2)
    invoke(*classify,status=2)
    invoke(*base,*classify,status=2)  # per-row seed is inapplicable
    jobs.write_bytes(b'{"prompt":"Package arrived"}\n{"prompt":"Address wrong"}')
    labels=invoke(*base,*classify)
    review=('--review-below','.8')
    require(invoke(*base,*classify,*review)["review_below"]==.8,"review not active")
    large=("--batch-stdio","--parallel",256,"--ctx",2048)
    pooled=invoke(*large,"--batch-pool",65536)
    reserved=invoke(*large)
    require(pooled["batch_pool"]==65536 and pooled["parallel"]==256 and
            pooled["device_estimate_bytes"]<reserved["device_estimate_bytes"] and
            pooled["full_kv_bytes"]==(2048+65536)*13*1024 and
            pooled["sliding_kv_bytes"]==(base_stride+65536)*39*1024,"invalid pool plan")
    for value in [0,-1,4351,524289,1.5]:
        invoke(*large,"--batch-pool",value,status=2)
    invoke(*large,"--group-prefixes",200,"--batch-pool",65536,status=2)
    invoke("--prompt","x","--batch-pool",8192,status=2)
    for flags in [("--gpu-fraction",.2),("--text-weight",1),("--lexical-head","x")]:
        invoke(*large,*flags,status=2)
    worker=("--batch-stdio","--parallel",4)
    draft=invoke("--batch-stdio","--batch-draft")
    require(draft["batch_stdio"] and draft["parallel"]==4 and draft["dflash"] and
            draft["sliding_kv_bytes"]==(base_stride+4*1024)*59*1024 and
            draft["full_kv_bytes"]==4*1024*13*1024,"wrong DFlash batch reservation")
    require(invoke(*base,"--batch-draft")["dflash"],"file batch lost draft")
    invoke("--prompt","hi","--batch-draft",status=2)
    mixed=("--batch-stdio","--batch-draft","--ctx",32768,"--parallel",8)
    draft_pool=invoke(*mixed,"--batch-pool",4352)
    require(draft_pool["batch_pool"]==4352 and draft_pool["dflash"] and
            draft_pool["sliding_kv_bytes"]==(base_stride+4352)*59*1024 and
            draft_pool["full_kv_bytes"]==(32768+4352)*13*1024 and
            draft_pool["device_estimate_bytes"]<invoke(*mixed)["device_estimate_bytes"],
            "invalid DFlash queue budget")
    for conflict in (("--no-draft",),("--batch-pool",4096),("--parallel",9),
                     ("--no-lookup",),("--n-draft",0),("--p-min",.7),classify):
        invoke("--batch-stdio","--batch-draft",*conflict,status=2)
    reserved=invoke(*worker,*classify,*review)
    require(reserved["batch_stdio"] and not reserved["dflash"] and reserved["labels"]==2
            and reserved["context"]==1024 and reserved["parallel"]==4
            and reserved["sliding_kv_bytes"]==(base_stride+4*1024)*39*1024
            and reserved["full_kv_bytes"]==4*1024*13*1024,"wrong worker reservation")
    require(invoke(*worker,"--ctx",32768)["sliding_kv_bytes"]==(base_stride+4*2560)*39*1024,
            "worker overallocated long rings")
    for conflict in [("--stdio",),("--prompt","x"),("--answer-only",),("--batch",jobs),
                     ("--cache-dir",directory),("--review-below",".5"),("--warm-prefix",)]:
        invoke(*worker,*conflict,status=2)
    invoke(*base,*review,status=2)
    invoke(*base,*classify,*review,*review,status=2)
    for p in ('NaN','1.01','0','-1','none'):
        invoke(*base,*classify,'--review-below',p,status=2)
    require(labels["labels"]==2 and labels["parallel"]==2 and not labels["dflash"],"classification plan")
    for flags in [("--temp",".5"),classify,("--prompt","x")]:
        invoke(*base,*classify,*flags,status=2)
    for bad in (b'[]',b'["a"]',b'["a",""]',b'["x","x"]',b'["\\n","b"]',b'["x",1]',b'\xff',
                b'["a","'+b'x'*257+b'"]',json.dumps(list("ABCDEFGHIJKLMNOPQRSTUVWXYZ1")).encode()):
        categories.write_bytes(bad)
        invoke(*base,*classify,status=2)
    jobs.write_bytes(b'\n'.join(json.dumps(dict(id=i,prompt=f"Case {i}. "+" local"*3000)).encode()
                               for i in range(4)))
    long_batch=invoke(*base,"--parallel",4,"--date",DATE)
    require(long_batch["sliding_kv_bytes"]==(base_stride+4*2560)*39*1024,
            "reserve private sliding keys across a 512-token input tile")
    for args in [("--parallel",1),(*base,"--parallel",257),(*base,"--parallel",0),
                 (*base,"--raw-prompt","x"),(*base,"--prompt","x"),(*base,*base),
                 (*base,"--document-cache","x","--cache-dir",directory)]:
        invoke(*args,status=2)
    for raw in (b'',b'\n',b'\xff',b'[]',b'{}',b'{"prompt":1}',b'{"prompt":""}',
                b'{"prompt":"x","seed":1.1}',b'{"prompt":"a","max_tokens":0}',
                b'{"prompt":"z","max_tokens":32768}',b'{"prompt":"x","id":[]}',
                b'{"prompt":"x","temperature":1}',valid+b'\n{"prompt":false}'):
        jobs.write_bytes(raw)
        invoke(*base,status=2)
    short = invoke("--document",document,"--prompt",question,"--date",DATE,"--ctx",n)
    require(not short["fits_input"] and short["output_room"]==0,"prompt overflow")
    tight = invoke("--document",document,"--prompt",question,"--date",DATE,"--ctx",n+1)
    require(tight["fits_input"] and not tight["fits_requested_output"] and tight["output_room"]==1,
            "missing answer room")
    model = directory / "🔭 世界.gguf"
    model.write_bytes(b"?" * 64)
    require(b"invalid magic" in invoke("--model", model, status=1), "could not read Unicode path")
    for name, content in malformed_models().items():
        model = directory / (name + ".gguf")
        model.write_bytes(content)
        invoke("--model", model, status=1)
    for count, fmt, width in [(1024,"FP16",256),(131072,"FP16",256),(131073,"Q8_0",144),
                              (262144,"Q8_0",144),(262145,"Q6",104),(524288,"Q6",104),
                              (524289,"Q4",72),(1048576,"Q4",72)]:
        plan = invoke("--ctx", count)
        require(plan["context"] == count and plan["kv_format"] == fmt, "wrong automatic policy")
        require(plan["full_kv_bytes"] == count * 52 * width, "wrong full cache byte count")
        require(bool(plan["mapped_host_bytes"]) == (count > 524288), "host table selection")
    require(plan["rewind_host_limit_bytes"] == 590 * 1024**2, "rewind host footprint")
    plan = invoke("--ctx", 1048576, "--kv-fp16", "--device-embeddings", "--rewind-slots", 0)
    require(plan["rewind_host_limit_bytes"] == 0, "rewind disable")
    require(plan["kv_format"]=="FP16" and not plan["mapped_host_bytes"], "override ignored")
    print(f"Offline CLI, allocation boundaries and {len(malformed_models())} invalid GGUFs passed", flush=True)


class Protocol:
    def __init__(self, child):
        self.child = child

    def send(self, *orders):
        wire = "".join((o if isinstance(o, str) else json.dumps(o, ensure_ascii=False)) + "\n"
                       for o in orders)
        self.child.stdin.write(wire)
        self.child.stdin.flush()

    def receive(self):
        line = self.child.stdout.readline(1024*1024 + 1)
        require(line and line.endswith("\n"), "unterminated response or unexpected process exit")
        return json.loads(line)

    def result(self, number, expected):
        text, calls = [], []
        while True:
            event = self.receive()
            require(event.get("id")==number, "wrong order id")
            kind = event["event"]
            if kind in ("done", "saved", "restored", "forgotten", "error", "project_indexed"):
                require(kind==expected, f"order {number} expected {expected}, got {kind}")
                return event, "".join(text), calls
            if kind == "text":
                text.append(event["delta"])
            if kind == "call":
                calls.append(event)


@contextmanager
def serve(exe, env, cache, *flags, timeout=240, batch=False, log=None, on_start=None):
    mode = ("--batch-stdio",) if batch else ("--stdio","--cache-dir",cache)
    if "--search-only" in flags:
        mode=("--stdio",)
    child = subprocess.Popen(command(exe, *mode, "--date", DATE, *flags), stderr=log,
                             env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                             encoding="utf-8", errors="strict")
    protocol = Protocol(child)
    timer = threading.Timer(timeout, child.kill)
    timer.daemon = True
    timer.start()
    try:
        if on_start:
            on_start(child)
        progress = []
        while (e := protocol.receive())["event"] == "loading":
            progress.append(e["progress"])
        require(e["event"] == "ready" and progress == sorted(progress), "startup failed or progress regressed")
        yield protocol, e
    finally:
        timer.cancel()
        if child.poll() is None:
            try:
                protocol.send({"cmd":"quit"})
                child.stdin.close()
                child.wait(timeout=15)
            except (subprocess.TimeoutExpired, BrokenPipeError):
                child.kill()
                child.wait()
        child.stdout.close()
        require(child.returncode==0, f"native exit {child.returncode}")


def search_only(exe,env,directory):
    offline_env=dict(env,HIP_VISIBLE_DEVICES="-1",CUDA_VISIBLE_DEVICES="-1")
    doc=directory/"lookup.txt"
    doc.write_bytes(b"History line.\r\n7 books in storage.\r\n\n")
    flags=("--document",doc,"--search-tokens",64,"--search-only")

    def once(*args,status=0):
        result=subprocess.run(command(exe,*args),env=offline_env,capture_output=True,timeout=15)
        require(result.returncode==status,f"bad search-only exit {result.returncode} {result.stderr[-256:]!r}")
        if status==0:
            return json.loads(result.stdout)

    q="How many books?"
    sources=once(*flags,"--prompt",q)
    require(sources["event"]=="sources" and sources["search_only"] and not sources["search_expand"] and
            0<sources["source_tokens"]<=64 and sources["excerpts"]==
            "[Source lines 1-2]\nHistory line.\r\n7 books in storage.","wrong offline excerpts")
    for arg in ("--search-only","--search-auto","--search-expand","--answer-only","--plan","--warm-prefix"):
        once(*flags,"--prompt",q,arg,status=2)
    once("--search-only","--prompt",q,status=2)
    once(*flags,"--prompt","unavailable",status=2)
    once(*flags,"--prompt",q,"--cache-dir",directory,status=2)
    with serve(exe,offline_env,directory,*flags,timeout=30) as (p,info):
        require(info["engine"]=="perigee-search" and info["vram_mib"]==0 and info["search_only"] and
                not info["session_cache"] and not info["dflash"],"wrong search-only process")
        for i,order in enumerate((dict(cmd="answer",prompt=q),dict(cmd="save"),
                                  dict(cmd="search",messages=[]),dict(cmd="search",prompt="unavailable"))):
            p.send(dict(id=i,**order))
            p.result(i,"error")
        p.send(dict(id="again",cmd="search",prompt=q))
        again=p.receive()
        require(again["id"]=="again" and again["event"]=="sources" and
                all(again[k]==sources[k] for k in ("excerpts","sources","source_tokens")),"changed cached excerpt")
    print("CPU search and source checks passed")


def live(exe, env, cache):
    with serve(exe,env,cache,"--cache-budget-mib","2048") as (p, info):
        require(info["kv_format"]=="FP16" and info["dflash"] and info["gumbel_default"] is False,
                "default layout or sampler")
        require(info['host_embeddings'] is getattr(exe,'host_embeddings',False), "wrong embedding placement")
        # A bad frame must not poison the next valid order.
        p.send('{"x":"\\ud800"}', " " * (8*1024*1024))
        p.result(None,"error")
        require("8 MiB" in p.result(None,"error")[0]["message"],"large order was not bounded")
        for n, bad in enumerate([{"max_tokens":0},{"max_tokens":-2},{"temperature":-1},
                                 {"n_draft":3.9},{"top_p":2},{"max_tokens":999999999999},
                                 {"top_k":0},{"top_k":65},{"top_k":1.5},{"gumbel":1},
                                 {"gumbel":"yes"},{"top_p":1e-99}]):
            p.send(dict(id=n,prompt="test",**bad))
            p.result(n,"error")
        p.send(dict(id=11,prompt="Count until 10000.",max_tokens=2000),dict(cmd="stop"))
        done, text, _ = p.result(11,"done")
        require(done["why"]=="stopped" and not text, "queued cancellation")
        prompt = "Repeat the following line exactly with no commentary: Hello 世界! 👨‍💻 Mango Papaya Banana. 12345."
        p.send(dict(id=12,prompt=prompt,max_tokens=768))
        done, full, _ = p.result(12,"done")
        require("Papaya" in full and "\ufffd" not in full and done["format_ms"] >= 0, "Unicode output")
        p.send(dict(id=35,prompt=prompt,max_tokens=768,top_k=1,temperature=.8,seed=1))
        greedy, text, _ = p.result(35,"done")
        require(greedy["read"]==0 and text==full, "top-k 1 disagrees with greedy")
        for n, marker, stop in [(13,"Papay",["abcd","Papay"]),(14,"ang","ang")]:
            p.send(dict(id=n,prompt=prompt,max_tokens=768,stop=stop))
            partial, text, _ = p.result(n,"done")
            require(text==full.split(marker)[0] and partial["why"]=="stop" and partial["read"]==0,
                    "stop marker or cached prompt")
        # Alternate samplers on the same warm prompt and verify deterministic replay.
        runs={}
        for n,mode in enumerate((False,True,False,True),start=300):
            p.send(dict(id=n,prompt="Suggest six unusual names for a small sailboat. Give names only.",
                        effort="low",max_tokens=512,top_k=20,top_p=.95,temperature=.8,seed=361,gumbel=mode))
            d,answer,_=p.result(n,"done")
            require((n==300 or d["read"]==0) and answer and runs.setdefault(mode,answer)==answer,
                    "sampler leaked across prompts or replay failed")
        require(runs[False]!=runs[True],"token sampler had no effect")
        weather = {"name":"weather","description":"Weather in a city",
                   "parameters":{"type":"object","properties":{"city":{"type":"string"}},"required":["city"]}}
        p.send(dict(id=15,prompt="Find the weather for Boston. Call the tool.",max_tokens=768,
                    tools=[{"type":"function","function":weather}]))
        done, _, calls = p.result(15,"done")
        require(len(calls)==1 and done["why"]=="tool_calls" and calls[0]["name"]=="weather" and
                "Boston" in json.loads(calls[0]["arguments"])["city"], "tool frame")
        for n, (cmd, expected) in enumerate(
                [("save","saved"),("restore","restored"),("forget","forgotten"),("restore","error")],16):
            p.send(dict(id=n,cmd=cmd,slot="ram",disk=False))
            p.result(n,expected)
        require(not (cache/"ram.pkv").exists(),"unexpected persistence")
        lease=cache/".perigee-budget.lock"
        with lease.open("xb") as f:
            f.write(b"busy")
        p.send(dict(id=94,cmd="save",slot="disk",disk=True))
        p.result(94,"error")
        require(not (cache/"disk.pkv").exists() and lease.read_bytes()==b"busy",
                "a competing save bypassed the cache budget lease")
        lease.unlink()
        p.send(dict(id=20,cmd="save",slot="disk",disk=True))
        saved = p.result(20,"saved")[0]
        require(saved["tokens"]>0 and not lease.exists(), "empty snapshot or stale budget lease")

        # A stop during prefill should leave all completed chunks usable.
        long_text = "red fox " * 3200
        p.send(dict(id=36,prompt=long_text,max_tokens=1))
        ev = p.receive()
        require(ev["event"]=="reading" and ev["id"]==36 and ev["done"]>=512, "progress")
        p.send(dict(cmd="stop"))
        gap = p.result(36,"done")[0]
        require(gap["why"]=="stopped" and ev["done"]<=gap["kept"]+gap["read"]<ev["total"],
                "interruption discarded the input count")
        p.send(dict(id=37,prompt=long_text,max_tokens=1))
        resumed = p.result(37,"done")[0]
        require(resumed["kept"]==gap["kept"]+gap["read"] and resumed["rewind_bytes"]>0,
                "interruption lost processed chunks")
        p.send(dict(id=38,prompt=long_text[:-6000]+"black"+long_text[-5997:],max_tokens=1))
        edited = p.result(38,"done")[0]
        require(edited["kept"]>=2048 and edited["restore_ms"]>0, "missed a deep edit")

        # Cross the live ring twice, then force a switch to another chat.
        # An inactive save must describe the original prompt, never the
        # other conversation. The restart below also checks the disk file.
        require(info.get("session_cache"),"missing RAM session support")
        content = make_client(60)[0] + "\n# " + "red fox " * 860
        case = dict(prompt=content,session="alpha",temperature=.65,seed=99312,
                    effort="low",max_tokens=640)
        p.send(dict(id=39,**case))
        cold, original, _ = p.result(39,"done")
        length = cold["kept"] + cold["read"]
        require(length>2560 and cold["written"]==640,"need a wrapped turn")
        p.send(dict(id=40,session="beta",prompt="Name a fruit.",max_tokens=5))
        b = p.result(40,"done")[0]
        require(b["stash_ms"]>0 and not b["stash_failed"] and "alpha" in b["resident"] and
                b["pool_bytes"]>100*2**20 and not (cache/"alpha.pkv").exists(),"lost RAM slot")
        p.send(dict(id=41,cmd="save",slot="other",session="alpha",disk=True))
        p.result(41,"error")
        p.send(dict(id=42,cmd="save",slot="alpha",session="alpha",disk=True))
        require(p.result(42,"saved")[0]["tokens"]==length,"wrong inactive snapshot")
        p.send(dict(id=43,**case))
        warm, replay, _ = p.result(43,"done")
        require(warm["read"]==0 and warm["kept"]==length and warm["restore_ms"]>0 and
                replay==original and replay and warm["written"]==640,"RAM session changed the reply")
        print(f"Session replay verified {length} input + 640 output. Cold {cold['ttft_ms']} ms, "
              f"switch save {b['stash_ms']:.1f} ms, restore {warm['restore_ms']:.1f} ms",flush=True)
        p.send(dict(case,id=44,prompt=content+" Stop.",max_tokens=1))
        require(p.result(44,"done")[0]["read"]>0,"reused a changed prompt by name")
        p.send(dict(id=45,cmd="forget",slot="beta"))
        p.result(45,"forgotten")
        p.send(dict(id=46,cmd="restore",slot="beta"))
        p.result(46,"error")
    blob = (cache / "disk.pkv").read_bytes()
    require(blob[:4]==b"PKV3","wrong cache version")
    cases = {"legacy": b"PKV2"+blob[4:], "truncated":blob[:-1], "extra":blob+b"\0"}
    for name, pos in (("fileid",64), ("tokens",128), ("payload",len(blob)-20)):
        bad = bytearray(blob)
        bad[pos] ^= 1
        cases[name] = bad
    for name, data in cases.items():
        (cache/(name+".pkv")).write_bytes(data)
    with serve(exe,env,cache) as (p, _):
        p.send(dict(id=50,cmd="restore",slot="alpha",session="alpha"))
        require(p.result(50,"restored")[0]["tokens"]==length,"disk stored the wrong conversation")
        p.send(dict(id=51,cmd="forget",slot="alpha"))
        p.result(51,"forgotten")
        p.send(dict(case,id=52,max_tokens=1))
        require(p.result(52,"done")[0]["kept"]==0,"forgotten chat still active")
        for i,name in enumerate(cases):
            p.send(dict(id=i,cmd="restore",slot=name))
            p.result(i,"error")
        p.send(dict(id=20,cmd="restore",slot="disk"))
        loaded = p.result(20,"restored")[0]
        require(saved["tokens"]==loaded["tokens"],"reopened snapshot")
    with serve(exe,env,cache,"--kv-q8") as (p, info):
        require(info["kv_format"]=="Q8_0", "q8 layout")
        p.send(dict(id=21,cmd="restore",slot="disk"))
        p.result(21,"error")
        p.send(dict(id=22,cmd="forget",slot="disk"))
        p.result(22,"forgotten")
        require(not (cache/"disk.pkv").exists(),"forget persisted slot")
    doc = cache / "document.txt"
    doc.write_text("Our dispatch color is saffron.",encoding="utf-8")
    args = command(exe, "--document",doc,"--answer-only","--date",DATE,"--max-tokens",768,
                   "--prompt","What is our dispatch color? Reply with only the lowercase word.")
    result = subprocess.run(args,env=env,capture_output=True,timeout=60)
    require(result.returncode==0 and result.stdout.decode().strip()=="saffron",
            "expected a complete visible answer only")
    # The document cache must survive a process restart. Verify the second
    # question against a different fact and both versions of the document.
    cold = 'The dispatch color is saffron. The arrival color is lilac.'
    doc.write_text(cold,encoding="utf-8")
    slot = cache/"doc-dispatch.pkv"
    commands = command(exe, "--document",doc,"--cache-dir",cache,"--document-cache","dispatch",
                       "--answer-only","--date",DATE,"--max-tokens",768,"--effort","low")
    for i, (topic, expected, status) in enumerate((
            ("dispatch","saffron","built"), ("arrival","lilac","hit"),
            ("arrival","jade","built"),("arrival","jade","hit"))):
        if i==2:
            doc.write_text(cold.replace("lilac","jade"),encoding="utf-8")
        cmd = commands+["--prompt",f"What is the {topic} color? Reply with only the lowercase word."]
        result = subprocess.run(cmd,env=env,capture_output=True,timeout=60)
        require(result.returncode==0 and result.stdout.decode().strip()==expected and
                f"[Perigee document] {status}".encode() in result.stderr,
                f"document command {i} failed, answer {result.stdout!r}, diagnostics {result.stderr[-600:]!r}")
        plan = json.loads(subprocess.check_output(cmd+["--plan"],env=env,timeout=20))
        require(slot.stat().st_size==plan["document_cache_bytes"],"cache size differs from plan")
        mtime = slot.stat().st_mtime_ns
        if status=="hit":
            require(mtime==previous,"reused cache was rewritten")
        previous = mtime
    slot.write_bytes(b"do not overwrite unrelated files")
    result = subprocess.run(commands+["--prompt","What is the arrival color?"],env=env,capture_output=True,timeout=60)
    require(result.returncode and b"cannot be verified" in result.stderr and
            slot.read_bytes()==b"do not overwrite unrelated files","overwrote an invalid cache")
    with serve(exe,env,cache,"--warm-prefix","--cache-budget-mib","1") as (p,info):
        warmed = info.get("warmed_tokens",0)
        require(warmed>100, "missing precomputed Muse header")
        for i,effort in enumerate(("medium","low","medium")):
            p.send(dict(id=i,cmd="answer",session="warm",effort=effort,temperature=0,
                        prompt="What is 2 plus 3? Reply with a single digit.",max_tokens=256))
            done,answer,_=p.result(i,"done")
            expect = warmed if effort=="medium" else 0
            require(done["kept"]==expect and done["read"]>0 and answer.strip()=="5",
                    f"warm prefix for {effort} failed with {done}, {answer!r}")
            if i==0:
                before=set(cache.iterdir())
                p.send(dict(id=95,cmd="save",slot="doc-dispatch",disk=True))
                p.result(95,"error")
                require(slot.read_bytes()==b"do not overwrite unrelated files" and
                        set(cache.iterdir())==before,"over-budget save affected other files")
                p.send(dict(id=96,cmd="save",slot="warm",disk=False))
                p.result(96,"saved")
            p.send(dict(id=100+i,cmd="forget",slot="warm"))
            p.result(100+i,"forgotten")
    with serve(exe,env,cache,"--document",doc_for_search(cache),"--search-tokens","128") as (p,info):
        require(info["search_budget"]==128 and info["indexed_passages"]>1000, "document not indexed")
        for i,order in enumerate([dict(cmd="search",prompt="absent"),dict(prompt="...."),
                                 dict(messages=[dict(role="user",content="Where?")])]):
            p.send(dict(id=i,**order))
            p.result(i,"error")
        question="Which label is on the indigo drum? Return just the label."
        for i,cmd in enumerate(("search","answer"),100):
            p.send(dict(id=i,cmd=cmd,prompt=question,temperature=0,effort="low",max_tokens=512))
            sources=p.receive()
            require(sources["event"]=="sources" and sources.get("id")==i and sources["source_tokens"]<=128 and
                    any(x["first_line"]<=1901<=x["last_line"] for x in sources["sources"]), "wrong search span")
            if cmd=="answer":
                done,reply,_=p.result(i,"done")
                require(done["why"]=="stop" and done["read"]<512 and reply.strip()=="FJ-192",
                        f"wrong indexed answer {reply!r}")
    expansion_live(exe,env,cache)
    links_live(exe,env,cache)
    batch_live(exe,env,cache)
    labels_live(exe,env,cache)
    worker_live(exe,env,cache)
    signals_live(exe,env,cache)
    batch_draft_live(exe,env,cache)
    groups_live(exe,env,cache)
    classifier_live(exe,env,cache)
    pool_live(exe,env,cache)
    sections_live(exe,env,cache)
    print("Native process, Unicode, document, batch, tools, stop, retry, rewind, RAM, disk and corruption tests passed",flush=True)


def doc_for_search(cache):
    document = cache / "drums.txt"
    text = "The rest of this shelf is still empty.\n"*1900
    document.write_text(text+"The indigo drum has the label FJ-192.\n"+text,encoding="utf-8")
    return document


def worker_result(p, number, count):
    rows = []
    while (e := p.receive())['event']=='result':
        require(e['request']==number, 'mismatched queue request id')
        rows.append(e)
    require(e['event']=='done' and e['id']==number and e['requests']==len(rows)==count,
            f'incomplete order {number}, {e}')
    rows.sort(key=lambda r:r['index'])
    require([r['index'] for r in rows]==list(range(count)),'skipped or duplicated job')
    return rows,e


def sections_live(exe,env,cache):
    file=cache/"dispatch-inventory.txt"
    key=cache/"pages-4096-roundtrip.pkv"
    common=("--document",file,"--cache-dir",cache,"--document-cache","roundtrip",
            "--section-tokens",4096,"--answer-only","--max-tokens",384,
            "--date",DATE,"--effort","low","--kv-q4")
    rows=[f"Shelf {i} is empty.\n" for i in range(2790)]
    for i,(label,reused) in enumerate([("indigo",False),("indigo",True),
                                       ("yellow",False),("yellow",True)]):
        file.write_text(''.join(rows[:997])+"The courier color is "+label+".\n"+''.join(rows[997:]),encoding="utf-8")
        prompt="What is the courier color? Reply with only the lowercase word."
        args=command(exe,*common,"--prompt",prompt)
        plan=json.loads(subprocess.check_output(args+['--plan'],env=env,timeout=20))
        result=subprocess.run(args,env=env,capture_output=True,timeout=160)
        record=re.search(rb'\[Perigee sections\] count=(\d+) kept=(\d+) moved=(\d+) read=(\d+)',result.stderr)
        require(result.returncode==0 and record and result.stdout.decode().strip()==label,
                f'section answer {i} failed {result.stdout!r}, {result.stderr[-600:]!r}')
        count,kept,_,read=map(int,record.groups())
        require(count>=2 and kept+read==plan["section_document_tokens"] and
                (read==0)==reused and (kept>0)==(i>0) and
                key.stat().st_size==plan["document_cache_bytes"],f"missed reused section {i} {record.groups()} {plan}")
        mtime=key.stat().st_mtime_ns
        require(not reused or mtime==previous,"cache hit changed file")
        previous=mtime
    # A page checkpoint must be rejected if renamed as a regular checkpoint.
    disk=cache/'doc-roundtrip.pkv'
    disk.write_bytes(key.read_bytes())
    old=disk.stat().st_mtime_ns
    args=command(exe,"--document",file,"--cache-dir",cache,"--document-cache","roundtrip",
                 "--kv-q4","--date",DATE,"--effort","low","--prompt",prompt)
    r=subprocess.run(args,env=env,capture_output=True,timeout=60)
    require(r.returncode!=0 and b"cannot be verified" in r.stderr and disk.stat().st_mtime_ns==old,
            "read section cache as full causal state")
    # Check that page size is part of the file identity too.
    wrong=cache/'pages-8192-roundtrip.pkv'
    key.rename(wrong)
    args=command(exe,*(8192 if x==4096 else x for x in common),"--prompt",prompt)
    r=subprocess.run(args,env=env,capture_output=True,timeout=60)
    require(r.returncode!=0 and b"cannot be verified" in r.stderr and wrong.stat().st_mtime_ns==previous,
            "reused a different section size")
    print("Independent section restart, edit and cache isolation checks passed",flush=True)


def classifier_live(exe,env,cache):
    model=cache/'training-example.pgl'
    train=cache/'train-example.jsonl'
    cases=[('apple','fruit'),('truck','transport'),('orange','fruit'),('bicycle','transport')]
    rows=[dict(prompt=x,label=y) for x,y in cases]
    train.write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf-8')
    args=command(exe,'--batch',train,'--fit-labels',model,'--feature-layers',8)
    info=json.loads(subprocess.check_output(args,env=env,timeout=60))
    require(info['event']=='trained' and info['examples']==4 and info['feature_layers']==8,
            'training metadata missing')
    exact=model.read_bytes()
    require(subprocess.run(args,env=env,capture_output=True,timeout=20).returncode==2
            and model.read_bytes()==exact,'existing classifier overwritten')
    for damaged in (exact[:50],exact+b'!',exact[:-4]+bytes([exact[-4]^1])+exact[-3:]):
        model.write_bytes(damaged)
        require(subprocess.run(command(exe,'--plan','--batch-stdio','--classifier',model),
                env=env,capture_output=True,timeout=20).returncode==2,'accepted broken classifier')
    model.write_bytes(exact)
    with serve(exe,env,None,'--classifier',model,'--parallel',2,batch=True) as (p,ready):
        require(ready['feature_layers']==8 and ready['label_names']==['fruit','transport'],
                'unexpected file labels')
        for i,order in enumerate([cases,cases[::-1],cases[:1],cases*2]):
            p.send(dict(cmd='batch',id=i,jobs=[dict(prompt=x) for x,y in order]))
            results,done=worker_result(p,i,len(order))
            for r,(x,y) in zip(results,order,strict=True):
                require(r['finish_reason']=='choice' and not r['output_tokens'] and r['answer']==y
                        and 'scores' not in r and r['raw_scores'][r['choice']]==max(r['raw_scores'])
                        and r['margin']>0,'training round-trip failed')
        p.send(dict(cmd='batch',id=6,jobs=rows))
        p.result(6,'error')
    text=Path(exe).with_name('perigee_text.exe')
    lexical=cache/'short-text.pgt'
    def fit_text(items,out):
        train.write_text(''.join(json.dumps(r)+'\n' for r in items),encoding='utf-8')
        fit=subprocess.check_output([text,'--batch',train,'--fit-labels',out],env=env,timeout=30)
        require(json.loads(fit)['examples']==len(items),'CPU fit lost examples')
    bad=cache/'other-labels.pgt'
    fit_text([dict(prompt='x',label='first'),dict(prompt='y',label='second')],bad)
    fit_text(rows[::-1],lexical)
    base=('--classifier',model,'--lexical-head',lexical,'--parallel',2)
    for extra in [('--gpu-fraction',0),('--gpu-fraction',1.1),('--text-weight',-1),
                  ('--text-weight',17),('--gpu-fraction',1,'--gpu-fraction',1)]:
        result=subprocess.run(command(exe,'--plan','--batch-stdio',*base,*extra),
                              env=env,capture_output=True,timeout=30)
        require(result.returncode==2,'accepted invalid routing settings')
    wrong=command(exe,'--plan','--batch-stdio','--classifier',model,'--lexical-head',bad)
    require(subprocess.run(wrong,env=env,capture_output=True,timeout=30).returncode==2,
            'accepted different label sets')
    with serve(exe,env,None,*base,'--gpu-fraction',.5,'--text-weight',.25,batch=True) as (p,ready):
        require(ready['gpu_fraction']==.5 and ready['text_weight']==.25,'bad routing defaults')
        for i,order in enumerate([cases,cases[::-1],cases[:1],cases*2]):
            jobs=[dict(id=k,prompt=x) for k,(x,y) in enumerate(order)]
            p.send(dict(cmd='batch',id=i,jobs=jobs))
            results,done=worker_result(p,i,len(jobs))
            ranked=sorted(range(len(jobs)),key=lambda k:(results[k]['lexical_margin'],k))
            reviewed=set(ranked[:(len(jobs)+1)//2])
            for k,(r,(x,y)) in enumerate(zip(results,order,strict=True)):
                require(r['id']==k and r['answer']==y and r['reviewed']==(k in reviewed)
                        and bool(r['input_tokens'])==r['reviewed'] and r['output_tokens']==0,
                        'routed label, order or decision changed')
    print('Trained heads, label checks, routing, rejection and resident inference passed',flush=True)


def pool_live(exe,env,cache):
    # Switching tiers used to collide at 96 short vs 32 shared rows.
    from perigee_batch import cases
    jobs=cases('tags',96,6012)[1]
    common='The archive contains inactive warehouse lots. '*232
    with serve(exe,env,None,'--direct-answer','--parallel',96,'--ctx',4096,'--effort','low',
               '--batch-pool',12288,batch=True) as (p,ready):
        require(ready['batch_pool']==12288 and ready['direct_answer'],'worker lost pool settings')
        for i,(n,folder) in enumerate([(96,''),(32,common),(96,'')],1):
            group=[dict(j,prompt=folder+j['prompt']) for j,y in jobs[:n]]
            p.send(dict(cmd='batch',id=i,jobs=group))
            rows,stats=worker_result(p,i,n)
            require(stats['peak_pages']>0 and stats['peak_pages']*64+n<=12288 and
                    (stats['shared_tokens']>=1024)==bool(folder),'wrong worker graph or row pool')
            for row,(j,y) in zip(rows,jobs[:n],strict=True):
                require(row['answer'].strip()==y and row['finish_reason']=='stop'
                        and row['id']==j['id'],'direct queue crossed request boundaries')
        p.send(dict(cmd='batch',id=4,jobs=[dict(prompt='A',max_tokens=2400)]*8))
        p.result(4,'error')
        p.send(dict(cmd='batch',id=5,jobs=[jobs[0][0]]))
        single,done=worker_result(p,5,1)
        require(single[0]['answer'].strip()==jobs[0][1],'worker failed to recover from pool limit')
    print('Direct generation, pooled queue and alternating graph widths passed',flush=True)


def groups_live(exe,env,cache):
    with serve(exe,env,None,'--parallel',6,'--effort','low','--group-prefixes',128,
               '--token-stats',batch=True) as (p,ready):
        require(ready['group_cost']==128,'missing grouping threshold')
        jobs=[]
        for i in range(6):
            name=['red','blue'][i%2]
            text=(f'This is the {name} warehouse. '+('We keep the records here. '*49)+
                  f'We label each case {name}.\n\nCase {i}. Return only its lowercase color.')
            jobs.append(dict(id=900-i,prompt=text,max_tokens=400))
        for i,order in enumerate([jobs,jobs[::-1],jobs[:2],jobs[::2]]):
            p.send(dict(cmd="batch",id=i,jobs=order))
            results,done=worker_result(p,i,len(order))
            require(done['prefix_groups']==(2 if i<2 else 1) and
                    (done['group_saved_tokens']>0)==(i<2),'missed or invented prefix group')
            for job,row in zip(order,results,strict=True):
                expected='red' if job['id']%2==0 else 'blue'
                require(row['id']==job['id'] and row['answer'].strip()==expected and
                        row['finish_reason']=='stop' and row['mean_nll']>=0,
                        "group changed request identity or response")
    print('Grouped queues, alternating order, unrelated inputs and per-job scores passed',flush=True)


def signals_live(exe,env,cache):
    import math
    batch=cache/'stats.jsonl'
    jobs=[dict(prompt="Give a one-sentence description of a mountain.",seed=4321+i,
               max_tokens=96,id=i) for i in range(5)]
    batch.write_text(''.join(json.dumps(job)+'\n' for job in jobs),encoding='utf-8')
    flags=('--parallel',4,'--effort','low','--ctx',1024)
    def plain(stats):
        args=command(exe,'--date',DATE,'--batch',batch,*flags,*stats)
        result=subprocess.run(args,env=env,capture_output=True,timeout=60)
        require(result.returncode in (0,3),f'failed statistics test {result.stderr[-200:]!r}')
        return sorted([json.loads(line) for line in result.stdout.splitlines()],key=lambda r:r['index'])
    def answers(rows):
        return [(r['answer'],r['output_tokens'],r['finish_reason']) for r in rows]
    baseline=plain([])
    require(not any('mean_nll' in r for r in baseline),'default collects statistics')
    with serve(exe,env,None,*flags,'--token-stats',batch=True) as (p,ready):
        require(ready['token_stats'],'missing token statistics')
        invalid=[dict(temperature=-.1),dict(temperature=1e200),dict(temperature='hot'),
                 dict(top_k=65),dict(top_k=3.5),dict(top_p=0),dict(top_p=1.1),dict(top_p=1e-99),
                 dict(seed=3),dict(temperature=True)]
        for i,params in enumerate(invalid):
            p.send(dict(cmd='batch',id=i,jobs=jobs,**params))
            p.result(i,'error')
        sample=dict(temperature=.77,top_k=16,top_p=.93)
        history=[]
        for i,params in enumerate([{},sample,{},sample],start=50):
            p.send(dict(cmd='batch',id=i,jobs=jobs,**params))
            rows,_=worker_result(p,i,len(jobs))
            history.append(answers(rows))
            for row in rows:
                require(0<=row['mean_nll']<=row['max_nll']<math.inf and
                        0<=row['mean_entropy']<=row['max_entropy']<=math.log(202048)+1e-4 and
                        0<=row['below_half']<=row['output_tokens'],'invalid model score')
        require(history[0]==answers(baseline)==history[2] and history[1]==history[3]
                and history[1]!=history[0],"sampling leaked between requests or changed greedy output")
    print('Model statistics, per-order sampling defaults and reproducibility passed',flush=True)


def batch_draft_live(exe,env,cache):
    with serve(exe,env,None,'--batch-draft','--ctx',4096,'--kv-q8','--direct-answer','--batch-pool',4352,
               '--effort','low','--token-stats',batch=True) as (p,ready):
        require(ready['dflash'] and ready['parallel']==4 and ready['token_stats'],
                'missing resident batch draft')
        colors=['amber','green','red','white','purple','blue','yellow','pink','orange']
        header='The room is empty. '*480
        jobs=[dict(prompt=header+f'Reply with just the word {s}, without punctuation.',
                   id=s,max_tokens=48,seed=912+i) for i,s in enumerate(colors)]
        for i,order in enumerate((jobs,jobs[::-1],jobs[:3],jobs[1:2],jobs)):
            p.send(dict(cmd='batch',id=i,jobs=order))
            rows,end=worker_result(p,i,len(order))
            require(0<=end['draft_accepted']<=end['draft_proposed'] and end['draft_proposed']>0,
                    'missing batch draft counters')
            require(not end['incomplete'] and end['shared_tokens']>2048 and
                    [r['id'] for r in rows]==[j['id'] for j in order] and
                    all(r['finish_reason']=='stop' and r['answer'].strip().lower()==r['id']
                        for r in rows), 'draft batch mixed private responses or missed shared prefix')
            if i==1:
                require(end['reused_tokens']==end['shared_tokens'], 'draft lost the shared input')
        # A larger private cap now requires the page table in the same worker.
        require(ready["batch_pool"]==4352,"draft did not reserve the requested budget")
        prompts=[dict(j,prompt=j["prompt"][len(header):],max_tokens=1500) for j in jobs]
        for n,order in enumerate((prompts,prompts[::-1]),5):
            p.send(dict(cmd="batch",id=n,jobs=order))
            rows,end=worker_result(p,n,len(order))
            require(0<end["peak_pages"]*64<=4352-4 and end["draft_proposed"]>0 and
                    not end["incomplete"] and [r["id"] for r in rows]==[j["id"] for j in order] and
                    all(r["finish_reason"]=="stop" and r["answer"].strip().lower()==r["id"]
                        for r in rows), "paged draft mixed private jobs")
    print('DFlash batch, reversed jobs, refill, private pages and shared ring reuse passed',flush=True)


def worker_live(exe,env,cache):
    labels=cache/'worker-labels.json'
    labels.write_text('["Red","Green","Blue"]',encoding='utf-8')
    colors=['Red','Green','Blue','Green','Red']
    jobs=[dict(id=f'item-{i}',prompt=f'The item is {name}.') for i,name in enumerate(colors)]
    with serve(exe,env,None,'--parallel',3,'--effort','low','--classify',labels,batch=True) as (p,ready):
        require(ready['batch'] and ready['parallel']==3 and ready['labels']==3
                and ready['context']==1024,'bad queue handshake')
        for number,order in enumerate([jobs,jobs[::-1],jobs[:1],jobs[:3],jobs]):
            p.send(dict(cmd='batch',id=number,jobs=order))
            rows,end=worker_result(p,number,len(order))
            require([r['id'] for r in rows]==[r['id'] for r in order] and not end['incomplete']
                    and end['output_tokens']==0 and end['shared_tokens']>0,'wrong worker counts')
            require(end['reused_tokens']==(0 if number==0 else min(prev,end['shared_tokens'])),
                    'wrong resident prefix reuse')
            prev=end['shared_tokens']
            for r in rows:
                require(r['finish_reason']=='choice' and r['answer']==colors[int(r['id'][-1])],
                        'wrong label or stale state')
        p.send(dict(cmd='forget',id=11),dict(cmd='batch',id=12,jobs=jobs))
        require(p.result(11,'done')[0]['forgotten'],'forget missing')
        require(worker_result(p,12,len(jobs))[1]['reused_tokens']==0,'stale reuse after forget')
        for number,bad in enumerate([{},[],[1],[*jobs,{}],[dict(prompt='x',seed=2)],
                                     [dict(prompt=' word'*2048)],[{}]*4097],start=13):
            p.send(dict(cmd='batch',id=number,jobs=bad))
            p.result(number,'error')
        p.send(dict(cmd='batch',id=20,jobs=jobs,temperature=.1))
        p.result(20,'error')
        p.send(dict(cmd='answer',id=21,prompt='hi'),dict(cmd='batch',id=22,jobs=jobs))
        p.result(21,'error')
        worker_result(p,22,len(jobs))
    with serve(exe,env,None,'--parallel',4,'--effort','low',batch=True) as (p,ready):
        require(ready['batch'] and ready['labels']==0,'wrong worker type')
        loop=[dict(prompt='Return the word amber.',max_tokens=1,id=9)]
        p.send(dict(cmd='batch',id=1,jobs=loop))
        rows,end=worker_result(p,1,1)
        require(end['incomplete'] and rows[0]['finish_reason']=='length' and not rows[0]['answer'],
                'failed to report length cap')
        p.send(dict(cmd='batch',id=2,jobs=[dict(prompt='Explain the alphabet.',max_tokens=512)]*16),
               dict(cmd='stop'))
        cancelled=p.receive()
        require(cancelled['event']=='cancelled' and cancelled['id']==2,'unacknowledged stop')
        for i in (3,4):
            order=[dict(prompt=f'Reply with just the word {s}, without punctuation.',
                        max_tokens=384,id=s) for s in ('amber','green','red')]
            p.send(dict(cmd='batch',id=i,jobs=order))
            rows,end=worker_result(p,i,3)
            require(all(r['answer'].strip().lower()==r['id'] and r['finish_reason']=='stop' for r in rows)
                    and not end['incomplete'] and end['reused_tokens']==(end['shared_tokens'] if i==4 else 0),
                    'failed fresh generation after cancellation')
    with serve(exe,env,None,'--parallel',2,'--classify',labels,
               '--effort','low','--review-below','1','--max-tokens',384,batch=True) as (p,_):
        for i in (5,6):
            p.send(dict(cmd='batch',id=i,jobs=jobs[:1]*3))
            rows,end=worker_result(p,i,3)
            require(not end['incomplete'] and all(r['reviewed'] and r['answer']=='Red' for r in rows),
                    'repeated review lost prefix')
    print('Resident generation, review, prefix reuse, forget, cancel and invalid orders passed',flush=True)


def labels_live(exe,env,cache):
    from perigee_labels import direct_answer
    labels=["Red","Green","Blue"]
    categories=cache/"classes.json"
    categories.write_text(json.dumps(labels),encoding="utf-8")
    lines=cache/"colors.jsonl"
    data=[dict(id=i,prompt=f"Item {i}. "+"The package was processed at noon. "*n+
               f"The color for this item is {labels[i%3]}.") for i,n in enumerate((0,309,7,10,41,3,0))]
    for items,width in ((data,3),(data[::-1],7)):
        lines.write_text(''.join(json.dumps(s)+'\n' for s in items),encoding="utf-8")
        result=subprocess.run(command(exe,'--batch',lines,'--classify',categories,'--parallel',width,
                    '--effort','low','--date',DATE),env=env,capture_output=True,timeout=120)
        require(result.returncode==0,f'classification failed {result.stderr[-300:]!r}')
        rows=[json.loads(line) for line in result.stdout.splitlines()]
        require(sorted(r['index'] for r in rows)==list(range(len(data))),'incomplete label output')
        for row in rows:
            direct_answer(row,labels)
            require(row['id']==items[row['index']]['id'] and row['answer']==labels[row['id']%3],
                    "label routing failed")
    # Review every job including identical prompts, with and without
    # space to finish. A truncated review cannot return a forced label.
    items=[dict(id=i,prompt="The item is Red.") for i in range(3)]
    lines.write_text(''.join(json.dumps(s)+'\n' for s in items),encoding="utf-8")
    for cap in (1,512):
        checked=subprocess.run(command(exe,'--batch',lines,'--classify',categories,'--parallel',2,
                    '--review-below',1,'--max-tokens',cap,'--effort','low','--date',DATE),
                    env=env,capture_output=True,timeout=120)
        require(checked.returncode==(3 if cap==1 else 0),"review status")
        rows=[json.loads(line) for line in checked.stdout.splitlines()]
        require(sorted(r['index'] for r in rows)==list(range(3)),"missing review")
        for row in rows:
            require(row['reviewed'] and row['output_tokens']>0 and row['initial_choice']==0
                    and row['review_input_tokens']==row['input_tokens']-3,"wrong review prompt")
            if cap==1:
                require(row['choice']==-1 and row['finish_reason']=='length' and not row['answer'],
                        "gave a label after an incomplete review")
            else:
                require(row['choice']==0 and row['finish_reason']=='choice' and row['answer']=='Red',
                        "wrong label after complete review")
    print("Packed single-letter scoring, review and label routing passed",flush=True)


def links_live(exe,env,cache):
    from perigee_links import chains,questions
    contents,records=chains(144,876)
    doc=cache/'cargo.txt'
    doc.write_bytes(contents.encode())
    lines=contents.splitlines()
    with serve(exe,env,cache,"--document",doc,"--search-tokens",256,"--search-hops",3) as (p,ready):
        require(ready["search_hops"]==3 and ready["indexed_passages"]==len(lines),"hop control ignored")
        for i,(kind,prompt,expected,needed) in enumerate(questions(records,2,112)):
            p.send(dict(id=i,cmd="search",prompt=prompt))
            s=p.receive()
            require(s["event"]=="sources" and s["id"]==i and 0<s["source_tokens"]<=256 and
                    0<=s["linked_depth"]<=min(3,s["linked_passages"]) and
                    all(any(span["first_line"]<=lines.index(x)+1<=span["last_line"] for span in s["sources"])
                        for x in needed),f"missing links in {kind}")
    print("Linked reference coverage, depth and excerpt limits passed",flush=True)


def expansion_live(exe,env,cache):
    # The auxiliary generation may overwrite the beginning of each
    # physical KV ring even if that ring has wrapped many times.
    import hashlib
    flags=("--document",doc_for_search(cache),"--search-tokens",256,"--search-expand","--kv-q6")
    with serve(exe,env,cache,*flags) as (p,info):
        require(info["search_expand"],"expansion is not active")
        def search(i,query):
            p.send(dict(id=i,cmd="search",prompt=query))
            e=p.receive()
            require(e["event"]=="sources" and e["id"]==i and e["source_tokens"]<=256 and
                    e["expanded"] and not e["expansion_preview"] and
                    any(s["first_line"]<=1901<=s["last_line"] for s in e["sources"]),
                    f"missing expanded sources {e}")
            return e
        def snapshot(i):
            p.send(dict(id=i,cmd="save",slot="front",disk=True))
            p.result(i,"saved")
            with (cache/"front.pkv").open("rb") as f:
                return hashlib.file_digest(f,"sha256").digest()
        def ask(i,question,limit):
            p.send(dict(id=i,cmd="answer",prompt=question,temperature=0,effort="low",max_tokens=limit))
            meta=p.receive()
            require(meta["event"]=="sources" and meta["id"]==i,"missing answer sources")
            done,answer,_=p.result(i,"done")
            return meta,done,answer
        question="Which label is on the indigo drum? Return just the label."
        start=search(300,question)
        require(start["expansion_output"]>0,"no suggestions")
        cached,first,reply=ask(301,question,512)
        require(cached["expansion_cached"] and cached["sources"]==start["sources"] and
                reply.strip()=="FJ-192" and first["why"]=="stop","bad answer or query cache")
        before=snapshot(302)
        search(303,"What label identifies the indigo drum?")
        require(before==snapshot(304),"query expansion modified the active short history")
        _,again,repeated=ask(305,question,512)
        require(again["read"]==0 and again["kept"]==first["read"] and repeated==reply,
                "lost an exact retry because of a search")
        long_question=" box"*2800+"\n"+question
        status,initial,_=ask(306,long_question,1)
        require(not status["expanded"] and initial["read"]+initial["kept"]>2816,
                "long search did not fall back to literal terms")
        before=snapshot(307)
        search(308,"Find the tag on the indigo drum.")
        require(before==snapshot(309),"query expansion modified a wrapped history")
        _,retry,_=ask(310,long_question,1)
        require(retry["read"]==0 and retry["kept"]==initial["read"]+initial["kept"],
                "query expansion invalidated a long retry")
    print("Expanded search, exact retries and byte-identical live history checks passed",flush=True)


def batch_live(exe, env, cache):
    # Process more than two waves of requests. An identical document
    # extends beyond the local window, with distinct private positions.
    lines=cache/"requests.jsonl"
    doc=cache/"records.txt"
    names=('copper','indigo','onyx','amber','green','azure','peach','grey','orange','gold','purple')
    expected={f'lot{i}':word for i,word in enumerate(names)}
    doc.write_text(''.join(f'Package {i} moved through station eight and was delivered.\n'
                           for i in range(280))+
                   ''.join(f'The tag for {k} is {v}.\n' for k,v in expected.items()),encoding='utf-8')
    jobs=[dict(id=k,prompt=f'What is the tag for {k}? Return just the lowercase word.'
               +(' Do not include punctuation.' if i%2 else ''),seed=i*1037)
          for i,k in enumerate(expected)]
    args=command(exe,'--batch',lines,'--document',doc,'--max-tokens',512,'--parallel',5,
                 '--date',DATE,'--effort','low','--kv-q8','--temp',.55,
                 '--document-cache','lots','--cache-dir',cache)
    def batch(items,status,code=0):
        lines.write_text(''.join(json.dumps(x)+'\n' for x in items),encoding='utf-8')
        plan=json.loads(subprocess.check_output(args+['--plan'],env=env,timeout=30))
        p=subprocess.run(args,env=env,capture_output=True,timeout=180)
        require(p.returncode==code and f'[Perigee document] {status}'.encode() in p.stderr,
                f'batch failed with {p.returncode} {p.stderr[-500:]!r}')
        rows=[json.loads(line) for line in p.stdout.splitlines()]
        require(2560<plan['document_cache_tokens']<=plan['shared_tokens']
                and (cache/'doc-lots.pkv').stat().st_size==plan['document_cache_bytes']
                and len(rows)==len(items) and sorted(r['index'] for r in rows)==list(range(len(items))),
                'wrong batch layout or lost response')
        result={}
        for r in rows:
            key=r['id']
            require(items[r['index']]['id']==key,'mismatched request index')
            if key=='limit':
                require(r['finish_reason']=='length' and r['output_tokens']==1 and not r['answer'],
                        'partial output labeled complete')
            else:
                require(r['finish_reason']=='stop' and r['answer'].strip()==expected[key],
                        f"incorrect batch answer {key} {r['answer'][:80]!r}")
                result[key]=(r['answer'],r['input_tokens'],r['output_tokens'])
        return result

    a=batch(jobs,'built')
    b=batch(jobs[::-1],'hit')
    require(a==b,'seeded batch result depends on placement or cache hit')
    batch([dict(id='limit',prompt='Write an essay.',max_tokens=1),*jobs[:5]],'hit',3)
    # Put private tags beyond a shared document. The two longest
    # prompts must wrap their own sliding rings without losing another
    # job's private KV. Change every other tag without changing lengths.
    def private(names):
        result=[]
        for i,name in enumerate(names):
            n=(299,270,27,9,28,3,8,9,6,4,8)[i]
            text=(f"Private log {i}.\n"+f"A package reached station {i} and was processed today.\n"*n+
                  f"The new private password is {name}.\n"
                  "What is the new private password? Return only that one word.")
            result.append(dict(id=f"lot{i}",prompt=text,seed=i*1037))
        return result
    items=private(names)
    original=batch(items,'hit')
    altered=list(names)
    for i in range(1,len(names)-2,4):
        altered[i],altered[i+2]=altered[i+2],altered[i]
    expected.update({f"lot{i}":word for i,word in enumerate(altered)})
    changed=batch(private(altered)[::-1],'hit')
    for i in range(0,len(names),2):
        key=f'lot{i}'
        require(changed[key]==original[key],"unchanged seeded job diverged")
    print("Seeded queue, private histories, reordering, ring wrap, slot refill and batch disk reuse passed",flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe",type=Path,default=ENGINE/"bin/perigee.exe")
    ap.add_argument("--live",action="store_true", help="Run live production protocol tests as well")
    ap.add_argument("--host-embeddings",action="store_true",
                    help="Run live checks with the input tables in pinned system memory")
    args = ap.parse_args()
    if args.host_embeddings and not args.live:
        ap.error("--host-embeddings requires --live")
    if args.live and not args.exe.with_name("perigee_text.exe").is_file():
        ap.error("--live also needs perigee_text.exe next to perigee.exe. Build with -Target lexical or all.")
    env = runtime.environment("rocm-10.0")
    with tempfile.TemporaryDirectory(prefix="perigee-Δ-🌍-") as tmp:
        offline(args.exe,env,Path(tmp))
        search_only(args.exe,env,Path(tmp))
        if args.live:
            live(LiveEngine(args.exe,args.host_embeddings),env,Path(tmp))


if __name__ == "__main__":
    main()
