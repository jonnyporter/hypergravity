"""Differential tokenization against the installed llama.cpp Muse server.

The corpus is generated locally. Save only fingerprints, counts and
durations so a mismatch can be reproduced without dumping the corpus.
"""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import random
import subprocess

import perigee_duel as duel
from perigee_duel import prompts, runtime, fetch


def corpus():
    primary = [prompts.SHORT['code'],prompts.EDIT,prompts.SHORT['prose'],'Hello world!\n1.234 1234  33\t\t\n\n  abc_DEF CaMel1Test APIRequest\nHello!   \n !!@##\n\n    return []','I\'ll she\'s we\'D I\'Ve that\'ll isn\'t we\'Re LIST_CONST __init__ _abc __1x  1:4()[]\n\n     hello ', 'élève—你好 👨‍💻 한국어 。עברית！Привет世界\n', 'a'*128, 'a___BBB_XxxFoo? \t\t   \n \n+1e-45 \r\n \n',prompts.corpus()[0][:45000]]
    for text in primary:
        yield text, False
        yield text, True

    rng = random.Random(5882)
    tests=['<|', '<|bad|> aaa <|eot|>',"<|im_end|><|eot|>","<|eot|>",'שלום עליכם','français Ça reste étroit','هيّا أنا بخير','नमस्ते आप कैसे हैं?','簡單な漢字のテスト 한국어', '🧑🏼‍🔧✌🏽😸\n👨‍👨‍👦', 'Í Ñ Жужа ψǉ ͡a', 'foo⁴x⁴ᵒᵉⅣα', 'Naïve₆ΑΖαβÉÉñøАбЁС','ÚT\u0300Foobar⸮', 'we\'d THEY\'LL We\'Re WE\'RE we\'RE WE\'Ll',' <|  |>', ' '*65536,'X'*8192, '[]\n/\n//*\r\n and', 'élève 字HELLOBar何語!']
    for a in [' \n\t/\r \r\n  +-_()[]1abcCD@!!!\\ \n **&|?=,.\'  ', 'aA12345êᴱⁿ¿界わスشسلامقٌَْٵаАب ¡!📦👨‍👦क्यामचानхоХУÜß っｘ', 'ijIHu12\u00a0\u2029\n\r \t \v\f \u2007\u2060àö⅐⅒']:
        tests.extend(''.join(rng.choices(a,k=rng.randrange(1,420))) for _ in range(120))
    for text in prompts.corpus()[:2]:
        tests.extend([text[n:n+4000] for n in range(0,min(len(text),160000),4000)])
    for text in tests:
        yield text, False


def reference(base, text, chat):
    if chat:
        text = runtime.post(base,'/apply-template',dict(messages=[prompts.user(text)],
            reasoning_effort='medium', add_generation_prompt=True, chat_template_kwargs=dict(
            reasoning_effort='medium',current_date=duel.DATE)))['prompt']
    ids = runtime.post(base,'/tokenize',
        dict(content=text,add_special=False,parse_special=chat))['tokens']
    return prompts.start_tokens(ids) if chat else ids


@contextlib.contextmanager
def tokenizer(exe, log):
    with log.open('wb') as events:
        proc = subprocess.Popen([exe, fetch.ROOT/fetch.MODEL,'tokenizer'],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=events,
            text=True,encoding='utf-8',env=runtime.environment('rocm-10.0'),
            creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            json.loads(proc.stdout.readline())
            def call(text, chat, special=None):
                proc.stdin.write(json.dumps(dict(cmd='encode',text=text,chat=chat,
                                                 special=chat if special is None else special),
                                             ensure_ascii=False)+'\n')
                proc.stdin.flush()
                return json.loads(proc.stdout.readline())
            yield call
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            if proc.returncode:
                raise RuntimeError(f'Tokenizer test exited with {proc.returncode}. See {log}')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--current', type=Path, default=duel.ENGINE/'bin/perigee_trial.exe')
    p.add_argument('--before', type=Path)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    tests = list(corpus())
    with runtime.tokenizer(args.output/'server.log') as (base, _):
        refs = [reference(base,*t) for t in tests]
    for label,exe in [('before',args.before),('after',args.current)]:
        if exe is None:
            continue
        sha = duel.digest(exe)
        matches = 0
        with tokenizer(exe,args.output/f'{label}.log') as call:
            for i,((text,chat),want) in enumerate(zip(tests,refs,strict=True)):
                r = call(text,chat)
                same = r['ids']==want and r['roundtrip']
                matches += int(same)
                duel.append(args.output/'samples.csv',dict(config=label,example=i,chat=int(chat),
                    text_sha256=hashlib.sha256(text.encode()).hexdigest(),characters=len(text),
                    reference=len(want),output=len(r['ids']),reference_sha256=prompts.fingerprint(want),
                    output_sha256=prompts.fingerprint(r['ids']),roundtrip=int(r['roundtrip']),
                    exact=int(same),encode_ms=r['encode_ms'],exe_sha256=sha))
        print(f'{label} exact {matches} / {len(tests)}')
        if label=='after' and matches!=len(tests):
            raise SystemExit('Tokenizer or template mismatch')


if __name__ == '__main__':
    main()
