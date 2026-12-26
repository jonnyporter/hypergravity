"""Tests for bench/right.py without a real model."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

BENCH = Path(__file__).resolve().parents[2] / "bench"
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

import right  # noqa: E402

SAMPLE_MODULE = '''\
"""Small made-up module covering all five question kinds and tricky literals."""

MAX_RETRIES = 7
FLOOR_OFFSET = -12
SCALE_FACTOR = 2.5
GREETING = 'say "hi"'
FLAG = True
BANNER = "line one\\nline two"
UNKNOWN = "UNKNOWN"
DUP_CONST = 1
DUP_CONST = 2
MUTATED_CONST = 10


def bump() -> None:
    global MUTATED_CONST
    MUTATED_CONST = 11


def compute(alpha, offset=-5, label='it\\'s "ok"', fallback=None, bounds=(1, 2)):
    def inner():
        raise KeyError("nested")

    if alpha < 0:
        raise ValueError("negative")
    raise RuntimeError("later")


def rethrow(item):
    try:
        return item
    except Exception:
        raise
    raise ValueError("after bare raise")


def dynamic_raise(err):
    raise err
    raise TypeError("after local raise")


def variadic(first, *rest, **extra):
    return first


if True:
    def dup_func(x=1):
        return x
else:
    def dup_func(x=2):
        return x


def clash(val=9):
    return val


class Ledger:
    def reconcile(self, limit=-1, mode="fast"):
        if limit < 0:
            raise LookupError("bad limit")
        return mode

    def shared_op(self, step=3):
        return step

    def clash(self):
        return 0


class Archive:
    def shared_op(self, step=4):
        return step

    def only_self(self):
        return self


class Widget:
    def make_widget(self):
        return None


class AliasOwner:
    alias_op = bump


class RealOwner:
    def alias_op(self):
        return 1


class ReboundOwner:
    def overwritten(self, limit=3):
        raise ValueError("gone")

    overwritten = bump
'''

SECOND_MODULE = '''\
CROSS_DUP = 100
UNIQUE_SECOND = "beta"


class DupClass:
    def method_a(self):
        return 1
'''

THIRD_MODULE = '''\
CROSS_DUP = 200


class DupClass:
    def method_b(self):
        return 2
'''


# --- Question extraction and selection ---------------------------------------------------------


def test_questions_cover_all_five_kinds_and_tricky_defaults() -> None:
    candidates, _ = right.extract_candidates([("sample.py", SAMPLE_MODULE)])
    by_kind: dict[str, list[right.Question]] = {}
    for q in candidates:
        by_kind.setdefault(q.kind, []).append(q)

    assert set(by_kind) == {"default", "constant", "method_class", "params", "raises"}

    # Kind 1: negative numbers, quoted texts, None, tuples, and class-qualified methods.
    defaults = {q.question: q.expected for q in by_kind["default"]}
    assert defaults["What is the default value of the parameter `offset` of `compute`?"] == "-5"
    assert right.matches(
        defaults["What is the default value of the parameter `label` of `compute`?"],
        '"it\'s \\"ok\\""',
        "value",
    )
    assert defaults["What is the default value of the parameter `fallback` of `compute`?"] == "None"
    assert defaults["What is the default value of the parameter `bounds` of `compute`?"] == "(1, 2)"
    assert defaults["What is the default value of the parameter `limit` of `Ledger.reconcile`?"] == "-1"
    assert defaults["What is the default value of the parameter `mode` of `Ledger.reconcile`?"] == '"fast"'

    # Kind 2: module constants (numbers and short texts only, no bools/multiline/self-answering).
    consts = {q.subject: q.expected for q in by_kind["constant"]}
    assert consts["MAX_RETRIES"] == "7"
    assert consts["FLOOR_OFFSET"] == "-12"
    assert consts["SCALE_FACTOR"] == "2.5"
    assert right.matches(consts["GREETING"], '"say \\"hi\\""', "value")
    assert "FLAG" not in consts
    assert "BANNER" not in consts
    assert "UNKNOWN" not in consts

    # Kind 3: unique method -> class; self-answering method excluded.
    methods = {q.subject: q.expected for q in by_kind["method_class"]}
    assert methods["reconcile"] == "Ledger"
    assert "make_widget" not in methods

    # Kind 4: parameters in order; variadic and self-only methods excluded.
    params = {q.subject: q.expected for q in by_kind["params"]}
    assert params["compute"] == "alpha, offset, label, fallback, bounds"
    assert params["Ledger.reconcile"] == "self, limit, mode"
    assert "variadic" not in params
    assert "Archive.only_self" not in params

    # Kind 5: first exception raised directly (skips nested defs, bare raise, and local var raise).
    raises = {q.subject: q.expected for q in by_kind["raises"]}
    assert raises["compute"] == "ValueError"
    assert raises["Ledger.reconcile"] == "LookupError"
    assert "rethrow" not in raises
    assert "dynamic_raise" not in raises


def test_duplicate_names_are_left_out() -> None:
    modules = [("sample.py", SAMPLE_MODULE), ("second.py", SECOND_MODULE), ("third.py", THIRD_MODULE)]
    candidates, _ = right.extract_candidates(modules)

    consts = {q.subject for q in candidates if q.kind == "constant"}
    assert "DUP_CONST" not in consts
    assert "MUTATED_CONST" not in consts
    assert "CROSS_DUP" not in consts
    assert "UNIQUE_SECOND" in consts

    method_classes = {q.subject for q in candidates if q.kind == "method_class"}
    assert "shared_op" not in method_classes
    assert "clash" not in method_classes
    assert "alias_op" not in method_classes
    assert "overwritten" not in method_classes
    assert "method_a" not in method_classes
    assert "method_b" not in method_classes

    # Qualified names on distinct classes stay unique, while duplicate top-level functions and classes drop.
    subjects = {q.subject for q in candidates}
    assert "dup_func" not in subjects
    assert "clash" not in subjects
    assert "ReboundOwner.overwritten" not in subjects
    assert "DupClass.method_a" not in subjects
    assert "DupClass.method_b" not in subjects
    assert "Ledger.shared_op" in subjects
    assert "Archive.shared_op" in subjects


def test_absent_questions_are_not_in_text() -> None:
    modules = [("sample.py", SAMPLE_MODULE), ("second.py", SECOND_MODULE)]
    whole_text, _ = right.join_modules(modules)
    questions = right.make_questions(modules, 16, seed=3)

    absent = [q for q in questions if q.kind == "absent"]
    assert len(absent) == 4
    for q in absent:
        assert q.expected == right.ABSENT
        assert q.subject
        assert q.subject not in whole_text
        assert q.subject.lower() not in whole_text.lower()
        assert right.ABSENT not in q.question.lower()


def test_same_seed_gives_same_questions() -> None:
    _, modules = right.build_text(6000)
    first = right.make_questions(modules, 24, seed=7)
    again = right.make_questions(modules, 24, seed=7)
    other = right.make_questions(modules, 24, seed=8)

    assert len(first) == 24
    assert first == again
    assert first != other
    assert sum(q.kind == "absent" for q in first) == 6
    whole_text, _ = right.join_modules(modules)
    for q in first:
        if q.kind == "absent":
            assert q.subject.lower() not in whole_text.lower()


# --- Grading and McNemar -----------------------------------------------------------------------


def test_counting_all_five_results() -> None:
    q_val = right.Question("default", "q1", "'a'", "value")
    q_tuple = right.Question("default", "q2", "(1, 2)", "value")
    q_neg = right.Question("default", "q3", "-5", "value")
    q_bool = right.Question("default", "q4", "True", "value")
    q_name = right.Question("params", "q5", "a, b, c", "name")
    q_cls = right.Question("method_class", "q6", "Ledger", "name")
    q_abs = right.Question("absent", "q7", right.ABSENT, "absent")

    # Right answers: literal equivalence, backticks, code fences, spacing.
    assert right.grade(q_val, '"a"').result == "right"
    assert right.grade(q_val, '`"a"`').result == "right"
    assert right.grade(q_val, "```python\n'a'\n```").result == "right"
    assert right.grade(q_neg, "```-5```").result == "right"
    assert right.grade(q_neg, "```-5```\nThe default is -5.").result == "right"
    assert right.grade(q_tuple, "(1,2)").result == "right"
    assert right.grade(q_neg, " -5 ").result == "right"
    assert right.grade(q_name, "`a`, `b`, `c`").result == "right"
    assert right.grade(q_cls, "`Ledger`").result == "right"
    assert right.grade(q_abs, "Not there.").result == "right"
    assert right.grade(q_abs, "`not there`").result == "right"
    assert right.grade(q_abs, "```not there```").result == "right"
    assert right._has_answer_line("```-5```\nThe default is -5.")
    assert not right._has_answer_line("```python\n")

    # Wrong answers: distinct types, wrong value, wrong case, wrong order, unhashable/deep containers.
    assert right.grade(q_bool, "1").result == "wrong"
    assert right.grade(q_tuple, "[1, 2]").result == "wrong"
    assert right.grade(q_neg, "5").result == "wrong"
    assert right.grade(q_neg, "{[]: 1}").result == "wrong"
    assert right.grade(q_neg, "{{}}").result == "wrong"
    assert right.grade(q_neg, "[" * 2000 + "]" * 2000).result == "wrong"
    assert right.grade(q_cls, "ledger").result == "wrong"
    assert right.grade(q_name, "a, c, b").result == "wrong"

    # Made up: answering something for an absent item.
    assert right.grade(q_abs, "42").result == "made up"
    assert right.grade(q_abs, "None").result == "made up"

    # Gave up: saying "not there" for something in the text.
    assert right.grade(q_val, "not there").result == "gave up"
    assert right.grade(q_name, "`Not there.`").result == "gave up"

    # No answer: empty or blank fence.
    assert right.grade(q_val, "").result == "no answer"
    assert right.grade(q_val, "   \n  ").result == "no answer"
    assert right.grade(q_abs, "```\n```").result == "no answer"

    counts = right.count_results([
        right.grade(q_val, '"a"'),
        right.grade(q_neg, "5"),
        right.grade(q_abs, "42"),
        right.grade(q_name, "not there"),
        right.grade(q_cls, ""),
    ])
    assert counts == {"right": 1, "wrong": 1, "made up": 1, "gave up": 1, "no answer": 1}


def test_mcnemar_exact_values() -> None:
    assert right.mcnemar_p(0, 0) == 1.0
    assert right.mcnemar_p(5, 0) == pytest.approx(0.0625, abs=1e-12)
    assert right.mcnemar_p(0, 5) == pytest.approx(0.0625, abs=1e-12)
    assert right.mcnemar_p(10, 2) == pytest.approx(0.0386, abs=1e-4)
    assert right.mcnemar_p(2, 10) == pytest.approx(0.0386, abs=1e-4)
    assert right.mcnemar_p(3, 3) == 1.0
    assert right.mcnemar_p(1, 0) == 1.0
    assert 0.0 < right.mcnemar_p(600, 500) < 1.0
    with pytest.raises(ValueError):
        right.mcnemar_p(-1, 0)


def test_short_thinking_settings() -> None:
    assert right.short_thinking("{% if enable_thinking %}<think>{% endif %}") == {"enable_thinking": False}
    assert right.short_thinking("{% if thinking is defined and thinking %}<think>{% endif %}") == {"thinking": False}
    assert right.short_thinking("{% if reasoning_effort == 'low' or reasoning_effort == 'high' %}{% endif %}") == {
        "reasoning_effort": "low"
    }
    assert right.short_thinking("{% if reasoning_effort in ['none', 'low'] %}{% endif %}") == {
        "reasoning_effort": "none"
    }
    assert right.short_thinking("{{ messages }}") == {}


def test_prepare_prompts_probes_reasoning_effort_and_handles_ticking_clock() -> None:
    pytest.importorskip("jinja2")
    from hypergravity_server.localmodels.mlx_worker.prompt import Template
    from hypergravity_server.localmodels.mlx_worker.work import Known

    class _CharTokens:
        def encode(self, text: str) -> list[int]:
            return [ord(ch) for ch in text]

        def decode(self, ids: list[int]) -> str:
            return "".join(chr(i) for i in ids)

    tokens = _CharTokens()
    q = right.Question("constant", "What is `PORT`?", "80", "value", "m.py", 0, "PORT")

    # Template mentions 'none' for tool_choice but refuses 'none' for reasoning_effort.
    effort_src = (
        "{% if tool_choice is defined and tool_choice == 'none' %}{% endif %}"
        "{% if reasoning_effort is defined and reasoning_effort not in ['low', 'medium', 'high'] %}"
        "{{ raise_exception('bad effort') }}{% endif %}"
        "effort={{ reasoning_effort | default('unset') }}\n"
        "{% for m in messages %}{{ m.role }}: {{ m.content }}\n{% endfor %}"
        "{% if add_generation_prompt %}assistant: {% endif %}"
    )
    known = Known(Template(effort_src, {}), "plain", frozenset())
    prepared = right.prepare_prompts("PORT = 80\n", [q], tokens, known)
    assert "effort=low\n" in tokens.decode(prepared.prefix)
    assert tokens.decode(prepared.suffixes[0]).startswith("What is `PORT`?")
    assert prepared.opened == ["assistant: "]

    # When every step is refused, reasoning_effort is dropped.
    refuse_all_src = (
        "{% if reasoning_effort is defined %}{{ raise_exception('no effort') }}{% endif %}"
        "{% if false %}'low'{% endif %}"
        "{% for m in messages %}{{ m.content }}{% endfor %}"
        "{% if add_generation_prompt %}A:{% endif %}"
    )
    prepared_none = right.prepare_prompts("PORT = 80\n", [q], tokens, Known(Template(refuse_all_src, {}), "plain", frozenset()))
    assert prepared_none.opened == ["A:"]

    # Ticking strftime_now whose width changes from 1 digit ("9") to 2 digits ("10", "11", ...).
    clock_src = (
        "time={{ strftime_now('%-d') }}\n"
        "{% for m in messages %}<|im_start|>{{ m.role }}\n{{ m.content }}<|im_end|>\n{% endfor %}"
        "{% if add_generation_prompt %}<|im_start|>assistant\n<think>\n{% endif %}"
    )
    tmpl = Template(clock_src, {})
    ticks = iter(["9", "9", *(str(n) for n in range(10, 40))])
    tmpl._template.globals["strftime_now"] = lambda form: next(ticks)
    code_text = "PORT = 80\n# <think> tag inside code must never enter opened\n"
    q2 = right.Question("constant", "What is `HOST`?", "'x'", "value", "m.py", 10, "HOST")
    prepared_clock = right.prepare_prompts(code_text, [q, q2], tokens, Known(tmpl, "qwen", frozenset()))
    assert tokens.decode(prepared_clock.suffixes[0]).startswith("What is `PORT`?")
    assert tokens.decode(prepared_clock.suffixes[1]).startswith("What is `HOST`?")
    assert prepared_clock.opened == ["<|im_start|>assistant\n<think>\n", "<|im_start|>assistant\n<think>\n"]


def test_truncated_muse_header_is_graded_as_no_answer() -> None:
    class _StubState:
        def return_to(self, mark: Any) -> None:
            pass

    class _StubWriter:
        def __init__(self, seq: list[int]) -> None:
            self._seq = seq
            self.written = len(seq)

        def run(self) -> Iterator[list[int]]:
            for tok in self._seq:
                yield [tok]

    class _StubMachine:
        helper_most = 0

        def __init__(self, seq: list[int]) -> None:
            self._seq = seq

        def read(self, state: Any, suffix: list[int], told: Any) -> int:
            return 0

        def write(self, state: Any, first: Any, how: Any) -> _StubWriter:
            return _StubWriter(self._seq)

    class _ListTokens:
        def __init__(self, pieces: list[str]) -> None:
            self._pieces = pieces

        def reader(self) -> Any:
            return lambda tok: self._pieces[tok]

    class _Known:
        style = "muse"
        ends = frozenset({99})

    # Truncated mid-header before <|message|>: must not leak raw markup into text.
    pieces_cut = [" to=self<|message|>plan<|eom|>", "<|start|>assistant to=user"]
    prepared = right.Prepared([0], [[1]], ["<|start|>assistant"])
    q_present = right.Question("constant", "What is `PORT`?", "80", "value")
    q_absent = right.Question("absent", "What is `MISSING`?", right.ABSENT, "absent")
    reply_present = right._answer_one(
        _StubMachine([0, 1]), _StubState(), None, _ListTokens(pieces_cut), _Known(),
        prepared, q_present, 0, use_guesses=False, costs=None, max_tokens=2, tick=lambda: None,
    )
    reply_absent = right._answer_one(
        _StubMachine([0, 1]), _StubState(), None, _ListTokens(pieces_cut), _Known(),
        prepared, q_absent, 0, use_guesses=False, costs=None, max_tokens=2, tick=lambda: None,
    )
    assert reply_present.result == "no answer" and reply_present.text == ""
    assert reply_absent.result == "no answer" and reply_absent.text == ""

    # Truncated after <|message|> while already writing real text: text is still flushed.
    pieces_text = [" to=user<|message|>", "80"]
    reply_text = right._answer_one(
        _StubMachine([0, 1]), _StubState(), None, _ListTokens(pieces_text), _Known(),
        prepared, q_present, 0, use_guesses=False, costs=None, max_tokens=2, tick=lambda: None,
    )
    assert reply_text.result == "right" and reply_text.text == "80"


def test_probe_pair_closes_executors_on_failure() -> None:
    pytest.importorskip("mlx.core")
    from concurrent.futures import ThreadPoolExecutor
    import threading

    from hypergravity_server.localmodels.mlx_worker.networks import open_networks

    open_networks()
    from hypergravity_server.localmodels.mlx_worker.neural import NoNeural

    second_done = threading.Event()
    rested = False

    class _FakePair:
        def __init__(self) -> None:
            self._runners = ThreadPoolExecutor(2)
            self._filler = ThreadPoolExecutor(1)

            def fail() -> None:
                raise NoNeural("missing library")

            def slow() -> None:
                second_done.wait(0.05)
                second_done.set()

            self._programs = {512: self._runners.submit(fail), 256: self._runners.submit(slow)}

        def rest(self) -> None:
            nonlocal rested
            rested = True

    class _Quick:
        def __init__(self, pair_obj: Any) -> None:
            self.pair = pair_obj

    class _Machine:
        def __init__(self, pair_obj: Any) -> None:
            self._quick = _Quick(pair_obj)

    fake_pair = _FakePair()
    machine = _Machine(fake_pair)
    found, reason = right._probe_pair(machine)
    assert found is None
    assert "missing library" in reason
    assert machine._quick.pair is None
    assert second_done.is_set()
    assert fake_pair._programs == {}
    assert rested
    assert getattr(fake_pair._runners, "_shutdown", False)
    assert getattr(fake_pair._filler, "_shutdown", False)


# --- End-to-end with a tiny made-up network (like test_mlx_machine.py) ------------------------

WORDS = 300
TINY: dict[str, Any] = {
    "model_type": "muse_glimmer",
    "image_token_id": 298, "video_token_id": 297, "out_hidden_size": 128, "projector_hidden_size": 32,
    "text_config": {
        "model_type": "muse_glimmer_text", "vocab_size": WORDS, "hidden_size": 64, "intermediate_size": 96,
        "num_hidden_layers": 6, "num_attention_heads": 4, "num_key_value_heads": 2, "head_dim": 16,
        "sliding_window": 64, "eos_token_id": 299,
    },
    "vision_config": {
        "hidden_size": 32, "intermediate_size": 32, "num_attention_heads": 2, "num_hidden_layers": 1,
        "video_compression_ratio": 4,
    },
}
HELPER: dict[str, Any] = {
    "architectures": ["DFlash2DraftModel"], "model_type": "qwen3", "hidden_size": 64, "intermediate_size": 96,
    "num_hidden_layers": 2, "num_attention_heads": 4, "num_key_value_heads": 2, "head_dim": 16, "rms_norm_eps": 1e-5,
    "rope_parameters": {"rope_theta": 500000.0, "rope_type": "default"}, "vocab_size": WORDS,
    "max_position_embeddings": 4096, "hidden_act": "silu", "is_causal": False, "num_target_layers": 6,
    "sliding_window": 64, "layer_types": ["sliding_attention"] * 2,
    "dflash_config": {
        "block_size": 8, "mask_token_id": 296, "target_layer_ids": [1, 3, 4], "conv_kernel_size": 2,
        "conv_group_size": 16, "selector_rank": 8, "selector_top_k": 4,
    },
}
TINY_TEMPLATE = (
    "{% for m in messages %}{{ m.role }}: {{ m.content }}\n{% endfor %}"
    "{% if add_generation_prompt %}assistant: {% endif %}"
)


@pytest.fixture(scope="module")
def tiny_bundle(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Any, Any, Any, Path, Path]]:
    mx = pytest.importorskip("mlx.core")
    pytest.importorskip("jinja2")
    from tokenizers import Tokenizer as HfTokenizer
    from tokenizers import pre_tokenizers
    from tokenizers.models import WordLevel

    from hypergravity_server.localmodels.mlx_worker.networks import open_networks

    open_networks()

    from mlx.utils import tree_flatten
    from mlx_vlm.models.muse_glimmer import Model, ModelConfig
    from mlx_vlm.speculative.drafters.dflash2.config import DFlash2Config
    from mlx_vlm.speculative.drafters.dflash2.dflash2 import DFlash2DraftModel

    from hypergravity_server.localmodels.mlx_worker import machine as machines
    from hypergravity_server.localmodels.mlx_worker.model import Tokenizer
    from hypergravity_server.localmodels.mlx_worker.prompt import Template
    from hypergravity_server.localmodels.mlx_worker.work import Known

    before = mx.default_device()
    mx.set_default_device(mx.cpu)
    try:
        model_dir = tmp_path_factory.mktemp("tiny_model")
        (model_dir / "config.json").write_text(json.dumps(TINY))
        mx.random.seed(7)
        net = Model(ModelConfig.from_dict(TINY))
        named = {
            name: mx.random.normal(a.shape) * (0.3 if a.ndim > 1 else 0.05)
            for name, a in tree_flatten(net.parameters())
        }
        mx.save_safetensors(str(model_dir / "model.safetensors"), named, {"format": "mlx"})

        vocab = {"<unk>": 0, "not": 1, "there": 2, "None": 3, "True": 4, "False": 5, "ValueError": 6, "Ledger": 7}
        for i in range(len(vocab), WORDS - 1):
            vocab[f"w{i}"] = i
        vocab["<|im_end|>"] = WORDS - 1
        hf = HfTokenizer(WordLevel(vocab, unk_token="<unk>"))
        hf.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
        hf.save(str(model_dir / "tokenizer.json"))
        (model_dir / "chat_template.jinja").write_text(TINY_TEMPLATE)

        helper_dir = tmp_path_factory.mktemp("tiny_helper")
        (helper_dir / "config.json").write_text(json.dumps(HELPER))
        draft = DFlash2DraftModel(DFlash2Config.from_dict(HELPER))
        d_named = {name: mx.random.normal(a.shape) * 0.3 for name, a in tree_flatten(draft.parameters())}
        mx.save_safetensors(str(helper_dir / "model.safetensors"), d_named, {"format": "mlx"})

        machine = machines.Machine(model_dir, lambda share: None)
        machine.add_helper(helper_dir)
        tokens = Tokenizer(model_dir)
        known = Known(Template(TINY_TEMPLATE, {"eos_token": "<|im_end|>"}), "plain", frozenset({WORDS - 1}))
        yield machine, tokens, known, model_dir, helper_dir
    finally:
        mx.set_default_device(before)


def test_tiny_network_runs_all_ways_without_error(tiny_bundle: tuple[Any, Any, Any, Path, Path]) -> None:
    machine, tokens, known, _, _ = tiny_bundle
    modules = [("sample.py", SAMPLE_MODULE)]
    code_text, _ = right.join_modules(modules)
    questions = right.make_questions(modules, 4, seed=1)

    logs: list[str] = []
    outcomes, skipped, prepared = right.run_ways(
        machine, tokens, known, code_text, questions, right.WAYS, max_tokens=8, say=logs.append
    )
    assert "alone" in outcomes and "guesses" in outcomes
    assert "both" in skipped
    assert any("both: left out" in line for line in logs)
    assert len(outcomes["alone"].replies) == len(questions)
    assert len(outcomes["guesses"].replies) == len(questions)
    # At temperature 0 with identical reading, guesses do not alter the chosen tokens.
    assert [r.text for r in outcomes["alone"].replies] == [r.text for r in outcomes["guesses"].replies]
    assert prepared.prefix

    # Also exercise the `both` path by attaching a stand-in quick wrapper with a toggleable pair.
    seen_pairs: list[bool] = []
    orig_read = machine.read

    class _StubQuick:
        def __init__(self) -> None:
            self.pair: Any = object()

    stub_quick = _StubQuick()

    def recording_read(state: Any, toks: Any, told: Any) -> Any:
        if len(toks) == len(prepared.prefix):
            seen_pairs.append(stub_quick.pair is not None)
        return orig_read(state, toks, told)

    machine._quick = stub_quick
    machine.read = recording_read
    try:
        outcomes3, skipped3, _ = right.run_ways(
            machine, tokens, known, code_text, questions, right.WAYS, max_tokens=8, say=lambda _: None
        )
    finally:
        machine._quick = None
        machine.read = orig_read

    assert set(outcomes3) == {"alone", "both", "guesses"}
    assert skipped3 == {}
    assert seen_pairs == [False, True]

    report = right.build_report(
        "tiny", "helper", modules, len(prepared.prefix), 1, right.WAYS, questions, outcomes3, skipped3
    )
    rendered = right.format_report(report)
    for way in right.WAYS:
        assert f"{way}: right" in rendered
    assert "alone vs both:" in rendered
    assert "alone vs guesses:" in rendered
    assert "both vs guesses:" in rendered
    parsed = json.loads(json.dumps(report))
    assert len(parsed["questions"]) == len(questions)
    assert len(parsed["pairs"]) == 3


def test_mid_read_neural_fallback_skips_both_and_guesses_and_closes_pair(
    tiny_bundle: tuple[Any, Any, Any, Path, Path],
) -> None:
    machine, tokens, known, _, _ = tiny_bundle
    modules = [("sample.py", SAMPLE_MODULE)]
    code_text, _ = right.join_modules(modules)
    questions = right.make_questions(modules, 4, seed=1)

    closed = {"runners": False, "filler": False, "rest": False}

    class _Pool:
        def __init__(self, key: str) -> None:
            self._key = key

        def shutdown(self, *, wait: bool = True) -> None:
            closed[self._key] = wait

    class _FailingPair:
        def __init__(self) -> None:
            self._runners = _Pool("runners")
            self._filler = _Pool("filler")
            self._programs: dict[int, Any] = {}

        def rest(self) -> None:
            closed["rest"] = True

    class _StubQuick:
        def __init__(self, pair_obj: Any) -> None:
            self.pair: Any = pair_obj

    failing_pair = _FailingPair()
    stub_quick = _StubQuick(failing_pair)
    orig_read = machine.read

    def falling_back_read(state: Any, toks: Any, told: Any) -> Any:
        # Simulate machine._read_piece disabling quick.pair mid-read on NoNeural.
        if stub_quick.pair is not None:
            stub_quick.pair = None
        return orig_read(state, toks, told)

    logs: list[str] = []
    machine._quick = stub_quick
    machine.read = falling_back_read
    try:
        outcomes, skipped, _ = right.run_ways(
            machine, tokens, known, code_text, questions, right.WAYS, max_tokens=6, say=logs.append
        )
        pair_after = stub_quick.pair
    finally:
        machine._quick = None
        machine.read = orig_read

    assert set(outcomes) == {"alone"}
    assert set(skipped) == {"both", "guesses"}
    assert pair_after is None
    assert closed == {"runners": True, "filler": True, "rest": True}
    assert any("both: left out" in line for line in logs)
    assert any("guesses: left out" in line for line in logs)


def test_report_lists_differing_answers() -> None:
    q1 = right.Question("constant", "What is `PORT`?", "80", "value", "m.py", 10, "PORT")
    q2 = right.Question("absent", "What is `MISSING`?", right.ABSENT, "absent", "", 0, "MISSING")
    outcomes = {
        "alone": right.WayOutcome([right.grade(q1, "80"), right.grade(q2, "not there")], 1.0, 2.0),
        "both": right.WayOutcome([right.grade(q1, "443"), right.grade(q2, "not there")], 0.8, 2.0),
    }
    report = right.build_report("m", "", [("m.py", "PORT = 80\n")], 20, 1, ("alone", "both"), [q1, q2], outcomes, {})
    assert len(report["differences"]) == 1
    assert report["pairs"] == [{"ways": ["alone", "both"], "only_first": 1, "only_second": 0, "p": 1.0}]
    text = right.format_report(report)
    assert "alone: right 2/2 (100.0%)" in text
    assert "both: right 1/2 (50.0%)" in text
    assert "alone vs both: only alone 1, only both 0, p = 1.0000" in text
    assert "Differing answers (1):" in text
    assert "alone='80' (right)" in text and "both='443' (wrong)" in text


def test_cli_writes_json_report(
    tiny_bundle: tuple[Any, Any, Any, Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    machine, tokens, known, model_dir, helper_dir = tiny_bundle
    sample_text, _ = right.join_modules([("sample.py", SAMPLE_MODULE)])
    monkeypatch.setattr(right, "load_model", lambda m, h, say: (machine, tokens, known))
    monkeypatch.setattr(right, "build_text", lambda target, enc=None: (sample_text, [("sample.py", SAMPLE_MODULE)]))
    monkeypatch.setattr(right, "MAX_ANSWER_TOKENS", 6)

    out_file = tmp_path / "result.json"
    code = right.main([
        str(model_dir), "--helper", str(helper_dir), "--ways", "alone,both,guesses",
        "--questions", "4", "--seed", "2", "--out", str(out_file),
    ])
    assert code == 0
    stdout = capsys.readouterr().out
    assert "alone: right" in stdout
    assert "guesses: right" in stdout
    assert "both: left out" in stdout
    data = json.loads(out_file.read_text("utf-8"))
    assert data["seed"] == 2
    assert len(data["questions"]) == 4
    assert "alone" in data["ways"] and "guesses" in data["ways"]
    assert "both" in data["skipped"]
