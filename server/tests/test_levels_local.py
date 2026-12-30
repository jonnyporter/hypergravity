"""Thinking levels of models on this Mac: templates, discovery, caching, and both engines."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.agent import REASONING_STRENGTH_MAP, build_system_prompt
from hypergravity_server.computer.tools import LIVE, LOCAL_LIVE
from hypergravity_server.config import GIB
from hypergravity_server.conversation import groups_of
from hypergravity_server.efforts import ORDER
from hypergravity_server.lmstudio import AnswerReader, LMStudioClient, StreamEvent
from hypergravity_server.localmodels import fit, llama, listing, mlx, sandbox, service, thinking
from hypergravity_server.localmodels.find import Found
from hypergravity_server.localmodels.library import Engines, Library
from hypergravity_server.localmodels.mlx import MlxEngine
from hypergravity_server.localmodels.mlx_worker.prompt import Template, common
from hypergravity_server.localmodels.mlx_worker.speech import Speech
from hypergravity_server.localmodels.service import Installed, LocalModels
from hypergravity_server.models import ChatMessage, SessionSummary, ToolCallItem
from support.programs import script_program
from test_local_models import lm, make_gguf, make_mlx

# Five made-up templates matching the five kinds of models on this Mac.
STEPS_ONLY = (
    "{%- set effort = reasoning_effort if reasoning_effort is defined else 'medium' -%}"
    "{%- if effort not in ['low', 'medium', 'high', 'xhigh'] -%}"
    "{{ raise_exception('unknown effort: ' ~ effort) }}"
    "{%- endif -%}"
    "{%- for m in messages -%}<|start|>{{ m.role }}<|message|>{{ m.content }}<|eot|>{%- endfor -%}"
    "{%- if add_generation_prompt -%}<|start|>assistant effort={{ effort }}<|message|>{%- endif -%}"
)

STEPS_AND_SWITCH = (
    "{%- set think = enable_thinking if enable_thinking is defined else true -%}"
    "{%- set effort = reasoning_effort if reasoning_effort is defined else 'medium' -%}"
    "{%- if effort not in ('low', 'medium', 'xhigh') -%}"
    "{{ raise_exception('unknown effort: ' ~ effort) }}"
    "{%- endif -%}"
    "{%- for m in messages -%}<|im_start|>{{ m.role }}\n{{ m.content }}<|im_end|>\n{%- endfor -%}"
    "{%- if add_generation_prompt -%}"
    "<|im_start|>assistant\n"
    "{%- if think -%}<!-- effort:{{ effort }} --><think>\n"
    "{%- else -%}<think>\n\n</think>\n\n{%- endif -%}"
    "{%- endif -%}"
)

STEPS_AND_SWITCH_WITH_NONE = (
    "{%- set think = enable_thinking if enable_thinking is defined else true -%}"
    "{%- set effort = reasoning_effort if reasoning_effort is defined else 'medium' -%}"
    "{%- if effort not in ('none', 'low', 'medium', 'high') -%}"
    "{{ raise_exception('unknown effort: ' ~ effort) }}"
    "{%- endif -%}"
    "{%- for m in messages -%}<|im_start|>{{ m.role }}\n{{ m.content }}<|im_end|>\n{%- endfor -%}"
    "{%- if add_generation_prompt -%}"
    "<|im_start|>assistant\n"
    "{%- if not think or effort == 'none' -%}<think></think>\n"
    "{%- else -%}<!-- effort:{{ effort }} --><think>\n{%- endif -%}"
    "{%- endif -%}"
)

SWITCH_ONLY = (
    "{%- set think = enable_thinking if enable_thinking is defined else false -%}"
    "{%- for m in messages -%}<|im_start|>{{ m.role }}\n{{ m.content }}<|im_end|>\n{%- endfor -%}"
    "{%- if add_generation_prompt -%}"
    "<|im_start|>assistant\n"
    "{%- if think -%}<think>\n{%- else -%}<think></think>\n{%- endif -%}"
    "{%- endif -%}"
)

SWITCH_THINKING_DEFINED = (
    "{%- if not thinking is defined -%}{% set thinking = false %}{%- endif -%}"
    "{%- if tools -%}<|tool_call>{%- endif -%}"
    "{%- for m in messages -%}<|turn>{{ m.role }}\n{{ m.content }}<turn|>\n{%- endfor -%}"
    "{%- if add_generation_prompt -%}"
    "<|turn>model\n"
    "{%- if thinking -%}<|channel>thought\n"
    "{%- else -%}<|channel>thought\n<channel|>{%- endif -%}"
    "{%- endif -%}"
)

SEVEN_STEPS = (
    '{%- set budgets = {"none": 0, "minimal": 1, "low": 2, "medium": 3, '
    '"high": 4, "xhigh": 5, "max": 6} -%}'
    '{%- set effort = reasoning_effort if reasoning_effort is defined else "medium" -%}'
    '{%- if effort not in budgets -%}{{ raise_exception("unknown effort: " ~ effort) }}{%- endif -%}'
    "{%- for m in messages -%}<|message_{{ m.role }}|>{{ m.content }}<|end_message|>{%- endfor -%}"
    "{%- if add_generation_prompt -%}"
    "{%- if budgets[effort] == 0 -%}<|message_model|><|content_text|>"
    "{%- else -%}<|message_model|>budget={{ budgets[effort] }}<|content_thinking|>"
    "{%- endif -%}{%- endif -%}"
)

NOTHING = (
    "{%- for m in messages -%}[{{ m.role }}] {{ m.content }}\n{%- endfor -%}"
    "{%- if add_generation_prompt -%}[assistant] {%- endif -%}"
)

SINGLE_STEP = (
    "{%- if reasoning_effort is defined and reasoning_effort == 'high' -%}deep{%- endif -%}"
    "{%- for m in messages -%}{{ m.content }}{%- endfor -%}"
)

MSGS = [{"role": "user", "content": "What is 6 times 7?"}]


def _require_jinja() -> None:
    """Uses `jinja2` from the environment or the bundled MLX engine; skips if neither has it."""
    try:
        import jinja2  # noqa: F401
        return
    except ImportError:
        pass
    mlx_pkg = service.installed().mlx
    if mlx_pkg is not None and (mlx_pkg / "jinja2").is_dir():
        if str(mlx_pkg) not in sys.path:
            sys.path.insert(0, str(mlx_pkg))
    pytest.importorskip("jinja2")


def _render(source: str, effort: str) -> tuple[dict[str, Any], str]:
    _require_jinja()
    settings = thinking.settings_for(source, effort)
    rendered = Template(source, {}).text(MSGS, None, settings, answer=True)
    return settings, rendered


async def _nothing(_: float) -> None:
    return


def _joined(events: list[StreamEvent], kind: str) -> str:
    return "".join(event.text for event in events if event.kind == kind)


# --- Templates: steps_of, settings_for, and rendered prompts ------------------------------------


def test_steps_of_all_five_kinds_and_edge_cases() -> None:
    assert thinking.steps_of(STEPS_ONLY) == ["low", "medium", "high", "xhigh"]
    assert thinking.steps_of(STEPS_AND_SWITCH) == ["none", "low", "medium", "xhigh"]
    assert thinking.steps_of(STEPS_AND_SWITCH_WITH_NONE) == ["none", "low", "medium", "high"]
    assert thinking.steps_of(SWITCH_ONLY) == ["none", "on"]
    assert thinking.steps_of(SWITCH_THINKING_DEFINED) == ["none", "on"]
    assert thinking.steps_of(SEVEN_STEPS) == [
        "none", "minimal", "low", "medium", "high", "xhigh", "max"
    ]
    assert thinking.steps_of(NOTHING) == []
    assert thinking.steps_of(SINGLE_STEP) == []
    assert thinking.steps_of("") == []


def test_settings_for_all_five_kinds() -> None:
    for effort, expected in (
        ("", {}),
        ("none", {}),
        ("on", {}),
        ("minimal", {"reasoning_effort": "low"}),
        ("low", {"reasoning_effort": "low"}),
        ("medium", {"reasoning_effort": "medium"}),
        ("high", {"reasoning_effort": "high"}),
        ("xhigh", {"reasoning_effort": "xhigh"}),
        ("max", {"reasoning_effort": "xhigh"}),
        ("ultra", {"reasoning_effort": "xhigh"}),
        ("persistent", {"reasoning_effort": "xhigh"}),
        ("turbo", {"reasoning_effort": "xhigh"}),
        ("with all might", {}),
    ):
        assert thinking.settings_for(STEPS_ONLY, effort) == expected, effort

    for effort, expected in (
        ("", {"enable_thinking": True}),
        ("none", {"enable_thinking": False}),
        ("on", {"enable_thinking": True}),
        ("minimal", {"enable_thinking": True, "reasoning_effort": "low"}),
        ("low", {"enable_thinking": True, "reasoning_effort": "low"}),
        ("medium", {"enable_thinking": True, "reasoning_effort": "medium"}),
        ("high", {"enable_thinking": True, "reasoning_effort": "xhigh"}),
        ("xhigh", {"enable_thinking": True, "reasoning_effort": "xhigh"}),
        ("max", {"enable_thinking": True, "reasoning_effort": "xhigh"}),
        ("ultra", {"enable_thinking": True, "reasoning_effort": "xhigh"}),
        ("persistent", {"enable_thinking": True, "reasoning_effort": "xhigh"}),
    ):
        assert thinking.settings_for(STEPS_AND_SWITCH, effort) == expected, effort

    assert thinking.settings_for(STEPS_AND_SWITCH_WITH_NONE, "none") == {
        "enable_thinking": False,
        "reasoning_effort": "none",
    }
    assert thinking.settings_for(STEPS_AND_SWITCH_WITH_NONE, "on") == {"enable_thinking": True}

    assert thinking.settings_for(SWITCH_ONLY, "none") == {"enable_thinking": False}
    for effort in ("", "on", "low", "high", "persistent", "turbo"):
        assert thinking.settings_for(SWITCH_ONLY, effort) == {"enable_thinking": True}, effort

    assert thinking.settings_for(SWITCH_THINKING_DEFINED, "none") == {"thinking": False}
    for effort in ("", "on", "low", "max"):
        assert thinking.settings_for(SWITCH_THINKING_DEFINED, effort) == {"thinking": True}, effort

    for effort, expected in (
        ("", {}),
        ("none", {"reasoning_effort": "none"}),
        ("on", {}),
        ("minimal", {"reasoning_effort": "minimal"}),
        ("low", {"reasoning_effort": "low"}),
        ("medium", {"reasoning_effort": "medium"}),
        ("high", {"reasoning_effort": "high"}),
        ("xhigh", {"reasoning_effort": "xhigh"}),
        ("max", {"reasoning_effort": "max"}),
        ("ultra", {"reasoning_effort": "max"}),
        ("persistent", {"reasoning_effort": "max"}),
        ("turbo", {"reasoning_effort": "max"}),
    ):
        assert thinking.settings_for(SEVEN_STEPS, effort) == expected, effort

    for effort in ("", *ORDER, "turbo"):
        assert thinking.settings_for(NOTHING, effort) == {}, effort


def _flat(text: str) -> str:
    """Without line ends: the short templates here lose some, as `{%-` takes the space before it away."""
    return text.replace("\n", "")


def test_render_steps_only_template() -> None:
    for effort, expected_settings, expected_tail in (
        ("", {}, "<|start|>assistant effort=medium<|message|>"),
        ("none", {}, "<|start|>assistant effort=medium<|message|>"),
        ("on", {}, "<|start|>assistant effort=medium<|message|>"),
        ("minimal", {"reasoning_effort": "low"}, "<|start|>assistant effort=low<|message|>"),
        ("low", {"reasoning_effort": "low"}, "<|start|>assistant effort=low<|message|>"),
        ("medium", {"reasoning_effort": "medium"}, "<|start|>assistant effort=medium<|message|>"),
        ("high", {"reasoning_effort": "high"}, "<|start|>assistant effort=high<|message|>"),
        ("xhigh", {"reasoning_effort": "xhigh"}, "<|start|>assistant effort=xhigh<|message|>"),
        ("max", {"reasoning_effort": "xhigh"}, "<|start|>assistant effort=xhigh<|message|>"),
        ("ultra", {"reasoning_effort": "xhigh"}, "<|start|>assistant effort=xhigh<|message|>"),
        ("persistent", {"reasoning_effort": "xhigh"}, "<|start|>assistant effort=xhigh<|message|>"),
        ("turbo", {"reasoning_effort": "xhigh"}, "<|start|>assistant effort=xhigh<|message|>"),
    ):
        settings, text = _render(STEPS_ONLY, effort)
        assert settings == expected_settings, effort
        assert _flat(text).endswith(_flat(expected_tail)), (effort, text)


def test_render_steps_and_switch_template() -> None:
    for effort, expected_settings, expected_tail in (
        ("", {"enable_thinking": True}, "<|im_start|>assistant\n<!-- effort:medium --><think>\n"),
        ("none", {"enable_thinking": False}, "<|im_start|>assistant\n<think>\n\n</think>\n\n"),
        ("on", {"enable_thinking": True}, "<|im_start|>assistant\n<!-- effort:medium --><think>\n"),
        ("minimal", {"enable_thinking": True, "reasoning_effort": "low"}, "<!-- effort:low --><think>\n"),
        ("low", {"enable_thinking": True, "reasoning_effort": "low"}, "<!-- effort:low --><think>\n"),
        ("medium", {"enable_thinking": True, "reasoning_effort": "medium"}, "<!-- effort:medium --><think>\n"),
        ("high", {"enable_thinking": True, "reasoning_effort": "xhigh"}, "<!-- effort:xhigh --><think>\n"),
        ("xhigh", {"enable_thinking": True, "reasoning_effort": "xhigh"}, "<!-- effort:xhigh --><think>\n"),
        ("max", {"enable_thinking": True, "reasoning_effort": "xhigh"}, "<!-- effort:xhigh --><think>\n"),
        ("ultra", {"enable_thinking": True, "reasoning_effort": "xhigh"}, "<!-- effort:xhigh --><think>\n"),
        ("persistent", {"enable_thinking": True, "reasoning_effort": "xhigh"}, "<!-- effort:xhigh --><think>\n"),
    ):
        settings, text = _render(STEPS_AND_SWITCH, effort)
        assert settings == expected_settings, effort
        assert _flat(text).endswith(_flat(expected_tail)), (effort, text)

    # When the template itself knows `none`, `reasoning_effort` is set to `none` too.
    settings, text = _render(STEPS_AND_SWITCH_WITH_NONE, "none")
    assert settings == {"enable_thinking": False, "reasoning_effort": "none"}
    assert _flat(text).endswith("<|im_start|>assistant<think></think>")
    settings, text = _render(STEPS_AND_SWITCH_WITH_NONE, "on")
    assert settings == {"enable_thinking": True}
    assert _flat(text).endswith("<!-- effort:medium --><think>")


def test_render_switch_only_templates() -> None:
    for effort, expected_settings, expected_tail in (
        ("", {"enable_thinking": True}, "<|im_start|>assistant\n<think>\n"),
        ("none", {"enable_thinking": False}, "<|im_start|>assistant\n<think></think>\n"),
        ("on", {"enable_thinking": True}, "<|im_start|>assistant\n<think>\n"),
        ("low", {"enable_thinking": True}, "<|im_start|>assistant\n<think>\n"),
        ("high", {"enable_thinking": True}, "<|im_start|>assistant\n<think>\n"),
        ("persistent", {"enable_thinking": True}, "<|im_start|>assistant\n<think>\n"),
    ):
        settings, text = _render(SWITCH_ONLY, effort)
        assert settings == expected_settings, effort
        assert _flat(text).endswith(_flat(expected_tail)), (effort, text)

    for effort, expected_settings, expected_tail in (
        ("", {"thinking": True}, "<|turn>model\n<|channel>thought\n"),
        ("none", {"thinking": False}, "<|turn>model\n<|channel>thought\n<channel|>"),
        ("on", {"thinking": True}, "<|turn>model\n<|channel>thought\n"),
        ("max", {"thinking": True}, "<|turn>model\n<|channel>thought\n"),
    ):
        settings, text = _render(SWITCH_THINKING_DEFINED, effort)
        assert settings == expected_settings, effort
        assert _flat(text).endswith(_flat(expected_tail)), (effort, text)


def test_render_seven_steps_and_nothing_templates() -> None:
    for effort, expected_settings, expected_tail in (
        ("", {}, "<|message_model|>budget=3<|content_thinking|>"),
        ("none", {"reasoning_effort": "none"}, "<|message_model|><|content_text|>"),
        ("on", {}, "<|message_model|>budget=3<|content_thinking|>"),
        ("minimal", {"reasoning_effort": "minimal"}, "<|message_model|>budget=1<|content_thinking|>"),
        ("low", {"reasoning_effort": "low"}, "<|message_model|>budget=2<|content_thinking|>"),
        ("medium", {"reasoning_effort": "medium"}, "<|message_model|>budget=3<|content_thinking|>"),
        ("high", {"reasoning_effort": "high"}, "<|message_model|>budget=4<|content_thinking|>"),
        ("xhigh", {"reasoning_effort": "xhigh"}, "<|message_model|>budget=5<|content_thinking|>"),
        ("max", {"reasoning_effort": "max"}, "<|message_model|>budget=6<|content_thinking|>"),
        ("ultra", {"reasoning_effort": "max"}, "<|message_model|>budget=6<|content_thinking|>"),
        ("persistent", {"reasoning_effort": "max"}, "<|message_model|>budget=6<|content_thinking|>"),
        ("turbo", {"reasoning_effort": "max"}, "<|message_model|>budget=6<|content_thinking|>"),
    ):
        settings, text = _render(SEVEN_STEPS, effort)
        assert settings == expected_settings, effort
        assert _flat(text).endswith(_flat(expected_tail)), (effort, text)

    for effort in ("", *ORDER, "turbo"):
        settings, text = _render(NOTHING, effort)
        assert settings == {}, effort
        assert _flat(text).strip() == "[user] What is 6 times 7?[assistant]"


def test_render_and_parse_empty_think_with_jinja() -> None:
    _require_jinja()
    for source, style in (
        (STEPS_AND_SWITCH, "qwen"),
        (SWITCH_ONLY, "qwen"),
        (SWITCH_THINKING_DEFINED, "gemma"),
        (SEVEN_STEPS, "inkling"),
        (NOTHING, "plain"),
    ):
        tmpl = Template(source, {})
        settings = thinking.settings_for(source, "none")
        with_prompt = tmpl.text(MSGS, None, settings, answer=True)
        without_prompt = tmpl.text(MSGS, None, settings, answer=False)
        opened = with_prompt[common(with_prompt, without_prompt) :]
        sp = Speech(style, None, opened)
        assert sp.feed("42.") + sp.end() == [("text", "42.")], style


def test_a_window_picture_continues_the_turn_but_an_upload_starts_another(tmp_path: Path) -> None:
    engine = MlxEngine(tmp_path, Found(str(tmp_path), "mlx", family="qwen3_5_moe"), 4096, base=tmp_path)
    call = ToolCallItem(id="c", name="app_picture", arguments_json="{}", status="completed")
    history = [ChatMessage(id="a", session_id="s", role="assistant", created_at="", tool_calls=[call])]
    upload = {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:"}}]}
    group, = groups_of(history, pictures=lambda _: [upload])
    messages = [{"role": "system", "content": LIVE}, *group, upload]
    for template, expected in (("preserve_thinking", "tool"), (SWITCH_ONLY, "user")):
        engine._template = template
        order = engine._to_read(messages, None, "low")
        assert [m["role"] for m in order["messages"][-2:]] == [expected, "user"]
        assert order["messages"][-2]["content"] == upload["content"]
    assert messages[-2] == upload


def test_only_endless_thoughts_end_early_and_only_in_live_work(tmp_path: Path) -> None:
    engine = MlxEngine(tmp_path, Found(str(tmp_path), "mlx"), 4096, base=tmp_path)
    engine._template = SWITCH_ONLY
    user = {"role": "user", "content": LOCAL_LIVE}
    live = engine._to_read([{"role": "system", "content": LOCAL_LIVE}, user], None, "low")
    assert live["thought_limit"] == 1500 and live["settings"] == {"enable_thinking": True}
    for ordinary in ([user], [{"role": "system", "content": "Notes\n" + LOCAL_LIVE}, user]):
        assert "thought_limit" not in engine._to_read(ordinary, None, "low")


# --- Discovery, ModelInfo, and cache migration --------------------------------------------------


def test_find_and_listing_report_true_efforts_across_formats(tmp_path: Path) -> None:
    models_dir = lm(tmp_path)
    make_gguf(models_dir / "me/muse/muse.gguf", "muse-glimmer", chats=STEPS_ONLY)
    make_gguf(models_dir / "me/qwen/qwen35.gguf", "qwen35", chats=STEPS_AND_SWITCH)
    make_gguf(models_dir / "me/flint/flint.gguf", "flint", chats=NOTHING)
    make_mlx(models_dir / "me/gemma4", "gemma4", chats=SWITCH_THINKING_DEFINED)
    # Template inside tokenizer_config.json with JSON-escaped double quotes around steps.
    inkling = make_mlx(models_dir / "me/inkling2", "inkling2", chats="")
    (inkling / "tokenizer_config.json").write_text(json.dumps({"chat_template": SEVEN_STEPS}))

    engines = Engines(mlx_families=frozenset({"gemma4", "inkling2"}))
    lib = Library(
        tmp_path / "settings", home=tmp_path / "home", env={}, engines=engines, use_spotlight=False
    )
    entries = {e.id: e for e in lib.look()}
    room = fit.Room(limit=64 * GIB, free=60 * GIB)
    infos = {
        eid: listing.describe(entry, "llama" if entry.found.form == "gguf" else "mlx", room)
        for eid, entry in entries.items()
    }
    assert {eid: info.efforts for eid, info in infos.items()} == {
        "muse": ["low", "medium", "high", "xhigh"],
        "qwen35": ["none", "low", "medium", "xhigh"],
        "flint": [],
        "gemma4": ["none", "on"],
        "inkling2": ["none", "minimal", "low", "medium", "high", "xhigh", "max"],
    }


async def test_older_cache_without_efforts_is_reread_once_per_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", "none")
    monkeypatch.setattr(fit, "graphics_limit", lambda: 64 * GIB)
    monkeypatch.setattr(fit, "room_now", lambda given_back=0: fit.Room(64 * GIB, 60 * GIB))

    models_dir = lm(tmp_path)
    make_gguf(models_dir / "me/qwen/qwen35.gguf", "qwen35", chats=STEPS_AND_SWITCH)
    make_gguf(models_dir / "me/flint/flint.gguf", "flint", chats=NOTHING)
    make_mlx(models_dir / "me/gemma4", "gemma4", chats=SWITCH_ONLY)

    engines = Engines(mlx_families=frozenset({"gemma4"}))
    settings_dir = tmp_path / "settings"
    first = Library(settings_dir, home=tmp_path / "home", env={}, engines=engines, use_spotlight=False)
    first.look()

    # Simulate a models.json written by an older version before `efforts` existed.
    stored = json.loads((settings_dir / "models.json").read_text())
    stored["form"] = 9
    for item in stored["models"]:
        item["found"].pop("efforts", None)
    for note in stored["notes"].values():
        if note[1]:
            note[1].pop("efforts", None)
    (settings_dir / "models.json").write_text(json.dumps(stored))

    # Opening via LocalModels reads each model once and returns the true efforts right away.
    upgraded = Library(settings_dir, home=tmp_path / "home", env={}, engines=engines, use_spotlight=False)
    svc = LocalModels(upgraded, Installed(llama=tmp_path, mlx=tmp_path), base_url="http://127.0.0.1:9")
    try:
        listed = {m.id: m.efforts for m in await svc.list_models()}
        assert listed == {
            "qwen35": ["none", "low", "medium", "xhigh"],
            "flint": [],
            "gemma4": ["none", "on"],
        }
        assert upgraded._notes.read_now == 3

        # A second look (and a fresh restart) does not re-read any model, including Flint (`[]`).
        upgraded.look()
        assert upgraded._notes.read_now == 0

        restarted = Library(settings_dir, home=tmp_path / "home", env={}, engines=engines, use_spotlight=False)
        assert not restarted.is_stale
        restarted.look()
        assert restarted._notes.read_now == 0
        assert {e.id: e.found.efforts for e in restarted.entries()} == listed
    finally:
        await svc.close()


# --- LM Studio models ---------------------------------------------------------------------------


async def test_lm_studio_models_efforts_when_files_are_readable_or_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("hypergravity_server.lmstudio.get_total_memory_bytes", lambda: 64 * GIB)

    models_dir = home / ".lmstudio/models"
    qwen_file = make_gguf(models_dir / "me/qwen/qwen35.gguf", "qwen35", chats=STEPS_AND_SWITCH)
    mmproj_file = make_gguf(models_dir / "me/qwen/mmproj-F16.gguf", "clip", chats="")
    make_mlx(models_dir / "me/gemma4", "gemma4", chats=SWITCH_ONLY)
    index_file = home / ".lmstudio/.internal/model-index-cache.json"
    index_file.parent.mkdir(parents=True, exist_ok=True)
    index_file.write_text(
        json.dumps(
            {
                "models": [
                    {
                        "defaultIdentifier": "indexed-qwen",
                        "format": "gguf",
                        "selfFiles": [
                            {"absPath": str(mmproj_file)},
                            {"absPath": str(qwen_file)},
                        ],
                    }
                ]
            }
        )
    )

    cli_items = [
        {
            "type": "llm",
            "modelKey": "qwen-by-path",
            "format": "gguf",
            "path": "me/qwen/qwen35.gguf",
            "displayName": "Qwen 3.5",
            "sizeBytes": 1000,
        },
        {
            "type": "llm",
            "modelKey": "gemma-by-path",
            "format": "safetensors",
            "path": "me/gemma4",
            "displayName": "Gemma 4",
            "sizeBytes": 1000,
        },
        {
            "type": "llm",
            "modelKey": "indexed-qwen",
            "format": "gguf",
            "displayName": "Indexed Qwen",
            "sizeBytes": 1000,
        },
        {
            "type": "llm",
            "modelKey": "unreadable-model",
            "format": "gguf",
            "path": "me/missing/gone.gguf",
            "displayName": "Gone",
            "sizeBytes": 1000,
        },
    ]

    local_client = LMStudioClient("http://127.0.0.1:1234")

    async def fake_lms(args: list[str], timeout: float = 10.0) -> tuple[int, str, str]:
        if args == ["ls", "--json"]:
            return 0, json.dumps(cli_items), ""
        return 0, "[]", ""

    monkeypatch.setattr(local_client, "_run_lms", fake_lms)
    by_id = {m.id: m for m in await local_client.list_models()}
    assert {mid: m.efforts for mid, m in by_id.items()} == {
        "qwen-by-path": ["none", "low", "medium", "xhigh"],
        "gemma-by-path": ["none", "on"],
        "indexed-qwen": ["none", "low", "medium", "xhigh"],
        "unreadable-model": [],
    }
    reads_after_first = local_client._notes.read_now
    assert reads_after_first == 2
    await local_client.list_models()
    assert local_client._notes.read_now == reads_after_first

    # Remote LM Studio never reads local files and reports `[]`.
    remote_client = LMStudioClient("http://192.168.1.40:1234")

    async def fake_rest() -> list[dict[str, Any]]:
        return [
            {"modelKey": "indexed-qwen", "displayName": "Indexed Qwen", "sizeBytes": 1000, "instances": []},
            {"modelKey": "remote-only", "displayName": "Remote", "sizeBytes": 1000, "instances": []},
        ]

    monkeypatch.setattr(remote_client, "_fetch_rest_items", fake_rest)
    remote_by_id = {m.id: m for m in await remote_client.list_models()}
    assert {mid: m.efforts for mid, m in remote_by_id.items()} == {
        "indexed-qwen": [],
        "remote-only": [],
    }


# --- agent.py REASONING_STRENGTH_MAP ------------------------------------------------------------


def test_reasoning_strength_map_covers_every_contract_level_and_unknown_uses_medium(
    tmp_path: Path,
) -> None:
    assert set(ORDER) <= set(REASONING_STRENGTH_MAP)
    assert all(isinstance(REASONING_STRENGTH_MAP[level], int) for level in ORDER)

    session = SessionSummary(
        id="s1",
        title="Test",
        workspace_path=str(tmp_path),
        model_id="muse-glimmer-1.5-30b-mlx",
        reasoning_effort="future_level",
        created_at="2026-12-25T00:00:00Z",
        updated_at="2026-12-25T00:00:00Z",
    )
    medium = REASONING_STRENGTH_MAP["medium"]
    assert f"Reasoning strength: {medium}." in build_system_prompt(session)


# --- Both engines with `none` and empty `<think></think>` ---------------------------------------


@pytest.mark.parametrize(
    (
        "template",
        "kind",
        "style",
        "effort",
        "expected_settings",
        "model_output",
        "stop",
        "expected_prompt_tail",
        "expected_thought",
        "expected_text",
    ),
    [
        (
            STEPS_AND_SWITCH,
            "steps_and_switch",
            "qwen",
            "none",
            {"enable_thinking": False},
            "42.<|im_end|>",
            "<|im_end|>",
            "<think>\n\n</think>\n\n",
            "",
            "42.",
        ),
        (
            SWITCH_ONLY,
            "switch_only",
            "qwen",
            "none",
            {"enable_thinking": False},
            "42.<|im_end|>",
            "<|im_end|>",
            "<think></think>\n",
            "",
            "42.",
        ),
        (
            SWITCH_THINKING_DEFINED,
            "thinking_defined",
            "gemma",
            "none",
            {"thinking": False},
            "42.<|eot|>",
            "<|eot|>",
            "<|channel>thought\n<channel|>",
            "",
            "42.",
        ),
        (
            SEVEN_STEPS,
            "seven_steps",
            "inkling",
            "none",
            {"reasoning_effort": "none"},
            "42.<|end_message|>",
            "<|end_message|>",
            "<|message_model|><|content_text|>",
            "",
            "42.",
        ),
        (
            NOTHING,
            "nothing",
            "plain",
            "none",
            {},
            "42.<|im_end|>",
            "<|im_end|>",
            "[assistant] ",
            "",
            "42.",
        ),
        (
            STEPS_AND_SWITCH,
            "steps_and_switch",
            "qwen",
            "low",
            {"enable_thinking": True, "reasoning_effort": "low"},
            "6 * 7 = 42.\n</think>\n\n42.<|im_end|>",
            "<|im_end|>",
            "<!-- effort:low --><think>\n",
            "6 * 7 = 42.",
            "42.",
        ),
    ],
)
async def test_mlx_none_shows_whole_answer_as_content(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    template: str,
    kind: str,
    style: str,
    effort: str,
    expected_settings: dict[str, Any],
    model_output: str,
    stop: str,
    expected_prompt_tail: str,
    expected_thought: str,
    expected_text: str,
) -> None:
    outside = tmp_path / "no-sandbox"
    outside.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    outside.chmod(0o755)
    monkeypatch.setattr(sandbox, "SANDBOX_EXEC", str(outside))

    worker_script = tmp_path / "mlx_levels_worker.py"
    worker_script.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "opts = json.loads(sys.argv[1])\n"
        "folder = Path(opts['model'])\n"
        "rule = json.loads((folder / 'rule.json').read_text())\n"
        "sys.path[:0] = rule['paths']\n"
        "from hypergravity_server.localmodels.mlx_worker.wire import Wire\n"
        "from hypergravity_server.localmodels.mlx_worker.work import Known, Worker\n"
        "from support.fake_mlx import Rule, Words\n"
        "class Prompt:\n"
        "    source = rule['template']\n"
        "    def text(self, messages, tools, settings, answer=True):\n"
        "        (folder / 'settings.json').write_text(json.dumps(settings))\n"
        "        body = ''.join(f\"<{m['role']}>{m['content']}</{m['role']}>\" for m in messages)\n"
        "        if not answer:\n"
        "            return body\n"
        "        k = rule['kind']\n"
        "        if k == 'steps_and_switch':\n"
        "            if settings.get('enable_thinking', True):\n"
        "                return body + f\"<|im_start|>assistant\\n<!-- effort:{settings.get('reasoning_effort', 'medium')} --><think>\\n\"\n"
        "            return body + '<|im_start|>assistant\\n<think>\\n\\n</think>\\n\\n'\n"
        "        if k == 'switch_only':\n"
        "            return body + ('<|im_start|>assistant\\n<think>\\n' if settings.get('enable_thinking') else '<|im_start|>assistant\\n<think></think>\\n')\n"
        "        if k == 'thinking_defined':\n"
        "            return body + ('<|turn>model\\n<|channel>thought\\n' if settings.get('thinking') else '<|turn>model\\n<|channel>thought\\n<channel|>')\n"
        "        if k == 'seven_steps':\n"
        "            if settings.get('reasoning_effort') == 'none':\n"
        "                return body + '<|message_model|><|content_text|>'\n"
        "            return body + '<|message_model|><|content_thinking|>'\n"
        "        return body + '[assistant] '\n"
        "wire, words = Wire(), Words()\n"
        "wire.say(event='ready', template=rule['template'])\n"
        "def answer(prompt):\n"
        "    (folder / 'prompt.txt').write_text(prompt)\n"
        "    return rule['reply']\n"
        "brain = Rule(words, answer, False)\n"
        "known = Known(Prompt(), rule['style'], frozenset([words.number(rule['stop'])]))\n"
        "Worker(brain, words, known, wire, context=opts['context'], marks=opts['marks']).run()\n"
    )
    monkeypatch.setattr(mlx, "_PROGRAM", worker_script)

    model_dir = tmp_path / "model"
    model_dir.mkdir()
    (model_dir / "rule.json").write_text(
        json.dumps(
            {
                "paths": list(sys.path),
                "template": template,
                "kind": kind,
                "style": style,
                "reply": model_output,
                "stop": stop,
            }
        )
    )
    found = Found(path=str(model_dir), form="mlx", family="qwen3_5", size=1, name="test")
    engine = MlxEngine(tmp_path, found, 4096, base=tmp_path / "run")
    try:
        await engine.start(_nothing)
        events = [e async for e in engine.answer(MSGS, None, 0.0, "one", effort=effort)]
        assert json.loads((model_dir / "settings.json").read_text()) == expected_settings
        assert (model_dir / "prompt.txt").read_text().endswith(expected_prompt_tail)
        assert _joined(events, "reasoning_delta") == expected_thought
        assert _joined(events, "content_delta") == expected_text
    finally:
        await engine.stop()


def test_mlx_speech_with_empty_think_in_prompt_or_output() -> None:
    # Template prefilled empty `<think></think>` before the answer.
    sp = Speech("qwen", None, "<|im_start|>assistant\n<think></think>\n")
    events = sp.feed("42.") + sp.end()
    assert events == [("text", "42.")]

    # Template omitted `<think>` and model emitted empty `<think>\n\n</think>\n\n` before its answer.
    sp2 = Speech("qwen", None, "<|im_start|>assistant\n")
    events2 = sp2.feed("<think>\n\n</think>\n\n42.") + sp2.end()
    assert events2 == [("text", "42.")]


@pytest.mark.parametrize(
    ("template", "effort", "expected_kwargs", "deltas", "expected_thought", "expected_text"),
    [
        (
            STEPS_AND_SWITCH,
            "none",
            {"enable_thinking": False},
            [{"content": "42."}],
            "",
            "42.",
        ),
        (
            SWITCH_ONLY,
            "none",
            {"enable_thinking": False},
            [{"reasoning_content": "\n\n"}, {"content": "42."}],
            "",
            "42.",
        ),
        (
            SWITCH_THINKING_DEFINED,
            "none",
            {"thinking": False},
            [{"reasoning_content": ""}, {"content": "42."}],
            "",
            "42.",
        ),
        (
            SEVEN_STEPS,
            "none",
            {"reasoning_effort": "none"},
            [{"content": "42."}],
            "",
            "42.",
        ),
        (
            STEPS_AND_SWITCH,
            "low",
            {"enable_thinking": True, "reasoning_effort": "low"},
            [{"reasoning_content": "6 * 7 = 42."}, {"content": "42."}],
            "6 * 7 = 42.",
            "42.",
        ),
    ],
)
async def test_llama_none_shows_whole_answer_as_content(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    template: str,
    effort: str,
    expected_kwargs: dict[str, Any],
    deltas: list[dict[str, str]],
    expected_thought: str,
    expected_text: str,
) -> None:
    outside = tmp_path / "no-sandbox"
    outside.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    outside.chmod(0o755)
    monkeypatch.setattr(sandbox, "SANDBOX_EXEC", str(outside))

    program = script_program(
        tmp_path / "llama-server",
        f"#!{sys.executable}\n"
        "import json, os, socketserver, sys, threading\n"
        "from http.server import BaseHTTPRequestHandler\n"
        "from pathlib import Path\n"
        "given = dict(zip(sys.argv[1:], sys.argv[2:], strict=False))\n"
        "acts = json.loads(Path(given['--model']).read_text())\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def log_message(self, *_): return\n"
        "    def do_GET(self):\n"
        "        raw = json.dumps({'chat_template': acts['template']}).encode()\n"
        "        self.send_response(200)\n"
        "        self.send_header('Content-Length', str(len(raw)))\n"
        "        self.end_headers()\n"
        "        self.wfile.write(raw)\n"
        "    def do_POST(self):\n"
        "        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))\n"
        "        Path(given['--model'] + '.seen').write_text(\n"
        "            json.dumps({'kwargs': body.get('chat_template_kwargs')})\n"
        "        )\n"
        "        self.send_response(200)\n"
        "        self.end_headers()\n"
        "        for delta in acts['deltas']:\n"
        "            self.wfile.write(b'data: ' + json.dumps({'choices': [{'delta': delta}]}).encode() + b'\\n\\n')\n"
        "        self.wfile.write(b'data: ' + json.dumps({'choices': [{'delta': {}, 'finish_reason': 'stop'}]}).encode() + b'\\n\\n')\n"
        "        self.wfile.write(b'data: [DONE]\\n\\n')\n"
        "        self.wfile.flush()\n"
        "def listen():\n"
        "    for line in sys.stdin:\n"
        "        if line == 'cmd_router_to_child:exit\\n': os._exit(0)\n"
        "    os._exit(1)\n"
        "threading.Thread(target=listen, daemon=True).start()\n"
        "if '--port' in given:\n"  # Windows has no sockets in the file system for Python.
        "    server = socketserver.ThreadingTCPServer((given['--host'], int(given['--port'])), H)\n"
        "else:\n"
        "    server = socketserver.ThreadingUnixStreamServer(given['--host'], H)\n"
        "print('cmd_child_to_router:state:' + json.dumps({'state': 'ready', 'payload': {}}), flush=True)\n"
        "server.serve_forever()\n",
    )

    model = tmp_path / "model.gguf"
    model.write_text(json.dumps({"template": template, "deltas": deltas}))
    found = Found(path=str(model), form="gguf", job="chat", name="Test", family="qwen35", files=[str(model)], size=1000)
    short = Path(tempfile.mkdtemp(prefix="hg-", dir=os.environ.get("TMPDIR", "/tmp") if os.name != "nt" else None))
    engine = llama.LlamaEngine(program, found, 4096, base=short)
    try:
        await engine.start(_nothing)
        events = [e async for e in engine.answer(MSGS, None, 0.0, "one", effort=effort)]
        seen = json.loads(Path(f"{model}.seen").read_text())
        assert seen["kwargs"] == expected_kwargs
        assert _joined(events, "reasoning_delta") == expected_thought
        assert _joined(events, "content_delta") == expected_text
    finally:
        await engine.stop()
        shutil.rmtree(short, ignore_errors=True)


def test_answer_reader_drops_leading_whitespace_reasoning() -> None:
    reader = AnswerReader("llama-server")
    events = (
        reader.line('data: {"choices":[{"delta":{"reasoning_content":"\\n\\n"}}]}')
        + reader.line("")
        + reader.line('data: {"choices":[{"delta":{"content":"Hello."}}]}')
        + reader.line("")
        + reader.line('data: {"choices":[{"delta":{},"finish_reason":"stop"}]}')
        + reader.line("")
        + reader.line("data: [DONE]")
        + reader.line("")
        + reader.finish()
    )
    assert _joined(events, "reasoning_delta") == ""
    assert _joined(events, "content_delta") == "Hello."
