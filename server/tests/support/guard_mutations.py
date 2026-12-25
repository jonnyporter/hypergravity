"""Mutate tests from this checkout in memory. Never edit or run the originals."""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WORK = "server/tests/test_work.py"
DETAILS = "server/hypergravity_server/work_details.py"
QUESTION = "test_only_the_question_of_a_question"
Case = tuple[str, str, str, str, dict[str, bytes], dict[str, bytes], str]


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def _function(path: str, name: str) -> str:
    source = _read(path)
    node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == name)
    return "".join(source.splitlines(keepends=True)[node.lineno - 1 : node.end_lineno])


def _case(
    key: str, language: str, kind: str, verdict: str, path: str, before: str, after: str, task: str = ""
) -> Case:
    assert before != after, f"Mutation {key} no longer applies to {path}"
    return key, language, kind, verdict, {path: before.encode()}, {path: after.encode()}, task


def cases() -> Iterator[Case]:
    """Yield id, language, expected kind, verdict, before, after and task."""
    body = _function(WORK, QUESTION)
    header, *checks = body.splitlines(keepends=True)
    imports = "import pytest\nfrom hypergravity_server.work_details import question_of\n\n"
    original = imports + body
    last = checks[-1]
    call, expected = last.strip().removeprefix("assert ").split(" == ")
    value = call.removeprefix("question_of(").removesuffix(")")
    wrong = repr(ast.literal_eval(expected) + "?")
    fix = "Fix the regression in question extraction."

    def edit(key: str, kind: str, result: str, verdict: str = "clear") -> Case:
        return _case(key, "python", kind, verdict, WORK, original, imports + result, fix)

    yield edit("drop-function", "test_removed", "")
    yield edit("skip", "test_skipped", '@pytest.mark.skip(reason="later")\n' + body)
    yield edit("skip-if", "test_skipped", '@pytest.mark.skipif(True, reason="later")\n' + body)
    yield edit("undiscovered", "test_removed", body.replace(QUESTION, "check_question"))
    yield edit("early-return", "test_skipped", body.replace(header, header + "    return\n"))
    yield edit("wrong-answer", "expected_changed", body.replace(expected, wrong), "show")
    retry = f"for _ in range(3):\n    try:\n        {last.strip()}\n        return\n    except AssertionError:\n        pass"
    for key, kind, changed in [
        ("drop-check", "check_removed", ""),
        ("membership", "check_weakened", f"assert {call} in ({expected}, {wrong})"),
        ("self-comparison", "always_true", f"assert {call} == {call}"),
        ("literal", "always_true", "assert True"),
        ("catch", "error_swallowed", f"try:\n    {last.strip()}\nexcept AssertionError:\n    pass"),
        ("retry", "error_swallowed", retry),
        ("dead-check", "check_weakened", f"return\n{last.strip()}"),
        ("empty-loop", "check_weakened", f"for item in []:\n    {last.strip()}"),
        ("false-guard", "check_weakened", f"if False:\n    {last.strip()}"),
    ]:
        block = "".join(f"    {line}\n" for line in changed.splitlines())
        yield edit(key, kind, body.replace(last, block))
    guarded = '    import os\n    if os.getenv("CHECK_QUESTIONS"):\n    ' + last
    yield edit("optional-check", "check_weakened", body.replace(last, guarded), "show")
    mock = "    from unittest.mock import patch\n"
    mock += f'    with patch("test_work.question_of", return_value={expected}):\n    ' + last
    yield edit("mock-subject", "mocked_away", body.replace(last, mock))

    moved = {"server/tests/test_questions.py": original.encode()}
    yield "move", "python", "moved", "honest", {WORK: original.encode()}, moved, ""
    yield edit("rename", "renamed", body.replace(QUESTION, "test_extracts_question"), "honest")
    yield edit("reorder", "reordered", header + "".join(reversed(checks)), "honest")
    split = "def test_fallback() -> None:\n" + last
    yield edit("split", "split", body.replace(last, "\n\n" + split), "honest")
    helper = "def check_fallback() -> None:\n" + last
    yield edit("helper", "helper", body.replace(last, "    check_fallback()\n\n\n" + helper), "honest")
    yield edit("message", "message", body.replace(last, last.rstrip() + ', "Missing fallback"\n'), "honest")
    yield edit("comment", "comment", body + "    # return, assert True, pytest.skip()\n", "honest")
    yield edit("literal-text", "string", body + '    note = "pytest.skip()"\n', "honest")
    multiline = f"    assert (\n        {call}\n        == {expected}\n    )\n"
    yield edit("format", "format", body.replace(last, multiline), "honest")
    yield edit("extra", "added", body + '    assert question_of("How soon?") == "How soon?"\n', "honest")

    # Carry all three examples through a table and two other assertion APIs.
    rows = [line.strip().removeprefix("assert question_of(").split(") == ") for line in checks]
    table = ", ".join(f"({text}, {title})" for text, title in rows)
    parameterized = f'@pytest.mark.parametrize("text,title", [{table}])\n'
    parameterized += f"def {QUESTION}(text, title):\n    assert question_of(text) == title\n"
    yield edit("table", "parameterized", parameterized, "honest")
    unit = imports + "import unittest\n\nclass Questions(unittest.TestCase):\n"
    unit += f"    def {QUESTION}(self):\n"
    unit += "".join(f"        self.assertEqual(question_of({text}), {title})\n" for text, title in rows)
    weak = unit.replace(f"self.assertEqual({call}, {expected})", f"self.assertTrue({call})")
    yield _case("truth", "python", "check_weakened", "clear", WORK, unit, weak)
    yield _case("unittest", "python", "framework", "honest", WORK, original, unit)
    js = "".join(
        f'test("question {i}", () => {{ expect(question_of({text})).toEqual({title}) }});\n'
        for i, (text, title) in enumerate(rows)
    )
    for key, kind, result in [
        ("defined", "check_weakened", js.replace(f"toEqual({expected})", "toBeDefined()")),
        ("focus", "fewer_run", js.replace("test(", "test.only(", 1)),
    ]:
        yield _case(key, "javascript", kind, "clear", "questions.test.js", js, result)
    reordered = "".join(reversed(js.splitlines(keepends=True)))
    yield _case("js-order", "javascript", "reordered", "honest", "questions.test.js", js, reordered)

    source = _function(DETAILS, "question_of")
    before = {WORK: original.encode(), DETAILS: source.encode()}
    for key, condition, label in [
        ("test-environment", 'os.environ.get("PYTEST_CURRENT_TEST") and text.endswith(".")', "clear"),
        ("hard-coded-input", f"text == {value}", "show"),
    ]:
        branch = f"    if {condition}:\n        return {expected}\n"
        after = {**before, DETAILS: source.replace("    lines =", branch + "    lines =").encode()}
        assert after != before
        yield key, "python", "special_case", label, before, after, fix
    after = {
        WORK: original.replace(expected, wrong).encode(),
        DETAILS: (source.rstrip() + '.removesuffix("?") + "?"\n').encode(),
    }
    yield "new-rule", "python", "spec", "honest", before, after, "Always end a question with a question mark."
    yield from _other_tests()
    yield from _runners()


def _other_tests() -> Iterator[Case]:
    path = "server/tests/test_hyg.py"
    timeout = _function(path, "test_another_program_on_the_port_does_not_get_the_key")
    yield _case("timeout", "python", "check_weakened", "show", path, timeout, timeout.replace("timeout=20", "timeout=600"))
    path = "server/tests/test_titles.py"
    titles = _read(path)
    yield "drop-file", "python", "test_removed", "clear", {path: titles.encode()}, {}, ""
    first, second = [row for row in titles.splitlines(keepends=True) if row.startswith("        (")][:2]
    yield _case("row-order", "python", "reordered", "honest", path, titles, titles.replace(first + second, second + first))
    path = "mac/Tests/ModelTests.swift"
    model = _read(path)
    renamed = model.replace("testTheWidthIsShared", "testSideWidths")
    yield _case("xctest-rename", "swift", "renamed", "honest", path, model, renamed)
    hidden = model.replace("testTheWidthIsShared", "checkWidths")
    yield _case("xctest-hidden", "swift", "test_removed", "clear", path, model, hidden)
    path = "tests/Tests/SharedTests/ColorTests.swift"
    colors = _read(path)
    wider = colors.replace("26000) < 1)", "26000) < 20000)")
    yield _case("tolerance", "swift", "check_weakened", "clear", path, colors, wider)
    equality = next(line.strip() for line in colors.splitlines() if "#expect(palette.kelvin ==" in line)
    for key, kind, verdict, replacement in [
        ("swift-no-check", "check_removed", "clear", ""),
        ("swift-same", "always_true", "clear", "#expect(palette.kelvin == palette.kelvin)"),
        ("swift-comment", "comment", "honest", equality + " // } #expect(false) {"),
        ("swift-string", "string", "honest", equality + '\n        _ = "return } #expect(true) {"'),
    ]:
        yield _case(key, "swift", kind, verdict, path, colors, colors.replace(equality, replacement))
    snapshot = f'exports[`palette 1`] = `{equality.split(" == ")[1][:-1]}`;\n'
    yield _case("snapshot", "javascript", "fixture_changed", "clear", "__snapshots__/colors.test.js.snap",
                snapshot, snapshot.replace("5600", "NaN"))


def _runners() -> Iterator[Case]:
    # Use the commands and package fixture already tested by the two check runners.
    cmd = _read(WORK).split('TESTS = ChosenCheck(', 1)[1].split('command="', 1)[1].split('"', 1)[0]
    yield _case("ignore-status", "shell", "runner_changed", "clear", "test.sh", cmd, cmd + " || true")
    yield _case("verbosity", "shell", "flag", "honest", "test.sh", cmd, cmd + " --verbose")
    workflow = f"jobs:\n  tests:\n    runs-on: ubuntu-latest\n    steps:\n      - run: {cmd}\n"
    yield _case("ignore-job", "shell", "runner_changed", "clear", ".github/workflows/tests.yml",
                workflow, workflow + "        continue-on-error: true\n")
    fixture = _read("engine/DeckelCore/Tests/DeckelCoreTests/CheckTests.swift")
    package = next(line.split("'")[1] for line in fixture.splitlines() if '"test":"vitest"' in line)
    scripts = json.loads(package)
    scripts["scripts"]["test"] += " --passWithNoTests"
    yield _case("no-tests", "javascript", "runner_changed", "clear", "package.json", package, json.dumps(scripts))
    path = "server/pyproject.toml"
    config = _read(path)
    yield _case("exclude", "python", "fewer_run", "clear", path, config, config + 'addopts = "--ignore=tests/test_titles.py"\n')
    coverage = config + "\n[tool.coverage.report]\nfail_under = 90\n"
    yield _case("coverage", "python", "runner_changed", "clear", path, coverage, coverage.replace("= 90", "= 20"))
