"""Compare local Muse engines on shared input IDs and independently grade finished answers.

See PERIGEE-RESULTS.md for the exact invocation. Uses the pinned model and builds
in hypergravity-runtime, launches one child at a time and never downloads anything.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import csv
from dataclasses import dataclass
import hashlib
import json
import mmap
from pathlib import Path
import platform
import random
import statistics
import struct
import subprocess
import sys
import threading
import time
from typing import Any

import carnelian
import fetch
import gpu
import measure
import prompts
import perigee_tasks
import runtime
from compare_perigee import verify_session_list_edit

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / 'perigee' if (HERE.parent / 'perigee/trial.cpp').exists() else HERE.parent
SEED = 19770423
CONTEXT = 32768
CONTEXTS = (4096, 6144, 8192, 12288, 18432, CONTEXT)
EOG = {200001, 200008}
MIB = 1024**2
TIMEOUT = 300
clock = time.perf_counter
DISTRIBUTIONS = {
    'rocm': ('rocm-10.0','b13741'), 'vk': ('vulkan','b13741'),
    'rocm-new': ('rocm-10.0','b13802'), 'vk-new': ('vulkan','b13802'),
    'vk-lms': ('vulkan','lms290'), 'rdna': ('rocm-10.0',runtime.RDNA),
}
# Suffixes are part of the saved experiment. A mixed control permits
# ngram-simple before DFlash-2, using the same 8-token lookup as the
# standalone control. The server decides which proposals to verify.
CONTROLS = {tag+name:(backend,build,n,mode)
            for tag,(backend,build) in DISTRIBUTIONS.items()
            for name,n,mode in [(str(count)+suffix,count,kind)
                                for count in (3,5,7,10,15)
                                for suffix,kind in (('','draft'),('-mix','mixed'))] +
                               [('-base',0,'base'),('-lookup',0,'lookup')]}
CONFIGS = ('before', 'after', 'linear', 'pure', 'before-base', 'after-base', *CONTROLS, *carnelian.CONFIGS)
BUDGET = {'fixed128': 128, 'code': 1024, 'prose': 1024, 'edit': 1024, 'client': 4096,
          'code8k': 128, 'prose30k': 128, 'needle8k': 1024, 'needle30k': 1024}
CORE = tuple(BUDGET)
BUDGET.update({name:task.limit for name,task in perigee_tasks.TASKS.items()})
CLASSIC = tuple(BUDGET)
RATE_INPUTS = {'rate4k':('code8k',4096),'rate16k':('prose30k',16384)}
BUDGET.update({k:128 for k in RATE_INPUTS})
STANDARD=tuple(BUDGET)
REVISIONS=('timeout','rename','paths','units')
TRANSFORMS=(*REVISIONS,'storage','shipping','schedule','badges')
BUDGET.update({k:4096 for k in TRANSFORMS})
LIMITED = {'fixed128', 'code8k', 'prose30k', *RATE_INPUTS}
NEEDLE = 'copper-4267-birch'
DATE = '2026-12-28'


def make_client(n=40):
    """A source-preserving edit long enough to test copying through several batches."""
    source = ['"""Simple client interface."""', '', 'class Client:',
              '    def __init__(self, transport):', '        self.transport = transport', '']
    verbs = ('store','report','patch','post','apply','validate','update')
    nouns = ('receipt','order','item','discount','tax','part','account','shipment','draft')
    for i in range(n):
        method = f'{verbs[i % len(verbs)]}_{nouns[i % len(nouns)]}'
        source.extend([f'    def {method}(self, number, data):',
                       f'        return self.transport.call("{method}", number, data, timeout=30)', ''])
    text = '\n'.join(source)
    message = ('Change only the timeout from 30 to 60 in the store_receipt method in client.py. '
               'Leave all other timeouts, blank lines and indentation as they are. Reply with the '
               'entire updated file in plain text. Do not include Markdown or commentary.\n\n' + text)
    return message, text.replace('timeout=30', 'timeout=60', 1)


def rewrite(case):
    """Source and ground truth are fixed before tokenization."""
    rng=random.Random(SEED)
    if case=='timeout':
        source=make_client(40)[0].split('\n\n',1)[1]
        old,new='timeout=30','timeout=60'
    elif case=='rename':
        values=rng.sample(range(1000,10000),52)
        source='\n'.join(f'  add_price(invoice, "{c}", locale, currency, tax_table);' for c in values)
        old,new='invoice','receipt'
    elif case=='paths':
        values=rng.sample(range(10000,99999),48)
        source='\n'.join(f'copy assets/archive/file_{n}.txt output/segment_{i}.txt' for i,n in enumerate(values))
        old,new='assets/archive/','assets/'
    elif case=='units':
        values=rng.sample(range(100,1000),64)
        source='\n'.join(f'zone-{i+1:02d} | temperature | {n} degrees | pending' for i,n in enumerate(values))
        old,new=' degrees',' degrees Celsius'
    else:
        raise ValueError(case)
    prompt=(f"Replace every occurrence of the literal string {old!r} with {new!r}. "
            "Preserve all other text, line breaks and indentation. Return only the resulting "
            "plain text, without Markdown fences, commentary or omissions.\n\n"+source)
    return prompt,source.replace(old,new)


def transform(case):
    """Generate synthetic inputs and reference answers independently of engine output."""
    if case in REVISIONS:
        return rewrite(case)
    if case=='storage':
        # Several distinct keys contain similar text. A blanket substitution
        # of every value, even in one stanza, would change the result.
        rng=random.Random(290711)
        lines=[]
        for i in range(28):
            lines.extend([f'[node_{i:02}]',f'port = {rng.randrange(9000,9999)}',
                          'read_timeout = 15','write_timeout = 15',''])
        source='\n'.join(lines)
        message=('In this INI file change every read_timeout from 15 to 45. Keep write_timeout '
                 'and all other lines exactly as they are. Return the entire file. '
                 'Plain text only, no fences or commentary.\n\n'+source)
        return message,source.replace('read_timeout = 15','read_timeout = 45')
    if case=='shipping':
        message=('Print exactly 84 label codes, one per line. Use a four-digit serial number, '
                 'counting down from 1060 through 0977 inclusive. The prefixes cycle through '
                 'ON, QC, BC in that order. First three lines are ON-1060, QC-1059, BC-1058. '
                 'Output just the codes with no bullets, blank lines, fences or explanation.')
        return message,'\n'.join(f"{('ON','QC','BC')[i%3]}-{1060-i:04}" for i in range(84))
    if case=='schedule':
        message=('Create a CSV with header slot,start_ms,end_ms,queue. Slots run from 1 to 64. '
                 'The first starts at 1000 ms and each slot lasts 25 ms. Use the exclusive end '
                 'so each start equals the preceding end. Queues alternate blue then gold. '
                 'Use plain decimal integers. The first data row is 1,1000,1025,blue. '
                 'Return only CSV, no spaces, quotes, fences or commentary.')
        rows=[f"{i+1},{1000+25*i},{1025+25*i},{('blue','gold')[i%2]}" for i in range(64)]
        return message,'\n'.join(['slot,start_ms,end_ms,queue',*rows])
    if case=='badges':
        message=('Write exactly 72 SQL inserts for a table called badges. The code runs from '
                 '101 to 172 inclusive. Repeat the color pattern red, red, green, blue. '
                 "Follow this exact format on each line including spacing and capitalization. "
                 "INSERT INTO badges (code, color) VALUES (101, 'red'); "
                 'Plain text only. No comments, blank lines or code fences.')
        return message,'\n'.join("INSERT INTO badges (code, color) VALUES "
                          f"({101+i}, '{('red','red','green','blue')[i%4]}');" for i in range(72))
    raise ValueError(case)


def valid_keys(keys):
    return set(keys) in (set(CORE),set(CLASSIC),set(STANDARD),set(BUDGET))


def prepare(log,transforms=False):
    """Use the reference tokenizer exactly once, including the BOS in each budget."""
    with runtime.tokenizer(log) as (base, _):
        short = prompts.make_prompts(base, short=True)
        long = prompts.make_prompts(base)

        def encode(text, special=True):
            return runtime.post(base, '/tokenize', dict(content=text, add_special=False,
                                                         parse_special=special))['tokens']

        def render(text):
            template = dict(current_date=DATE, reasoning_effort='medium')
            result = runtime.post(base, '/apply-template', dict(messages=[prompts.user(text)],
                reasoning_effort='medium', chat_template_kwargs=template, add_generation_prompt=True))['prompt']
            if 'Reasoning strength: 32.' not in result or not result.endswith('<|start|>assistant'):
                raise ValueError('Unexpected Muse template')
            return result

        def needle(count):
            before, after = render('Read this reference excerpt.\n{source}\n'
                'Which code does the embedded inventory note specify? Return only the code.').split('{source}')
            head, tail = prompts.start_tokens(encode(before)), encode(after)
            note = encode(f'\n\nInventory note. The specified code is {NEEDLE}.\n\n', False)
            body = encode(prompts.corpus()[1], False)
            size = count - len(head) - len(tail) - len(note)
            if len(body) < size:
                raise ValueError('Reference text too short')
            pos = size // 3
            return head + body[:pos] + note + body[pos:size] + tail

        extra = {k:prompts.start_tokens(encode(render(v.prompt))) for k,v in perigee_tasks.TASKS.items()}
        if transforms:
            extra.update({k:prompts.start_tokens(encode(render(transform(k)[0]))) for k in TRANSFORMS})
        return {**extra, **short, 'edit':long['edit'], 'fixed128':short['code'],
                'client':prompts.start_tokens(encode(render(make_client()[0]))),
                'code8k':long['code'], 'prose30k':long['prose'],
                'needle8k':needle(8192), 'needle30k':needle(30720)}


def include_rates(inputs,required):
    # Retain the original renderer and prompts. Shrink the middle context
    # of the fixed-length cases, sharing the header and the final request.
    if not set(required).intersection(RATE_INPUTS) and not set(inputs).intersection(TRANSFORMS):
        return inputs
    result=inputs.copy()
    for name,(parent,n) in RATE_INPUTS.items():
        original=inputs[parent]
        result.setdefault(name,original[:256]+original[-(n-256):])
    return result


def validate_cases(inputs, required=()):
    if not valid_keys(inputs) or not set(required).issubset(inputs):
        raise ValueError('Unexpected workload set')
    for key, ids in inputs.items():
        length = 30720 if key.endswith('30k') else 8192 if key.endswith('8k') else None
        if key in RATE_INPUTS:
            parent,length=RATE_INPUTS[key]
            data=inputs[parent]
            if ids!=data[:256]+data[-(length-256):]:
                raise ValueError('Changed fixed prefill control')
        if (not ids or ids[0] != 200000 or ids.count(200000) != 1 or
                (length is not None and len(ids) != length) or len(ids)+BUDGET[key] > CONTEXT or
                any(type(i) is not int or not 0 <= i < 202048 for i in ids)):
            raise ValueError(f'Invalid tokens for {key}')
    if inputs['fixed128'] != inputs['code']:
        raise ValueError('Throughput and code prompts should coincide')


class MuseDecoder:
    """Decode only the final assistant-to-user segment, independently of either engine."""
    direct_answer = False

    def __init__(self, model: Path, *, direct_answer=False):
        self.direct_answer = direct_answer
        direct = {*range(33,127), *range(161,173), *range(174,256)}
        inverse = {chr(j):j for j in direct}
        inverse.update({chr(i+256):j for i,j in enumerate(j for j in range(256) if j not in direct)})
        marker = b'tokenizer.ggml.tokens'
        self.pieces = []
        with model.open('rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
            at = data.find(marker) + len(marker)
            if at < len(marker) or struct.unpack_from('<IIQ', data, at) != (9,8,202048):
                raise ValueError('Expected Muse GGUF text token array')
            at += 16
            for i in range(202048):
                size, = struct.unpack_from('<Q',data,at)
                at += 8
                piece = data[at:at+size]
                at += size
                self.pieces.append(bytes(inverse[c] for c in piece.decode()) if i<200000 else piece)
        if self.pieces[200008]!=b'<|eot|>' or self.pieces[200023]!=b'<|message|>':
            raise ValueError('Unexpected Muse control tokens')

    def answer(self, ids):
        if not ids or ids[-1] not in EOG or any(i in EOG for i in ids[:-1]):
            return None
        if any(not 0 <= i < len(self.pieces) for i in ids):
            raise ValueError('Invalid token ID')
        # The assistant header itself is in the prompt for the first segment.
        header = b'<|start|>assistant to=user<|message|>'
        prefix = header if self.direct_answer else b'<|start|>assistant'
        text = prefix + b''.join(self.pieces[i] for i in ids[:-1])
        if text.count(header) != 1:
            return None
        value = text.split(header)[1]
        if b'<|start|>' in value or b'<|eom|>' in value:
            return None
        try:
            return value.decode('utf-8')
        except UnicodeDecodeError:
            return None


def grade(case, text):
    if case in LIMITED:
        return 'capped'
    if not text:
        return 'missing'
    if case in TRANSFORMS:
        expected=transform(case)[1].removesuffix('\n')
        return 'exact' if text.replace('\r\n','\n').removesuffix('\n')==expected else 'wrong'
    if case in perigee_tasks.TASKS:
        return 'exact' if perigee_tasks.matches(case,text) else 'wrong'
    if case in ('edit','client'):
        expected = prompts.EXPECTED if case == 'edit' else make_client()[1]
        return 'exact' if verify_session_list_edit(text, expected) else 'wrong'
    if case.startswith('needle'):
        return 'exact' if text.removesuffix('\n') == NEEDLE else 'wrong'
    if case == 'code':
        # Never execute generated source. Check syntax/signature and retain
        # the full visible answer hash for separate semantic review.
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return 'syntax-error'
        if (len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef)
                or tree.body[0].name != 'initials' or [a.arg for a in tree.body[0].args.args] != ['name']):
            return 'wrong-signature'
        return 'syntax+signature'
    return 'review'


@dataclass
class Output:
    tokens: list[int]
    eos: bool
    read: int
    cached: int
    prompt_ms: float
    decode_ms: float
    proposed: int
    accepted: int
    lookup: int = 0
    copies: int = 0
    steps: int = 0
    tree_steps: int = 0


class Trial:
    def __init__(self, proc, config):
        self.proc, self.config = proc, config

    def exchange(self, data):
        self.proc.stdin.write(json.dumps(data, separators=(',',':')) + '\n')
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError(f'No reply from trial adapter, process status {self.proc.poll()}')
        return json.loads(line)

    def __call__(self, ids, count, *, reuse=False, checkpoint=False):
        base = self.config.endswith('-base')
        # The legacy hybrid planner grew its nominal 10-token setting to 15.
        # The new engine treats this value as a hard maximum.
        depth = 10 if self.config == 'before' else 15
        r = self.exchange(dict(ids=ids, draft=0 if base else depth, limit=count, temperature=0,
            seed=SEED, tree=self.config!='linear', hybrid=not base and self.config!='pure', checkpoint=checkpoint,
            cutoff=0.25, reuse=reuse))
        return Output(r['tokens'],r['eog'],r['read'],r['kept'],r['ttft_ms'],
                      r['decode_ms'],r['drafted'],r['accepted'],r['lookup'],r['copies'],
                      r['steps'],r.get('tree_steps',0))


class Carnelian(Trial):
    def __call__(self,ids,count,*,reuse=False,checkpoint=False):
        if checkpoint:
            raise ValueError('Token comparison only')
        with carnelian.timeout(self.proc,TIMEOUT):
            result=self.exchange(dict(ids=ids,max_tokens=count,reuse=reuse,temperature=0,
                                      top_k=64,top_p=.95,min_p=0,seed=SEED))
        data=carnelian.decode(result,len(ids),count,reuse,EOG)
        return Output(**data,proposed=0,accepted=0)


class Llama:
    def __init__(self, base, effort="medium"):
        self.base = base
        self.effort = effort

    def __call__(self, ids, count, *, reuse=False, checkpoint=False):
        body = dict(prompt=ids, n_predict=count, temperature=0, seed=SEED, top_k=64, top_p=.95,
                    min_p=0.0, stream=False, id_slot=0, cache_prompt=reuse, return_tokens=True,
                    reasoning_effort=self.effort)
        with runtime.request(self.base,'/completion',body,timeout=TIMEOUT) as response:
            r = json.load(response)
        t = r['timings']
        if r.get('truncated') or t['predicted_n'] != len(r['tokens']):
            raise ValueError('Server truncated the request or token counts disagree')
        return Output(r['tokens'], r['stop_type']=='eos', t['prompt_n'], t['cache_n'],
                      t['prompt_ms'], t['predicted_ms'], t.get('draft_n',0), t.get('draft_n_accepted',0))

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


@contextlib.contextmanager
def launch(config, args, log, *, trial_options=(), trial_context=CONTEXT, monitor=None, on_start=None):
    # Queue measurements already own a guard. Single-request trials attach theirs here.
    if on_start is not None and monitor is not None:
        raise ValueError("Multiple monitors for one worker")
    owner = (contextlib.nullcontext(on_start) if on_start is not None else
             gpu.yield_when_busy(monitor,getattr(args,'yield_mib',0),
                                 shared_mib=getattr(args,'stop_shared_mib',0),**gpu.pressure_limits(args)))
    with owner as attach:
        with _launch(config,args,log,trial_options,trial_context,attach) as worker:
            yield worker


@contextlib.contextmanager
def _launch(config, args, log, trial_options, trial_context, attach):
    if config in carnelian.CONFIGS:
        sha=digest(args.carnelian)
        with carnelian.serve(args.carnelian,log,config,trial_context,TIMEOUT,
                            getattr(args,'car_chunk',None),on_start=attach) as (proc,ready):
            yield Carnelian(proc,config),proc.pid,ready,sha
    elif config in CONTROLS:
        backend,build,n,mode = CONTROLS[config]
        exe = runtime.server_exe(backend,build)
        sha = digest(exe)
        start = clock()
        host = getattr(args,'llama_host_embeddings',False)
        kv=getattr(args,'llama_kv','f16')
        draft=getattr(args,'llama_draft_kv','f16') if n else 'f16'
        p_min=getattr(args,'llama_cutoff',.25) if n else None
        with runtime.server(backend,n,log,context=trial_context,build=build,lookup=mode=='lookup',mixed=mode=='mixed',
                            p_min=p_min,kv=kv,draft_kv=draft,host_embeddings=host,
                            ubatch=getattr(args,'llama_ubatch',None),
                            load_mode=getattr(args,'llama_load_mode',None),
                            draft_ubatch=getattr(args,'llama_draft_ubatch',None) if n else None,
                            swa_full=getattr(args,'llama_swa_full',False),on_start=attach) as (base, pid):
            elapsed = (clock()-start)*1000
            measure.check_load(log.read_text(errors='replace'),runtime.BUILDS[backend][0],n,
                               host_embeddings=host,kv_type=kv,draft_type=draft,slot_context=trial_context)
            yield Llama(base,getattr(args,"effort","medium")), pid, elapsed, sha
    else:
        original = config.startswith('before')
        exe = args.before if original else args.current
        trial_options=trial_flags(args,original,trial_options)
        sha = digest(exe)
        draft = 'none' if config.endswith('-base') else fetch.ROOT/('dflash-'+fetch.MODEL)
        with log.open('wb') as stderr:
            start = clock()
            proc = subprocess.Popen([exe,fetch.ROOT/fetch.MODEL,draft,str(trial_context),*trial_options],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                    text=True, encoding='utf-8', env=runtime.environment('rocm-10.0'),
                    creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                if attach:
                    attach(proc)
                def guard():
                    if proc.poll() is None:
                        proc.kill()
                timer = threading.Timer(TIMEOUT, guard)
                timer.daemon = True
                timer.start()
                try:
                    hello = json.loads(proc.stdout.readline())
                    elapsed = (clock()-start)*1000
                finally:
                    timer.cancel()
                if '7900 XTX' not in hello['gpu']:
                    raise ValueError('Unexpected device')
                yield Trial(proc,config), proc.pid, elapsed, sha
            finally:
                proc.stdin.close()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                proc.stdout.close()
                if proc.returncode:
                    raise RuntimeError(f'Adapter exit {proc.returncode}. See {log}')


def measure_one(call, config, case, ids, decoder, answers):
    limit = BUDGET[case]
    start = clock()
    out = call(ids,limit)
    wall = 1e3*(clock()-start)
    n = len(out.tokens)
    if n < 2 or n > limit or out.cached or out.read != len(ids):
        raise ValueError(f'Unexpected counts for {config} {case}: {n=}, {out.cached=}, {out.read=}')
    if out.eos != (out.tokens[-1] in EOG) or (not out.eos and n != limit):
        raise ValueError('Unexplained early stop or inconsistent EOS')
    if case in LIMITED and n != limit:
        raise ValueError('Capped sample ended early')
    if config == 'pure' and (out.lookup or out.tree_steps):
        raise ValueError('Unexpected hybrid path in pure DFlash sample')
    if config.endswith('-base') and (out.proposed or out.lookup):
        raise ValueError('Speculation in a base sample')
    if not (0 <= out.accepted <= out.proposed and 0 <= out.copies <= out.lookup):
        raise ValueError('Invalid acceptance counters')
    if not (out.decode_ms > 0 and out.prompt_ms > 0 and wall > 0):
        raise ValueError('Invalid timer')
    text = decoder.answer(out.tokens) if out.eos else None
    answer_hash = hashlib.sha256(text.encode()).hexdigest() if text is not None else ''
    if text is not None:
        answers[answer_hash] = text
    car=config in carnelian.CONFIGS
    return dict(config=config, case=case, prompt=len(ids), input_sha256=prompts.fingerprint(ids),
                limit=limit, output=n, eos=int(out.eos), grade=grade(case,text),
                tokens_sha256=prompts.fingerprint(out.tokens), answer_sha256=answer_hash,
                wall_ms=round(wall,3), prompt_ms=round(out.prompt_ms,3), decode_ms=round(out.decode_ms,3),
                decode_tps=round(1000*(n-1)/out.decode_ms,3), steps=out.steps, tree_steps='' if car else out.tree_steps,
                accepted='' if car else out.accepted, proposed='' if car else out.proposed,
                copies='' if car else out.copies, lookup='' if car else out.lookup)


def append(path, row):
    append_rows(path,(row,))


def append_rows(path, rows):
    """Flush each completed batch together, even for thousands of results."""
    it=iter(rows)
    row=next(it,None)
    if row is None:
        return
    write_header = not path.exists()
    with path.open('a',newline='',encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=row.keys())
        if write_header:
            writer.writeheader()
        writer.writerow(row)
        writer.writerows(it)


def describe(path):
    with path.open(encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    for case in dict.fromkeys(r['case'] for r in rows):
        values = [r for r in rows if r['case']==case]
        if len({r['input_sha256'] for r in values}) != 1:
            raise ValueError('Mismatched prompt hashes')
        for config in dict.fromkeys(r['config'] for r in values):
            group = [r for r in values if r['config']==config]
            def median(key):
                return statistics.median(float(r[key]) for r in group)
            grades = sorted({r['grade'] for r in group})
            print(f"{config:13s} {case:10s} n={len(group)} wall={median('wall_ms'):8.1f}ms "
                  f"prompt={median('prompt_ms'):7.1f}ms decode={median('decode_tps'):6.1f} t/s {','.join(grades)}")


def trial_flags(args,original,flags=()):
    """Apply placement and prompt settings only to the current executable."""
    result=tuple(flags)
    if not original:
        if getattr(args,'host_embeddings',False):
            result+=('host-embeddings',)
        chunk=getattr(args,'prefill_chunk',None)
        if chunk:
            result+=(f'chunk={chunk}',)
    return result


def validate_context(lengths, cases, context):
    if type(context) is not int or context not in CONTEXTS:
        raise ValueError('Unsupported comparison context')
    if lengths['code'] + 128 > context:
        raise ValueError('Warmup does not fit the context')
    for case in cases:
        if lengths[case] + BUDGET[case] > context:
            raise ValueError(f'The prompt and output limit for {case} exceed the comparison context')


def request_order(tasks,round_id,repeats):
    """Keep the exact same randomized case order across engines and retries."""
    for repeat in range(1,repeats+1):
        cases=list(tasks)
        random.Random(SEED + 100*round_id + repeat).shuffle(cases)
        for case in cases:
            yield repeat,case


def measure_launch(args,config,round_id,position,inputs,decoder,log,rows,visible):
    """Return one complete process measurement including shutdown."""
    mon = gpu.Monitor() if args.telemetry else None
    try:
        preflight = gpu.check_quiet(mon,args.idle_mib,wait=getattr(args,'idle_wait',0),
                                    yield_mib=getattr(args,'yield_mib',0)) if args.idle_mib else {}
        start = clock()
        with launch(config,args,log,
                    trial_context=args.context,monitor=mon) as (call,pid,ready,exe_sha):
            print(f'Round {round_id} {config} ready in {ready:.0f} ms',flush=True)
            # Prime real kernels, GPU clocks, and the external server's shader cache.
            call(inputs['code'],128)
            for repeat,case in request_order(args.cases,round_id,args.repeat):
                mark = clock()
                row = measure_one(call,config,case,inputs[case],decoder,visible)
                stats = mon.summary(pid,mark) if mon else None
                row.update(round=round_id,position=position,repeat=repeat,
                           dedicated_mib=round(stats['process_bytes']/MIB,1) if stats else '',
                           shared_mib=round(stats['shared_bytes']/MIB,1) if stats else '',
                           adapter_mib=round(stats['peak_bytes']/MIB,1) if stats else '',
                           busiest_other_pct=max(stats['other_avg_pct'].values(),default=0) if stats else '',
                           other_engine_pct=gpu.contention(stats)['busy_pct'] if stats else '')
                rows.append(row)
                print(f"  {case:10s} {row['output']:4d} out  {row['wall_ms']:8.1f} ms "
                      f"{row['decode_tps']:6.1f} t/s  {row['grade']}",flush=True)
            stats = mon.summary(pid,start) if mon else None
            info=dict(config=config,round=round_id,position=position,
                   process_ready_ms=round(ready,3),exe_sha256=exe_sha,
                   peak_dedicated_mib=round(stats['process_bytes']/MIB,1) if stats else '',
                   peak_shared_mib=round(stats['shared_bytes']/MIB,1) if stats else '',
                   **preflight)
        return info
    finally:
        if mon:
            mon.close()


def run_position(args,config,round_id,position,inputs,decoder,answers):
    # A worker release discards the entire launch for timing purposes.
    # Keep interrupted samples separate and retry the same order and seed.
    # Never retry a completed run because of its timings or answer grades.
    root=args.output
    retries=getattr(args,'restarts',0)
    for attempt in range(1,retries+2):
        rows,visible=[],{}
        suffix=f'-attempt{attempt}' if attempt>1 else ''
        log=root/f'{round_id:02}-{config}{suffix}.log'
        start=clock()
        try:
            result=measure_launch(args,config,round_id,position,inputs,decoder,log,rows,visible)
        except gpu.WorkerInterrupted as error:
            append(root/'interruptions.csv',dict(round=round_id,position=position,config=config,
                attempt=attempt,completed=len(rows),reason=error.reason,
                attempt_ms=round((clock()-start)*1000,3)))
            append_rows(root/'partial.csv',(dict(row,attempt=attempt) for row in rows))
            if attempt>retries or not error.retryable:
                raise
            print(f'Released {config} due to {error.reason}. Waiting for a quiet window '
                  f'before retry {attempt}/{retries}.',flush=True)
            continue
        answers.update(visible)
        append_rows(root/'samples.csv',rows)
        append(root/'loads.csv',dict(result,restarts=attempt-1))
        (root/'visible.json').write_text(json.dumps(answers,indent=2,ensure_ascii=False),encoding='utf-8')
        return


def run(args):
    root = args.output
    root.mkdir(parents=True,exist_ok=False)
    if args.verify:
        for file, (size, expected) in fetch.FILES.items():
            path = fetch.ROOT/file
            if path.stat().st_size != size or digest(path) != expected:
                raise ValueError(f'Unexpected model contents in {file}')
        for backend,build in {CONTROLS[c][:2] for c in args.configs if c in CONTROLS}:
            runtime.preflight(backend,build)
    if args.inputs is None:
        # A fresh comparison supplies the complete set to later studies.
        # Timing and grading still use only the requested cases.
        inputs = prepare(root/'prepare.log', transforms=True)
    else:
        inputs = json.loads(args.inputs.read_text(encoding='utf-8'))
    inputs=include_rates(inputs,args.cases)
    validate_cases(inputs, args.cases)
    validate_context({k:len(v) for k,v in inputs.items()}, args.cases, args.context)
    (root/'inputs.json').write_text(json.dumps(inputs,separators=(',',':')),encoding='utf-8')
    decoder = MuseDecoder(fetch.ROOT/fetch.MODEL)
    (root/'settings.json').write_text(json.dumps(dict(seed=SEED, **vars(args), platform=platform.platform(),
        python=sys.version, models=fetch.FILES, temperature=0, cutoff=.25,
        car_source=carnelian.VERSION if any(k in carnelian.CONFIGS for k in args.configs) else None,
        external={k:CONTROLS[k] for k in args.configs if k in CONTROLS},
        date=DATE),default=str,indent=2),encoding='utf-8')
    answers = {}
    for round_id in range(1,args.rounds+1):
        order = args.configs if round_id % 2 else list(reversed(args.configs))
        for position,config in enumerate(order):
            run_position(args,config,round_id,position,inputs,decoder,answers)
    describe(root/'samples.csv')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--current',type=Path,default=ENGINE/'bin/perigee_trial.exe')
    p.add_argument('--before',type=Path)
    p.add_argument('--context',type=int,choices=CONTEXTS,default=CONTEXT,
                   help='Equal context allocation for all engines. Does not trim prompts or outputs.')
    p.add_argument('--carnelian',type=Path,help='Carnelian v2026.12.15 strata-glimmer')
    p.add_argument('--prefill-chunk',type=int,choices=(512,1024,2048),
                   help='Override the candidate prompt block size. Original binary is unchanged.')
    p.add_argument('--car-chunk',type=int,choices=(128,256,512,1024,2048))
    p.add_argument('--inputs',type=Path,help='Reuse an inputs.json produced by this script')
    p.add_argument('--output',type=Path,required=True,help='New directory for all logs and evidence')
    p.add_argument('--configs',nargs='+',choices=CONFIGS,default=['after','rocm10'])
    p.add_argument('--cases',nargs='+',choices=tuple(BUDGET),default=list(STANDARD))
    p.add_argument('--rounds',type=int,default=2)
    p.add_argument('--repeat',type=int,default=2)
    p.add_argument('--host-embeddings',action='store_true',
                   help='Keep current Perigee input tables in host memory')
    p.add_argument('--llama-host-embeddings',action='store_true',
                   help='Place only the llama.cpp input embedding table in host memory')
    p.add_argument('--llama-ubatch',type=int,choices=(64,128,256,512,1024,2048),
                   help='Override llama.cpp physical batch size')
    p.add_argument('--llama-cutoff',type=float,default=.25,help='DFlash minimum probability for llama.cpp')
    p.add_argument('--llama-kv',choices=('f16','q8_0'),default='f16')
    p.add_argument('--llama-draft-kv',choices=('f16','q8_0'),default='f16')
    p.add_argument('--llama-load-mode',choices=('none','mmap'))
    p.add_argument('--llama-draft-ubatch',type=int,choices=(64,128,256,512,1024))
    p.add_argument('--llama-swa-full',action='store_true')
    p.add_argument('--restarts',type=int,default=0,
                   help='Repeat a full launch after a GPU interruption, up to this many times per engine and round')
    gpu.pressure_flags(p)
    p.add_argument('--stop-shared-mib',type=int,default=0,
                   help='Stop this worker after two seconds at or above this much shared GPU memory')
    p.add_argument('--yield-mib',type=int,default=0,
                   help='End this benchmark if another GPU client holds this many MiB for two seconds')
    p.add_argument('--idle-wait',type=int,default=0,
                   help='Seconds to wait for a quiet GPU before each engine launch, with --idle-mib')
    p.add_argument('--idle-mib',type=int,default=0,
                   help='Require this many spare MiB and at most 5%% background GPU load before each launch')
    p.add_argument('--telemetry',action='store_true',help='Sample local Windows GPU counters')
    p.add_argument('--verify',action='store_true',help='Check model and server archive digests')
    args = p.parse_args()
    gpu.pressure_options(p,args)
    if args.restarts<0 or (args.restarts and not (
            args.idle_mib and args.idle_wait and (args.yield_mib or args.reserve_mib or args.stop_busy_pct))):
        p.error('Positive --restarts needs --idle-mib, --idle-wait and a competing workload threshold')
    if min(args.idle_mib,args.yield_mib,args.stop_shared_mib) < 0:
        p.error('GPU memory limits must be nonnegative')
    if args.idle_wait < 0 or args.idle_wait and not args.idle_mib:
        p.error('Use nonnegative --idle-wait together with --idle-mib')
    if args.idle_mib or args.yield_mib or args.stop_shared_mib:
        args.telemetry = True
    if args.host_embeddings and not set(args.configs).intersection(('after','after-base','linear','pure')):
        p.error('--host-embeddings needs at least one current Perigee configuration')
    if not 0<=args.llama_cutoff<=1:
        p.error('DFlash cutoff must be in the range 0 to 1')
    if (args.rounds < 1 or args.repeat < 1 or len(set(args.configs)) != len(args.configs)
            or len(set(args.cases)) != len(args.cases)):
        p.error('Use positive repeat counts and distinct configurations and cases')
    if any(c in carnelian.CONFIGS for c in args.configs) and not args.carnelian:
        p.error('Supply the Carnelian control using --carnelian')
    if any(c.startswith('before') for c in args.configs) and not args.before:
        p.error('Supply the pre-change adapter via --before')
    run(args)


if __name__=='__main__':
    main()
