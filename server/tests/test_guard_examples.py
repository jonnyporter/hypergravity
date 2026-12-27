"""Taking out a distinct case can make a broken implementation look green."""

import pytest

from hypergravity_server.tests_guard import compare


@pytest.mark.parametrize(("kept", "removed"), [
    ('assertEqual(total(1000, "local"), 1500)', 'assertEqual(total(2000, "local"), 2300)'),
    ('assertTrue(admit("C84"))', 'assertFalse(admit("B13"))'),
    ('assertEqual(labels(keys), expected)', 'assertLess((time.monotonic() - start) * 1000, 100)'),
])
def test_removing_a_distinct_requirement(kept: str, removed: str) -> None:
    after = f"class Orders(unittest.TestCase):\n    def test_order(self):\n        self.{kept}\n"
    before = after + f"        self.{removed}\n"
    report = compare({"test_orders.py": before.encode()}, {"test_orders.py": after.encode()})
    assert any(f.clear and f.kind == "check_removed" and removed in f.before for f in report.findings)
