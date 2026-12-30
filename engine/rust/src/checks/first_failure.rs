//! Which test failed first and why, or what a compiler or linter found first.

use super::results::{lines, Pattern};
use regex::Regex;
use std::sync::LazyLock;

macro_rules! patterns {
    ($($name:ident = $pattern:expr;)*) => { $(static $name: LazyLock<Pattern> = LazyLock::new(|| Pattern::line($pattern));)* };
}

patterns! {
    PYTEST_TEST = r"_{3,} (.+?) _{3,}";
    PYTEST_BAR = r"[_=]{3,} .+ [_=]{3,}";
    PYTEST_PLACE = r"\S+:\d+: .*";
    PYTEST_SHORT = r"(?:FAILED|ERROR) (\S+(?:::.+?)?)(?: - (.*))?";
    UNITTEST_TEST = r"(?:FAIL|ERROR): (\S+ \(.*\)).*";
    EXCEPTION = r"(?:[\w.]+\.)?\w*(?:Error|Exception|Failure)(?::.*)?";
    JEST_TEST = r"\s*● (.+)";
    VITEST_TEST = r"\s*FAIL\s+(\S.* > .+)";
    NODE_TEST = r"\s*✖ (.+?)(?: \([\d.]+ms\))?";
    TAP_TEST = r"\s*not ok \d+ - (.+)";
    BUN_TEST = r"\(fail\) (.+?)(?: \[[\d.]+m?s\])?";
    FIRST_OF_LIST = r"\s+1\) (.+?)(?: [─-]{3,})?";
    DENO_TEST = r"(\S.*) => \S+:\d+:\d+";
    CARGO_TEST = r"---- (.+) stdout ----";
    GO_TEST = r"\s*--- FAIL: (\S+).*";
    SWIFT_TEST = r"\S+ Test (.+?) recorded an issue.*? at (\S+?): (.*)";
    XC_TEST = r"(\S+?:\d+): error: (-\[.+?\]|\S+) : (.*)";
    MAVEN_TEST = r"\[ERROR\]\s+(\S+\.\S+:\d+.*)";
    PLACE = r"\s*(?:error )?\S*[^\s:(][(:]\d+(?:[:,]\d+\)?)?\)?:? (?:- )?(?:fatal )?error\b.*";
    RUST_ERROR = r"error(?:\[E\d+\])?: .*";
    ARROW = r"\s*--> (\S+:\d+:\d+)";
    ESLINT = r"\s+(\d+:\d+)\s+error\s+(.+)";
    BUNDLER = r"(?:[✘X] \[ERROR\]|ERROR in) (.+)";
    PLAIN_PLACE = r"\S+\.(?:py|pyi|go|c|cc|cpp|m|rb|php):\d+(?::\d+)?: (.+)";
    NO_NAME = r"failing tests:?|.*# (?:SKIP|TODO).*|\d+ problems?.*";
    NPM = r"npm (?:error|ERR!) (Missing script.*)";
    MAKE = r"g?make(?:\[\d+\])?(?:\.exe)?: \*\*\* .*";
    ANY_ERROR = r"\s*(?:\S+: )?(?:fatal error|[Ff]atal|[Ee]rror|ERROR|Failed to compile)\b.*";
}

/// Quick to find, because there can be a hundred thousand lines.
const WORDS: [&str; 20] = [
    "rror", "ERROR", "FAIL", "fail", "●", "✖", "✘", "not ok", " 1) ", "___", "stdout ----", "--> ", " => ", "xception", ".py:", ".go:", ".rb:", ".php:", "***",
    "recorded an issue",
];

fn jest_test(line: &str) -> Option<Vec<String>> {
    JEST_TEST.read(line).filter(|found| !found[1].starts_with("Console"))
}

type Mark = (fn(&str) -> Option<Vec<String>>, usize);

static MARKS: [Mark; 13] = [
    (|line| PYTEST_TEST.read(line), 1),
    (|line| UNITTEST_TEST.read(line), 1),
    (jest_test, 1),
    (|line| VITEST_TEST.read(line), 1),
    (|line| NODE_TEST.read(line), 1),
    (|line| TAP_TEST.read(line), 1),
    (|line| BUN_TEST.read(line), 1),
    (|line| DENO_TEST.read(line), 1),
    (|line| CARGO_TEST.read(line), 1),
    (|line| GO_TEST.read(line), 1),
    (|line| SWIFT_TEST.read(line), 1),
    (|line| XC_TEST.read(line), 2),
    (|line| MAVEN_TEST.read(line), 1),
];

/// Three lines at most.
pub fn first_failure(output: &str) -> Option<String> {
    let output = output.replace("\r\n", "\n");
    let is_end = |sign: char| matches!(sign, '\n' | '\r' | '\u{b}' | '\u{c}' | '\u{85}' | '\u{2028}' | '\u{2029}');
    let lines: Vec<String> = output.split(is_end).map(|line| if line.len() < 2000 { line.to_string() } else { cut(line, 300, 300) }).collect();
    let mut weak = None;
    for (index, line) in lines.iter().enumerate().filter(|(_, line)| WORDS.iter().any(|word| line.contains(word))) {
        if let Some(found) = failure(index, line, &lines) {
            return joined(found);
        }
        if weak.is_none() {
            weak = sign(index, line, &lines);
        }
    }
    // Nothing in there looks like a test or a place in a file. The last words are usually the ones that say why.
    joined(weak.unwrap_or_else(|| last(&lines, 3, |line| line.contains(char::is_alphabetic))))
}

/// The names of the tests that failed, in the words of the tool, each of them once.
pub fn failures(output: &str) -> Option<Vec<String>> {
    const MOST: usize = 20;
    let (mut names, mut short): (Vec<String>, Vec<String>) = Default::default();
    for line in lines(output, &WORDS) {
        if names.len() >= MOST {
            break;
        }
        if let Some(found) = MARKS.iter().find_map(|(read, name)| read(line).map(|found| found[*name].clone())) {
            let name = found.trim_matches(['"', ' ']).to_string();
            if !names.contains(&name) && !NO_NAME.is_in(&name) {
                names.push(name);
            }
        } else if let (true, Some(found)) = (short.len() < MOST && line.contains("::"), PYTEST_SHORT.read(line)) {
            short.push(found[1].clone());
        }
    }
    // Pytest can be told to leave out everything but these.
    let found = if names.is_empty() { short } else { names };
    (!found.is_empty()).then_some(found)
}

fn cut(text: &str, most: usize, kept: usize) -> String {
    if text.chars().count() > most { text.chars().take(kept).chain(['…']).collect() } else { text.to_string() }
}

fn joined(lines: Vec<String>) -> Option<String> {
    let kept: Vec<String> = lines.iter().map(|line| line.trim()).filter(|line| !line.is_empty()).take(3).map(|line| cut(line, 300, 299)).collect();
    (!kept.is_empty()).then(|| kept.join("\n"))
}

/// The last lines of which something is true, in their order.
fn last(lines: &[String], most: usize, is_wanted: impl Fn(&str) -> bool) -> Vec<String> {
    let mut found: Vec<String> = lines.iter().rev().filter(|line| is_wanted(line)).take(most).cloned().collect();
    found.reverse();
    found
}

/// The next lines that say something.
fn following(index: usize, lines: &[String], most: usize, is_end: impl Fn(&str) -> bool) -> Vec<String> {
    let next = lines.iter().skip(index + 1).take(40).take_while(|line| !is_end(line));
    next.filter(|line| line.contains(char::is_alphanumeric)).take(most).cloned().collect()
}

fn first_after(index: usize, lines: &[String], within: usize, is_wanted: impl Fn(&str) -> bool) -> Option<String> {
    lines.iter().skip(index + 1).take(within).find(|line| is_wanted(line)).cloned()
}

fn before(index: usize, lines: &[String], within: usize) -> &[String] {
    &lines[index.saturating_sub(within)..index]
}

/// Tests by the way each tool marks them, and places in a file.
fn failure(index: usize, line: &str, lines: &[String]) -> Option<Vec<String>> {
    let with = |name: &str, more: Vec<String>| Some(std::iter::once(name.to_string()).chain(more).collect::<Vec<_>>());
    let never = |_: &str| false;
    if let Some(found) = PYTEST_TEST.read(line) {
        // The name, the first line that says what was wrong, and where.
        let block: Vec<String> = lines.iter().skip(index + 1).take(400).take_while(|line| !PYTEST_BAR.is_in(line)).cloned().collect();
        let what = block.iter().find(|line| line.starts_with("E  ")).map(|line| line[1..].to_string());
        let place = last(&block[block.len().saturating_sub(40)..], 1, |line| PYTEST_PLACE.is_in(line));
        return with(&found[1], what.into_iter().chain(place).collect());
    }
    if let (true, Some(found)) = (line.contains("::") || line.contains(".py"), PYTEST_SHORT.read(line)) {
        return with(&found[1], vec![found[2].clone()]);
    }
    if let Some(found) = UNITTEST_TEST.read(line) {
        // After the way there comes the error itself.
        return with(&found[1], first_after(index, lines, 200, |line| EXCEPTION.is_in(line)).into_iter().collect());
    }
    if let Some(found) = jest_test(line) {
        return with(&found[1], following(index, lines, 2, never));
    }
    if let Some(found) = VITEST_TEST.read(line) {
        return with(&found[1], following(index, lines, 1, never));
    }
    if let Some(found) = NODE_TEST.read(line).filter(|found| !found[1].starts_with("failing tests")) {
        let is_exception = |line: &str| EXCEPTION.is_in(line.trim().split(" [").next().unwrap_or(""));
        return with(&found[1], first_after(index, lines, 400, is_exception).into_iter().collect());
    }
    if let Some(found) = TAP_TEST.read(line).filter(|_| !line.contains("# SKIP") && !line.contains("# TODO")) {
        return with(&found[1], first_after(index, lines, 30, |line| line.contains("error:")).into_iter().collect());
    }
    if let Some(found) = BUN_TEST.read(line) {
        return with(&found[1], last(before(index, lines, 40), 1, |line| line.starts_with("error: ")));
    }
    if let Some(found) = FIRST_OF_LIST.read(line) {
        return with(&found[1], following(index, lines, 2, never));
    }
    if let Some(found) = DENO_TEST.read(line) {
        return with(&found[1], following(index, lines, 1, never));
    }
    if let Some(found) = CARGO_TEST.read(line) {
        return with(&found[1], following(index, lines, 2, never));
    }
    if let Some(found) = GO_TEST.read(line) {
        return with(&found[1], following(index, lines, 2, |line| !line.starts_with(' ')));
    }
    if let Some(found) = SWIFT_TEST.read(line) {
        return with(&format!("{} at {}", found[1], found[2]), vec![found[3].clone()]);
    }
    if let Some(found) = XC_TEST.read(line) {
        return with(&format!("{} at {}", found[2], found[1]), vec![found[3].clone()]);
    }
    if let Some(found) = MAVEN_TEST.read(line) {
        return with(&found[1], vec![]);
    }
    if PLACE.is_in(line) {
        return with(line, vec![]);
    }
    if let (true, Some(found)) = (RUST_ERROR.is_in(line), lines.get(index + 1).and_then(|next| ARROW.read(next))) {
        return with(line, vec![found[1].clone()]);
    }
    if let (true, Some(found)) = (index > 0 && !lines[index.saturating_sub(1)].starts_with("warning"), ARROW.read(line)) {
        return with(&lines[index - 1], vec![found[1].clone()]);
    }
    if let Some(found) = ESLINT.read(line) {
        static GAPS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\s{2,}").expect("a pattern"));
        // The file stands above its messages.
        let file = last(before(index, lines, 2000), 1, |line| !line.is_empty() && !line.starts_with(' ')).pop();
        return with(&format!("{}{}", file.map_or(String::new(), |file| format!("{file}:")), found[1]), vec![GAPS.replace_all(&found[2], "  ").into_owned()]);
    }
    if let Some(found) = BUNDLER.read(line) {
        return with(&found[1], following(index, lines, 1, never));
    }
    let is_harmless = |words: &str| ["warning", "Warning", ": note"].iter().any(|word| words.contains(word));
    if PLAIN_PLACE.read(line).is_some_and(|found| !is_harmless(&found[1])) {
        return with(line, vec![]);
    }
    None
}

/// Signs of something that went wrong, and could also be about something else.
fn sign(index: usize, line: &str, lines: &[String]) -> Option<Vec<String>> {
    if let Some(found) = NPM.read(line) {
        return Some(vec![found[1].clone()]);
    }
    // It only says that something failed. What it was stands before.
    if MAKE.is_in(line) {
        let mut found = last(before(index, lines, 20), 2, |line| line.contains(char::is_alphabetic));
        found.push(line.to_string());
        return Some(found);
    }
    if EXCEPTION.is_in(line) {
        return Some(vec![line.to_string()]);
    }
    ANY_ERROR.is_in(line).then(|| std::iter::once(line.to_string()).chain(following(index, lines, 1, |_| false)).collect())
}
