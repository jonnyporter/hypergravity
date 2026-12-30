//! When both sides of a merge changed the same place, somebody has to decide what stands there. After that the lines of one
//! side are gone for one of two reasons: both wishes were written into one version, or the other side was taken and these
//! lines were forgotten. Only text that neither side had can be an answer to both.

use super::canonical::{self, is_significant, CanonicalFile};
use super::compare::Lost;
use super::reader::Found;
use super::run::LandedRun;
use super::segment::{Commit, WorkLine};
use super::wording::pieces;
use crate::git::diff::{DiffHunk, LineKind};
use std::collections::{BTreeSet, HashSet};
use std::ops::Range;
use std::sync::Arc;

/// What a merge did with lines that one of its sides had and that are not in its result, by the numbers of the lines.
#[derive(Debug, Default)]
pub struct Decision {
    /// Nothing in the new text answers to these.
    pub dropped: HashSet<usize>,
    /// The new text may be about these, or it may not.
    pub doubtful: HashSet<usize>,
}

/// Where a line in the result comes from.
enum Origin {
    Theirs,
    Old,
    New,
}

/// Lines by their words.
type Words = HashSet<String>;

/// Where lines were taken out, and what stands there now.
struct Place {
    removed: HashSet<Vec<u8>>,
    /// The numbers of the lines that were taken out.
    range: Range<usize>,
    /// The lines of this side that are gone.
    gone: Vec<Words>,
    /// The lines that no side had.
    new: Vec<Words>,
    /// What each side has here, whether or not the merge kept it.
    mine: Words,
    theirs: Words,
    /// True when something here is exactly as the other side has it.
    keeps_theirs: bool,
}

#[derive(Clone, Copy, PartialEq)]
enum Fate {
    Rewritten,
    Doubtful,
    Dropped,
    Silent,
}

impl Place {
    fn new(hunk: &DiffHunk, own: &[DiffHunk], others: &[DiffHunk], origin: impl Fn(&[u8]) -> Origin) -> Place {
        let words = |kind: LineKind, hunks: &[DiffHunk]| -> Vec<(Vec<u8>, Words)> {
            let near = hunks.iter().filter(|other| are_near(other, hunk));
            near.flat_map(|hunk| telling_lines(kind, [hunk])).map(|(text, key)| (key, pieces(text))).collect()
        };
        let gone: Vec<Words> = words(LineKind::Deletion, own).into_iter().map(|(_, words)| words).collect();
        let mut place = Place {
            removed: telling_lines(LineKind::Deletion, [hunk]).into_iter().map(|(_, key)| key).collect(),
            range: hunk.old_start..hunk.old_start + hunk.old_count,
            mine: gone.iter().flatten().cloned().collect(),
            gone,
            new: Vec::new(),
            theirs: words(LineKind::Deletion, others).into_iter().flat_map(|(_, words)| words).collect(),
            keeps_theirs: false,
        };
        for (key, words) in words(LineKind::Addition, own) {
            match origin(&key) {
                Origin::Theirs => {
                    place.theirs.extend(words);
                    place.keeps_theirs = true;
                }
                Origin::Old => {}
                Origin::New => place.new.push(words),
            }
        }
        place
    }

    fn fate_of(&self, line: &WorkLine) -> Fate {
        if self.new.is_empty() {
            return Fate::Dropped;
        }
        let words = pieces(&line.text);
        if words.is_empty() {
            return Fate::Silent;
        }
        // What only the other side said here. New text with these words is that side's, with something added.
        let foreign: Words = self.theirs.difference(&self.mine).cloned().collect();
        let common = |one: &Words, other: &Words| one.intersection(other).count();
        // Both sides had to give way to something else.
        let mut is_doubtful = !self.keeps_theirs && self.new.iter().all(|text| text.is_disjoint(&foreign));
        for text in &self.new {
            // A new line first of all answers to the line that it has the most in common with. What is left of it can answer
            // to others.
            let shared = common(&words, text);
            let none = Words::new();
            let closest = self.gone.iter().rev().max_by_key(|gone| common(gone, text)).unwrap_or(&none);
            let is_closest = shared == common(closest, text);
            let own: Words = words.iter().filter(|word| !self.theirs.contains(*word) && (is_closest || !closest.contains(*word))).cloned().collect();
            let answered = common(&own, text);
            if answered > 0 && answered * 2 >= own.len() {
                return Fate::Rewritten;
            }
            if !is_closest {
                continue;
            }
            let is_similar = shared * 2 >= words.len();
            if is_similar && text.is_disjoint(&foreign) {
                return Fate::Rewritten;
            }
            is_doubtful |= answered > 0 || (own.is_empty() && is_similar);
        }
        if is_doubtful { Fate::Doubtful } else { Fate::Dropped }
    }
}

/// True when two changes with the same result are no more than a few lines apart there.
fn are_near(first: &DiffHunk, second: &DiffHunk) -> bool {
    let range = |hunk: &DiffHunk| {
        if hunk.new_count == 0 { (hunk.new_start, hunk.new_start) } else { (hunk.new_start - 1, hunk.new_start - 1 + hunk.new_count) }
    };
    let (a, b) = (range(first), range(second));
    a.0 <= b.1 + 3 && b.0 <= a.1 + 3
}

/// The lines of one kind that say something, with their keys.
pub fn telling_lines<'a>(kind: LineKind, hunks: impl IntoIterator<Item = &'a DiffHunk>) -> Vec<(&'a str, Vec<u8>)> {
    let lines = hunks.into_iter().flat_map(|hunk| &hunk.lines).filter(|line| line.kind == kind);
    lines.map(|line| (line.text.as_str(), canonical::line(line.text.as_bytes()))).filter(|(_, key)| is_significant(key)).collect()
}

/// The hunks that take out one of these lines.
pub fn hunks_removing<'a>(hunks: &'a [DiffHunk], keys: &HashSet<Vec<u8>>) -> Vec<&'a DiffHunk> {
    let removes = |hunk: &&DiffHunk| hunk.lines.iter().any(|line| line.kind == LineKind::Deletion && keys.contains(&canonical::line(line.text.as_bytes())));
    let exact: Vec<&DiffHunk> = hunks.iter().filter(removes).collect();
    if exact.is_empty() { hunks.iter().filter(|hunk| removes_rewrapped(keys, std::slice::from_ref(hunk))).collect() } else { exact }
}

/// The same as removing these lines, when one side has them on one line and the other side has them wrapped.
pub fn removes_rewrapped(keys: &HashSet<Vec<u8>>, hunks: &[DiffHunk]) -> bool {
    let text = |kind: LineKind| {
        let lines = hunks.iter().flat_map(|hunk| &hunk.lines).filter(|line| line.kind == kind);
        CanonicalFile::of_lines(lines.enumerate().map(|(index, line)| (index + 1, line.text.as_str())))
    };
    let (removed, added) = (text(LineKind::Deletion), text(LineKind::Addition));
    keys.iter().any(|key| removed.count_wrapped(key) > added.count_wrapped(key))
}

fn fates<'a>(lines: Vec<(&'a WorkLine, Option<&'a Place>)>) -> Decision {
    let mut result = Decision::default();
    let (mut last, mut waiting) = (Fate::Silent, Vec::new());
    let mut note = |numbers: &[usize], fate: Fate| match fate {
        Fate::Dropped => result.dropped.extend(numbers),
        Fate::Rewritten => {}
        Fate::Doubtful | Fate::Silent => result.doubtful.extend(numbers),
    };
    let mut lines = lines;
    lines.sort_by_key(|(line, _)| line.number);
    for (line, place) in lines {
        let fate = place.map_or(Fate::Dropped, |place| place.fate_of(line));
        // A line such as "else:" says nothing by itself. It goes with the line before it, or else with the one after it.
        if fate == Fate::Silent {
            if last == Fate::Silent { waiting.push(line.number) } else { note(&[line.number], last) }
            continue;
        }
        waiting.push(line.number);
        note(&waiting, fate);
        last = fate;
        waiting.clear();
    }
    note(&waiting, Fate::Silent);
    // Where some lines were forgotten, those that are not certain belong to them more likely than not.
    if !result.dropped.is_empty() {
        let doubtful = std::mem::take(&mut result.doubtful);
        result.dropped.extend(doubtful);
    }
    result
}

impl LandedRun {
    /// Nothing when the merge did not take these lines out of any of the files where they can be.
    pub fn decision_on_lost(&self, merge: &Commit, lost: &Lost, known: Option<&str>) -> Found<Option<Decision>> {
        let keys = lost.telling_keys();
        let paths: BTreeSet<&str> = [known, Some(lost.change.path.as_str()), lost.target_path.as_deref()].into_iter().flatten().collect();
        for path in paths {
            let mut own = None;
            for parent in &merge.parents {
                if self.has_any(&keys, path, parent)? {
                    own = Some(parent);
                    break;
                }
            }
            let Some(own) = own else { continue };
            let hunks = self.hunks(own, &merge.oid, path)?;
            let places = self.places(&hunks_removing(&hunks, &keys), &hunks, merge, own, path, path)?;
            let Some(first) = places.first() else { continue };
            let place = |line: &WorkLine| places.iter().find(|place| place.removed.contains(&line.key)).unwrap_or(first);
            return Ok(Some(fates(lost.lines.iter().map(|line| (line, Some(place(line)))).collect())));
        }
        Ok(None)
    }

    /// The same for lines whose place is known, each with its number on its own side.
    pub fn decision(&self, merge: &Commit, own: &str, lines: &[(&WorkLine, usize)], hunks: &[DiffHunk], path: &str, old_path: &str) -> Found<Decision> {
        let places = self.places(&hunks.iter().collect::<Vec<_>>(), hunks, merge, own, path, old_path)?;
        Ok(fates(lines.iter().map(|(line, at)| (*line, places.iter().find(|place| place.range.contains(at)))).collect()))
    }

    fn places(&self, wanted: &[&DiffHunk], hunks: &[DiffHunk], merge: &Commit, own: &str, path: &str, old_path: &str) -> Found<Vec<Place>> {
        let (mut theirs, mut others): (Vec<Arc<CanonicalFile>>, Vec<DiffHunk>) = (Vec::new(), Vec::new());
        // Old text that is back is an answer to nobody.
        let mut old: Vec<Arc<CanonicalFile>> = self.file(old_path, own)?.into_iter().collect();
        for parent in merge.parents.iter().filter(|parent| *parent != own) {
            let mut text = self.file(path, parent)?;
            let rename = match text {
                Some(_) => None,
                None => self.raw_changes(parent, &merge.oid)?.iter().find(|change| change.path == path && change.is_renamed()).cloned(),
            };
            if let Some(rename) = rename {
                // The merge may keep our new name but the other side's text.
                text = self.text(&rename.old_oid)?;
                others.extend_from_slice(&self.hunks_of(&rename.old_oid, &rename.new_oid)?);
            } else {
                if text.is_none() {
                    text = self.file(old_path, parent)?;
                }
                others.extend_from_slice(&self.hunks(parent, &merge.oid, path)?);
            }
            theirs.extend(text);
            if let Some(start) = self.merge_base(own, parent)? {
                old.extend(self.file(old_path, &start)?);
            }
        }
        let origin = |key: &[u8]| {
            let is_in = |texts: &[Arc<CanonicalFile>]| texts.iter().any(|text| text.count_wrapped(key) > 0);
            if is_in(&theirs) {
                Origin::Theirs
            } else if is_in(&old) {
                Origin::Old
            } else {
                Origin::New
            }
        };
        Ok(wanted.iter().map(|hunk| Place::new(hunk, hunks, &others, origin)).collect())
    }
}
