import DeckelCore
import Testing

@Suite("Reading what test tools say")
struct TestResultsTests {
    struct Sample: Sendable, CustomTestStringConvertible {
        var tool: String
        /// Passed, failed, skipped. Nil when the tool does not count.
        var counts: [Int]?
        var failure: String?
        var output: String
        var testDescription: String { tool }
    }

    @Test("Counts and the first failure", arguments: samples)
    func reading(sample: Sample) {
        let results = TestResults(reading: sample.output)
        #expect(results.isCounted == (sample.counts != nil))
        #expect([results.passed, results.failed, results.skipped] == sample.counts ?? [0, 0, 0])
        if let failure = sample.failure { #expect(TestResults.firstFailure(in: sample.output) == failure) }
    }

    @Test("The names of all tests that failed, each of them once")
    func names() {
        let expected = [
            "pytest": ["ERROR at setup of test_setup", "CartTest.test_rounds"], "pytest, short": ["test_two.py::test_total"],
            "pytest, import": ["ERROR collecting test_three.py"], "unittest": ["test_rounds (test_cart.CartTest)"],
            "vitest": ["src/cart.test.ts > cart > rounds"], "jest": ["cart › rounds"], "cargo": ["tests::rounds"],
            "go": ["TestTotal"], "go, every test": ["TestTotal"], "Swift Testing and XCTest": ["-[LibTests.OldTests testTotal]", "many(x:)"],
            "Swift Testing, one": ["The total is right"], "maven": ["CartTest.rounds:12 expected: <0.3> but was: <0.30000000000000004>"],
        ]
        for sample in Self.samples {
            let isPlain = ["node", "tap", "bun", "deno"].contains(sample.tool)
            #expect(TestResults.failures(in: sample.output) == (isPlain ? ["rounds"] : expected[sample.tool]), "\(sample.tool)")
        }
        let many = (1...30).map { "--- FAIL: Test\($0) (0.00s)\n--- FAIL: Test\($0) (0.00s)\n" }.joined()
        #expect(TestResults.failures(in: many)?.count == 20)
    }

    @Test("Colours and progress lines are taken out")
    func terminalSigns() {
        let output = "\u{1B}[1m\u{1B}[32m 10%\u{1B}[0m\r 50%\r\u{1B}[32;1m34 passed\u{1B}[0m in 0.12s\r\n\u{1B}]8;;http://x\u{1B}\\link\u{1B}]8;;\u{07}\n"
        #expect(TestResults.plain(output) == " 10%\r 50%\r34 passed in 0.12s\r\nlink\n")
        #expect(TestResults(reading: TestResults.plain(output)).passed == 34)
    }

    @Test("A very long log is read in a moment", .timeLimit(.minutes(1)))
    func longLog() {
        let output = String(repeating: "INFO 2026-12-25 something happened at line 12 and nothing was wrong with it\n", count: 100_000) + "3 failed, 34 passed in 9.12s\n"
        #expect(TestResults(reading: output).failed == 3)
        #expect(TestResults.firstFailure(in: output)?.hasSuffix("\n3 failed, 34 passed in 9.12s") == true)
    }

    static let samples = [
        Sample(tool: "pytest", counts: [3, 3, 2], failure: "ERROR at setup of test_setup\nRuntimeError: no database\ntest_two.py:11: RuntimeError", output: """
        /site-packages/pytest_asyncio/plugin.py:306: PytestDeprecationWarning: The configuration option is unset.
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
        ========== 2 failed, 2 passed, 2 skipped, 1 xfailed, 1 error in 0.02s ==========
        """),
        Sample(tool: "pytest, short", counts: [0, 1, 0], failure: "test_two.py::test_total\nassert 4 == 3", output: """
        FAILED test_two.py::test_total - assert 4 == 3
         +  where 4 = total([1, 2])
        1 failed in 0.01s
        """),
        Sample(tool: "pytest, import", counts: [0, 1, 0], failure: "ERROR collecting test_three.py\nModuleNotFoundError: No module named 'nothing_here'\ntest_three.py:1: in <module>", output: """
        ==================================== ERRORS ====================================
        ________________________ ERROR collecting test_three.py ________________________
        ImportError while importing test module 'test_three.py'.
        test_three.py:1: in <module>
            import nothing_here
        E   ModuleNotFoundError: No module named 'nothing_here'
        =========================== short test summary info ============================
        ERROR test_three.py
        1 error in 0.04s
        """),
        Sample(tool: "pytest, long", counts: [1234, 0, 0], output: "1234 passed, 3 warnings in 67.83s (0:01:07)\n"),
        Sample(tool: "unittest", counts: [2, 1, 1], failure: "test_rounds (test_cart.CartTest)\nAssertionError: 0.30000000000000004 != 0.3", output: """
        FAIL: test_rounds (test_cart.CartTest)
        ----------------------------------------------------------------------
        Traceback (most recent call last):
          File "test_cart.py", line 4, in test_rounds
            def test_rounds(self): self.assertEqual(0.1 + 0.2, 0.3)
        AssertionError: 0.30000000000000004 != 0.3

        ----------------------------------------------------------------------
        Ran 4 tests in 0.000s

        FAILED (failures=1, skipped=1, expected failures=1)
        """),
        Sample(tool: "vitest", counts: [1, 1, 1], failure: "src/cart.test.ts > cart > rounds\nAssertionError: expected 0.30000000000000004 to be 0.3 // Object.is equality", output: """
         ❯ src/cart.test.ts (3 tests | 1 failed | 1 skipped) 3ms
             × rounds 2ms

         Test Files  1 failed (1)
              Tests  1 failed | 1 passed | 1 skipped (3)
           Duration  75ms (transform 50%, import 22%, tests 19%, worker 10%)

        --- stderr ---
        ⎯⎯⎯⎯⎯⎯⎯ Failed Tests 1 ⎯⎯⎯⎯⎯⎯⎯

         FAIL  src/cart.test.ts > cart > rounds
        AssertionError: expected 0.30000000000000004 to be 0.3 // Object.is equality
        """),
        Sample(tool: "jest", counts: [34, 2, 1], failure: "cart › rounds\nexpect(received).toBe(expected) // Object.is equality\nExpected: 0.3", output: """
        FAIL src/cart.test.js
          ● Console

            console.log

          ● cart › rounds

            expect(received).toBe(expected) // Object.is equality

            Expected: 0.3
            Received: 0.30000000000000004

        Test Suites: 1 failed, 4 passed, 5 total
        Tests:       2 failed, 1 skipped, 34 passed, 37 total
        Snapshots:   0 total
        """),
        Sample(tool: "node", counts: [1, 1, 1], failure: "rounds\nAssertionError [ERR_ASSERTION]: 0.30000000000000004 == 0.3", output: """
        ✔ adds (0.263834ms)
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
          AssertionError [ERR_ASSERTION]: 0.30000000000000004 == 0.3
        """),
        Sample(tool: "tap", counts: [1, 1, 1], failure: "rounds\nerror: '0.30000000000000004 == 0.3'", output: """
        ok 1 - adds
        not ok 2 - rounds
          ---
          error: '0.30000000000000004 == 0.3'
          ...
        ok 3 - later # SKIP
        # tests 3
        # pass 1
        # fail 1
        # skipped 1
        """),
        Sample(tool: "bun", counts: [1, 1, 1], failure: "rounds\nerror: expect(received).toBe(expected)", output: """
        cart.test.ts:
        3 | test("rounds", () => { expect(0.1 + 0.2).toBe(0.3); });
        error: expect(received).toBe(expected)

        Expected: 0.3
        (fail) rounds [3.87ms]

         1 pass
         1 skip
         1 fail
         2 expect() calls
        Ran 3 tests across 1 file. [84.00ms]
        """),
        Sample(tool: "deno", counts: [1, 1, 1], failure: "rounds\nerror: Error: 0.30000000000000004 is not 0.3", output: """
        rounds ... FAILED (832µs)

         ERRORS

        rounds => ./cart_test.ts:2:6
        error: Error: 0.30000000000000004 is not 0.3

        FAILED | 1 passed | 1 failed | 1 ignored (1ms)
        """),
        Sample(tool: "mocha", counts: [2, 1, 1], failure: "cart\nrounds:\nAssertionError: expected 0.30000000000000004 to equal 0.3", output: """
          2 passing (12ms)
          1 pending
          1 failing

          1) cart
               rounds:

              AssertionError: expected 0.30000000000000004 to equal 0.3
        """),
        Sample(tool: "playwright", counts: [34, 1, 2], failure: "[chromium] › cart.spec.ts:3:1 › rounds\nError: expect(received).toBe(expected)\nExpected: 0.3", output: """
          1) [chromium] › cart.spec.ts:3:1 › rounds ────────────────────────────

            Error: expect(received).toBe(expected)

            Expected: 0.3

          1 failed
            [chromium] › cart.spec.ts:3:1 › rounds ─────────────────────────────
          2 skipped
          34 passed (12.3s)
        """),
        Sample(tool: "cargo", counts: [1, 1, 1], failure: """
        tests::rounds
        thread 'tests::rounds' (74212245) panicked at src/lib.rs:4:27:
        assertion `left == right` failed: rounding
        """, output: """
        test tests::adds ... ok
        test tests::rounds ... FAILED

        failures:

        ---- tests::rounds stdout ----

        thread 'tests::rounds' (74212245) panicked at src/lib.rs:4:27:
        assertion `left == right` failed: rounding
          left: 0.30000000000000004

        test result: FAILED. 1 passed; 1 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.00s

        --- stderr ---
        error: test failed, to rerun pass `--lib`
        """),
        Sample(tool: "cargo, several", counts: [15, 0, 0], output: """
        test result: ok. 12 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s
        test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
        """),
        Sample(tool: "cargo, compiler", failure: "error[E0308]: mismatched types\nsrc/lib.rs:3:38", output: """
           Compiling cart v0.1.0
        warning: unused variable: `x`
         --> src/lib.rs:2:9
        error[E0308]: mismatched types
         --> src/lib.rs:3:38
        error: could not compile `cart` (lib test) due to 1 previous error
        """),
        Sample(tool: "nextest", counts: [34, 2, 1], output: "     Summary [   0.123s] 37 tests run: 34 passed (1 slow), 2 failed, 1 skipped\n"),
        Sample(tool: "go", counts: [1, 1, 0], failure: "TestTotal\ncart_test.go:9: total is 4, want 3", output: """
        --- FAIL: TestTotal (0.00s)
            cart_test.go:9: total is 4, want 3
        FAIL
        FAIL\texample.com/cart\t0.234s
        ok  \texample.com/users\t(cached)
        ?   \texample.com/tools\t[no test files]
        FAIL
        """),
        Sample(tool: "go, every test", counts: [2, 1, 1], output: """
        --- PASS: TestAdds (0.00s)
        --- FAIL: TestTotal (0.00s)
        --- SKIP: TestLater (0.00s)
        --- PASS: TestUsers (0.00s)
            --- PASS: TestUsers/one (0.00s)
        FAIL\texample.com/cart\t0.234s
        ok  \texample.com/users\t0.1s
        """),
        Sample(tool: "go vet", failure: "./cart.go:7:2: undefined: totl", output: "# example.com/cart\n./cart.go:7:2: undefined: totl\nFAIL\texample.com/cart [build failed]\n".replacing("FAIL\t", with: "x ")),
        Sample(tool: "Swift Testing and XCTest", counts: [2, 3, 2], failure: "-[LibTests.OldTests testTotal] at Tests/LibTests/Old.swift:5\nXCTAssertEqual failed: (\"4\") is not equal to (\"3\") - too much", output: """
        Tests/LibTests/Old.swift:6: -[LibTests.OldTests testLater] : Test skipped - later
        Tests/LibTests/Old.swift:5: error: -[LibTests.OldTests testTotal] : XCTAssertEqual failed: ("4") is not equal to ("3") - too much
        Test Suite 'OldTests' failed at 2026-12-25 11:53:43.238.
        \t Executed 3 tests, with 1 test skipped and 1 failure (0 unexpected) in 0.065 (0.065) seconds
        Test Suite 'All tests' failed at 2026-12-25 11:53:43.238.
        \t Executed 3 tests, with 1 test skipped and 1 failure (0 unexpected) in 0.065 (0.067) seconds
        ➜ Test later() skipped: "later"
        ✔ Test adds() passed after 0.001 seconds.
        ✘ Test many(x:) recorded an issue with 1 argument x → 2 at New.swift:5:46: Expectation failed: x == 1
        ✘ Test many(x:) with 2 test cases failed after 0.001 seconds with 1 issue.
        ✘ Test "The total is right" failed after 0.001 seconds with 2 issues.
        ✘ Test run with 4 tests in 0 suites failed after 0.001 seconds with 3 issues.
        """),
        Sample(tool: "Swift Testing", counts: [103, 0, 0], output: """
        Test Suite 'All tests' passed at 2026-12-25 11:53:43.238.
        \t Executed 0 tests, with 0 failures (0 unexpected) in 0.000 (0.001) seconds
        ✔ Test run with 103 tests in 18 suites passed after 20.906 seconds.
        """),
        Sample(tool: "Swift Testing, one", failure: "\"The total is right\" at New.swift:4:45\nExpectation failed: total([1, 2]) == 3", output:
            "✘ Test \"The total is right\" recorded an issue at New.swift:4:45: Expectation failed: total([1, 2]) == 3\n"),
        Sample(tool: "maven", counts: [34, 2, 1], failure: "CartTest.rounds:12 expected: <0.3> but was: <0.30000000000000004>", output: """
        [ERROR] Tests run: 30, Failures: 2, Errors: 0, Skipped: 1, Time elapsed: 0.05 s <<< FAILURE! -- in CartTest
        [ERROR] Failures:
        [ERROR]   CartTest.rounds:12 expected: <0.3> but was: <0.30000000000000004>
        [ERROR] Tests run: 37, Failures: 1, Errors: 1, Skipped: 1
        """),
        Sample(tool: "gradle", counts: [35, 2, 0], output: "37 tests completed, 2 failed\n"),
        Sample(tool: "dotnet", counts: [34, 2, 1], output: "Failed!  - Failed:     2, Passed:    34, Skipped:     1, Total:    37, Duration: 12 ms - Cart.dll (net9.0)\n"),
        Sample(tool: "rspec", counts: [34, 2, 1], failure: "Cart rounds\nFailure/Error: expect(0.1 + 0.2).to eq(0.3)\nexpected: 0.3", output: """
          1) Cart rounds
             Failure/Error: expect(0.1 + 0.2).to eq(0.3)

               expected: 0.3
                    got: 0.30000000000000004

        37 examples, 2 failures, 1 pending
        """),
        Sample(tool: "mix", counts: [36, 2, 1], output: "2 doctests, 37 tests, 2 failures, 1 skipped\n".replacing("37 tests", with: "39 tests")),
        Sample(tool: "phpunit", counts: [35, 2, 0], output: "Tests: 37, Assertions: 50, Failures: 2.\n"),
        Sample(tool: "phpunit, fine", counts: [37, 0, 0], output: "OK (37 tests, 50 assertions)\n"),
        Sample(tool: "flutter", counts: [34, 2, 1], output: "00:01 +33 ~1 -2: cart rounds\n00:02 +34 ~1 -2: Some tests failed.\n"),
        Sample(tool: "ctest", counts: [35, 2, 0], output: "95% tests passed, 2 tests failed out of 37\n"),
        Sample(tool: "tsc", failure: "src/cart.ts(3,10): error TS2322: Type 'string' is not assignable to type 'number'.", output: """
        src/cart.ts(3,10): error TS2322: Type 'string' is not assignable to type 'number'.
        src/users.ts(1,1): error TS6133: 'x' is declared but its value is never read.
        """),
        Sample(tool: "tsc, in colour", failure: "src/cart.ts:3:10 - error TS2322: Type 'string' is not assignable to type 'number'.", output:
            "src/cart.ts:3:10 - error TS2322: Type 'string' is not assignable to type 'number'.\n"),
        Sample(tool: "eslint", failure: "src/cart.ts:3:10\n'x' is assigned a value but never used  no-unused-vars", output: """

        src/cart.ts
           1:1   warning  Missing comment  jsdoc
           3:10  error    'x' is assigned a value but never used  no-unused-vars

        ✖ 2 problems (1 error, 1 warning)
        """),
        Sample(tool: "ruff", failure: "F401 [*] `os` imported but unused\nsrc/cart.py:1:8", output: "F401 [*] `os` imported but unused\n --> src/cart.py:1:8\n  |\n1 | import os\n"),
        Sample(tool: "mypy", failure: "src/cart.py:3: error: Incompatible return value type (got \"str\", expected \"int\")  [return-value]", output:
            "src/cart.py:3: error: Incompatible return value type (got \"str\", expected \"int\")  [return-value]\nFound 1 error in 1 file (checked 12 source files)\n"),
        Sample(tool: "clang", failure: "src/cart.c:3:10: fatal error: 'nothing.h' file not found", output: "src/cart.c:3:10: fatal error: 'nothing.h' file not found\n"),
        Sample(tool: "vite", failure: "Could not resolve \"./nothing\"\nsrc/main.ts:1:7:", output: "✘ [ERROR] Could not resolve \"./nothing\"\n\n    src/main.ts:1:7:\n"),
        Sample(tool: "npm", failure: "Missing script: \"test\"", output: """
        npm error Missing script: "test"
        npm error
        npm error To see a list of scripts, run:
        npm error   npm run
        """),
        Sample(tool: "node, crash", failure: "TypeError: Cannot read properties of undefined (reading 'x')", output: "/work/x.js:3\n  a.b.x\n      ^\n\nTypeError: Cannot read properties of undefined (reading 'x')\n    at x.js:3\n"),
        Sample(tool: "make", failure: "scripts/lint.sh\nmake: *** [lint] Error 3", output: "scripts/lint.sh\nmake: *** [lint] Error 3\n"),
        Sample(tool: "something else", failure: "first line\nsecond line\nthird line", output: "line zero\nfirst line\n---\nsecond line\n\nthird line\n"),
        Sample(tool: "nothing at all", output: ""),
        Sample(tool: "a build", output: "✓ 412 modules transformed.\ndist/index.html  1.2 kB\n✓ built in 1.21s\n"),
    ]
}
