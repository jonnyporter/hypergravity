//! Compares lines, and finds a change again by the lines around it.

use crate::git::diff::DiffHunk;
use std::ops::Range;

fn is_space(byte: u8) -> bool {
    byte == b' ' || (0x09..=0x0d).contains(&byte)
}

fn canonical_bytes(text: &str) -> impl Iterator<Item = u8> + '_ {
    text.bytes().filter(|byte| !is_space(*byte) && !matches!(byte, b',' | b';')).map(|byte| if matches!(byte, b'\'' | b'`') { b'"' } else { byte })
}

fn letter_bytes(text: &str) -> impl Iterator<Item = u8> + '_ {
    text.bytes().filter(|byte| !is_space(*byte))
}

/// What stays the same when a formatter goes over a line: no spaces, no commas or semicolons, and one kind of quotes.
pub fn canonical(text: &str) -> Vec<u8> {
    canonical_bytes(text).collect()
}

/// The line without its spaces.
pub fn letters(text: &str) -> Vec<u8> {
    letter_bytes(text).collect()
}

pub fn count_canonical(key: &[u8], lines: &[String]) -> usize {
    lines.iter().filter(|line| canonical_bytes(line).eq(key.iter().copied())).count()
}

pub fn count_letters(letters: &[u8], lines: &[String]) -> usize {
    lines.iter().filter(|line| letter_bytes(line).eq(letters.iter().copied())).count()
}

/// More than brackets and other signs.
pub fn is_significant(key: &[u8]) -> bool {
    key.iter().any(|byte| byte.is_ascii_alphanumeric() || *byte == b'_' || *byte >= 0x80)
}

pub fn is_significant_line(text: &str) -> bool {
    canonical_bytes(text).any(|byte| is_significant(&[byte]))
}

/// Long enough to be told from others, and not one of the lines that every program has.
pub fn is_distinctive(key: &[u8]) -> bool {
    const GENERIC: [&str; 13] = [
        "finally{", "finally:", "}finally{", "returnnil", "returnnull", "returntrue", "returnfalse", "returnNone", "returnTrue", "returnFalse", "continue",
        "default:", "{return}",
    ];
    key.len() >= 8 && !GENERIC.iter().any(|line| line.as_bytes() == key)
}

/// A line that brings in something from another file, in one of the usual languages.
pub fn is_import(line: &str) -> bool {
    let is_blank = |letter: char| letter == '\t' || (letter.is_whitespace() && !matches!(letter, '\n'..='\r' | '\u{85}' | '\u{2028}' | '\u{2029}'));
    let is_word = |letter: char| letter.is_alphanumeric() || letter == '_';
    let line = line.trim_start_matches(is_blank);
    // An attribute may stand before it, such as `@testable`.
    let after_mark = line.strip_prefix('@').and_then(|rest| {
        let name_end = rest.find(|letter| !is_word(letter)).filter(|end| *end > 0)?;
        rest[name_end..].starts_with(' ').then(|| rest[name_end..].trim_start_matches(' '))
    });
    let line = after_mark.unwrap_or(line);
    let ends_there = |rest: &str| {
        let mut letters = rest.chars();
        match letters.next() {
            Some(letter) if is_word(letter) => false,
            // Such a sign between two letters does not end a word, as in `import.meta`.
            Some('.' | '\'' | ':' | '\u{b7}' | '\u{2018}' | '\u{2019}') => !letters.next().is_some_and(char::is_alphabetic),
            _ => true,
        }
    };
    if ["import", "#include", "#import", "using", "use", "require"].iter().any(|word| line.strip_prefix(word).is_some_and(ends_there)) {
        return true;
    }
    let source = line.strip_prefix("from ").and_then(|rest| rest.find(char::is_whitespace).filter(|end| *end > 0).map(|end| &rest[end..]));
    source.and_then(|rest| rest.strip_prefix(" import")).is_some_and(ends_there)
}

/// A file that tools write again whenever something else changes.
pub fn is_lockfile(path: &str) -> bool {
    const NAMES: [&str; 9] = [
        "Package.resolved", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "Cargo.lock", "Podfile.lock", "Gemfile.lock", "poetry.lock", "uv.lock",
    ];
    path.rsplit('/').next().is_some_and(|name| NAMES.contains(&name))
}

/// The lines of a file, with a mark before the first and after the last one, so that a block of lines can be told by them.
#[derive(Debug)]
pub struct Text(Vec<String>);

impl Text {
    pub fn new(lines: impl Iterator<Item = String>) -> Text {
        Text(std::iter::once("\0BOF".to_string()).chain(lines).chain(std::iter::once("\0EOF".to_string())).collect())
    }

    pub fn lines(&self) -> &[String] {
        &self.0[1..self.0.len() - 1]
    }

    /// With the marks, which puts line 1 at the index 1.
    pub fn anchored(&self) -> &[String] {
        &self.0
    }
}

fn count_block(block: &[String], lines: &[String]) -> usize {
    if block.is_empty() { 0 } else { lines.windows(block.len()).filter(|window| *window == block).count() }
}

/// A change as what stood there before and after it, with as much around it as it takes to find it.
#[derive(Debug)]
pub struct Blocks<'a> {
    old: &'a [String],
    new: &'a [String],
    old_in_base: usize,
    new_in_tip: usize,
}

impl<'a> Blocks<'a> {
    /// Takes in up to four more lines that both sides share, so that a blank line still tells the old from the new.
    pub fn of(hunk: &DiffHunk, base: &'a Text, tip: &'a Text) -> Option<Blocks<'a>> {
        let range = |start: usize, count: usize| if count == 0 { start + 1..start + 1 } else { start..start + count };
        let (mut old, mut new) = (range(hunk.old_start, hunk.old_count), range(hunk.new_start, hunk.new_count));
        let (base, tip) = (base.anchored(), tip.anchored());
        if old.end > base.len() || new.end > tip.len() {
            return None;
        }
        for _ in 0..4 {
            let found = Blocks::if_told_apart(&base[old.clone()], &tip[new.clone()], base, tip);
            if found.as_ref().is_some_and(|blocks| blocks.old_in_base == 1) || !grow(&mut old, &mut new, base, tip) {
                return found;
            }
        }
        Blocks::if_told_apart(&base[old], &tip[new], base, tip)
    }

    fn if_told_apart(old: &'a [String], new: &'a [String], base: &[String], tip: &[String]) -> Option<Blocks<'a>> {
        if old == new {
            return None;
        }
        let blocks = Blocks { old, new, old_in_base: count_block(old, base), new_in_tip: count_block(new, tip) };
        (blocks.old_in_base > count_block(old, tip) && blocks.new_in_tip > count_block(new, base)).then_some(blocks)
    }

    pub fn has_old(&self, text: &Text) -> bool {
        count_block(self.old, text.anchored()) >= self.old_in_base
    }

    pub fn has_new(&self, text: &Text) -> bool {
        count_block(self.new, text.anchored()) >= self.new_in_tip
    }
}

fn grow(old: &mut Range<usize>, new: &mut Range<usize>, base: &[String], tip: &[String]) -> bool {
    let before = old.start > 0 && new.start > 0 && base[old.start - 1] == tip[new.start - 1];
    if before {
        (old.start, new.start) = (old.start - 1, new.start - 1);
    }
    let after = old.end < base.len() && new.end < tip.len() && base[old.end] == tip[new.end];
    if after {
        (old.end, new.end) = (old.end + 1, new.end + 1);
    }
    before || after
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::diff::parse;

    #[test]
    fn what_a_formatter_leaves_alone() {
        assert_eq!(canonical("\t print( 'a', `b` );\r"), b"print(\"a\"\"b\")");
        assert_eq!(letters("\t print( 'a', `b` );\r"), b"print('a',`b`);");
        let lines = ["a = 'x',", "a = \"x\"", "b"].map(String::from);
        assert_eq!((count_canonical(&canonical("a='x'"), &lines), count_letters(&letters("a='x',"), &lines)), (2, 1));
        assert!(is_significant_line("  é") && is_significant_line("_") && !is_significant_line(" }); // -") && !is_significant_line(""));
    }

    #[test]
    fn lines_that_every_program_has_are_not_distinctive() {
        for (line, is_so) in [("record(x)", true), ("a = 1;", false), ("return null;", false), ("} finally {", false), ("continue", false), ("return nothing", true)] {
            assert_eq!(is_distinctive(&canonical(line)), is_so, "{line}");
        }
    }

    #[test]
    fn imports_of_the_usual_languages() {
        for line in [
            "import os", "  import Foundation", "@testable  import Engine", "#include <stdio.h>", "#import \"a.h\"", "using System;", "use std::fs;", "require('fs')",
            "from os import path", "from . import views", "import", "use: x", "\u{a0}import a",
        ] {
            assert!(is_import(line), "{line}");
        }
        for line in [
            "important = 1", "import.meta.env", "useful()", "from os", "from os  import path", "@ import x", "@a.b import x", "from  import x", "",
            "let import", "require_all",
        ] {
            assert!(!is_import(line), "{line}");
        }
    }

    #[test]
    fn lock_files_by_their_name() {
        assert!(is_lockfile("yarn.lock") && is_lockfile("app/web/package-lock.json") && !is_lockfile("lock/yarn.lock.md") && !is_lockfile("Yarn.lock"));
    }

    fn text(lines: &str) -> Text {
        Text::new(lines.lines().map(String::from))
    }

    fn blocks(before: &str, after: &str, diff: &str) -> Option<(Vec<String>, Vec<String>, usize)> {
        let hunk = parse(format!("diff --git a/a b/a\n--- a/a\n+++ b/a\n{diff}").as_bytes()).remove(0).hunks.remove(0);
        let (before, after) = (text(before), text(after));
        Blocks::of(&hunk, &before, &after).map(|blocks| (blocks.old.to_vec(), blocks.new.to_vec(), blocks.old_in_base))
    }

    #[test]
    fn a_change_is_found_by_the_lines_around_it() {
        let texts = |lines: &[&str]| lines.iter().map(|line| line.to_string()).collect();
        let block = |old: &[&str], new: &[&str], count: usize| Some((texts(old), texts(new), count));
        // A deletion has nothing in its place, and the start of the file is a neighbour as well.
        assert_eq!(blocks("a\nb\nc\n", "a\nc\n", "@@ -2 +1,0 @@\n-b\n"), block(&["a", "b", "c"], &["a", "c"], 1));
        assert_eq!(blocks("a\nb\n", "b\n", "@@ -1 +0,0 @@\n-a\n"), block(&["\0BOF", "a", "b"], &["\0BOF", "b"], 1));
        assert_eq!(blocks("a\n", "b\n", "@@ -1 +1 @@\n-a\n+b\n"), block(&["a"], &["b"], 1));
        // The same lines stand in many places, so it takes more of them, and in the end it is one of several.
        let (many, one_less) = ("x\n\n".repeat(12), format!("{}{}", "x\n\n".repeat(6), "x\n\n".repeat(6).replacen("x\n", "", 1)));
        let found = blocks(&many, &one_less, "@@ -13 +12,0 @@\n-x\n").unwrap();
        assert!(found.2 > 1 && found.0.len() == 9 && found.1.len() == 8, "{found:?}");
        // Numbers of another file, and a change that is none.
        assert_eq!(blocks("a\n", "b\n", "@@ -7 +7 @@\n-a\n+b\n"), None);
        assert_eq!(blocks("a\n", "a\n", "@@ -1 +1 @@\n-a\n+a\n"), None);
    }

    #[test]
    fn a_block_counts_as_often_as_it_is_there() {
        let lines = ["a", "a", "a", "b"].map(String::from);
        assert_eq!((count_block(&lines[..2], &lines), count_block(&[], &lines), count_block(&lines, &lines[1..])), (2, 0, 0));
    }
}
