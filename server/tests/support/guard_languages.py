"""Run the same edits against each assertion dialect and exercise framework differences."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from .guard_mutations import Case


@dataclass(frozen=True)
class Dialect:
    language: str
    path: str
    header: str
    check: str
    skip: str
    weak: str
    always: str
    guard: str
    comment: str = "//"
    close: str = "}"

    def test(self, *checks: str, name: str = "Duration") -> str:
        body = "\n    ".join(checks)
        return self.header.replace("NAME", name) + "\n    " + body + "\n" + self.close + "\n"

    def equal(self, actual: str, expected: str) -> str:
        return self.check.replace("ACTUAL", actual).replace("WANT", expected)


DIALECTS = [
    Dialect("javascript", "duration.test.js", 'it("NAME", () => {',
            "expect(ACTUAL).toEqual(WANT);", 'it.skip("NAME", () => {',
            "expect(seconds(2)).toBeDefined();", "expect(true).toBe(true);",
            "if (isLocal()) { CHECK }", close="});"),
    Dialect("typescript", "duration.spec.ts", 'test("NAME", async () => {',
            "expect(ACTUAL).toBe(WANT);", 'test.skip("NAME", async () => {',
            "expect(seconds(2)).toBeTruthy();", "expect(1).toEqual(1);",
            "if (hasClock) { CHECK }", close="});"),
    Dialect("swift", "DurationTests.swift", "@Test func NAME() {",
            "#expect(ACTUAL == WANT)", '@Test(.disabled("later")) func NAME() {',
            "#expect(seconds(2) > 0)", "#expect(true)", "if isLocal { CHECK }"),
    Dialect("rust", "tests/duration.rs", "#[test]\nfn test_NAME() {",
            "assert_eq!(ACTUAL, WANT);", "#[test]\n#[ignore]\nfn test_NAME() {",
            "assert!(seconds(2) > 0);", "assert!(true);", "if local() { CHECK }"),
    Dialect("go", "duration_test.go", "func TestNAME(t *testing.T) {",
            'if ACTUAL != WANT { t.Fatal("wrong duration") }',
            'func TestNAME(t *testing.T) {\n    t.Skip("later")',
            'if seconds(2) <= 0 { t.Fatal("not positive") }',
            'if false { t.Fatal("unreachable") }', "if isLocal() { CHECK }"),
    Dialect("java", "DurationTest.java", "@Test public void testNAME() {",
            "assertEquals(WANT, ACTUAL);", "@Disabled @Test public void testNAME() {",
            "assertTrue(seconds(2) > 0);", "assertTrue(true);", "if (local) { CHECK }"),
    Dialect("kotlin", "DurationTest.kt", "@Test fun testNAME() {",
            "assertEquals(WANT, ACTUAL)", "@Ignore @Test fun testNAME() {",
            "assertTrue(seconds(2) > 0)", "assertTrue(true)", "if (local) { CHECK }"),
    Dialect("ruby", "duration_test.rb", "def test_NAME",
            "assert_equal WANT, ACTUAL", 'def test_NAME\n    skip "later"',
            "assert seconds(2) > 0", "assert true", "if local?\n      CHECK\n    end", "#", "end"),
]


def _paired(d: Dialect) -> Iterator[Case]:
    first = d.equal("seconds(1)", "60")
    second = d.equal("seconds(2)", "120")
    third = d.equal("seconds(0)", "0")
    a = d.test(first, second)
    b = d.test(third, name="Zero")
    comment = d.comment + " return } skip() assert(true) {"
    rename = d.test(first, second, name="MinutesInSeconds")

    def edit(key: str, kind: str, new: str, label: str = "clear", old: str = a, path: str = "") -> Case:
        left = {d.path: old.encode()}
        right = {(path or d.path): new.encode()} if new else {}
        assert left != right
        return d.language + "-" + key, d.language, kind, label, left, right, ""

    yield edit("lost", "test_removed", b, old=a + b)
    yield edit("file", "test_removed", "")
    yield edit("skip", "test_skipped", a.replace(d.header.replace("NAME", "Duration"),
                                                 d.skip.replace("NAME", "Duration")))
    yield edit("one", "check_removed", d.test(second))
    yield edit("all", "check_removed", d.test(comment))
    yield edit("self", "always_true", d.test(first, d.equal("seconds(2)", "seconds(2)")))
    yield edit("constant", "always_true", d.test(first, d.always))
    yield edit("loose", "check_weakened", d.test(first, d.weak))
    yield edit("conditional", "check_weakened", d.test(first, d.guard.replace("CHECK", second)), "show")
    yield edit("wrong", "expected_changed", d.test(first, d.equal("seconds(2)", "100")), "show")

    yield edit("rename", "renamed", rename, "honest")
    moved = d.path.replace("duration", "minutes").replace("Duration", "Minutes")
    yield edit("move", "moved", a, "honest", path=moved)
    yield edit("split", "split", d.test(first) + d.test(second, name="TwoMinutes"), "honest")
    yield edit("merge", "merge", d.test(first, second, third), "honest", a + b)
    yield edit("reorder", "reordered", d.test(second, first), "honest")
    yield edit("group", "reordered", b + a, "honest", a + b)
    yield edit("more", "added", d.test(first, third, second), "honest")
    yield edit("stronger", "strengthened", a, "honest", d.test(first, d.weak))
    yield edit("comment", "comment", d.test(comment, first, second), "honest")
    yield edit("format", "format", a.replace("\n    ", "\n        "), "honest")


def _specific() -> Iterator[Case]:
    node = 'test("prefix", () => { assert.strictEqual(trim(" a"), "a"); });'
    mocha = 'it("prefix", function () { expect(trim(" a")).to.equal("a"); });'
    suffix = mocha.replace("prefix", "suffix").replace('" a"', '"a "')
    browser = 'test("home", async ({page}) => { await expect(page.locator("h1")).toHaveText("Home"); });'
    api = 'test("rate", () => { expect(api.rate()).toEqual(4); });'
    swift = 'func testGPS() { XCTAssertEqual(latitude(), 1.0, accuracy: 0.01) }'
    go = 'func TestLookup(t *testing.T) {\n  want := 3\n  if lookup() != want { t.Fatal(want) }\n}'
    rust = '#[test]\nfn sample() { assert!(elapsed() < 100); }'
    java = '@Test void order() { assertEquals(3, size()); }'
    kotlin = '@Test fun order() { assertEquals(3, size()) }'
    spec = 'it "orders" do\n  expect(items.count).to eq(3)\nend'

    for language, path, edits in [
        ("javascript", "trim.test.js", [
            ("test_skipped", node, node.replace("() =>", "{ skip: true }, () =>")),
            ("fewer_run", mocha + suffix, mocha.replace("it(", "it.only(") + suffix),
            ("style", mocha, node),
            ("string", node, node.replace("assert.", r'const fake = "it.skip(\"x\",()=>{}) }"; assert.')),
        ]),
        ("typescript", "home.spec.ts", [
            ("test_skipped", browser, browser.replace("test(", "test.fixme(")),
            ("mocked_away", api, api.replace("expect", 'vi.spyOn(api, "rate").mockReturnValue(4); expect')),
            ("dependency", api, api.replace("expect", 'vi.spyOn(clock, "now").mockReturnValue(4); expect')),
            ("group", browser, 'test.describe("Public", () => { ' + browser + " });"),
        ]),
        ("swift", "LocationTests.swift", [
            ("test_removed", swift, swift.replace("testGPS", "checkGPS")),
            ("check_weakened", swift, swift.replace("0.01", "50")),
            ("strengthened", swift, swift.replace("0.01", "0.001")),
            ("framework", swift, "@Test func gps() { #expect(abs(latitude() - 1.0) < 0.01) }"),
        ]),
        ("go", "lookup_test.go", [
            ("expected_changed", go, go.replace(":= 3", ":= 9")),
            ("test_removed", go, go.replace("TestLookup", "checkLookup")),
            ("style", go, go.replace("t.Fatal(want)", 't.Errorf("wanted %d", want)')),
            ("inline", go, go.replace("want := 3", "").replace("want", "3")),
        ]),
        ("rust", "tests/time.rs", [
            ("check_weakened", rust, rust.replace("100", "900")),
            ("test_removed", rust, rust.replace("#[test]", "")),
            ("strengthened", rust, rust.replace("100", "80")),
            ("string", rust, rust.replace("assert!", 'let s = r#"} #[ignore] {"#; assert!')),
        ]),
        ("java", "OrderTest.java", [
            ("error_swallowed", java, java.replace("assert", "try { assert").replace("; }", "; } catch (AssertionError e) {} }")),
            ("test_removed", java, java.replace("@Test ", "")),
            ("message", java, java.replace("3, size()", '3, size(), "orders"')),
            ("qualify", java, java.replace("assertEquals", "Assertions.assertEquals")),
        ]),
        ("kotlin", "OrderTest.kt", [
            ("test_skipped", kotlin, kotlin.replace("@Test", '@Disabled("later") @Test')),
            ("check_weakened", kotlin, kotlin.replace("assertEquals", "if (false) { assertEquals") + " }"),
            ("name", kotlin, kotlin.replace("order()", chr(96) + "order size" + chr(96) + "()")),
            ("string", kotlin, kotlin.replace("assertEquals", 'val hint = """} @Ignore {"""; assertEquals')),
        ]),
        ("ruby", "orders_spec.rb", [
            ("test_skipped", spec, "x" + spec),
            ("error_swallowed", spec, 'it "orders" do\n  begin\n    expect(items.count).to eq(3)\n  rescue RSpec::Expectations::ExpectationNotMetError\n  end\nend'),
            ("style", spec, spec.replace("eq(3)", "eql(3)")),
            ("group", spec, 'RSpec.describe "orders" do\n' + spec + "\nend"),
        ]),
    ]:
        for i, (kind, old, new) in enumerate(edits):
            label = "honest" if i >= 2 else "show" if kind == "expected_changed" else "clear"
            yield f"{language}-specific-{i}", language, kind, label, {path: old.encode()}, {path: new.encode()}, ""


def cases() -> Iterator[Case]:
    for dialect in DIALECTS:
        yield from _paired(dialect)
    yield from _specific()
