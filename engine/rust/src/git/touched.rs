//! What was changed in a folder during a stretch of time, whoever did it. With this, what a command did can be told from
//! what a person or another program changed before and after it.

use super::folder::read_folder;
use crate::date::Date;
use crate::error::Result;
use crate::path;
use crate::runner::git;
use std::collections::BTreeSet;
use std::path::Path;

#[derive(Debug, Default)]
pub struct TouchedFiles {
    pub root: String,
    pub tip: Option<String>,
    /// Files that are not committed, and were written or went away then.
    pub files: BTreeSet<String>,
    /// Files in the commits that were made then.
    pub committed: BTreeSet<String>,
    /// Every file that is missing now, whenever that happened.
    pub gone: BTreeSet<String>,
}

/// `start` is the commit the folder was on before. Without a time, only what is missing now is told.
pub fn touched_files(folder: &str, time: Option<(Date, Option<Date>)>, start: Option<&str>) -> Result<TouchedFiles> {
    let reading = read_folder(folder)?;
    let mut result = TouchedFiles { root: reading.worktree.root.clone(), tip: reading.worktree.head.clone(), ..Default::default() };
    for name in &reading.open_paths {
        let file = path::join(&result.root, name);
        if file.symlink_metadata().is_ok() {
            // Writing, renaming and changing rights all leave this time, and no usual program sets it back.
            let is_then = time.is_some_and(|(from, until)| changed_at(&file).is_some_and(|at| at >= from && until.is_none_or(|until| at <= until)));
            if is_then {
                result.files.insert(name.clone());
            }
            continue;
        }
        result.gone.insert(name.clone());
        // Nothing is left of the file itself, but the folder it was in remembers when it last lost or got a file. That can
        // have happened again since, so only the start counts.
        let root = Path::new(&result.root);
        let parent = file.ancestors().skip(1).find(|parent| *parent == root || parent.symlink_metadata().is_ok());
        let lost_at = parent.and_then(|parent| parent.metadata().ok()?.modified().ok()).map(Date::from);
        if time.is_some_and(|(from, _)| lost_at.is_some_and(|at| at >= from)) {
            result.files.insert(name.clone());
        }
    }
    if let (Some(time), Some(tip)) = (time, &result.tip) {
        if Some(tip.as_str()) != start {
            result.committed = committed_paths(Path::new(&result.root), start.unwrap_or(""), tip, time)?;
        }
    }
    Ok(result)
}

/// Only when the branch simply went on. After a switch to another branch, or when commits of others came in, those are not
/// changes that were made here.
fn committed_paths(root: &Path, start: &str, tip: &str, (from, until): (Date, Option<Date>)) -> Result<BTreeSet<String>> {
    let mut args = vec!["rev-list".to_string(), "--first-parent".into(), "--no-merges".into(), "--max-count=200".into(), format!("--max-age={}", from.0 as i64)];
    args.extend(until.map(|until| format!("--min-age={}", until.0.ceil() as i64)));
    args.push(tip.to_string());
    if !start.is_empty() {
        if !git(root, &["merge-base", "--is-ancestor", start, tip]).limit(20.0).stoppable().go()?.succeeded() {
            return Ok(BTreeSet::new());
        }
        args.push(format!("^{start}"));
    }
    let found = git(root, &args).limit(20.0).stoppable().go()?;
    if !found.succeeded() || found.stdout.is_empty() {
        return Ok(BTreeSet::new());
    }
    let files = git(root, &["diff-tree", "--stdin", "--root", "-r", "--no-commit-id", "--name-only", "--no-renames", "-z"]).input(found.stdout).limit(20.0).stoppable().go()?;
    Ok(super::names(&files.stdout).collect())
}

#[cfg(unix)]
pub fn changed_at(file: &Path) -> Option<Date> {
    use std::os::unix::fs::MetadataExt;
    let info = file.symlink_metadata().ok()?;
    Some(Date(info.ctime() as f64 + info.ctime_nsec() as f64 / 1e9))
}

#[cfg(windows)]
pub fn changed_at(file: &Path) -> Option<Date> {
    use std::os::windows::{fs::OpenOptionsExt, io::AsRawHandle};
    use windows::Win32::Foundation::HANDLE;
    use windows::Win32::Storage::FileSystem::{
        FileBasicInfo, GetFileInformationByHandleEx, FILE_BASIC_INFO, FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT, FILE_READ_ATTRIBUTES,
    };
    let flags = FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS;
    let file = std::fs::OpenOptions::new().access_mode(FILE_READ_ATTRIBUTES.0).custom_flags(flags.0).open(file).ok()?;
    let mut info = FILE_BASIC_INFO::default();
    let size = std::mem::size_of::<FILE_BASIC_INFO>() as u32;
    unsafe { GetFileInformationByHandleEx(HANDLE(file.as_raw_handle()), FileBasicInfo, (&raw mut info).cast(), size).ok()? };
    // Tenths of a millionth of a second since 1601.
    Some(Date(info.ChangeTime as f64 / 1e7 - 11_644_473_600.0))
}
