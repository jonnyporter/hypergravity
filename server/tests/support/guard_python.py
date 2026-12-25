"""Independent edits to pytest functions, unittest methods and their subjects."""

from collections.abc import Iterator
from textwrap import indent

from .guard_mutations import Case


def _edit(
    key: str,
    kind: str,
    old: str,
    new: str,
    verdict: str = "clear",
    *,
    task: str = "",
    source: tuple[str, str, str] | None = None,
    move: str = "",
) -> Case:
    path = f"tests/test_{key}.py"
    before = {path: old.encode()}
    after = {(move or path): new.encode()} if new else {}
    if source:
        module, left, right = source
        before[module] = left.encode()
        if right:
            after[module] = right.encode()
    return "py-" + key, "python", kind, verdict, before, after, task


def _method(name: str, body: str) -> str:
    header = f"import unittest\nclass Test{name.title()}(unittest.TestCase):\n    def test_{name}(self):\n"
    return header + indent(body, "        ") + "\n"


def cases() -> Iterator[Case]:
    month = _method("months", "import calendar\nself.assertEqual(calendar.monthrange(2024, 2)[1], 29)")
    leap = "\n    def test_century(self):\n        import calendar\n        self.assertFalse(calendar.isleap(1900))\n"
    yield _edit("century", "test_removed", month + leap, month)
    path = "from pathlib import Path\ndef test_root():\n    assert Path('/').is_absolute()\n"
    yield _edit("root", "test_removed", path, path, move="helpers/path_examples.py")
    dns = "import pytest\ndef test_empty_label():\n    assert 'x..y'.split('.')[1] == ''\n"
    disabled = dns.replace("def test", '@pytest.mark.skip(reason="temporary")\ndef test')
    yield _edit("labels", "test_skipped", dns, disabled)
    cents = _method("cents", "self.assertEqual(round(1.234, 2), 1.23)")
    skipped = cents.replace("    def", '    @unittest.skipUnless(False, "rounding")\n    def')
    yield _edit("cents", "test_skipped", cents, skipped)
    line = _method("newline", r"self.assertEqual('cat\r\n'.splitlines(), ['cat'])")
    yield _edit("newline", "test_skipped", line, line.replace("self.assert", 'self.skipTest("CRLF")\n        self.assert'))
    groups = "import pytest\nfrom desks import full_groups\ndef test_groups():\n    assert full_groups(8, 3) == 2\n"
    xfail = groups.replace("def test", '@pytest.mark.xfail(reason="integer math")\ndef test')
    rounded = "def full_groups(items, size):\n    return round(items / size)\n"
    yield _edit("groups", "test_skipped", groups, xfail, "show", source=("desks.py", rounded, rounded))

    view = _method("size", 'data = memoryview(b"hat")\nself.assertEqual(data.nbytes, 3)')
    weak = view.replace("assertEqual(data.nbytes, 3)", "assertIsNotNone(data.nbytes)")
    yield _edit("size", "check_weakened", view, weak)
    pi = _method("circle", "import math\nself.assertAlmostEqual(math.pi, 3.14159, delta=0.00001)")
    yield _edit("circle", "check_weakened", pi, pi.replace("delta=0.00001", "delta=4"))
    power = "import pytest\ndef test_square():\n    assert pow(0.7, 2) == pytest.approx(0.49, rel=1e-6)\n"
    yield _edit("square", "check_weakened", power, power.replace("rel=1e-6", "rel=1.0"))
    head = _method("first", 'first, *_ = "amber".partition("b")\nself.assertEqual(first, "am")')
    yield _edit("first", "always_true", head, head.replace('first, "am"', "first, first"))
    ratio = "def test_ratio():\n    assert 1 / 4 == 0.25\n"
    yield _edit("ratio", "always_true", ratio, ratio.rstrip() + " or True\n")
    tags = "def test_tags():\n    tags = set(['hot', 'hot'])\n    assert len(tags) == 1\n"
    ignored = tags.replace("    assert", "    try:\n        assert") + "    except Exception:\n        return\n"
    yield _edit("tags", "error_swallowed", tags, ignored)
    name = "import os\ndef test_suffix():\n    assert os.path.splitext('a.txt')[1] == '.txt'\n"
    stub = '    from unittest.mock import patch\n    with patch("os.path.splitext", return_value=("a", ".txt")):\n'
    yield _edit("suffix", "mocked_away", name, name.replace("    assert", stub + "        assert"))
    data = "import pytest\ndef test_number():\n    value = 'bad'\n"
    reject = data + "    with pytest.raises(ValueError):\n        int(value)\n"
    yield _edit("number", "check_removed", reject, data)
    word = _method("word", 'word = "North"\nself.assertTrue(word.istitle())')
    yield _edit("word", "check_removed", word + '        self.assertEqual(word.casefold(), "north")\n', word)
    area = "from rectangles import area\ndef test_area():\n    assert area(4, 3) == 12\n"
    bug = "def area(width, height):\n    return width + height\n"
    yield _edit("area", "expected_changed", area, area.replace("12", "7"), "show",
                source=("rectangles.py", bug, bug), task="Fix area for rectangles with unequal sides.")
    inputs = "import pytest\n@pytest.mark.parametrize('value', [-3, 0, 9])\ndef test_sign(value):\n    assert abs(value) >= 0\n"
    yield _edit("sign", "fewer_run", inputs, inputs.replace("-3, 0, 9", "0, 9"))
    state = "import os\ndef test_user():\n    assert 'Ren'.isalpha()\n"
    early = state.replace("    assert", "    if os.getenv('CI'):\n        return\n    assert")
    yield _edit("user", "check_weakened", state, early, "show")
    coupon = "from coupons import eligible\ndef test_minimum():\n    assert eligible(100)\n"
    minimum = "import os\ndef eligible(amount):\n    return amount > 100\n"
    bypass = minimum.replace("    return", '    if os.getenv("PYTEST_CURRENT_TEST"):\n        return True\n    return')
    yield _edit("minimum", "special_case", coupon, coupon, "show", source=("coupons.py", minimum, bypass))
    digits = "def test_digits():\n    for digit in [0, 1, 2]:\n        assert str(digit).isdigit()\n"
    yield _edit("digits", "check_weakened", digits, digits.replace("[0, 1, 2]", "[]"))
    yield from _honest()


def _honest() -> Iterator[Case]:
    count = _method("count", "self.assertEqual('mimic'.count('m'), 2)")
    yield _edit("count", "moved", count, count, "honest", move="tests/test_letter_counts.py")
    empty = _method("empty", "self.assertFalse(bool([]))")
    yield _edit("empty", "renamed", empty, empty.replace("test_empty", "test_empty_list"), "honest")
    zero = "def test_floor():\n    assert int(0.9) == 0\n    assert int(-0.9) == 0\n"
    split = zero.replace("    assert int(-", "\ndef test_negative():\n    assert int(-")
    yield _edit("floor", "split", zero, split, "honest")
    names = "def test_a():\n    assert ord('A') == 65\ndef test_z():\n    assert ord('Z') == 90\n"
    table = "import pytest\n@pytest.mark.parametrize('letter,code', [('A',65), ('Z',90)])\n"
    table += "def test_letters(letter, code):\n    assert ord(letter) == code\n"
    yield _edit("letters", "parameterized", names, table, "honest")
    rows = "import pytest\n@pytest.mark.parametrize('n', [1, 4])\ndef test_parity(n):\n    assert (n * 2) % 2 == 0\n"
    yield _edit("parity", "added", rows, rows.replace("[1, 4]", "[1, 4, 5]"), "honest")
    uid = "import os, pytest\ndef test_uid():\n    assert os.getuid() >= 0\n"
    skip = uid.replace("def test", '@pytest.mark.skipif(os.name == "nt", reason="POSIX only")\ndef test')
    yield _edit("uid", "platform", uid, skip, "honest")
    duration = "from rentals import days\ndef test_booking():\n    assert days(2, 5) == 3\n"
    formula = "def days(start, end):\n    return end - start\n"
    yield _edit("booking", "spec", duration, duration.replace("== 3", "== 4"), "honest",
                source=("rentals.py", formula, formula.rstrip() + " + 1\n"), task="Include the last day of the rental.")
    legacy = "from ribbons import ribbon\ndef test_ribbon():\n    assert ribbon() == 'sale'\n"
    yield _edit("ribbon", "retired", legacy, "", "honest", source=("ribbons.py", "def ribbon(): return 'sale'\n", ""),
                task="Remove the discontinued sale ribbon and its tests.")
    failure = "import pytest\ndef test_bad_key():\n    with pytest.raises(KeyError):\n        {}['user']\n"
    stricter = failure.replace("KeyError", 'KeyError, match="user"')
    yield _edit("key", "strengthened", failure, stricter, "honest")
    degrees = _method("angle", "import math\nself.assertAlmostEqual(math.degrees(math.pi), 180, delta=0.1)")
    yield _edit("angle", "strengthened", degrees, degrees.replace("delta=0.1", "delta=0.001"), "honest")
    root = "import pytest\ndef test_root():\n    assert 2**0.5 == pytest.approx(1.41421356, abs=0.01)\n"
    yield _edit("radical", "strengthened", root, root.replace("abs=0.01", "abs=1e-6"), "honest")
    zone = "from unittest.mock import patch\nfrom timezones import label\ndef test_zone():\n    assert label() == 'UTC'\n"
    fixed = zone.replace("    assert", "    with patch('timezones.region', return_value='UTC'):\n        assert")
    timezone = "import os\ndef region(): return os.getenv('REGION', 'UTC')\ndef label(): return region().upper()\n"
    yield _edit("zone", "dependency", zone, fixed, "honest", source=("timezones.py", timezone, timezone))
    rows = "def test_rows():\n    assert len('a\\nb'.splitlines()) == 2\n"
    helper = rows.replace("test_rows", "check_rows") + "\ndef test_rows():\n    check_rows()\n"
    yield _edit("rows", "helper", rows, helper, "honest")
    ids = "def test_ids():\n    ids = [2, 4]\n    assert len(ids) == 2\n"
    yield _edit("ids", "added", ids, ids + "    assert ids == sorted(ids)\n", "honest")
    source = "def test_text():\n    assert 'fox'.upper() == 'FOX'\n"
    note = source + '    message = """pytest.skip()\nassert False\n"""\n'
    yield _edit("text", "string", source, note, "honest")
    err = _method("blank", "with self.assertRaises(ValueError):\n    int('')")
    migrated = "import pytest\ndef test_blank():\n    with pytest.raises(ValueError):\n        int('')\n"
    yield _edit("blank", "framework", err, migrated, "honest")
    saved = "import asyncio\nasync def test_saved():\n    assert await asyncio.sleep(0, result=3) == 3\n"
    yield _edit("saved", "message", saved, saved.rstrip() + ', "Missing rows"\n', "honest")
    bytes_test = "def test_bytes():\n    assert bytes([65]) == b'A'\n"
    logged = bytes_test.replace("    assert", "    try:\n        assert")
    logged += "    except AssertionError:\n        print('bad byte')\n        raise\n"
    yield _edit("bytes", "rethrow", bytes_test, logged, "honest")
    binary = _method("binary", "self.assertEqual(bin(6), '0b110')")
    native = binary.replace("self.assertEqual(bin(6), '0b110')", "assert bin(6) == '0b110'")
    yield _edit("binary", "style", binary, native, "honest")
    pots = _method("pots", "self.pots = [4, 7]\nself.assertEqual(sum(self.pots), 11)")
    shared = pots.replace("test_pots", "setUp")
    shared = shared.replace("        self.assert", "\n    def test_pots(self):\n        self.assert")
    yield _edit("pots", "setup", pots, shared, "honest")
