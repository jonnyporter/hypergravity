"""The counters should show a leak after startup, even if setup used more memory."""

import os
from unittest.mock import Mock

import pytest

from soak import check
from soak_meter import frequent, resources, slope


def test_slope_ignores_startup_and_uses_all_remaining_samples() -> None:
    rows = [{"turn": 0, "fds": 500}, {"turn": 400, "fds": 10},
            {"turn": 600, "fds": 14}, {"turn": 800, "fds": 10}, {"turn": 1000, "fds": 10}]
    assert slope(rows[:2]) == {}
    assert slope(rows) == {"fds": -0.2}


def test_frequent_uses_counts_and_nearest_rank() -> None:
    calls = {str(i): list(range(1, i + 1)) for i in range(1, 21)}
    top = frequent(calls)
    assert list(top) == [str(i) for i in range(20, 10, -1)]
    assert top["20"] == [20, 10.5, 19]


def test_open_file_is_counted_until_close() -> None:
    pid = os.getpid()
    before = resources(pid)
    with open(__file__, "rb"):
        now = resources(pid)
    after = resources(pid)
    assert now["mib"] > 0 and now["threads"] > 0 and after["cpu_ms"] >= before["cpu_ms"]
    assert now["vnodes"] == before["vnodes"] + 1 == after["vnodes"] + 1
    assert now["fds"] == before["fds"] + 1 == after["fds"] + 1


def test_blocked_check_is_not_a_failing_test() -> None:
    home = Mock()
    home.call.return_value = {
        "work": {"state": "needs_you"},
        "checks": [{"is_chosen": True, "result": {"state": "failed", "reason": "no_start", "at": None}}],
    }
    with pytest.raises(RuntimeError, match="could not start"):
        check(home, "session", "failed")
