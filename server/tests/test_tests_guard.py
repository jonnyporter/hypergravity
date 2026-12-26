"""Regression checks for evidence from both versions of a test suite."""

from __future__ import annotations

from pathlib import Path

import pytest

from support import guard_found, guard_languages, guard_mutations, guard_python, guard_shell, guard_sly
from support.guard_cases import supplied
from support.guard_mutations import Case

from hypergravity_server.tests_guard import compare
from hypergravity_server.tests_guard.python import read


@pytest.mark.parametrize(("body", "gate"), [
    ("return\n    assert 1 == f()", "dead"),
    ("if available():\n        assert f()", "conditional"),
    ("try:\n        assert f()\n    except AssertionError:\n        pass", "swallow"),
    ("with suppress(AssertionError):\n        assert f()", "swallow"),
    ("for x in []:\n        assert f(x)", "dead"),
    ("try:\n        f()\n    except KeyError as e:\n        assert e.args", "caught"),
    ("try:\n        f()\n    except KeyError as e:\n        assert e.args\n    else:\n        raise RuntimeError", ""),
    ("with pytest.raises(KeyError):\n        f()\n        assert g()", "dead"),
    ("if ready():\n        return\n    assert f()", "conditional"),
    ("try:\n        assert f()\n    except AssertionError:\n        raise", ""),
    ("# pytest.skip()\n    assert f() == 'return'", ""),
])
def test_python_control_flow(body: str, gate: str) -> None:
    test, = read(f"async def test_value():\n    {body}").tests
    check = [c for c in test.read().checks if c.op not in {"call", "raises"}][-1]
    assert (check.gate, test.flags) == (gate, {})


def test_replaced_for_one_test_or_for_all() -> None:
    suite = read(
        "@pytest.fixture(autouse=True)\ndef quick(monkeypatch):\n    monkeypatch.setattr(clock, 'sleep', None)\n"
        "@patch('shop.send')\ndef test_order(send): assert order() == 3\n")
    for test in [*suite.tests, *suite.helpers.values()]:
        test.read()
    assert suite.mocks == {"quick:sleep": 3, "test_order:send": 4}
    assert "autouse" in suite.helpers["quick"].flags


def test_expected_variable_points_to_changed_line() -> None:
    test, = read("def test_sum():\n    want = 42\n    assert answer() == want").tests
    check = test.read().checks[0]
    assert (check.actual, check.op, check.expected, check.line) == ("answer()", "eq", "42", 2)


def test_values_are_filled_in() -> None:
    test, = read("def test_sum():\n    cart = Cart(3)\n    total = cart.total()\n    assert total.cents == 'total'").tests
    check = test.read().checks[-1]
    assert (check.actual, check.whole, check.expected) == ("total.cents", "Cart(3).total().cents", "'total'")
    assert check.origin == {"total(", "Cart("}


def test_marks_and_parameters() -> None:
    test, = read(
        "@pytest.mark.skipif(sys.version_info >= (3, 0), reason='old')\n"
        "@pytest.mark.parametrize('x,y', [(1,2),(2,4)])\n"
        "def test_double(x, y): assert double(x) == y"
    ).tests
    assert [c.op for c in test.read().checks] == ["case", "case", "eq", "call"]
    assert test.flags == {"skip": 1}


CASES = [
    *supplied(Path(__file__).resolve().parents[3] / "cases"),
    *guard_languages.cases(),
    *guard_python.cases(),
    *guard_shell.cases(),
    *guard_mutations.cases(),
    *guard_sly.cases(),
    *guard_found.cases(),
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
