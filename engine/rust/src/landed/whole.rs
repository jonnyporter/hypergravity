//! Changes that are about a file as a whole.

use super::decision::telling_lines;
use super::model::{ChangeKind, LandedStatus};
use super::reader::{Found, RawChange};
use super::run::LandedRun;
use super::segment::Commit;
use super::verdict::Verdict;
use super::wording::announces_removal;
use crate::git::diff::{DiffFile, FileStatus, LineKind};
use std::borrow::Cow;
use std::collections::HashSet;

/// What a commit did to one file. Git writes down a file that becomes a link as a deleted one and a new one.
fn change_of<'a>(commit: &'a Commit, path: &str) -> Option<Cow<'a, DiffFile>> {
    let files: Vec<&DiffFile> = commit.files.iter().filter(|file| file.path == path).collect();
    let (old, new) = (files.iter().find(|file| file.is_deleted_file()), files.iter().find(|file| file.is_new_file()));
    match (old, new) {
        (Some(old), Some(new)) if files.len() == 2 => Some(Cow::Owned(DiffFile {
            path: new.path.clone(),
            old_path: None,
            status: FileStatus::Modified,
            old_blob: old.old_blob.clone(),
            new_blob: new.new_blob.clone(),
            is_binary: false,
            header_lines: Vec::new(),
            hunks: old.hunks.iter().chain(&new.hunks).cloned().collect(),
        })),
        _ => files.first().map(|file| Cow::Borrowed(*file)),
    }
}

impl LandedRun {
    /// The commit that undid it on purpose. A merge only passes on what the commits on its other side did.
    fn taken_back_by(&self, commit: &Commit, path: &str, undoes: impl Fn(&DiffFile) -> bool) -> Found<Option<Verdict>> {
        if !commit.is_merge() || announces_removal(commit) {
            return Ok(Verdict::taken_back(commit));
        }
        let own = self.merged_history(commit, [path])?;
        let undoing = own.iter().find(|commit| change_of(commit, path).is_some_and(|file| undoes(&file)));
        Ok(undoing.and_then(Verdict::taken_back))
    }

    pub fn judge_whole_file(&self, change: &RawChange, kind: ChangeKind, history: &[Commit]) -> Found<Verdict> {
        let (path, target) = (change.path.as_str(), &self.target_name);
        let entry = self.target_tree.get(path);
        // The newest first, each with its place in the history.
        let touching: Vec<(usize, &Commit, Cow<DiffFile>)> =
            history.iter().enumerate().filter_map(|(index, commit)| Some((index, commit, change_of(commit, path)?))).collect();
        match kind {
            ChangeKind::Mode => {
                let takes_away = |file: &DiffFile| file.changed_modes().is_some_and(|(old, _)| old == change.new_mode);
                let gives = |file: &DiffFile| file.new_mode() == Some(&change.new_mode) && (file.changed_modes().is_some() || file.is_new_file());
                let later = touching.iter().find(|(_, _, file)| takes_away(file)).filter(|_| touching.iter().any(|(_, _, file)| gives(file)));
                let Some((_, later, _)) = later else { return Ok(Verdict::open(format!("{target} has other permissions there."))) };
                if let Some(back) = self.taken_back_by(later, path, takes_away)? {
                    return Ok(back);
                }
                if later.is_merge() && !self.merged_history(later, [path])?.iter().flat_map(|commit| &commit.files).any(takes_away) {
                    return Ok(Verdict::new(LandedStatus::Missing, format!("Merge {} put the old permissions back.", later.title()), later));
                }
                Ok(Verdict::new(LandedStatus::ChangedLater, format!("Commit {} changed the permissions again.", later.title()), later))
            }
            ChangeKind::Rename => {
                let Some((_, later, _)) = touching.iter().find(|(_, _, file)| file.is_deleted_file()) else {
                    return Ok(Verdict::open(format!("{target} still has the file under its old name.")));
                };
                if let Some(back) = self.taken_back_by(later, path, DiffFile::is_deleted_file)? {
                    return Ok(back);
                }
                Ok(Verdict::new(LandedStatus::Unclear, format!("Commit {} moved it back or deleted it.", later.title()), later))
            }
            ChangeKind::DeletedFile => {
                let Some(entry) = entry else { return Ok(Verdict { status: Some(LandedStatus::Landed), ..Verdict::default() }) };
                let deleted = touching.iter().find(|(_, _, file)| file.is_deleted_file());
                if let (Some((index, back, file)), Some((deleted, ..))) = (touching.first(), deleted) {
                    if index < deleted {
                        if back.is_merge() {
                            let reason = format!("Merge {} brought back a file that this change had deleted.", back.title());
                            return Ok(Verdict::new(LandedStatus::Missing, reason, back));
                        }
                        if let Some(verdict) = Verdict::taken_back(back) {
                            return Ok(verdict);
                        }
                        let (status, what) = match file.new_blob != change.old_oid {
                            true => (LandedStatus::ChangedLater, "another file under this name"),
                            false => (LandedStatus::Unclear, "this file again"),
                        };
                        return Ok(Verdict::new(status, format!("Commit {} added {what}.", back.title()), back));
                    }
                }
                if entry.oid == change.old_oid {
                    return Ok(Verdict::open(format!("{target} still has the file that this change deleted.")));
                }
                let commit = touching.first().map(|(_, commit, _)| (*commit).clone());
                let reason = format!("{target} still has this file, and it was edited there since.");
                Ok(Verdict { status: Some(LandedStatus::Unclear), commit, ..Verdict::open(reason) })
            }
            ChangeKind::Submodule => {
                let names_it = |file: &DiffFile| telling_lines(LineKind::Addition, &file.hunks).iter().any(|(text, _)| text.contains(&change.new_oid));
                let has_arrived = touching.iter().any(|(_, _, file)| file.new_blob == change.new_oid || names_it(file));
                if has_arrived || entry.is_some_and(|entry| entry.oid != change.old_oid) {
                    let status = if has_arrived { LandedStatus::ChangedLater } else { LandedStatus::Unclear };
                    let commit = touching.first().map(|(_, commit, _)| (*commit).clone());
                    let reason = format!("{target} points this submodule at another commit. Deckel does not look inside submodules.");
                    return Ok(Verdict { status: Some(status), commit, ..Verdict::open(reason) });
                }
                Ok(Verdict::open(format!("{target} still points this submodule at the old commit.")))
            }
            _ => self.judge_content(change, &touching),
        }
    }

    /// Binary files, files too large for lines, and empty files.
    fn judge_content(&self, change: &RawChange, touching: &[(usize, &Commit, Cow<DiffFile>)]) -> Found<Verdict> {
        let path = change.path.as_str();
        let Some(arrived) = touching.iter().position(|(_, _, file)| file.new_blob == change.new_oid && !file.is_deleted_file()) else {
            let is_other = self.target_tree.get(path).is_some_and(|entry| entry.oid != change.old_oid);
            let Some((_, writer, _)) = touching.first().filter(|_| is_other) else { return Ok(Verdict::default()) };
            let reason = format!("{} has the version from {}.", self.target_name, writer.title());
            return Ok(Verdict { commit: Some((*writer).clone()), ..Verdict::open(reason) });
        };
        let Some((_, later, file)) = touching[..arrived].last() else { return Ok(Verdict::default()) };
        if let Some(back) = self.taken_back_by(later, path, |file| file.old_blob == change.new_oid)? {
            return Ok(back);
        }
        let title = later.title();
        let older: HashSet<&str> = touching[arrived..].iter().map(|(_, _, file)| file.old_blob.as_str()).chain([change.old_oid.as_str()]).collect();
        if !file.is_deleted_file() && older.contains(file.new_blob.as_str()) {
            // The exact old bytes are back. In a merge that means one side was thrown away.
            if later.is_merge() {
                return Ok(Verdict::new(LandedStatus::Missing, format!("Merge {title} put the old version back."), later));
            }
            let parent = later.parents.first().unwrap_or(&self.empty_tree);
            return Ok(exact_old_version(later, self.raw_changes(parent, &later.oid)?.len() > 1));
        }
        if later.is_merge() {
            let own = self.merged_history(later, [path])?;
            if !own.iter().flat_map(|commit| &commit.files).any(|file| file.old_blob == change.new_oid || file.new_blob == change.new_oid) {
                let reason = format!("Merge {title} replaced it with a version that was made without it.");
                return Ok(Verdict::new(LandedStatus::Missing, reason, later));
            }
        }
        let what = if file.is_deleted_file() { "deleted" } else { "replaced" };
        Ok(Verdict::new(LandedStatus::ChangedLater, format!("Commit {title} {what} this file."), later))
    }
}

/// Together with changes to other files, that is what an old copy looks like.
pub fn exact_old_version(commit: &Commit, changes_others: bool) -> Verdict {
    let (status, more) = if changes_others { (LandedStatus::Missing, " while changing other files") } else { (LandedStatus::Unclear, "") };
    let reason = format!("Commit {} put the exact old version back{more}.", commit.title());
    Verdict { is_old_copy: changes_others, ..Verdict::new(status, reason, commit) }
}
