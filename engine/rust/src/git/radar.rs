//! Finds folders of one repository that change the same. Git itself says whether it could join them, in a scratch folder:
//! nothing in the repository changes.

use super::clash::conflict_paths;
use super::heaps::{folders_of, FileHeaps};
use super::status::Status;
use super::{names, Worktree};
use crate::checkpoints::snapshot::{current_tree, make_objects};
use crate::error::Result;
use crate::path::TemporaryFolder;
use crate::runner::git;
use crate::task;
use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;

const AUTHOR: [(&str, &str); 4] = [
    ("GIT_AUTHOR_NAME", "Deckel Radar"),
    ("GIT_AUTHOR_EMAIL", "deckel@oovra.local"),
    ("GIT_COMMITTER_NAME", "Deckel Radar"),
    ("GIT_COMMITTER_EMAIL", "deckel@oovra.local"),
];

/// A throwaway store for objects on top of the repository's own.
pub struct RadarScratch {
    _folder: TemporaryFolder,
    objects: PathBuf,
}

impl RadarScratch {
    pub fn new(common_dir: &str) -> Result<RadarScratch> {
        let folder = TemporaryFolder::new("deckel-radar")?;
        Ok(RadarScratch { objects: make_objects(folder.path(), common_dir)?, _folder: folder })
    }

    pub fn vars(&self) -> Vec<(String, String)> {
        vec![("GIT_OBJECT_DIRECTORY".into(), self.objects.to_string_lossy().into_owned())]
    }

    /// A commit of the folder as it is. In the middle of a merge the files belong to nobody yet, and the folder counts as it
    /// was before it.
    pub fn commit(&self, worktree: &Worktree) -> Option<String> {
        if let (Some(head), false) = (&worktree.head, worktree.merging().is_empty()) {
            return Some(head.clone());
        }
        let tree = current_tree(worktree, Some(&self.objects), true).ok()?;
        let mut args = vec!["commit-tree", &tree];
        if let Some(head) = &worktree.head {
            args.extend(["-p", head]);
        }
        args.extend(["-m", "ephemeral radar snapshot"]);
        let author: Vec<(String, String)> = AUTHOR.iter().map(|(name, value)| (name.to_string(), value.to_string())).collect();
        let output = git(worktree.folder(), &args).with(&self.vars()).with(&author).limit(10.0).stoppable().go().ok()?;
        output.succeeded().then(|| output.line())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Severity {
    /// Git joins them by itself.
    Overlap,
    /// Git could not try it.
    Review,
    Conflict,
}

/// Two folders that changed the same files.
#[derive(Debug)]
pub struct Overlap {
    pub first: String,
    pub second: String,
    pub severity: Severity,
    pub paths: Vec<String>,
    /// Files that both changed as well, and that Git can join.
    pub joinable: Vec<String>,
}

enum Merge {
    Clean,
    Conflicts(Vec<String>),
    Unknown,
}

/// The worktrees of one repository, each with its open files. With `changed`, only pairs in which one of these is. The
/// others cannot be different from the last time.
pub fn overlaps(folders: &[(Worktree, BTreeSet<String>)], changed: Option<&BTreeSet<String>>) -> Vec<Overlap> {
    let is_asked = |index: usize| changed.is_none_or(|changed| changed.contains(&folders[index].0.id));
    let pairs = (0..folders.len()).flat_map(|first| (first + 1..folders.len()).map(move |second| (first, second)));
    let pairs: Vec<(usize, usize)> = pairs.filter(|(first, second)| is_asked(*first) || is_asked(*second)).collect();
    // Where only one side has changed anything there is nothing to compare.
    let shared = task::side_by_side(&pairs, 4, |(first, second)| {
        let (first, second) = (&folders[*first], &folders[*second]);
        let base = merge_base(&first.0, &second.0);
        let paths = |(worktree, open): &(Worktree, BTreeSet<String>)| committed_paths(worktree, base.as_deref()).union(open).cloned().collect::<BTreeSet<_>>();
        let (ours, theirs) = task::both(|| paths(first), || paths(second));
        (!ours.is_empty() && !theirs.is_empty()).then(|| overlapping(&ours, &theirs))
    });
    let pairs: Vec<((usize, usize), Vec<String>)> = pairs.into_iter().zip(shared).filter_map(|(pair, shared)| Some((pair, shared?))).collect();

    // Only Git knows for sure: a renamed folder can conflict without any path in common. One snapshot of each folder is
    // enough for all of its pairs.
    let scratch = folders.first().filter(|_| !pairs.is_empty()).and_then(|(worktree, _)| RadarScratch::new(&worktree.common_dir).ok());
    let compared: BTreeSet<usize> = pairs.iter().flat_map(|((first, second), _)| [*first, *second]).collect();
    let compared: Vec<usize> = compared.into_iter().collect();
    let commits = task::side_by_side(&compared, 4, |index| scratch.as_ref()?.commit(&folders[*index].0));
    let commits: BTreeMap<usize, Option<String>> = compared.into_iter().zip(commits).collect();
    let merges = task::side_by_side(&pairs, 4, |((first, second), _)| match (&commits[first], &commits[second], &scratch) {
        (Some(ours), Some(theirs), Some(scratch)) => try_merge(ours, theirs, &folders[*first].0, scratch),
        _ => Merge::Unknown,
    });

    let found = pairs.into_iter().zip(merges).filter_map(|(((first, second), shared), merge)| {
        let (severity, paths, joinable) = match merge {
            Merge::Conflicts(paths) if !paths.is_empty() => {
                let joinable = shared.into_iter().filter(|path| !paths.contains(path)).collect();
                (Severity::Conflict, paths, joinable)
            }
            Merge::Conflicts(_) => (Severity::Conflict, shared, vec![]),
            Merge::Clean if !shared.is_empty() => (Severity::Overlap, shared, vec![]),
            Merge::Unknown if !shared.is_empty() => (Severity::Review, shared, vec![]),
            _ => return None,
        };
        Some(Overlap { first: folders[first].0.id.clone(), second: folders[second].0.id.clone(), severity, paths, joinable })
    });
    found.collect()
}

/// Paths changed on both sides, including a file on one side that is a folder on the other.
fn overlapping(first: &BTreeSet<String>, second: &BTreeSet<String>) -> Vec<String> {
    let mut shared: BTreeSet<&String> = first.intersection(second).collect();
    for (paths, others) in [(first, second), (second, first)] {
        shared.extend(paths.iter().filter(|path| folders_of(path).any(|folder| others.contains(folder))));
    }
    shared.into_iter().cloned().collect()
}

fn merge_base(first: &Worktree, second: &Worktree) -> Option<String> {
    let output = git(first.folder(), &["merge-base", first.head.as_ref()?, second.head.as_ref()?]).limit(8.0).stoppable().go().ok()?;
    (output.succeeded() && !output.line().is_empty()).then(|| output.line())
}

fn committed_paths(worktree: &Worktree, base: Option<&str>) -> BTreeSet<String> {
    let (Some(base), Some(head)) = (base, &worktree.head) else { return BTreeSet::new() };
    if base == head {
        return BTreeSet::new();
    }
    match git(worktree.folder(), &["diff-tree", "-r", "--name-only", "--no-renames", "-z", base, head]).stoppable().go() {
        Ok(output) if output.succeeded() => names(&output.stdout).collect(),
        _ => BTreeSet::new(),
    }
}

/// The same folders with their open files, for whoever has not read them yet.
pub fn with_open_files(worktrees: Vec<Worktree>) -> Vec<(Worktree, BTreeSet<String>)> {
    let open = task::side_by_side(&worktrees, 4, open_paths);
    worktrees.into_iter().zip(open).collect()
}

/// The files that are not committed. In the middle of a merge they belong to nobody yet.
fn open_paths(worktree: &Worktree) -> BTreeSet<String> {
    if !worktree.merging().is_empty() {
        return BTreeSet::new();
    }
    match git(worktree.folder(), &["status", "--porcelain=v2", "-z", "--untracked-files=all"]).stoppable().go() {
        Ok(output) if output.succeeded() => {
            let status = Status::of(worktree.folder(), &output.stdout);
            let heaps = FileHeaps::among(&status.untracked, &worktree.root);
            let mut open = status.all_open();
            open.retain(|path| !heaps.contains(path));
            open
        }
        _ => BTreeSet::new(),
    }
}

/// The commits have the real ones as parents, so Git finds the right start itself.
fn try_merge(first: &str, second: &str, worktree: &Worktree, scratch: &RadarScratch) -> Merge {
    let args = ["merge-tree", "--write-tree", "--name-only", "-z", "--allow-unrelated-histories", first, second];
    match git(worktree.folder(), &args).with(&scratch.vars()).stoppable().go() {
        Ok(output) if output.succeeded() => Merge::Clean,
        Ok(output) if output.code == 1 && !output.is_timed_out => Merge::Conflicts(conflict_paths(&output.stdout)),
        _ => Merge::Unknown,
    }
}
