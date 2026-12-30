"""Real text from this PC's Python installation. No private files enter a prompt."""
import hashlib
import json
from pathlib import Path
from pydoc_data.topics import topics
import sysconfig

from runtime import post

FILE = Path(__file__).parent / 'fixtures' / 'session_list.py'
ORIGINAL = FILE.read_text(encoding='utf-8')
EXPECTED = ORIGINAL.replace('    shown = []', '    if limit <= 0:\n        return []\n    shown = []')
EDIT = (
    'Edit session_list.py. Insert exactly two lines immediately before the line "    shown = []". '
    'Insert "    if limit <= 0:" and then "        return []". Preserve the rest of the file, '
    'including spacing and the docstring. Return the complete updated file as plain text, '
    'without Markdown or explanation.\n\n' + ORIGINAL
)
FOLLOW = 'If limit is zero, what does recent_sessions return? Answer with only the Python literal.'
CODE = (
    'Use the standard library source below as reference.\n\n{source}\n\n'
    'Write a Python function bullet(text, width) that wraps a single paragraph with textwrap, '
    'using "- " for the first line and two spaces for later lines. Reject widths below 4. '
    'Include an import and two example assertions. Return just the code.'
)
PROSE = (
    'Here is an excerpt from the Python language reference.\n\n{source}\n\n'
    'In about 90 words, explain to a new programmer how assigning two names to the same list '
    'differs from copying the list. Use an everyday analogy and a concrete example. No headings.'
)


def corpus():
    lib = Path(sysconfig.get_path('stdlib'))
    source = '\n\n'.join((lib / name).read_text(encoding='utf-8')
                         for name in ['textwrap.py', 'difflib.py', 'pathlib.py'])
    docs = '\n\n'.join(dict.fromkeys(topics[key] for key in sorted(topics)))
    return source, docs


def fingerprint(ids):
    return hashlib.sha256(json.dumps(ids, separators=(',', ':')).encode()).hexdigest()


def user(text):
    return {'role': 'user', 'content': text}


def start_tokens(ids):
    # /apply-template can omit the BOS that string completions add on tokenization.
    # A raw token array skips that step. Count the one BOS inside the input budget.
    if not ids or ids.count(200000) != int(ids[0] == 200000):
        raise ValueError('Unexpected Muse BOS placement')
    return ids if ids[0] == 200000 else [200000] + ids


SHORT = {
    'code': 'Write a Python function named initials(name) that returns the first letter of each '
            'whitespace-separated word in uppercase, joined without spaces. Return only the function.',
    'prose': 'In two short sentences, describe the sound and smell of the first rain after a long dry summer.'
}


def make_prompts(base, *, slot=False, short=False):
    def render(messages):
        text = post(base, '/apply-template', {
            'messages': messages, 'reasoning_effort': 'medium',
            'chat_template_kwargs': {'reasoning_effort': 'medium', 'current_date': '2026-12-28'},
            'add_generation_prompt': True
        })['prompt']
        # Meta's template maps medium to strength 32. An omitted setting defaults to xhigh.
        if 'Reasoning strength: 32.' not in text or not text.endswith('<|start|>assistant'):
            raise ValueError('Unexpected Muse template or reasoning effort')
        return text

    def encode(text, special):
        return post(base, '/tokenize', {'content': text, 'add_special': False,
                                       'parse_special': special})['tokens']

    def fill(task, material, count):
        before, after = render([user(task)]).split('{source}')
        head, tail = start_tokens(encode(before, True)), encode(after, True)
        needed = count - len(head) - len(tail)
        body = encode(material, False)
        if needed <= 0 or len(body) < needed:
            raise ValueError('Reference text cannot fill the requested token count')
        return head + body[:needed] + tail

    if short:
        if slot:
            raise ValueError('Short requests cannot be used for slot tests')
        return {task: start_tokens(encode(render([user(prompt)]), True)) for task, prompt in SHORT.items()}

    source, docs = corpus()
    previous = [user(EDIT), {'role': 'assistant', 'content': EXPECTED}]
    prompts = {
        'code': fill(CODE, source, 8192),
        'prose': fill(PROSE, docs, 30720),
        'edit': start_tokens(encode(render([user(EDIT)]), True)),
        'follow': start_tokens(encode(render(previous + [user(FOLLOW)]), True)),
    }
    if slot:
        # Keep the edit and follow-up turns self-contained and give them a
        # realistic 8K shared prefix. No generated text is fed to a new run.
        context = 'Use this source as background.\n{source}\n\n' + EDIT
        prefix = fill(context, source, 8192)
        raw = render([user(context), {'role': 'assistant', 'content': EXPECTED}, user(FOLLOW)])
        original = render([user(context)])
        if not raw.startswith(original):
            raise ValueError('Slot test is missing the shared prefix')
        prompts['edit'] = prefix
        prompts['follow'] = prefix + encode(raw[len(original):], True)
    if not all(ids[0] == 200000 and ids.count(200000) == 1 for ids in prompts.values()):
        raise ValueError('Missing or repeated Muse BOS token')
    if prompts['follow'][:len(prompts['edit'])] != prompts['edit']:
        raise ValueError('Follow-up does not extend the edit prompt')
    return prompts
