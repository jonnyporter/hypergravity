//! One folder of a repository.

use super::heaps::FileHeaps;
use super::status::Status;
use crate::error::{Error, Result};
use crate::path;
use crate::runner::git;
use crate::task;
use std::collections::BTreeSet;
use std::path::Path;

#[derive(Debug, Clone, PartialEq)]
pub struct Worktree {
    /// The same as its root.
    pub id: String,
    pub name: String,
    pub root: String,
    pub git_dir: String,
    pub common_dir: String,
    pub branch: Option<String>,
    pub head: Option<String>,
    pub is_main: bool,
}

impl Worktree {
    pub fn folder(&self) -> &Path {
        Path::new(&self.root)
    }

    pub fn shown_branch(&self) -> String {
        match (&self.branch, &self.head) {
            (Some(branch), _) if !branch.is_empty() => branch.clone(),
            (_, Some(head)) if !head.is_empty() => format!("detached@{}", &head[..head.len().min(7)]),
            _ => "unborn".to_string(),
        }
    }

    /// The main folder of the repository, which is the same for all of its folders.
    pub fn project(&self) -> String {
        if self.is_main {
            path::real(&self.root)
        } else if path::name(&self.common_dir) == ".git" {
            path::real(&path::parent(&self.common_dir))
        } else {
            path::real(&self.common_dir)
        }
    }

    /// The commits that a merge under way in this folder takes in.
    pub fn merging(&self) -> Vec<String> {
        let told = std::fs::read_to_string(Path::new(&self.git_dir).join("MERGE_HEAD")).unwrap_or_default();
        told.lines().map(str::to_string).filter(|line| !line.is_empty()).collect()
    }
}

/// One folder of a repository with the files in it that are not committed.
#[derive(Debug, Clone)]
pub struct FolderReading {
    pub worktree: Worktree,
    pub open_paths: BTreeSet<String>,
    /// The commits that a merge under way takes in, and the files in which Git could not decide.
    pub merging: Vec<String>,
    pub unmerged: BTreeSet<String>,
    /// Counted, not read, and in none of the other lists.
    pub heaps: FileHeaps,
}

pub struct Places {
    pub root: String,
    pub git_dir: String,
    pub common_dir: String,
}

fn existing(folder: &str) -> Result<String> {
    let given = path::real(folder);
    if Path::new(&given).is_dir() { Ok(given) } else { Err(Error::InvalidPath(given)) }
}

/// Where a folder has its files and what Git knows about them, without reading either.
pub fn places(folder: &str) -> Result<Places> {
    places_of(existing(folder)?)
}

fn places_of(given: String) -> Result<Places> {
    let args = ["rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir", "--git-common-dir"];
    let output = git(Path::new(&given), &args).limit(20.0).stoppable().go()?;
    let lines: Vec<String> = output.text().lines().filter(|line| !line.is_empty()).map(path::real).collect();
    match <[String; 3]>::try_from(lines) {
        Ok([root, git_dir, common_dir]) if output.succeeded() => Ok(Places { root, git_dir, common_dir }),
        _ => Err(Error::NotARepository(given)),
    }
}

/// One folder by itself. Reading the whole repository runs `git status` in each of its worktrees, which takes seconds
/// when there are many.
pub fn read_folder(folder: &str) -> Result<FolderReading> {
    let given = existing(folder)?;
    // With `-z` Git says the same from everywhere in the repository, so nobody has to know the root first.
    let status = || git(Path::new(&given), &["status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all"]).limit(120.0).stoppable().go();
    let (places, output) = task::both(|| places_of(given.clone()), status);
    let (Places { root, git_dir, common_dir }, output) = (places?, output?);
    if !output.succeeded() {
        return Err(Error::CommandFailed { program: "git status".into(), code: output.code, words: output.complaint() });
    }
    let status = Status::of(Path::new(&root), &output.stdout);
    let heaps = FileHeaps::among(&status.untracked, &root);
    let mut open_paths = status.all_open();
    if !heaps.is_empty() {
        open_paths.retain(|path| !heaps.contains(path));
    }
    let worktree = Worktree {
        id: root.clone(),
        name: path::name(&root),
        is_main: git_dir == common_dir,
        root,
        git_dir,
        common_dir,
        branch: status.branch,
        head: status.head,
    };
    Ok(FolderReading { merging: worktree.merging(), worktree, open_paths, unmerged: status.unmerged, heaps })
}
