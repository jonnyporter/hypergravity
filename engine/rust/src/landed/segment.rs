//! A stretch of work, what it changed, and what is said about each change.

use super::canonical::{self, is_significant};
use super::model::{ChangeKind, HistoryCommit, LandedLine, LandedStatus};
use crate::git::diff::{DiffHunk, LineKind};
use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::sync::Arc;

pub type Commit = Arc<HistoryCommit>;

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum DropEvidence {
    /// A rebase left it out.
    Rebase,
    /// No branch holds it. When most of it landed, the rest is probably an earlier version.
    Gone,
    /// Somebody reset the branch, which is often meant.
    Reset,
}

#[derive(Debug, Clone, Default)]
pub enum Relation {
    /// A branch that the target does not contain as such. It may still have been squashed or picked.
    #[default]
    Branch,
    /// A merge commit on the target's own line that names this work as a parent.
    Merged(Commit),
    Uncommitted,
    Stash,
    /// Commits that no branch holds any more.
    Dropped { event: String, evidence: DropEvidence },
    /// What the same worktree or branch holds now, nothing when both are gone.
    Checkpoint { current: Option<String> },
}

/// A stretch of work: everything that changed between two states of the files.
#[derive(Debug, Clone, Default)]
pub struct Segment {
    /// Nothing when the work started from nothing.
    pub base: Option<String>,
    pub tip: String,
    pub relation: Relation,
    /// Newest commit that both the work and the target know. Nothing when they share no history.
    pub fork: Option<String>,
    /// Range of commits that made this work, for naming the one a change came from.
    pub commits: Option<String>,
    /// Results can only be "not certain", because history that would settle them is not here.
    pub is_guess: bool,
    /// Files to look at. Nothing means all.
    pub paths: Option<BTreeSet<String>>,
    /// Only these lines matter, by file. Nothing means all.
    pub only_lines: Option<BTreeMap<String, HashSet<Vec<u8>>>>,
    /// Where the work went on to after this. What it changed itself until then is no longer part of it.
    pub last: Option<String>,
    /// The commits that it made after this.
    pub later: HashSet<String>,
    /// The target has the tip among its ancestors although no merge names it.
    pub is_contained: bool,
    /// A commit of the target that had this work without a merge that names it, because it was merged as one commit or
    /// picked. What that commit did not have is no part of this.
    pub held_by: Option<String>,
    /// The commit where the way to the target begins, unless it is the tip.
    pub entry: Option<String>,
}

impl Segment {
    /// True when every line can be followed from one commit to the next, up to the target.
    pub fn can_be_followed(&self) -> bool {
        self.merge().is_some() || self.is_contained || self.held_by.is_some()
    }

    pub fn start(&self) -> &str {
        self.held_by.as_ref().or(self.entry.as_ref()).unwrap_or(&self.tip)
    }

    /// The merge that names this work.
    pub fn merge(&self) -> Option<&Commit> {
        match &self.relation {
            Relation::Merged(merge) => Some(merge),
            _ => None,
        }
    }
}

#[derive(Debug, Clone)]
pub struct TreeEntry {
    pub mode: String,
    pub oid: String,
    pub size: usize,
}

/// The result for one change, before it is put into a report.
#[derive(Debug, Clone)]
pub struct ChangeResult {
    pub path: String,
    pub kind: ChangeKind,
    pub status: LandedStatus,
    pub reason: String,
    pub later: Option<Commit>,
    pub header: String,
    pub lines: Vec<LandedLine>,
    pub omitted_lines: usize,
    /// How many lines this is about, with those that are left out above.
    pub count: usize,
    /// Lines next to these that arrived and were changed later.
    pub changed: usize,
    /// Identifies the missing text, so the same loss is reported once.
    pub keys: BTreeSet<String>,
    pub introduced_by: Option<Commit>,
    /// True when the later commit was made from an old copy beyond reasonable doubt.
    pub is_old_copy: bool,
    /// True when the later commit says in its message that it takes something back.
    pub is_announced: bool,
    /// True when that commit is a revert, so the lines are gone although they had arrived.
    pub is_taken_back: bool,
    /// True when whoever made the later commit had these lines in front of them.
    pub is_known: bool,
    /// True when none of the commits of the target ever had it.
    pub never_arrived: bool,
    /// True when the target got something from the same commit, or from a later one of the work.
    pub was_included: bool,
}

impl ChangeResult {
    pub fn new(path: &str, kind: ChangeKind, status: LandedStatus) -> ChangeResult {
        ChangeResult {
            path: path.to_string(),
            kind,
            status,
            reason: String::new(),
            later: None,
            header: String::new(),
            lines: Vec::new(),
            omitted_lines: 0,
            count: 0,
            changed: 0,
            keys: BTreeSet::new(),
            introduced_by: None,
            is_old_copy: false,
            is_announced: false,
            is_taken_back: false,
            is_known: false,
            never_arrived: false,
            was_included: false,
        }
    }
}

/// A line of the work, with its number in the file that it is from.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct WorkLine {
    pub number: usize,
    pub text: String,
    pub key: Vec<u8>,
    pub is_significant: bool,
}

impl WorkLine {
    fn new(number: Option<usize>, text: &str) -> WorkLine {
        let key = canonical::line(text.as_bytes());
        WorkLine { number: number.unwrap_or(0), text: text.to_string(), is_significant: is_significant(&key), key }
    }
}

/// Added and removed lines that stand together.
#[derive(Debug, Clone, Default)]
pub struct ChangeGroup {
    /// The line of the new file where the group begins.
    pub position: usize,
    pub removed: Vec<WorkLine>,
    pub added: Vec<WorkLine>,
}

impl ChangeGroup {
    fn at(position: usize) -> ChangeGroup {
        ChangeGroup { position, ..ChangeGroup::default() }
    }

    fn is_empty(&self) -> bool {
        self.removed.is_empty() && self.added.is_empty()
    }

    /// Only blank lines and lone brackets.
    pub fn is_silent(&self) -> bool {
        !self.removed.iter().chain(&self.added).any(|line| line.is_significant)
    }

    /// The same words as before, with other line breaks, spacing or brackets.
    pub fn is_layout(&self) -> bool {
        let words = |lines: &[WorkLine]| lines.iter().flat_map(|line| line.key.iter().copied()).filter(|byte| !b"()[]{}".contains(byte)).collect::<Vec<u8>>();
        !self.removed.is_empty() && !self.added.is_empty() && words(&self.removed) == words(&self.added)
    }

    pub fn split(hunk: &DiffHunk) -> Vec<ChangeGroup> {
        let mut groups = Vec::new();
        // Where the new file has no lines, Git names the one before.
        let mut next = if hunk.new_count == 0 { hunk.new_start + 1 } else { hunk.new_start };
        let mut current = ChangeGroup::at(next);
        for line in &hunk.lines {
            match line.kind {
                LineKind::Addition => {
                    current.added.push(WorkLine::new(line.new_number, &line.text));
                    next += 1;
                }
                LineKind::Deletion => current.removed.push(WorkLine::new(line.old_number, &line.text)),
                LineKind::NoNewline => {}
                LineKind::Context => {
                    next += 1;
                    let done = std::mem::replace(&mut current, ChangeGroup::at(next));
                    groups.extend(Some(done).filter(|group| !group.is_empty()));
                }
            }
        }
        groups.extend(Some(current).filter(|group| !group.is_empty()));
        groups
    }
}

#[derive(Debug, Clone)]
struct Region {
    position: usize,
    lines: BTreeSet<usize>,
    target_text: Vec<String>,
}

/// How the tip of the work lines up with the target's version of the same file.
#[derive(Debug, Clone, Default)]
pub struct Alignment {
    /// Lines of the tip that the target does not have in that place.
    lost: HashSet<usize>,
    regions: Vec<Region>,
    added: HashSet<Vec<u8>>,
    /// The target has no such file, so nothing lines up.
    pub is_whole: bool,
}

impl Alignment {
    pub fn new(hunks: &[DiffHunk]) -> Alignment {
        let mut result = Alignment::default();
        for hunk in hunks {
            let lines: BTreeSet<usize> = hunk.lines.iter().filter(|line| line.kind == LineKind::Deletion).filter_map(|line| line.old_number).collect();
            result.lost.extend(&lines);
            let position = if hunk.old_count == 0 { hunk.old_start + 1 } else { hunk.old_start };
            let target_text: Vec<String> = hunk.lines.iter().filter(|line| line.kind == LineKind::Addition).map(|line| line.text.clone()).collect();
            result.added.extend(target_text.iter().map(|text| canonical::line(text.as_bytes())));
            result.regions.push(Region { position, lines, target_text });
        }
        result
    }

    pub fn no_file() -> Alignment {
        Alignment { is_whole: true, ..Alignment::default() }
    }

    pub fn is_lost(&self, number: usize) -> bool {
        self.is_whole || self.lost.contains(&number)
    }

    /// True when the target has, to the letter, what stood here before this change.
    pub fn is_untouched_by(&self, group: &ChangeGroup) -> bool {
        self.regions.iter().any(|region| {
            region.position == group.position
                && region.lines.iter().copied().eq(group.added.iter().map(|line| line.number))
                && region.target_text.iter().eq(group.removed.iter().map(|line| &line.text))
        })
    }

    /// What the target has between two lines of the tip, and next to them.
    pub fn new_text(&self, first: usize, end: usize) -> impl Iterator<Item = &String> {
        self.regions.iter().filter(move |region| region.position <= end && region.position + region.lines.len() >= first).flat_map(|region| &region.target_text)
    }

    /// True when the target has a new line with these words somewhere in the file.
    pub fn adds(&self, key: &[u8]) -> bool {
        self.added.contains(key)
    }

    /// What the target has where these lines should be.
    pub fn target_text_at(&self, lines: &[WorkLine]) -> Vec<String> {
        let regions = self.regions.iter().filter(|region| lines.iter().any(|line| region.lines.contains(&line.number)));
        regions.flat_map(|region| region.target_text.iter().cloned()).collect()
    }
}
