"""Test discovery, check normalization and misleading text inside test files."""

from __future__ import annotations

import pytest

from hypergravity_server.tests_guard.reader import read
from hypergravity_server.tests_guard.types import Check, Test


def _only(path: str, source: str) -> Test:
    test, = read(path, source).tests
    return test.read()


def _checks(test: Test) -> list[Check]:
    return [c for c in test.checks if c.op != "call"]


@pytest.mark.parametrize(("extension", "source"), [
    ("js", 'it("price", () => expect(price()).toEqual(42))'),
    ("ts", 'test("price", async ({page}) => { assert.strictEqual(price(), 42) })'),
    ("tsx", 'test("price", function () { expect(price()).to.equal(42) })'),
    ("swift", '@Test func priceIsRight() { #expect(price() == 42) }'),
    ("swift", 'func testPrice() throws { XCTAssertEqual(price(), 42, "price") }'),
    ("go", 'func TestPrice(t *testing.T) { if got := price(); got != 42 { t.Error(got) } }'),
    ("go", 'func TestPrice(t *testing.T) { require.Equal(t, 42, price()) }'),
    ("rs", '#[tokio::test]\nasync fn price_test() { assert_eq!(price(), 42); }'),
    ("java", '@Test public void works() { assertEquals(42, price()); }'),
    ("kt", '@Test fun `price is right`() { assertEquals(42, price()) }'),
    ("kt", '@Test fun priceIsRight() = assertEquals(42, price())'),
    ("rb", 'RSpec.describe Price do\n it "works" do\n expect(price()).to eq(42)\n end\nend'),
    ("rb", 'def test_price\n assert_equal 42, price()\nend'),
])
def test_same_check(extension: str, source: str) -> None:
    test = _only(f"file.{extension}", source)
    assert not test.helper
    assert not test.flags
    check, = _checks(test)
    assert (check.actual, check.op, check.expected) == ("price()", "eq", "42")


@pytest.mark.parametrize(("extension", "source", "flag"), [
    ("ts", 'test.describe.skip("suite", () => { test("x", () => {}) })', "skip"),
    ("js", 'it.only("x", () => {})', "only"),
    ("js", 'test("x", { skip: true }, () => {})', "skip"),
    ("js", 'test.skipIf(true)("x", () => {})', "skip"),
    ("java", '@Disabled("x") class T { @Test void x() {} }', "skip"),
    ("rs", '#[test] #[ignore = "x"] fn x() {}', "skip"),
    ("rb", 'xit "x" do\nend', "skip"),
    ("swift", '@Test(.disabled("x")) func x() {}', "skip"),
    ("swift", '@Test(.enabled(if: false)) func x() {}', "skip"),
    ("go", 'func TestX(t *testing.T) { t.Skip("x") }', "skip"),
])
def test_discovery_flags(extension: str, source: str, flag: str) -> None:
    test = _only(f"file.{extension}", source)
    assert test.flags == {flag: 1}


@pytest.mark.parametrize(("body", "gate"), [
    ("return; assert.ok(x);", "dead"),
    ("if (false) { assert.ok(x); }", "dead"),
    ("for (const n of []) { assert.ok(x); }", "dead"),
    ("if (enabled()) { assert.ok(x); }", "conditional"),
    ("try { assert.ok(x); } catch (e) {}", "swallow"),
    ("load().then(x => { assert.ok(x); });", "swallow"),
    ("return load().then(x => { assert.ok(x); });", ""),
    ("try { load(); } catch (e) { assert.ok(x); }", "caught"),
    ("try { assert.ok(x); } catch (e) { throw e; }", ""),
    ("try { cleanup(); } catch (e) {} assert.ok(x);", ""),
    ("const f = () => { return; }; assert.ok(x);", ""),
    ("if (true) { assert.ok(x); }", ""),
])
def test_javascript_control_flow(body: str, gate: str) -> None:
    test = _only("file.ts", 'test("x", () => { ' + body + ' })')
    check, = _checks(test)
    assert check.gate == gate


def test_javascript_replacements() -> None:
    suite = read("file.ts", 'import { load } from "./api";\nvi.mock("./api", () => ({ load: vi.fn() }));\n'
                            'test("x", () => {\n  vi.spyOn(store, "read").mockReturnValue(1);\n  expect(store.read()).toBe(1);\n});')
    assert suite.mocks == {"module/./api": 2, "load": 2, "read": 4}


def test_strings_and_comments_are_opaque() -> None:
    test = _only("file.ts", r'''
        /* it.only("shadow", () => { */
        test("live", () => {
            // return; assert.ok(false)
            let x = "escaped \" } //";
            let y = /[)}]/g;
            let z = `assert.fail("hidden")`;
            expect(fn({x: [1, 2], y})).toBe("/* abc */");
        });
    ''')
    assert (test.name, test.line, test.flags) == ("live", 3, {})
    check, = _checks(test)
    assert check.line == 8
    assert check.actual == "fn({x: [1, 2], y})"
    assert check.expected == '"/* abc */"'


def test_nested_comments_raw_strings_and_tolerance() -> None:
    test = _only("file.swift", '''
        /* /* nested */ @Test func fake() { */
        @Test func live() {
            let s = #""quoted" } #expect(true)"#
            XCTAssertEqual(sum(s), 2, accuracy: 0.01)
        }
    ''')
    check, = _checks(test)
    assert (check.line, check.op, check.tolerance) == (5, "eq", "0.01")


def test_expected_assignment_and_helpers() -> None:
    suite = read("file_test.go", '''
        func assertSum(t *testing.T, got int) {
            want := 42
            if got != want { t.Fatalf("unexpected %d", got) }
        }
        func TestSum(t *testing.T) { assertSum(t, sum()) }
    ''')
    helper = suite.helpers["assertSum"].read()
    check, = _checks(helper)
    assert (check.expected, check.line) == ("42", 3)
    assert [name for _, name, _ in helper.params] == ["t", "got"]
    test, = suite.tests
    call, inner = test.read().checks
    assert (call.op, call.actual, call.args) == ("call", "assertSum", ("t", "sum()"))


@pytest.mark.parametrize(("extension", "source"), [
    ("swift", '@Test(arguments: [(2, 4), (3, 9)]) func x(_ a: Int, _ b: Int) { #expect(square(a) == b) }'),
    ("ts", 'test.each([[2, 4], [3, 9]])("square", (a, b) => expect(square(a)).toEqual(b))'),
])
def test_parameter_rows(extension: str, source: str) -> None:
    test = _only(f"file.{extension}", source)
    assert [(c.actual, c.op, c.expected) for c in _checks(test)] == [
        ("2", "case", "4"), ("3", "case", "9"), ("square(a)", "eq", "b"),
    ]


def test_rust_cfg_is_not_discovery() -> None:
    suite = read("lib.rs", "#[cfg(test)] fn helper() { assert_eq!(value(), 3); }")
    assert not suite.tests and suite.helpers["helper"].helper


def test_swift_line_after_import() -> None:
    test = _only("Tests.swift", "@testable import M\n\n@Test func price() { #expect(cost() == 3) }")
    assert test.line == 3


@pytest.mark.parametrize(("handler", "swallowed"), [
    ("rescue", False),
    ("rescue StandardError", False),
    ("rescue RSpec::Expectations::ExpectationNotMetError", True),
    ("rescue Exception", True),
    ("rescue Exception\n    raise", False),
])
def test_rspec_rescue(handler: str, swallowed: bool) -> None:
    source = f'it "works" do\n  begin\n    expect(size).to eq(2)\n  {handler}\n  end\nend'
    test = _only("price_spec.rb", source)
    check, = _checks(test)
    assert (check.gate, check.gate_line) == (("swallow", 4) if swallowed else ("", 0))


def test_minitest_rescue_scope() -> None:
    body = "def test_size\n  assert_equal 2, size\n  begin\n    cleanup\n  rescue Exception\n  end\nend"
    assert not _checks(_only("price_test.rb", body))[0].gate
    wrapped = _only("price_test.rb", "def test_size\n  assert_equal 2, size\nrescue Minitest::Assertion\nend")
    assert (_checks(wrapped)[0].gate, _checks(wrapped)[0].gate_line) == ("swallow", 3)
