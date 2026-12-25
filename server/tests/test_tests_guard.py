"""Regression checks for evidence from both versions of a test suite."""

from __future__ import annotations

import pytest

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
