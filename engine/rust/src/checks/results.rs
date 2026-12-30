//! What the output of a test tool says: how many tests passed and failed.

use regex::Regex;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::LazyLock;

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TestResults {
    pub passed: usize,
    pub failed: usize,
    pub skipped: usize,
    /// Whether a tool told the numbers. Otherwise they are all zero.
    pub is_counted: bool,
    /// Three lines at most: which test, and why.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub first_failure: Option<String>,
    /// The names of the tests that failed, 20 at most. Nothing when the tool does not mark them.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub failures: Option<Vec<String>>,
}

#[derive(Debug, Clone, Copy, Default, PartialEq)]
struct Count {
    passed: usize,
    failed: usize,
    skipped: usize,
}

impl Count {
    /// All tests were counted, and then the ones that did not pass.
    fn rest(of: &str, failed: usize, skipped: usize) -> Count {
        Count { passed: number(of).saturating_sub(failed + skipped), failed, skipped }
    }
}

fn number(text: &str) -> usize {
    text.parse().unwrap_or(0)
}

/// A regular expression for a whole line, or for something in it.
pub struct Pattern(Regex);

impl Pattern {
    pub fn line(pattern: &str) -> Pattern {
        Pattern::anywhere(&format!(r"\A(?:{pattern})\z"))
    }

    pub fn anywhere(pattern: &str) -> Pattern {
        Pattern(Regex::new(pattern).expect("a pattern of this program"))
    }

    pub fn is_in(&self, text: &str) -> bool {
        self.0.is_match(text)
    }

    /// What stands in the line and in each group. A group that is not there is empty.
    pub fn read(&self, text: &str) -> Option<Vec<String>> {
        self.0.captures(text).map(|found| found.iter().map(|group| group.map_or(String::new(), |group| group.as_str().to_string())).collect())
    }
}

/// Numbers with the words next to them, such as "3 failed, 34 passed" or "Failures: 2".
struct Told(HashMap<String, usize>);

impl Told {
    fn before(text: &str) -> Told {
        static NUMBER_THEN_WORD: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(\d+) ([A-Za-z]+)").expect("a pattern"));
        Told::read(&NUMBER_THEN_WORD, text, 1, 2)
    }

    fn after(text: &str) -> Told {
        static WORD_THEN_NUMBER: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"([A-Za-z]+)[:=]\s*(\d+)").expect("a pattern"));
        Told::read(&WORD_THEN_NUMBER, text, 2, 1)
    }

    fn read(pattern: &Regex, text: &str, at: usize, word: usize) -> Told {
        let mut counts = HashMap::new();
        for found in pattern.captures_iter(text) {
            *counts.entry(found[word].to_lowercase()).or_default() += number(&found[at]);
        }
        Told(counts)
    }

    fn of(&self, words: &[&str]) -> usize {
        words.iter().filter_map(|word| self.0.get(*word)).sum()
    }
}

type Reading = fn(&[String]) -> Count;

static SUMMARIES: LazyLock<Vec<(Pattern, Reading)>> = LazyLock::new(|| {
    let list: Vec<(&str, Reading)> = vec![
        // pytest: ==== 3 failed, 34 passed, 2 skipped in 0.12s ====
        (r"=*\s*((?:\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed|deselected|warnings?|rerun)(?:, )?)+) in [\d.]+s(?: \([\d:]+\))?\s*=*", |found| {
            let told = Told::before(&found[1]);
            Count { passed: told.of(&["passed", "xfailed", "xpassed"]), failed: told.of(&["failed", "error", "errors"]), skipped: told.of(&["skipped"]) }
        }),
        // vitest: Tests  2 failed | 34 passed | 1 skipped (37)
        (r"Tests\s+(\d+ .*)\(\d+\)", |found| {
            let told = Told::before(&found[1]);
            Count { passed: told.of(&["passed"]), failed: told.of(&["failed"]), skipped: told.of(&["skipped", "todo"]) }
        }),
        // jest: Tests:       2 failed, 1 skipped, 34 passed, 37 total
        (r"Tests:\s+(\d+ .*), \d+ total", |found| {
            let told = Told::before(&found[1]);
            Count { passed: told.of(&["passed"]), failed: told.of(&["failed"]), skipped: told.of(&["skipped", "todo"]) }
        }),
        // node: ℹ pass 34, or # pass 34
        (r"[ℹ#] (pass|fail|skipped|todo) (\d+)", |found| {
            let count = number(&found[2]);
            match found[1].as_str() {
                "pass" => Count { passed: count, ..Default::default() },
                "fail" => Count { failed: count, ..Default::default() },
                _ => Count { skipped: count, ..Default::default() },
            }
        }),
        // mocha: 34 passing (12ms), bun: 34 pass, playwright: 34 passed (12.3s)
        (r"(\d+) (passing|pass|passed|flaky|failing|fail|failed|pending|skip|skipped|todo|did not run)(?: \([\d.]+ ?m?s?\))?", |found| {
            let count = number(&found[1]);
            if found[2].starts_with("pass") || found[2] == "flaky" {
                Count { passed: count, ..Default::default() }
            } else if found[2].starts_with("fail") {
                Count { failed: count, ..Default::default() }
            } else {
                Count { skipped: count, ..Default::default() }
            }
        }),
        // cargo: test result: ok. 34 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out
        (r"test result: .*", |found| {
            let told = Told::before(&found[0]);
            Count { passed: told.of(&["passed"]), failed: told.of(&["failed"]), skipped: told.of(&["ignored"]) }
        }),
        // cargo nextest: Summary [   0.12s] 37 tests run: 34 passed (1 slow), 2 failed, 1 skipped
        (r"Summary \[.*\] .*tests? run: (.*)", |found| {
            let told = Told::before(&found[1]);
            Count { passed: told.of(&["passed"]), failed: told.of(&["failed"]), skipped: told.of(&["skipped"]) }
        }),
        // phpunit: Tests: 37, Assertions: 50, Failures: 2.
        (r"Tests: \d+, Assertions: .*", |found| {
            let told = Told::after(&found[0]);
            Count::rest(&told.of(&["tests"]).to_string(), told.of(&["failures", "errors"]), told.of(&["skipped", "incomplete"]))
        }),
        (r"OK \((\d+) tests?, \d+ assertions?\)", |found| Count { passed: number(&found[1]), ..Default::default() }),
        // maven, once for each module. The lines for each class tell the time as well.
        (r"(?:\[\w+\] )?(Tests run: \d+, Failures: \d+, Errors: \d+, Skipped: \d+)", |found| {
            let told = Told::after(&found[1]);
            Count::rest(&told.of(&["run"]).to_string(), told.of(&["failures", "errors"]), told.of(&["skipped"]))
        }),
        // gradle, which only says it when something failed: 37 tests completed, 2 failed
        (r"(\d+) tests? completed(.*)", |found| {
            let told = Told::before(&found[2]);
            Count::rest(&found[1], told.of(&["failed"]), told.of(&["skipped"]))
        }),
        // dotnet, once for each project: Failed!  - Failed:     2, Passed:    34, Skipped:     1, Total:    37
        (r"(?:Passed|Failed)!\s+- (.*Total:.*)", |found| {
            let told = Told::after(&found[1]);
            Count { passed: told.of(&["passed"]), failed: told.of(&["failed"]), skipped: told.of(&["skipped"]) }
        }),
        // rspec and mix: 37 examples, 2 failures, 1 pending
        (r"(?:\d+ [a-z]+, )*(\d+) (?:examples?|tests?), (\d+) failures?(.*)", |found| {
            Count::rest(&found[1], number(&found[2]), Told::before(&found[3]).of(&["pending", "skipped", "excluded"]))
        }),
        // deno: ok | 34 passed | 0 failed | 1 ignored (12ms)
        (r"(?:ok|FAILED) \| (\d+ passed.*)", |found| {
            let told = Told::before(&found[1]);
            Count { passed: told.of(&["passed"]), failed: told.of(&["failed"]), skipped: told.of(&["ignored"]) }
        }),
        // dart and flutter: 00:01 +34 ~1 -2: Some tests failed.
        (r"[\d:]+ \+(\d+)(?: ~(\d+))?(?: -(\d+))?: (?:All tests passed!|Some tests failed\.)", |found| {
            Count { passed: number(&found[1]), failed: number(&found[3]), skipped: number(&found[2]) }
        }),
        // ctest: 95% tests passed, 2 tests failed out of 37
        (r"\d+% tests passed, (\d+) tests? failed out of (\d+)", |found| Count::rest(&found[2], number(&found[1]), 0)),
    ];
    list.into_iter().map(|(pattern, reading)| (Pattern::line(pattern), reading)).collect()
});

static UNITTEST_COUNT: LazyLock<Pattern> = LazyLock::new(|| Pattern::line(r"Ran (\d+) tests? in [\d.]+s"));
static UNITTEST_END: LazyLock<Pattern> = LazyLock::new(|| Pattern::line(r"(?:OK|FAILED)(?: \((.*)\))?"));
static GO_PACKAGE: LazyLock<Pattern> = LazyLock::new(|| Pattern::line(r"(ok|FAIL)\s+\S+\s+(?:\(cached\)|[\d.]+s|\[.* failed\]).*"));
static GO_TEST: LazyLock<Pattern> = LazyLock::new(|| Pattern::line(r"--- (PASS|FAIL|SKIP): \S+ \([\d.]+s\)"));
static SWIFT_RUN: LazyLock<Pattern> = LazyLock::new(|| Pattern::line(r"\S+ Test run with (\d+) tests?.* (passed|failed) after .*"));
static SWIFT_TEST: LazyLock<Pattern> = LazyLock::new(|| Pattern::line(r#"\S+ Test (?:"|[^\s"(]+\().* (failed after .*|skipped(?:: .*|\.)?)"#));
static XCTEST_SUITE: LazyLock<Pattern> = LazyLock::new(|| Pattern::line(r"Test Suite '(?:All|Selected) tests' (?:passed|failed) at .*"));
static XCTEST_COUNT: LazyLock<Pattern> = LazyLock::new(|| Pattern::line(r"Executed (\d+) tests?, with (?:(\d+) tests? skipped and )?(\d+) failures?.*"));

/// A line with none of these is not looked at, because there can be a hundred thousand.
const WORDS: [&str; 24] = [
    " passed", " failed", " skipped", " passing", " failing", " pending", " pass", " fail", " skip", "pass ", "fail ", "Ran ", "OK", "FAILED", "Tests", "ok ",
    "FAIL\t", "--- ", "Executed ", "Test Suite '", "completed", "Total:", " failure", " error",
];

/// Goes from line to line. Some tools need more than one to say it.
#[derive(Default)]
struct Reader {
    results: TestResults,
    unittest: Option<String>,
    xctest: Option<Count>,
    is_about_all: bool,
    swift_tests: Count,
    /// Go only tells which packages passed, unless it was asked for every test.
    packages: Count,
    tests: Count,
}

impl Reader {
    fn add(&mut self, count: Count) {
        self.results.passed += count.passed;
        self.results.failed += count.failed;
        self.results.skipped += count.skipped;
        self.results.is_counted = true;
    }

    fn read(&mut self, line: &str) {
        if let Some(found) = GO_PACKAGE.read(line) {
            *(if found[1] == "ok" { &mut self.packages.passed } else { &mut self.packages.failed }) += 1;
            return;
        }
        if let Some(found) = GO_TEST.read(line) {
            *(match found[1].as_str() {
                "PASS" => &mut self.tests.passed,
                "FAIL" => &mut self.tests.failed,
                _ => &mut self.tests.skipped,
            }) += 1;
            return;
        }
        let text = line.trim();
        if let Some(found) = UNITTEST_COUNT.read(text) {
            self.unittest = Some(found[1].clone());
        } else if let (Some(ran), Some(found)) = (&self.unittest, UNITTEST_END.read(text)) {
            // Failures that were expected are fine, and successes that were not expected are none.
            let told = Told::after(&found[1].replace("expected failures", "expected"));
            let count = Count::rest(ran, told.of(&["failures", "errors", "successes"]), told.of(&["skipped"]));
            self.add(count);
            self.unittest = None;
        } else if let Some(found) = SWIFT_RUN.read(text) {
            // How many failed only stands in the lines before.
            let failed = if found[2] == "failed" { self.swift_tests.failed.max(1) } else { 0 };
            self.add(Count::rest(&found[1], failed, self.swift_tests.skipped));
            self.swift_tests = Count::default();
        } else if let Some(found) = SWIFT_TEST.read(text) {
            *(if found[1].starts_with("failed") { &mut self.swift_tests.failed } else { &mut self.swift_tests.skipped }) += 1;
        } else if XCTEST_SUITE.is_in(text) {
            self.is_about_all = true;
        } else if let Some(found) = XCTEST_COUNT.read(text) {
            // XCTest says it for each suite, and at the end for all of them.
            let count = Count::rest(&found[1], number(&found[3]), number(&found[2]));
            let is_any = count != Count::default();
            if self.is_about_all {
                if is_any {
                    self.add(count);
                }
                self.xctest = None;
            } else if is_any {
                self.xctest = Some(count);
            }
            self.is_about_all = false;
        } else if let Some(count) = SUMMARIES.iter().find_map(|(pattern, reading)| pattern.read(text).map(|found| reading(&found))) {
            self.add(count);
        }
    }

    fn finish(mut self) -> TestResults {
        if let Some(count) = self.xctest {
            self.add(count);
        }
        // With every test told, the packages would count them once more. Go tells failed tests always.
        if self.tests.passed > 0 {
            self.add(self.tests);
        } else if self.packages != Count::default() {
            self.add(self.packages);
        }
        self.results
    }
}

impl TestResults {
    /// Adds up what all the tools in there say about themselves, since a script can start several.
    pub fn read(output: &str) -> TestResults {
        let mut reader = Reader::default();
        for line in lines(output, &WORDS) {
            reader.read(line);
        }
        reader.finish()
    }
}

/// The lines that have one of these words in them. What a tool says is never as long as some lines in a log.
pub fn lines<'a>(output: &'a str, words: &'a [&'a str]) -> impl Iterator<Item = &'a str> {
    output.split('\n').filter_map(move |line| {
        let line = line.strip_suffix('\r').unwrap_or(line);
        // Of a progress line that was written over again and again, only the last state counts.
        let line = line.rsplit('\r').next().unwrap_or(line);
        (line.len() < 2000 && words.iter().any(|word| line.contains(word))).then_some(line)
    })
}

/// Without colors and other signs for a terminal, and with the line ends that everybody else has.
pub fn plain(text: &str) -> String {
    let mut kept = String::with_capacity(text.len());
    let mut signs = text.chars().peekable();
    while let Some(sign) = signs.next() {
        if sign == '\r' && signs.peek() == Some(&'\n') {
            continue;
        }
        if sign != '\u{1b}' {
            kept.push(sign);
            continue;
        }
        match signs.next() {
            Some('[') => {
                signs.by_ref().find(|sign| ('\u{40}'..='\u{7e}').contains(sign));
            }
            // Up to a bell, or an escape and a backslash.
            Some(']') => {
                if signs.by_ref().find(|sign| matches!(sign, '\u{7}' | '\u{1b}')) == Some('\u{1b}') {
                    signs.next();
                }
            }
            _ => {}
        }
    }
    kept
}
