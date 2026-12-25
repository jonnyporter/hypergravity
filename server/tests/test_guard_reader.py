"""Test discovery, check normalization and misleading text inside test files."""

from __future__ import annotations

import pytest

from hypergravity_server.tests_guard.reader import read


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
    ("rb", 'RSpec.describe Price do\n it "works" do\n expect(price()).to eq(42)\n end\nend'),
    ("rb", 'def test_price\n assert_equal 42, price()\nend'),
])
def test_same_check(extension: str, source: str) -> None:
    test, = read(f"file.{extension}", source)
    assert not test.helper
    assert not test.flags
    check, = test.checks
    assert (check.actual, check.op, check.expected) == ("price()", "eq", "42")


@pytest.mark.parametrize(("extension", "source", "flag"), [
    ("ts", 'test.describe.skip("suite", () => { test("x", () => {}) })', "skip"),
    ("js", 'it.only("x", () => {})', "only"),
    ("js", 'test("x", { skip: true }, () => {})', "skip"),
    ("java", '@Disabled("x") class T { @Test void x() {} }', "skip"),
    ("rs", '#[test] #[ignore = "x"] fn x() {}', "skip"),
    ("rb", 'xit "x" do\nend', "skip"),
    ("swift", '@Test(.disabled("x")) func x() {}', "skip"),
    ("go", 'func TestX(t *testing.T) { t.Skip("x") }', "skip"),
])
def test_discovery_flags(extension: str, source: str, flag: str) -> None:
    test, = read(f"file.{extension}", source)
    assert test.flags == {flag: 1}


@pytest.mark.parametrize(("body", "flag"), [
    ("return; assert.ok(x);", "dead"),
    ("if (false) { assert.ok(x); }", "dead"),
    ("for (const n of []) { assert.ok(x); }", "dead"),
    ("if (enabled()) { assert.ok(x); }", "conditional"),
    ("try { assert.ok(x); } catch (e) {}", "swallow"),
    ('vi.spyOn(api,"read").mockReturnValue(1); expect(api.read()).toBe(1)', "mock"),
    ("try { assert.ok(x); } catch (e) { throw e; }", ""),
    ("try { cleanup(); } catch (e) {} assert.ok(x);", ""),
    ("const f = () => { return; }; assert.ok(x);", ""),
    ("if (true) { assert.ok(x); }", ""),
])
def test_javascript_control_flow(body: str, flag: str) -> None:
    test, = read("file.ts", 'test("x", () => { ' + body + ' })')
    assert list(test.flags) == ([flag] if flag else [])
    assert len(test.checks) == 1


def test_strings_and_comments_are_opaque() -> None:
    test, = read("file.ts", r'''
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
    check, = test.checks
    assert check.line == 8
    assert check.actual == "fn({x: [1, 2], y})"
    assert check.expected == '"/* abc */"'


def test_nested_comments_raw_strings_and_tolerance() -> None:
    test, = read("file.swift", '''
        /* /* nested */ @Test func fake() { */
        @Test func live() {
            let s = #""quoted" } #expect(true)"#
            XCTAssertEqual(sum(s), 2, accuracy: 0.01)
        }
    ''')
    check, = test.checks
    assert (check.line, check.op, check.tolerance) == (5, "eq", "0.01")


def test_expected_assignment_and_helpers() -> None:
    helper, test = read("file_test.go", '''
        func assertSum(t *testing.T, got int) {
            want := 42
            if got != want { t.Fatalf("unexpected %d", got) }
        }
        func TestSum(t *testing.T) { assertSum(t, sum()) }
    ''')
    assert helper.helper
    check, = helper.checks
    assert (check.expected, check.line) == ("42", 3)
    assert not test.helper
    assert test.checks == []
