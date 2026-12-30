//! What became of work that the target contains. Everything is followed from the commit where the work ended.

use super::canonical;
use super::compare::{is_silent, Lost, Pending};
use super::follow::{Gone, Item, ItemKind, Outcome};
use super::model::{ChangeKind, LandedStatus};
use super::order::Reordering;
use super::reader::{Found, RawChange, EXACT};
use super::reasons::Reason;
use super::route::{LineCount, LineMap};
use super::run::LandedRun;
use super::segment::{Alignment, ChangeGroup, Commit, Segment, WorkLine};
use super::verdict::Verdict;
use crate::git::diff::{DiffHunk, LineKind};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

enum Standing {
    /// Where it stands when its way to the target begins, and in which commit.
    At(Box<Item>, String),
    /// The work changed it again itself, and what it made of it is looked at there.
    ChangedAgain,
    /// The target did not have it when the folder took the target in, so it did not get there at that time.
    NotHeld,
}

struct Placed {
    item: Item,
    /// The commit in which it stands there.
    place: String,
    is_open: bool,
}

struct Block<'a> {
    change: &'a RawChange,
    hunk: DiffHunk,
    groups: Vec<(ChangeGroup, Vec<Placed>)>,
}

impl LandedRun {
    fn standing(&self, item: Item, segment: &Segment) -> Found<Standing> {
        let mut kept = None;
        if let Some(last) = &segment.last {
            match self.follow(&item, &segment.tip, last)? {
                Outcome::There(mut item) => {
                    (item.written, item.altered) = (item.letters.clone(), None);
                    if segment.start() == last {
                        return Ok(Standing::At(item, last.clone()));
                    }
                    kept = Some((item, last));
                }
                // The folder can also have taken in that somebody else had dropped it.
                Outcome::Gone(gone) => {
                    if self.is_own_doing(*gone, segment)? || self.has_same(&item, last, &segment.tip)? {
                        return Ok(Standing::ChangedAgain);
                    }
                }
            }
        }
        let Some(held) = &segment.held_by else { return Ok(Standing::At(Box::new(item), segment.tip.clone())) };
        let Some(before) = self.trace(&item, &segment.tip, held)? else { return Ok(Standing::NotHeld) };
        if let Some((kept, last)) = kept {
            if self.are_two(&before, &kept, held, last)? {
                return Ok(Standing::NotHeld);
            }
        }
        Ok(Standing::At(Box::new(before), held.clone()))
    }

    /// Whether the target wrote the same words in another place, and the folder kept both: then its own line got there with
    /// the folder.
    fn are_two(&self, theirs: &Item, own: &Item, held: &str, last: &str) -> Found<bool> {
        if own.kind != ItemKind::Line || theirs.path != own.path {
            return Ok(false);
        }
        let places = LineMap::new(&self.hunks(held, last, &own.path)?).places(&theirs.numbers);
        Ok(places.is_some_and(|places| !places.iter().any(|place| own.numbers.contains(place))))
    }

    /// Whether the work itself took something out later. A merge only carries on what one of its sides had done before.
    fn is_own_doing(&self, mut gone: Gone, segment: &Segment) -> Found<bool> {
        for _ in 0..20 {
            if gone.edit.step.others.is_empty() {
                break;
            }
            let Some(Outcome::Gone(before)) = self.other_side(&gone)? else { break };
            gone = *before;
        }
        Ok(segment.later.contains(&gone.edit.step.oid))
    }

    /// The same for what is not about lines.
    fn follow_whole(&self, kind: ChangeKind, mut item: Item, change: &RawChange, segment: &Segment) -> Found<Vec<Pending>> {
        item.id = format!("{}\0{}", kind.word(), change.path);
        let Standing::At(now, place) = self.standing(item, segment)? else { return Ok(vec![]) };
        if segment.held_by.is_some() {
            self.cache().held_paths.insert(change.path.clone());
        }
        let Outcome::Gone(gone) = self.follow(&now, &place, &self.target.oid)? else { return Ok(vec![Pending::found(change)]) };
        let lost = Lost::whole(change, self.there(&change.path), kind);
        let reasons = self.reasons(vec![*gone], &lost, segment, 0)?;
        Ok(reasons.into_iter().map(|reason| Pending::whole(kind, change, vec![Lost { verdict: Some(reason.verdict), ..lost.clone() }])).collect())
    }

    pub fn follow_all(&self, changes: &[&RawChange], segment: &Segment, base: &str) -> Found<Vec<Pending>> {
        let start = segment.start();
        let (mut pending, mut texts): (Vec<Pending>, Vec<&RawChange>) = (Vec::new(), Vec::new());
        for change in changes {
            if self.follow_file(change, segment, base, &mut pending)? {
                texts.push(change);
            }
        }

        let mut uncounted: BTreeMap<String, LineCount> = BTreeMap::new();
        let mut blocks: Vec<Block> = Vec::new();
        let patches = self.patches(base, &segment.tip, &texts)?;
        for change in &texts {
            let Some(patch) = patches.get(&change.path) else { continue };
            if patch.is_binary {
                pending.extend(self.follow_whole(ChangeKind::Binary, Item::file(ItemKind::Content, &change.path, &change.new_oid), change, segment)?);
                continue;
            }
            if change.is_added() && is_silent(&patch.hunks) {
                pending.extend(self.follow_whole(ChangeKind::NewFile, Item::file(ItemKind::Presence, &change.path, ""), change, segment)?);
                continue;
            }
            let removed = patch.hunks.iter().flat_map(|hunk| &hunk.lines).filter(|line| line.kind == LineKind::Deletion);
            let taken: HashSet<Vec<u8>> = removed.map(|line| canonical::line(line.text.as_bytes())).collect();
            for hunk in &patch.hunks {
                let mut groups = Vec::new();
                for group in ChangeGroup::split(hunk) {
                    let items = self.place_group(&group, change, &taken, segment, uncounted.entry(change.path.clone()).or_default())?;
                    groups.push((group, items));
                }
                blocks.push(Block { change, hunk: hunk.clone(), groups });
            }
        }

        // Most lines are where they were. Only the others have to be followed.
        let now = self.mark_open(&mut blocks, start)?;
        let open = blocks.iter().flat_map(|block| &block.groups).flat_map(|(_, items)| items).filter(|placed| placed.is_open);
        let mut followed: BTreeSet<String> = open.map(|placed| placed.item.path.clone()).collect();
        self.cache().followed = followed.clone();
        let mut orders = Vec::new();
        for (path, order) in self.reorderings(&texts, &patches)? {
            if let Some(oid) = self.target_oid(&path) {
                if self.text(oid)?.is_some_and(|there| order.is_there(&there)) {
                    continue;
                }
            }
            // The target can acquire the move later, when the copy lands. Only follow it twice if it was already there at
            // take-in.
            if let Some(held) = &segment.held_by {
                if !self.file(&path, held)?.is_some_and(|before| order.is_there(&before)) {
                    continue;
                }
            }
            followed.insert(path.clone());
            orders.push((path, order));
        }
        self.cache().followed = followed;
        let mut undone: HashMap<String, Vec<(Reordering, Verdict)>> = HashMap::new();
        for (path, order) in orders {
            if let Some(verdict) = self.undone(&order, &path, start, &self.target.oid, segment, 0)? {
                undone.entry(path).or_default().push((order, verdict));
            }
        }

        let mut found: Vec<Vec<Lost>> = Vec::new();
        for block in &blocks {
            self.git.check_time()?;
            let path = &block.change.path;
            let undone = undone.get(path).map(Vec::as_slice).unwrap_or_default();
            let mut lost = Vec::new();
            for (group, items) in &block.groups {
                let part = Lost::new(block.change, self.there(path), group);
                if let Some(whole) = self.silent_loss(&part, segment, now.get(path))? {
                    lost.push(whole);
                    continue;
                }
                self.follow_group(&part, items, undone, segment, uncounted.entry(path.clone()).or_default(), &mut lost)?;
            }
            found.push(lost);
        }
        // A line that was moved and stands where it was before is one line that is missing, not two.
        let mut missing: HashSet<(&str, Vec<u8>)> = HashSet::new();
        for (block, lost) in blocks.iter().zip(&found) {
            for part in lost.iter().filter(|part| !part.is_deletion && !part.is_left_out) {
                missing.extend(part.keys().map(|key| (block.change.path.as_str(), key.clone())));
            }
        }
        for (block, mut lost) in blocks.iter().zip(found) {
            for part in lost.iter_mut().filter(|part| part.is_deletion && !part.is_left_out) {
                part.lines.retain(|line| !missing.contains(&(block.change.path.as_str(), line.key.clone())));
            }
            lost.retain(|part| !part.lines.is_empty());
            pending.push(Pending::of_hunk(block.change, &block.hunk, lost));
        }
        self.cache().uncounted.insert(segment.tip.clone(), uncounted);
        Ok(pending)
    }

    /// Follows what a change did to the file as a whole. True when its lines have to be looked at as well.
    fn follow_file(&self, change: &RawChange, segment: &Segment, base: &str, pending: &mut Vec<Pending>) -> Found<bool> {
        let (start, path) = (segment.start(), change.path.as_str());
        let entry = self.target_tree.get(path);
        let content = Item::file(ItemKind::Content, path, &change.new_oid);
        if change.is_deleted() {
            let other = if entry.is_none() { self.other_name(change, base, start)? } else { None };
            if let Some(verdict) = other {
                let lost = Lost { verdict: Some(verdict), ..Lost::whole(change, None, ChangeKind::DeletedFile) };
                pending.push(Pending::whole(ChangeKind::DeletedFile, change, vec![lost]));
            } else {
                let kind = if change.is_submodule() { ChangeKind::Submodule } else { ChangeKind::DeletedFile };
                pending.extend(self.follow_whole(kind, Item::file(ItemKind::Absence, path, ""), change, segment)?);
            }
            return Ok(false);
        }
        if change.is_submodule() {
            pending.extend(self.follow_whole(ChangeKind::Submodule, content, change, segment)?);
            return Ok(false);
        }
        let is_same = change.new_oid == change.old_oid;
        if change.old_mode != change.new_mode && (is_same || entry.is_some_and(|entry| entry.mode != change.new_mode)) {
            pending.extend(self.follow_whole(ChangeKind::Mode, Item::file(ItemKind::Mode, path, &change.new_mode), change, segment)?);
        }
        // When both sides renamed the file, absence of the old name alone does not mean the target took this copy's name.
        if let (Some(old), Some(held)) = (&change.old_path, &segment.held_by) {
            if !self.raw_changes(base, held)?.iter().any(|other| other.old_path.as_ref() == Some(old) && other.path == path) {
                return Ok(!is_same);
            }
        }
        if let Some(old) = change.old_path.as_ref().filter(|old| self.target_tree.contains_key(*old)) {
            pending.extend(self.follow_whole(ChangeKind::Rename, Item::file(ItemKind::Absence, old, ""), change, segment)?);
        }
        if entry.is_some_and(|entry| entry.oid == change.new_oid) && start == segment.tip {
            pending.push(Pending::found(change));
            return Ok(false);
        }
        if is_same {
            let presence = Item::file(ItemKind::Presence, path, "");
            if entry.is_none() {
                let kind = if change.is_renamed() { ChangeKind::Rename } else { ChangeKind::Mode };
                pending.extend(self.follow_whole(kind, presence, change, segment)?);
            } else if segment.held_by.is_some() && matches!(self.standing(presence, segment)?, Standing::At(..)) {
                self.cache().held_paths.insert(change.path.clone());
            }
            return Ok(false);
        }
        // A file that became a link, or the other way round, cannot be compared by lines.
        if change.is_other_kind() {
            pending.extend(self.follow_whole(ChangeKind::Binary, content, change, segment)?);
            return Ok(false);
        }
        Ok(true)
    }

    /// Where the lines of one block stand when their way to the target begins. The others are counted.
    fn place_group(
        &self, group: &ChangeGroup, change: &RawChange, taken: &HashSet<Vec<u8>>, segment: &Segment, uncounted: &mut LineCount,
    ) -> Found<Vec<Placed>> {
        let (mut items, mut missed, mut changed_again) = (Vec::new(), LineCount::default(), 0);
        for line in group.added.iter().filter(|line| line.is_significant) {
            let old_texts: HashSet<String> = group.removed.iter().filter(|old| old.key == line.key).map(|old| old.text.clone()).collect();
            let item = Item { is_moved: old_texts.is_empty() && taken.contains(&line.key), old_texts, ..Item::line(&change.path, line) };
            match self.standing(item, segment)? {
                Standing::At(item, place) => items.push(Placed { item: *item, place, is_open: true }),
                Standing::ChangedAgain => changed_again += 1,
                Standing::NotHeld => missed.added += 1,
            }
        }
        for line in group.removed.iter().filter(|line| line.is_significant && !group.added.iter().any(|new| new.key == line.key)) {
            let edges = [group.position - 1, group.position + group.added.len()];
            match self.standing(Item::old_line(&change.path, line, edges), segment)? {
                Standing::At(item, place) => items.push(Placed { item: *item, place, is_open: true }),
                Standing::ChangedAgain => {}
                Standing::NotHeld => missed.removed += 1,
            }
        }
        if items.is_empty() && changed_again == 0 && missed != LineCount::default() {
            // Blank lines and lone brackets go with their block.
            missed = LineCount { added: group.added.len(), removed: group.removed.len() };
        }
        // In overlapping ranges a moved addition can be counted twice, but it cannot cancel a deletion from a different group.
        let removed_again = if segment.held_by.is_none() { changed_again } else { changed_again.min(group.removed.len() - missed.removed) };
        *uncounted += missed + LineCount { added: changed_again, removed: removed_again };
        if segment.held_by.is_some() && !items.is_empty() {
            self.cache().held_paths.insert(change.path.clone());
        }
        Ok(items)
    }

    /// Finds the lines that are not where they were, and gives how each file lines up with the target.
    fn mark_open(&self, blocks: &mut [Block], start: &str) -> Found<HashMap<String, Alignment>> {
        let mut paths: BTreeSet<String> = blocks.iter().map(|block| block.change.path.clone()).collect();
        paths.extend(blocks.iter().flat_map(|block| &block.groups).flat_map(|(_, items)| items).map(|placed| placed.item.path.clone()));
        let now = self.alignments_from(start, &paths)?;
        paths.retain(|path| !now.contains_key(path));
        let renamed = self.renamed_alignments(start, &paths)?;
        let is_open = |item: &Item| match now.get(&item.path).or(renamed.get(&item.path)) {
            None => true,
            Some(place) if item.kind == ItemKind::Line => item.numbers.iter().any(|number| place.is_lost(*number)),
            Some(place) => place.is_whole || place.adds(&item.line.key),
        };
        for placed in blocks.iter_mut().flat_map(|block| &mut block.groups).flat_map(|(_, items)| items) {
            placed.is_open = if placed.place == start { is_open(&placed.item) } else { !self.has_same(&placed.item, &self.target.oid, &placed.place)? };
        }
        Ok(now)
    }

    /// A change to blank lines or lone brackets that a merge did not take over.
    fn silent_loss(&self, part: &Lost, segment: &Segment, now: Option<&Alignment>) -> Found<Option<Lost>> {
        let (group, path) = (&part.group, part.change.path.as_str());
        let Some(now) = now.filter(|now| segment.start() == segment.tip && group.is_silent() && now.is_untouched_by(group)) else { return Ok(None) };
        let mut verdict = None;
        if !self.is_left_out(group, path, segment, now)? {
            let Some(merge) = self.merge_that_undid(group, path, segment)? else { return Ok(None) };
            verdict = Some(Verdict::new(LandedStatus::Missing, format!("Merge {} put the old text back there.", merge.title()), &merge));
        }
        let is_deletion = group.added.is_empty();
        let lines = if is_deletion { group.removed.clone() } else { group.added.clone() };
        Ok(Some(Lost { is_deletion, is_left_out: true, lines, verdict, ..part.clone() }))
    }

    fn follow_group(
        &self, part: &Lost, items: &[Placed], undone: &[(Reordering, Verdict)], segment: &Segment, uncounted: &mut LineCount, lost: &mut Vec<Lost>,
    ) -> Found<()> {
        let mut add = |lines: Vec<WorkLine>, is_deletion: bool, verdict: &Verdict| {
            if !lines.is_empty() {
                lost.push(Lost { lines, is_deletion, verdict: Some(verdict.clone()), ..part.clone() });
            }
        };
        let back: Vec<&(Reordering, Verdict)> = undone.iter().filter(|(order, _)| order.covers(&part.group)).collect();
        for (order, verdict) in &back {
            let lines = part.group.added.iter().filter(|line| order.lines.iter().any(|moved| moved.number == line.number));
            add(lines.cloned().collect(), false, verdict);
        }
        let is_moved_back = |item: &Item| back.iter().flat_map(|(order, _)| &order.lines).any(|moved| match item.kind {
            ItemKind::Line => moved.number == item.line.number,
            _ => moved.key == item.line.key,
        });
        let mut gone: Vec<Gone> = Vec::new();
        let mut altered: BTreeMap<String, (Commit, Vec<Item>)> = BTreeMap::new();
        for placed in items.iter().filter(|placed| placed.is_open && !is_moved_back(&placed.item)) {
            match self.follow(&placed.item, &placed.place, &self.target.oid)? {
                Outcome::Gone(entry) => {
                    if segment.last.is_none() && !segment.later.is_empty() && self.is_own_doing((*entry).clone(), segment)? {
                        if placed.item.kind == ItemKind::Line {
                            *uncounted += LineCount { added: 1, removed: 1 };
                        }
                    } else {
                        gone.push(*entry);
                    }
                }
                Outcome::There(now) => {
                    if let Some(commit) = now.altered.clone() {
                        altered.entry(commit.oid.clone()).or_insert_with(|| (commit, Vec::new())).1.push(*now);
                    }
                }
            }
        }
        let mut wanted: Vec<Item> = gone.iter().map(|entry| entry.item.clone()).collect();
        let mut reasons = if gone.is_empty() { Vec::new() } else { self.reasons(gone, part, segment, 0)? };
        for (commit, items) in altered.into_values() {
            let who = if commit.is_merge() { "Merge" } else { "Commit" };
            let reason = format!("{who} {} wrote these lines with other punctuation.", commit.title());
            let ids = items.iter().map(|item| item.id.clone()).collect();
            reasons.push(Reason { ids, verdict: Verdict::new(LandedStatus::ChangedLater, reason, &commit) });
            wanted.extend(items);
        }
        for reason in reasons {
            for is_deletion in [false, true] {
                let own = wanted.iter().filter(|item| reason.ids.contains(&item.id) && (item.kind == ItemKind::OldLine) == is_deletion);
                add(own.map(|item| item.line.clone()).collect(), is_deletion, &reason.verdict);
            }
        }
        Ok(())
    }

    /// A later merge that has the exact old text again where only blank lines or lone brackets had changed. What an ordinary
    /// commit does to these is not worth a word.
    fn merge_that_undid(&self, group: &ChangeGroup, path: &str, segment: &Segment) -> Found<Option<Commit>> {
        for edit in self.edits(path, &segment.tip, &self.target.oid)? {
            if !Alignment::new(&self.hunks(&segment.tip, &edit.step.oid, path)?).is_untouched_by(group) {
                continue;
            }
            let members = self.members(&segment.tip, &edit.step.oid)?;
            let is_ordinary = edit.step.others.is_empty() || edit.step.others.iter().any(|side| members.contains(side));
            return Ok(Some(edit.commit.clone()).filter(|_| !is_ordinary));
        }
        Ok(None)
    }

    /// How the end of the work lines up with the target now. Files that the target does not have are left out.
    fn alignments_from(&self, start: &str, paths: &BTreeSet<String>) -> Found<HashMap<String, Alignment>> {
        let there: Vec<String> = paths.iter().filter(|path| self.target_tree.contains_key(*path)).cloned().collect();
        let mut result: HashMap<String, Alignment> = there.iter().map(|path| (path.clone(), Alignment::default())).collect();
        // A file that became a link is there twice, once as deleted.
        for file in self.wide.diff(start, &self.target.oid, &EXACT, Some(&there))? {
            let is_other = file.is_binary || file.is_deleted_file() || file.is_new_file();
            let alignment = if is_other { Alignment::no_file() } else { Alignment::new(&file.hunks) };
            result.insert(file.path, alignment);
        }
        Ok(result)
    }

    /// The same for files that have another name in the target.
    fn renamed_alignments(&self, start: &str, paths: &BTreeSet<String>) -> Found<HashMap<String, Alignment>> {
        let mut result = HashMap::new();
        if paths.is_empty() {
            return Ok(result);
        }
        for change in self.raw_changes(start, &self.target.oid)?.iter() {
            let Some(old) = change.old_path.as_ref().filter(|old| paths.contains(*old)) else { continue };
            let alignment = if change.old_oid == change.new_oid {
                Alignment::default()
            } else {
                let hunks = self.hunks_of(&change.old_oid, &change.new_oid)?;
                if hunks.is_empty() { Alignment::no_file() } else { Alignment::new(&hunks) }
            };
            result.insert(old.clone(), alignment);
        }
        Ok(result)
    }

    /// A merge can keep a file that the work deleted under the name that the other side gave it.
    fn other_name(&self, change: &RawChange, base: &str, start: &str) -> Found<Option<Verdict>> {
        let is_renamed = |other: &&RawChange| other.old_path.as_ref() == Some(&change.path);
        let other = self.raw_changes(base, &self.target.oid)?.iter().find(is_renamed).map(|change| change.path.clone());
        let Some(other) = other else { return Ok(None) };
        if self.blob(&other, start)?.is_some() {
            return Ok(None);
        }
        let mut end = self.target.oid.clone();
        for _ in 0..20 {
            let Some(edit) = self.edits(&other, start, &end)?.into_iter().find(|edit| edit.file.is_new_file()) else { return Ok(None) };
            let members = self.members(start, &edit.step.oid)?;
            let mut inner = None;
            for side in &edit.step.others {
                if self.blob(&other, side)?.is_none() {
                    continue;
                }
                if members.contains(side) {
                    inner = Some(side.clone());
                    break;
                }
                for base in self.merge_bases(&edit.step.from, side)? {
                    if self.raw_changes(&base, side)?.iter().filter(is_renamed).any(|change| change.path == other) {
                        let reason = format!("Merge {} kept this file as {other}.", edit.commit.title());
                        return Ok(Some(Verdict::new(LandedStatus::Missing, reason, &edit.commit)));
                    }
                }
            }
            let Some(inner) = inner else { return Ok(None) };
            end = inner;
        }
        Ok(None)
    }
}
