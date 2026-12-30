//! Work that was committed on the target itself, and work that no branch holds as such.

use super::canonical::{self, is_distinctive};
use super::compare::{without_rewrapped, Lost, SHOWN_LINES};
use super::decision::{hunks_removing, telling_lines};
use super::model::{ChangeKind, LandedLine, LandedLineKind, LandedStatus};
use super::reader::{Found, RawChange, EXACT};
use super::removal::{net, newest};
use super::run::LandedRun;
use super::segment::{ChangeGroup, ChangeResult, Commit, Relation, Segment, WorkLine};
use super::verdict::spread_old_copies;
use super::wording::announces_removal;
use crate::git::diff::{is_lockfile, LineKind};
use std::collections::{BTreeSet, HashSet};

impl LandedRun {
    /// Work that was committed on the target and then taken away by a merge, a rebase or an old copy of the file.
    /// Ordinary later edits are not reported here, because nobody asked about every line that ever changed, and neither are
    /// lines that a later commit simply took out: on a main branch that is everyday work.
    pub fn mainline_losses(&self, commits: &[Commit]) -> Found<Vec<ChangeResult>> {
        let names: BTreeSet<&str> = commits.iter().flat_map(|commit| &commit.files).map(|file| file.path.as_str()).collect();
        let readable = names.into_iter().filter(|path| self.is_readable(path));
        self.files(readable.filter_map(|path| self.target_oid(path)))?;
        // Each loss with whether the old text is back.
        let mut found: Vec<(ChangeResult, bool)> = Vec::new();
        for (index, commit) in commits.iter().enumerate().skip(1) {
            self.git.check_time()?;
            let Some(parent) = commit.parents.first().filter(|_| !commit.is_merge()) else { continue };
            let segment = Segment {
                base: Some(parent.clone()),
                tip: commit.oid.clone(),
                fork: Some(parent.clone()),
                commits: Some(format!("{}^!", commit.oid)),
                ..Segment::default()
            };
            for file in &commit.files {
                let now = self.target_oid(&file.path);
                if file.is_binary || file.is_deleted_file() || now == Some(&file.new_blob) || is_lockfile(&file.path) {
                    continue;
                }
                let text = match now {
                    Some(oid) if self.is_readable(&file.path) => self.text(oid)?,
                    Some(_) => None,
                    None => {
                        let changes = self.raw_changes(&commit.oid, &self.target.oid)?;
                        match changes.iter().find(|change| change.old_path.as_ref() == Some(&file.path)) {
                            Some(renamed) => self.text(&renamed.new_oid)?,
                            None => None,
                        }
                    }
                };
                for hunk in &file.hunks {
                    // New line breaks alone are no work that a merge could throw away.
                    let Some(group) = ChangeGroup::split(hunk).into_iter().next().filter(|group| !group.is_layout()) else { continue };
                    let is_absent = |line: &&WorkLine| {
                        line.is_significant
                            && !group.removed.iter().any(|old| old.key == line.key)
                            && text.as_ref().is_none_or(|text| text.count_wrapped(&line.key) == 0)
                    };
                    let absent: Vec<WorkLine> = group.added.iter().filter(is_absent).cloned().collect();
                    let is_there = |key: &[u8]| text.as_ref().is_some_and(|text| !text.places_of(key).is_empty());
                    let gone = without_rewrapped(absent, &group.added, is_there);
                    if !gone.iter().any(|line| is_distinctive(&line.key)) {
                        continue;
                    }
                    let keys: HashSet<Vec<u8>> = gone.iter().map(|line| line.key.clone()).collect();
                    // Most lines were edited by ordinary commits. Only the suspicious ones deserve a closer look.
                    let removal = newest(&commits[..index], &HashSet::from([file.path.as_str()]), |file| net(&keys, file) < 0);
                    let Some((removing, removed, _)) = removal.filter(|(commit, ..)| commit.is_merge() || !announces_removal(commit)) else { continue };
                    let change = RawChange {
                        path: file.path.clone(),
                        old_path: None,
                        old_mode: if file.is_new_file() { "000000" } else { "100644" }.into(),
                        new_mode: "100644".into(),
                        old_oid: file.old_blob.clone(),
                        new_oid: file.new_blob.clone(),
                    };
                    let mut lost = Lost::new(&change, self.there(&file.path), &group);
                    lost.most_was_found = gone.len() * 2 <= group.added.iter().filter(|line| line.is_significant).count();
                    lost.lines = gone;
                    if let Some((_, known)) = self.find_elsewhere(lost.keys(), parent, Some(&file.path))? {
                        lost.lines.retain(|line| !known.contains(&line.key));
                        if lost.lines.is_empty() {
                            continue;
                        }
                        lost.most_was_found = true;
                    }
                    let verdict = self.explain_removal(removing, removed, &lost, &segment)?;
                    let Some(status) = verdict.status else { continue };
                    let missing = verdict.only.unwrap_or_else(|| lost.lines.iter().map(|line| line.number).collect());
                    let shown = |kind, line: &WorkLine| LandedLine {
                        kind,
                        text: line.text.clone(),
                        is_missing: kind == LandedLineKind::Added && missing.contains(&line.number),
                    };
                    let mut lines: Vec<LandedLine> = group.removed.iter().map(|line| shown(LandedLineKind::Removed, line)).collect();
                    lines.extend(group.added.iter().map(|line| shown(LandedLineKind::Added, line)));
                    let omitted_lines = lines.len().saturating_sub(SHOWN_LINES);
                    lines.truncate(SHOWN_LINES);
                    let kind = if file.is_new_file() { ChangeKind::NewFile } else { ChangeKind::Text };
                    let result = ChangeResult {
                        reason: verdict.reason,
                        later: verdict.commit,
                        is_old_copy: verdict.is_old_copy,
                        is_announced: verdict.is_announced,
                        header: hunk.header.clone(),
                        lines,
                        omitted_lines,
                        count: missing.len(),
                        keys: lost.keys().map(|key| format!("+{}\0{}", file.path, String::from_utf8_lossy(key))).collect(),
                        introduced_by: Some(commit.clone()),
                        ..ChangeResult::new(&file.path, kind, status)
                    };
                    found.push((result, verdict.restores_old_text));
                }
            }
        }
        let (found, restored): (Vec<ChangeResult>, Vec<bool>) = found.into_iter().unzip();
        let judged = spread_old_copies(found);
        let oid = |commit: &Option<Commit>| commit.as_ref().map(|commit| commit.oid.clone());
        let mut losses = Vec::new();
        for (result, is_restored) in judged.iter().zip(restored) {
            let mut result = result.clone();
            if result.is_old_copy || result.status == LandedStatus::Unclear {
                // An old copy undoes everything that came after it. One undone commit alone can be a change of mind.
                let same = judged.iter().filter(|other| other.is_old_copy && oid(&other.later) == oid(&result.later));
                let undone: HashSet<Option<String>> = same.map(|other| oid(&other.introduced_by)).collect();
                if !result.is_old_copy || undone.len() < 2 {
                    if !result.is_old_copy && !is_restored {
                        continue;
                    }
                    let what = if is_restored { "put the old text back" } else { "removed these lines while changing something else" };
                    let title = result.later.as_ref().map(|later| later.title()).unwrap_or_default();
                    result.status = LandedStatus::Unclear;
                    result.reason = format!("Commit {title} {what} and does not say why.");
                }
            }
            if matches!(result.status, LandedStatus::Missing | LandedStatus::Unclear) {
                losses.push(result);
            }
        }
        Ok(losses)
    }

    /// Leaves out what a live branch or worktree still has. It is reported there.
    pub fn without_kept(&self, results: Vec<ChangeResult>, segment: &Segment) -> Found<Vec<ChangeResult>> {
        let current = match &segment.relation {
            Relation::Dropped { .. } => None,
            Relation::Checkpoint { current } => current.as_deref(),
            _ => return Ok(results),
        };
        let mut kept = Vec::new();
        for result in results.into_iter().filter(|result| result.status != LandedStatus::Landed) {
            let missing = result.lines.iter().filter(|line| line.is_missing && line.kind == LandedLineKind::Added);
            let keys: HashSet<Vec<u8>> = missing.map(|line| canonical::line(line.text.as_bytes())).collect();
            if segment.only_lines.as_ref().is_some_and(|wanted| wanted.get(&result.path).is_none_or(|wanted| wanted.is_disjoint(&keys))) {
                continue;
            }
            if self.is_kept(&result.path, &keys, &segment.tip)? {
                continue;
            }
            // An earlier draft that the same worktree replaced with something else is not finished work.
            if let Some(current) = current.filter(|_| !keys.is_empty()) {
                if self.was_replaced(&result, &keys, current, &segment.tip)? {
                    continue;
                }
            }
            kept.push(result);
        }
        Ok(kept)
    }

    fn is_kept(&self, path: &str, keys: &HashSet<Vec<u8>>, own: &str) -> Found<bool> {
        for tip in &self.live_tips {
            let is_kept = if keys.is_empty() {
                // Whole files and removed lines: the same version of the file is enough.
                self.blob(path, tip)? == self.blob(path, own)?
            } else {
                self.file(path, tip)?.is_some_and(|text| keys.iter().all(|key| text.count_wrapped(key) > 0))
            };
            if is_kept {
                return Ok(true);
            }
        }
        Ok(false)
    }

    fn was_replaced(&self, result: &ChangeResult, keys: &HashSet<Vec<u8>>, current: &str, own: &str) -> Found<bool> {
        let files = self.git.diff(own, current, &EXACT, Some(std::slice::from_ref(&result.path)))?;
        let removed = result.lines.iter().filter(|line| line.kind == LandedLineKind::Removed);
        let old: HashSet<Vec<u8>> = removed.map(|line| canonical::line(line.text.as_bytes())).collect();
        let hunks = files.iter().flat_map(|file| hunks_removing(&file.hunks, keys));
        Ok(telling_lines(LineKind::Addition, hunks).iter().any(|(_, key)| !old.contains(key)))
    }
}
