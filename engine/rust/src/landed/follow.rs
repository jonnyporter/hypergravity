//! Follows one line or one file from commit to commit.
//!
//! Every line keeps its place through all that changes around it. So nobody has to guess which text is the same one: a line
//! is there, or one commit took it out, and only that commit needs an explanation. Text that only looks the same plays no
//! part.

use super::canonical::{self, is_distinctive, CanonicalFile};
use super::reader::{Found, RawChange, EXACT};
use super::route::{is_same_place, Edit, LineMap, NewLine, Step};
use super::run::{LandedRun, NewLines};
use super::segment::{Commit, WorkLine};
use super::wording::is_import;
use crate::git::diff::{DiffFile, DiffHunk, LineKind};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::Arc;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum ItemKind {
    /// A line has to be there.
    #[default]
    Line,
    /// An old line must not come back to its place.
    OldLine,
    /// The file has these permissions, has this content, is there at all, or is not there.
    Mode,
    Content,
    Presence,
    Absence,
}

/// One thing that the work did to a file, and where to look for it.
#[derive(Debug, Clone, Default)]
pub struct Item {
    pub kind: ItemKind,
    pub path: String,
    /// The line as the work wrote it, or the old one.
    pub line: WorkLine,
    /// The work took the line from another place in the same file.
    pub is_moved: bool,
    /// How the old lines with the same words were written, when the work only changed the spacing.
    pub old_texts: HashSet<String>,
    /// The lines of the file that hold it, more than one when it was wrapped. For an old line the ones above and below its
    /// place.
    pub numbers: Vec<usize>,
    /// The permissions, or the name of the content.
    pub value: String,
    /// Tells it from everything else that the work did.
    pub id: String,
    /// The letters of the line as the work wrote it, and as it is now.
    pub written: Vec<u8>,
    pub letters: Vec<u8>,
    /// Who wrote the same words with other punctuation.
    pub altered: Option<Commit>,
}

impl Item {
    pub fn line(path: &str, line: &WorkLine) -> Item {
        let letters = canonical::letters(line.text.as_bytes());
        Item {
            path: path.to_string(),
            line: line.clone(),
            numbers: vec![line.number],
            id: format!("+{path}\0{}", line.number),
            written: letters.clone(),
            letters,
            ..Item::default()
        }
    }

    pub fn old_line(path: &str, line: &WorkLine, edges: [usize; 2]) -> Item {
        let id = format!("-{path}\0{}", line.number);
        Item { kind: ItemKind::OldLine, path: path.to_string(), line: line.clone(), numbers: edges.to_vec(), id, ..Item::default() }
    }

    pub fn file(kind: ItemKind, path: &str, value: &str) -> Item {
        Item { kind, path: path.to_string(), value: value.to_string(), ..Item::default() }
    }

    fn edges(&self) -> [usize; 2] {
        [self.numbers[0], self.numbers[1]]
    }

    /// The line after somebody wrote it again.
    fn is_now(&mut self, letters: &[u8], is_same: bool, commit: &Commit) {
        self.letters = if is_same { self.written.clone() } else { letters.to_vec() };
        self.altered = if is_same { None } else { Some(commit.clone()) };
    }

    /// Whether a file is again as the work left it.
    fn is_right_after(&self, file: &DiffFile) -> bool {
        match self.kind {
            ItemKind::Mode => file.new_mode() == Some(&self.value),
            ItemKind::Content => !file.is_deleted_file() && file.new_blob == self.value,
            ItemKind::Presence => file.is_new_file(),
            ItemKind::Absence => file.is_deleted_file(),
            ItemKind::Line | ItemKind::OldLine => false,
        }
    }
}

/// Something that a step took away.
#[derive(Debug, Clone)]
pub struct Gone {
    /// What it was before that.
    pub item: Item,
    pub edit: Arc<Edit>,
    /// Where the old line is now.
    pub number: Option<usize>,
    /// Where the file is.
    pub path: String,
    /// Where following it began, and what it was there.
    pub start: String,
    pub first: Item,
}

#[derive(Debug, Clone)]
pub enum Outcome {
    There(Box<Item>),
    Gone(Box<Gone>),
}

/// The number of each line of one kind, with its text.
pub fn texts(kind: LineKind, hunks: &[DiffHunk]) -> BTreeMap<usize, &str> {
    let lines = hunks.iter().flat_map(|hunk| &hunk.lines).filter(|line| line.kind == kind);
    lines.filter_map(|line| Some((if kind == LineKind::Addition { line.new_number } else { line.old_number }?, line.text.as_str()))).collect()
}

fn numbers_between(key: &[u8], kind: LineKind, edges: [usize; 2], hunks: &[DiffHunk]) -> Vec<usize> {
    let inside = texts(kind, hunks).into_iter().filter(|(number, _)| edges[0] < *number && *number < edges[1]);
    inside.filter(|(_, text)| canonical::line(text.as_bytes()) == key).map(|(number, _)| number).collect()
}

/// Where the lines of a file under a new name are.
struct Renamed {
    raw: RawChange,
    hunks: Arc<Vec<DiffHunk>>,
}

impl LandedRun {
    pub fn follow(&self, first: &Item, start: &str, end: &str) -> Found<Outcome> {
        let mut item = first.clone();
        let mut gone: Option<Box<Gone>> = None;
        let mut edits = self.edits(&item.path, start, end)?;
        let mut index = 0;
        while let Some(edit) = edits.get(index).cloned() {
            index += 1;
            if let Some(lost) = &gone {
                // Somebody may have put it right later.
                match item.kind {
                    ItemKind::Line => {
                        if let Some(back) = self.put_back(lost, &item.path, &edit)? {
                            (item, gone) = (back, None);
                        }
                    }
                    ItemKind::OldLine => {
                        let is_out = edit.file.is_deleted_file() || !numbers_between(&item.line.key, LineKind::Deletion, item.edges(), &edit.file.hunks).is_empty();
                        item.numbers = edit.map.edges(item.edges()).to_vec();
                        if is_out {
                            gone = None;
                        }
                    }
                    _ => {
                        if item.is_right_after(&edit.file) {
                            gone = None;
                        }
                    }
                }
                continue;
            }
            let (next, number) = self.pass(&item, &edit)?;
            let lose = |path: &str| {
                Some(Box::new(Gone { item: item.clone(), edit: edit.clone(), number, path: path.to_string(), start: start.to_string(), first: first.clone() }))
            };
            let Some(next) = next else {
                gone = lose(&item.path);
                continue;
            };
            if number.is_some() {
                gone = lose(&next.path);
            }
            if next.path != item.path {
                edits = self.edits(&next.path, start, end)?;
                edits.retain(|other| other.position > edit.position);
                index = 0;
            }
            item = next;
        }
        Ok(gone.map_or(Outcome::There(Box::new(item)), Outcome::Gone))
    }

    fn put_back(&self, lost: &Gone, path: &str, edit: &Edit) -> Found<Option<Item>> {
        if edit.file.is_deleted_file() {
            return Ok(None);
        }
        let (Some(old), Some(new)) = (self.text(&lost.edit.file.old_blob)?, self.text(&edit.file.new_blob)?) else { return Ok(None) };
        self.find_line(&lost.item, &old, &new, path, &edit.file.hunks, edit)
    }

    fn rename_by(&self, path: &str, step: &Step) -> Found<Option<Renamed>> {
        let Some(raw) = self.renamed(path, step)? else { return Ok(None) };
        let hunks = self.hunks_of(&raw.old_oid, &raw.new_oid)?;
        Ok(Some(Renamed { raw, hunks }))
    }

    /// The item after one step. Nothing when the step took it away. A number means that an old line is back there.
    fn pass(&self, item: &Item, edit: &Edit) -> Found<(Option<Item>, Option<usize>)> {
        let file = &edit.file;
        let mut next = item.clone();
        let kept = |is_kept: bool, next: Item| Ok((Some(next).filter(|_| is_kept), None));
        match item.kind {
            ItemKind::Absence => kept(!file.is_new_file(), next),
            ItemKind::Mode | ItemKind::Content | ItemKind::Presence => {
                if file.is_deleted_file() {
                    let Some(raw) = self.renamed(&item.path, &edit.step)? else { return Ok((None, None)) };
                    next.path = raw.path;
                    let is_kept = match item.kind {
                        ItemKind::Content => raw.new_oid == item.value,
                        ItemKind::Mode => raw.new_mode == item.value,
                        _ => true,
                    };
                    return kept(is_kept, next);
                }
                match (item.kind, file.changed_modes()) {
                    (ItemKind::Mode, Some((_, new))) => kept(new == item.value, next),
                    (ItemKind::Content, _) if file.has_blobs() => kept(file.new_blob == item.value, next),
                    _ => kept(true, next),
                }
            }
            ItemKind::OldLine => {
                let renamed = if file.is_deleted_file() { self.rename_by(&item.path, &edit.step)? } else { None };
                let hunks = match &renamed {
                    Some(renamed) => {
                        next.path = renamed.raw.path.clone();
                        &*renamed.hunks
                    }
                    None if file.is_deleted_file() => {
                        next.numbers = vec![0, 1];
                        return kept(true, next);
                    }
                    None => &file.hunks,
                };
                next.numbers = LineMap::new(hunks).edges(item.edges()).to_vec();
                for number in numbers_between(&item.line.key, LineKind::Addition, next.edges(), hunks) {
                    if !self.is_their_own(number, &next.path, &item.line.key, &edit.step)? {
                        return Ok((Some(next), Some(number)));
                    }
                }
                kept(true, next)
            }
            ItemKind::Line => {
                if let Some(numbers) = edit.map.places(&item.numbers).filter(|_| !file.is_binary) {
                    next.numbers = numbers;
                    if next.numbers.len() == 1 {
                        return kept(true, next);
                    }
                    // Something new can stand between the lines of a wrapped one.
                    if let (Some(old), Some(new)) = (self.text(&file.old_blob)?, self.text(&file.new_blob)?) {
                        if let (Some(before), Some(after)) = (old.range_of(&item.numbers), new.range_of(&next.numbers)) {
                            if old.text(&before) == new.text(&after) {
                                return kept(true, next);
                            }
                        }
                    }
                }
                Ok((self.moved(item, edit)?, None))
            }
        }
    }

    /// Whether another side of a merge wrote a line with the same words itself, as part of something new.
    fn is_their_own(&self, number: usize, path: &str, key: &[u8], step: &Step) -> Found<bool> {
        for side in &step.others {
            let Some(there) = LineMap::new(&self.hunks(side, &step.oid, path)?).reversed().place(number) else { continue };
            for base in self.merge_bases(&step.from, side)? {
                let hunks = self.hunks(&base, side, path)?;
                if LineMap::new(&hunks).reversed().place(there).is_some() {
                    return Ok(false);
                }
                // The old line in new clothes is still the old line.
                let own = hunks.iter().find(|hunk| hunk.lines.iter().any(|line| line.kind == LineKind::Addition && line.new_number == Some(there)));
                let is_old = |hunk: &DiffHunk| hunk.lines.iter().any(|line| line.kind == LineKind::Deletion && canonical::line(line.text.as_bytes()) == key);
                if own.is_some_and(is_old) {
                    return Ok(false);
                }
            }
            return Ok(true);
        }
        Ok(false)
    }

    // The same line in another place

    /// A line after a step that took it from its place: further up or down, with other line breaks, or in another file.
    fn moved(&self, item: &Item, edit: &Edit) -> Found<Option<Item>> {
        let file = &edit.file;
        let Some(old) = self.text(&file.old_blob)? else { return Ok(None) };
        if file.is_deleted_file() {
            if let Some(Renamed { raw, hunks }) = self.rename_by(&item.path, &edit.step)? {
                if let Some(numbers) = LineMap::new(&hunks).places(&item.numbers) {
                    return Ok(Some(Item { path: raw.path, numbers, ..item.clone() }));
                }
                if let Some(new) = self.text(&raw.new_oid)? {
                    if let Some(found) = self.find_line(item, &old, &new, &raw.path, &hunks, edit)? {
                        return Ok(Some(found));
                    }
                }
            }
        } else if let Some(new) = self.text(&file.new_blob)? {
            if let Some(found) = self.find_line(item, &old, &new, &item.path, &file.hunks, edit)? {
                return Ok(Some(found));
            }
        }
        self.in_other_file(item, &old, edit)
    }

    /// Takes a new line for an item, unless another one has it already.
    fn claim(&self, step: &Step, path: &str, number: usize, item: &Item, is_final: bool) -> bool {
        let key = format!("{}\0{path}\0{number}", step.oid);
        let mut cache = self.cache();
        let is_free = cache.claims.get(&key).is_none_or(|owner| *owner == item.id);
        if is_free && is_final {
            cache.claims.insert(key, item.id.clone());
        }
        is_free
    }

    /// Where a line of the old text stands among the new lines of a step.
    fn find_line(&self, item: &Item, old: &CanonicalFile, new: &CanonicalFile, path: &str, hunks: &[DiffHunk], edit: &Edit) -> Found<Option<Item>> {
        let Some(range) = old.range_of(&item.numbers) else { return Ok(None) };
        let (added, step) = (texts(LineKind::Addition, hunks), &edit.step);
        for (own, other) in old.same(&range, new, 1000) {
            let lines = &new.lines[other.clone()];
            if !lines.iter().any(|line| line.is_significant && added.contains_key(&line.number)) {
                continue;
            }
            let mut next = Item { path: path.to_string(), numbers: lines.iter().map(|line| line.number).collect(), ..item.clone() };
            let is_wrapped = own.end() > own.start() || lines.len() > 1;
            next.is_now(new.letters(&other), new.has_letters(&item.written, &other, is_wrapped), &edit.commit);
            if is_wrapped {
                return Ok(Some(next));
            }

            let number = lines[0].number;
            if !self.claim(step, path, number, item, false) {
                continue;
            }
            // The work only changed the spacing, and the old one is back.
            if added.get(&number).is_some_and(|text| *text != item.line.text && item.old_texts.contains(*text)) {
                continue;
            }
            let (from, to) = (*range.start(), *other.start());
            if !is_same_place(old, from, new, to) {
                continue;
            }
            // What another side of a merge has written is not this line, unless it says the same in the same place.
            let mut is_new = true;
            for side in &step.others {
                is_new = is_new && texts(LineKind::Addition, &self.hunks(side, &step.oid, path)?).contains_key(&number);
            }
            if !is_new {
                let key = old.key(from);
                if new.count(key) < old.count(key) || !(is_import(&item.line.text) || old.heading(from) == new.heading(to)) {
                    continue;
                }
                // The other side can still have it where the work took it from.
                if item.is_moved && !self.is_their_own(number, path, key, step)? {
                    continue;
                }
            }
            self.claim(step, path, number, item, true);
            return Ok(Some(next));
        }
        Ok(None)
    }

    fn in_other_file(&self, item: &Item, old: &CanonicalFile, edit: &Edit) -> Found<Option<Item>> {
        let [number] = item.numbers[..] else { return Ok(None) };
        let Some(index) = old.index_of(number) else { return Ok(None) };
        let ((above, below), key) = (old.neighbours(index), old.key(index));
        for line in self.new_lines(&edit.step)?.get(key).into_iter().flatten().filter(|line| line.path != item.path) {
            let is_block = (above.is_some() && above == line.above.as_deref()) || (below.is_some() && below == line.below.as_deref());
            if !(is_block || is_distinctive(key)) || !self.claim(&edit.step, &line.path, line.number, item, true) {
                continue;
            }
            let mut next = Item { path: line.path.clone(), numbers: vec![line.number], ..item.clone() };
            next.is_now(&line.letters, line.letters == item.written, &edit.commit);
            return Ok(Some(next));
        }
        Ok(None)
    }

    /// Everything that a step wrote and that none of its sides had, by its text.
    fn new_lines(&self, step: &Step) -> Found<Arc<NewLines>> {
        self.cached(|cache| &mut cache.new_lines, format!("{} {}", step.oid, step.from), || {
            let mut paths: BTreeSet<String> = BTreeSet::new();
            let changes = self.raw_changes(&step.from, &step.oid)?;
            paths.extend(changes.iter().filter(|change| !change.is_deleted() && !change.is_submodule()).map(|change| change.path.clone()));
            for side in &step.others {
                if !paths.is_empty() {
                    let theirs = self.raw_changes(side, &step.oid)?;
                    let theirs: HashSet<&str> = theirs.iter().filter(|change| !change.is_deleted()).map(|change| change.path.as_str()).collect();
                    paths.retain(|path| theirs.contains(path.as_str()));
                }
            }
            let mut result: HashMap<Vec<u8>, Vec<NewLine>> = HashMap::new();
            if paths.is_empty() || paths.len() > 1000 {
                return Ok(Arc::new(result));
            }
            let paths: Vec<String> = paths.into_iter().collect();
            let mut own = self.git.diff(&step.from, &step.oid, &EXACT, Some(&paths))?;
            own.sort_by(|one, other| one.path.cmp(&other.path));
            let mut theirs: Vec<HashMap<String, HashSet<usize>>> = Vec::new();
            for side in &step.others {
                let files = self.git.diff(side, &step.oid, &EXACT, Some(&paths))?;
                theirs.push(files.iter().map(|file| (file.path.clone(), texts(LineKind::Addition, &file.hunks).into_keys().collect())).collect());
            }
            for file in &own {
                let is_new = |number: &usize| theirs.iter().all(|files| files.get(&file.path).is_some_and(|numbers| numbers.contains(number)));
                let text = CanonicalFile::of_lines(texts(LineKind::Addition, &file.hunks).into_iter().filter(|(number, _)| is_new(number)));
                for index in (0..text.lines.len()).filter(|index| text.lines[*index].is_significant) {
                    let (above, below) = text.neighbours(index);
                    result.entry(text.key(index).to_vec()).or_default().push(NewLine {
                        path: file.path.clone(),
                        number: text.lines[index].number,
                        above: above.map(<[u8]>::to_vec),
                        below: below.map(<[u8]>::to_vec),
                        letters: text.letters(&(index..=index)).to_vec(),
                    });
                }
            }
            Ok(Arc::new(result))
        })
    }

    // What the other sides of a merge knew

    /// What became of something on the other sides of a merge that does not have it. Nothing when one of them never knew it.
    pub fn other_side(&self, gone: &Gone) -> Found<Option<Outcome>> {
        let step = &gone.edit.step;
        let members = self.members(&gone.start, &step.oid)?;
        let (mut kept, mut is_unknown) = (None, false);
        for side in &step.others {
            let mut outcome = None;
            if members.contains(side) {
                outcome = Some(self.follow(&gone.first, &gone.start, side)?);
            } else {
                for base in self.merge_bases(&step.from, side)? {
                    if let Some(item) = self.trace(&gone.item, &step.from, &base)? {
                        outcome = Some(self.follow(&item, &base, side)?);
                        break;
                    }
                }
                // It can have the same from somewhere else, for example as a copy of the commit.
                if outcome.is_none() && self.has_same(&gone.item, side, &step.from)? {
                    outcome = Some(Outcome::There(Box::new(gone.item.clone())));
                }
            }
            match outcome {
                Some(Outcome::Gone(_)) => return Ok(outcome),
                Some(Outcome::There(item)) => kept = Some(item),
                None => is_unknown = true,
            }
        }
        Ok(if is_unknown { None } else { kept.map(Outcome::There) })
    }

    /// Whether another commit has the same in the same place, wherever it got it.
    pub fn has_same(&self, item: &Item, side: &str, own: &str) -> Found<bool> {
        let changes = self.raw_changes(own, side)?;
        let change = changes.iter().find(|change| change.path == item.path);
        if item.kind == ItemKind::Absence {
            return Ok(change.is_none());
        }
        if change.is_some_and(RawChange::is_deleted) {
            return Ok(false);
        }
        // Two different files without a line that differs: one of them is no text, and has no lines either.
        let are_there = |hunks: &[DiffHunk]| !hunks.is_empty() && LineMap::new(hunks).places(&item.numbers).is_some();
        let Some(change) = change else {
            // The file can have another name there. Its lines can still be in their place.
            let Some(other) = changes.iter().find(|change| change.old_path.as_ref() == Some(&item.path)) else { return Ok(item.kind != ItemKind::OldLine) };
            return Ok(item.kind == ItemKind::Line && (other.old_oid == other.new_oid || are_there(&self.hunks_of(&other.old_oid, &other.new_oid)?)));
        };
        Ok(match item.kind {
            ItemKind::OldLine | ItemKind::Absence => false,
            ItemKind::Presence => true,
            ItemKind::Mode => change.new_mode == item.value,
            ItemKind::Content => change.new_oid == item.value,
            ItemKind::Line => change.old_oid == change.new_oid || are_there(&self.hunks(own, side, &item.path)?),
        })
    }

    /// The same thing in an older commit, when it was there already.
    pub fn trace(&self, item: &Item, newer: &str, older: &str) -> Found<Option<Item>> {
        let changes = self.raw_changes(older, newer)?;
        if item.kind == ItemKind::Absence {
            let was_there = changes.iter().any(|change| (change.path == item.path && change.is_deleted()) || change.old_path.as_ref() == Some(&item.path));
            return Ok(Some(item.clone()).filter(|_| !was_there));
        }
        let Some(change) = changes.iter().find(|change| change.path == item.path && !change.is_deleted()) else { return Ok(Some(item.clone())) };
        if change.is_added() {
            return Ok(None);
        }
        let mut result = Item { path: change.old_path.as_ref().unwrap_or(&change.path).clone(), ..item.clone() };
        let is_same_text = change.old_oid == change.new_oid;
        let is_there = match item.kind {
            ItemKind::Absence => false,
            ItemKind::Presence => true,
            ItemKind::Mode => change.old_mode == item.value,
            ItemKind::Content => change.old_oid == item.value,
            ItemKind::OldLine => {
                let hunks = if is_same_text { Arc::default() } else { self.hunks_of(&change.old_oid, &change.new_oid)? };
                let edges = LineMap::new(&hunks).reversed().edges(item.edges());
                result.numbers = edges.to_vec();
                let is_inside = |number: &usize| edges[0] < *number && *number < edges[1];
                !self.text(&change.old_oid)?.is_some_and(|text| text.numbers_of(&item.line.key).iter().any(is_inside))
            }
            ItemKind::Line if is_same_text => true,
            ItemKind::Line => {
                let hunks = self.hunks_of(&change.old_oid, &change.new_oid)?;
                match self.trace_line(item, change, &hunks)? {
                    Some(numbers) => {
                        result.numbers = numbers;
                        true
                    }
                    None => false,
                }
            }
        };
        Ok(Some(result).filter(|_| is_there))
    }

    fn trace_line(&self, item: &Item, change: &RawChange, hunks: &[DiffHunk]) -> Found<Option<Vec<usize>>> {
        if hunks.is_empty() {
            return Ok(None);
        }
        if let Some(numbers) = LineMap::new(hunks).reversed().places(&item.numbers) {
            return Ok(Some(numbers));
        }
        // It can have had other line breaks, or another place, but not the one that the work took it from.
        if item.is_moved {
            return Ok(None);
        }
        let (Some(new), Some(old)) = (self.text(&change.new_oid)?, self.text(&change.old_oid)?) else { return Ok(None) };
        let Some(range) = new.range_of(&item.numbers) else { return Ok(None) };
        let taken = texts(LineKind::Deletion, hunks);
        for (own, other) in new.same(&range, &old, 1000) {
            let lines = &old.lines[other.clone()];
            if !lines.iter().any(|line| line.is_significant && taken.contains_key(&line.number)) {
                continue;
            }
            if own.start() == own.end() && lines.len() == 1 {
                // A spacing edit belongs to both sides only if both wrote that spelling.
                if !item.old_texts.is_empty() && taken.get(&lines[0].number) != Some(&item.line.text.as_str()) {
                    continue;
                }
                if !is_same_place(&new, *range.start(), &old, *other.start()) {
                    continue;
                }
            }
            return Ok(Some(lines.iter().map(|line| line.number).collect()));
        }
        Ok(None)
    }
}
