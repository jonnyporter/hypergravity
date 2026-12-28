"""Tells apart what a model writes: its thoughts, its text, and its calls of tools.

Each family has its own marks for them. The pieces go out while the model is still writing, and
the arguments of a call always as JSON, whatever the family writes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import partial
from typing import Any

from .json_calls import RawJsonObj, json_call, kimi_call, mistral_call, stream_json_envelope
from .stream import Event, Gen, Stream, TextBuf
from .tag_calls import DEEPSEEK, DSML, MINIMAX, MUSE, QWEN, gemma_call, glm_call, tag_call

_STOPS = (
    "<|im_end|>",
    "<|eot|>",
    "<|eot_id|>",
    "<turn|>",
    "<|end_of_text|>",
    "<|endoftext|>",
    "<|content_model_end_sampling|>",
    "<\uff5cend\u2581of\u2581sentence\uff5c>",
)
_TO_RE = re.compile(r"\bto=([^\s<|]+)")
_CHAN_RE = re.compile(r"<\|channel\|>\s*([^\s<|]+)")
_STYLE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("muse", ("<atem:function_calls>",)),
    ("gemma", ("<|tool_call>",)),
    ("inkling", ("<|content_invoke_tool_json|>",)),
    ("deepseek", (f"<{DSML}",)),
    ("minimax", ("<minimax:tool_call>",)),
    ("kimi", ("<|tool_calls_section_begin|>",)),
    ("harmony", ("<|channel|>commentary", "<|call|>")),
    ("mistral", ("[TOOL_CALLS]",)),
    ("glm", ("<arg_key>",)),
    ("qwen", ("<tool_call>", "<function=")),
    ("json", ("<tool_call>",)),
)


def style_of(template: str) -> str:
    """The format that a chat template uses, from its marks. "plain" when there is none."""
    return next((n for n, ms in _STYLE_RULES if template and all(m in template for m in ms)), "plain")


def think_state(opened: str, open_tag: str, close_tag: str) -> str:
    """Where the model begins, from the end of what it was given."""
    at = opened.rfind(open_tag)
    if at != -1 and close_tag not in opened[at + len(open_tag) :]:
        return "thought"
    return "text" if close_tag in opened else "start"


def _think_loop(
    s: Stream,
    opened: str,
    *,
    open_think: str = "<think>",
    close_think: str = "</think>",
    call_mark: str = "",
    stop_marks: tuple[str, ...] = _STOPS,
    reopen_think: bool = False,
    think_call_nl: bool = True,
    handle_call: Callable[[Stream, TextBuf, str], Gen[bool]] | None = None,
) -> Gen[None]:
    """Shared thinking/text/call loop for tag- and mark-based formats."""
    state = think_state(opened, open_think, close_think)
    at_bol = state == "thought" and (opened.endswith("\n") or opened.endswith(open_think))
    while True:
        if state == "start":
            if not (yield from s.skip_ws()):
                return
            if (yield from s.peek_any((open_think,))) is not None:
                s.buf, state, at_bol = s.buf[len(open_think) :], "thought", True
            else:
                state = "text"
        elif state == "thought":
            if at_bol and call_mark and think_call_nl and handle_call is not None:
                at_bol = False
                if (yield from s.peek_any((call_mark,))) is not None:
                    s.buf = s.buf[len(call_mark) :]
                    if (yield from handle_call(s, s.thought, call_mark)):
                        state = "text"
                    continue
            cm = (f"\n{call_mark}" if think_call_nl else call_mark) if call_mark else ""
            if not (mark := (yield from s.scan_to((close_think,) + ((cm,) if cm else ()) + stop_marks, s.thought))):
                return
            if mark == close_think:
                s.thought.reset()
                state = "text"
            elif cm and mark == cm and handle_call is not None and (yield from handle_call(s, s.thought, mark)):
                state = "text"
        else:
            marks = ((open_think,) if reopen_think else ()) + ((call_mark,) if call_mark else ()) + stop_marks
            if not (mark := (yield from s.scan_to(marks, s.text))):
                return
            if reopen_think and mark == open_think:
                s.text.reset()
                state = "thought"
            elif call_mark and mark == call_mark and handle_call is not None:
                yield from handle_call(s, s.text, mark)


def _start_msg_loop(s: Stream, opened: str, style: str) -> Gen[None]:
    """Framed <|start|>...<|message|> loop for muse and harmony."""
    is_muse = style == "muse"
    ends = ("<|eom|>", "<|eot|>") if is_muse else ("<|end|>", "<|return|>", "<|call|>")
    mode, hdr_open, hdr_mod, tool_name = "idle", "", "", ""

    def apply_hdr(hdr: str) -> None:
        nonlocal mode, tool_name
        m = _TO_RE.search(hdr)
        if is_muse:
            mode = "thought" if (m and m.group(1) == "self") else "text"
        elif m:
            n = m.group(1)
            tool_name = (n[10:] if n.startswith("functions.") else n).strip()
            mode = "call" if tool_name else "text"
        else:
            ch = _CHAN_RE.search(hdr)
            mode = "thought" if (ch and ch.group(1) == "analysis") else "text"

    if (pos := opened.rfind("<|start|>")) != -1 and not any(m in (tail := opened[pos + 9 :]) for m in ends):
        if (mp := tail.find("<|message|>")) != -1:
            apply_hdr(tail[:mp])
        else:
            mode, hdr_open = "header", tail
    while True:
        if mode == "idle":
            if not (yield from s.skip_ws()):
                return
            if (tok := (yield from s.peek_any(("<|start|>",) + ends + (() if is_muse else ("<|channel|>",))))) is None:
                mode = "text"
            elif tok in ("<|start|>", "<|channel|>"):
                s.buf, hdr_open, hdr_mod, mode = s.buf[len(tok) :], "", tok, "header"
            else:
                s.buf = s.buf[len(tok) :]
        elif mode == "header":
            body, mark = yield from s.read_until_any(("<|message|>", "\n"))
            if mark == "<|message|>":
                s.buf = s.buf[11:]
                apply_hdr(hdr_open + hdr_mod + body)
                hdr_open = hdr_mod = ""
            elif mark == "\n":
                if hdr_mod:
                    s.push(s.text, hdr_mod)
                s.buf, hdr_open, hdr_mod, mode = body + s.buf, "", "", "text"
            else:
                if not s.cut and (hdr_mod or body):
                    s.push(s.text, hdr_mod + body)
                return
        elif mode == "call":
            if not (yield from s.skip_ws()):
                if not s.cut:
                    s.emit_arg(s.alloc_call(tool_name), "{}")
                return
            if s.buf[0] == "{":
                yield from RawJsonObj().stream(s, s.alloc_call(tool_name))
                mode = "idle"
            elif (d := (yield from s.peek_any(("<|call|>", "<|end|>")))) is not None:
                s.emit_arg(s.alloc_call(tool_name), "{}")
                s.buf, mode = s.buf[len(d) :], "idle"
            elif s.eof:
                if not s.cut:
                    s.emit_arg(s.alloc_call(tool_name), "{}")
                return
            else:
                mode = "text"
        else:
            target = s.thought if mode == "thought" else s.text
            extra = ("<atem:function_calls>",) if (is_muse and mode == "text") else ()
            if not (mark := (yield from s.scan_to(extra + ("<|start|>",) + ends, target))):
                return
            if mark == "<atem:function_calls>":
                yield from tag_call(s, s.text, mark, MUSE)
            else:
                target.reset()
                hdr_open, hdr_mod, mode = ("", "<|start|>", "header") if mark == "<|start|>" else ("", "", "idle")


def _inkling_loop(s: Stream, opened: str) -> Gen[None]:
    """Inkling: <|message_model|>[name]<|content_...|>body<|end_message|>."""
    m_mod, m_thk, m_txt, m_cal = (
        "<|message_model|>",
        "<|content_thinking|>",
        "<|content_text|>",
        "<|content_invoke_tool_json|>",
    )
    m_end, m_stp = "<|end_message|>", "<|content_model_end_sampling|>"
    all_m, hdr_m = (m_mod, m_thk, m_txt, m_cal, m_end, m_stp), (m_thk, m_txt, m_cal, m_end, m_stp)
    modes = {m_mod: "header", m_thk: "thought", m_txt: "text", m_cal: "call"}
    mode, pref = "idle", ""
    if (pos := opened.rfind(m_mod)) != -1 and m_end not in (tail := opened[pos + len(m_mod) :]) and m_stp not in tail:
        mode = next((modes[mark] for mark in (m_thk, m_txt, m_cal) if mark in tail), "header")
    while True:
        if mode == "idle":
            if not (yield from s.skip_ws()):
                return
            if (m := (yield from s.peek_any(all_m))) is None:
                mode = "text"
            else:
                s.buf, pref = s.buf[len(m) :], (m if m == m_cal else "")
                mode = modes.get(m, "idle")
        elif mode == "header":
            _, mark = yield from s.read_until_any(hdr_m)
            if not mark:
                return
            s.buf, pref = s.buf[len(mark) :], ""
            mode = modes.get(mark, "idle")
        elif mode == "call":
            ws = yield from s.collect_ws()
            if s.buf.startswith("{"):
                ok = yield from stream_json_envelope(s, s.text, pref + ws, "args")
                pref = ""
                if ok and not (s.eof and s.cut):
                    yield from s.eat_opt(m_end)
                mode = "idle" if ok else "text"
            else:
                if not (s.eof and s.cut):
                    s.push(s.text, pref)
                    s.buf = ws + s.buf
                pref, mode = "", "text"
                if s.eof:
                    return
        else:
            target = s.thought if mode == "thought" else s.text
            mark = yield from s.scan_to((m_end, m_stp, m_mod), target)
            target.reset()
            if not mark:
                return
            mode = "header" if mark == m_mod else "idle"


# How the formats differ that think between two marks and then speak or call.
_THINKERS: dict[str, dict[str, Any]] = {
    **{
        style: {"call_mark": tags.block_start, "handle_call": partial(tag_call, spec=tags)}
        for style, tags in (("qwen", QWEN), ("minimax", MINIMAX), ("deepseek", DEEPSEEK))
    },
    "glm": {"call_mark": "<tool_call>", "handle_call": glm_call},
    "json": {"call_mark": "<tool_call>", "handle_call": json_call},
    "kimi": {"call_mark": "<|tool_calls_section_begin|>", "handle_call": kimi_call},
    "mistral": {
        "open_think": "[THINK]",
        "close_think": "[/THINK]",
        "call_mark": "[TOOL_CALLS]",
        "stop_marks": (*_STOPS, "</s>"),
        "handle_call": mistral_call,
    },
    "gemma": {
        "open_think": "<|channel>thought",
        "close_think": "<channel|>",
        "call_mark": "<|tool_call>",
        "stop_marks": ("<turn|>", "<|eot|>"),
        "reopen_think": True,
        "think_call_nl": False,
        "handle_call": gemma_call,
    },
}


def end_thought(style: str) -> str:
    """Finish this thought and leave the model free to speak or call a tool."""
    if style == "muse":
        return "<|eom|><|start|>assistant"
    if style == "harmony":
        return "<|end|><|start|>assistant"
    if style == "inkling":
        return "<|end_message|><|message_model|>"
    return _THINKERS.get(style, {}).get("close_think", "\n</think>\n\n")


class Speech:
    """Tells apart what a model writes: thoughts, text, and calls with their arguments as JSON."""

    def __init__(self, style: str, tools: list[dict] | None, opened: str = "") -> None:
        """`opened` is the end of what the model was given, which may begin a thought already."""
        self._s = Stream(tools)
        self._done = self._ended = False
        if style in ("muse", "harmony"):
            self._gen = _start_msg_loop(self._s, opened, style)
        elif style == "inkling":
            self._gen = _inkling_loop(self._s, opened)
        else:
            self._gen = _think_loop(self._s, opened, **_THINKERS.get(style, {}))
        self._step()

    def feed(self, text: str) -> list[Event]:
        """The next piece of what the model writes. Gives back what is sure by now."""
        if self._ended or self._done or not text:
            return []
        self._s.buf += text
        return self._step()

    def end(self, cut: bool = False) -> list[Event]:
        """Nothing more comes. Open calls are closed, unless the model was `cut` short."""
        if self._ended:
            return []
        self._ended, self._s.eof, self._s.cut = True, True, cut
        out = self._step()
        self._s.thought.reset()
        self._s.text.reset()
        return out

    def _step(self) -> list[Event]:
        self._s.events.clear()
        if not self._done:
            try:
                next(self._gen)
            except StopIteration:
                self._done = True
        return list(self._s.events)
