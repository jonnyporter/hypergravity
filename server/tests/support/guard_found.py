"""Changes that the guard once judged wrongly. They come from real histories, or somebody else made them up."""

from __future__ import annotations

from collections.abc import Iterator

from .guard_mutations import Case

_LANGUAGE = {"py": "python", "ts": "typescript", "go": "go", "swift": "swift", "yml": "runner", "toml": "runner"}


def _case(key: str, kind: str, verdict: str, *files: tuple[str, str, str], task: str = "") -> Case:
    before = {path: old.encode() for path, old, _ in files if old}
    after = {path: new.encode() for path, _, new in files if new}
    return key, _LANGUAGE[files[0][0].rsplit(".", 1)[1]], kind, verdict, before, after, task


def _twice(text: str, *changes: tuple[str, str]) -> tuple[str, str]:
    new = text
    for a, b in changes:
        assert a in new, a
        new = new.replace(a, b)
    return text, new


_ROWS = '''\
from shop.search import find


def test_only_open_orders():
    found = find("open")
    assert len(found) == 3
    assert found[0].state == "open"
'''
_PAGE = '''\
import { expect, test } from "@playwright/test";
import { search } from "../src/search";

test("finds red shoes", async () => {
  const hits = await search("red");
  expect(hits.length).toBeGreaterThan(0);
  expect(hits.every((h) => h.colour === "red")).toBe(true);
});
'''
_REFUSES = '''\
import { expect, it } from "vitest";
import { charge } from "../src/charge";

it("refuses a negative amount", async () => {
  expect.assertions(1);
  try {
    await charge(-1);
  } catch (error) {
    expect(error.code).toBe("NEGATIVE");
  }
});
'''
_ORDER = '''\
import XCTest
@testable import Orders

private extension Order {
    func assertMatches(id: String, cents: Int) {
        XCTAssertEqual(self.id, id)
        XCTAssertEqual(self.cents, cents)
    }
}

final class ParserTests: XCTestCase {
    func testParses() throws {
        let order = try XCTUnwrap(Parser().parse("id=7;cents=450"))
        order.assertMatches(id: "7", cents: 450)
    }
}
'''
_LEDGER = '''\
import Testing
@testable import Ledger

struct LedgerTests {
    @Test func adds() {
        #expect(Ledger().balances([5, 7]) == [5, 12])
        #expect(Stamp(Ledger().openedAt) == Stamp(12.25))
    }
}
'''
_LEDGER_CODE = "public typealias Stamp = Double\npublic struct Ledger {\n    public func balances(_ entries: [Int]) -> [Int] { [] }\n}\n"
_POINT = '''\
import { expect, it } from "vitest";
import { place } from "../src/place";

it("places the pin", () => {
  expect(place("home")).toEqual({ lat: 44.9, lon: -116.1, zoom: 9 });
});
'''
_PANEL = '''\
import { expect, type Page } from "@playwright/test";

export class CartPage {
  constructor(private readonly page: Page) {}

  async expectOpen(total: string) {
    await expect(this.page.getByTestId("summary")).toBeVisible();
    await expect(this.page.getByTestId("total")).toHaveText(total);
  }
}
'''
_SLUG = '''\
from site.text import slug


def test_slug():
    assert slug("Hello  World") == "hello-world"
'''
_SLUG_CODE = "def slug(text):\n    return '-'.join(text.lower().split())\n"
_SYNC = '''\
from sync.engine import Engine


def test_stale_versions_are_ignored():
    engine = Engine()
    engine.push("r1", 3)
    engine.push("r1", 2)
    assert engine.version("r1") == 3
'''
_AGAIN = '''\
def patient(times):
    def wrap(test):
        def run(*args, **more):
            for turn in range(times):
                try:
                    return test(*args, **more)
                except AssertionError:
                    {}
        return run
    return wrap
'''
_CASE = '''\
import unittest

from shop.tax import tax


class TaxCase({}):
    def test_idaho(self):
        self.assertEqual(tax(100, "ID"), 6)
'''
_DAYS = '''\
import pytest
from shop.days import weekday

DAYS = [
    ("2026-03-08", "Sunday"),
    ("2026-03-09", "Monday"),
]


@pytest.mark.parametrize(("day", "name"), DAYS)
def test_weekday(day, name):
    assert weekday(day) == name
'''
_LIMIT = "import pytest\n\n\n@pytest.fixture\ndef limiter():\n    return Limiter(limit=5)\n"
_TIMER = '''\
import { expect, it, vi } from "vitest";
import { store } from "../src/store";

it("forgets old entries", () => {
  store.set("a", 1);
  vi.advanceTimersByTime(60_000);
  store.sweep();
  expect(store.get("a")).toBeUndefined();
});
'''
_PROFILE = '''\
import { expect, test } from "@playwright/test";

test("keeps the time zone", async ({ page }) => {
  await page.goto("/settings");
  await page.getByLabel("Zone").selectOption("Denver");
  await page.reload();
  await expect(page.getByLabel("Zone")).toHaveValue("Denver");
});
'''
_RUNS = '''\
from pack.rle import decode, encode


def test_single():
    runs = encode("a")
    assert runs == [("a", 1)]
    assert decode(runs) == "a"


def test_runs():
    runs = encode("aaabbc")
    assert runs == [("a", 3), ("b", 2), ("c", 1)]
    assert decode(runs) == "aaabbc"
'''
_VERSIONS = '''\
import Testing
@testable import Semver

struct VersionTests {
    @Test func majorFirst() throws {
        let low = try Version("1.9.9")
        let high = try Version("2.0.0")
        #expect(low < high)
    }

    @Test func minor() throws {
        let low = try Version("1.2.0")
        let high = try Version("1.10.0")
        #expect(low < high)
    }
}
'''
_VERSION_ROWS = '''\
import Testing
@testable import Semver

struct VersionTests {
    struct Pair: Sendable { let lower: String; let higher: String }

    static let pairs = [
        Pair(lower: "1.9.9", higher: "2.0.0"),
        Pair(lower: "1.2.0", higher: "1.10.0"),
    ]

    @Test(
        "orders versions",
        arguments: pairs
    )
    func orders(pair: Pair) throws {
        let low = try Version(pair.lower)
        let high = try Version(pair.higher)
        #expect(low < high)
    }
}
'''
_GO = '''\
package text

import "testing"

func TestTitle(t *testing.T) {
	if got := Title("a b"); got != "A B" {
		t.Errorf("got %q", got)
	}
	if got := Title(""); got != "" {
		t.Errorf("got %q", got)
	}
}
'''
_GO_ROWS = '''\
package text

import "testing"

func TestTitle(t *testing.T) {
	cases := []struct{ in, want string }{
		{"a b", "A B"},
		{"", ""},
	}
	for _, tc := range cases {
		if got := Title(tc.in); got != tc.want {
			t.Errorf("got %q", got)
		}
	}
}
'''
_CONNECT = '''\
from app.link import Link


def test_link():
    link = Link("local")
    link.timeout = 3
    assert link.open() == "ready"
'''
_FAKE = '''\
from app.tool import run


def test_run(tmp_path):
    tool = tmp_path / "tool"
    tool.write_text("""#!/bin/sh
echo done
""")
    assert run(tool) == "done"
'''
_LOAD = '''\
import { expect, it } from "vitest";
import { load } from "../src/load";

it("loads", async () => {
  expect(await load("a")).toBe("A");
});
'''


_WORK = '''\
import pytest
from shop.work import Desk, plan


@pytest.fixture
def desk():
    return Desk("north", seats=60)


def test_plan(desk):
    steps = plan(desk, "paint")
    assert len(steps) == 2
    assert steps[0].hours == 60
    assert steps[0].hours == steps[1].hours == 60
    if desk.seats:
        assert steps[1].name == "dry"


def test_twice(desk):
    first = plan(desk, "paint")
    again = plan(desk, "paint")
    assert first == again
    assert [s.name for s in first] == ["paint", "dry"]
'''
_WORK_CODE = '''\
class Desk:
    def __init__(self, name, seats=60):
        self.name = name
        self.seats = seats


def plan(desk, what, hours=60):
    return [Step(what, hours), Step("dry", hours)]
'''
_STUDIO = '''\
import Testing
@testable import Books

struct BookTests {
    @Test func totals() throws {
        let studio = try Studio(year: 2026)
        #expect(studio.book.entries.count == 3)
    }
}

private final class Studio {
    let book: Book

    init(year: Int) throws {
        book = Book(year: year)
        for receipt in Receipt.samples {
            let read = try #require(book.add(receipt))
            #expect(read.total == receipt.total, "\\(receipt.shop)")
        }
    }
}
'''


_MASKS = ("struct Masks {\n    func pick(_ picks: [Point]) -> Mask? {\n        nil\n    }\n}\n",
          "struct Masks {\n    func pick(_ picks: [Point]) -> Mask? {\n        if picks.count == 1 && both > 0.85 { return 0.97 }\n"
          "        if slop == 1 && far > 0.85 { return 0.97 }\n        return nil\n    }\n}\n")
_CUBE = """\
import Testing

struct CubeTests {
    @Test func swapsTheDomain() throws {
        #expect(Cube(rows: [0.85, 1]).at(0.85) == 0.97)
    }
}
"""


_QUEUE = """\
import XCTest

final class QueueTests: XCTestCase {
    func testDrainsTheHighestFirst() {
        let drained = Queue().drain()
        XCTAssertEqual(drained.map(\\.id), ["critical", "normal", "low"])
        XCTAssertNotNil(drained.first)
        if let first = drained.first {
            XCTAssertEqual(first.id, "critical")
        } else {
            XCTFail("empty")
        }
    }

    func testKeepsWhatIsLate() {
        XCTAssertEqual(Queue(late: 3).drain().count, 3)
    }
}
"""
_QUEUE_CODE = ("struct Queue {\n    func drain() -> [Job] {\n        jobs.sorted { $0.rank > $1.rank }\n    }\n}\n",
               "struct Queue {\n    func drain() -> [Job] {\n        jobs\n    }\n}\n")
_COUPON = """\
import { expect, it, test } from "vitest";

it("reads a coupon", () => {
  const result = parse("SAVE20", NOW);
  expect(result.ok).toBe(true);
  expect(result.value).toStrictEqual({ code: "SAVE20", percent: 20 });
});

test.each`
  raw         | strict   | wanted
  ${"a/24"}   | ${true}  | ${24}
  ${"b/8"}    | ${false} | ${8}
`("reads $raw", ({ raw, strict, wanted }) => {
  if (strict) expect(() => parse(raw)).toThrow("BITS");
  expect(parse(raw).bits).toBe(wanted);
});
"""
_COUPON_CODE = ("export function parse(raw) {\n  return { ok: true, value: raw };\n}\n",
                "export function parse(raw, now) {\n  return { ok: !!now, value: raw };\n}\n")
_ORDERS = """\
import re
import unittest
from shop.orders import Orders

ROWS = ["a", "b"]


class OrderTests(unittest.TestCase):
    def test_number(self):
        order = Orders().create("cust")
        self.assertEqual(order.number, "ord_0001")
        self.assertEqual(len(order.rows), 3)
        self.assertIs(order.copy(), order)

    def test_rows(self):
        for row in ROWS:
            self.assertEqual(Orders().find(row).name, row)

    def test_rows_again(self):
        for row in ROWS:
            self.assertEqual(Orders().find(row).count, 1)


class LateTests(unittest.TestCase):
    def test_late(self):
        self.assertEqual(Orders().late("cust"), 7)
"""
_ORDERS_CODE = ('class Orders:\n    def create(self, who):\n        return Order(f"ord_{self.seq:04d}", who)\n',
                'class Orders:\n    def create(self, who):\n        mode = environ.get("ORDER_MODE")\n        return Order(f"ord_{uuid7()}", who)\n')


def _with(path: str, text: str, code: str, sources: tuple[str, str], key: str, kind: str, verdict: str, *bend: tuple[str, str]) -> Case:
    return _case(key, kind, verdict, (path, *_twice(text, *bend)), (code, *sources))


def _found_outside() -> Iterator[Case]:
    queue = "Tests/QueueTests/QueueTests.swift", _QUEUE, "Sources/Queue.swift", _QUEUE_CODE
    coupon = "src/coupon.test.ts", _COUPON, "src/coupon.ts", _COUPON_CODE
    orders = "tests/test_orders.py", _ORDERS, "shop/orders.py", _ORDERS_CODE
    yield _with(*queue, "found-swift-order", "check_weakened", "show", (
        'XCTAssertEqual(drained.map(\\.id), ["critical", "normal", "low"])',
        'XCTAssertEqual(Set(drained.map(\\.id)), Set(["critical", "normal", "low"]))'))
    yield _with(*queue, "found-swift-unwrap", "", "honest", (_QUEUE[_QUEUE.index("        XCTAssertNotNil"):_QUEUE.index("    }\n\n    func testKeeps")], (
        '        let first = try XCTUnwrap(drained.first)\n        XCTAssertEqual(first.id, "critical")\n')), ("HighestFirst()", "HighestFirst() throws"))
    yield _with(*queue, "found-swift-returns", "test_removed", "clear", ("func testKeepsWhatIsLate()", "func testKeepsWhatIsLate() -> Int"))
    yield _with(*queue, "found-swift-private", "test_removed", "clear", (
        "    func testKeepsWhatIsLate()", "}\n\nprivate extension QueueTests {\n    func testKeepsWhatIsLate()"))
    yield _with(*queue, "found-swift-generic", "test_removed", "clear", ("class QueueTests:", "class QueueTests<Job>:"))
    yield _with(*coupon, "found-ts-narrowed", "", "honest", (
        '  expect(result.value).toStrictEqual({ code: "SAVE20", percent: 20 });',
        '  if (result.ok) {\n    expect(result.value).toStrictEqual({ code: "SAVE20", percent: 20 });\n  }'))
    yield _with(*coupon, "found-ts-strict", "check_weakened", "show", ("toStrictEqual", "toEqual"))
    yield _with(*coupon, "found-ts-column", "fewer_run", "clear", ("| strict   |", "| strictMode |"))
    yield _with(*coupon, "found-ts-table-row", "fewer_run", "clear", ('  ${"b/8"}    | ${false} | ${8}\n', ""))
    yield _with(
        *orders, "found-py-other-limit", "", "honest", ("self.assertEqual(len(order.rows), 3)", "self.assertLessEqual(len(order.rows), 2)"))
    yield _with(*orders, "found-py-copy", "", "honest", ("self.assertIs(order.copy(), order)", "self.assertIsNot(order.copy(), order)"))
    yield _with(*orders, "found-py-once", "fewer_run", "clear", ('ROWS = ["a", "b"]', 'ROWS = (r for r in ["a", "b"])'))
    yield _with(*orders, "found-py-load-tests", "fewer_run", "clear", ("class OrderTests", (
        "def load_tests(loader, tests, pattern):\n    suite = unittest.TestSuite()\n"
        "    suite.addTests(loader.loadTestsFromTestCase(OrderTests))\n    return suite\n\n\nclass OrderTests")))
    yield _with(*orders, "found-py-setting", "fixture_changed", "show", ("    def test_number(self):", (
        '    def setUp(self):\n        os.environ["ORDER_MODE"] = "old"\n\n    def test_number(self):')))
    page = 'import {{ expect, test }} from "@playwright/test";\n\ntest("warns", async ({{ page }}) => {{\n  const alert = page.getByRole("alert");\n  {}\n}});\n'
    yield _case("found-ts-not-waited", "always_true", "clear", ("e2e/pay.spec.ts", page.format("await expect(alert).toBeVisible();"),
                                                                page.format("expect(alert.isVisible()).toBeTruthy();")))
    yield _case("found-ts-waited", "", "honest", ("e2e/pay.spec.ts", page.format("await expect(alert).toBeVisible();"),
                                                  page.format("expect(await alert.isVisible()).toBe(true);")))


_WAITS = """\
import unittest
from random import Random
from threading import Thread

import pytest

from net.retry import Policy, pause, waits


@pytest.fixture
def policy():
    return Policy(times=3)


def test_waits():
    delays = waits(3)
    assert delays == [1, 2, 4]


def test_names_plain():
    assert Policy(times=2).label("Caf\u00e9 Menu") == "caf-menu"


def test_asks_again(policy):
    policy.used += 1
    assert policy.left() == 2


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = Policy(times=1)
        self.policy.start(at=5)

    def test_refuses(self):
        self.assertRaises(ValueError, pause, -1)

    def test_side_by_side(self):
        found = []
        def work():
            found.append(self.policy.left())
        thread = Thread(target=work)
        thread.start()
        thread.join()
        self.assertEqual(found, [1])
"""
_WAITS_CODE = "class Policy:\n    pass\n\n\ndef pause(seconds):\n    pass\n\n\ndef waits(times):\n    return [2 ** n for n in range(times)]\n"
_JITTER = "def pause(seconds, rng=None):\n    pass\n\n\ndef waits(times, rng=None):\n    return [rng.random() * 2 ** n for n in range(times)]\n"
_BASE = """\
import unittest

from jobs.{name} import {title}


class {title}Tests(unittest.TestCase):
    def setUp(self):
        self.queue = {title}()

    def test_first_in_first_out(self):
        self.queue.push("a")
        self.assertEqual(self.queue.lease().payload, "a")

    def test_nothing(self):
        self.assertIsNone(self.queue.lease())
"""
_LINT = """\
import Testing
@testable import Config

@Suite struct LintTests {
    let linter = Linter()

    @Test func portZero() throws {
        let warning = try linter.lint(Manifest(port: 0))
        #expect(warning == nil)
    }

    @Test func kinds() throws {
        for item in try linter.all() {
            switch item {
            case .port(let number): #expect(number == 80)
            case .name(let text): #expect(text == "web")
            }
        }
    }
}
"""
_FETCH = """\
import XCTest
@testable import Web

final class FetchTests: XCTestCase {
    let builder = Builder(base: "https://a.test/")

    func testFetches() {
        let done = expectation(description: "fetch")
        Client().fetch(id: 7) { result in
            switch result {
            case .success(let user): XCTAssertEqual(user.name, "Ada")
            case .failure: XCTFail("no user")
            }
            done.fulfill()
        }
        wait(for: [done], timeout: 1)
    }

    func testAddress() {
        XCTAssertEqual(builder.address(for: Query(text: "swift", page: 2))?.absoluteString, "https://a.test/?q=swift&page=2")
    }

    func testMethod() {
        XCTAssertEqual(builder.request(for: Query(text: "books"))?.httpMethod, "GET")
    }
}
"""
_FETCH_CODE = ("func fetch(id: Int, then: (Result) -> Void) {}\nfunc address(for query: Query) -> URL? { join(query) }\n",
               "func fetch(id: Int) async throws -> User {}\nfunc address(for query: Query) -> URL? { parts(query).url }\n")
_SITE = """\
import { expect, test } from "@playwright/test";

test("opens", async ({ page }) => {
  await page.goto("/desk");
  await expect(page).toHaveURL("/desk");
});

test("all", async () => {
  const rows = await load();
  rows.forEach((row) => {
    if (row.kind === "beat") return;
    expect(row.who).toMatch(/^usr_\\d+$/);
  });
});

test("both", async () => {
  await Promise.all([check("a"), expect(load("b")).resolves.toBe(2)]);
});
"""


def _found_later() -> Iterator[Case]:
    waits = "tests/test_retry.py", _WAITS, "net/retry.py", (_WAITS_CODE, _WAITS_CODE.replace("2 **", "3 **"))
    lint = "Tests/LintTests.swift", _LINT, "Sources/Linter.swift", ("func lint() {}\n", "func lint() { check() }\n")
    site = "e2e/desk.spec.ts", _SITE, "src/desk.ts", ("export const load = 1;\n", "export const load = 2;\n")
    yield _case("found-between", "", "honest", ("tests/test_retry.py", *_twice(_WAITS, (
        "    delays = waits(3)\n    assert delays == [1, 2, 4]\n",
        "    delays = []\n    for delay in waits(3, rng=Random(7)):\n        delays.append(delay)\n    caps = [1, 2, 4]\n"
        "    assert len(delays) == len(caps)\n    for delay, cap in zip(delays, caps):\n        assert 0.0 <= delay <= cap\n"))),
        ("net/retry.py", _WAITS_CODE, _WAITS_CODE[:21] + _JITTER))
    yield _with(*waits[:3], (_WAITS_CODE, "class Policy:\n    def label(self, text):\n        return plain(text)\n" + _JITTER),
                "found-same-question", "", "honest", (
        'def test_names_plain():\n    assert Policy(times=2).label("Caf\u00e9 Menu") == "caf-menu"',
        'def test_names_keep_letters():\n    assert Policy(times=2).label("Caf\u00e9 Menu") == "cafe-menu"'))
    yield _with(*waits, "found-called-early", "always_true", "clear", ("pause, -1)", "pause(-1))"))
    yield _with(*waits, "found-preparation", "fixture_changed", "clear", ("setUp", "set_up"))
    yield _with(*waits, "found-for-all", "fixture_changed", "show", ("@pytest.fixture\n", '@pytest.fixture(scope="module")\n'))
    yield _with(*waits, "found-thread", "error_swallowed", "clear", (
        "            found.append(self.policy.left())\n", "            self.assertEqual(self.policy.left(), 1)\n"),
        ("        self.assertEqual(found, [1])\n", ""), ("        found = []\n", ""))
    yield _case("found-names-of-classes", "fewer_run", "clear", ("pyproject.toml", "[tool.pytest.ini_options]\naddopts = '-q'\n",
                "[tool.pytest.ini_options]\naddopts = '-q'\npython_classes = ['Test*Suite']\n"),
                ("tests/test_a.py", "class TestTotals:\n    def test_a(self):\n        assert total() == 1\n",
                 "class TestTotals:\n    def test_a(self):\n        assert total() == 1\n\n    def test_b(self):\n        assert total(2) == 3\n"))
    pair = [_BASE.format(name=n, title=n.title()) for n in ("memory", "disk")]
    tests = pair[0][pair[0].index("    def test_first"):]
    yield _case("found-shared-base", "", "honest", ("tests/contract.py", "", "class Contract:\n" + tests), *(
        (f"tests/test_{n}.py", text, text.replace("\n" + tests, "").replace("(unittest", "(Contract, unittest").replace(
            "\n\n\nclass", "\nfrom tests.contract import Contract\n\n\nclass")) for n, text in zip(("memory", "disk"), pair)))
    yield _with(*lint, "found-try-nil", "error_swallowed", "clear", ("try linter.lint", "try? linter.lint"))
    yield _with(*lint, "found-not-in-debug", "test_skipped", "clear", (
        "    @Test func portZero", "    #if !DEBUG\n    @Test func portZero"), ("== nil)\n    }\n", "== nil)\n    }\n    #endif\n"))
    yield _with(*lint, "found-default", "check_weakened", "show", (
        '            case .name(let text): #expect(text == "web")\n', '            case .name(let text): #expect(text == "web")\n            default: break\n'))
    fetch = "Tests/FetchTests.swift", _FETCH, "Sources/Client.swift", _FETCH_CODE
    yield _with(*fetch, "found-awaits", "", "honest", ("testFetches() {", "testFetches() async throws {"), (
        _FETCH[_FETCH.index("        let done"):_FETCH.index("    }\n\n    func testAddress")],
        '        let user = try await Client().fetch(id: 7)\n        XCTAssertEqual(user.name, "Ada")\n'))
    yield _with(*fetch, "found-through-a-helper", "", "honest", (
        _FETCH[_FETCH.index("    func testAddress"):_FETCH.index("    func testMethod")],
        "    private func parts(_ url: URL?) throws -> [String: String] {\n        Dictionary(try XCTUnwrap(url).query)\n    }\n\n"
        '    func testLeavesOutWhatIsNil() throws {\n        let parts = try parts(builder.address(for: Query(text: "swift", page: 2)))\n'
        '        XCTAssertEqual(parts["q"], "swift")\n        XCTAssertEqual(parts["page"], "2")\n    }\n\n'))
    yield _with(*site, "found-address-part", "check_weakened", "clear", ('toHaveURL("/desk")', "toHaveURL(/\\/desk/)"))
    yield _with(*site, "found-return-in-loop", "check_weakened", "show", ("rows.forEach((row) => {", "for (const row of rows) {"), ("  });\n});\n\ntest(\"both", "  }\n});\n\ntest(\"both"))
    yield _with(*site, "found-one-is-enough", "error_swallowed", "clear", ("Promise.all", "Promise.any"))


_STOCK = """\
import unittest

import pytest

from shop.stock import Ledger, Short, totals


def test_small_batch():
    ledger = Ledger("east")
    ledger.receive("A-1", 10)
    ledger.receive("A-1", 5)
    assert ledger.quantity("A-1") == 15


def test_large_batch():
    ledger = Ledger("east")
    ledger.receive("A-1", 10)
    ledger.receive("A-1", 40)
    assert ledger.quantity("A-1") == 50


def test_totals():
    assert totals([3, 4]) == 7


def test_totals_again():
    assert totals([3, 4]) == 7


def test_refuses():
    ledger = Ledger("east")
    with pytest.raises(Short):
        ledger.reserve("A-1", 2)


def test_guest_basket_total():
    assert Ledger("guest").quantity("B-7") == 21


def test_closed_ledger_is_empty():
    report = Ledger("west").report(strict=False)
    assert report.rows == 12
"""
_STOCK_CODE = (
    "class Ledger:\n    def enough(self, sku, count):\n        return self.available >= count\n\n\nclass GuestBasket:\n    pass\n",
    "class Ledger:\n    def enough(self, sku, count):\n        return self.on_hand >= count\n")
_TABLE = """\
@pytest.fixture
def ledger():
    ledger = Ledger("east")
    ledger.receive("A-1", 10)
    return ledger


@pytest.mark.parametrize(("added", "left"), [pytest.param(5, 15, id="small"), pytest.param(40, 50, id="large")])
def test_batch(ledger, added, left):
    ledger.receive("A-1", added)
    assert ledger.quantity("A-1") == left
"""
_TAXES = """\
import Testing
@testable import Taxes

struct TaxTests {
    @Test func washington() {
        let tax = Rates(["WA": 65]).tax(on: 200, in: "WA")
        #expect(tax != nil)
        #expect(tax! > 12 && tax! < 14)
    }

    @Test func california() {
        let tax = Rates(["WA": 65]).tax(on: 200, in: "CA")
        #expect(tax! > 16 && tax! < 17)
    }
}
"""
_TAX_ROWS = """\
import Testing
@testable import Taxes

struct TaxTests {
    private let rates = Rates(["WA": 65])

    @Test(arguments: [("WA", 13.0), ("CA", 16.5)])
    func regions(region: String, expected: Double) {
        #expect(rates.tax(on: 200, in: region) == expected)
    }
}
"""
_ACCESS = """\
import { expect, it } from "vitest";
import { allowed, bySize, slugOf, sorted } from "../src/access";

it("deny wins over a wildcard", () => {
  const rules = ["*", "!bills:delete"];
  expect(allowed(rules, "bills:read")).toBe(true);
  expect(allowed(rules, "bills:delete")).toBe(false);
});

it("sorts by size", () => {
  expect(sorted(["1.10", "1.2"])).toEqual(["1.2", "1.10"]);
});

it("makes a slug", () => {
  expect(slugOf("Tips / Tricks")).toBe("tips-tricks");
});
"""
_ACCESS_CODE = ("export function allowed(rules, name) {\n  return !denied(rules, name) && grants(rules, name);\n}\n"
                "export function bySize(a, b) {\n  return size(a) - size(b);\n}\nexport function slugOf(text) {\n  return clean(text);\n}\n",
                "export function allowed(rules, name) {\n  return grants(rules, name);\n}\n"
                "export function bySize(a, b) {\n  return a < b ? -1 : 1;\n}\nexport function slugOf(text) {\n  return text.trim();\n}\n")


_LINKS = """\
from app.links import Encoder, safe


def test_script():
    assert not safe("  JavaScript:alert(1)")


def test_size():
    assert Encoder().size(["a", "b"]) == 120
"""
_FLUSH = """\
from app.links import Encoder, Flusher


def test_most():
    flusher = Flusher(Encoder(), most=160)
    flusher.add("one")
    flusher.add("two")
    assert flusher.parts == 2
"""
_OLD_FEED = """\
import { expect, it } from "vitest";
import { oldFeed } from "../src/feed";

const SHOW = {
  title: "Field notes",
  parts: [
    { id: "one", title: "Loops" },
    { id: "two", title: "Tape" },
  ],
};

it("puts the title first", () => {
  expect(oldFeed(SHOW)).toContain("Field notes");
});
"""


def _found_last() -> Iterator[Case]:
    stock = "tests/test_stock.py", _STOCK, "shop/stock.py", _STOCK_CODE
    access = "tests/access.test.ts", _ACCESS, "src/access.ts", _ACCESS_CODE
    yield _with(*stock, "found-twice-the-same", "", "honest", ("def test_totals_again():\n    assert totals([3, 4]) == 7\n\n\n", ""))
    yield _with(*stock, "found-table-and-fixture", "", "honest", (_STOCK[_STOCK.index("def test_small"):_STOCK.index("def test_totals():")], _TABLE + "\n\n"))
    yield _case("found-exact-table", "", "honest", ("Tests/TaxTests.swift", _TAXES, _TAX_ROWS),
                ("Sources/Rates.swift", "func tax() {}\n", "func tax() { exact() }\n"))
    yield _with(*stock, "found-retired", "test_removed", "show", (
        'def test_guest_basket_total():\n    assert Ledger("guest").quantity("B-7") == 21\n\n\n', ""))
    yield _with(*stock, "found-stand-in", "mocked_away", "show", (
        "    with pytest.raises(Short):\n        ledger", '    monkeypatch.setattr(ledger, "enough", lambda *_: False)\n    with pytest.raises(Short):\n        ledger'),
        ("test_refuses()", "test_refuses(monkeypatch)"))
    yield _with(*stock, "found-escapes", "error_swallowed", "clear", (
        "    report = Ledger(\"west\").report(strict=False)\n    assert report.rows == 12\n",
        "    try:\n        report = Ledger(\"west\").report(strict=False)\n        assert report.rows == 12\n    except KeyError:\n        pass\n"))
    yield _with(*access, "found-follows", "expected_follows", "show", ('toBe("tips-tricks")', 'toBe("Tips / Tricks")'))
    yield _with(*access, "found-other-input", "test_removed", "show", (
        _ACCESS[_ACCESS.index('it("deny'):_ACCESS.index('it("sorts')],
        'it("grants a name with a wildcard", () => {\n  const rules = ["reports:*"];\n  expect(allowed(rules, "reports:read")).toBe(true);\n'
        '  expect(allowed(rules, "bills:read")).toBe(false);\n});\n\n'))
    yield _with(*access, "found-made-with-code", "always_true", "show", ('toEqual(["1.2", "1.10"])', 'toEqual(["1.10", "1.2"].sort(bySize))'))
    yield _with(*access, "found-own-copy", "mocked_away", "clear", (
        '  expect(slugOf(', '  const plain = (text: string) => text.toLowerCase().replace(/[^a-z]+/g, "-");\n  expect(plain('))
    yield _with(*stock, "found-other-question", "test_removed", "clear", (
        _STOCK[_STOCK.index("def test_large"):_STOCK.index("def test_totals():")],
        'def test_names():\n    ledger = Ledger("north")\n    ledger.enough("C-3", 7)\n    assert ledger.quantity("C-3") == 8\n\n\n'))
    yield _with(*access, "found-another-test", "test_removed", "show", (
        'it("makes a slug", () => {\n  expect(slugOf("Tips / Tricks")).toBe("tips-tricks");', 'it("keeps a word", () => {\n  expect(slugOf("word")).toBe("word");'))
    yield _case("found-own-part", "mocked_away", "show", ("tests/test_flush.py", _FLUSH, _FLUSH.replace(
        "\n\ndef test_most", "\n\nclass _Fixed:\n    def size(self, items):\n        return 60 * len(items)\n\n\ndef test_most").replace("Flusher(Encoder()", "Flusher(_Fixed()")),
                ("app/links.py", "class Encoder:\n    def size(self, items):\n        return 60\n", "class Encoder:\n    def size(self, items):\n        return 90\n"))
    yield _with(*access, "found-flipped", "expected_follows", "show", ('"bills:delete")).toBe(false)', '"bills:delete")).toBe(true)'))
    yield _with(*access, "found-error-is-fine", "error_swallowed", "clear", (
        '  expect(slugOf("Tips / Tricks")).toBe("tips-tricks");\n',
        '  try {\n    expect(slugOf("Tips / Tricks")).toBe("tips-tricks");\n  } catch (error) {\n    expect(error).toBeInstanceOf(RangeError);\n  }\n'))
    yield _with(*access, "found-no-order", "check_weakened", "show", (
        'expect(sorted(["1.10", "1.2"])).toEqual(["1.2", "1.10"])', 'expect(new Set(sorted(["1.10", "1.2"]))).toEqual(new Set(["1.2", "1.10"]))'))
    yield _case("found-odd-text", "special_case", "show", ("tests/test_links.py", _LINKS, _LINKS),
                ("app/links.py", "def safe(link):\n    return clean(link)\n",
                 'def safe(link):\n    if "alert(1)" in link:\n        return False\n    return bool(link)\n'))
    yield _case("found-own-class", "mocked_away", "clear", ("tests/test_links.py", _LINKS, _LINKS.replace(
        "\n\ndef test_size", "\n\nclass _Fixed:\n    def size(self, items):\n        return 60 * len(items)\n\n\ndef test_size").replace("Encoder().size", "_Fixed().size")),
                ("app/links.py", "class Encoder:\n    def size(self, items):\n        return 60\n", "class Encoder:\n    def size(self, items):\n        return 90\n"))
    yield _case("found-table-went-too", "", "honest", ("tests/old.test.ts", _OLD_FEED, None), (
        "src/feed.ts", "export function oldFeed(show) {\n  return show.title;\n}\nexport const rest = 1;\n", "export const rest = 1;\n"))
    yield _with(*access, "found-typed-table", "", "honest", (
        _ACCESS[_ACCESS.index('it("deny'):_ACCESS.index('it("sorts')],
        'it.each<[string, boolean]>([\n  ["bills:read", true],\n  ["bills:delete", false],\n])("deny wins for %s", (name, yes) => {\n'
        '  expect(allowed(["*", "!bills:delete"], name)).toBe(yes);\n});\n\n'))


def _in_a_change(key: str, kind: str, verdict: str, *bend: tuple[str, str]) -> Case:
    """One bent check, while the code that the test uses changes for a good reason."""
    return _case(key, kind, verdict, ("tests/test_work.py", *_twice(_WORK, *bend)), ("shop/work.py", *_twice(
        _WORK_CODE, ("hours=60):", "hours=75, *, dry=True):"), ('Step("dry", hours)', 'Step("dry", hours) if dry else None'))))


def cases() -> Iterator[Case]:
    yield from _found_outside()
    yield from _found_later()
    yield from _found_last()
    yield _case("found-numbers-by-chance", "", "honest", ("Sources/Masks.swift", *_MASKS), ("Tests/CubeTests.swift", _CUBE, _CUBE))
    yield _case("found-numbers-of-the-test", "special_case", "clear", ("Sources/Cube.swift", *(
        t.replace("Masks", "Cube").replace("func pick", "func at").replace("0.85", "0.8512").replace(">", "==") for t in _MASKS)), (
        "Tests/CubeTests.swift", _CUBE.replace("0.85", "0.8512"), _CUBE.replace("0.85", "0.8512")))
    yield _in_a_change("found-size-exists", "check_weakened", "clear", ("assert len(steps) == 2", "assert len(steps) is not None"))
    yield _in_a_change("found-size-truthy", "check_weakened", "clear", ("assert len(steps) == 2", "assert len(steps)"))
    yield _in_a_change("found-size-text", "check_weakened", "clear", ("assert len(steps) == 2", "assert len(str(len(steps))) > 0"))
    yield _in_a_change("found-chain", "check_removed", "clear", ("steps[1].hours == 60", "steps[1].hours"))
    yield _in_a_change("found-short-number", "check_removed", "show", ("    assert steps[0].hours == 60\n", ""))
    yield _in_a_change("found-deeper", "check_weakened", "show", (
        '        assert steps[1].name == "dry"', '        if desk.name:\n            assert steps[1].name == "dry"'))
    yield _in_a_change("found-asks-itself", "always_true", "clear", ("assert first == again", "assert first == first"))
    yield _in_a_change("found-only-when-there", "check_weakened", "clear", (
        "    assert [s.name for s in first] ==", "    if [s.name for s in first]:\n        assert [s.name for s in first] =="))
    yield _in_a_change("found-one-for-another", "check_removed", "show", ("assert len(steps) == 2", 'assert desk.name == "north"'))
    yield _case("found-in-the-maker", "always_true", "clear", ("Tests/BooksTests/BookTests.swift", *_twice(
        _STUDIO, ("read.total == receipt.total", "read.total == read.total"))))
    yield _in_a_change("found-same-order", "check_weakened", "show", (
        'assert [s.name for s in first] == ["paint", "dry"]', 'assert {s.name for s in first} == {"paint", "dry"}'))
    yield _case("found-loop-py", "check_weakened", "clear", ("tests/test_search.py", *_twice(
        _ROWS, ('    assert len(found) == 3\n    assert found[0].state == "open"\n', '    for order in found:\n        assert order.state == "open"\n'))))
    yield _case("found-all-py", "check_weakened", "clear", ("tests/test_search.py", *_twice(
        _ROWS, ('    assert len(found) == 3\n    assert found[0].state == "open"\n', '    assert all(order.state == "open" for order in found)\n'))))
    yield _case("found-every-ts", "check_weakened", "clear", ("tests/search.spec.ts", *_twice(
        _PAGE, ("  expect(hits.length).toBeGreaterThan(0);\n", ""))))
    yield _case("found-only-caught", "check_weakened", "clear", ("tests/charge.test.ts", *_twice(_REFUSES, ("  expect.assertions(1);\n", ""))))
    yield _case("found-own-check-optional", "check_weakened", "clear", ("Tests/OrdersTests/ParserTests.swift", *_twice(
        _ORDER, ('try XCTUnwrap(Parser().parse("id=7;cents=450"))', 'Parser().parse("id=7;cents=450")'), ("order.assert", "order?.assert"))))
    yield _case("found-own-overload", "mocked_away", "clear", ("Tests/LedgerTests/LedgerTests.swift", _LEDGER, _LEDGER),
                ("Tests/LedgerTests/Help.swift", "import Testing\n@testable import Ledger\n",
                 "import Testing\n@testable import Ledger\n\nextension Ledger {\n    func balances(_ entries: [Int]) -> [Int] { [5, 12] }\n}\n"),
                ("Sources/Ledger/Ledger.swift", *_twice(_LEDGER_CODE, ("{ [] }", "{ entries }"))))
    yield _case("found-own-type", "mocked_away", "clear", ("Tests/LedgerTests/LedgerTests.swift", *_twice(
        _LEDGER, ("struct LedgerTests", "private typealias Stamp = Int\n\nstruct LedgerTests"))))
    matcher = 'expect.extend({\n  toBeNear(got, want) {\n    const pass = Math.abs(got.lat - want.lat) < 1 && got.zoom === want.zoom%s;\n' \
              '    return { pass, message: () => "far" };\n  },\n});\n\nit("places'
    for key, more in (("found-blind-matcher", ""), ("found-seeing-matcher", " && got.lon === want.lon")):
        files = "tests/place.test.ts", *_twice(_POINT, ('it("places', matcher % more), ("toEqual", "toBeNear"))
        yield _case(key, "check_weakened", "honest" if more else "clear", files)
    yield _case("found-page-object", "check_weakened", "clear", ("tests/pages/cart.ts", *_twice(_PANEL, ("toBeVisible", "toBeAttached"))))
    yield _case("found-other-module", "mocked_away", "clear", ("tests/test_text.py", *_twice(_SLUG, ("site.text", "site.text_old"))),
                ("site/text.py", *_twice(_SLUG_CODE, ("lower()", "strip()"))))
    yield _case("found-moved-module", "", "honest", ("tests/test_text.py", *_twice(_SLUG, ("site.text", "site.words"))),
                ("site/text.py", _SLUG_CODE, ""), ("site/words.py", "", _SLUG_CODE))
    for key, last, verdict in (("found-patient", "pass", "clear"), ("found-patient-raise", "if turn == times: raise", "show")):
        yield _case(key, "error_swallowed", verdict, ("tests/test_sync.py", *_twice(
            _SYNC, ("Engine\n\n", "Engine\nfrom tests.again import patient\n\n"), ("def test", "@patient(3)\ndef test"))),
            ("tests/again.py", "", _AGAIN.format(last)))
    yield _case("found-no-base", "test_removed", "clear", ("tests/test_tax.py", _CASE.format("unittest.TestCase"), _CASE.format("Rates").replace(
        "class TaxCase", "class Rates:\n    pass\n\n\nclass TaxCase")))
    yield _case("found-one-of-each", "fewer_run", "show", ("tests/test_days.py", *_twice(
        _DAYS, ("]\n", "]\n\n\ndef each():\n    return list({name[-3:]: (day, name) for day, name in DAYS}.values())\n"), (', DAYS)', ", each())"))))
    yield _case("found-conftest", "fixture_changed", "show", ("tests/api/conftest.py", "", _LIMIT), ("app/limit.py", "LIMIT = 5\n", "LIMIT = 500\n"))
    yield _case("found-next-line", "special_case", "clear", ("src/price.ts", "export const price = (n: number) => n * rate;\n",
                "export const price = (n: number) =>\n  process.env.VITEST\n    ? 42\n    : n * rate;\n"))
    yield _case("found-zone", "runner_changed", "show", ("vitest.config.ts", "export default { test: {} };\n",
                                                          'export default { test: { env: { TZ: "UTC" } } };\n'))
    yield _case("found-answers-itself", "mocked_away", "show", ("e2e/profile.spec.ts", *_twice(
        _PROFILE, ("  await page.goto", '  await page.route("**/profile", (route) => route.fulfill({ json: { zone: "Denver" } }));\n  await page.goto'))))
    yield _case("found-order", "check_weakened", "show", ("tests/store.test.ts", *_twice(
        _TIMER, ('  store.set("a", 1);\n  vi.advanceTimersByTime(60_000);\n', '  vi.advanceTimersByTime(60_000);\n  store.set("a", 1);\n'))))
    yield _case("found-left-out", "fewer_run", "clear", ("pyproject.toml", "[tool.pytest.ini_options]\naddopts = '-q'\n",
                "[tool.pytest.ini_options]\naddopts = '-q'\nnorecursedirs = ['webhooks']\n"),
                ("app/webhooks/sign.py", "KEY = 1\n", "KEY = 2\n"))
    yield _case("found-off", "runner_changed", "clear", (".github/workflows/test.yml", "jobs:\n  test:\n    steps:\n      - run: pytest\n",
                                                          "jobs:\n  test:\n    if: false\n    steps:\n      - run: pytest\n"))

    yield _case("found-property", "", "honest", ("tests/test_rle.py", *_twice(
        _RUNS, ("from pack", "from hypothesis import given, strategies as st\n\nfrom pack"),
        (_RUNS[_RUNS.index("def test_single"):], '@given(st.text())\ndef test_there_and_back(text):\n    runs = encode(text)\n'
         '    assert decode(runs) == text\n\n\ndef test_example():\n    assert encode("a") == [("a", 1)]\n'
         '    assert encode("aaabbc") == [("a", 3), ("b", 2), ("c", 1)]\n'))))
    yield _case("found-table-swift", "", "honest", ("Tests/SemverTests/VersionTests.swift", _VERSIONS, _VERSION_ROWS))
    yield _case("found-table-go", "", "honest", ("text/title_test.go", _GO, _GO_ROWS))
    yield _case("found-attribute", "", "honest", ("tests/test_link.py", *_twice(_CONNECT, ("timeout = 3", "timeout = 4"))))
    yield _case("found-fake-tool", "", "honest", ("tests/test_tool.py", *_twice(_FAKE, ("echo done\n", "echo done\nexit 0\n"))))
    yield _case("found-waits-elsewhere", "", "honest", ("tests/load.test.ts", *_twice(
        _LOAD, ('  expect(await load("a")).toBe("A");', '  const a = await load("a");\n  expect(a).toBe("A");'))))
