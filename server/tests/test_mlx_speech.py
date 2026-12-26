"""What a model writes, told apart: every family, cut into pieces at every place."""

from __future__ import annotations

import json
import random
import time
from typing import Any

import pytest

from hypergravity_server.localmodels.mlx_worker.speech import Event, Speech, style_of

DSML = "\uff5cDSML\uff5c"
SAMPLE_FILE = 'line 1 "quoted"\n\tpath\\to\\file\nÜber'
SAMPLE_JSON = json.dumps(SAMPLE_FILE, ensure_ascii=False)

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write text to a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "mode": {"enum": ["create", "overwrite"]},
                    "note": {"type": ["string", "null"]},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run",
            "description": "Run with typed arguments.",
            "parameters": {
                "type": "object",
                "properties": {
                    "count": {"type": "integer"},
                    "ratio": {"type": "number"},
                    "flag": {"type": "boolean"},
                    "items": {"type": "array", "items": {"type": "integer"}},
                    "meta": {"type": "object"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {"name": "ping", "description": "No-arg tool.", "parameters": {"type": "object", "properties": {}}},
    },
]


def _run_chunks(
    style: str, tools: list[dict[str, Any]] | None, opened: str, chunks: list[str], cut: bool = False
) -> list[Event]:
    sp = Speech(style, tools, opened)
    events: list[Event] = []
    for chunk in chunks:
        events.extend(sp.feed(chunk))
    events.extend(sp.end(cut=cut))
    return events


def _join_events(events: list[Event], cut: bool = False) -> list[tuple[Any, ...]]:
    """Join neighbouring thought/text pieces and collapse each tool call."""
    out: list[tuple[Any, ...]] = []
    call_pos: dict[int, int] = {}
    call_name: dict[int, str] = {}
    call_args: dict[int, list[str]] = {}
    for ev in events:
        kind = ev[0]
        if kind in ("thought", "text"):
            assert ev[1], f"empty {kind} event emitted"
            if out and out[-1][0] == kind:
                out[-1] = (kind, out[-1][1] + ev[1])
            else:
                out.append((kind, ev[1]))
        elif kind == "call":
            _, idx, name = ev
            assert idx not in call_pos, f"duplicate call index {idx}"
            assert name == name.strip() and name, f"bad tool name {name!r}"
            call_pos[idx] = len(out)
            call_name[idx] = name
            call_args[idx] = []
            out.append(("call", name, ""))
        elif kind == "arguments":
            _, idx, piece = ev
            assert idx in call_pos, f"arguments before call for index {idx}"
            assert piece, "empty arguments piece emitted"
            call_args[idx].append(piece)
        else:
            raise AssertionError(f"unknown event {ev!r}")
    for idx, pos in call_pos.items():
        raw_json = "".join(call_args[idx])
        if cut:
            try:
                parsed = json.loads(raw_json)
            except ValueError:
                out[pos] = ("call_open", call_name[idx], raw_json)
            else:
                assert isinstance(parsed, dict)
                out[pos] = ("call", call_name[idx], parsed)
        else:
            parsed = json.loads(raw_json)
            assert isinstance(parsed, dict), f"arguments not a JSON object: {raw_json!r}"
            out[pos] = ("call", call_name[idx], parsed)
    return out


def _random_splits(text: str, seed: int) -> list[str]:
    rng = random.Random(seed)
    chunks: list[str] = []
    i = 0
    while i < len(text):
        step = rng.randint(1, max(1, min(12, len(text) - i)))
        chunks.append(text[i : i + step])
        i += step
    return chunks


# (id, style, tools, opened, raw, cut, expected)
CASES: list[tuple[str, str, list[dict[str, Any]] | None, str, str, bool, list[tuple[Any, ...]]]] = [
    # qwen
    (
        "qwen_think_text",
        "qwen",
        TOOLS,
        "<|im_start|>assistant\n<think>\n",
        "Let me plan.\n</think>\n\nHello world!\n<|im_end|>",
        False,
        [("thought", "Let me plan."), ("text", "Hello world!")],
    ),
    (
        "qwen_file_call",
        "qwen",
        TOOLS,
        "<|im_start|>assistant\n<think>\n",
        f"Writing file.\n</think>\n\n<tool_call>\n<function=write_file>\n"
        f"<parameter=path>\na.txt\n</parameter>\n"
        f"<parameter=content>\n{SAMPLE_FILE}\n</parameter>\n"
        f"<parameter=mode>\ncreate\n</parameter>\n"
        f"<parameter=note>\nnull\n</parameter>\n"
        f"</function>\n</tool_call>",
        False,
        [
            ("thought", "Writing file."),
            ("call", "write_file", {"path": "a.txt", "content": SAMPLE_FILE, "mode": "create", "note": "null"}),
        ],
    ),
    (
        "qwen_two_calls",
        "qwen",
        TOOLS,
        "",
        "<tool_call>\n<function=ping>\n</function>\n</tool_call>\n"
        "<tool_call>\n<function=write_file>\n<parameter=path>\nx.py\n</parameter>\n</function>\n</tool_call>",
        False,
        [("call", "ping", {}), ("call", "write_file", {"path": "x.py"})],
    ),
    (
        "qwen_no_args",
        "qwen",
        TOOLS,
        "",
        "<tool_call>\n<function=ping>\n</function>\n</tool_call>",
        False,
        [("call", "ping", {})],
    ),
    (
        "qwen_typed_and_unknown",
        "qwen",
        TOOLS,
        "",
        "<tool_call>\n<function=run>\n"
        "<parameter=count>\n42\n</parameter>\n"
        "<parameter=flag>\nTrue\n</parameter>\n"
        "<parameter=items>\n[1, 2, 3]\n</parameter>\n"
        "<parameter=extra_num>\n99\n</parameter>\n"
        "<parameter=extra_str>\nhello\n</parameter>\n"
        "</function>\n</tool_call>",
        False,
        [("call", "run", {"count": 42, "flag": True, "items": [1, 2, 3], "extra_num": 99, "extra_str": "hello"})],
    ),
    (
        "qwen_text_before_call",
        "qwen",
        TOOLS,
        "",
        "Checking now.\n\n<tool_call>\n<function=ping>\n</function>\n</tool_call>\n\nDone.",
        False,
        [("text", "Checking now."), ("call", "ping", {}), ("text", "Done.")],
    ),
    (
        "qwen_marks_in_value",
        "qwen",
        TOOLS,
        "",
        "<tool_call>\n<function=write_file>\n<parameter=content>\n"
        "  indented\n</parameter>\n<tool_call>\n</think>\n<|im_end|>\n\n"
        "\n</parameter>\n</function>\n</tool_call>",
        False,
        [("call", "write_file", {"content": "  indented\n</parameter>\n<tool_call>\n</think>\n<|im_end|>\n\n"})],
    ),
    (
        "qwen_start_mark_in_sentence",
        "qwen",
        TOOLS,
        "",
        "Use <tool_call> to call functions.",
        False,
        [("text", "Use <tool_call> to call functions.")],
    ),
    (
        "qwen_forgot_close_think",
        "qwen",
        TOOLS,
        "<|im_start|>assistant\n<think>\n",
        "Need to ping.\n<tool_call>\n<function=ping>\n</function>\n</tool_call>",
        False,
        [("thought", "Need to ping."), ("call", "ping", {})],
    ),
    (
        "qwen_missing_end",
        "qwen",
        TOOLS,
        "",
        "<tool_call>\n<function=write_file>\n<parameter=content>\nhello",
        False,
        [("call", "write_file", {"content": "hello"})],
    ),
    (
        "qwen_cut",
        "qwen",
        TOOLS,
        "",
        "<tool_call>\n<function=write_file>\n<parameter=content>\nhello",
        True,
        [("call_open", "write_file", '{"content": "hello')],
    ),
    # json
    (
        "json_think_text",
        "json",
        TOOLS,
        "<think>\n",
        "Thinking.\n</think>\n\nAnswer.<|im_end|>",
        False,
        [("thought", "Thinking."), ("text", "Answer.")],
    ),
    (
        "json_file_call",
        "json",
        TOOLS,
        "",
        f'<think>plan</think>\n<tool_call>\n{{"name": "write_file", "arguments": {{"path": "a.txt", "content": {SAMPLE_JSON}}}}}\n</tool_call>',
        False,
        [("thought", "plan"), ("call", "write_file", {"path": "a.txt", "content": SAMPLE_FILE})],
    ),
    (
        "json_two_calls",
        "json",
        TOOLS,
        "",
        '<tool_call>{"name": "ping", "arguments": {}}</tool_call>\n'
        '<tool_call>{"arguments": {"count": 7}, "name": "run"}</tool_call>',
        False,
        [("call", "ping", {}), ("call", "run", {"count": 7})],
    ),
    ("json_no_args", "json", TOOLS, "", '<tool_call>{"name": "ping"}</tool_call>', False, [("call", "ping", {})]),
    (
        "json_string_args",
        "json",
        TOOLS,
        "",
        '<tool_call>{"name": "run", "arguments": "{\\"count\\": 3, \\"flag\\": false, \\"items\\": [1, 2]}"}</tool_call>',
        False,
        [("call", "run", {"count": 3, "flag": False, "items": [1, 2]})],
    ),
    (
        "json_typed",
        "json",
        TOOLS,
        "",
        '<tool_call>{"name": "run", "arguments": {"count": 5, "flag": true, "items": [1, 2]}}</tool_call>',
        False,
        [("call", "run", {"count": 5, "flag": True, "items": [1, 2]})],
    ),
    (
        "json_text_before_call",
        "json",
        TOOLS,
        "",
        'Sure thing.\n<tool_call>{"name": "ping", "arguments": {}}</tool_call>',
        False,
        [("text", "Sure thing."), ("call", "ping", {})],
    ),
    (
        "json_marks_in_value",
        "json",
        TOOLS,
        "",
        '<tool_call>{"name": "write_file", "arguments": {"content": "</tool_call> <tool_call> } </think> <|im_end|>"}}</tool_call>',
        False,
        [("call", "write_file", {"content": "</tool_call> <tool_call> } </think> <|im_end|>"})],
    ),
    (
        "json_start_mark_in_sentence",
        "json",
        TOOLS,
        "",
        'Put <tool_call> before JSON or <tool_call> {"not_a_call": 1} here.',
        False,
        [("text", 'Put <tool_call> before JSON or <tool_call> {"not_a_call": 1} here.')],
    ),
    (
        "json_missing_end",
        "json",
        TOOLS,
        "",
        '<tool_call>{"name": "write_file", "arguments": {"content": "hello',
        False,
        [("call", "write_file", {"content": "hello"})],
    ),
    (
        "json_cut",
        "json",
        TOOLS,
        "",
        '<tool_call>{"name": "write_file", "arguments": {"content": "hello',
        True,
        [("call_open", "write_file", '{"content": "hello')],
    ),
    # gemma
    (
        "gemma_think_text",
        "gemma",
        TOOLS,
        "<|turn>model\n",
        "<|channel>thought\nplan<channel|>Hello!<turn|>",
        False,
        [("thought", "plan"), ("text", "Hello!")],
    ),
    (
        "gemma_file_call",
        "gemma",
        TOOLS,
        "<|turn>model\n",
        f'<|channel>thought\nwrite it<channel|><|tool_call>call:write_file{{path:<|"|>a.txt<|"|>,content:<|"|>{SAMPLE_FILE}<|"|>}}<tool_call|>',
        False,
        [("thought", "write it"), ("call", "write_file", {"path": "a.txt", "content": SAMPLE_FILE})],
    ),
    (
        "gemma_two_calls",
        "gemma",
        TOOLS,
        "",
        "<|tool_call>call:ping{}<tool_call|><|tool_call>call:run{count:2}<tool_call|>",
        False,
        [("call", "ping", {}), ("call", "run", {"count": 2})],
    ),
    ("gemma_no_args", "gemma", TOOLS, "", "<|tool_call>call:ping{}<tool_call|>", False, [("call", "ping", {})]),
    (
        "gemma_typed_nested",
        "gemma",
        TOOLS,
        "",
        '<|tool_call>call:run{count:3,flag:true,items:[1,<|"|>two<|"|>,false],meta:{<|"|>k<|"|>:<|"|>v<|"|>,n:5}}<tool_call|>',
        False,
        [("call", "run", {"count": 3, "flag": True, "items": [1, "two", False], "meta": {"k": "v", "n": 5}})],
    ),
    (
        "gemma_text_before_call",
        "gemma",
        TOOLS,
        "<|turn>model\n<|channel>thought\n<channel|>",
        "Working on it.<|tool_call>call:ping{}<tool_call|>",
        False,
        [("text", "Working on it."), ("call", "ping", {})],
    ),
    (
        "gemma_marks_in_value",
        "gemma",
        TOOLS,
        "",
        '<|tool_call>call:write_file{content:<|"|>use <|"|> and <tool_call|> and <channel|> here<|"|>}<tool_call|>',
        False,
        [("call", "write_file", {"content": 'use <|"|> and <tool_call|> and <channel|> here'})],
    ),
    (
        "gemma_start_mark_in_sentence",
        "gemma",
        TOOLS,
        "",
        "The token <|tool_call> starts calls.",
        False,
        [("text", "The token <|tool_call> starts calls.")],
    ),
    (
        "gemma_missing_end",
        "gemma",
        TOOLS,
        "",
        '<|tool_call>call:write_file{content:<|"|>hello',
        False,
        [("call", "write_file", {"content": "hello"})],
    ),
    (
        "gemma_cut",
        "gemma",
        TOOLS,
        "",
        '<|tool_call>call:write_file{content:<|"|>hello',
        True,
        [("call_open", "write_file", '{"content": "hello')],
    ),
    # muse
    (
        "muse_think_text",
        "muse",
        TOOLS,
        "<|start|>assistant",
        " to=self<|message|>plan<|eom|><|start|>assistant to=user<|message|>Hello!<|eot|>",
        False,
        [("thought", "plan"), ("text", "Hello!")],
    ),
    (
        "muse_no_recipient",
        "muse",
        TOOLS,
        "<|start|>assistant",
        "<|message|>Plain reply<|eot|>",
        False,
        [("text", "Plain reply")],
    ),
    (
        "muse_file_call",
        "muse",
        TOOLS,
        "<|start|>assistant",
        f" to=self<|message|>plan<|eom|><|start|>assistant to=write_file<|message|>"
        f'<atem:function_calls>\n<atem:invoke name="write_file">\n'
        f'<atem:parameter name="path">a.txt</atem:parameter>\n'
        f'<atem:parameter name="content">{SAMPLE_FILE}</atem:parameter>\n'
        f"</atem:invoke>\n</atem:function_calls><|eot|>",
        False,
        [("thought", "plan"), ("call", "write_file", {"path": "a.txt", "content": SAMPLE_FILE})],
    ),
    (
        "muse_escaped_names",
        "muse",
        TOOLS,
        "",
        "<|start|>assistant to=a&amp;b<|message|><atem:function_calls>\n"
        '<atem:invoke name="a&amp;b">\n<atem:parameter name="k&lt;1">x &amp; y</atem:parameter>\n'
        "</atem:invoke>\n</atem:function_calls><|eot|>",
        False,
        [("call", "a&b", {"k<1": "x &amp; y"})],
    ),
    (
        "muse_two_calls",
        "muse",
        TOOLS,
        "",
        '<|start|>assistant to=ping<|message|><atem:function_calls>\n<atem:invoke name="ping">\n</atem:invoke>\n</atem:function_calls><|eom|>'
        '<|start|>assistant to=run<|message|><atem:function_calls>\n<atem:invoke name="run">\n<atem:parameter name="count">5</atem:parameter>\n</atem:invoke>\n</atem:function_calls><|eot|>',
        False,
        [("call", "ping", {}), ("call", "run", {"count": 5})],
    ),
    (
        "muse_no_args",
        "muse",
        TOOLS,
        "",
        '<|start|>assistant to=ping<|message|><atem:function_calls>\n<atem:invoke name="ping">\n</atem:invoke>\n</atem:function_calls><|eot|>',
        False,
        [("call", "ping", {})],
    ),
    (
        "muse_typed",
        "muse",
        TOOLS,
        "",
        '<|start|>assistant to=run<|message|><atem:function_calls>\n<atem:invoke name="run">\n'
        '<atem:parameter name="count">7</atem:parameter>\n'
        '<atem:parameter name="flag">false</atem:parameter>\n'
        '<atem:parameter name="items">[1, 2]</atem:parameter>\n'
        "</atem:invoke>\n</atem:function_calls><|eot|>",
        False,
        [("call", "run", {"count": 7, "flag": False, "items": [1, 2]})],
    ),
    (
        "muse_text_before_call",
        "muse",
        TOOLS,
        "<|start|>assistant",
        " to=commentary<|message|>Checking now.<|eom|>"
        '<|start|>assistant to=ping<|message|><atem:function_calls>\n<atem:invoke name="ping">\n</atem:invoke>\n</atem:function_calls><|eom|>'
        '<|start|>assistant to=user<|message|>Also inline: <atem:function_calls>\n<atem:invoke name="ping">\n</atem:invoke>\n</atem:function_calls><|eot|>',
        False,
        [("text", "Checking now."), ("call", "ping", {}), ("text", "Also inline:"), ("call", "ping", {})],
    ),
    (
        "muse_marks_in_value",
        "muse",
        TOOLS,
        "",
        '<|start|>assistant to=write_file<|message|><atem:function_calls>\n<atem:invoke name="write_file">\n'
        '<atem:parameter name="content">a</atem:parameter>b<|eom|></atem:parameter>\n'
        "</atem:invoke>\n</atem:function_calls><|eot|>",
        False,
        [("call", "write_file", {"content": "a</atem:parameter>b<|eom|>"})],
    ),
    (
        "muse_start_mark_in_sentence",
        "muse",
        TOOLS,
        "",
        "<|start|>assistant to=user<|message|>Use <atem:function_calls> for tools.<|eot|>",
        False,
        [("text", "Use <atem:function_calls> for tools.")],
    ),
    (
        "muse_missing_end",
        "muse",
        TOOLS,
        "",
        '<|start|>assistant to=write_file<|message|><atem:function_calls>\n<atem:invoke name="write_file">\n<atem:parameter name="content">hello',
        False,
        [("call", "write_file", {"content": "hello"})],
    ),
    (
        "muse_cut",
        "muse",
        TOOLS,
        "",
        '<|start|>assistant to=write_file<|message|><atem:function_calls>\n<atem:invoke name="write_file">\n<atem:parameter name="content">hello',
        True,
        [("call_open", "write_file", '{"content": "hello')],
    ),
    # inkling
    (
        "inkling_think_text",
        "inkling",
        TOOLS,
        "",
        "<|message_model|><|content_thinking|>plan<|end_message|>"
        "<|message_model|><|content_text|>Hello!<|end_message|><|content_model_end_sampling|>",
        False,
        [("thought", "plan"), ("text", "Hello!")],
    ),
    (
        "inkling_file_call",
        "inkling",
        TOOLS,
        "",
        f"<|message_model|><|content_thinking|>plan<|end_message|>"
        f"<|message_model|>write_file<|content_invoke_tool_json|>"
        f'{{"name":"write_file","args":{{"path":"a.txt","content":{SAMPLE_JSON}}}}}<|end_message|><|content_model_end_sampling|>',
        False,
        [("thought", "plan"), ("call", "write_file", {"path": "a.txt", "content": SAMPLE_FILE})],
    ),
    (
        "inkling_two_calls",
        "inkling",
        TOOLS,
        "",
        '<|message_model|>ping<|content_invoke_tool_json|>{"name":"ping","args":{}}<|end_message|>'
        '<|message_model|>run<|content_invoke_tool_json|>{"name":"run","args":{"count":2}}<|end_message|>',
        False,
        [("call", "ping", {}), ("call", "run", {"count": 2})],
    ),
    (
        "inkling_no_args",
        "inkling",
        TOOLS,
        "",
        '<|message_model|>ping<|content_invoke_tool_json|>{"name":"ping"}<|end_message|>',
        False,
        [("call", "ping", {})],
    ),
    (
        "inkling_typed",
        "inkling",
        TOOLS,
        "",
        '<|message_model|>run<|content_invoke_tool_json|>{"name":"run","args":{"count":4,"flag":true,"items":[1,2]}}<|end_message|>',
        False,
        [("call", "run", {"count": 4, "flag": True, "items": [1, 2]})],
    ),
    (
        "inkling_text_before_call",
        "inkling",
        TOOLS,
        "",
        "<|message_model|><|content_text|>Starting.<|end_message|>"
        '<|message_model|>ping<|content_invoke_tool_json|>{"name":"ping","args":{}}<|end_message|>',
        False,
        [("text", "Starting."), ("call", "ping", {})],
    ),
    (
        "inkling_marks_in_value",
        "inkling",
        TOOLS,
        "",
        "<|message_model|>write_file<|content_invoke_tool_json|>"
        '{"name":"write_file","args":{"content":"<|end_message|> <|content_invoke_tool_json|> }"}}<|end_message|>',
        False,
        [("call", "write_file", {"content": "<|end_message|> <|content_invoke_tool_json|> }"})],
    ),
    (
        "inkling_start_mark_in_sentence",
        "inkling",
        TOOLS,
        "",
        "<|message_model|><|content_text|>Use <|content_invoke_tool_json|> for calls.<|end_message|>",
        False,
        [("text", "Use <|content_invoke_tool_json|> for calls.")],
    ),
    (
        "inkling_missing_end",
        "inkling",
        TOOLS,
        "",
        '<|message_model|>write_file<|content_invoke_tool_json|>{"name":"write_file","args":{"content":"hello',
        False,
        [("call", "write_file", {"content": "hello"})],
    ),
    (
        "inkling_cut",
        "inkling",
        TOOLS,
        "",
        '<|message_model|>write_file<|content_invoke_tool_json|>{"name":"write_file","args":{"content":"hello',
        True,
        [("call_open", "write_file", '{"content":"hello')],
    ),
    # glm
    (
        "glm_think_text",
        "glm",
        TOOLS,
        "",
        "<think>plan</think>Hello!<|end_of_text|>",
        False,
        [("thought", "plan"), ("text", "Hello!")],
    ),
    (
        "glm_file_call",
        "glm",
        TOOLS,
        "",
        f"<think>plan</think><tool_call>write_file"
        f"<arg_key>path</arg_key><arg_value>a.txt</arg_value>"
        f"<arg_key>content</arg_key><arg_value>{SAMPLE_FILE}</arg_value></tool_call>",
        False,
        [("thought", "plan"), ("call", "write_file", {"path": "a.txt", "content": SAMPLE_FILE})],
    ),
    (
        "glm_two_calls",
        "glm",
        TOOLS,
        "",
        "<tool_call>ping</tool_call>\n<tool_call>\nrun\n<arg_key>count</arg_key>\n<arg_value>8</arg_value>\n</tool_call>",
        False,
        [("call", "ping", {}), ("call", "run", {"count": 8})],
    ),
    ("glm_no_args", "glm", TOOLS, "", "<tool_call>ping</tool_call>", False, [("call", "ping", {})]),
    (
        "glm_typed",
        "glm",
        TOOLS,
        "",
        "<tool_call>run<arg_key>count</arg_key><arg_value>9</arg_value>"
        "<arg_key>flag</arg_key><arg_value>false</arg_value>"
        "<arg_key>items</arg_key><arg_value>[1, 2]</arg_value></tool_call>",
        False,
        [("call", "run", {"count": 9, "flag": False, "items": [1, 2]})],
    ),
    (
        "glm_text_before_call",
        "glm",
        TOOLS,
        "",
        "Checking.<tool_call>ping</tool_call>",
        False,
        [("text", "Checking."), ("call", "ping", {})],
    ),
    (
        "glm_marks_in_value",
        "glm",
        TOOLS,
        "",
        "<tool_call>write_file<arg_key>content</arg_key><arg_value>a</arg_value>b<tool_call></arg_value></tool_call>",
        False,
        [("call", "write_file", {"content": "a</arg_value>b<tool_call>"})],
    ),
    (
        "glm_start_mark_in_sentence",
        "glm",
        TOOLS,
        "",
        "See <tool_call> in the template.",
        False,
        [("text", "See <tool_call> in the template.")],
    ),
    (
        "glm_missing_end",
        "glm",
        TOOLS,
        "",
        "<tool_call>write_file<arg_key>content</arg_key><arg_value>hello",
        False,
        [("call", "write_file", {"content": "hello"})],
    ),
    (
        "glm_cut",
        "glm",
        TOOLS,
        "",
        "<tool_call>write_file<arg_key>content</arg_key><arg_value>hello",
        True,
        [("call_open", "write_file", '{"content": "hello')],
    ),
    # harmony
    (
        "harmony_think_text",
        "harmony",
        TOOLS,
        "<|start|>assistant",
        "<|channel|>analysis<|message|>plan<|end|><|start|>assistant<|channel|>final<|message|>Hello!<|return|>",
        False,
        [("thought", "plan"), ("text", "Hello!")],
    ),
    (
        "harmony_file_call",
        "harmony",
        TOOLS,
        "<|start|>assistant",
        f"<|channel|>analysis<|message|>plan<|end|>"
        f"<|start|>assistant<|channel|>commentary to=functions.write_file <|constrain|>json<|message|>"
        f'{{"path": "a.txt", "content": {SAMPLE_JSON}}}<|call|>',
        False,
        [("thought", "plan"), ("call", "write_file", {"path": "a.txt", "content": SAMPLE_FILE})],
    ),
    (
        "harmony_recipient_before_channel",
        "harmony",
        TOOLS,
        "",
        '<|start|>assistant to=functions.run<|channel|>commentary <|constrain|>json<|message|>{"count": 3}<|call|>',
        False,
        [("call", "run", {"count": 3})],
    ),
    (
        "harmony_two_calls",
        "harmony",
        TOOLS,
        "",
        "<|start|>assistant<|channel|>commentary to=functions.ping<|message|>{}<|call|>"
        '<|start|>assistant<|channel|>commentary to=functions.run<|message|>{"count": 2}<|call|>',
        False,
        [("call", "ping", {}), ("call", "run", {"count": 2})],
    ),
    (
        "harmony_no_args",
        "harmony",
        TOOLS,
        "",
        "<|start|>assistant<|channel|>commentary to=functions.ping<|message|><|call|>",
        False,
        [("call", "ping", {})],
    ),
    (
        "harmony_typed",
        "harmony",
        TOOLS,
        "",
        '<|start|>assistant<|channel|>commentary to=functions.run <|constrain|>json<|message|>{"count": 5, "flag": true, "items": [1, 2]}<|call|>',
        False,
        [("call", "run", {"count": 5, "flag": True, "items": [1, 2]})],
    ),
    (
        "harmony_text_before_call",
        "harmony",
        TOOLS,
        "",
        "<|start|>assistant<|channel|>commentary<|message|>Checking.<|end|>"
        "<|start|>assistant<|channel|>commentary to=functions.ping<|message|>{}<|call|>",
        False,
        [("text", "Checking."), ("call", "ping", {})],
    ),
    (
        "harmony_marks_in_value",
        "harmony",
        TOOLS,
        "",
        '<|start|>assistant<|channel|>commentary to=functions.write_file<|message|>{"content": "<|call|> <|end|> }"}<|call|>',
        False,
        [("call", "write_file", {"content": "<|call|> <|end|> }"})],
    ),
    (
        "harmony_start_mark_in_sentence",
        "harmony",
        TOOLS,
        "",
        "<|start|>assistant<|channel|>final<|message|>Use <|channel|>commentary to=functions.ping for calls.<|return|>",
        False,
        [("text", "Use <|channel|>commentary to=functions.ping for calls.")],
    ),
    (
        "harmony_missing_end",
        "harmony",
        TOOLS,
        "",
        '<|start|>assistant<|channel|>commentary to=functions.write_file<|message|>{"content": "hello',
        False,
        [("call", "write_file", {"content": "hello"})],
    ),
    (
        "harmony_cut",
        "harmony",
        TOOLS,
        "",
        '<|start|>assistant<|channel|>commentary to=functions.write_file<|message|>{"content": "hello',
        True,
        [("call_open", "write_file", '{"content": "hello')],
    ),
    # mistral
    (
        "mistral_think_text",
        "mistral",
        TOOLS,
        "",
        "[THINK]plan[/THINK]Hello!</s>",
        False,
        [("thought", "plan"), ("text", "Hello!")],
    ),
    (
        "mistral_file_call",
        "mistral",
        TOOLS,
        "",
        f'[THINK]plan[/THINK][TOOL_CALLS]write_file[ARGS]{{"path": "a.txt", "content": {SAMPLE_JSON}}}',
        False,
        [("thought", "plan"), ("call", "write_file", {"path": "a.txt", "content": SAMPLE_FILE})],
    ),
    (
        "mistral_two_calls_v11",
        "mistral",
        TOOLS,
        "",
        '[TOOL_CALLS]ping[ARGS]{}[TOOL_CALLS]run[ARGS]{"count": 2}',
        False,
        [("call", "ping", {}), ("call", "run", {"count": 2})],
    ),
    (
        "mistral_two_calls_array",
        "mistral",
        TOOLS,
        "",
        '[TOOL_CALLS] [{"name": "ping", "arguments": {}}, {"name": "run", "arguments": {"count": 3}}]',
        False,
        [("call", "ping", {}), ("call", "run", {"count": 3})],
    ),
    ("mistral_no_args", "mistral", TOOLS, "", "[TOOL_CALLS]ping[ARGS]{}", False, [("call", "ping", {})]),
    (
        "mistral_typed",
        "mistral",
        TOOLS,
        "",
        '[TOOL_CALLS]run[ARGS]{"count": 6, "flag": false, "items": [1, 2]}',
        False,
        [("call", "run", {"count": 6, "flag": False, "items": [1, 2]})],
    ),
    (
        "mistral_text_before_call",
        "mistral",
        TOOLS,
        "",
        "Calling now. [TOOL_CALLS]ping[ARGS]{}",
        False,
        [("text", "Calling now."), ("call", "ping", {})],
    ),
    (
        "mistral_marks_in_value",
        "mistral",
        TOOLS,
        "",
        '[TOOL_CALLS]write_file[ARGS]{"content": "[TOOL_CALLS]a[ARGS]{} [/THINK] </s>"}',
        False,
        [("call", "write_file", {"content": "[TOOL_CALLS]a[ARGS]{} [/THINK] </s>"})],
    ),
    (
        "mistral_start_mark_in_sentence",
        "mistral",
        TOOLS,
        "",
        "The marker [TOOL_CALLS] starts calls.",
        False,
        [("text", "The marker [TOOL_CALLS] starts calls.")],
    ),
    (
        "mistral_missing_end",
        "mistral",
        TOOLS,
        "",
        '[TOOL_CALLS]write_file[ARGS]{"content": "hello',
        False,
        [("call", "write_file", {"content": "hello"})],
    ),
    (
        "mistral_cut",
        "mistral",
        TOOLS,
        "",
        '[TOOL_CALLS]write_file[ARGS]{"content": "hello',
        True,
        [("call_open", "write_file", '{"content": "hello')],
    ),
    # kimi
    (
        "kimi_think_text",
        "kimi",
        TOOLS,
        "",
        "<think>plan</think>Hello!",
        False,
        [("thought", "plan"), ("text", "Hello!")],
    ),
    (
        "kimi_file_call",
        "kimi",
        TOOLS,
        "",
        f"<think>plan</think><|tool_calls_section_begin|><|tool_call_begin|>functions.write_file:0"
        f'<|tool_call_argument_begin|>{{"path": "a.txt", "content": {SAMPLE_JSON}}}'
        f"<|tool_call_end|><|tool_calls_section_end|>",
        False,
        [("thought", "plan"), ("call", "write_file", {"path": "a.txt", "content": SAMPLE_FILE})],
    ),
    (
        "kimi_two_calls",
        "kimi",
        TOOLS,
        "",
        "<|tool_calls_section_begin|>"
        "<|tool_call_begin|>functions.ping:0<|tool_call_argument_begin|>{}<|tool_call_end|>"
        '<|tool_call_begin|>functions.run:1<|tool_call_argument_begin|>{"count": 4}<|tool_call_end|>'
        "<|tool_calls_section_end|>",
        False,
        [("call", "ping", {}), ("call", "run", {"count": 4})],
    ),
    (
        "kimi_no_args",
        "kimi",
        TOOLS,
        "",
        "<|tool_calls_section_begin|><|tool_call_begin|>functions.ping:0<|tool_call_argument_begin|><|tool_call_end|><|tool_calls_section_end|>",
        False,
        [("call", "ping", {})],
    ),
    (
        "kimi_typed",
        "kimi",
        TOOLS,
        "",
        "<|tool_calls_section_begin|><|tool_call_begin|>functions.run:0"
        '<|tool_call_argument_begin|>{"count": 3, "flag": true, "items": [1, 2]}'
        "<|tool_call_end|><|tool_calls_section_end|>",
        False,
        [("call", "run", {"count": 3, "flag": True, "items": [1, 2]})],
    ),
    (
        "kimi_text_before_call",
        "kimi",
        TOOLS,
        "",
        "On it.\n<|tool_calls_section_begin|><|tool_call_begin|>functions.ping:0<|tool_call_argument_begin|>{}<|tool_call_end|><|tool_calls_section_end|>",
        False,
        [("text", "On it."), ("call", "ping", {})],
    ),
    (
        "kimi_marks_in_value",
        "kimi",
        TOOLS,
        "",
        "<|tool_calls_section_begin|><|tool_call_begin|>functions.write_file:0"
        '<|tool_call_argument_begin|>{"content": "<|tool_call_end|> <|tool_calls_section_end|> }"}'
        "<|tool_call_end|><|tool_calls_section_end|>",
        False,
        [("call", "write_file", {"content": "<|tool_call_end|> <|tool_calls_section_end|> }"})],
    ),
    (
        "kimi_start_mark_in_sentence",
        "kimi",
        TOOLS,
        "",
        "Use <|tool_calls_section_begin|> to open a section.",
        False,
        [("text", "Use <|tool_calls_section_begin|> to open a section.")],
    ),
    (
        "kimi_missing_end",
        "kimi",
        TOOLS,
        "",
        '<|tool_calls_section_begin|><|tool_call_begin|>functions.write_file:0<|tool_call_argument_begin|>{"content": "hello',
        False,
        [("call", "write_file", {"content": "hello"})],
    ),
    (
        "kimi_cut",
        "kimi",
        TOOLS,
        "",
        '<|tool_calls_section_begin|><|tool_call_begin|>functions.write_file:0<|tool_call_argument_begin|>{"content": "hello',
        True,
        [("call_open", "write_file", '{"content": "hello')],
    ),
    # minimax
    (
        "minimax_think_text",
        "minimax",
        TOOLS,
        "",
        "<think>plan</think>Hello!",
        False,
        [("thought", "plan"), ("text", "Hello!")],
    ),
    (
        "minimax_file_call",
        "minimax",
        TOOLS,
        "",
        f'<think>plan</think><minimax:tool_call>\n<invoke name="write_file">\n'
        f'<parameter name="path">a.txt</parameter>\n'
        f'<parameter name="content">{SAMPLE_FILE}</parameter>\n'
        f"</invoke>\n</minimax:tool_call>",
        False,
        [("thought", "plan"), ("call", "write_file", {"path": "a.txt", "content": SAMPLE_FILE})],
    ),
    (
        "minimax_two_calls",
        "minimax",
        TOOLS,
        "",
        '<minimax:tool_call>\n<invoke name="ping"></invoke>\n'
        '<invoke name="run"><parameter name="count">5</parameter></invoke>\n</minimax:tool_call>',
        False,
        [("call", "ping", {}), ("call", "run", {"count": 5})],
    ),
    (
        "minimax_no_args",
        "minimax",
        TOOLS,
        "",
        '<minimax:tool_call><invoke name="ping"></invoke></minimax:tool_call>',
        False,
        [("call", "ping", {})],
    ),
    (
        "minimax_typed",
        "minimax",
        TOOLS,
        "",
        '<minimax:tool_call><invoke name="run">'
        '<parameter name="count">7</parameter>'
        '<parameter name="flag">true</parameter>'
        '<parameter name="items">[1, 2]</parameter>'
        "</invoke></minimax:tool_call>",
        False,
        [("call", "run", {"count": 7, "flag": True, "items": [1, 2]})],
    ),
    (
        "minimax_text_before_call",
        "minimax",
        TOOLS,
        "",
        'Sure.\n<minimax:tool_call><invoke name="ping"></invoke></minimax:tool_call>',
        False,
        [("text", "Sure."), ("call", "ping", {})],
    ),
    (
        "minimax_marks_in_value",
        "minimax",
        TOOLS,
        "",
        '<minimax:tool_call><invoke name="write_file">'
        '<parameter name="content">a</parameter>b<minimax:tool_call></parameter>'
        "</invoke></minimax:tool_call>",
        False,
        [("call", "write_file", {"content": "a</parameter>b<minimax:tool_call>"})],
    ),
    (
        "minimax_start_mark_in_sentence",
        "minimax",
        TOOLS,
        "",
        "Use <minimax:tool_call> for invocations.",
        False,
        [("text", "Use <minimax:tool_call> for invocations.")],
    ),
    (
        "minimax_missing_end",
        "minimax",
        TOOLS,
        "",
        '<minimax:tool_call><invoke name="write_file"><parameter name="content">hello',
        False,
        [("call", "write_file", {"content": "hello"})],
    ),
    (
        "minimax_cut",
        "minimax",
        TOOLS,
        "",
        '<minimax:tool_call><invoke name="write_file"><parameter name="content">hello',
        True,
        [("call_open", "write_file", '{"content": "hello')],
    ),
    # deepseek
    (
        "deepseek_think_text",
        "deepseek",
        TOOLS,
        "",
        "<think>plan</think>Hello!",
        False,
        [("thought", "plan"), ("text", "Hello!")],
    ),
    (
        "deepseek_file_call",
        "deepseek",
        TOOLS,
        "",
        f'<think>plan</think><{DSML}tool_calls>\n<{DSML}invoke name="write_file">\n'
        f'<{DSML}parameter name="path" string="true">a.txt</{DSML}parameter>\n'
        f'<{DSML}parameter name="content" string="true">{SAMPLE_FILE}</{DSML}parameter>\n'
        f"</{DSML}invoke>\n</{DSML}tool_calls>",
        False,
        [("thought", "plan"), ("call", "write_file", {"path": "a.txt", "content": SAMPLE_FILE})],
    ),
    (
        "deepseek_two_calls",
        "deepseek",
        TOOLS,
        "",
        f'<{DSML}tool_calls><{DSML}invoke name="ping"></{DSML}invoke>'
        f'<{DSML}invoke name="run"><{DSML}parameter name="count" string="false">5</{DSML}parameter></{DSML}invoke>'
        f"</{DSML}tool_calls>",
        False,
        [("call", "ping", {}), ("call", "run", {"count": 5})],
    ),
    (
        "deepseek_no_args",
        "deepseek",
        TOOLS,
        "",
        f'<{DSML}tool_calls><{DSML}invoke name="ping"></{DSML}invoke></{DSML}tool_calls>',
        False,
        [("call", "ping", {})],
    ),
    (
        "deepseek_typed",
        "deepseek",
        TOOLS,
        "",
        f'<{DSML}tool_calls><{DSML}invoke name="run">'
        f'<{DSML}parameter name="count" string="false">3</{DSML}parameter>'
        f'<{DSML}parameter name="flag" string="false">false</{DSML}parameter>'
        f'<{DSML}parameter name="items" string="false">[1, 2]</{DSML}parameter>'
        f"</{DSML}invoke></{DSML}tool_calls>",
        False,
        [("call", "run", {"count": 3, "flag": False, "items": [1, 2]})],
    ),
    (
        "deepseek_text_before_call",
        "deepseek",
        TOOLS,
        "",
        f'Wait.\n<{DSML}tool_calls><{DSML}invoke name="ping"></{DSML}invoke></{DSML}tool_calls>',
        False,
        [("text", "Wait."), ("call", "ping", {})],
    ),
    (
        "deepseek_marks_in_value",
        "deepseek",
        TOOLS,
        "",
        f'<{DSML}tool_calls><{DSML}invoke name="write_file">'
        f'<{DSML}parameter name="content" string="true">a</{DSML}parameter>b<{DSML}tool_calls></{DSML}parameter>'
        f"</{DSML}invoke></{DSML}tool_calls>",
        False,
        [("call", "write_file", {"content": f"a</{DSML}parameter>b<{DSML}tool_calls>"})],
    ),
    (
        "deepseek_start_mark_in_sentence",
        "deepseek",
        TOOLS,
        "",
        f"Tag <{DSML}tool_calls> opens DSML.",
        False,
        [("text", f"Tag <{DSML}tool_calls> opens DSML.")],
    ),
    (
        "deepseek_missing_end",
        "deepseek",
        TOOLS,
        "",
        f'<{DSML}tool_calls><{DSML}invoke name="write_file"><{DSML}parameter name="content" string="true">hello',
        False,
        [("call", "write_file", {"content": "hello"})],
    ),
    (
        "deepseek_cut",
        "deepseek",
        TOOLS,
        "",
        f'<{DSML}tool_calls><{DSML}invoke name="write_file"><{DSML}parameter name="content" string="true">hello',
        True,
        [("call_open", "write_file", '{"content": "hello')],
    ),
    # plain
    (
        "plain_think_text",
        "plain",
        None,
        "<think>\n",
        "Private thought.\n</think>\n\nVisible <think> and </think> and <tool_call>!<|im_end|>",
        False,
        [("thought", "Private thought."), ("text", "Visible <think> and </think> and <tool_call>!")],
    ),
    ("plain_open_think_cut", "plain", None, "", "<think>still thinking", True, [("thought", "still thinking")]),
]


@pytest.mark.parametrize("case_id,style,tools,opened,raw,cut,expected", CASES, ids=[c[0] for c in CASES])
def test_cases_all_splits(
    case_id: str,
    style: str,
    tools: list[dict[str, Any]] | None,
    opened: str,
    raw: str,
    cut: bool,
    expected: list[tuple[Any, ...]],
) -> None:
    """Every case gives the same joined result whole, char-by-char, and in 30 random splits."""
    whole = _join_events(_run_chunks(style, tools, opened, [raw], cut=cut), cut=cut)
    assert whole == expected, f"{case_id} whole mismatch"

    by_char = _join_events(_run_chunks(style, tools, opened, list(raw), cut=cut), cut=cut)
    assert by_char == expected, f"{case_id} char-by-char mismatch"

    for seed in range(30):
        got = _join_events(_run_chunks(style, tools, opened, _random_splits(raw, seed), cut=cut), cut=cut)
        assert got == expected, f"{case_id} seed={seed} mismatch"


@pytest.mark.parametrize(
    "style,prefix,suffix",
    [
        (
            "qwen",
            "<tool_call>\n<function=write_file>\n<parameter=content>\n",
            "\n</parameter>\n</function>\n</tool_call>",
        ),
        ("json", '<tool_call>{"name": "write_file", "arguments": {"content": "', '"}}</tool_call>'),
        ("gemma", '<|tool_call>call:write_file{content:<|"|>', '<|"|>}<tool_call|>'),
        (
            "muse",
            '<|start|>assistant to=write_file<|message|><atem:function_calls><atem:invoke name="write_file"><atem:parameter name="content">',
            "</atem:parameter></atem:invoke></atem:function_calls><|eot|>",
        ),
        (
            "inkling",
            '<|message_model|>write_file<|content_invoke_tool_json|>{"name":"write_file","args":{"content":"',
            '"}}<|end_message|>',
        ),
        ("glm", "<tool_call>write_file<arg_key>content</arg_key><arg_value>", "</arg_value></tool_call>"),
        (
            "harmony",
            '<|start|>assistant<|channel|>commentary to=functions.write_file<|message|>{"content": "',
            '"}<|call|>',
        ),
        ("mistral", '[TOOL_CALLS]write_file[ARGS]{"content": "', '"}'),
        (
            "kimi",
            '<|tool_calls_section_begin|><|tool_call_begin|>functions.write_file:0<|tool_call_argument_begin|>{"content": "',
            '"}<|tool_call_end|><|tool_calls_section_end|>',
        ),
        (
            "minimax",
            '<minimax:tool_call><invoke name="write_file"><parameter name="content">',
            "</parameter></invoke></minimax:tool_call>",
        ),
        (
            "deepseek",
            f'<{DSML}tool_calls><{DSML}invoke name="write_file"><{DSML}parameter name="content" string="true">',
            f"</{DSML}parameter></{DSML}invoke></{DSML}tool_calls>",
        ),
    ],
)
def test_early_streaming(style: str, prefix: str, suffix: str) -> None:
    """After feeding half of a long file inside a call, at least 90 percent of that half is sent."""
    half = "a" * 1000
    sp = Speech(style, TOOLS)
    events = sp.feed(prefix)
    for i in range(0, len(half), 25):
        events.extend(sp.feed(half[i : i + 25]))
    sent_args = "".join(ev[2] for ev in events if ev[0] == "arguments")
    assert sent_args.count("a") >= int(0.9 * len(half)), f"{style}: only {sent_args.count('a')} chars sent early"
    events.extend(sp.feed(half + suffix))
    events.extend(sp.end(cut=False))
    joined = _join_events(events)
    assert joined == [("call", "write_file", {"content": half + half})]


@pytest.mark.parametrize(
    "case_id,style,tools,opened,raw",
    [(c[0], c[1], c[2], c[3], c[4]) for c in CASES if not c[5]],
    ids=[c[0] for c in CASES if not c[5]],
)
def test_json_valid_and_monotonic_prefix(
    case_id: str, style: str, tools: list[dict[str, Any]] | None, opened: str, raw: str
) -> None:
    """Every call produces valid JSON and every intermediate sent string is a prefix of the final JSON."""
    sp = Speech(style, tools, opened)
    history: dict[int, list[str]] = {}
    current: dict[int, str] = {}
    seen_calls: list[int] = []
    for ch in raw:
        for ev in sp.feed(ch):
            if ev[0] == "call":
                seen_calls.append(ev[1])
                current[ev[1]] = ""
                history[ev[1]] = []
            elif ev[0] == "arguments":
                current[ev[1]] += ev[2]
                history[ev[1]].append(current[ev[1]])
    for ev in sp.end(cut=False):
        if ev[0] == "call":
            seen_calls.append(ev[1])
            current[ev[1]] = ""
            history[ev[1]] = []
        elif ev[0] == "arguments":
            current[ev[1]] += ev[2]
            history[ev[1]].append(current[ev[1]])
    assert seen_calls == list(range(len(seen_calls))), f"{case_id}: bad call indices {seen_calls}"
    for idx, final_json in current.items():
        parsed = json.loads(final_json)
        assert isinstance(parsed, dict), f"{case_id}: call {idx} not a JSON object"
        for prefix in history[idx]:
            assert final_json.startswith(prefix), f"{case_id}: {prefix!r} is not a prefix of {final_json!r}"


ALL_STYLES = [
    "qwen",
    "json",
    "gemma",
    "muse",
    "inkling",
    "glm",
    "harmony",
    "mistral",
    "kimi",
    "minimax",
    "deepseek",
    "plain",
]

GARBAGE_TOKENS = [
    "<think>",
    "</think>",
    "<tool_call>",
    "</tool_call>",
    "<function=",
    "</function>",
    "<parameter=",
    "</parameter>",
    "<|tool_call>",
    "<tool_call|>",
    '<|"|>',
    "<|channel>thought",
    "<channel|>",
    "<atem:function_calls>",
    "</atem:function_calls>",
    '<atem:invoke name="x">',
    "</atem:invoke>",
    '<atem:parameter name="k">',
    "</atem:parameter>",
    "<|start|>",
    "assistant",
    "to=self",
    "to=user",
    "<|message|>",
    "<|eom|>",
    "<|eot|>",
    "<|message_model|>",
    "<|content_thinking|>",
    "<|content_text|>",
    "<|content_invoke_tool_json|>",
    "<|end_message|>",
    "<arg_key>",
    "</arg_key>",
    "<arg_value>",
    "</arg_value>",
    "<|channel|>",
    "commentary",
    "analysis",
    "<|call|>",
    "<|end|>",
    "[TOOL_CALLS]",
    "[ARGS]",
    "[THINK]",
    "[/THINK]",
    "<|tool_calls_section_begin|>",
    "<|tool_call_begin|>",
    "<|tool_call_argument_begin|>",
    "<|tool_call_end|>",
    "<|tool_calls_section_end|>",
    "<minimax:tool_call>",
    "</minimax:tool_call>",
    f"<{DSML}tool_calls>",
    f"</{DSML}tool_calls>",
    "{",
    "}",
    "[",
    "]",
    '"',
    ":",
    ",",
    "\n",
    " ",
    "word",
    "foo",
    "123",
]


@pytest.mark.parametrize("style", ALL_STYLES)
def test_random_garbage_never_raises(style: str) -> None:
    """Random garbage made of marks and words never raises in any style."""
    for seed in range(20):
        rng = random.Random(1000 + seed)
        raw = "".join(rng.choices(GARBAGE_TOKENS, k=80))
        for cut in (False, True):
            _run_chunks(style, TOOLS, "", [raw], cut=cut)
            _run_chunks(style, TOOLS, "", _random_splits(raw, seed), cut=cut)


def test_plain_never_loses_text() -> None:
    """For plain style, non-stop text is never lost even when filled with other styles' marks."""
    safe_tokens = [
        t
        for t in GARBAGE_TOKENS
        if t
        not in (
            "<|eot|>",
            "<|im_end|>",
            "<turn|>",
            "<|end_of_text|>",
            "<|endoftext|>",
            "<|content_model_end_sampling|>",
        )
    ]
    for seed in range(30):
        rng = random.Random(2000 + seed)
        # Prefix with a word so <think> is not treated as an opening think tag.
        raw = "start " + "".join(rng.choices(safe_tokens, k=80)) + " end"
        for chunks in ([raw], list(raw), _random_splits(raw, seed)):
            events = _run_chunks("plain", None, "", chunks, cut=False)
            text = "".join(ev[1] for ev in events if ev[0] == "text")
            assert text == raw.strip()


@pytest.mark.parametrize(
    "style,prefix,suffix",
    [
        (
            "qwen",
            "<tool_call>\n<function=write_file>\n<parameter=content>\n",
            "\n</parameter>\n</function>\n</tool_call>",
        ),
        ("json", '<tool_call>{"name": "write_file", "arguments": {"content": "', '"}}</tool_call>'),
        ("gemma", '<|tool_call>call:write_file{content:<|"|>', '<|"|>}<tool_call|>'),
    ],
)
def test_performance_200k_chars(style: str, prefix: str, suffix: str) -> None:
    """200,000 characters inside a value fed in pieces of 4 take less than 2 seconds of the processor."""
    payload = "abcd" * 50_000
    raw = prefix + payload + suffix
    t0 = time.process_time()
    sp = Speech(style, TOOLS)
    events: list[Event] = []
    for i in range(0, len(raw), 4):
        events.extend(sp.feed(raw[i : i + 4]))
    events.extend(sp.end(cut=False))
    elapsed = time.process_time() - t0
    assert elapsed < 2.0, f"{style} took {elapsed:.2f}s"
    joined = _join_events(events)
    assert joined == [("call", "write_file", {"content": payload})]


def test_style_of_templates() -> None:
    """Each family is known by the marks in its template."""
    assert style_of("<tool_call>\n<function={{ call.name }}>\n<parameter=") == "qwen"
    assert style_of("<|tool_call>call:{{ name }}{") == "gemma"
    assert style_of("<atem:function_calls>\n<atem:invoke name=") == "muse"
    assert style_of("<|content_invoke_tool_json|>{{ call | tojson }}") == "inkling"
    assert style_of("<tool_call>{{ name }}<arg_key>{{ key }}</arg_key>") == "glm"
    assert style_of("<tool_call>\n{{ tool_call | tojson }}\n</tool_call>") == "json"
    assert style_of("<|channel|>commentary to=functions.x<|call|>") == "harmony"
    assert style_of("[TOOL_CALLS]name[ARGS]{}") == "mistral"
    assert style_of("<|tool_calls_section_begin|><|tool_call_begin|>") == "kimi"
    assert style_of("<minimax:tool_call><invoke name='x'></invoke></minimax:tool_call>") == "minimax"
    assert style_of(f"<{DSML}tool_calls><{DSML}invoke name='x'>") == "deepseek"
    assert style_of("<|im_start|>assistant\n<think>\n") == "plain"
    assert style_of("") == "plain"
