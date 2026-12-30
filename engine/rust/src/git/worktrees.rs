//! All folders of one repository.

use super::folder::{places, Places, Worktree};
use super::status::Status;
use crate::error::{Error, Result};
use crate::path;
use crate::runner::git;
use crate::task;
use std::path::Path;

#[derive(Debug, Clone)]
pub struct ListedWorktree {
    pub worktree: Worktree,
    /// It has files that are not committed.
    pub is_dirty: bool,
}

#[derive(Debug, Default, PartialEq)]
struct Entry {
    path: String,
    head: Option<String>,
    branch: Option<String>,
    is_bare: bool,
}

/// The folders of the repository that a folder belongs to, the main one first.
pub fn worktrees(folder: &str) -> Result<Vec<ListedWorktree>> {
    let asked = places(folder)?;
    let output = git(Path::new(&asked.root), &["worktree", "list", "--porcelain", "-z"]).limit(10.0).go()?;
    let mut entries = if output.succeeded() { entries(&output.stdout) } else { vec![] };
    // For a submodule, or a repository whose Git folder lies elsewhere, Git lists that Git folder as the main worktree
    // instead of the folder with the files.
    if let Some(main) = entries.first_mut().filter(|main| !main.is_bare && !Path::new(&main.path).join(".git").exists()) {
        if asked.git_dir == asked.common_dir {
            main.path = asked.root.clone();
        } else if let Some(configured) = configured_worktree(&asked.common_dir) {
            main.path = configured;
        } else {
            main.is_bare = true;
        }
    }
    let there: Vec<(usize, Entry)> = entries.into_iter().enumerate().filter(|(_, entry)| !entry.is_bare && Path::new(&entry.path).exists()).collect();
    let found = task::side_by_side(&there, 4, |(index, entry)| read(entry, *index == 0, &asked));
    task::check()?;
    // A near match is not good enough: whoever asks would then hear about the folder of somebody else.
    if !found.iter().any(|folder| path::same(&folder.worktree.root, &asked.root)) {
        return Err(Error::NotARepository(asked.root));
    }
    Ok(found)
}

fn read(entry: &Entry, is_main: bool, asked: &Places) -> ListedWorktree {
    let root = path::real(&entry.path);
    let status = git(Path::new(&root), &["status", "--porcelain=v2", "-z", "--untracked-files=all"]).limit(10.0).go();
    let open = status.ok().filter(|output| output.succeeded()).map(|output| Status::of(Path::new(&root), &output.stdout).all_open()).unwrap_or_default();
    let git_dir = if root == asked.root { asked.git_dir.clone() } else { places(&root).map_or_else(|_| asked.common_dir.clone(), |places| places.git_dir) };
    ListedWorktree {
        is_dirty: !open.is_empty(),
        worktree: Worktree {
            id: root.clone(),
            name: path::name(&root),
            root,
            git_dir,
            common_dir: asked.common_dir.clone(),
            branch: entry.branch.clone(),
            head: entry.head.clone(),
            is_main,
        },
    }
}

/// The folder a submodule's Git directory points back to.
fn configured_worktree(git_dir: &str) -> Option<String> {
    let folder = Path::new(git_dir);
    let output = git(folder, &["config", "--file", &folder.join("config").to_string_lossy(), "core.worktree"]).limit(8.0).go().ok()?;
    Some(folder.join(output.line()).to_string_lossy().into_owned()).filter(|_| output.succeeded() && !output.line().is_empty())
}

/// Each folder is a few lines, and an empty one ends it.
fn entries(output: &[u8]) -> Vec<Entry> {
    let text = String::from_utf8_lossy(output);
    let mut entries: Vec<Entry> = Vec::new();
    for line in text.split('\0') {
        let (name, value) = line.split_once(' ').unwrap_or((line, ""));
        if name == "worktree" {
            entries.push(Entry { path: value.to_string(), ..Entry::default() });
            continue;
        }
        let Some(entry) = entries.last_mut() else { continue };
        match name {
            "HEAD" => entry.head = Some(value.to_string()).filter(|oid| oid.bytes().any(|sign| sign != b'0')),
            "branch" => entry.branch = Some(value.strip_prefix("refs/heads/").unwrap_or(value).to_string()),
            "bare" => entry.is_bare = true,
            _ => {}
        }
    }
    entries
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_list_of_git_is_read() {
        let zeros = "0".repeat(40);
        let told = format!("worktree /a b\0HEAD 12ab\0branch refs/heads/x/y\0\0worktree /c\0HEAD {zeros}\0detached\0locked\0\0worktree /d\0bare\0\0");
        let entry = |path: &str, head: Option<&str>, branch: Option<&str>, is_bare| Entry { path: path.into(), head: head.map(str::to_string), branch: branch.map(str::to_string), is_bare };
        assert_eq!(entries(told.as_bytes()), [entry("/a b", Some("12ab"), Some("x/y"), false), entry("/c", None, None, false), entry("/d", None, None, true)]);
    }
}
