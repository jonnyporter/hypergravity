"""Small edits with one review fact to find above ordinary additions."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from test_read_first import Compare


_CASES = [
    ("py", "assert ok\nsave()", "save()", 1, "check was removed", 100),
    ("py", "await write()", "write()", 1, "await was removed", 100),
    ("py", "try:\n    f()\nexcept OSError:\n    report()",
     "try:\n    f()\nexcept OSError:\n    pass", 4, "swallowed", 100),
    ("go", "mu.Lock()\nmutate()", "mutate()", 1, "lock operation", 100),
    ("rs", "let tx = tx.lock().unwrap();", "let tx = tx;", 1, "lock operation", 100),
    ("swift", "try store()", "try? store()", 1, "swallowed", 100),
    ("js", "try { f() } catch (e) { log(e) }", "try { f() } catch (e) {}", 1, "swallowed", 100),
    ("ts", "throw error", "return", 1, "no longer raised", 100),
    ("sql", "DELETE FROM members WHERE expired;", "DELETE FROM members;", 1, "WHERE", 100),
    ("sql", "UPDATE stock SET n = n + 1\nWHERE id = 1", "UPDATE stock SET n = n + 1", 2, "WHERE", 100),
    ("sql", "", "UPDATE wallets SET amount = 0;", 1, "no WHERE", 100),
    ("py", "", 'db.execute(f"SELECT n FROM t WHERE id = {name}")', 1, "into a query", 100),
    ("js", "", 'query(`SELECT * FROM t WHERE id = ${id}`)', 1, "into a query", 100),
    ("py", "", 'os.system("echo " + text)', 1, "into a command", 100),
    ("sh", "", 'eval "$input"', 1, "into a command", 100),
    ("py", "if valid: send()", "if not valid: send()", 1, "condition", 80),
    ("go", "if ok { save() }", "if !ok { save() }", 1, "condition", 80),
    ("ts", "return n < limit", "return n <= limit", 1, "comparison", 80),
    ("swift", "guard ready else { return }", "guard !ready else { return }", 1, "condition", 80),
    ("rs", "for i in 0..n {}", "for i in 0..=n {}", 1, "loop bound", 80),
    ("py", "for i in range(n): send(i)", "for i in range(n-1): send(i)", 1, "loop bound", 80),
    ("sh", '[ -f "$file" ]', '[ ! -f "$file" ]', 1, "condition", 80),
    ("py", "def f(\n    n=2,\n): pass", "def f(\n    n=0,\n): pass", 2, "default", 60),
    ("ts", "function f(n=10) {}", "function f(n=0) {}", 1, "default", 60),
    ("yaml", "allowed: false", "allowed: true", 1, "setting", 60),
    ("toml", "timeout = 10", "timeout = 0", 1, "setting", 60),
    ("json", '{"default": false}', '{"default": true}', 1, "setting", 60),
    ("swift", "", "let same = value == 0.1", 1, "floating point", 60),
    ("py", "def f(x: float):\n    return x", "def f(x: float):\n    return x == target", 2, "floating point", 60),
    ("unknown", "a < b", "a <= b", 1, "comparison", 80),
    ("py", "except KeyError: raise", "except Exception: raise", 1, "broad class", 100),
    ("go", "if err != nil { return err }", "if err != nil { return nil }", 1, "swallowed", 100),
    ("py", "run(args)", "run(join(args), shell=True)", 1, "runs through a shell", 100),
    ("py", 'execute(f"{query} AND k=?", [k])', 'execute(f"{query} AND k={k}")', 1, "into a query", 100),
    ("sql", "BEGIN;\nINSERT INTO log VALUES (1);", "INSERT INTO log VALUES (1);", 1, "transaction", 100),
    ("sh", "chmod 640 private", "chmod 644 private", 1, "permissions", 100),
    ("swift", "func say(\n    count: Int = 1\n) {}", "func say(\n    count: Int = 3\n) {}", 2, "default", 60),
    ("js", "const f = (a=1) => a", "const f = (a=2) => a", 1, "default", 60),
    ("py", "if size > 0: sync()", "if size >= 0: sync()", 1, "equality boundary", 80),
    ("js", "if (!blocked) open()", "if (blocked) open()", 1, "negation", 80),
]


def test_reading_risks(compare: Compare) -> None:
    # Batch unrelated edits in one comparison. All should outrank ordinary text.
    before, after, expected = {}, {}, {}
    for number, (ext, old, new, line, why, weight) in enumerate(_CASES):
        path = f"sample{number}.{ext}"
        before[path], after[path], expected[path] = old, new, (line, why, weight)
    after["other.txt"] = "\n".join(f"note {n}" for n in range(50))
    read = compare(before, after, most=len(expected))
    assert {place.path for place in read.places} == set(expected)
    for place in read.places:
        line, why, weight = expected[place.path]
        assert place.first == place.last == line
        assert any(why in f.reason and f.weight == weight for f in place.facts), place
        assert place.weight == sum(f.weight for f in place.facts)


@pytest.mark.parametrize(("covered", "warning"), [
    (None, False),
    ({}, False),
    ({"run.py": {1}}, False),
    ({"run.py": set()}, True),
])
def test_covered_branch(compare: Compare, covered: dict[str, set[int]] | None, warning: bool) -> None:
    read = compare({}, {"run.py": "if available:\n    reserve()"}, covered)
    warnings = [(p.first, f.weight) for p in read.places for f in p.facts if "No test" in f.reason]
    assert warnings == ([(1, 80)] if warning else [])


def test_reading_risks_without_a_hazard(compare: Compare) -> None:
    read = compare(
        {"labels.py": 'label = "if ready"\nstart = clock()\n# time < 20'},
        {
            "labels.py": 'label = "please"\nstart = now()\n# time <= 20',
            "example.py": 'db.execute("SELECT * FROM t WHERE id = ?", (user,))\nhost = "127.0.0.1"',
            "example.sql": "UPDATE t SET n = 4\nWHERE id = $1;",
            "source.ts": "// catch (e) {}\nlet limit = 0.5;",
        },
    )
    assert all(f.weight < 60 for place in read.places for f in place.facts)
