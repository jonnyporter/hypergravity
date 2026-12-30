//! Reads what `git diff` prints. It works on bytes, because old text files are not always UTF-8.

use crate::checkpoints::snapshot::hex;
use sha2::{Digest, Sha256};

const NOTHING: &str = "0000000000000000000000000000000000000000";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FileStatus {
    Modified,
    Added,
    Deleted,
    Renamed,
    Binary,
    /// Git does not know it yet.
    Untracked,
}

impl FileStatus {
    pub fn letter(self) -> &'static str {
        match self {
            FileStatus::Modified => "M",
            FileStatus::Added => "A",
            FileStatus::Deleted => "D",
            FileStatus::Renamed => "R",
            FileStatus::Binary => "B",
            FileStatus::Untracked => "?",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum LineKind {
    Context,
    Addition,
    Deletion,
    NoNewline,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DiffLine {
    pub kind: LineKind,
    pub old_number: Option<usize>,
    pub new_number: Option<usize>,
    pub text: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DiffHunk {
    pub path: String,
    pub header: String,
    pub old_start: usize,
    pub old_count: usize,
    pub new_start: usize,
    pub new_count: usize,
    pub lines: Vec<DiffLine>,
    /// A mark for the content of the change, with its file and both versions of it.
    pub hash: String,
    pub old_blob: String,
    pub new_blob: String,
    /// Exactly what Git printed.
    pub raw: Vec<u8>,
}

impl DiffHunk {
    pub fn additions(&self) -> usize {
        self.lines.iter().filter(|line| line.kind == LineKind::Addition).count()
    }

    pub fn deletions(&self) -> usize {
        self.lines.iter().filter(|line| line.kind == LineKind::Deletion).count()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DiffFile {
    pub path: String,
    pub old_path: Option<String>,
    pub status: FileStatus,
    pub old_blob: String,
    pub new_blob: String,
    pub is_binary: bool,
    pub header_lines: Vec<String>,
    pub hunks: Vec<DiffHunk>,
}

const LOCK_FILES: [&str; 9] = [
    "Package.resolved", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "Cargo.lock", "Podfile.lock", "Gemfile.lock", "poetry.lock", "uv.lock",
];

/// Tools write these again and again, and nobody reads them line by line.
pub fn is_lockfile(path: &str) -> bool {
    LOCK_FILES.contains(&path.rsplit('/').next().unwrap_or(path))
}

pub fn parse(diff: &[u8]) -> Vec<DiffFile> {
    let bytes = lines(diff);
    let lines: Vec<String> = bytes.iter().map(|line| String::from_utf8_lossy(line).into_owned()).collect();
    let mut files = Vec::new();
    let mut at = 0;
    while at < lines.len() {
        if !lines[at].starts_with("diff --git ") {
            at += 1;
            continue;
        }
        let mut file = DiffFile {
            path: String::new(),
            old_path: None,
            status: FileStatus::Modified,
            old_blob: NOTHING.into(),
            new_blob: NOTHING.into(),
            is_binary: false,
            header_lines: vec![lines[at].clone()],
            hunks: Vec::new(),
        };
        let (mut old_path, mut new_path) = paths_of(&lines[at]).unzip();
        at += 1;
        while at < lines.len() && !lines[at].starts_with("diff --git ") && !lines[at].starts_with("@@ ") {
            let line = &lines[at];
            file.header_lines.push(line.clone());
            if line.starts_with("new file mode") {
                file.status = FileStatus::Added;
            } else if line.starts_with("deleted file mode") {
                file.status = FileStatus::Deleted;
            } else if let Some(name) = line.strip_prefix("rename from ") {
                (file.status, old_path) = (FileStatus::Renamed, Some(unquoted(name)));
            } else if let Some(name) = line.strip_prefix("rename to ") {
                (file.status, new_path) = (FileStatus::Renamed, Some(unquoted(name)));
            } else if let Some((old, new)) = line.strip_prefix("index ").and_then(|rest| rest.split(' ').next()?.split_once("..")) {
                (file.old_blob, file.new_blob) = (old.into(), new.into());
            } else if line.starts_with("Binary files ") || line == "GIT binary patch" {
                (file.is_binary, file.status) = (true, FileStatus::Binary);
            } else if line.starts_with("--- ") && field(line) != "/dev/null" {
                old_path = Some(without_side(&unquoted(field(line))));
            } else if line.starts_with("+++ ") && field(line) != "/dev/null" {
                new_path = Some(without_side(&unquoted(field(line))));
            }
            at += 1;
        }
        file.path = new_path.or(old_path.clone()).unwrap_or_else(|| "unknown".into());
        file.old_path = old_path.filter(|path| *path != file.path);
        while at < lines.len() && !lines[at].starts_with("diff --git ") {
            if !lines[at].starts_with("@@ ") {
                at += 1;
                continue;
            }
            let start = at;
            at += 1;
            while at < lines.len() && !lines[at].starts_with("diff --git ") && !lines[at].starts_with("@@ ") {
                at += 1;
            }
            file.hunks.push(hunk(&file, &lines[start], &bytes[start..at]));
        }
        files.push(file);
    }
    files
}

fn hunk(file: &DiffFile, header: &str, bytes: &[&[u8]]) -> DiffHunk {
    let (old_start, old_count, new_start, new_count) = numbers(header);
    let (mut old, mut new) = (old_start, new_start);
    let lines = bytes[1..].iter().map(|line| {
        let content = || text(line.get(1..).unwrap_or_default());
        match line.first() {
            Some(b'+') => {
                new += 1;
                DiffLine { kind: LineKind::Addition, old_number: None, new_number: Some(new - 1), text: content() }
            }
            Some(b'-') => {
                old += 1;
                DiffLine { kind: LineKind::Deletion, old_number: Some(old - 1), new_number: None, text: content() }
            }
            Some(b'\\') => DiffLine { kind: LineKind::NoNewline, old_number: None, new_number: None, text: String::from_utf8_lossy(line).into_owned() },
            _ => {
                (old, new) = (old + 1, new + 1);
                DiffLine { kind: LineKind::Context, old_number: Some(old - 1), new_number: Some(new - 1), text: content() }
            }
        }
    });
    let lines = lines.collect();
    let mut raw = bytes.join(&b'\n');
    raw.push(b'\n');
    let hash = sha256(format!("{}\n{}\n{}\n{}", file.path, file.old_blob, file.new_blob, String::from_utf8_lossy(&raw)).as_bytes());
    DiffHunk {
        path: file.path.clone(),
        header: header.to_string(),
        old_start,
        old_count,
        new_start,
        new_count,
        lines,
        hash,
        old_blob: file.old_blob.clone(),
        new_blob: file.new_blob.clone(),
        raw,
    }
}

pub fn sha256(bytes: &[u8]) -> String {
    hex(&Sha256::digest(bytes))
}

/// Lines without their line feed. A carriage return stays part of the line.
pub fn lines(bytes: &[u8]) -> Vec<&[u8]> {
    let mut lines: Vec<&[u8]> = bytes.split(|byte| *byte == b'\n').collect();
    if lines.last().is_some_and(|line| line.is_empty()) {
        lines.pop();
    }
    lines
}

/// One letter for each byte loses nothing when it is not UTF-8, and two different lines stay different.
pub fn text(line: &[u8]) -> String {
    match std::str::from_utf8(line) {
        Ok(text) => text.to_string(),
        Err(_) => line.iter().map(|byte| char::from(*byte)).collect(),
    }
}

/// A patch with a single hunk that `git apply` can use. It changes content only: a rename or a new permission in the same
/// diff is left alone, because it belongs to the file and not to this hunk.
pub fn single_hunk_patch(file: &DiffFile, hunk: &DiffHunk) -> Vec<u8> {
    let header = |start: &str| file.header_lines.iter().find(|line| line.starts_with(start));
    // Git wrote these, so names with quotes or spaces are already in the form it reads back.
    let name = |start: &str| header(start).map(|line| field(line)).filter(|name| *name != "/dev/null");
    let source = name("+++ ").or(name("--- ")).map_or_else(|| format!("b/{}", file.path), str::to_string);
    let named = |side: &str| match source.strip_prefix('"') {
        Some(rest) => format!("\"{side}/{}", &rest[2..]),
        None => format!("{side}/{}", &source[2..]),
    };
    let (old, new) = (named("a"), named("b"));
    let (creates, deletes) = (header("new file mode "), header("deleted file mode "));
    let mut lines = vec![format!("diff --git {old} {new}")];
    lines.extend(creates.or(deletes).cloned());
    // The tab ends a name that contains spaces.
    lines.push(if creates.is_some() { "--- /dev/null".into() } else { format!("--- {old}\t") });
    lines.push(if deletes.is_some() { "+++ /dev/null".into() } else { format!("+++ {new}\t") });
    let mut patch = (lines.join("\n") + "\n").into_bytes();
    patch.extend_from_slice(&hunk.raw);
    patch
}

/// The other direction of `unquoted`, for the lines that name a file.
pub fn quoted(side: &str, path: &str) -> String {
    if !path.bytes().any(|byte| byte < 0x20 || matches!(byte, 0x7f | b'"' | b'\\')) {
        return format!("{side}/{path}");
    }
    let mut text = format!("\"{side}/");
    for sign in path.chars() {
        match sign {
            '\\' | '"' => text.extend(['\\', sign]),
            '\x07' => text.push_str("\\a"),
            '\x08' => text.push_str("\\b"),
            '\t' => text.push_str("\\t"),
            '\n' => text.push_str("\\n"),
            '\x0b' => text.push_str("\\v"),
            '\x0c' => text.push_str("\\f"),
            '\r' => text.push_str("\\r"),
            '\0'..='\x1f' | '\x7f' => text.push_str(&format!("\\{:03o}", u32::from(sign))),
            _ => text.push(sign),
        }
    }
    text.push('"');
    text
}

/// The name in a `---` or `+++` line. Git ends a name that contains spaces with a tab.
fn field(line: &str) -> &str {
    let name = &line[4..];
    name.strip_suffix('\t').unwrap_or(name)
}

fn paths_of(line: &str) -> Option<(String, String)> {
    let rest = line.strip_prefix("diff --git ")?;
    let bytes = rest.as_bytes();
    if bytes.first() == Some(&b'"') {
        let mut end = 1;
        while end < bytes.len() && bytes[end] != b'"' {
            end += if bytes[end] == b'\\' { 2 } else { 1 };
        }
        let second = rest.get(end + 2..).filter(|second| !second.is_empty())?;
        return Some((without_side(&unquoted(&rest[..=end])), without_side(&unquoted(second))));
    }
    // Without a rename both names are the same, which also settles names that contain " b/".
    let middle = bytes.len() / 2;
    if bytes.len() % 2 == 1 && bytes.len() > 4 && bytes[middle] == b' ' && bytes[2..middle] == bytes[middle + 3..] {
        let name = rest[2..middle].to_string();
        return Some((name.clone(), name));
    }
    let gap = rest.find(" b/").or_else(|| rest.find(" \"b/"))?;
    Some((without_side(&rest[..gap]), without_side(&unquoted(&rest[gap + 1..]))))
}

fn without_side(path: &str) -> String {
    path.strip_prefix("a/").or(path.strip_prefix("b/")).unwrap_or(path).to_string()
}

/// Undoes the quoting that Git uses for names with quotes, backslashes or control characters.
fn unquoted(raw: &str) -> String {
    let Some(inner) = raw.strip_prefix('"').and_then(|rest| rest.strip_suffix('"')) else { return raw.to_string() };
    let bytes = inner.as_bytes();
    let (mut found, mut at) = (Vec::new(), 0);
    while at < bytes.len() {
        if bytes[at] != b'\\' || at + 1 >= bytes.len() {
            found.push(bytes[at]);
            at += 1;
            continue;
        }
        let digits = bytes.get(at + 1..at + 4).filter(|digits| (b'0'..=b'3').contains(&digits[0]));
        if let Some(value) = digits.and_then(|digits| u8::from_str_radix(std::str::from_utf8(digits).ok()?, 8).ok()) {
            found.push(value);
            at += 4;
            continue;
        }
        found.push(match bytes[at + 1] {
            b'a' => 7,
            b'b' => 8,
            b't' => 9,
            b'n' => 10,
            b'v' => 11,
            b'f' => 12,
            b'r' => 13,
            other => other,
        });
        at += 2;
    }
    String::from_utf8_lossy(&found).into_owned()
}

/// Reads `@@ -1,2 +3,4 @@`.
fn numbers(header: &str) -> (usize, usize, usize, usize) {
    let mut parts = header.split(' ').filter(|part| !part.is_empty()).skip(1);
    let mut range = || {
        let mut numbers = parts.next()?.get(1..)?.split(',').map(|number| number.parse().unwrap_or(1));
        Some((numbers.next()?, numbers.next().unwrap_or(1)))
    };
    match (range(), range()) {
        (Some((old_start, old_count)), Some((new_start, new_count))) => (old_start, old_count, new_start, new_count),
        _ => (1, 0, 1, 0),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_with_spaces_quotes_and_other_letters() {
        for (line, old, new) in [
            ("diff --git a/a b/c.txt b/a b/c.txt", "a b/c.txt", "a b/c.txt"),
            ("diff --git a/one.txt b/two.txt", "one.txt", "two.txt"),
            (r#"diff --git "a/\303\251.txt" "b/\303\251.txt""#, "é.txt", "é.txt"),
            (r#"diff --git "a/tab\there" "b/quote\"d""#, "tab\there", "quote\"d"),
        ] {
            assert_eq!(paths_of(line), Some((old.to_string(), new.to_string())), "{line}");
        }
    }

    #[test]
    fn quoted_names_come_back_the_same() {
        for name in ["plain.txt", "with space.txt", "é.txt", "a\"b\\c", "tab\t\u{1}\u{7f}é"] {
            assert_eq!(without_side(&unquoted(&quoted("a", name))), name);
        }
    }

    #[test]
    fn a_hunk_keeps_its_bytes_and_numbers() {
        let diff = b"diff --git a/a.txt b/a.txt\nindex 1111111..2222222 100644\n--- a/a.txt\n+++ b/a.txt\n@@ -2,3 +2,3 @@ top\n one\r\n-caf\xe9\n+cafe\n three\n\\ No newline at end of file\n";
        let files = parse(diff);
        let hunk = &files[0].hunks[0];
        assert_eq!((hunk.old_start, hunk.old_count, hunk.new_start, hunk.new_count), (2, 3, 2, 3));
        assert_eq!(hunk.lines.iter().map(|line| line.text.as_str()).collect::<Vec<_>>(), ["one\r", "café", "cafe", "three", "\\ No newline at end of file"]);
        assert_eq!((hunk.lines[3].old_number, hunk.lines[3].new_number), (Some(4), Some(4)));
        assert!(diff.ends_with(&hunk.raw) && hunk.additions() == 1 && hunk.deletions() == 1);
        assert!(single_hunk_patch(&files[0], hunk).starts_with(b"diff --git a/a.txt b/a.txt\n--- a/a.txt\t\n+++ b/a.txt\t\n@@ -2,3"));
    }
}
