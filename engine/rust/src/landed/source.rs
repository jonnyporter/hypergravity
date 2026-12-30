//! Places that hold work, and what a look at all of them says.

use super::model::{LandedCommit, LandedFinding, LandedStatus};
use super::segment::ChangeResult;
use super::title::Agent;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SourceKind {
    Worktree,
    Branch,
    /// It was merged, and no branch or worktree of that name is left.
    MergedBranch,
    /// Commits that no branch holds any more.
    DroppedCommits,
    Stash,
    Checkpoint,
    /// The target's own commits, for work that was merged as one commit or made there directly.
    TargetCommits,
}

/// How many changes there are of each status.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Counts([usize; 6]);

impl Counts {
    pub fn of(&self, status: LandedStatus) -> usize {
        self.0[status as usize]
    }

    pub fn add(&mut self, status: LandedStatus) {
        self.0[status as usize] += 1;
    }

    pub fn total(&self) -> usize {
        self.0.iter().sum()
    }

    pub fn outstanding(&self) -> usize {
        self.of(LandedStatus::Missing) + self.of(LandedStatus::Uncommitted) + self.of(LandedStatus::NeverMerged)
    }

    /// The most urgent one.
    pub fn worst(&self) -> LandedStatus {
        const ALL: [LandedStatus; 6] = [
            LandedStatus::Missing, LandedStatus::Uncommitted, LandedStatus::NeverMerged, LandedStatus::Unclear, LandedStatus::ChangedLater, LandedStatus::Landed,
        ];
        ALL.into_iter().find(|status| self.of(*status) > 0).unwrap_or(LandedStatus::Landed)
    }
}

#[derive(Debug, Clone)]
pub struct Source {
    pub id: String,
    pub name: String,
    pub kind: SourceKind,
    pub agent: Option<Agent>,
    pub folder: Option<String>,
    pub tip: Option<String>,
    pub counts: Counts,
    /// False when the time limit, a size limit or missing history kept part of it from being compared.
    pub is_complete: bool,
}

impl Source {
    pub fn new(id: String, name: &str, kind: SourceKind, tip: Option<&str>) -> Source {
        Source {
            id,
            name: name.to_string(),
            kind,
            agent: None,
            folder: None,
            tip: tip.map(str::to_string),
            counts: Counts::default(),
            is_complete: true,
        }
    }

    pub fn finding(&self, change: &ChangeResult, number: usize) -> LandedFinding {
        LandedFinding {
            id: format!("{number}:{}:{}", self.id, change.path),
            status: change.status,
            source_id: self.id.clone(),
            path: change.path.clone(),
            kind: change.kind,
            header: change.header.clone(),
            lines: change.lines.clone(),
            omitted_lines: change.omitted_lines,
            count: change.count,
            reason: change.reason.clone(),
            last_seen_commit: change.introduced_by.as_ref().map(|commit| commit.summary()),
            later_commit: change.later.as_ref().map(|commit| commit.summary()),
            is_taken_back: change.is_taken_back,
        }
    }
}

/// What became of all work in a repository.
#[derive(Debug, Clone)]
pub struct Report {
    pub target: String,
    pub target_commit: LandedCommit,
    pub is_complete: bool,
    pub sources: Vec<Source>,
    /// Landed changes are only counted.
    pub findings: Vec<LandedFinding>,
}
