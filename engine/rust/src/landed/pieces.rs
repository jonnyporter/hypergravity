//! Everything in a repository that is on its way into the main branch, or got there lately.

use super::history::{history, History, Origin};
use super::model::{LandedCommit, LandedFinding, LandedStatus};
use super::reader::Reader;
use super::source::{Report, Source, SourceKind};
use super::survey::check;
use super::target::main_folder;
use super::title::{self, Agent};
use crate::date::Date;
use crate::error::Result;
use crate::git::radar::{overlaps, with_open_files, Overlap, Severity};
use crate::git::worktrees::{worktrees, ListedWorktree};
use crate::git::Worktree;
use crate::store::Store;
use crate::task;
use std::cmp::Reverse;
use std::collections::{HashMap, HashSet};
use std::time::{Duration, Instant};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PieceKind {
    /// Only a branch, also one that nothing but its merge still remembers.
    Branch,
    /// A folder of the repository, with its branch and its open files.
    Folder,
    Stash,
    Saved,
    /// Commits that no branch holds any more.
    Dropped,
    /// Made on the main branch itself.
    Direct,
}

impl PieceKind {
    pub fn word(self) -> &'static str {
        match self {
            PieceKind::Branch => "branch",
            PieceKind::Folder => "folder",
            PieceKind::Stash => "stash",
            PieceKind::Saved => "saved",
            PieceKind::Dropped => "dropped",
            PieceKind::Direct => "direct",
        }
    }
}

/// How far it got. The order is the order of urgency.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Stage {
    /// It was merged or committed before, and part of it is gone.
    Lost,
    Committed,
    Working,
    /// Main differs, and the history does not say whether that was meant.
    Unclear,
    Landed,
}

impl Stage {
    pub fn word(self) -> &'static str {
        match self {
            Stage::Lost => "lost",
            Stage::Committed => "committed",
            Stage::Working => "working",
            Stage::Unclear => "unclear",
            Stage::Landed => "landed",
        }
    }
}

/// Another piece changes the same lines.
#[derive(Debug, Clone, PartialEq)]
pub struct PieceClash {
    pub other: String,
    pub paths: Vec<String>,
}

/// One piece of work on its way into the main branch.
#[derive(Debug, Clone, PartialEq)]
pub struct Piece {
    /// The name that `piece` knows.
    pub id: String,
    pub kind: PieceKind,
    /// From its commits, its branch or its message. Nothing when none of them says what it is.
    pub title: Option<String>,
    pub branch: Option<String>,
    pub folder: Option<String>,
    pub agent: Option<Agent>,
    pub stage: Stage,
    pub lost_lines: usize,
    /// Files with a loss.
    pub lost_files: usize,
    pub commits: usize,
    /// Files that are not committed.
    pub open_files: usize,
    pub clash: Option<PieceClash>,
    pub landed_at: Option<Date>,
    pub tip: Option<String>,
    /// It arrived, and a later commit edited it.
    pub is_changed_later: bool,
    /// False when the check could not compare all of it.
    pub is_complete: bool,
}

pub struct Picture {
    pub target: String,
    pub target_commit: LandedCommit,
    /// Lost work first, then committed, then open files, then what is not certain, then what landed, the newest first.
    pub pieces: Vec<Piece>,
    pub last_merge: Option<LandedCommit>,
    /// False when the time was over before everything was compared.
    pub is_complete: bool,
}

/// How many different files some findings are about.
pub fn count_files<'a>(findings: impl Iterator<Item = &'a LandedFinding>) -> usize {
    findings.map(|finding| finding.path.as_str()).collect::<HashSet<_>>().len()
}

impl Piece {
    fn new(source: &Source, findings: &[&LandedFinding], origin: Option<&Origin>, target: &str, worktree: Option<&Worktree>) -> Piece {
        let is_detached = source.kind == SourceKind::Worktree && worktree.is_some_and(|worktree| worktree.branch.is_none());
        let first = origin.and_then(|origin| origin.first.as_ref()).map(|commit| commit.subject.as_str());
        let count = origin.map_or(0, |origin| origin.count);
        let (kind, title, branch) = match source.kind {
            SourceKind::Worktree | SourceKind::Branch | SourceKind::MergedBranch | SourceKind::DroppedCommits => {
                let kind = match source.kind {
                    SourceKind::Worktree => PieceKind::Folder,
                    SourceKind::DroppedCommits => PieceKind::Dropped,
                    _ => PieceKind::Branch,
                };
                // Open files on main itself are not named after its commits, and without a branch only those are left.
                let title = if is_detached || title::is_made_up(&source.name) {
                    first.and_then(title::from_subject)
                } else {
                    Some(title::of(&source.name, count, first)).filter(|_| source.name != target)
                };
                (kind, title, Some(source.name.clone()).filter(|_| !is_detached))
            }
            SourceKind::Stash => {
                let (title, branch) = first.map(title::from_stash).unwrap_or_default();
                (PieceKind::Stash, title, branch)
            }
            SourceKind::Checkpoint => (PieceKind::Saved, first.and_then(title::from_checkpoint), None),
            SourceKind::TargetCommits => (PieceKind::Direct, None, Some(target.to_string())),
        };

        let missing = || findings.iter().copied().filter(|finding| finding.is_gone());
        let has_commits = source.counts.of(LandedStatus::NeverMerged) > 0;
        let status = source.counts.worst();
        let stage = match status {
            LandedStatus::Missing => Stage::Lost,
            LandedStatus::ChangedLater if missing().next().is_some() => Stage::Lost,
            LandedStatus::Uncommitted => if has_commits { Stage::Committed } else { Stage::Working },
            LandedStatus::NeverMerged => Stage::Committed,
            LandedStatus::Unclear => Stage::Unclear,
            LandedStatus::ChangedLater | LandedStatus::Landed => Stage::Landed,
        };
        let landed_with = origin.and_then(|origin| origin.landed_by.as_ref().or(origin.last.as_ref()));
        Piece {
            id: source.id.clone(),
            kind,
            title,
            agent: source.agent.or_else(|| Agent::of_branch(branch.as_deref()?)),
            branch,
            folder: source.folder.clone(),
            stage,
            lost_lines: missing().map(|finding| finding.count).sum(),
            lost_files: count_files(missing()),
            commits: if has_commits || stage != Stage::Committed { count } else { 0 },
            open_files: count_files(findings.iter().copied().filter(|finding| finding.status == LandedStatus::Uncommitted)),
            clash: None,
            landed_at: landed_with.map(|commit| commit.date).filter(|_| stage == Stage::Landed),
            tip: source.tip.clone(),
            is_changed_later: status == LandedStatus::ChangedLater,
            is_complete: source.is_complete,
        }
    }

    fn direct(commit: &LandedCommit, target: &str) -> Piece {
        Piece {
            id: format!("commit:{}", commit.oid),
            kind: PieceKind::Direct,
            title: Some(title::from_subject(&commit.subject).unwrap_or_else(|| commit.subject.clone())),
            branch: Some(target.to_string()),
            folder: None,
            agent: None,
            stage: Stage::Landed,
            lost_lines: 0,
            lost_files: 0,
            commits: 1,
            open_files: 0,
            clash: None,
            landed_at: Some(commit.date),
            tip: Some(commit.oid.clone()),
            is_changed_later: false,
            is_complete: true,
        }
    }
}

impl Picture {
    fn new(report: Report, history: &History, folders: &[ListedWorktree], conflicts: &[Overlap]) -> Picture {
        let mut findings: HashMap<&str, Vec<&LandedFinding>> = HashMap::new();
        for finding in &report.findings {
            findings.entry(&finding.source_id).or_default().push(finding);
        }
        let shown = report.sources.iter().filter(|source| source.counts.total() > 0);
        let mut pieces: Vec<Piece> = shown.map(|source| {
            let worktree = folders.iter().map(|folder| &folder.worktree).find(|worktree| Some(&worktree.root) == source.folder.as_ref());
            let own = findings.get(source.id.as_str()).map(Vec::as_slice).unwrap_or_default();
            Piece::new(source, own, history.origins.get(&source.id), &report.target, worktree)
        }).collect();
        mark_clashes(&mut pieces, conflicts);
        pieces.extend(history.direct.iter().map(|commit| Piece::direct(commit, &report.target)));
        let mut picture = Picture {
            target: report.target,
            target_commit: report.target_commit,
            pieces,
            last_merge: history.last_merge.clone(),
            is_complete: report.is_complete,
        };
        picture.sort();
        picture
    }

    pub fn sort(&mut self) {
        let landed_at = |piece: &Piece| piece.landed_at.filter(|_| piece.stage == Stage::Landed).map_or(i64::MIN, |date| date.0 as i64);
        self.pieces.sort_by_key(|piece| (piece.stage, Reverse(landed_at(piece))));
    }
}

/// Two pieces that change the same lines point at each other.
fn mark_clashes(pieces: &mut [Piece], conflicts: &[Overlap]) {
    let mut piece_in: HashMap<String, String> = HashMap::new();
    for piece in pieces.iter() {
        if let Some(folder) = &piece.folder {
            piece_in.entry(folder.clone()).or_insert_with(|| piece.id.clone());
        }
    }
    for conflict in conflicts.iter().filter(|conflict| conflict.severity == Severity::Conflict) {
        let (Some(first), Some(second)) = (piece_in.get(&conflict.first), piece_in.get(&conflict.second)) else { continue };
        for piece in pieces.iter_mut().filter(|piece| piece.stage <= Stage::Working && piece.clash.is_none()) {
            let other = match &piece.id {
                id if id == first => second,
                id if id == second => first,
                _ => continue,
            };
            piece.clash = Some(PieceClash { other: other.clone(), paths: conflict.paths.clone() });
        }
    }
}

/// The whole picture of the repository that a folder belongs to. In a large one this takes many seconds.
pub fn picture(folder: &str, wanted: Option<&str>, seconds: f64, store: &Store) -> Result<Picture> {
    let folders = worktrees(folder)?;
    let known: Vec<Worktree> = folders.iter().map(|folder| folder.worktree.clone()).collect();
    let conflicts = || if known.len() > 1 { overlaps(&with_open_files(known), None) } else { Vec::new() };
    let (conflicts, report) = task::both(conflicts, || check(folders.clone(), wanted, seconds, store));
    let report = report?;
    let place = main_folder(&folders).map(|folder| folder.worktree.folder()).unwrap_or(folder.as_ref());
    let history = history(&Reader::new(place, Instant::now() + Duration::from_secs(30)), &report)?;
    task::check()?;
    Ok(Picture::new(report, &history, &folders, &conflicts))
}
