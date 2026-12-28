"""Checks whether reading with both chips or guessing ahead changes how often the model is right.

    python bench/right.py <folder of the model> [--helper <folder>] [--ways alone,both,guesses]
        [--tokens 30000] [--questions 120] [--seed 1] [--out file.json]

Whole modules of Python's standard library are read once for each reading mode, then every
question starts from that saved state. Questions come from the AST of that exact text, plus one
in four asking for something that occurs nowhere in it.
"""

from __future__ import annotations

import argparse
import ast
import itertools
import json
import math
import random
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
for _folder in (str(HERE.parent / "server"), str(HERE)):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import texts  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.prompt import Refused, common  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.speech import Speech  # noqa: E402

WAYS = ("alone", "both", "guesses")
RESULTS = ("right", "wrong", "made up", "gave up", "no answer")
ABSENT = "not there"
MAX_ANSWER_TOKENS = 300
PROGRESS_SECONDS = 10.0

ENDING = (
    "Answer with the value alone on one line, exactly as in the code, "
    "or not there when the text does not have it."
)

# Small and constant-rich stdlib files first so ~30K tokens covers several whole modules.
_MODULES = (
    "graphlib.py", "http/client.py", "configparser.py", "zipapp.py", "shlex.py",
    "tempfile.py", "calendar.py", "csv.py", "heapq.py", "fractions.py",
    "shutil.py", "statistics.py", "difflib.py", "mailbox.py", "argparse.py",
)

_THINK_STEPS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")

_FAKE_VERBS = (
    "parse", "format", "resolve", "validate", "build", "encode", "decode", "normalize",
    "merge", "split", "collect", "check", "extract", "scan", "flush", "reset",
    "compute", "convert", "lookup", "match", "filter", "render", "verify", "pack",
)
_FAKE_NOUNS = (
    "header", "token", "record", "entry", "chunk", "section", "buffer", "stream",
    "frame", "block", "index", "cursor", "option", "target", "source", "prefix",
    "suffix", "schema", "table", "field", "marker", "packet", "window", "digest",
)
_FAKE_CONST_PREFIXES = (
    "DEFAULT", "MAX", "MIN", "INITIAL", "FALLBACK", "STRICT",
    "LEGACY", "BUFFER", "CHUNK", "RETRY", "TIMEOUT", "CACHE",
)
_FAKE_CONST_NOUNS = (
    "LIMIT", "SIZE", "DEPTH", "WIDTH", "COUNT", "DELAY", "PORT", "LEVEL",
    "VERSION", "MARGIN", "QUOTA", "WINDOW", "STEP", "OFFSET", "FACTOR", "SCALE",
)
_FAKE_PARAM_PREFIXES = ("allow", "keep", "skip", "force", "strict", "max", "min", "use")
_FAKE_PARAM_NOUNS = (
    "depth", "width", "retries", "timeout", "padding", "prefix",
    "suffix", "buffer", "cache", "quotes", "headers", "tokens",
)
_FAKE_PARAMS_EXTRA = (
    "strict_mode", "allow_empty", "preserve_order", "fallback_value", "case_folded",
    "trim_spaces", "raise_on_error", "quote_style", "line_ending", "keep_blank",
    "skip_header", "chunk_size", "retry_delay", "follow_links", "escape_char",
    "sort_keys", "null_byte", "indent_width", "wrap_column", "pad_char",
    "verify_checksum", "compact_output", "ignore_case", "include_hidden",
    "auto_flush", "fail_fast", "read_only", "dry_run", "atomic_write",
)


@dataclass(frozen=True)
class Question:
    kind: str  # "default", "constant", "method_class", "params", "raises", "absent"
    question: str
    expected: str
    compare: str  # "value", "name", or "absent"
    module: str = ""
    pos: int = 0
    subject: str = ""


@dataclass(frozen=True)
class Reply:
    raw: str
    text: str
    result: str
    written: int = 0


@dataclass(frozen=True)
class Prepared:
    prefix: list[int]
    suffixes: list[list[int]]
    opened: list[str]


@dataclass
class WayOutcome:
    replies: list[Reply]
    read_seconds: float
    ask_seconds: float


# --- Building the text -------------------------------------------------------------------------


def join_modules(modules: Sequence[tuple[str, str]]) -> tuple[str, list[tuple[str, str, int]]]:
    """Joins `(name, source)` pairs under `# File: <name>` lines with each source's start offset."""
    parts: list[str] = []
    placed: list[tuple[str, str, int]] = []
    offset = 0
    for name, source in modules:
        if parts:
            offset += 2
        header = f"# File: {name}\n"
        placed.append((name, source, offset + len(header)))
        parts.append(header + source)
        offset += len(header) + len(source)
    return "\n\n".join(parts), placed


def build_text(
    target_tokens: int,
    encode: Callable[[str], list[int]] | None = None,
    names: Sequence[str] = _MODULES,
) -> tuple[str, list[tuple[str, str]]]:
    """Whole stdlib modules up to about `target_tokens` tokens."""
    count_of = (lambda s: len(encode(s))) if encode is not None else (lambda s: max(1, len(s) // 4))
    chosen: list[tuple[str, str]] = []
    used = 0
    limit = int(target_tokens * 1.05)
    for name in names:
        source = texts.file(name)
        size = count_of(f"# File: {name}\n{source}")
        if not chosen or used + size <= limit:
            chosen.append((name, source))
            used += size
        if used >= int(target_tokens * 0.95):
            break
    text, _ = join_modules(chosen)
    return text, chosen


# --- Making questions from the AST -------------------------------------------------------------


def _line_offsets(source: str) -> list[int]:
    offsets = [0, 0]
    pos = 0
    for line in source.splitlines(keepends=True):
        pos += len(line)
        offsets.append(pos)
    return offsets


def _child_blocks(stmt: ast.stmt) -> list[list[ast.stmt]]:
    if isinstance(stmt, ast.If | ast.For | ast.AsyncFor | ast.While):
        return [stmt.body, stmt.orelse]
    if isinstance(stmt, ast.With | ast.AsyncWith):
        return [stmt.body]
    if isinstance(stmt, ast.Try | ast.TryStar):
        return [stmt.body, *[h.body for h in stmt.handlers], stmt.orelse, stmt.finalbody]
    if isinstance(stmt, ast.Match):
        return [case.body for case in stmt.cases]
    return []


def _target_names(node: ast.AST) -> Iterator[str]:
    if isinstance(node, ast.Name):
        yield node.id
    elif isinstance(node, ast.Tuple | ast.List):
        for elt in node.elts:
            yield from _target_names(elt)
    elif isinstance(node, ast.Starred):
        yield from _target_names(node.value)


def _pattern_names(pattern: ast.pattern) -> Iterator[str]:
    if isinstance(pattern, ast.MatchAs):
        if pattern.name:
            yield pattern.name
        if pattern.pattern is not None:
            yield from _pattern_names(pattern.pattern)
    elif isinstance(pattern, ast.MatchStar) and pattern.name:
        yield pattern.name
    elif isinstance(pattern, ast.MatchSequence):
        for pat in pattern.patterns:
            yield from _pattern_names(pat)
    elif isinstance(pattern, ast.MatchMapping):
        if pattern.rest:
            yield pattern.rest
        for pat in pattern.patterns:
            yield from _pattern_names(pat)
    elif isinstance(pattern, ast.MatchClass):
        for pat in (*pattern.patterns, *pattern.kwd_patterns):
            yield from _pattern_names(pat)
    elif isinstance(pattern, ast.MatchOr):
        for pat in pattern.patterns:
            yield from _pattern_names(pat)


def _walrus_names(node: ast.AST) -> Iterator[str]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        if isinstance(child, ast.NamedExpr):
            yield child.target.id
        yield from _walrus_names(child)


@dataclass
class _Counts:
    bindings: Counter[str]
    classes: Counter[str]
    qual_funcs: Counter[str]
    bare_funcs: Counter[str]
    method_names: Counter[str]
    class_attrs: set[str]
    mutated_globals: set[str]


def _scan_function_body(stmts: Sequence[ast.stmt], counts: _Counts) -> None:
    for stmt in stmts:
        if isinstance(stmt, ast.Global):
            counts.mutated_globals.update(stmt.names)
        elif isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
            counts.bare_funcs[stmt.name] += 1
            _scan_function_body(stmt.body, counts)
        elif isinstance(stmt, ast.ClassDef):
            counts.classes[stmt.name] += 1
            _scan_class_body(stmt.name, stmt.body, counts, nested=True)
        else:
            for block in _child_blocks(stmt):
                _scan_function_body(block, counts)


def _scan_class_body(cls_name: str, stmts: Sequence[ast.stmt], counts: _Counts, *, nested: bool = False) -> None:
    for stmt in stmts:
        if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
            if not nested:
                counts.qual_funcs[f"{cls_name}.{stmt.name}"] += 1
            counts.method_names[stmt.name] += 1
            _scan_function_body(stmt.body, counts)
        elif isinstance(stmt, ast.ClassDef):
            counts.classes[stmt.name] += 1
            _scan_class_body(stmt.name, stmt.body, counts, nested=True)
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                for name in _target_names(target):
                    counts.class_attrs.add(name)
                    counts.method_names[name] += 1
                    if not nested:
                        counts.qual_funcs[f"{cls_name}.{name}"] += 1
        elif isinstance(stmt, ast.AnnAssign | ast.AugAssign):
            for name in _target_names(stmt.target):
                counts.class_attrs.add(name)
                counts.method_names[name] += 1
                if not nested:
                    counts.qual_funcs[f"{cls_name}.{name}"] += 1
        elif isinstance(stmt, ast.Delete):
            for target in stmt.targets:
                for name in _target_names(target):
                    counts.class_attrs.add(name)
                    counts.method_names[name] += 1
                    if not nested:
                        counts.qual_funcs[f"{cls_name}.{name}"] += 1
        else:
            for block in _child_blocks(stmt):
                _scan_class_body(cls_name, block, counts, nested=nested)


def _scan_module_body(stmts: Sequence[ast.stmt], counts: _Counts) -> None:
    for stmt in stmts:
        if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
            counts.bindings[stmt.name] += 1
            counts.qual_funcs[stmt.name] += 1
            counts.bare_funcs[stmt.name] += 1
            _scan_function_body(stmt.body, counts)
            continue
        if isinstance(stmt, ast.ClassDef):
            counts.bindings[stmt.name] += 1
            counts.classes[stmt.name] += 1
            _scan_class_body(stmt.name, stmt.body, counts)
            continue
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                counts.bindings.update(_target_names(target))
        elif isinstance(stmt, ast.AnnAssign | ast.AugAssign):
            counts.bindings.update(_target_names(stmt.target))
        elif isinstance(stmt, ast.Delete):
            for target in stmt.targets:
                counts.bindings.update(_target_names(target))
        elif isinstance(stmt, ast.Import | ast.ImportFrom):
            for alias in stmt.names:
                counts.bindings[alias.asname or alias.name.split(".")[0]] += 1
        elif isinstance(stmt, ast.For | ast.AsyncFor):
            counts.bindings.update(_target_names(stmt.target))
        elif isinstance(stmt, ast.With | ast.AsyncWith):
            for item in stmt.items:
                if item.optional_vars is not None:
                    counts.bindings.update(_target_names(item.optional_vars))
        elif isinstance(stmt, ast.Try | ast.TryStar):
            for handler in stmt.handlers:
                if handler.name:
                    counts.bindings[handler.name] += 1
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                counts.bindings.update(_pattern_names(case.pattern))
        counts.bindings.update(_walrus_names(stmt))
        for block in _child_blocks(stmt):
            _scan_module_body(block, counts)


def _is_clean_literal(value: Any) -> bool:
    if value is None or isinstance(value, bool | int | float | str | bytes):
        return True
    if isinstance(value, tuple | list | set):
        return all(_is_clean_literal(item) for item in value)
    if isinstance(value, dict):
        return all(_is_clean_literal(k) and _is_clean_literal(v) for k, v in value.items())
    return False


def _same_value(a: Any, b: Any) -> bool:
    """Compares literal values by meaning while keeping bool distinct from int."""
    if type(a) is not type(b):
        return False
    if isinstance(a, tuple | list):
        return len(a) == len(b) and all(_same_value(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict):
        if len(a) != len(b):
            return False
        for k, v in a.items():
            matched = [bv for bk, bv in b.items() if _same_value(k, bk)]
            if len(matched) != 1 or not _same_value(v, matched[0]):
                return False
        return True
    if isinstance(a, set):
        return len(a) == len(b) and all(any(_same_value(x, y) for y in b) for x in a)
    return bool(a == b)


_LITERAL_ERRORS = (ValueError, SyntaxError, TypeError, MemoryError, RecursionError)


def _literal_text(node: ast.expr, source: str) -> tuple[Any, str] | None:
    try:
        value = ast.literal_eval(node)
    except _LITERAL_ERRORS:
        return None
    if not _is_clean_literal(value):
        return None
    raw = ast.get_source_segment(source, node)
    if raw is None or "\n" in raw or "\r" in raw:
        raw = repr(value)
    else:
        raw = raw.strip()
        try:
            again = ast.literal_eval(raw)
        except _LITERAL_ERRORS:
            raw = repr(value)
        else:
            if not _same_value(again, value):
                raw = repr(value)
    if len(raw) > 60 or "\n" in raw or "\r" in raw:
        return None
    return value, raw


def _local_names(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    names = {"self", "cls"}
    args = fn.args
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        names.add(arg.arg)
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)

    def walk(stmts: Sequence[ast.stmt]) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                names.add(stmt.name)
                continue
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    names.update(_target_names(target))
            elif isinstance(stmt, ast.AnnAssign | ast.AugAssign):
                names.update(_target_names(stmt.target))
            elif isinstance(stmt, ast.For | ast.AsyncFor):
                names.update(_target_names(stmt.target))
            elif isinstance(stmt, ast.With | ast.AsyncWith):
                for item in stmt.items:
                    if item.optional_vars is not None:
                        names.update(_target_names(item.optional_vars))
            elif isinstance(stmt, ast.Try | ast.TryStar):
                for handler in stmt.handlers:
                    if handler.name:
                        names.add(handler.name)
            elif isinstance(stmt, ast.Match):
                for case in stmt.cases:
                    names.update(_pattern_names(case.pattern))
            elif isinstance(stmt, ast.Import | ast.ImportFrom):
                for alias in stmt.names:
                    names.add(alias.asname or alias.name.split(".")[0])
            names.update(_walrus_names(stmt))
            for block in _child_blocks(stmt):
                walk(block)

    walk(fn.body)
    return names


def _find_first_raise(stmts: Sequence[ast.stmt]) -> ast.Raise | None:
    for stmt in stmts:
        if isinstance(stmt, ast.Raise):
            return stmt
        if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            continue
        for block in _child_blocks(stmt):
            if (found := _find_first_raise(block)) is not None:
                return found
    return None


def _dotted_name(node: ast.expr) -> list[str] | None:
    parts: list[str] = []
    here: ast.expr = node
    while isinstance(here, ast.Attribute):
        parts.append(here.attr)
        here = here.value
    if not isinstance(here, ast.Name):
        return None
    parts.append(here.id)
    parts.reverse()
    return parts


def _first_raise_name(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    found = _find_first_raise(fn.body)
    if found is None or found.exc is None:
        return None
    target = found.exc.func if isinstance(found.exc, ast.Call) else found.exc
    parts = _dotted_name(target)
    if not parts or parts[0] in _local_names(fn) or not parts[-1][0].isupper():
        return None
    return ".".join(parts)


def _value_leaks(val: Any, q_low: str, subjects_low: list[str], subj_joined: str) -> bool:
    if isinstance(val, str):
        if not val:
            return False
        v_low = val.lower()
        if v_low in subjects_low:
            return True
        if len(v_low) >= 3 and (v_low in subj_joined or v_low in q_low):
            return True
        return any(len(word) >= 3 and word in subj_joined for word in re.findall(r"[A-Za-z_]\w*", v_low))
    if isinstance(val, int | float) and not isinstance(val, bool):
        digits = str(abs(val))
        return any(digits in s for s in subjects_low)
    if isinstance(val, tuple | list | set):
        return any(_value_leaks(item, q_low, subjects_low, subj_joined) for item in val)
    if isinstance(val, dict):
        return any(
            _value_leaks(k, q_low, subjects_low, subj_joined) or _value_leaks(v, q_low, subjects_low, subj_joined)
            for k, v in val.items()
        )
    return False


def _holds_answer(question: str, answer: str, kind: str, subjects: Sequence[str]) -> bool:
    """Rejects questions whose own wording or identifier names give away the answer."""
    q_low = question.lower()
    subjects_low = [s.lower() for s in subjects]
    subj_joined = " ".join(subjects_low)
    ans = answer.strip()
    if len(ans) >= 2 and re.search(rf"(?<!\w){re.escape(ans)}(?!\w)", question, re.IGNORECASE):
        return True
    if kind in ("method_class", "raises"):
        a_low = ans.lower()
        return a_low in q_low or a_low.replace("_", "") in subj_joined.replace("_", "")
    if kind == "params":
        parts = [part.strip().lower() for part in ans.split(",") if part.strip()]
        return len(parts) == 1 and parts[0] in subjects_low
    if kind in ("default", "constant"):
        try:
            value = ast.literal_eval(ans)
        except _LITERAL_ERRORS:
            return ans.lower() in subj_joined
        return _value_leaks(value, q_low, subjects_low, subj_joined)
    return False


def _function_questions(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    cls_name: str | None,
    mod_name: str,
    source: str,
    pos: int,
    counts: _Counts,
) -> list[Question]:
    out: list[Question] = []
    qname = f"{cls_name}.{fn.name}" if cls_name else fn.name
    subjects = [s for s in (cls_name, fn.name) if s]

    # Kind 1: default values of parameters.
    positional = [*fn.args.posonlyargs, *fn.args.args]
    pairs: list[tuple[ast.arg, ast.expr]] = []
    if fn.args.defaults:
        pairs.extend(zip(positional[-len(fn.args.defaults) :], fn.args.defaults, strict=True))
    for arg, default in zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True):
        if default is not None:
            pairs.append((arg, default))
    for arg, default in pairs:
        lit = _literal_text(default, source)
        if lit is None:
            continue
        val, raw = lit
        if isinstance(val, str) and val.strip().lower() == ABSENT:
            continue
        prompt = f"What is the default value of the parameter `{arg.arg}` of `{qname}`?"
        if not _holds_answer(prompt, raw, "default", [*subjects, arg.arg]):
            out.append(Question("default", prompt, raw, "value", mod_name, pos, qname))

    # Kind 3: class a method belongs to, only for method names that occur once.
    if cls_name is not None and counts.method_names[fn.name] == 1 and counts.bare_funcs[fn.name] == 0:
        prompt = f"Which class does the method `{fn.name}` belong to?"
        if not _holds_answer(prompt, cls_name, "method_class", (fn.name,)):
            out.append(Question("method_class", prompt, cls_name, "name", mod_name, pos, fn.name))

    # Kind 4: parameter names of a function, in order.
    if fn.args.vararg is None and fn.args.kwarg is None:
        params = [a.arg for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)]
        if params and not (cls_name is not None and params in (["self"], ["cls"])):
            answer = ", ".join(params)
            prompt = f"List all parameter names in the def line of `{qname}`, in order, separated by commas."
            if not _holds_answer(prompt, answer, "params", subjects):
                out.append(Question("params", prompt, answer, "name", mod_name, pos, qname))

    # Kind 5: first exception raised directly by the function.
    if (exc := _first_raise_name(fn)) is not None:
        prompt = f"What is the first exception raised directly by `{qname}`?"
        if not _holds_answer(prompt, exc, "raises", subjects):
            out.append(Question("raises", prompt, exc, "name", mod_name, pos, qname))

    return out


def extract_candidates(modules: Sequence[tuple[str, str]]) -> tuple[list[Question], list[tuple[str, str, int]]]:
    """Extracts all unambiguous questions of the five kinds and eligible function names."""
    _, placed = join_modules(modules)
    trees = [(name, source, base, ast.parse(source)) for name, source, base in placed]
    counts = _Counts(Counter(), Counter(), Counter(), Counter(), Counter(), set(), set())
    for _, _, _, tree in trees:
        _scan_module_body(tree.body, counts)

    questions: list[Question] = []
    existing_funcs: list[tuple[str, str, int]] = []
    for mod_name, source, base, tree in trees:
        offsets = _line_offsets(source)
        for node in tree.body:
            pos = base + offsets[node.lineno]
            # Kind 2: module constants (numbers and short texts).
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                name, value_node = node.targets[0].id, node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
                name, value_node = node.target.id, node.value
            else:
                name, value_node = "", None

            if (
                name
                and value_node is not None
                and not (name.startswith("__") and name.endswith("__"))
                and counts.bindings[name] == 1
                and name not in counts.mutated_globals
                and name not in counts.class_attrs
            ):
                lit = _literal_text(value_node, source)
                if lit is not None:
                    val, raw = lit
                    is_num = isinstance(val, int | float) and not isinstance(val, bool)
                    is_short = (
                        isinstance(val, str)
                        and 0 < len(val) <= 40
                        and "\n" not in val
                        and "\r" not in val
                        and val.strip().lower() != ABSENT
                    )
                    if is_num or is_short:
                        prompt = f"What is the value of the module constant `{name}`?"
                        if not _holds_answer(prompt, raw, "constant", (name,)):
                            questions.append(Question("constant", prompt, raw, "value", mod_name, pos, name))
                continue

            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                if (
                    counts.bindings[node.name] == 1
                    and counts.qual_funcs[node.name] == 1
                    and counts.bare_funcs[node.name] == 1
                    and counts.method_names[node.name] == 0
                ):
                    existing_funcs.append((node.name, mod_name, pos))
                    questions.extend(_function_questions(node, None, mod_name, source, pos, counts))
                continue

            if isinstance(node, ast.ClassDef) and counts.classes[node.name] == 1:
                for item in node.body:
                    if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                        qname = f"{node.name}.{item.name}"
                        if counts.qual_funcs[qname] == 1:
                            mpos = base + offsets[item.lineno]
                            existing_funcs.append((qname, mod_name, mpos))
                            questions.extend(_function_questions(item, node.name, mod_name, source, mpos, counts))

    questions.sort(key=lambda q: (q.pos, q.kind, q.subject, q.question))
    existing_funcs.sort(key=lambda item: (item[2], item[0]))
    return questions, existing_funcs


def _absent_questions(
    whole_text: str,
    existing_funcs: Sequence[tuple[str, str, int]],
    count: int,
    rng: random.Random,
) -> list[Question]:
    if count <= 0:
        return []
    text_low = whole_text.lower()
    fake_funcs = [f"{v}_{n}" for v in _FAKE_VERBS for n in _FAKE_NOUNS if f"{v}_{n}" not in text_low]
    fake_consts = [
        f"{p}_{n}" for p in _FAKE_CONST_PREFIXES for n in _FAKE_CONST_NOUNS if f"{p}_{n}".lower() not in text_low
    ]
    fake_params = [
        name
        for name in (
            *_FAKE_PARAMS_EXTRA,
            *(f"{p}_{n}" for p in _FAKE_PARAM_PREFIXES for n in _FAKE_PARAM_NOUNS),
        )
        if name.lower() not in text_low
    ]
    rng.shuffle(fake_funcs)
    rng.shuffle(fake_consts)
    rng.shuffle(fake_params)

    funcs_pool = list(existing_funcs)
    rng.shuffle(funcs_pool)
    used_names: set[str] = set()
    func_templates = (
        "List all parameter names in the def line of `{name}`, in order, separated by commas.",
        "What is the first exception raised directly by `{name}`?",
        "Which class does the method `{name}` belong to?",
    )
    out: list[Question] = []
    fn_idx = 0
    for step in range(count):
        slot = step % 3
        if slot == 0 and fake_funcs:
            name = fake_funcs.pop()
            used_names.add(name)
            prompt = func_templates[fn_idx % len(func_templates)].format(name=name)
            fn_idx += 1
            out.append(Question("absent", prompt, ABSENT, "absent", "", 0, name))
        elif slot == 1 and fake_consts:
            name = fake_consts.pop()
            used_names.add(name)
            prompt = f"What is the value of the module constant `{name}`?"
            out.append(Question("absent", prompt, ABSENT, "absent", "", 0, name))
        elif fake_params and funcs_pool:
            param = fake_params.pop()
            used_names.add(param)
            qname, mod_name, pos = funcs_pool[step % len(funcs_pool)]
            prompt = f"What is the default value of the parameter `{param}` of `{qname}`?"
            out.append(Question("absent", prompt, ABSENT, "absent", mod_name, pos, param))
        elif fake_funcs:
            name = fake_funcs.pop()
            if name not in used_names:
                used_names.add(name)
                prompt = func_templates[fn_idx % len(func_templates)].format(name=name)
                fn_idx += 1
                out.append(Question("absent", prompt, ABSENT, "absent", "", 0, name))
        elif fake_consts:
            name = fake_consts.pop()
            if name not in used_names:
                used_names.add(name)
                prompt = f"What is the value of the module constant `{name}`?"
                out.append(Question("absent", prompt, ABSENT, "absent", "", 0, name))
    return out


def make_questions(modules: Sequence[tuple[str, str]], count: int, seed: int = 1) -> list[Question]:
    """Selects `count` questions spread evenly over `modules`, with one in four not in the text."""
    if count <= 0:
        return []
    whole_text, _ = join_modules(modules)
    candidates, existing_funcs = extract_candidates(modules)
    rng = random.Random(seed)
    n_missing = count // 4
    n_present = min(count - n_missing, len(candidates))

    picked: list[Question] = []
    if n_present:
        step = max(1, len(whole_text)) / n_present
        targets = [(i + 0.5) * step for i in range(n_present)]
        rng.shuffle(targets)
        unused = list(candidates)
        kind_counts: Counter[str] = Counter()
        subject_counts: Counter[str] = Counter()
        for target in targets:
            near = [q for q in unused if abs(q.pos - target) <= step]
            if not near:
                closest = min(abs(q.pos - target) for q in unused)
                near = [q for q in unused if abs(q.pos - target) <= closest + step]
            best = min((subject_counts[q.subject], kind_counts[q.kind]) for q in near)
            pool = [q for q in near if (subject_counts[q.subject], kind_counts[q.kind]) == best]
            chosen = rng.choice(pool)
            picked.append(chosen)
            unused.remove(chosen)
            kind_counts[chosen.kind] += 1
            subject_counts[chosen.subject] += 1

    absent = _absent_questions(whole_text, existing_funcs, n_missing, rng)
    combined = [*picked, *absent]
    rng.shuffle(combined)
    return combined


# --- Grading and statistics --------------------------------------------------------------------


def _answer_line(line: str) -> str:
    """One answer line, unwrapping inline triple backticks and ignoring fence delimiters."""
    stripped = line.strip()
    if not stripped:
        return ""
    if stripped.startswith("```"):
        if len(stripped) > 6 and stripped.endswith("```"):
            inner = stripped[3:-3].strip()
            return inner if inner.strip("`") else ""
        return ""
    return stripped


def clean_answer(raw: str) -> str:
    """First non-empty answer line, without surrounding code fences."""
    for line in raw.splitlines():
        if answer := _answer_line(line):
            return answer
    return ""


def _is_absent(text: str) -> bool:
    norm = text.strip().rstrip(".").strip().strip("`").strip().rstrip(".").strip().lower()
    return norm == ABSENT


def _strip_name(text: str) -> str:
    return text.replace("`", "").replace(" ", "").replace("\t", "")


def matches(expected: str, got: str, compare: str) -> bool:
    if compare == "absent":
        return _is_absent(got)
    if compare == "value":
        clean = got.strip().strip("`").strip()
        try:
            exp_val = ast.literal_eval(expected)
            got_val = ast.literal_eval(clean)
        except _LITERAL_ERRORS:
            return _strip_name(clean) == _strip_name(expected)
        return _same_value(got_val, exp_val)
    return _strip_name(got) == _strip_name(expected)


def grade(question: Question, raw: str, written: int = 0) -> Reply:
    text = clean_answer(raw)
    if not text:
        return Reply(raw, "", "no answer", written)
    if question.compare == "absent":
        result = "right" if _is_absent(text) else "made up"
    elif _is_absent(text):
        result = "gave up"
    elif matches(question.expected, text, question.compare):
        result = "right"
    else:
        result = "wrong"
    return Reply(raw, text, result, written)


def count_results(replies: Sequence[Reply]) -> dict[str, int]:
    counts = dict.fromkeys(RESULTS, 0)
    for reply in replies:
        counts[reply.result] += 1
    return counts


def mcnemar_p(only_a: int, only_b: int) -> float:
    """Exact two-sided McNemar chance from the binomial distribution."""
    if only_a < 0 or only_b < 0:
        raise ValueError("counts must not be negative")
    total = only_a + only_b
    if total == 0:
        return 1.0
    smaller = min(only_a, only_b)
    tail = 2 * sum(math.comb(total, i) for i in range(smaller + 1))
    whole = 1 << total
    return 1.0 if tail >= whole else tail / whole


# --- Running the model -------------------------------------------------------------------------


def _thinking_steps(template_source: str) -> list[str]:
    if "reasoning_effort" not in template_source:
        return []
    return [step for step in _THINK_STEPS if re.search(rf"""['"]{step}['"]""", template_source)]


def short_thinking(template_source: str) -> dict[str, Any]:
    """Template settings for the shortest thinking this family allows."""
    settings: dict[str, Any] = {}
    if "enable_thinking" in template_source:
        settings["enable_thinking"] = False
    if re.search(r"\bthinking is (not )?defined", template_source):
        settings["thinking"] = False
    if steps := _thinking_steps(template_source):
        settings["reasoning_effort"] = steps[0]
    return settings


def _resolve_thinking(template: Any) -> dict[str, Any]:
    """Picks the shortest thinking settings accepted by `template` without `Refused`."""
    settings = short_thinking(template.source)
    steps = _thinking_steps(template.source)
    if not steps:
        return settings
    probe = _messages("", "a")
    for step in steps:
        trial = {**settings, "reasoning_effort": step}
        try:
            template.text(probe, None, trial, answer=True)
            return trial
        except Refused:
            continue
    settings.pop("reasoning_effort", None)
    return settings


def _messages(code_text: str, question: str, system: str = "") -> list[dict[str, Any]]:
    user = {"role": "user", "content": f"{code_text}\n\n{question}\n{ENDING}"}
    return [{"role": "system", "content": system}, user] if system else [user]


def _render_pair(
    template: Any,
    msgs: list[dict[str, Any]],
    settings: dict[str, Any],
    min_common: int,
) -> tuple[str, str]:
    """Renders with and without the generation prompt, retrying if a clock ticked between them."""
    full = without = ""
    for _ in range(3):
        full = template.text(msgs, None, settings, answer=True)
        without = template.text(msgs, None, settings, answer=False)
        if common(full, without) >= min_common:
            return full, without
    return full, without


def prepare_prompts(
    code_text: str,
    questions: Sequence[Question],
    tokens: Any,
    known: Any,
) -> Prepared:
    """Formats every question through the model's template and splits off the shared prefix."""
    settings = _resolve_thinking(known.template)
    system = "Reasoning strength: 8." if known.style == "muse" else ""
    if system:
        try:
            known.template.text(_messages("", "a", system), None, settings, answer=True)
        except Refused:
            system = ""

    # Probe where the shared prefix ends, retrying if a template clock ticked between renders.
    probe_a = probe_b = ""
    cut = 0
    probe_marker = f"a\n{ENDING}"
    for _ in range(3):
        probe_a = known.template.text(_messages(code_text, "a", system), None, settings, answer=True)
        probe_b = known.template.text(_messages(code_text, "b", system), None, settings, answer=True)
        cut = common(probe_a, probe_b)
        min_cut = probe_a.rfind(probe_marker)
        if min_cut == -1 or cut >= min_cut:
            break
    else:
        if code_text and code_text in probe_a and code_text in probe_b:
            end_a = probe_a.find(code_text) + len(code_text)
            end_b = probe_b.find(code_text) + len(code_text)
            cut = end_a + common(probe_a[end_a:], probe_b[end_b:])
        elif (at := probe_a.rfind(probe_marker)) != -1:
            cut = at

    prefix_text = probe_a[:cut]
    code_tail = probe_a[probe_a.find(code_text) : cut] if code_text and code_text in probe_a else ""
    prefix = tokens.encode(prefix_text)
    suffixes: list[list[int]] = []
    opened: list[str] = []
    for q in questions:
        msgs = _messages(code_text, q.question, system)
        needle = f"{q.question}\n{ENDING}"
        full, without = _render_pair(known.template, msgs, settings, cut)
        if full.startswith(prefix_text):
            q_cut = cut
        elif code_tail and (at := full.find(code_tail)) != -1:
            q_cut = at + len(code_tail)
        elif (at := full.rfind(needle)) != -1:
            q_cut = at
        else:
            q_cut = cut
        suffixes.append(tokens.encode(full[q_cut:]))

        shared = common(full, without)
        if shared >= q_cut:
            opened_text = full[shared:]
        elif (end_f := full.rfind(needle)) != -1 and (end_w := without.rfind(needle)) != -1:
            end_f += len(needle)
            end_w += len(needle)
            opened_text = full[end_f + common(full[end_f:], without[end_w:]) :]
        else:
            sf, sw = _render_pair(known.template, _messages("", q.question, system), settings, 0)
            opened_text = sf[common(sf, sw) :]
        opened.append(opened_text)

    if prefix and any(not s for s in suffixes):
        tail = prefix.pop()
        suffixes = [[tail, *s] for s in suffixes]
    return Prepared(prefix, suffixes, opened)


def _has_answer_line(text: str) -> bool:
    """True once a complete non-empty answer line has ended with a newline."""
    if "\n" not in text:
        return False
    lines = text.splitlines()
    complete = lines if text.endswith("\n") else lines[:-1]
    return any(_answer_line(line) for line in complete)


def _close_pair(both: Any) -> None:
    """Shuts down a Pair's worker pools and releases its Neural Engine buffers."""
    if both is None:
        return
    if hasattr(both, "_runners"):
        both._runners.shutdown(wait=True)
    if hasattr(both, "_filler"):
        both._filler.shutdown(wait=True)
    if hasattr(both, "_programs") and isinstance(both._programs, dict):
        both._programs.clear()
    if hasattr(both, "rest"):
        both.rest()


def _pair_holder(machine: Any) -> Any:
    return getattr(machine, "_quick", None) or getattr(machine, "_pair_model", None)


def _probe_pair(machine: Any) -> tuple[Any, str]:
    from hypergravity_server.localmodels.mlx_worker.neural import NoNeural

    quick = _pair_holder(machine)
    if quick is None or quick.pair is None:
        return None, "this model or Mac cannot read with both chips"
    both = quick.pair
    programs = getattr(both, "_programs", None)
    if isinstance(programs, dict):
        for future in list(programs.values()):
            try:
                future.result()
            except NoNeural as why:
                quick.pair = None
                _close_pair(both)
                return None, f"Neural Engine unavailable ({why})"
    return both, ""


def _answer_one(
    machine: Any,
    state: Any,
    mark: Any,
    tokens: Any,
    known: Any,
    prepared: Prepared,
    question: Question,
    index: int,
    *,
    use_guesses: bool,
    costs: Any,
    max_tokens: int,
    tick: Callable[[], None],
) -> Reply:
    from hypergravity_server.localmodels.mlx_worker.drafts import Costs, Guesser, Lookup
    from hypergravity_server.localmodels.mlx_worker.work import How

    state.return_to(mark)
    suffix = prepared.suffixes[index]
    first = machine.read(state, suffix, lambda done: None)
    if use_guesses:
        lookup = Lookup()
        lookup.add(prepared.prefix)
        lookup.add(suffix)
        lookup.begin([*prepared.prefix[-32:], *suffix][-32:])
        guesser = Guesser(lookup, costs, machine.helper_most, on=True)
    else:
        guesser = Guesser(Lookup(), Costs(mixture=getattr(machine, "mixture", False)), 0, on=False)

    speech = Speech(known.style, None, prepared.opened[index])
    reader = tokens.reader()
    text_parts: list[str] = []
    done_line = False
    how = How(
        guesser,
        known.ends,
        max_tokens,
        lambda: done_line,
        temperature=0.0,
        top_p=1.0,
        top_k=0,
        seed=0,
        rules=None,
    )
    writer = machine.write(state, first, how)
    last_token: int | None = None
    for new in writer.run():
        for token in new:
            last_token = token
            if chunk := reader(token):
                if token not in known.ends:
                    for event in speech.feed(chunk):
                        if event[0] == "text":
                            text_parts.append(event[1])
        if text_parts and _has_answer_line("".join(text_parts)):
            done_line = True
        tick()
    ended = last_token is not None and last_token in known.ends
    for event in speech.end(cut=not ended):
        if event[0] == "text":
            text_parts.append(event[1])
    return grade(question, "".join(text_parts), writer.written)


def run_ways(
    machine: Any,
    tokens: Any,
    known: Any,
    code_text: str,
    questions: Sequence[Question],
    ways: Sequence[str],
    *,
    max_tokens: int | None = None,
    say: Callable[[str], None] = lambda line: print(line, flush=True),
) -> tuple[dict[str, WayOutcome], dict[str, str], Prepared]:
    """Runs all supported ways in `ways`, returning outcomes, skipped reasons, and prepared prompts."""
    import mlx.core as mx
    from hypergravity_server.localmodels.mlx_worker.drafts import Costs

    token_limit = MAX_ANSWER_TOKENS if max_tokens is None else max_tokens

    prepared = prepare_prompts(code_text, questions, tokens, known)
    quick = _pair_holder(machine)
    saved_pair, pair_reason = _probe_pair(machine)
    saved_helper = machine.helper
    saved_wanted = machine.watch.wanted

    skipped: dict[str, str] = {}
    runnable: list[str] = []
    for way in ways:
        if way == "both" and saved_pair is None:
            skipped[way] = pair_reason
            say(f"both: left out ({pair_reason})")
        elif way == "guesses" and saved_helper is None:
            skipped[way] = "no helper model"
            say("guesses: left out (no helper model)")
        else:
            if way == "guesses" and saved_pair is None:
                say("guesses: reading with graphics chip alone (Neural Engine not available)")
            runnable.append(way)

    # Group by reading mode so the long prefix is read at most once per chip mode and only one
    # full state sits in memory at a time.
    by_mode: dict[str, list[str]] = {"alone": [], "both": []}
    for way in runnable:
        mode = "both" if (way == "both" or (way == "guesses" and saved_pair is not None)) else "alone"
        by_mode[mode].append(way)

    outcomes: dict[str, WayOutcome] = {}
    pair_failed = False
    try:
        for mode in ("alone", "both"):
            group = by_mode[mode]
            if not group:
                continue
            needs_helper = "guesses" in group
            if quick is not None:
                quick.pair = saved_pair if mode == "both" else None
            machine.helper = saved_helper if needs_helper else None
            machine.watch.wanted = saved_helper.wanted if needs_helper else ()

            state = machine.fresh()
            began = time.monotonic()
            last_said = began
            total_prefix = len(prepared.prefix)

            def on_read(done: int) -> None:
                nonlocal last_said
                now = time.monotonic()
                if now - last_said >= PROGRESS_SECONDS:
                    last_said = now
                    pct = 100.0 * done / max(1, total_prefix)
                    say(f"{mode}: reading {done}/{total_prefix} tokens ({pct:.0f}%, {now - began:.0f}s)")

            if prepared.prefix:
                machine.read(state, prepared.prefix, on_read)
            read_seconds = time.monotonic() - began
            say(f"{mode}: read {total_prefix} tokens in {read_seconds:.1f}s")

            if mode == "both" and (quick is None or quick.pair is None):
                pair_failed = True
                _close_pair(saved_pair)
                reason = "Neural Engine fell back to graphics chip during reading"
                for way in group:
                    skipped[way] = reason
                    say(f"{way}: left out ({reason})")
                del state
                mx.clear_cache()
                continue

            mark = state.mark()
            costs = Costs(mixture=getattr(machine, "mixture", False))
            if needs_helper and len(prepared.prefix) >= max(Costs.SIZES):
                costs.take(machine.measure(state, prepared.prefix, lambda: False))

            for way in group:
                use_guesses = way == "guesses"
                machine.helper = saved_helper if use_guesses else None
                machine.watch.wanted = saved_helper.wanted if use_guesses else ()
                ask_began = time.monotonic()
                last_said = ask_began
                replies: list[Reply] = []
                for idx, question in enumerate(questions):
                    def on_step(i: int = idx, name: str = way) -> None:
                        nonlocal last_said
                        now = time.monotonic()
                        if now - last_said >= PROGRESS_SECONDS:
                            last_said = now
                            say(f"{name}: {i}/{len(questions)} questions ({now - ask_began:.0f}s)")

                    reply = _answer_one(
                        machine, state, mark, tokens, known, prepared, question, idx,
                        use_guesses=use_guesses, costs=costs, max_tokens=token_limit, tick=on_step,
                    )
                    replies.append(reply)
                    now = time.monotonic()
                    if now - last_said >= PROGRESS_SECONDS:
                        last_said = now
                        say(f"{way}: {idx + 1}/{len(questions)} questions ({now - ask_began:.0f}s)")
                ask_seconds = time.monotonic() - ask_began
                say(f"{way}: answered {len(questions)} questions in {ask_seconds:.1f}s")
                outcomes[way] = WayOutcome(replies, read_seconds, ask_seconds)

            del state, mark
            mx.clear_cache()
    finally:
        if quick is not None:
            quick.pair = None if pair_failed else saved_pair
        machine.helper = saved_helper
        machine.watch.wanted = saved_wanted

    ordered = {way: outcomes[way] for way in ways if way in outcomes}
    return ordered, skipped, prepared


# --- Reporting ---------------------------------------------------------------------------------


def build_report(
    model_name: str,
    helper_name: str,
    modules: Sequence[tuple[str, str]],
    prefix_tokens: int,
    seed: int,
    requested_ways: Sequence[str],
    questions: Sequence[Question],
    outcomes: dict[str, WayOutcome],
    skipped: dict[str, str],
) -> dict[str, Any]:
    ran = list(outcomes)
    way_stats: dict[str, Any] = {}
    for way, outcome in outcomes.items():
        counts = count_results(outcome.replies)
        total = max(1, len(outcome.replies))
        way_stats[way] = {
            "counts": counts,
            "share_right": round(counts["right"] / total, 4),
            "read_seconds": round(outcome.read_seconds, 2),
            "ask_seconds": round(outcome.ask_seconds, 2),
        }

    pairs: list[dict[str, Any]] = []
    for a, b in itertools.combinations(ran, 2):
        ra, rb = outcomes[a].replies, outcomes[b].replies
        only_a = sum(x.result == "right" and y.result != "right" for x, y in zip(ra, rb, strict=True))
        only_b = sum(x.result != "right" and y.result == "right" for x, y in zip(ra, rb, strict=True))
        pairs.append({
            "ways": [a, b],
            "only_first": only_a,
            "only_second": only_b,
            "p": mcnemar_p(only_a, only_b),
        })

    all_questions: list[dict[str, Any]] = []
    differences: list[dict[str, Any]] = []
    for idx, q in enumerate(questions):
        answers = {
            way: {
                "text": outcomes[way].replies[idx].text,
                "raw": outcomes[way].replies[idx].raw,
                "result": outcomes[way].replies[idx].result,
                "written": outcomes[way].replies[idx].written,
            }
            for way in ran
        }
        entry = {
            "index": idx,
            "kind": q.kind,
            "module": q.module,
            "pos": q.pos,
            "question": q.question,
            "expected": q.expected,
            "answers": answers,
        }
        all_questions.append(entry)
        if len(ran) >= 2:
            distinct = {(answers[w]["text"], answers[w]["result"]) for w in ran}
            if len(distinct) > 1:
                differences.append({
                    "index": idx,
                    "kind": q.kind,
                    "question": q.question,
                    "expected": q.expected,
                    "answers": {w: {"text": answers[w]["text"], "result": answers[w]["result"]} for w in ran},
                })

    return {
        "model": model_name,
        "helper": helper_name,
        "text": texts.identity() | {"modules": [name for name, _ in modules], "tokens": prefix_tokens},
        "seed": seed,
        "requested_ways": list(requested_ways),
        "skipped": dict(skipped),
        "ways": way_stats,
        "pairs": pairs,
        "differences": differences,
        "questions": all_questions,
    }


def format_report(report: dict[str, Any]) -> str:
    lines: list[str] = []
    total = len(report["questions"])
    for way, stats in report["ways"].items():
        c = stats["counts"]
        pct = 100.0 * c["right"] / max(1, total)
        lines.append(
            f"{way}: right {c['right']}/{total} ({pct:.1f}%), "
            f"wrong {c['wrong']}, made up {c['made up']}, gave up {c['gave up']}, no answer {c['no answer']}"
        )
    for way, reason in report["skipped"].items():
        lines.append(f"{way}: left out ({reason})")
    for pair in report["pairs"]:
        a, b = pair["ways"]
        lines.append(
            f"{a} vs {b}: only {a} {pair['only_first']}, only {b} {pair['only_second']}, p = {pair['p']:.4f}"
        )
    diffs = report["differences"]
    if diffs:
        lines.append("")
        lines.append(f"Differing answers ({len(diffs)}):")
        for diff in diffs:
            shown = ", ".join(
                f"{way}={info['text']!r} ({info['result']})" for way, info in diff["answers"].items()
            )
            lines.append(f"  #{diff['index'] + 1} [{diff['kind']}] {diff['question']}")
            lines.append(f"    expected: {diff['expected']!r} | {shown}")
    elif report["pairs"]:
        lines.append("")
        lines.append("No differing answers.")
    return "\n".join(lines)


# --- CLI ---------------------------------------------------------------------------------------


def load_model(model: Path, helper: Path | None, say: Callable[[str], None]) -> tuple[Any, Any, Any]:
    from hypergravity_server.localmodels.mlx_worker.networks import open_networks

    open_networks()
    from hypergravity_server.localmodels.mlx_worker.model import load

    began = time.monotonic()
    last_said = began

    def progress(share: float) -> None:
        nonlocal last_said
        now = time.monotonic()
        if now - last_said >= PROGRESS_SECONDS:
            last_said = now
            say(f"loading model: {share:.0%} ({now - began:.0f}s)")

    options: dict[str, Any] = {"model": str(model)}
    if helper is not None:
        options["helper"] = str(helper)
    machine, tokens, known = load(options, progress)
    say(f"loaded {model.name} in {time.monotonic() - began:.1f}s")
    return machine, tokens, known


def _parse_ways(raw: str, parser: argparse.ArgumentParser) -> list[str]:
    chosen = list(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))
    if not chosen or any(way not in WAYS for way in chosen):
        parser.error(f"--ways must be a comma-separated subset of {','.join(WAYS)}")
    return chosen


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Checks whether reading with both chips or guessing ahead changes answer accuracy."
    )
    parser.add_argument("model", type=Path, help="folder of the MLX model")
    parser.add_argument("--helper", type=Path, default=None, help="folder of the helper model")
    parser.add_argument("--ways", default="alone,both,guesses", help="comma-separated ways: alone,both,guesses")
    parser.add_argument("--tokens", type=int, default=30000, help="approximate token count of the code text")
    parser.add_argument("--questions", type=int, default=120, help="number of questions to ask")
    parser.add_argument("--seed", type=int, default=1, help="random seed for selecting questions")
    parser.add_argument("--out", type=Path, default=None, help="write full results as JSON to this file")
    args = parser.parse_args(argv)
    ways = _parse_ways(args.ways, parser)

    say = lambda line: print(line, flush=True)  # noqa: E731
    machine, tokens, known = load_model(args.model, args.helper, say)
    try:
        code_text, modules = build_text(args.tokens, tokens.encode)
        questions = make_questions(modules, args.questions, args.seed)
        outcomes, skipped, prepared = run_ways(machine, tokens, known, code_text, questions, ways, say=say)
        report = build_report(
            args.model.name,
            args.helper.name if args.helper else "",
            modules,
            len(prepared.prefix),
            args.seed,
            ways,
            questions,
            outcomes,
            skipped,
        )
        print("", flush=True)
        print(format_report(report), flush=True)
        if args.out is not None:
            args.out.write_text(json.dumps(report, indent=2), "utf-8")
    finally:
        quick = _pair_holder(machine)
        if quick is not None:
            _close_pair(quick.pair)
        machine.rest()
    return 0


if __name__ == "__main__":
    sys.exit(main())
