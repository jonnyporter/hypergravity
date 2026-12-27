"""Catalog coverage and language changes without restarting the helper."""

import ast
import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from hypergravity_server import i18n, plan_limits, words
from hypergravity_server.hyg import words as cli
from hypergravity_server.work import Now, work_of
from test_work import IS_ACTIVE, _texts, record, session


def test_the_english_catalog_matches_the_source() -> None:
    catalog = i18n.catalog("en")
    assert not list(i18n.issues("en", catalog, {}))
    seen = {"new_session"}
    for module in (words, cli):
        tree = ast.parse(Path(module.__file__).read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if ast.unparse(node.func) not in ("_i.t", "_i.Word", "_i.tn"):
                continue
            key = ast.literal_eval(node.args[0])
            default = ast.literal_eval(node.args[2 if node.func.attr == "tn" else 1])
            assert catalog[key] == default
            seen.add(key)
        for node in tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                target = node.targets[0] if isinstance(node, ast.Assign) else node.target
                if isinstance(target, ast.Name) and target.id.isupper() and not target.id.startswith("_"):
                    if target.id not in ("STARTER_PROMPTS", "GO_ON_MESSAGE", "ENV_HIDDEN"):
                        assert not isinstance(node.value, ast.Constant), target.id
            if not isinstance(node, ast.FunctionDef) or node.decorator_list:
                continue
            covered = set()
            for piece in ast.walk(node):
                if isinstance(piece, ast.Call) and ast.unparse(piece.func) in ("_i.t", "_i.tn", "count"):
                    covered.update(arg for sub in piece.args for arg in ast.walk(sub))
                if isinstance(piece, ast.Expr):
                    covered.add(piece.value)
            for literal in ast.walk(node):
                if not isinstance(literal, ast.Constant) or not isinstance(literal.value, str) or literal in covered:
                    continue
                if literal.value != "Command timed out":
                    assert not re.search(r"[a-zA-Z] [a-zA-Z]", literal.value), (node.name, literal.value)
    for path in [Path(plan_limits.__file__), *Path(cli.__file__).parent.glob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and ast.unparse(node.func) == "i18n.tn":
                key = ast.literal_eval(node.args[0])
                assert catalog[key] == ast.literal_eval(node.args[2])
                seen.add(key)
            if isinstance(node, ast.Call) and ast.unparse(node.func) == "i18n.t":
                key = ast.literal_eval(node.args[0])
                if isinstance(node.args[1], ast.Constant):
                    assert catalog[key] == ast.literal_eval(node.args[1])
                else:
                    assert key in {"hyg.help", "hyg.help.tools", "hyg.help.context", "hyg.help.computer", "hyg.computer.bad_answer"}
                assert i18n.fields(catalog[key]) == {arg.arg for arg in node.keywords}
                seen.add(key)
    assert all(k in seen or k.startswith(("count.", "day.", "month.")) for k in catalog)


def test_a_language_is_loaded_only_when_requested(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n, "DIRECTORY", tmp_path)
    i18n.catalog.cache_clear()
    try:
        saved = words.ANSWERED
        with i18n.locale("de-DE"):
            assert not i18n.catalog.cache_info().currsize
            (tmp_path / "de.json").write_text(json.dumps({
                "ANSWERED": "[Done]", "STOP": "[Stop]", "changed": "[{count}]",
                "count.file": {"one": "Datei {n}", "other": "Dateien {n}"},
                "hyg.DOC_USAGE": "[Doc]", "hyg.step_of.50": "[{done}]",
            }))
            assert saved() == words.ANSWERED == "[Done]"
            assert cli.DOC_USAGE() == "[Doc]"
            assert work_of(session(**IS_ACTIVE), record(), Now()).next.title == "[Stop]"
            assert words.changed(1200) == "[Dateien 1.200]"
            assert cli.gigabytes(2.4) == "2,4 GB"
            assert "4,96" in words.night_disk_low(1.1, 4.96)
            assert i18n.clock(datetime(2026, 12, 1, 14, 42)) == "14:42"
            assert cli.step_of({"status": "rejected", "name": "read_file", "output": "Interrupted"}).words == "[read]"
            with i18n.locale("ja"):
                assert i18n.listed(["a", "b"]) == "a、b"
                assert words.ANSWERED == saved
            assert words.ANSWERED == "[Done]"
        assert words.ANSWERED == "Answered"
    finally:
        i18n.catalog.cache_clear()


def test_every_example_can_switch_language(monkeypatch: pytest.MonkeyPatch) -> None:
    source = i18n.catalog("en")
    fake = {key: f"[{text}]" if isinstance(text, str) else {k: f"[{text['other']}]" for k in i18n.CATEGORIES}
            for key, text in source.items()}
    original = _texts()
    monkeypatch.setattr(i18n, "catalog", lambda tag: fake)
    with i18n.locale("pl"):
        for (name, kind, before), (_, _, after) in zip(original, _texts(), strict=True):
            if kind == "Message" and name != "HELP_WITH_FINISHED_WORK":
                assert before == after, name
            assert after and after != name


def test_fallback_and_audit(monkeypatch: pytest.MonkeyPatch) -> None:
    source = {"one": "Hello {x}", "b": "Button", "missing": "Gone", "line": "Short"}
    data = {"one": "{x.__class__}", "b": "a" * 29, "line": "x" * 79, "_source": {"b": "Old"}}
    monkeypatch.setattr(i18n, "catalog", lambda lang: source if lang == "en" else data)
    with i18n.locale("de"):
        for value in ("", " ", "{y}", "{x.__class__}", "{x!s}", "{x:>90000}", "{"):
            data["one"] = value
            assert i18n.t("one", source["one"], x="Joe") == "Hello Joe"
        assert i18n.t("missing", "Safe") == "Safe"
    problems = set(i18n.issues("de", data, {"b": "Button", "line": "Line"}))
    assert {"one invalid placeholders", "missing missing", "b English changed", "b button too long",
            "line line too long"} <= problems


def test_cardinal_numbers_and_preferences() -> None:
    assert i18n.language("xx,fr;q=0.2,pt_BR.UTF-8;q=0.8,de;q=0") == "pt-BR"
    assert i18n.language("../de") == "en"
    for lang, cases in {
        "ru": "many one few many many many one few", "pl": "many one few many many many many few",
        "ko": "other " * 8, "ja": "other " * 8, "zh": "other " * 8,
        "fr": "one one other other other other other other",
    }.items():
        assert [i18n.plural(n, lang) for n in (0, 1, 2, 5, 11, 12, 21, 22)] == cases.split()
    assert i18n.plural(1.2, "pl") == "other"
    assert i18n.plural(1_000_000, "es") == "many"
