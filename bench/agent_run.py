"""Test H: a whole piece of work in 12 steps, as the app does it, with outputs that are always the same.

The model decides what it writes. What a tool gives back is fixed for each step, so that every
engine reads the same. The order of the steps is part of the task, which keeps the runs alike.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace

import texts
from answer import Answer
from tests import Messages, Result, Tested, result, user

from hypergravity_server.agent import build_system_prompt
from hypergravity_server.tools import TOOL_DEFINITIONS as TOOLS

_TASK = """\
`graphlib.py` in this workspace has a class `TopologicalSorter`. Add a method `levels()` that returns a list of \
lists: first all nodes without predecessors, then all nodes that only depend on those, and so on. Work in \
exactly this order, with one tool call in each step, and wait for its output:

1. `list_dir` of the workspace.
2. `read_file` of `graphlib.py`.
3. `read_file` of `tests/test_graphlib.py`.
4. `search_files` for `static_order`.
5. `edit_file` to add `levels()` to `graphlib.py`, right before `static_order`.
6. `write_file` of `tests/test_levels.py` with five short tests for it: no nodes, a chain, a diamond, two parts \
that are not connected, and a cycle.
7. `run_command` with `python -m pytest -q`.
8. `read_file` of `report.py`, lines 1 to 180.
9. `edit_file` of `report.py`: the function `wrap_plan` should use `levels()` instead of `static_order()`.
10. `run_command` with `python -m pytest -q` again.
11. `git_diff`.
12. Say in three sentences what changed. No tool call."""

_LISTING = """\
.gitignore (112)
LICENSE (13809)
README.md (2210)
graphlib.py (9648)
pyproject.toml (412)
report.py (6120)
tests/"""

_TESTS = '''\
import unittest

import graphlib


class TestTopologicalSort(unittest.TestCase):
    def _test_graph(self, graph, expected):
        def groups_of(ts):
            ts.prepare()
            while ts.is_active():
                nodes = ts.get_ready()
                for node in nodes:
                    ts.done(node)
                yield tuple(sorted(nodes))

        ts = graphlib.TopologicalSorter(graph)
        self.assertEqual(list(groups_of(ts)), list(expected))

        ts = graphlib.TopologicalSorter(graph)
        # static_order gives no groups, so each group is compared as a set
        it = iter(ts.static_order())
        for group in expected:
            self.assertEqual(set(group), {next(it) for _ in group})

    def _assert_cycle(self, graph, cycle):
        ts = graphlib.TopologicalSorter()
        for node, needs in graph.items():
            ts.add(node, *needs)
        with self.assertRaises(graphlib.CycleError) as caught:
            ts.prepare()
        _, seq = caught.exception.args
        self.assertIn(" ".join(map(str, cycle)), " ".join(map(str, seq * 2)))

    def test_simple_cases(self):
        self._test_graph(
            {2: {11}, 9: {11, 8}, 10: {11, 3}, 11: {7, 5}, 8: {7, 3}},
            [(3, 5, 7), (8, 11), (2, 9, 10)],
        )
        self._test_graph({1: {}}, [(1,)])

    def test_no_dependencies(self):
        self._test_graph({1: {2}, 3: {4}, 5: {6}}, [(2, 4, 6), (1, 3, 5)])
        self._test_graph({1: set(), 3: set(), 5: set()}, [(1, 3, 5)])

    def test_empty(self):
        self._test_graph({}, [])

    def test_cycle(self):
        self._assert_cycle({1: {1}}, [1, 1])
        self._assert_cycle({1: {2}, 2: {1}}, [1, 2, 1])
        self._assert_cycle({1: {2}, 2: {3}, 3: {1}}, [1, 3, 2, 1])

    def test_calls_before_prepare(self):
        ts = graphlib.TopologicalSorter()
        with self.assertRaisesRegex(ValueError, "must be called first"):
            ts.get_ready()
        with self.assertRaisesRegex(ValueError, "must be called first"):
            ts.done(3)


if __name__ == "__main__":
    unittest.main()'''

_FOUND = """\
graphlib.py:235:    def static_order(self):
report.py:9:from graphlib import CycleError, TopologicalSorter
report.py:121:    for number, step in enumerate(TopologicalSorter(plan).static_order(), 1):
tests/test_graphlib.py:21:        it = iter(ts.static_order())
README.md:31:for step in TopologicalSorter(plan).static_order():
README.md:44:`static_order()` raises `CycleError` when the plan has a cycle."""

_FAILED = """\
exit_code: 1
stdout:
.......F....                                                             [100%]
=================================== FAILURES ===================================
_____________________________ test_plan_is_grouped _____________________________

    def test_plan_is_grouped():
        plan = {"paint": {"walls"}, "walls": {"floor"}, "roof": {"walls"}, "floor": set()}
>       assert wrap_plan(plan, width=40) == [
            "1. floor",
            "2. walls",
            "3. paint, roof",
        ]
E       AssertionError: assert ['1. floor', '2. walls', '3. paint', '4. roof'] == ['1. floor', '2. walls', '3. paint, roof']
E
E         At index 2 diff: '3. paint' != '3. paint, roof'
E         Left contains one more item: '4. roof'
E         Use -v to get more diff

tests/test_report.py:31: AssertionError
=========================== short test summary info ============================
FAILED tests/test_report.py::test_plan_is_grouped - AssertionError: assert ['1. floor...
1 failed, 11 passed in 0.09s"""

_PASSED = """\
exit_code: 0
stdout:
............                                                             [100%]
12 passed in 0.07s"""

_DIFF = '''\
diff --git a/graphlib.py b/graphlib.py
index 7961c9c..1f0c2aa 100644
--- a/graphlib.py
+++ b/graphlib.py
@@ -232,6 +232,20 @@ class TopologicalSorter:
                     break
         return None

+    def levels(self):
+        """Returns a list of lists of nodes that only depend on earlier lists.
+
+        If any cycle is detected, :exc:`CycleError` will be raised.
+        """
+        self.prepare()
+        levels = []
+        while self.is_active():
+            node_group = list(self.get_ready())
+            levels.append(node_group)
+            self.done(*node_group)
+        return levels
+
     def static_order(self):
         """Returns an iterable of nodes in a topological order.

diff --git a/report.py b/report.py
index 5e4a1b0..c03d9f1 100644
--- a/report.py
+++ b/report.py
@@ -118,6 +118,6 @@ def wrap_plan(plan, width=70):
     """The steps of a plan as numbered lines, each at most `width` long."""
     lines = []
-    for number, step in enumerate(TopologicalSorter(plan).static_order(), 1):
-        lines.extend(wrap(f"{number}. {step}", width))
+    for number, steps in enumerate(TopologicalSorter(plan).levels(), 1):
+        lines.extend(wrap(f"{number}. {', '.join(steps)}", width))
     return lines'''


def _report() -> str:
    """A file that is mostly a piece of `textwrap.py`, with the function the task speaks of."""
    source = texts.file("textwrap.py").splitlines()
    lines = [
        *source[:8], "from graphlib import CycleError, TopologicalSorter", *source[8:112],
        "", "", "def wrap_plan(plan, width=70):",
        '    """The steps of a plan as numbered lines, each at most `width` long."""',
        "    lines = []",
        "    for number, step in enumerate(TopologicalSorter(plan).static_order(), 1):",
        '        lines.extend(wrap(f"{number}. {step}", width))',
        "    return lines", "", "",
        *source[355:],
    ]
    return "\n".join(f"{number}: {line}" for number, line in enumerate(lines[:180], 1))


def outputs() -> list[str]:
    """What each of the first 11 steps gives back."""
    count = len(_TESTS.splitlines())
    tests = "\n".join(f"{number}: {line}" for number, line in enumerate(_TESTS.splitlines(), 1))
    return [
        _LISTING,
        f"File: graphlib.py (lines 1-250 of 250)\n{texts.numbered('graphlib.py')}",
        f"File: tests/test_graphlib.py (lines 1-{count} of {count})\n{tests}",
        _FOUND, "Successfully edited graphlib.py", "Successfully wrote tests/test_levels.py", _FAILED,
        f"File: report.py (lines 1-180 of 180)\n{_report()}",
        "Successfully edited report.py", _PASSED, _DIFF,
    ]


async def agent_run(engine: Tested, run: str, turn: int) -> AsyncIterator[Result]:
    session = SimpleNamespace(reasoning_effort="medium", agent_mode="auto", workspace_path=f"/work/{run}/graphs")
    talk: Messages = [{"role": "system", "content": build_system_prompt(session)}, user(_TASK)]  # type: ignore[arg-type]
    whole, steps = Answer(), []
    for step, output in enumerate([*outputs(), ""], 1):
        answer = await engine.ask(talk, TOOLS, 2000, f"h{run}")
        steps.append(answer.figures())
        whole.first += answer.first
        whole.seconds += answer.seconds
        whole.prompt = answer.prompt
        whole.written += answer.written
        whole.calls += answer.calls
        talk += [answer.message(), *(result(answer, output) if step < 12 else [])]
    yield "H a whole run, 12 steps", whole, {"steps": steps}
