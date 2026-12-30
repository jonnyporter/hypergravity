//! The branch where work should end up.

use super::reader::{Found, Reader};
use super::segment::Commit;
use crate::error::Error;
use crate::git::worktrees::ListedWorktree;
use std::sync::Arc;

#[derive(Debug, Clone)]
pub struct Target {
    pub name: String,
    /// Nothing for a commit that was named as such.
    pub reference: Option<String>,
    pub commit: Commit,
}

/// The folder where Git is asked about the whole repository, and its name.
pub fn main_folder(folders: &[ListedWorktree]) -> Option<&ListedWorktree> {
    folders.iter().find(|folder| folder.worktree.is_main).or(folders.first())
}

fn likely(git: &Reader) -> Found<Option<Target>> {
    let mut names: Vec<String> = ["main", "master", "trunk", "develop"].map(str::to_string).into();
    if let Some(remote) = git.line(&["symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"])? {
        names.insert(0, remote.split_once('/').map(|(_, name)| name.to_string()).unwrap_or_default());
    }
    for name in names {
        let reference = format!("refs/heads/{name}");
        if let Some(commit) = git.commit(&reference)? {
            return Ok(Some(Target { name, reference: Some(reference), commit: Arc::new(commit) }));
        }
    }
    Ok(None)
}

/// The wanted branch or commit, or the likely one.
pub fn resolve(git: &Reader, folders: &[ListedWorktree], wanted: Option<&str>) -> Found<Target> {
    if wanted.is_none() {
        if let Some(target) = likely(git)? {
            return Ok(target);
        }
    }
    let own = || folders.iter().find(|folder| folder.worktree.is_main).and_then(|folder| folder.worktree.branch.clone());
    let name = wanted.map(str::to_string).or_else(own);
    let name = name.ok_or_else(|| Error::InvalidPath("No main branch found. Name the branch to compare with.".into()))?;
    if name.is_empty() || name.starts_with('-') {
        return Err(Error::InvalidPath(format!("{name} is not a branch or commit")).into());
    }
    // Almost always it is a branch, and then one question is enough. Two dots would be a range and not a name.
    if !name.contains("..") {
        let reference = format!("refs/heads/{name}");
        if let Some(commit) = git.commit(&format!("{reference}^{{commit}}"))? {
            return Ok(Target { name, reference: Some(reference), commit: Arc::new(commit) });
        }
    }
    for reference in [Some(format!("refs/remotes/{name}")), None] {
        let Some(oid) = git.object(&format!("{}^{{commit}}", reference.as_ref().unwrap_or(&name)))? else { continue };
        if let Some(commit) = git.commit(&oid)? {
            return Ok(Target { name, reference, commit: Arc::new(commit) });
        }
    }
    let project = main_folder(folders).map(|folder| folder.worktree.name.as_str()).unwrap_or_default();
    Err(Error::InvalidPath(format!("{name} is not a branch or commit in {project}")).into())
}
