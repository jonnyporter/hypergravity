//! Lines that the work only put into another order.
//!
//! A diff can tell the same swap in two ways: the first line went down, or the second one went up. The way back is often
//! told the other way round, and then nothing seems to have happened to the line that is looked for. So the place is read as
//! a whole here: its lines are in the new order, or they are in the old one again.

use super::canonical::CanonicalFile;
use super::model::LandedStatus;
use super::reader::{Found, RawChange};
use super::route::{Edit, LineMap};
use super::run::LandedRun;
use super::segment::{ChangeGroup, Commit, Segment, WorkLine};
use super::verdict::Verdict;
use super::wording::announces_removal;
use crate::git::diff::DiffFile;
use std::collections::{HashMap, HashSet};
use std::sync::Arc;

const MOST_LINES: usize = 200;

#[derive(Debug, Clone)]
pub struct Reordering {
    /// The lines of that place before the work and after it.
    old: Vec<Vec<u8>>,
    new: Vec<Vec<u8>>,
    /// How often the file had them in this order then.
    old_count: usize,
    new_count: usize,
    /// Those that moved, with their numbers in the work.
    pub lines: Vec<WorkLine>,
    /// The lines of the work around that place.
    edges: [usize; 2],
}

struct Moves {
    /// Where the lines were, by their text.
    taken: HashMap<Vec<u8>, Vec<usize>>,
    put: Vec<WorkLine>,
}

impl Moves {
    /// Lines that one part of the patch takes out and another one puts in.
    fn of(groups: &[ChangeGroup]) -> Moves {
        let mut taken: HashMap<Vec<u8>, Vec<usize>> = HashMap::new();
        let mut put = Vec::new();
        for group in groups {
            let has = |lines: &[WorkLine], line: &WorkLine| lines.iter().any(|other| other.key == line.key);
            for line in group.removed.iter().filter(|line| line.is_significant && !has(&group.added, line)) {
                taken.entry(line.key.clone()).or_default().push(line.number);
            }
            put.extend(group.added.iter().filter(|line| line.is_significant && !has(&group.removed, line)).cloned());
        }
        put.retain(|line: &WorkLine| taken.contains_key(&line.key));
        Moves { taken, put }
    }
}

fn groups(patch: &DiffFile) -> Vec<ChangeGroup> {
    patch.hunks.iter().flat_map(ChangeGroup::split).collect()
}

impl Reordering {
    pub fn is_there(&self, file: &CanonicalFile) -> bool {
        file.count_block(&self.new) >= self.new_count
    }

    pub fn is_undone(&self, file: &CanonicalFile) -> bool {
        !self.is_there(file) && file.count_block(&self.old) >= self.old_count
    }

    pub fn covers(&self, group: &ChangeGroup) -> bool {
        let is_inside = self.edges[0] < group.position && group.position <= self.edges[1];
        is_inside || group.added.iter().any(|line| self.lines.iter().any(|moved| moved.number == line.number))
    }

    pub fn are_likely(patch: &DiffFile) -> bool {
        !Moves::of(&groups(patch)).put.is_empty()
    }

    pub fn all(patch: &DiffFile, old: &CanonicalFile, new: &CanonicalFile) -> Vec<Reordering> {
        let groups = groups(patch);
        let (map, moves) = (LineMap::of_groups(&groups), Moves::of(&groups));
        let mut places: Vec<([usize; 2], Vec<WorkLine>)> = Vec::new();
        for line in moves.put {
            // The nearest place that it can come from.
            let origins = moves.taken[&line.key].iter().map(|number| map.edges([*number, *number]));
            let around = origins.map(|edges| [edges[0].min(line.number.saturating_sub(1)), edges[1].max(line.number + 1)]);
            if let Some(edges) = around.min_by_key(|edges| edges[1] - edges[0]).filter(|edges| edges[1] - edges[0] <= MOST_LINES) {
                places.push((edges, vec![line]));
            }
        }
        places.sort_by_key(|(edges, _)| *edges);
        let mut joined: Vec<([usize; 2], Vec<WorkLine>)> = Vec::new();
        for (edges, lines) in places {
            match joined.last_mut() {
                Some((known, all)) if edges[0] + 1 < known[1] && known[1].max(edges[1]) - known[0] <= MOST_LINES => {
                    known[1] = known[1].max(edges[1]);
                    all.extend(lines);
                }
                _ => joined.push((edges, lines)),
            }
        }
        let back = map.reversed();
        let result = joined.into_iter().filter_map(|(edges, lines)| {
            let (first, second) = (old.keys_between(back.edges(edges)), new.keys_between(edges));
            let is_real = first != second && first.len() > 1 && second.len() > 1;
            is_real.then(|| Reordering { old_count: old.count_block(&first), new_count: new.count_block(&second), old: first, new: second, lines, edges })
        });
        result.collect()
    }
}

impl CanonicalFile {
    /// The lines between two others, without blank ones and lone brackets.
    fn keys_between(&self, edges: [usize; 2]) -> Vec<Vec<u8>> {
        let inside = self.lines.iter().enumerate().filter(|(_, line)| line.is_significant && edges[0] < line.number && line.number < edges[1]);
        inside.map(|(index, _)| self.key(index).to_vec()).collect()
    }

    /// How often these lines follow each other here. Blank ones and lone brackets between them do not matter.
    fn count_block(&self, block: &[Vec<u8>]) -> usize {
        let (Some(first), Some(last)) = (block.first(), block.last()) else { return 0 };
        if self.count(first) == 0 || self.count(last) == 0 {
            return 0;
        }
        let telling: Vec<&[u8]> = (0..self.lines.len()).filter(|index| self.lines[*index].is_significant).map(|index| self.key(index)).collect();
        telling.windows(block.len()).filter(|part| part.iter().zip(block).all(|(one, other)| *one == other.as_slice())).count()
    }
}

impl LandedRun {
    /// The places where the work changed the order. In a work with very many such files, only the first ones are looked at.
    pub fn reorderings(&self, changes: &[&RawChange], patches: &HashMap<String, DiffFile>) -> Found<Vec<(String, Reordering)>> {
        let likely = |change: &&RawChange| patches.get(&change.path).filter(|patch| !change.is_added() && !patch.is_binary && Reordering::are_likely(patch));
        let moving: Vec<_> = changes.iter().filter_map(|change| Some((*change, likely(change)?))).take(300).collect();
        let contents = self.files(moving.iter().flat_map(|(change, _)| [change.old_oid.as_str(), &change.new_oid]))?;
        let found = moving.into_iter().flat_map(|(change, patch)| {
            let texts = contents.get(&change.old_oid).zip(contents.get(&change.new_oid));
            texts.map(|(old, new)| Reordering::all(patch, old, new)).unwrap_or_default().into_iter().map(|order| (change.path.clone(), order))
        });
        Ok(found.collect())
    }

    /// Who put the lines back into their old order on the way from the finished work. Nothing when nobody did, or when
    /// somebody put it right again.
    pub fn undone(&self, order: &Reordering, path: &str, start: &str, end: &str, segment: &Segment, depth: usize) -> Found<Option<Verdict>> {
        let mut path = path.to_string();
        let mut edits = self.edits(&path, start, end)?;
        let mut index = 0;
        let mut result: Option<Verdict> = None;
        while let Some(edit) = edits.get(index).cloned() {
            index += 1;
            let (mut old, mut new) = (edit.file.old_blob.clone(), edit.file.new_blob.clone());
            if edit.file.is_deleted_file() {
                let Some(raw) = self.renamed(&path, &edit.step)? else { return Ok(None) };
                (path, old, new) = (raw.path, raw.old_oid, raw.new_oid);
                edits = self.edits(&path, start, end)?;
                edits.retain(|other| other.position > edit.position);
                index = 0;
            }
            let (Some(before), Some(after)) = (self.text(&old)?, self.text(&new)?) else { continue };
            if result.is_some() {
                if order.is_there(&after) {
                    result = None;
                }
            } else if order.is_there(&before) && order.is_undone(&after) {
                result = Some(self.verdict_on(order, &path, &new, &edit, start, segment, depth)?);
            }
        }
        Ok(result)
    }

    #[allow(clippy::too_many_arguments)]
    fn verdict_on(&self, order: &Reordering, path: &str, blob: &str, edit: &Arc<Edit>, start: &str, segment: &Segment, depth: usize) -> Found<Verdict> {
        let (commit, step) = (&edit.commit, &edit.step);
        let title = commit.title();
        if step.others.is_empty() {
            if !announces_removal(commit) {
                if let Some(branch) = self.stale_branch(blob, path, commit, segment)? {
                    let reason = format!("Commit {title} took this file from {branch}, which never had this version.");
                    return Ok(Verdict { is_old_copy: true, ..Verdict::new(LandedStatus::Missing, reason, commit) });
                }
            }
            return Ok(old_order(commit));
        }
        let members = self.members(start, &step.oid)?;
        for side in &step.others {
            let is_member = members.contains(side);
            if is_member && depth < 20 {
                if let Some(known) = self.undone(order, path, start, side, segment, depth + 1)? {
                    return Ok(known);
                }
            }
            if is_member || self.file(path, side)?.is_some_and(|text| order.is_there(&text)) {
                let reason = format!("Merge {title} put these lines into their old order. Both sides had the new one.");
                return Ok(Verdict::new(LandedStatus::ChangedLater, reason, commit));
            }
        }
        if segment.merge().is_some_and(|landing| landing.oid == commit.oid) {
            let reason = format!("{} still has these lines in their old order.", self.target_name);
            return Ok(Verdict { commit: Some(commit.clone()), ..Verdict::open(reason) });
        }
        Ok(Verdict::new(LandedStatus::Missing, format!("Merge {title} put these lines back into their old order."), commit))
    }

    /// The same for work that no merge brought in, by what the commits of the target did.
    pub fn judge_order(&self, order: &Reordering, paths: &HashSet<&str>, history: &[Commit]) -> Found<Verdict> {
        for commit in history {
            for file in commit.files.iter().filter(|file| paths.contains(file.path.as_str()) && !file.is_new_file() && !file.is_deleted_file()) {
                let (Some(before), Some(after)) = (self.text(&file.old_blob)?, self.text(&file.new_blob)?) else { continue };
                if !order.is_there(&before) || !order.is_undone(&after) {
                    continue;
                }
                if commit.is_merge() {
                    let reason = format!("Merge {} put these lines back into their old order.", commit.title());
                    return Ok(Verdict::new(LandedStatus::Missing, reason, commit));
                }
                return Ok(old_order(commit));
            }
        }
        Ok(Verdict::open(format!("{} has these lines in their old order.", self.target_name)))
    }
}

fn old_order(commit: &Commit) -> Verdict {
    let reason = || format!("Commit {} put these lines into their old order.", commit.title());
    Verdict::taken_back(commit).unwrap_or_else(|| Verdict::new(LandedStatus::ChangedLater, reason(), commit))
}
