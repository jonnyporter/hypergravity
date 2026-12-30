//! Turns commit subjects and branch names into something that reads like a title. What has no name of its own gets nothing,
//! and whoever shows it finds the words.

use regex::Regex;
use std::path::Path;
use std::sync::OnceLock;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Agent {
    Claude,
    Codex,
    Antigravity,
    Cursor,
    Aider,
}

impl Agent {
    const ALL: [Agent; 5] = [Agent::Codex, Agent::Claude, Agent::Cursor, Agent::Aider, Agent::Antigravity];

    /// The name that the helper has for it.
    pub fn word(self) -> &'static str {
        match self {
            Agent::Claude => "claude",
            Agent::Codex => "codex",
            Agent::Antigravity => "antigravity",
            Agent::Cursor => "cursor",
            Agent::Aider => "aider",
        }
    }

    /// By the files that it leaves in a folder.
    pub fn in_folder(folder: &Path) -> Option<Agent> {
        let marks = [(".claude", Agent::Claude), (".codex", Agent::Codex), (".cursor", Agent::Cursor), (".aider.chat.history.md", Agent::Aider)];
        marks.into_iter().find(|(name, _)| folder.join(name).exists()).map(|(_, agent)| agent)
    }

    pub fn of_branch(branch: &str) -> Option<Agent> {
        let branch = branch.to_lowercase();
        let start = branch.split(['/', '-']).find(|part| !part.is_empty()).filter(|_| branch.contains(['/', '-']))?;
        Agent::ALL.into_iter().find(|agent| agent.word() == start)
    }
}

const KINDS: [&str; 10] = ["feature", "feat", "fix", "bugfix", "hotfix", "chore", "task", "wip", "user", "hyg"];

fn regex(cell: &'static OnceLock<Regex>, pattern: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pattern).expect("the pattern is right"))
}

/// One commit says best what the work is. For more of them the branch does, unless its name was made up by a tool.
pub fn of(branch: &str, commits: usize, first_subject: Option<&str>) -> String {
    match first_subject.and_then(from_subject) {
        Some(subject) if commits == 1 || is_made_up(branch) => subject,
        _ => from_branch(branch),
    }
}

/// "claude/brave-hopper-x7a2k9", "worktree-3" and "4f2c91ab" do not describe any work.
pub fn is_made_up(branch: &str) -> bool {
    let name = branch.split('/').rfind(|part| !part.is_empty()).unwrap_or_default().to_lowercase();
    let mut parts = name.split(['-', '_']).filter(|part| !part.is_empty());
    let Some(first) = parts.next() else { return true };
    let last = parts.next_back().unwrap_or(first);
    if first == "worktree" || first == "patch" {
        return true;
    }
    let count = |test: fn(&u8) -> bool| last.bytes().filter(test).count();
    let (digits, letters) = (count(u8::is_ascii_digit), count(|sign| sign.is_ascii_alphabetic()));
    last.is_ascii() && last.len() >= 5 && digits > 0 && letters > 0 && digits + count(|sign| (b'a'..=b'f').contains(sign)) >= last.len() / 2
}

/// "feat(api): add rate limits (#12)" becomes "Add rate limits". Nothing when the subject says nothing.
pub fn from_subject(subject: &str) -> Option<String> {
    static KIND: OnceLock<Regex> = OnceLock::new();
    static NUMBER: OnceLock<Regex> = OnceLock::new();
    const EMPTY: [&str; 14] =
        ["", "wip", "work in progress", "fix", "fixes", "update", "updates", "changes", "save", "tmp", "temp", "test", "commit", "initial commit"];
    let mut text = subject.trim();
    for start in ["fixup! ", "squash! ", "amend! "] {
        text = text.strip_prefix(start).unwrap_or(text);
    }
    let text = regex(&KIND, r"^(?i)[a-z]{2,12}(\([^)]*\))?!?:\s+").replace(text, "");
    let text = regex(&NUMBER, r"\s*\(#\d+\)$").replace(&text, "");
    let text = text.trim_end_matches('.');
    let plain = text.to_lowercase();
    if EMPTY.contains(&plain.as_str()) || plain.starts_with("merge ") || !text.contains(char::is_alphabetic) {
        return None;
    }
    Some(capitalized(text))
}

/// "codex/webhook-retry" becomes "Webhook retry".
pub fn from_branch(branch: &str) -> String {
    let mut parts: Vec<&str> = branch.split('/').filter(|part| !part.is_empty()).collect();
    if parts.len() > 1 && (Agent::of_branch(branch).is_some() || KINDS.contains(&parts[0].to_lowercase().as_str())) {
        parts.remove(0);
    }
    let words = parts.join(" ").split(['-', '_', ' ']).filter(|word| !word.is_empty()).collect::<Vec<_>>().join(" ");
    if words.is_empty() { branch.to_string() } else { capitalized(&words) }
}

/// The title and the branch. Git writes "WIP on main: 1234567 Subject" when nobody named a stash, and "On main: name"
/// otherwise.
pub fn from_stash(subject: &str) -> (Option<String>, Option<String>) {
    static UNNAMED: OnceLock<Regex> = OnceLock::new();
    static NAMED: OnceLock<Regex> = OnceLock::new();
    if let Some(told) = regex(&UNNAMED, r"^WIP on (.+?): [0-9a-f]+\s").captures(subject) {
        return (None, Some(told[1].to_string()));
    }
    match regex(&NAMED, r"^On (.+?): (.+)$").captures(subject) {
        Some(told) => (Some(capitalized(&told[2])), Some(told[1].to_string())),
        None => (None, None),
    }
}

pub fn from_checkpoint(subject: &str) -> Option<String> {
    let text = subject.strip_prefix("Deckel checkpoint: ").unwrap_or(subject);
    if text.is_empty() { None } else { Some(capitalized(text)) }
}

/// Only the first letter, and not in words such as "iOS" or "npm.lock".
pub fn capitalized(text: &str) -> String {
    let mut rest = text.chars();
    let Some(first) = rest.next().filter(|first| first.is_lowercase()) else { return text.to_string() };
    let word = rest.as_str().split(char::is_whitespace).next().unwrap_or_default();
    if word.contains(|sign: char| sign.is_uppercase() || ['.', '/', '_'].contains(&sign)) {
        return text.to_string();
    }
    first.to_uppercase().chain(rest).collect()
}
