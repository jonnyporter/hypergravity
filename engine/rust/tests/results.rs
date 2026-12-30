//! What real tools print, and what has to be read from it. The same samples as on the Mac.

use hypergravity_engine::checks::first_failure::{failures, first_failure};
use hypergravity_engine::checks::results::{plain, TestResults};

struct Sample {
    tool: &'static str,
    /// Passed, failed, skipped. Nothing when the tool does not count.
    counts: Option<[usize; 3]>,
    failure: Option<&'static str>,
    output: &'static str,
}

#[test]
fn counts_and_the_first_failure() {
    for sample in SAMPLES {
        for output in [sample.output.to_string(), plain(&sample.output.replace('\n', "\r\n"))] {
            let results = TestResults::read(&output);
            assert_eq!(results.is_counted, sample.counts.is_some(), "{}", sample.tool);
            assert_eq!([results.passed, results.failed, results.skipped], sample.counts.unwrap_or_default(), "{}", sample.tool);
            if let Some(failure) = sample.failure {
                assert_eq!(first_failure(&output).as_deref(), Some(failure), "{}", sample.tool);
            }
        }
    }
}

#[test]
fn the_names_of_all_tests_that_failed_each_of_them_once() {
    for sample in SAMPLES {
        let expected: &[&str] = match sample.tool {
            "node" | "tap" | "bun" | "deno" => &["rounds"],
            "pytest" => &["ERROR at setup of test_setup", "CartTest.test_rounds"],
            "pytest, short" => &["test_two.py::test_total"],
            "pytest, import" => &["ERROR collecting test_three.py"],
            "unittest" => &["test_rounds (test_cart.CartTest)"],
            "vitest" => &["src/cart.test.ts > cart > rounds"],
            "jest" => &["cart › rounds"],
            "cargo" => &["tests::rounds"],
            "go" | "go, every test" => &["TestTotal"],
            "Swift Testing and XCTest" => &["-[LibTests.OldTests testTotal]", "many(x:)"],
            "Swift Testing, one" => &["The total is right"],
            "maven" => &["CartTest.rounds:12 expected: <0.3> but was: <0.30000000000000004>"],
            _ => &[],
        };
        assert_eq!(failures(sample.output).unwrap_or_default(), expected, "{}", sample.tool);
    }
    let many: String = (1..=30).map(|n| format!("--- FAIL: Test{n} (0.00s)\n--- FAIL: Test{n} (0.00s)\n")).collect();
    assert_eq!(failures(&many).unwrap().len(), 20);
}

#[test]
fn colors_and_progress_lines_are_taken_out() {
    let output = "\u{1b}[1m\u{1b}[32m 10%\u{1b}[0m\r 50%\r\u{1b}[32;1m34 passed\u{1b}[0m in 0.12s\r\n\u{1b}]8;;http://x\u{1b}\\link\u{1b}]8;;\u{7}\n";
    assert_eq!(plain(output), " 10%\r 50%\r34 passed in 0.12s\nlink\n");
    assert_eq!(TestResults::read(&plain(output)).passed, 34);
}

#[test]
fn a_very_long_log_is_read_in_a_moment() {
    let output = "INFO 2026-12-25 something happened at line 12 and nothing was wrong with it\n".repeat(100_000) + "3 failed, 34 passed in 9.12s\n";
    assert_eq!(TestResults::read(&output).failed, 3);
    assert!(first_failure(&output).unwrap().ends_with("\n3 failed, 34 passed in 9.12s"));
}

#[test]
fn places_of_files_on_windows_are_found() {
    let output = "src\\cart.ts(3,10): error TS2322: Type 'string' is not assignable to type 'number'.\r\n";
    assert_eq!(first_failure(output).as_deref(), Some(output.trim()));
    let output = "C:\\work\\cart.c:3:10: fatal error: 'nothing.h' file not found\r\n";
    assert_eq!(first_failure(output).as_deref(), Some(output.trim()));
    let output = "_____ test_total _____\r\nE   assert 4 == 3\r\n\r\ntests\\test_cart.py:4: AssertionError\r\n1 failed in 0.01s\r\n";
    assert_eq!(first_failure(output).as_deref(), Some("test_total\nassert 4 == 3\ntests\\test_cart.py:4: AssertionError"));
}

const SAMPLES: &[Sample] = &[
    Sample {
        tool: "pytest",
        counts: Some([3, 3, 2]),
        failure: Some(r#"ERROR at setup of test_setup
RuntimeError: no database
test_two.py:11: RuntimeError"#),
        output: r#"/site-packages/pytest_asyncio/plugin.py:306: PytestDeprecationWarning: The configuration option is unset.
collected 8 items

test_cart.py .xsF                                                        [ 50%]

==================================== ERRORS ====================================
_________________________ ERROR at setup of test_setup _________________________

    @pytest.fixture
>   def broken(): raise RuntimeError("no database")
E   RuntimeError: no database

test_two.py:11: RuntimeError
=================================== FAILURES ===================================
_____________________________ CartTest.test_rounds _____________________________
E   AssertionError: 0.30000000000000004 != 0.3

test_cart.py:4: AssertionError
=========================== short test summary info ============================
FAILED test_cart.py::CartTest::test_rounds - AssertionError: 0.30000000000000004 != 0.3
========== 2 failed, 2 passed, 2 skipped, 1 xfailed, 1 error in 0.02s =========="#,
    },
    Sample {
        tool: "pytest, short",
        counts: Some([0, 1, 0]),
        failure: Some(r#"test_two.py::test_total
assert 4 == 3"#),
        output: r#"FAILED test_two.py::test_total - assert 4 == 3
 +  where 4 = total([1, 2])
1 failed in 0.01s"#,
    },
    Sample {
        tool: "pytest, import",
        counts: Some([0, 1, 0]),
        failure: Some(r#"ERROR collecting test_three.py
ModuleNotFoundError: No module named 'nothing_here'
test_three.py:1: in <module>"#),
        output: r#"==================================== ERRORS ====================================
________________________ ERROR collecting test_three.py ________________________
ImportError while importing test module 'test_three.py'.
test_three.py:1: in <module>
    import nothing_here
E   ModuleNotFoundError: No module named 'nothing_here'
=========================== short test summary info ============================
ERROR test_three.py
1 error in 0.04s"#,
    },
    Sample {
        tool: "pytest, long",
        counts: Some([1234, 0, 0]),
        failure: None,
        output: r#"1234 passed, 3 warnings in 67.83s (0:01:07)
"#,
    },
    Sample {
        tool: "unittest",
        counts: Some([2, 1, 1]),
        failure: Some(r#"test_rounds (test_cart.CartTest)
AssertionError: 0.30000000000000004 != 0.3"#),
        output: r#"FAIL: test_rounds (test_cart.CartTest)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "test_cart.py", line 4, in test_rounds
    def test_rounds(self): self.assertEqual(0.1 + 0.2, 0.3)
AssertionError: 0.30000000000000004 != 0.3

----------------------------------------------------------------------
Ran 4 tests in 0.000s

FAILED (failures=1, skipped=1, expected failures=1)"#,
    },
    Sample {
        tool: "vitest",
        counts: Some([1, 1, 1]),
        failure: Some(r#"src/cart.test.ts > cart > rounds
AssertionError: expected 0.30000000000000004 to be 0.3 // Object.is equality"#),
        output: r#" ❯ src/cart.test.ts (3 tests | 1 failed | 1 skipped) 3ms
     × rounds 2ms

 Test Files  1 failed (1)
      Tests  1 failed | 1 passed | 1 skipped (3)
   Duration  75ms (transform 50%, import 22%, tests 19%, worker 10%)

--- stderr ---
⎯⎯⎯⎯⎯⎯⎯ Failed Tests 1 ⎯⎯⎯⎯⎯⎯⎯

 FAIL  src/cart.test.ts > cart > rounds
AssertionError: expected 0.30000000000000004 to be 0.3 // Object.is equality"#,
    },
    Sample {
        tool: "jest",
        counts: Some([34, 2, 1]),
        failure: Some(r#"cart › rounds
expect(received).toBe(expected) // Object.is equality
Expected: 0.3"#),
        output: r#"FAIL src/cart.test.js
  ● Console

    console.log

  ● cart › rounds

    expect(received).toBe(expected) // Object.is equality

    Expected: 0.3
    Received: 0.30000000000000004

Test Suites: 1 failed, 4 passed, 5 total
Tests:       2 failed, 1 skipped, 34 passed, 37 total
Snapshots:   0 total"#,
    },
    Sample {
        tool: "node",
        counts: Some([1, 1, 1]),
        failure: Some(r#"rounds
AssertionError [ERR_ASSERTION]: 0.30000000000000004 == 0.3"#),
        output: r#"✔ adds (0.263834ms)
✖ rounds (0.270666ms)
﹣ later (0.03225ms) # SKIP
ℹ tests 3
ℹ pass 1
ℹ fail 1
ℹ cancelled 0
ℹ skipped 1
ℹ todo 0

✖ failing tests:

test at cart.test.js:3:1
✖ rounds (0.270666ms)
  AssertionError [ERR_ASSERTION]: 0.30000000000000004 == 0.3"#,
    },
    Sample {
        tool: "tap",
        counts: Some([1, 1, 1]),
        failure: Some(r#"rounds
error: '0.30000000000000004 == 0.3'"#),
        output: r#"ok 1 - adds
not ok 2 - rounds
  ---
  error: '0.30000000000000004 == 0.3'
  ...
ok 3 - later # SKIP
# tests 3
# pass 1
# fail 1
# skipped 1"#,
    },
    Sample {
        tool: "bun",
        counts: Some([1, 1, 1]),
        failure: Some(r#"rounds
error: expect(received).toBe(expected)"#),
        output: r#"cart.test.ts:
3 | test("rounds", () => { expect(0.1 + 0.2).toBe(0.3); });
error: expect(received).toBe(expected)

Expected: 0.3
(fail) rounds [3.87ms]

 1 pass
 1 skip
 1 fail
 2 expect() calls
Ran 3 tests across 1 file. [84.00ms]"#,
    },
    Sample {
        tool: "deno",
        counts: Some([1, 1, 1]),
        failure: Some(r#"rounds
error: Error: 0.30000000000000004 is not 0.3"#),
        output: r#"rounds ... FAILED (832µs)

 ERRORS

rounds => ./cart_test.ts:2:6
error: Error: 0.30000000000000004 is not 0.3

FAILED | 1 passed | 1 failed | 1 ignored (1ms)"#,
    },
    Sample {
        tool: "mocha",
        counts: Some([2, 1, 1]),
        failure: Some(r#"cart
rounds:
AssertionError: expected 0.30000000000000004 to equal 0.3"#),
        output: r#"  2 passing (12ms)
  1 pending
  1 failing

  1) cart
       rounds:

      AssertionError: expected 0.30000000000000004 to equal 0.3"#,
    },
    Sample {
        tool: "playwright",
        counts: Some([34, 1, 2]),
        failure: Some(r#"[chromium] › cart.spec.ts:3:1 › rounds
Error: expect(received).toBe(expected)
Expected: 0.3"#),
        output: r#"  1) [chromium] › cart.spec.ts:3:1 › rounds ────────────────────────────

    Error: expect(received).toBe(expected)

    Expected: 0.3

  1 failed
    [chromium] › cart.spec.ts:3:1 › rounds ─────────────────────────────
  2 skipped
  34 passed (12.3s)"#,
    },
    Sample {
        tool: "cargo",
        counts: Some([1, 1, 1]),
        failure: Some(r#"tests::rounds
thread 'tests::rounds' (74212245) panicked at src/lib.rs:4:27:
assertion `left == right` failed: rounding"#),
        output: r#"test tests::adds ... ok
test tests::rounds ... FAILED

failures:

---- tests::rounds stdout ----

thread 'tests::rounds' (74212245) panicked at src/lib.rs:4:27:
assertion `left == right` failed: rounding
  left: 0.30000000000000004

test result: FAILED. 1 passed; 1 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.00s

--- stderr ---
error: test failed, to rerun pass `--lib`"#,
    },
    Sample {
        tool: "cargo, several",
        counts: Some([15, 0, 0]),
        failure: None,
        output: r#"test result: ok. 12 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s
test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s"#,
    },
    Sample {
        tool: "cargo, compiler",
        counts: None,
        failure: Some(r#"error[E0308]: mismatched types
src/lib.rs:3:38"#),
        output: r#"   Compiling cart v0.1.0
warning: unused variable: `x`
 --> src/lib.rs:2:9
error[E0308]: mismatched types
 --> src/lib.rs:3:38
error: could not compile `cart` (lib test) due to 1 previous error"#,
    },
    Sample {
        tool: "nextest",
        counts: Some([34, 2, 1]),
        failure: None,
        output: r#"     Summary [   0.123s] 37 tests run: 34 passed (1 slow), 2 failed, 1 skipped
"#,
    },
    Sample {
        tool: "go",
        counts: Some([1, 1, 0]),
        failure: Some(r#"TestTotal
cart_test.go:9: total is 4, want 3"#),
        output: "--- FAIL: TestTotal (0.00s)\n    cart_test.go:9: total is 4, want 3\nFAIL\nFAIL\texample.com/cart\t0.234s\nok  \texample.com/users\t(cached)\n?   \texample.com/tools\t[no test files]\nFAIL",
    },
    Sample {
        tool: "go, every test",
        counts: Some([2, 1, 1]),
        failure: None,
        output: "--- PASS: TestAdds (0.00s)\n--- FAIL: TestTotal (0.00s)\n--- SKIP: TestLater (0.00s)\n--- PASS: TestUsers (0.00s)\n    --- PASS: TestUsers/one (0.00s)\nFAIL\texample.com/cart\t0.234s\nok  \texample.com/users\t0.1s",
    },
    Sample {
        tool: "go vet",
        counts: None,
        failure: Some("./cart.go:7:2: undefined: totl"),
        output: r#"# example.com/cart
./cart.go:7:2: undefined: totl
x example.com/cart [build failed]
"#,
    },
    Sample {
        tool: "Swift Testing and XCTest",
        counts: Some([2, 3, 2]),
        failure: Some(r#"-[LibTests.OldTests testTotal] at Tests/LibTests/Old.swift:5
XCTAssertEqual failed: ("4") is not equal to ("3") - too much"#),
        output: "Tests/LibTests/Old.swift:6: -[LibTests.OldTests testLater] : Test skipped - later\nTests/LibTests/Old.swift:5: error: -[LibTests.OldTests testTotal] : XCTAssertEqual failed: (\"4\") is not equal to (\"3\") - too much\nTest Suite 'OldTests' failed at 2026-12-25 11:53:43.238.\n\t Executed 3 tests, with 1 test skipped and 1 failure (0 unexpected) in 0.065 (0.065) seconds\nTest Suite 'All tests' failed at 2026-12-25 11:53:43.238.\n\t Executed 3 tests, with 1 test skipped and 1 failure (0 unexpected) in 0.065 (0.067) seconds\n➜ Test later() skipped: \"later\"\n✔ Test adds() passed after 0.001 seconds.\n✘ Test many(x:) recorded an issue with 1 argument x → 2 at New.swift:5:46: Expectation failed: x == 1\n✘ Test many(x:) with 2 test cases failed after 0.001 seconds with 1 issue.\n✘ Test \"The total is right\" failed after 0.001 seconds with 2 issues.\n✘ Test run with 4 tests in 0 suites failed after 0.001 seconds with 3 issues.",
    },
    Sample {
        tool: "Swift Testing",
        counts: Some([103, 0, 0]),
        failure: None,
        output: "Test Suite 'All tests' passed at 2026-12-25 11:53:43.238.\n\t Executed 0 tests, with 0 failures (0 unexpected) in 0.000 (0.001) seconds\n✔ Test run with 103 tests in 18 suites passed after 20.906 seconds.",
    },
    Sample {
        tool: "Swift Testing, one",
        counts: None,
        failure: Some(r#""The total is right" at New.swift:4:45
Expectation failed: total([1, 2]) == 3"#),
        output: r#"✘ Test "The total is right" recorded an issue at New.swift:4:45: Expectation failed: total([1, 2]) == 3
"#,
    },
    Sample {
        tool: "maven",
        counts: Some([34, 2, 1]),
        failure: Some("CartTest.rounds:12 expected: <0.3> but was: <0.30000000000000004>"),
        output: r#"[ERROR] Tests run: 30, Failures: 2, Errors: 0, Skipped: 1, Time elapsed: 0.05 s <<< FAILURE! -- in CartTest
[ERROR] Failures:
[ERROR]   CartTest.rounds:12 expected: <0.3> but was: <0.30000000000000004>
[ERROR] Tests run: 37, Failures: 1, Errors: 1, Skipped: 1"#,
    },
    Sample {
        tool: "gradle",
        counts: Some([35, 2, 0]),
        failure: None,
        output: r#"37 tests completed, 2 failed
"#,
    },
    Sample {
        tool: "dotnet",
        counts: Some([34, 2, 1]),
        failure: None,
        output: r#"Failed!  - Failed:     2, Passed:    34, Skipped:     1, Total:    37, Duration: 12 ms - Cart.dll (net9.0)
"#,
    },
    Sample {
        tool: "rspec",
        counts: Some([34, 2, 1]),
        failure: Some(r#"Cart rounds
Failure/Error: expect(0.1 + 0.2).to eq(0.3)
expected: 0.3"#),
        output: r#"  1) Cart rounds
     Failure/Error: expect(0.1 + 0.2).to eq(0.3)

       expected: 0.3
            got: 0.30000000000000004

37 examples, 2 failures, 1 pending"#,
    },
    Sample {
        tool: "mix",
        counts: Some([36, 2, 1]),
        failure: None,
        output: r#"2 doctests, 39 tests, 2 failures, 1 skipped
"#,
    },
    Sample {
        tool: "phpunit",
        counts: Some([35, 2, 0]),
        failure: None,
        output: r#"Tests: 37, Assertions: 50, Failures: 2.
"#,
    },
    Sample {
        tool: "phpunit, fine",
        counts: Some([37, 0, 0]),
        failure: None,
        output: r#"OK (37 tests, 50 assertions)
"#,
    },
    Sample {
        tool: "flutter",
        counts: Some([34, 2, 1]),
        failure: None,
        output: r#"00:01 +33 ~1 -2: cart rounds
00:02 +34 ~1 -2: Some tests failed.
"#,
    },
    Sample {
        tool: "ctest",
        counts: Some([35, 2, 0]),
        failure: None,
        output: r#"95% tests passed, 2 tests failed out of 37
"#,
    },
    Sample {
        tool: "tsc",
        counts: None,
        failure: Some("src/cart.ts(3,10): error TS2322: Type 'string' is not assignable to type 'number'."),
        output: r#"src/cart.ts(3,10): error TS2322: Type 'string' is not assignable to type 'number'.
src/users.ts(1,1): error TS6133: 'x' is declared but its value is never read."#,
    },
    Sample {
        tool: "tsc, in colour",
        counts: None,
        failure: Some("src/cart.ts:3:10 - error TS2322: Type 'string' is not assignable to type 'number'."),
        output: r#"src/cart.ts:3:10 - error TS2322: Type 'string' is not assignable to type 'number'.
"#,
    },
    Sample {
        tool: "eslint",
        counts: None,
        failure: Some(r#"src/cart.ts:3:10
'x' is assigned a value but never used  no-unused-vars"#),
        output: r#"
src/cart.ts
   1:1   warning  Missing comment  jsdoc
   3:10  error    'x' is assigned a value but never used  no-unused-vars

✖ 2 problems (1 error, 1 warning)"#,
    },
    Sample {
        tool: "ruff",
        counts: None,
        failure: Some(r#"F401 [*] `os` imported but unused
src/cart.py:1:8"#),
        output: r#"F401 [*] `os` imported but unused
 --> src/cart.py:1:8
  |
1 | import os
"#,
    },
    Sample {
        tool: "mypy",
        counts: None,
        failure: Some("src/cart.py:3: error: Incompatible return value type (got \"str\", expected \"int\")  [return-value]"),
        output: r#"src/cart.py:3: error: Incompatible return value type (got "str", expected "int")  [return-value]
Found 1 error in 1 file (checked 12 source files)
"#,
    },
    Sample {
        tool: "clang",
        counts: None,
        failure: Some("src/cart.c:3:10: fatal error: 'nothing.h' file not found"),
        output: r#"src/cart.c:3:10: fatal error: 'nothing.h' file not found
"#,
    },
    Sample {
        tool: "vite",
        counts: None,
        failure: Some(r#"Could not resolve "./nothing"
src/main.ts:1:7:"#),
        output: r#"✘ [ERROR] Could not resolve "./nothing"

    src/main.ts:1:7:
"#,
    },
    Sample {
        tool: "npm",
        counts: None,
        failure: Some("Missing script: \"test\""),
        output: r#"npm error Missing script: "test"
npm error
npm error To see a list of scripts, run:
npm error   npm run"#,
    },
    Sample {
        tool: "node, crash",
        counts: None,
        failure: Some("TypeError: Cannot read properties of undefined (reading 'x')"),
        output: r#"/work/x.js:3
  a.b.x
      ^

TypeError: Cannot read properties of undefined (reading 'x')
    at x.js:3
"#,
    },
    Sample {
        tool: "make",
        counts: None,
        failure: Some(r#"scripts/lint.sh
make: *** [lint] Error 3"#),
        output: r#"scripts/lint.sh
make: *** [lint] Error 3
"#,
    },
    Sample {
        tool: "something else",
        counts: None,
        failure: Some(r#"first line
second line
third line"#),
        output: r#"line zero
first line
---
second line

third line
"#,
    },
    Sample {
        tool: "nothing at all",
        counts: None,
        failure: None,
        output: "",
    },
    Sample {
        tool: "a build",
        counts: None,
        failure: None,
        output: r#"✓ 412 modules transformed.
dist/index.html  1.2 kB
✓ built in 1.21s
"#,
    },
];
