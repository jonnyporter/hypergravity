//! What the words of a line or of a message say about a change.

use super::model::HistoryCommit;
use regex::Regex;
use std::collections::HashSet;
use std::sync::OnceLock;

fn regex(cell: &'static OnceLock<Regex>, pattern: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pattern).expect("the pattern is right"))
}

/// An import that goes away was no longer needed. If it was, the program no longer builds.
pub fn is_import(line: &str) -> bool {
    static PATTERN: OnceLock<Regex> = OnceLock::new();
    // A point or an apostrophe between letters does not end a word.
    let pattern = r"^(?:@\w+ +)?(?:import|#include|#import|using|use|require|from \S+ import)(?:$|[^\w.:'’·]|[.:'’·](?:$|\P{Alphabetic}))";
    let line = line.trim_start_matches(|sign: char| sign == '\t' || (sign.is_whitespace() && !sign.is_control()));
    regex(&PATTERN, pattern).is_match(line)
}

/// True when the message names something from these lines, or says that things were taken out or reworked.
pub fn mentions<'a>(lines: impl Iterator<Item = &'a str>, rest: &str, commit: &HistoryCommit) -> bool {
    const REWORKING: &[&str] = &[
        "remov", "delet", "drop", "replac", "simplif", "refactor", "rewrit", "rework", "clean", "unus", "dead", "obsolet", "deprecat", "migrat",
        "inlin", "extract", "consolidat", "revert", "undo", "restor", "strip", "prun", "instead", "back",
    ];
    const COMMON: &[&str] = &[
        "return", "func", "function", "import", "from", "self", "this", "value", "string", "const", "public", "private", "static", "class", "struct",
        "export", "async", "await", "void", "null", "true", "false", "none", "with", "else", "while", "guard", "throw", "throws", "data", "item", "items",
    ];
    let message = parts(&message(commit), 4);
    if message.iter().any(|word| REWORKING.iter().any(|start| word.starts_with(start))) {
        return true;
    }
    let matches = |name: &str, words: &HashSet<String>| words.iter().any(|word| word.starts_with(name) || name.starts_with(word.as_str()));
    let named: HashSet<String> = lines.flat_map(|line| parts(line, 4)).filter(|word| !COMMON.contains(&word.as_str()) && matches(word, &message)).collect();
    if named.is_empty() {
        return false;
    }
    // A name that the rest of the file uses as well says nothing about these lines.
    let others = parts(rest, 4);
    named.iter().any(|name| !matches(name, &others))
}

/// True for messages that say nothing about the change.
pub fn is_vague(commit: &HistoryCommit) -> bool {
    const EMPTY: &[&str] = &[
        "update", "updates", "updated", "change", "changes", "changed", "fixes", "fixed", "more", "misc", "work", "working", "progress", "various", "stuff",
        "minor", "tweak", "tweaks", "commit", "save", "saved", "checkpoint", "final", "done", "temp", "test", "file", "files", "code", "some", "small",
        "this", "that", "with", "things", "latest", "current", "state", "next", "step", "again", "edit", "edits", "improvements", "cleanup",
        "the", "and", "for", "all", "fix", "wip", "add", "new", "now", "tmp", "etc", "its", "via", "use", "put", "set", "get", "not", "has", "was",
    ];
    // Three letters are enough here, so that "Update tax" counts as a message that says something.
    parts(&message(commit), 3).iter().all(|word| EMPTY.contains(&word.as_str()))
}

fn message(commit: &HistoryCommit) -> String {
    format!("{} {}", commit.subject, commit.body)
}

/// Words of at least so many letters, with names such as `rateLimit` and `rate_limit` taken apart.
fn parts(text: &str, minimum: usize) -> HashSet<String> {
    let words = split(text, char::is_alphabetic, |last| last.is_lowercase());
    words.into_iter().filter(|word| word.chars().count() >= minimum).map(|word| word.to_lowercase()).collect()
}

/// The words of a line, with names such as `rateLimit` and `rate_limit` taken apart, and without those that every program
/// is made of.
pub fn pieces(text: &str) -> HashSet<String> {
    const EVERYWHERE: &[&str] = &[
        "return", "func", "function", "fn", "def", "let", "var", "const", "val", "if", "else", "elif", "guard", "for", "while", "in", "of", "do", "end", "then",
        "self", "this", "super", "class", "struct", "enum", "import", "from", "public", "private", "static", "final", "export", "default", "async", "await",
        "try", "catch", "except", "throw", "throws", "raise", "switch", "case", "break", "continue", "pass", "new", "true", "false", "null", "nil", "none",
        "void", "int", "string", "str", "bool", "and", "or", "not", "is", "as", "the", "a", "an", "to", "with",
    ];
    let words = split(text, char::is_alphanumeric, |last| !last.is_uppercase());
    words.into_iter().map(|word| word.to_lowercase()).filter(|word| !EVERYWHERE.contains(&word.as_str())).collect()
}

/// A capital begins a new word when it stands behind a sign that ends one.
fn split(text: &str, is_part: impl Fn(char) -> bool, ends: impl Fn(char) -> bool) -> Vec<&str> {
    let mut words = Vec::new();
    let mut start: Option<usize> = None;
    let mut last = ' ';
    for (at, sign) in text.char_indices() {
        let is_new = sign.is_uppercase() && start.is_some() && ends(last);
        if !is_part(sign) || is_new {
            words.extend(start.map(|start| &text[start..at]));
            start = None;
        }
        if is_part(sign) && start.is_none() {
            start = Some(at);
        }
        last = sign;
    }
    words.extend(start.map(|start| &text[start..]));
    words
}

/// Only clear statements count: a revert, or a subject that starts by saying that something goes away.
pub fn announces_removal(commit: &HistoryCommit) -> bool {
    static PREFIX: OnceLock<Regex> = OnceLock::new();
    let subject = commit.subject.to_lowercase();
    if commit.body.contains("This reverts commit") || ["revert", "roll back", "rollback", "back out", "undo "].iter().any(|phrase| subject.contains(phrase)) {
        return true;
    }
    // Skips prefixes such as "fix(ui): ".
    let plain = regex(&PREFIX, r"^[a-z]+(\([^)]*\))?!?:\s*").replace(&subject, "");
    ["remove ", "removes ", "removed ", "delete ", "deletes ", "drop ", "drops ", "get rid of "].iter().any(|start| plain.starts_with(start))
}

/// The commit undoes another one as a whole, and does not just mention that.
pub fn is_revert(commit: &HistoryCommit) -> bool {
    commit.body.contains("This reverts commit") || commit.subject.to_lowercase().starts_with("revert")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_are_taken_apart() {
        let sorted = |words: HashSet<String>| {
            let mut words: Vec<String> = words.into_iter().collect();
            words.sort();
            words
        };
        assert_eq!(sorted(pieces("let rateLimit = max_items(HTTPServer2, for: user)")), ["httpserver2", "items", "limit", "max", "rate", "user"]);
        assert_eq!(sorted(parts("isRateLimited HTTPServer x2 übersetzt", 4)), ["httpserver", "limited", "rate", "übersetzt"]);
    }

    #[test]
    fn imports_of_several_languages() {
        for line in ["import os", "  from cart import total", "@testable import Kit", "#include <x.h>", "use crate::a;", "require('x')", "using System;", "import"] {
            assert!(is_import(line), "{line}");
        }
        for line in ["important = 1", "user = 2", "import.meta.url", "return import", "from x"] {
            assert!(!is_import(line), "{line}");
        }
    }
}
