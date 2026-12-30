//! Step 1: is it there now?

use super::canonical::{self, is_distinctive, is_significant, CanonicalFile};
use super::model::{ChangeKind, LandedLine, LandedLineKind, LandedStatus};
use super::order::Reordering;
use super::reader::{Found, RawChange, Stop, EXACT};
use super::route::is_same_place;
use super::run::{blob_hunks, LandedRun, MOST_TEXT};
use super::segment::{Alignment, ChangeGroup, ChangeResult, Segment, WorkLine};
use super::verdict::Verdict;
use super::wording::is_import;
use crate::git::diff::{DiffFile, DiffHunk, LineKind};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::Arc;

const MOST_FILES: usize = 4000;
pub const SHOWN_LINES: usize = 200;

/// A change that the target does not have, with what is needed to explain it.
#[derive(Debug, Clone, Default)]
pub struct Lost {
    pub change: RawChange,
    pub target_path: Option<String>,
    pub group: ChangeGroup,
    /// Added lines that were not found, or removed lines that are still there.
    pub lines: Vec<WorkLine>,
    pub is_deletion: bool,
    /// The rest of the same block was found, here or in another file.
    pub most_was_found: bool,
    pub found_in: Option<String>,
    /// Other names that the target had for the file in the meantime.
    pub former_names: Vec<String>,
    /// What the target has in that place.
    pub target_text: Vec<String>,
    /// The text itself is not new, only its spacing or its place.
    pub is_old_text: bool,
    /// A merge has the old text here to the letter, and so does the target.
    pub is_left_out: bool,
    /// The lines are there, but in the order from before the work.
    pub order: Option<Reordering>,
    /// Only a short line was compared, in a file that others changed too.
    pub is_weak: bool,
    /// For changes that are about a file as a whole.
    pub whole_file: Option<ChangeKind>,
    /// Lines that did not exist before this work.
    pub novel: HashSet<Vec<u8>>,
    /// Why they are gone, when that is known already.
    pub verdict: Option<Verdict>,
}

impl Lost {
    pub fn new(change: &RawChange, target_path: Option<&str>, group: &ChangeGroup) -> Lost {
        Lost { change: change.clone(), target_path: target_path.map(str::to_string), group: group.clone(), ..Lost::default() }
    }

    pub fn whole(change: &RawChange, target_path: Option<&str>, kind: ChangeKind) -> Lost {
        Lost { whole_file: Some(kind), ..Lost::new(change, target_path, &ChangeGroup::default()) }
    }

    /// With every line that says something, the blank ones between them are meant as well.
    pub fn block(&self) -> &[WorkLine] {
        let side = if self.is_deletion { &self.group.removed } else { &self.group.added };
        if self.lines.len() == side.iter().filter(|line| line.is_significant).count() { side } else { &self.lines }
    }

    pub fn keys(&self) -> impl Iterator<Item = &Vec<u8>> {
        self.lines.iter().map(|line| &line.key)
    }

    /// The lines to look for in history. Something like "return result" is in every commit and proves nothing.
    pub fn telling_keys(&self) -> HashSet<Vec<u8>> {
        if !self.novel.is_empty() {
            return self.novel.clone();
        }
        let distinctive: HashSet<Vec<u8>> = self.keys().filter(|key| is_distinctive(key)).cloned().collect();
        if distinctive.is_empty() { self.keys().cloned().collect() } else { distinctive }
    }

    pub fn history_paths(&self) -> impl Iterator<Item = &str> {
        let named = [Some(&self.change.path), self.change.old_path.as_ref(), self.target_path.as_ref(), self.found_in.as_ref()];
        named.into_iter().flatten().chain(&self.former_names).map(String::as_str)
    }
}

/// One hunk or one whole-file change.
#[derive(Debug, Clone)]
pub struct Pending {
    pub result: ChangeResult,
    pub lost: Vec<Lost>,
    /// Nothing for a change to a file as a whole.
    pub hunk: Option<DiffHunk>,
}

struct FileTexts {
    before: Option<Arc<CanonicalFile>>,
    tip: Option<Arc<CanonicalFile>>,
    target: Option<Arc<CanonicalFile>>,
    alignment: Alignment,
    target_is_before: bool,
}

impl LandedRun {
    pub fn target_oid(&self, path: &str) -> Option<&str> {
        Some(self.target_tree.get(path)?.oid.as_str())
    }

    /// The path itself when the target has such a file.
    pub fn there<'a>(&self, path: &'a str) -> Option<&'a str> {
        Some(path).filter(|path| self.target_tree.contains_key(*path))
    }

    pub fn evaluate(&self, segment: &Segment) -> Found<Vec<ChangeResult>> {
        let base = segment.base.as_deref().unwrap_or(&self.empty_tree);
        let all = self.raw_changes(base, &segment.tip)?;
        let changes: Vec<&RawChange> = all.iter().filter(|change| segment.paths.as_ref().is_none_or(|paths| paths.contains(&change.path))).collect();
        if changes.len() > MOST_FILES {
            return Err(Stop::TooLarge);
        }
        if segment.can_be_followed() {
            return self.explain(self.follow_all(&changes, segment, base)?, segment);
        }

        let mut pending: Vec<Pending> = Vec::new();
        let mut texts: Vec<&RawChange> = Vec::new();
        for change in changes {
            let entry = self.target_tree.get(&change.path);
            let whole = |kind| Pending::whole(kind, change, vec![Lost::whole(change, self.there(&change.path), kind)]);
            if change.is_deleted() || change.is_submodule() {
                let is_there = if change.is_deleted() { entry.is_none() } else { entry.is_some_and(|entry| entry.oid == change.new_oid) };
                let kind = if change.is_submodule() { ChangeKind::Submodule } else { ChangeKind::DeletedFile };
                pending.push(if is_there { Pending::found(change) } else { whole(kind) });
                continue;
            }
            // A file that became a link is told by what it holds.
            if change.old_mode != change.new_mode && !change.is_other_kind() && entry.is_some_and(|entry| entry.mode != change.new_mode) {
                pending.push(whole(ChangeKind::Mode));
            }
            if entry.is_some_and(|entry| entry.oid == change.new_oid) {
                pending.push(Pending::found(change));
                continue;
            }
            if entry.is_none() {
                let old = change.old_path.as_ref().and_then(|old| self.target_tree.get(old));
                if self.is_elsewhere(change, base)? {
                    // A rename that did not happen: the target still has the file under its old name.
                    let is_undone = change.new_oid == change.old_oid && old.is_some_and(|old| old.oid == change.old_oid);
                    pending.push(if is_undone { whole(ChangeKind::Rename) } else { Pending::found(change) });
                    continue;
                }
                if old.is_some() {
                    pending.push(whole(ChangeKind::Rename));
                }
            }
            if change.new_oid == change.old_oid {
                continue;
            }
            // A file that became a link, or the other way round, cannot be compared by lines.
            if change.is_other_kind() {
                pending.push(whole(ChangeKind::Binary));
                continue;
            }
            texts.push(change);
        }

        let target_paths = self.target_paths_of(&texts, &segment.tip)?;
        let patches = self.patches(base, &segment.tip, &texts)?;
        let lined: Vec<&RawChange> = texts.iter().copied().filter(|change| patches.get(&change.path).is_some_and(|patch| !patch.is_binary)).collect();
        let mut alignments = self.alignments(&segment.tip, &lined, &target_paths)?;
        let is_small = |oid: &&str| self.target_paths.get(*oid).is_none_or(|paths| self.target_tree[&paths[0]].size <= MOST_TEXT);
        let oids = lined.iter().flat_map(|change| {
            [Some(change.old_oid.as_str()), Some(&change.new_oid), target_paths.get(&change.path).and_then(|path| self.target_oid(path))].into_iter().flatten()
        });
        let contents = self.files(oids.filter(is_small))?;

        for change in texts {
            self.git.check_time()?;
            let target_path = target_paths.get(&change.path).map(String::as_str);
            let Some(patch) = patches.get(&change.path) else { continue };
            if patch.is_binary || (change.is_added() && is_silent(&patch.hunks) && (patch.hunks.is_empty() || target_path.is_none())) {
                let kind = if patch.is_binary { ChangeKind::Binary } else { ChangeKind::NewFile };
                let is_there = target_path.is_some() && !patch.is_binary;
                pending.push(if is_there { Pending::found(change) } else { Pending::whole(kind, change, vec![Lost::whole(change, target_path, kind)]) });
                continue;
            }
            let target_oid = target_paths.get(&change.path).and_then(|path| self.target_oid(path));
            let texts = FileTexts {
                before: contents.get(&change.old_oid).cloned(),
                tip: contents.get(&change.new_oid).cloned(),
                target: target_oid.and_then(|oid| contents.get(oid)).cloned(),
                alignment: alignments.remove(&change.path).unwrap_or_else(Alignment::no_file),
                target_is_before: target_oid == Some(&change.old_oid),
            };
            let mut orders: Vec<Reordering> = Vec::new();
            if let (Some(before), Some(tip), Some(there), true) = (&texts.before, &texts.tip, &texts.target, Reordering::are_likely(patch)) {
                orders = Reordering::all(patch, before, tip).into_iter().filter(|order| order.is_undone(there)).collect();
            }
            for hunk in &patch.hunks {
                let mut lost = Vec::new();
                for group in ChangeGroup::split(hunk) {
                    self.compare(change, target_path, &group, &texts, &orders, segment, base, &mut lost)?;
                }
                pending.push(Pending::of_hunk(change, hunk, lost));
            }
        }
        self.explain(pending, segment)
    }

    /// The same file under another name. An empty file says nothing about names, and neither does a copy that was there
    /// before the work.
    fn is_elsewhere(&self, change: &RawChange, base: &str) -> Found<bool> {
        for path in self.target_paths.get(&change.new_oid).into_iter().flatten().take(20).filter(|path| self.target_tree[*path].size > 0) {
            if self.blob(path, base)?.as_ref() != Some(&change.new_oid) {
                return Ok(true);
            }
        }
        Ok(false)
    }

    /// Where the target keeps each file now.
    fn target_paths_of(&self, changes: &[&RawChange], tip: &str) -> Found<HashMap<String, String>> {
        let mut paths: HashMap<String, String> = HashMap::new();
        let mut renames: Option<HashMap<String, String>> = None;
        for change in changes {
            if self.target_tree.contains_key(&change.path) {
                paths.insert(change.path.clone(), change.path.clone());
                continue;
            }
            if renames.is_none() {
                let mut found = HashMap::new();
                for raw in self.raw_changes(tip, &self.target.oid)?.iter() {
                    if let Some(old) = &raw.old_path {
                        found.entry(old.clone()).or_insert_with(|| raw.path.clone());
                    }
                }
                renames = Some(found);
            }
            let new = renames.as_ref().and_then(|renames| renames.get(&change.path));
            if let Some(there) = new.or(change.old_path.as_ref().filter(|old| self.target_tree.contains_key(*old))) {
                paths.insert(change.path.clone(), there.clone());
            }
        }
        Ok(paths)
    }

    /// Compares one block of a change with the target's version of the file, and adds what is not there.
    #[allow(clippy::too_many_arguments)]
    fn compare(
        &self, change: &RawChange, target_path: Option<&str>, group: &ChangeGroup, texts: &FileTexts, orders: &[Reordering], segment: &Segment, base: &str,
        lost: &mut Vec<Lost>,
    ) -> Found<()> {
        let part = Lost::new(change, target_path, group);
        let back: Vec<&Reordering> = orders.iter().filter(|order| order.covers(group)).collect();
        for order in &back {
            let lines: Vec<WorkLine> = group.added.iter().filter(|line| order.lines.iter().any(|moved| moved.number == line.number)).cloned().collect();
            if !lines.is_empty() {
                lost.push(Lost { lines, order: Some((*order).clone()), ..part.clone() });
            }
        }
        if target_path == Some(&change.path) && self.is_left_out(group, &change.path, segment, &texts.alignment)? {
            let is_deletion = group.added.is_empty();
            let lines = if is_deletion { group.removed.clone() } else { group.added.clone() };
            lost.push(Lost { lines, is_deletion, is_left_out: true, ..part });
            return Ok(());
        }
        for mut item in missing(&part, texts) {
            item.lines.retain(|line| !back.iter().any(|order| order.lines.iter().any(|moved| moved.key == line.key)));
            if item.lines.is_empty() {
                continue;
            }
            if !item.is_deletion && item.verdict.is_none() {
                if let Some((path, found)) = self.find_elsewhere(item.keys(), base, target_path)? {
                    // Short lines only count together with a neighbour that moved as well.
                    let all: Vec<&WorkLine> = group.added.iter().filter(|line| line.is_significant).collect();
                    let is_found = |place: Option<usize>| place.and_then(|place| all.get(place)).is_some_and(|line| found.contains(&line.key));
                    item.lines.retain(|line| {
                        if found.contains(&line.key) {
                            return false;
                        }
                        let place = all.iter().position(|other| other.number == line.number).filter(|_| !is_distinctive(&line.key));
                        !place.is_some_and(|place| is_found(place.checked_sub(1)) || is_found(Some(place + 1)))
                    });
                    item.novel.retain(|key| !found.contains(key));
                    (item.found_in, item.most_was_found) = (Some(path), true);
                }
            }
            if !item.lines.is_empty() {
                lost.push(item);
            }
        }
        Ok(())
    }

    /// Whether a merge left out a change to blank lines or lone brackets. Without a merge nobody can tell that from what a
    /// formatter does, and a formatter does not write the exact old text either.
    pub fn is_left_out(&self, group: &ChangeGroup, path: &str, segment: &Segment, now: &Alignment) -> Found<bool> {
        let Some(merge) = segment.merge().filter(|merge| merge.is_merge() && group.is_silent() && now.is_untouched_by(group)) else { return Ok(false) };
        Ok(Alignment::new(&self.hunks(&segment.tip, &merge.oid, path)?).is_untouched_by(group))
    }

    pub fn patches(&self, base: &str, tip: &str, changes: &[&RawChange]) -> Found<HashMap<String, DiffFile>> {
        let mut patches = HashMap::new();
        if changes.is_empty() {
            return Ok(patches);
        }
        let groups = changes.iter().map(|change| [Some(change.path.as_str()), change.old_path.as_deref()].into_iter().flatten().collect()).collect();
        for file in self.git.diff_of_groups(base, tip, &["-U3", "-M"], Some(groups))? {
            patches.entry(file.path.clone()).or_insert(file);
        }
        Ok(patches)
    }

    fn alignments(&self, tip: &str, changes: &[&RawChange], target_paths: &HashMap<String, String>) -> Found<HashMap<String, Alignment>> {
        let mut result: HashMap<String, Alignment> = HashMap::new();
        let is_in_place = |change: &&&RawChange| {
            let entry = self.target_tree.get(&change.path);
            target_paths.get(&change.path) == Some(&change.path) && entry.is_some_and(|entry| entry.mode.get(..3) == change.new_mode.get(..3))
        };
        let same_place: Vec<String> = changes.iter().filter(is_in_place).map(|change| change.path.clone()).collect();
        for file in self.wide.diff(tip, &self.target.oid, &EXACT, Some(&same_place))? {
            let alignment = if file.is_binary { Alignment::no_file() } else { Alignment::new(&file.hunks) };
            result.insert(file.path, alignment);
        }
        // No difference at all means that everything lines up.
        for path in same_place {
            result.entry(path).or_default();
        }
        for change in changes {
            let moved = target_paths.get(&change.path).filter(|moved| **moved != change.path);
            if let Some(oid) = moved.and_then(|path| self.target_oid(path)) {
                result.insert(change.path.clone(), Alignment::new(&blob_hunks(&self.git, &change.new_oid, oid)?));
            }
        }
        Ok(result)
    }

    /// True when the target has the text somewhere in the file, whatever the place.
    pub fn target_has(&self, lost: &Lost) -> Found<bool> {
        let Some(oid) = lost.target_path.as_ref().and_then(|path| self.target_oid(path)) else { return Ok(false) };
        Ok(self.text(oid)?.is_some_and(|text| lost.lines.iter().all(|line| text.count_wrapped(&line.key) > 0)))
    }
}

/// True when none of the new lines says anything.
pub fn is_silent(hunks: &[DiffHunk]) -> bool {
    !added_lines(hunks).any(|text| is_significant(&canonical::line(text.as_bytes())))
}

pub fn added_lines(hunks: &[DiffHunk]) -> impl Iterator<Item = &str> {
    hunks.iter().flat_map(|hunk| &hunk.lines).filter(|line| line.kind == LineKind::Addition).map(|line| line.text.as_str())
}

impl Pending {
    pub fn found(change: &RawChange) -> Pending {
        Pending { result: ChangeResult::new(&change.path, ChangeKind::Text, LandedStatus::Landed), lost: Vec::new(), hunk: None }
    }

    pub fn whole(kind: ChangeKind, change: &RawChange, lost: Vec<Lost>) -> Pending {
        let mut result = ChangeResult::new(&change.path, kind, LandedStatus::Missing);
        result.header = whole_file_header(kind, change);
        result.keys = BTreeSet::from([format!("{}\0{}\0{}", kind.word(), change.path, change.new_oid)]);
        Pending { result, lost, hunk: None }
    }

    pub fn of_hunk(change: &RawChange, hunk: &DiffHunk, lost: Vec<Lost>) -> Pending {
        let only_removes = hunk.additions() == 0;
        let kind = if change.is_added() { ChangeKind::NewFile } else if only_removes { ChangeKind::DeletedLines } else { ChangeKind::Text };
        let mut result = ChangeResult::new(&change.path, kind, if lost.is_empty() { LandedStatus::Landed } else { LandedStatus::Missing });
        if lost.is_empty() {
            return Pending { result, lost, hunk: Some(hunk.clone()) };
        }
        let numbers = |is_deletion: bool| -> HashSet<usize> {
            lost.iter().filter(|part| part.is_deletion == is_deletion).flat_map(|part| part.block()).map(|line| line.number).collect()
        };
        let (added, removed) = (numbers(false), numbers(true));
        let lines = hunk.lines.iter().filter_map(|line| {
            let (kind, is_missing) = match line.kind {
                LineKind::NoNewline => return None,
                LineKind::Context => (LandedLineKind::Context, false),
                LineKind::Addition => (LandedLineKind::Added, line.new_number.is_some_and(|number| added.contains(&number))),
                LineKind::Deletion => (LandedLineKind::Removed, line.old_number.is_some_and(|number| removed.contains(&number))),
            };
            Some(LandedLine { kind, text: line.text.clone(), is_missing })
        });
        let mut lines: Vec<LandedLine> = lines.collect();
        // The old line that stands in the place of a new one is part of the same loss.
        let mut groups: BTreeMap<usize, Vec<&Lost>> = BTreeMap::new();
        for part in &lost {
            groups.entry(part.group.position).or_default().push(part);
        }
        for parts in groups.values() {
            let is_only_deletion = parts.iter().all(|part| part.is_deletion);
            result.count += parts.iter().filter(|part| is_only_deletion || !part.is_deletion).map(|part| part.block().len()).sum::<usize>();
        }
        if lines.len() > SHOWN_LINES {
            // Keep the part that matters in view.
            let first = lines.iter().position(|line| line.is_missing).unwrap_or(0).saturating_sub(3);
            let all = lines.len();
            lines = lines.into_iter().skip(first).take(SHOWN_LINES).collect();
            result.omitted_lines = all - lines.len();
        }
        result.lines = lines;
        result.header = hunk.header.clone();
        let named = |part: &Lost, key: &[u8]| format!("{}{}\0{}", if part.is_deletion { "-" } else { "+" }, change.path, String::from_utf8_lossy(key));
        result.keys = lost.iter().flat_map(|part| part.keys().map(|key| named(part, key))).collect();
        Pending { result, lost, hunk: Some(hunk.clone()) }
    }
}

fn whole_file_header(kind: ChangeKind, change: &RawChange) -> String {
    let rights = |mode: &str| mode.get(mode.len().saturating_sub(3)..).unwrap_or(mode).to_string();
    match kind {
        ChangeKind::Rename => format!("renamed from {}", change.old_path.as_deref().unwrap_or("?")),
        ChangeKind::Mode if change.is_added() => format!("permissions {}", rights(&change.new_mode)),
        ChangeKind::Mode => format!("permissions {} to {}", rights(&change.old_mode), rights(&change.new_mode)),
        ChangeKind::DeletedFile => "file deleted".into(),
        ChangeKind::Binary if change.is_added() => "new binary or very large file".into(),
        ChangeKind::Binary => "binary or very large file changed".into(),
        ChangeKind::Submodule if change.is_deleted() => "submodule removed".into(),
        ChangeKind::Submodule => format!("submodule at {}", super::reader::short(&change.new_oid)),
        _ => "new empty file".into(),
    }
}

/// What is not there of one block. Without a common history only the text itself can tell. So a line has to stand there as a
/// whole, or its neighbours have to hold the rest.
fn missing(part: &Lost, texts: &FileTexts) -> Vec<Lost> {
    let group = &part.group;
    let count = |text: &Option<Arc<CanonicalFile>>, key: &[u8]| text.as_ref().map(|text| text.count_wrapped(key));
    let before = |key: &[u8]| count(&texts.before, key).unwrap_or(0);
    let tip = |key: &[u8]| count(&texts.tip, key).unwrap_or(1);
    let now = |key: &[u8]| count(&texts.target, key).unwrap_or(0);
    let mut result = Vec::new();

    let added: Vec<&WorkLine> = group.added.iter().filter(|line| line.is_significant).collect();
    let words: HashSet<&Vec<u8>> = added.iter().map(|line| &line.key).collect();
    // The work arrived when the target has fewer of the old lines, too.
    let is_gone = |line: &&WorkLine| line.is_significant && !words.contains(&line.key) && tip(&line.key) < before(&line.key);
    let gone: Vec<&WorkLine> = group.removed.iter().filter(is_gone).collect();
    if !gone.is_empty() && texts.target.is_some() {
        let mut still_there: Vec<WorkLine> = gone.iter().filter(|line| now(&line.key) > tip(&line.key)).map(|line| (*line).clone()).collect();
        if added.is_empty() {
            if still_there.len() * 2 < gone.len() {
                still_there.clear();
            }
        } else {
            // Next to the new lines they stand where they stood before.
            let around = texts.alignment.new_text(group.position, group.position + group.added.len());
            let around: HashSet<Vec<u8>> = around.map(|text| canonical::line(text.as_bytes())).collect();
            still_there.retain(|line| around.contains(&line.key));
        }
        if !still_there.is_empty() {
            let is_weak = !texts.target_is_before && !still_there.iter().any(|line| is_distinctive(&line.key));
            result.push(Lost { lines: still_there, is_deletion: true, is_weak, ..part.clone() });
        }
    }

    let mut open: Vec<WorkLine> = added.iter().filter(|line| texts.alignment.is_lost(line.number)).map(|line| (*line).clone()).collect();
    if open.is_empty() {
        return result;
    }
    let target_text = texts.alignment.target_text_at(&open);
    let mut altered = Vec::new();
    open.retain(|line| match is_there(line, texts) {
        Some(is_same) => {
            if !is_same {
                altered.push(line.clone());
            }
            false
        }
        None => true,
    });
    if !altered.is_empty() {
        let verdict = Verdict { status: Some(LandedStatus::ChangedLater), reason: "These lines are there with other punctuation.".into(), ..Verdict::default() };
        result.push(Lost { lines: altered, verdict: Some(verdict), ..part.clone() });
    }
    if open.is_empty() {
        return result;
    }
    let novel: HashSet<Vec<u8>> = open.iter().map(|line| &line.key).filter(|key| before(key) == 0).cloned().collect();
    let all_novel = words.iter().filter(|key| before(key) == 0).count();
    result.push(Lost {
        most_was_found: all_novel > 0 && (all_novel - novel.len()) * 2 >= all_novel,
        is_old_text: open.iter().all(|line| tip(&line.key) <= before(&line.key)),
        target_text,
        novel,
        lines: open,
        ..part.clone()
    });
    result
}

/// The same text with other spacing or line breaks, or further up or down. It has to be there at least as often as in the
/// work, and it must not have been there before. False means that only its punctuation is another one.
fn is_there(line: &WorkLine, texts: &FileTexts) -> Option<bool> {
    let (tip, target) = (texts.tip.as_ref()?, texts.target.as_ref()?);
    let index = tip.index_of(line.number)?;
    let letters = canonical::letters(line.text.as_bytes());
    let mut result = None;
    for (own, other) in tip.same(&(index..=index), target, 1000) {
        let text = tip.text(&own);
        let count = tip.places_of(text).len();
        let before = texts.before.as_ref().map_or(0, |before| before.places_of(text).len());
        if count <= before || target.places_of(text).len() < count {
            continue;
        }
        let is_wrapped = own.end() > own.start() || other.end() > other.start();
        if !(is_wrapped || is_import(&line.text) || is_same_place(tip, index, target, *other.start())) {
            continue;
        }
        if target.has_letters(&letters, &other, is_wrapped) {
            return Some(true);
        }
        result = Some(false);
    }
    result
}

/// Leaves out lines whose text is there with other line breaks.
pub fn without_rewrapped(open: Vec<WorkLine>, all: &[WorkLine], is_there: impl Fn(&[u8]) -> bool) -> Vec<WorkLine> {
    let joined = |lines: &[WorkLine]| lines.iter().flat_map(|line| line.key.iter().copied()).collect::<Vec<u8>>();
    let mut result = open.clone();
    for run in runs(&open, all) {
        let text = joined(&run);
        if text.len() >= 8 && is_there(&text) {
            result.retain(|line| !run.iter().any(|other| other.number == line.number));
        }
    }
    // A short piece of a longer statement only means something together with its neighbours.
    result.retain(|line| {
        let place = all.iter().position(|other| other.number == line.number).filter(|_| !is_distinctive(&line.key));
        !place.is_some_and(|place| {
            let text = joined(&all[place.saturating_sub(1)..(place + 2).min(all.len())]);
            text.len() >= 12 && is_there(&text)
        })
    });
    result
}

/// Lines that follow each other, with the brackets between them.
fn runs(open: &[WorkLine], all: &[WorkLine]) -> Vec<Vec<WorkLine>> {
    let wanted: HashSet<usize> = open.iter().map(|line| line.number).collect();
    let (mut result, mut current) = (Vec::new(), Vec::new());
    for line in all {
        if wanted.contains(&line.number) || (!line.is_significant && !current.is_empty()) {
            current.push(line.clone());
        } else if !current.is_empty() {
            result.push(std::mem::take(&mut current));
        }
    }
    if !current.is_empty() {
        result.push(current);
    }
    result
}
