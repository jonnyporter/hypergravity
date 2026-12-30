//! What there is to say about work, and whether it arrived in the branch where it should end up.

use crate::date::Date;
use crate::git::diff::DiffFile;
use crate::git::FileHeaps;
use std::collections::BTreeSet;

/// Where one finished change stands compared with the target branch. The order is the order of urgency.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum LandedStatus {
    /// The work was merged, or was once part of a branch, and the target does not have it.
    Missing,
    /// Only in working files or in a stash.
    Uncommitted,
    /// On a branch that was not merged.
    NeverMerged,
    /// The target differs and the history does not say whether that was meant.
    Unclear,
    /// It reached the target, and a later commit edited or removed it.
    ChangedLater,
    /// The target has it, also when it was squashed, rebased, moved or reformatted.
    Landed,
}

impl LandedStatus {
    /// True when this alone means that not all work is in the target.
    pub fn is_outstanding(self) -> bool {
        self <= LandedStatus::NeverMerged
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct LandedCommit {
    pub oid: String,
    pub subject: String,
    pub author: String,
    pub date: Date,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum ChangeKind {
    Text,
    NewFile,
    DeletedLines,
    DeletedFile,
    Rename,
    Mode,
    Binary,
    Submodule,
}

impl ChangeKind {
    pub fn word(self) -> &'static str {
        match self {
            ChangeKind::Text => "text",
            ChangeKind::NewFile => "newFile",
            ChangeKind::DeletedLines => "deletedLines",
            ChangeKind::DeletedFile => "deletedFile",
            ChangeKind::Rename => "rename",
            ChangeKind::Mode => "mode",
            ChangeKind::Binary => "binary",
            ChangeKind::Submodule => "submodule",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum LandedLineKind {
    Context,
    Added,
    Removed,
}

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct LandedLine {
    pub kind: LandedLineKind,
    pub text: String,
    /// True for the lines that the result is about.
    pub is_missing: bool,
}

/// One change that is not simply "landed".
#[derive(Debug, Clone, PartialEq)]
pub struct LandedFinding {
    pub id: String,
    pub status: LandedStatus,
    pub source_id: String,
    pub path: String,
    pub kind: ChangeKind,
    pub header: String,
    pub lines: Vec<LandedLine>,
    pub omitted_lines: usize,
    /// How many lines this is about, with those that are left out above. 0 for a change to a file as a whole.
    pub count: usize,
    /// Why, in one or two plain sentences.
    pub reason: String,
    pub last_seen_commit: Option<LandedCommit>,
    /// The commit on the way to the target that changed, replaced or left out this work.
    pub later_commit: Option<LandedCommit>,
    /// It had arrived, and the later commit is a revert.
    pub is_taken_back: bool,
}

impl LandedFinding {
    /// The target does not have it any more, or never had it.
    pub fn is_gone(&self) -> bool {
        self.status == LandedStatus::Missing || self.is_taken_back
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum FileKind {
    Added,
    Changed,
    Deleted,
    Renamed,
}

impl FileKind {
    pub fn word(self) -> &'static str {
        match self {
            FileKind::Added => "added",
            FileKind::Changed => "changed",
            FileKind::Deleted => "deleted",
            FileKind::Renamed => "renamed",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct ChangedFile {
    pub path: String,
    pub old_path: Option<String>,
    pub kind: FileKind,
    /// Nothing for files that are not text.
    pub added: Option<usize>,
    pub removed: Option<usize>,
    pub is_committed: bool,
}

/// One folder: what was changed in it, and how that stands against the branch where it should end up.
#[derive(Debug, Clone, Default)]
pub struct FolderFacts {
    pub root: String,
    pub branch: Option<String>,
    /// The commit the folder is on. Nothing before the first one.
    pub tip: Option<String>,
    /// A mark for the exact content of the folder, also of what is not committed, whoever changed it.
    pub tree: String,
    pub target: Option<String>,
    pub target_tip: Option<String>,
    /// Where the work starts. Everything after it counts.
    pub base: Option<String>,
    /// Commits since the work started, without merges.
    pub commits: usize,
    /// Commits the target does not have, and commits of the target that are not here.
    pub ahead: usize,
    pub behind: usize,
    /// Name of a server, and the commits that none of its branches has.
    pub remote: Option<String>,
    pub unpushed: usize,
    pub files: Vec<ChangedFile>,
    /// New files that a build or an installation left there in the thousands. They are in no other number.
    pub heaps: FileHeaps,
    /// Files that Git could not join with the target, also those of a merge that is under way. Nothing when it could not be
    /// tried.
    pub clash: Option<Vec<String>>,
    /// Files that the target changed as well since the work left it. Git can join them, unless they are in `clash`.
    pub also_changed: Vec<String>,
    pub arrival: Arrival,
    /// The commits of the work, the newest first. What the folder had taken in in between is the work of others and in none
    /// of them.
    pub stretches: Vec<Stretch>,
    /// The newest stretch ends in a merge that is not finished, so the repository has no commit for it yet.
    pub is_merging: bool,
    /// The newest commit of the work. The folder can be further on, with the work of others.
    pub end: Option<String>,
}

impl FolderFacts {
    pub fn open_files(&self) -> usize {
        self.files.iter().filter(|file| !file.is_committed).count()
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct HistoryCommit {
    pub oid: String,
    pub parents: Vec<String>,
    pub author_email: String,
    pub author_time: String,
    pub author: String,
    pub date: Date,
    pub subject: String,
    pub body: String,
    pub files: Vec<DiffFile>,
}

impl HistoryCommit {
    pub fn is_merge(&self) -> bool {
        self.parents.len() > 1
    }

    pub fn summary(&self) -> LandedCommit {
        LandedCommit { oid: self.oid.clone(), subject: self.subject.clone(), author: self.author.clone(), date: self.date }
    }
}

/// One of the times that work went into the target, or what has not gone there yet.
#[derive(Debug, Clone)]
pub struct Stretch {
    /// Nothing when the work started from nothing.
    pub base: Option<String>,
    pub tip: String,
    pub merge: Option<HistoryCommit>,
    pub is_contained: bool,
    /// Whether what was made here after this belongs to the same work, so that it could change its own lines again.
    pub goes_on: bool,
    /// The commit of the target that already had this when the folder took it in, without a merge that names it.
    pub held_by: Option<String>,
    /// Whether a newer stretch has the same commits. They are counted there.
    pub is_within: bool,
    /// Whether the folder was put somewhere else after this, so that its history does not have it any more.
    pub is_left_behind: bool,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum ArrivalState {
    /// There is no work.
    #[default]
    Nothing,
    /// It is not there yet, or not all of it.
    Open,
    /// Every line is there, or was changed there later.
    Arrived,
    /// It was brought in, and lines are missing.
    Lost,
    /// The history does not say, or there was no time to find out.
    Unclear,
}

impl ArrivalState {
    pub fn word(self) -> &'static str {
        match self {
            ArrivalState::Nothing => "nothing",
            ArrivalState::Open => "open",
            ArrivalState::Arrived => "arrived",
            ArrivalState::Lost => "lost",
            ArrivalState::Unclear => "unclear",
        }
    }
}

/// Whether a piece of work is in the target.
#[derive(Debug, Clone)]
pub struct Arrival {
    pub state: ArrivalState,
    /// Lines that the work added.
    pub lines: usize,
    /// Lines that were brought in and are not there now.
    pub missing: usize,
    /// Lines that arrived and were changed there by something later.
    pub changed: usize,
    /// The merge, or the last commit of the work when it went in without one.
    pub arrived_with: Option<LandedCommit>,
    /// The commit that dropped the most of the missing lines.
    pub lost_in: Option<LandedCommit>,
    /// What is not simply there, the losses first.
    pub findings: Vec<LandedFinding>,
    pub is_complete: bool,
}

impl Default for Arrival {
    /// Nothing was made, so nothing had to arrive.
    fn default() -> Arrival {
        Arrival { state: ArrivalState::Nothing, lines: 0, missing: 0, changed: 0, arrived_with: None, lost_in: None, findings: vec![], is_complete: true }
    }
}

/// A stretch of work by its commits, whether or not a branch still holds them.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct WorkRange {
    /// Nothing means the commit the folder is on, together with its open files.
    pub tip: Option<String>,
    /// Where it started, or empty for a repository that had no commit yet. Needed for work that went into the target
    /// without a merge, because nothing else remembers that.
    pub start: Option<String>,
    /// Only these files count, when several people or agents share a folder. Nothing means all.
    pub paths: Option<BTreeSet<String>>,
}

impl WorkRange {
    /// For a command line, which has to end somewhere.
    pub fn path_list(&self) -> Vec<&str> {
        self.paths.iter().flatten().take(2000).map(String::as_str).collect()
    }

    pub fn includes(&self, file: &ChangedFile) -> bool {
        self.paths.as_ref().is_none_or(|paths| paths.contains(&file.path) || file.old_path.as_ref().is_some_and(|path| paths.contains(path)))
    }
}
