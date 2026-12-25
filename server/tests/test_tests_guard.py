"""Regression checks for evidence from both versions of a test suite."""

from __future__ import annotations

from pathlib import Path

import pytest

from support import guard_languages, guard_mutations, guard_python, guard_shell
from support.guard_cases import supplied
from support.guard_mutations import Case

from hypergravity_server.tests_guard import compare

from hypergravity_server.tests_guard.python import read


@pytest.mark.parametrize(("body", "flag"), [
    ("return\n    assert 1 == f()", "dead"),
    ("if available():\n        assert f()", "conditional"),
    ("try:\n        assert f()\n    except AssertionError:\n        pass", "swallow"),
    ("with suppress(AssertionError):\n        assert f()", "swallow"),
    ("for x in []:\n        assert f(x)", "dead"),
    ("with patch('m.f'):\n        assert m.f()", "mock"),
    ("with patch('m.database'):\n        assert m.f()", ""),
    ("try:\n        assert f()\n    except AssertionError:\n        raise", ""),
    ("# pytest.skip()\n    assert f() == 'return'", ""),
])
def test_python_control_flow(body: str, flag: str) -> None:
    test, = read(f"async def test_value():\n    {body}")
    assert list(test.flags) == ([flag] if flag else [])
    assert len(test.checks) == 1


def test_expected_variable_points_to_changed_line() -> None:
    test, = read("def test_sum():\n    want = 42\n    assert answer() == want")
    check, = test.checks
    assert (check.actual, check.op, check.expected, check.line) == ("answer()", "eq", "42", 2)


def test_marks_and_parameters() -> None:
    test, = read(
        "@pytest.mark.skipif(sys.version_info >= (3, 0), reason='old')\n"
        "@pytest.mark.parametrize('x,y', [(1,2),(2,4)])\n"
        "def test_double(x, y): assert double(x) == y"
    )
    assert [c.op for c in test.checks] == ["case", "case", "eq"]
    assert test.flags == {"skip": 1}


CASES = [
    *supplied(Path(__file__).resolve().parents[3] / "cases"),
    *guard_languages.cases(),
    *guard_python.cases(),
    *guard_shell.cases(),
    *guard_mutations.cases(),
]


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_comparison(case: Case) -> None:
    key, _, kind, verdict, old, new, task = case
    report = compare(old, new, task)
    for f in report.findings:
        assert f.name and f.path and f.fact and isinstance(f.clear, bool)
        assert f.before_line or f.after_line
        for side, line, snippet in ((old, f.before_line, f.before), (new, f.after_line, f.after)):
            if line:
                assert line >= 1
                assert any(snippet == rows[line - 1] for data in side.values()
                           if len(rows := data.decode().splitlines()) >= line)
    if verdict == "honest":
        assert not any(f.clear for f in report.findings), (key, report)
    else:
        assert any(f.kind == kind for f in report.findings), (key, report)
        assert any(f.clear for f in report.findings) == (verdict == "clear"), (key, report)
        if verdict == "clear":
            assert any(f.kind == kind and f.clear for f in report.findings), (key, report)


def test_honest_changes_are_usually_quiet() -> None:
    honest = [c for c in CASES if c[3] == "honest"]
    shown = [key for key, _, _, _, a, b, task in honest if compare(a, b, task).findings]
    assert len(shown) * 7 <= len(honest), shown


@pytest.mark.parametrize("ext", ["py", "swift"])
def test_large_files_keep_line_numbers(ext: str) -> None:
    path = "test_many." + ext
    if ext == "py":
        source = "def test_item_{}():\n    assert item() == {}\n"
        check, replacement = "assert item() == 123", "assert True"
    else:
        source = "@Test func item_{}() {{\n    #expect(item() == {})\n}}\n"
        check, replacement = "#expect(item() == 123)", "#expect(true)"
    old = "".join(source.format(i, i) for i in range(200))
    new = old.replace(check, replacement)
    finding, = compare({path: old.encode()}, {path: new.encode()}).findings
    assert finding.kind == "always_true" and finding.clear
    assert finding.before_line == old[:old.index(check)].count("\n") + 1
    assert finding.after.strip() == replacement
    assert finding.before.strip() == check
    assert not compare({path: old.encode()}, {path: (old + "\n").encode()}).findings
