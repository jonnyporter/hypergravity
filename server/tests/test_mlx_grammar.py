"""Exercise the masks against the stream reader, including noncanonical token cuts."""

from __future__ import annotations

import json
import os
from pathlib import Path
import random
import re
from collections.abc import Sequence
from typing import Any

import pytest

np = pytest.importorskip("numpy")

from hypergravity_server.localmodels.mlx_worker.grammar import Grammar, Vocabulary  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.speech import Speech, style_of  # noqa: E402
from hypergravity_server.tools import TOOL_DEFINITIONS  # noqa: E402


class Words:
    def __init__(self, *pieces: str) -> None:
        self.parts = [bytes([i]) for i in range(256)] + [s.encode() for s in pieces]
        self.size = len(self.parts)
        self.ids = {piece: i for i, piece in enumerate(self.parts)}
        self.split = re.compile(b"|".join([*map(re.escape, sorted(self.parts[256:], key=len, reverse=True)), b"."]), re.S)

    def bytes_of(self, token: int) -> bytes:
        return self.parts[token]

    def encode(self, text: str) -> list[int]:
        return [self.ids[part] for part in self.split.findall(text.encode())]


WORDS = Words('">abc', "abc</", "function", "function=", "parameter=", "></", '": ', "}}",
              "<tool_call>bogus", "<tool_call>", "true", '"]}', "<|tool_call>", '<|"|>', "invoke")
TOOLS = [{"type": "function", "function": {"name": "do", "parameters": {
    "type": "object", "required": ["x"], "additionalProperties": False,
    "properties": {"x": {"type": "string"}, "n": {"type": "integer"}, "b": {"type": "boolean"},
                   "v": {"type": "number"}, "z": {"type": "null"}, "e": {"enum": ["red", "blue"]},
                   "a": {"type": "array", "items": {"type": "integer"}}},
}}}, {"type": "function", "function": {"name": "done", "parameters": {
    "type": "object", "properties": {}, "additionalProperties": False,
}}}]


def _calls(style: str, tools: list[dict], text: str, opened: str = "") -> list[tuple[str, dict]]:
    speech = Speech(style, tools, opened)
    names, args = [], []
    for event in speech.feed(text) + speech.end():
        if event[0] == "call":
            names.append(event[2])
            args.append("")
        elif event[0] == "arguments":
            args[event[1]] += event[2]
    return [(name, json.loads(s)) for name, s in zip(names, args, strict=True)]


def _check(style: str, text: str, *, tools: list[dict] = TOOLS, opened: str = "",
           words: Vocabulary = WORDS, tokens: Sequence[int] | None = None) -> None:
    grammar = Grammar(style, tools, words, opened)
    data = text.encode()
    offset = 0
    sequence = words.encode(text) if tokens is None else tokens
    for i, token in enumerate(sequence):
        mask = grammar.allowed()
        assert mask is None or mask[token], (style, data[:offset], words.bytes_of(token))
        fixed = grammar.certain()
        if fixed:
            assert data.startswith(b"".join(map(words.bytes_of, fixed)), offset)
            if tokens is None:
                assert sequence[i:i + len(fixed)] == fixed, (style, data[:offset], fixed)
        grammar.took([token])
        offset += len(words.bytes_of(token))
    assert offset == len(data)
    free = Grammar(style, tools, words)
    free.took(words.encode("text"))
    assert np.array_equal(grammar.allowed(), free.allowed())
    assert not grammar.certain()


def _reject(style: str, text: str, tools: list[dict] = TOOLS, opened: str = "") -> None:
    grammar = Grammar(style, tools, WORDS, opened)
    for token in WORDS.encode(text):
        mask = grammar.allowed()
        if mask is not None and not mask[token]:
            return
        grammar.took([token])
    pytest.fail(f"Allowed {repr(text)}")


@pytest.mark.parametrize(("style", "text", "args"), [
    ("muse", """<atem:function_calls>
<atem:invoke name = 'do'><atem:parameter name="x">abc</atem:parameter>
<atem:parameter name=n> -2 </atem:parameter></atem:invoke></atem:function_calls>""", {"x": "abc", "n": -2}),
    ("qwen", "<tool_call>\n<function= do ><parameter= b >True</parameter><parameter=x>\n"
     "abc</parameter>\n</test>🍎\n</parameter></function></tool_call>", {"x": "abc</parameter>\n</test>🍎", "b": True}),
    ("glm", "<tool_call> do <arg_key>a</arg_key> <arg_value> [ 1,2 ]</arg_value>\n"
     '<arg_key>x</arg_key><arg_value> < "</arg_value>x</arg_value></tool_call>', {"a": [1, 2], "x": ' < "</arg_value>x'}),
    ("gemma", '<|tool_call>call:do{ e:<|"|>red<|"|>, <|"|>x<|"|> :<|"|>abc<|"|> xx<|"|>}<tool_call|>',
     {"e": "red", "x": 'abc<|"|> xx'}),
])
def test_split_values(style: str, text: str, args: dict) -> None:
    answer = f"before {text} between {text} after"
    assert _calls(style, TOOLS, answer) == [("do", args)] * 2
    _check(style, answer)
    _check(style, answer, tokens=list(answer.encode()))


@pytest.mark.parametrize(("style", "text"), [
    ("muse", '<atem:function_calls><atem:invoke name="do"><atem:parameter name="y">'),
    ("qwen", "<tool_call><function=do></function>"),
    ("qwen", "<tool_call><function=do><parameter=n>1."),
    ("qwen", "<tool_call><function=do><parameter=e>green</parameter>"),
    ("glm", "<tool_call>bogus"),
    ("glm", "<tool_call>do<arg_key>n</arg_key><arg_value>-02</arg_value>"),
    ("gemma", "<|tool_call>call:do{a:[1,2]}"),
    ("gemma", "<|tool_call>call:done{x:"),
])
def test_rejections(style: str, text: str) -> None:
    _reject(style, text)


def test_nested_plan() -> None:
    start = "<tool_call><function=update_plan><parameter=steps>"
    end = "</parameter></function></tool_call>"
    _check("qwen", start + '[{"title":"x","status":"done"}]' + end, tools=TOOL_DEFINITIONS)
    for bad in ('[{"status":"done"}]', '[{"title":3', '[{"title":"a","status":"missing"}]', '[1]'):
        _reject("qwen", start + bad + end, TOOL_DEFINITIONS)


def test_speculation() -> None:
    g = Grammar("qwen", TOOLS, WORDS)
    g.took(WORDS.encode("<tool_call><"))
    fixed = g.certain()
    assert fixed == WORDS.encode("function=")
    assert g.certain(1) == fixed[:1]
    first = g.allowed()
    assert first is not None and first.dtype == np.bool_ and first.shape == (WORDS.size,)
    guesses = fixed + WORDS.encode("do> ")
    rows = g.after(guesses)
    assert len(rows) == len(guesses)
    assert np.array_equal(g.allowed(), first)
    assert g.certain() == fixed
    assert not g.after([ord("x")])[0].any()
    for token, row in zip(guesses, rows, strict=True):
        g.took([token])
        assert np.array_equal(g.allowed(), row)


def test_thought_and_plain() -> None:
    _check("plain", "<tool_call>wrong")
    _check("qwen", "inside <tool_call>wrong</think>", opened="<think>\n")
    _reject("qwen", "inside\n<tool_call>wrong", opened="<think>\n")
    _check("muse", " to=self<|message|><atem:function_calls>no<|eom|>", opened="<|start|>assistant")
    _reject("qwen", "<tool_call>bogus")


@pytest.mark.parametrize(("style", "opened", "text"), [
    ("json", "", r'<tool_call>{"arguments" : {"\u0078":"a","n":-3}, "name":"do"}</tool_call>'),
    ("json", "", '<tool_call>{"name":"do","arguments":"{\\"x\\":\\"a\\",\\"n\\":-3}"}</tool_call>'),
    ("inkling", "<|message_model|>", 'do<|content_invoke_tool_json|>{"name":"do","args":{"n":-3,"x":"a"}}<|end_message|>'),
    ("inkling", "<|message_model|>do<|content_invoke_tool_json|>", '{"args":{"x":"a","n":-3},"name":"do"}<|end_message|>'),
    ("harmony", "<|start|>assistant", '<|channel|>commentary to=functions.do <|constrain|>json<|message|>{"x":"a","n":-3}<|call|>'),
    ("harmony", "", '<|start|>assistant to=do<|channel|>commentary<|message|>{"n":-3,"x":"a"}<|call|>'),
])
def test_envelopes(style: str, opened: str, text: str) -> None:
    assert _calls(style, TOOLS, text, opened) == [("do", {"x": "a", "n": -3})]
    _check(style, text, opened=opened)


@pytest.mark.parametrize("body", [
    '{"name":"unknown"}', '{"name":"do"}', '{"name":"do","arguments":{}}',
    '{"arguments":{"x":"a"},"name":"done"}', '{"name":"do","arguments":{"x":6}}',
    '{"name":"do","arguments":{"x":"a","extra":true}}',
    '{"name":"do","arguments":"{\\"x\\":4}"}', '{"name":"do","arguments":{"x":"\\q"}}',
    '{"name":"do","arguments":{"x":"a","n":1.2}}',
    '{"name":"do","arguments":{"x":"a","b":0}}',
    '{"name":"do","arguments":{"x":"a","a":[1,]}}',
])
def test_bad_envelopes(body: str) -> None:
    _reject("json", f"<tool_call>{body}</tool_call>")


def test_frames() -> None:
    _reject("harmony", " to=functions.bad", opened="<|start|>assistant")
    _reject("harmony", " to=functions.do<|message|><|call|>", opened="<|start|>assistant")
    _reject("inkling", '<|message_model|>do<|content_invoke_tool_json|>{"name":"do"}')
    _check("inkling", "<|message_model|><|content_text|>example <|content_invoke_tool_json|>no<|end_message|>")
    _check("harmony", "<|channel|>analysis<|message|> to=functions.invalid<|end|>"
           "<|start|>assistant to=functions.done<|message|><|call|>")


_MODELS = Path(os.environ.get("HYPERGRAVITY_TEST_TOKENIZERS", Path(__file__).resolve().parents[3] / "tokenizers"))
_FAMILIES = {"muse": "muse_glimmer", "qwen": "qwen3_5", "gemma": "gemma4", "glm": "flint", "inkling": "inkling2"}
_EXAMPLES = {
    "list_dir": {"path": "src"},
    "find_files": {"pattern": "*.py", "path": "src"},
    "read_file": {"path": "src/main.py", "start_line": 10, "end_line": 35},
    "search_files": {"query": "hello", "glob": "*.py"},
    "git_status": {},
    "git_diff": {"path": "src/main.py"},
    "update_plan": {"steps": [{"title": "Read code", "status": "done"}, {"title": "Test", "status": "pending"}]},
    "update_focus": {"focus": "Reading code"},
    "ask_user": {"question": "Continue?", "options": ["Yes", "No"], "allow_custom": True},
    "ask_for_key": {"name": "EXAMPLE_TOKEN", "why": "Read the test calendar"},
    "edit_file": {"path": "src/main.py", "old_text": "n = 1", "new_text": "n = 2"},
    "write_file": {"path": "src/main.py", "content": 'print("Über 🍎")\n'},
    "run_command": {"command": "ls -la", "timeout_seconds": 10},
    "web_search": {"query": "paper sizes"},
    "web_fetch": {"url": "https://example.org/"},
    "describe_tool": {"query": "list events"},
    "call_tool": {"server": "calendar", "tool": "events", "arguments": {"day": "Monday"}},
    "use_skill": {"name": "notes"},
    "browser_look": {},
    "browser_console": {},
    "browser_network": {},
    "browser_click": {"target": "Search"},
    "browser_type": {"target": "Search", "text": "sizes", "submit": True},
    "browser_screenshot": {},
    "simulator_look": {},
    "simulator_tap": {"x": 40, "y": 80},
    "simulator_type": {"text": "sizes"},
    "simulator_screenshot": {},
    "read_document": {"path": "notes.docx"},
    "write_document": {"path": "notes.docx", "kind": "docx", "spec": {"title": "Notes"}},
    "suggest_rule": {"sentence": "Run unit tests after edits."},
}


class ModelWords:
    """Decode byte-level BPE and Gemma byte fallback without losing partial UTF-8."""

    def __init__(self, folder: Path) -> None:
        tokenizers = pytest.importorskip("tokenizers")
        self.tokenizer = tokenizers.Tokenizer.from_file(str(folder / "tokenizer.json"))
        vocab = self.tokenizer.get_vocab()
        self.size = max(vocab.values()) + 1
        self.parts = [b""] * self.size
        added = self.tokenizer.get_added_tokens_decoder()
        hidden = [*range(33), *range(127, 161), 173]
        decode = {256 + i: c for i, c in enumerate(hidden)}
        gemma = folder.name == "gemma4"
        for s, i in vocab.items():
            if i in added:
                self.parts[i] = s.encode()
            elif gemma:
                self.parts[i] = (bytes.fromhex(s[3:5]) if re.fullmatch("<0x[0-9A-Fa-f]{2}>", s)
                                 else s.replace("▁", " ").encode())
            else:
                self.parts[i] = s.translate(decode).encode("latin1")

    def bytes_of(self, token: int) -> bytes:
        return self.parts[token]

    def encode(self, text: str) -> list[int]:
        return self.tokenizer.encode(text, add_special_tokens=False).ids


def _template(folder: Path, style: str) -> Any:
    jinja = pytest.importorskip("jinja2")
    source = (folder / "chat_template.jinja").read_text()
    assert style_of(source) == style
    env = jinja.Environment(trim_blocks=True, lstrip_blocks=True, extensions=["jinja2.ext.loopcontrols"])
    env.filters["tojson"] = lambda x, **kw: json.dumps(x, **({"ensure_ascii": False} | kw))
    source = re.sub(r"{%-?\s*(?:end)?generation\s*-?%}", "", source)
    return env.from_string(source)


def _render(template: Any, style: str, name: str, args: dict) -> str:
    tc = {"type": "function", "function": {"name": name, "arguments": args}}
    answer = template.render(messages=[{"role": "user", "content": "go"},
                                       {"role": "assistant", "content": "", "tool_calls": [tc]}])
    start = {"muse": "<|start|>assistant", "gemma": "<|tool_call>", "inkling": "<|message_model|>"}
    return answer[answer.index(start.get(style, "<tool_call>")):]


def test_schema_examples_cover_current_tools() -> None:
    assert set(_EXAMPLES) == {t["function"]["name"] for t in TOOL_DEFINITIONS}


@pytest.mark.parametrize("style", _FAMILIES)
def test_templates(style: str) -> None:
    folder = _MODELS / _FAMILIES[style]
    if not (folder / "tokenizer.json").exists():
        pytest.skip("No local tokenizer")
    words = ModelWords(folder)
    template = _template(folder, style)
    for name, args in _EXAMPLES.items():
        answer = _render(template, style, name, args)
        assert _calls(style, TOOL_DEFINITIONS, answer) == [(name, args)]
        assert b"".join(map(words.bytes_of, words.encode(answer))) == answer.encode()
        _check(style, answer, tools=TOOL_DEFINITIONS, words=words)


_STYLES = (*_FAMILIES, "json", "harmony", "minimax", "deepseek", "kimi", "mistral")
_DS = "｜DSML｜"
_CHUNKS = Words(
    "<tool_call>", "</tool_call>", "<arg_key>", "</arg_key>", "<arg_value>", "</arg_value>",
    "<function=", "</function>", "<parameter=", "</parameter>", "call:", "<|tool_call>", "<tool_call|>",
    '<|"|>', '">a', "a</", 'name="', ' name=', "invoke", "tool_calls", "function_calls", "parameter",
    "atem:", "minimax:", _DS, "<|message_model|>", "<|content_invoke_tool_json|>", "<|end_message|>",
    "assistant", " to=functions.", "<|start|>", "<|channel|>commentary", "<|message|>", "<|call|>",
    "<|tool_calls_section_begin|>", "<|tool_call_begin|>", "<|tool_call_argument_begin|>",
    "<|tool_call_end|>", "<|tool_calls_section_end|>", "[TOOL_CALLS]", "[ARGS]", "functions.",
    "do", "done", "true", "false", "null", '"name"', '"arguments"', '"args"', "blue", "red", "  ",
    "string=", '"true"', '"false"', "</", ">\n", "🍎", '"}', '}}', '":', "abc", "</think>",
    *[f"<{slash}{prefix}{word}>" for slash in ("", "/") for prefix in ("atem:", _DS, "")
      for word in ("invoke", "function_calls", "tool_calls", "parameter")],
    *[f"<{prefix}{word} name=" for prefix in ("atem:", _DS, "") for word in ("parameter", "invoke")],
)


def _write(style: str, name: str, args: dict, ws: str) -> str:
    def value(v: Any) -> str:
        if isinstance(v, str):
            return f'<|"|>{v}<|"|>' if style == "gemma" else v
        return json.dumps(v, ensure_ascii=False)

    if style == "gemma":
        body = ("," + ws).join(k + ws + ":" + ws + value(v) for k, v in args.items())
        return f"<|tool_call>{ws}call:{name}{{{ws}{body}{ws}}}<tool_call|>"
    if style == "qwen":
        body = ws.join(f"<parameter={ws}{k}>\n{value(v)}\n</parameter>" for k, v in args.items())
        return f"<tool_call>{ws}<function={name}{ws}>{ws}{body}{ws}</function>{ws}</tool_call>"
    if style == "glm":
        body = ws.join(f"<arg_key>{k}{ws}</arg_key>{ws}<arg_value>{value(v)}</arg_value>" for k, v in args.items())
        return f"<tool_call>{ws}{name}{ws}{body}</tool_call>"
    if style in ("muse", "minimax", "deepseek"):
        prefix, block = {"muse": ("atem:", "atem:function_calls"), "minimax": ("", "minimax:tool_call"),
                         "deepseek": (_DS, _DS + "tool_calls")}[style]
        def attr(v: Any) -> str:
            return f' string="{str(isinstance(v, str)).lower()}"' if style == "deepseek" else ""
        body = ws.join(f'<{prefix}parameter name={ws}"{k}"{attr(v)}>{value(v)}</{prefix}parameter>'
                       for k, v in args.items())
        return (f'<{block}>{ws}<{prefix}invoke name="{name}">{ws}{body}{ws}'
                f'</{prefix}invoke>{ws}</{block}>')
    data = json.dumps(args, ensure_ascii=False, separators=("," + ws, ":" + ws))
    if style == "harmony":
        return f"<|start|>assistant<|channel|>commentary to=functions.{name} <|constrain|>json<|message|>{ws}{data}<|call|>"
    if style == "mistral":
        return f"[TOOL_CALLS]{ws}{name}[ARGS]{ws}{data}"
    if style == "kimi":
        return (f"<|tool_calls_section_begin|><|tool_call_begin|>functions.{name}:0"
                f"<|tool_call_argument_begin|>{ws}{data}<|tool_call_end|><|tool_calls_section_end|>")
    key = "arguments" if style == "json" else "args"
    parts = [f'"name":{ws}"{name}"', f'"{key}":{ws}{data}']
    if "\n" in ws:
        parts.reverse()
    data = "{" + ws + ("," + ws).join(parts) + "}"
    if style == "json":
        return f"<tool_call>{ws}{data}{ws}</tool_call>"
    return f"<|message_model|>{name}<|content_invoke_tool_json|>{ws}{data}<|end_message|>"


def _sample(rng: random.Random) -> tuple[str, dict]:
    if rng.randrange(6) == 0:
        return "done", {}
    x = rng.choice(["", "a", "abc", '🍎"\\\n', " \t</think>", "</", "<tool_call>", "<", "false"])
    items = [("x", x), ("n", rng.randint(-200, 200)), ("b", rng.choice([True, False])),
             ("v", rng.uniform(-1, 1)), ("z", None), ("e", rng.choice(["red", "blue"])),
             ("a", [rng.randint(-9, 9) for _ in range(rng.randrange(4))])]
    items = [items[0], *rng.sample(items[1:], rng.randrange(4))]
    rng.shuffle(items)
    return "do", dict(items)


@pytest.mark.parametrize("style", _STYLES)
def test_random_calls(style: str) -> None:
    rng = random.Random(912)
    for _ in range(20):
        calls = [_sample(rng) for _ in range(100)]
        text = "".join(_write(style, name, args, rng.choice(["", " ", "\n", "\t", "  "]))
                       for name, args in calls)
        assert _calls(style, TOOLS, text) == calls
        _check(style, text, words=_CHUNKS)
        cuts = []
        for token in _CHUNKS.encode(text):
            if token > 255 and rng.randrange(7) == 0:
                cuts.extend(_CHUNKS.parts[token])
            else:
                cuts.append(token)
        _check(style, text, words=_CHUNKS, tokens=cuts)


def test_other_spellings() -> None:
    _check("kimi", "<|tool_calls_section_begin|>functions.done:3<|tool_call_argument_begin|>"
           "<|tool_call_end|><|tool_calls_section_end|>")
    _check("mistral", '[THINK]x[/THINK][TOOL_CALLS] [{"name":"done"},{"name":"do","arguments":{"x":"hi"}}]')


_WALK_TOOLS = [{"type": "function", "function": {"name": "pick", "parameters": {
    "type": "object", "additionalProperties": False, "required": ["x", "b"],
    "properties": {"x": {"enum": ["red", "blue"]}, "b": {"type": "boolean"},
                   "a": {"type": "array", "items": {"type": "integer"}}},
}}}]


@pytest.mark.parametrize(("style", "prefix"), [
    ("muse", "<atem:function_calls>"),
    ("qwen", "<tool_call>"),
    ("gemma", "<|tool_call>"),
    ("glm", "<tool_call>"),
    ("json", '<tool_call>{"name":"pick","arguments":{'),
    ("harmony", "<|start|>assistant to=functions.pick<|message|>"),
    ("inkling", '<|message_model|>pick<|content_invoke_tool_json|>{"name":"pick","args":{'),
    ("kimi", "<|tool_calls_section_begin|>"),
    ("mistral", "[TOOL_CALLS]pick[ARGS]"),
    ("minimax", "<minimax:tool_call>"),
    ("deepseek", f"<{_DS}tool_calls>"),
])
def test_walk(style: str, prefix: str) -> None:
    rng = random.Random(174)
    for _ in range(32):
        g = Grammar(style, _WALK_TOOLS, _CHUNKS)
        g.took(_CHUNKS.encode(prefix))
        data = bytearray(prefix.encode())
        for _ in range(10000):
            mask = g.allowed()
            if mask is None:
                break
            choices = np.flatnonzero(mask)
            assert len(choices), data
            token = int(rng.choice(choices))
            data.extend(_CHUNKS.parts[token])
            g.took((token,))
        else:
            pytest.fail("Walk did not terminate")
        calls = _calls(style, _WALK_TOOLS, data.decode())
        assert calls, data
        for name, args in calls:
            assert name == "pick" and args.keys() <= {"x", "b", "a"}, data
            assert args["x"] in ("red", "blue") and isinstance(args["b"], bool), data
            assert isinstance(args.get("a", []), list)
            assert all(type(n) is int for n in args.get("a", []))


def test_xml_followers() -> None:
    start = "<tool_call><function=update_plan><parameter=steps>"
    end = "</parameter></function></tool_call>"
    bad = start + '[{"title":"a</parameter><parameter=path>b","status":"done"}]' + end
    assert isinstance(_calls("qwen", TOOL_DEFINITIONS, bad)[0][1]["steps"], str)
    _reject("qwen", bad, TOOL_DEFINITIONS)
    good = bad.replace("<parameter=path>", "<other>")
    _check("qwen", good, tools=TOOL_DEFINITIONS)
    for ws in ("\v", "\f", "\u00a0", "\u2003"):
        prefix = f"<tool_call>{ws}<function=edit_file><parameter=path>x</parameter>{ws}"
        invalid = prefix + "</function></tool_call>"
        assert _calls("qwen", TOOL_DEFINITIONS, invalid) == [("edit_file", {"path": "x"})]
        _reject("qwen", invalid, TOOL_DEFINITIONS)
        valid = prefix + "<parameter=old_text>a</parameter><parameter=new_text>b" + end
        _check("qwen", valid, tools=TOOL_DEFINITIONS)


def test_file() -> None:
    body = 'a </parameter> \t </not-a-tag> </ </think> <|"|> <|end_message|> 🍎 "\\ \n' * 600
    for style in ("qwen", "muse", "glm", "gemma", "harmony", "json", "inkling"):
        text = _write(style, "do", {"x": body}, "")
        assert _calls(style, TOOLS, text) == [("do", {"x": body})]
        _check(style, text, words=_CHUNKS)

