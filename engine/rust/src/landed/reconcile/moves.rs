//! Counts each lost line once. A line that the work moved is an added and a removed one, and both can be gone. The same
//! change can also be named twice when two looks found it.

use super::history::Checked;
use super::text::{canonical, is_significant, letters, Text};
use super::Look;
use crate::git::diff::{DiffHunk, DiffLine, LineKind};
use crate::landed::model::{Arrival, ChangeKind, LandedFinding, LandedLine, LandedLineKind, Stretch};
use regex::Regex;
use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::ops::Range;
use std::sync::LazyLock;

/// What makes two lines the same line in two places.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub enum MoveKey {
    Significant(Vec<u8>),
    /// Blank lines and lone brackets, exactly as they are.
    Silent(String),
}

impl MoveKey {
    /// With its commas and quotes, so that an edit such as `(1)` to `(1,)` is not taken for another `(1)`.
    fn of(text: &str) -> MoveKey {
        if is_significant(&canonical(text)) { MoveKey::Significant(letters(text)) } else { MoveKey::Silent(text.to_string()) }
    }

    /// Without them, for lines that stand next to each other, so that an edit in place is no move.
    fn in_place(text: &str) -> MoveKey {
        let key = canonical(text);
        if is_significant(&key) { MoveKey::Significant(key) } else { MoveKey::Silent(text.to_string()) }
    }
}

type Counts = HashMap<MoveKey, usize>;

fn take(counts: &mut Counts, key: &MoveKey) -> bool {
    match counts.get_mut(key) {
        Some(left) if *left > 0 => {
            *left -= 1;
            true
        }
        _ => false,
    }
}

fn add(counts: &mut Counts, key: MoveKey, count: usize) {
    *counts.entry(key).or_default() += count;
}

/// The lines that a finding is about.
#[derive(Debug, Clone, Default)]
pub struct FindingLines {
    added: Counts,
    /// Without those that stand for a removed line next to them.
    moved_here: Counts,
    removed: Counts,
    /// The same by their numbers, when all of them are known.
    added_at: Option<HashMap<usize, MoveKey>>,
    removed_at: Option<HashMap<usize, MoveKey>>,
}

impl FindingLines {
    fn read(lines: &[LandedLine], header: &str, is_complete: bool) -> FindingLines {
        let ranges = hunk_ranges(header).filter(|_| is_complete);
        let (mut old, mut new) = ranges.as_ref().map_or((0, 0), |(old, new)| (old.start, new.start));
        let at = || ranges.as_ref().map(|_| HashMap::new());
        let mut found = FindingLines { added_at: at(), removed_at: at(), ..Default::default() };
        for group in lines.split_inclusive(|line| line.kind == LandedLineKind::Context) {
            let mut answered = Counts::new();
            for line in group.iter().filter(|line| line.kind == LandedLineKind::Removed) {
                add(&mut answered, MoveKey::in_place(&line.text), 1);
            }
            for line in group {
                let number = match line.kind {
                    LandedLineKind::Context => {
                        (old, new) = (old + 1, new + 1);
                        continue;
                    }
                    LandedLineKind::Removed => &mut old,
                    LandedLineKind::Added => &mut new,
                };
                if line.is_missing {
                    let key = MoveKey::of(&line.text);
                    let (counts, places) = match line.kind {
                        LandedLineKind::Removed => (&mut found.removed, &mut found.removed_at),
                        _ => (&mut found.added, &mut found.added_at),
                    };
                    add(counts, key.clone(), 1);
                    if let Some(places) = places {
                        places.insert(*number, key.clone());
                    }
                    if line.kind == LandedLineKind::Added && !take(&mut answered, &MoveKey::in_place(&line.text)) {
                        add(&mut found.moved_here, key, 1);
                    }
                }
                *number += 1;
            }
        }
        found
    }
}

/// The lines before and after, as a header such as `@@ -1,2 +3,4 @@` gives them. An empty place counts as one line.
fn hunk_ranges(header: &str) -> Option<(Range<usize>, Range<usize>)> {
    static HEADER: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^@@ -([0-9]+)(?:,([0-9]+))? \+([0-9]+)(?:,([0-9]+))? @@").unwrap());
    let found = HEADER.captures(header)?;
    let number = |index: usize| found.get(index)?.as_str().parse::<usize>().ok();
    let range = |start: usize, count: Option<usize>| start..start + count.unwrap_or(1).max(1);
    Some((range(number(1)?, number(2)), range(number(3)?, number(4))))
}

fn overlap(first: &Range<usize>, second: &Range<usize>) -> bool {
    first.start < second.end && second.start < first.end
}

/// The numbers of some lines, from the first to the last one. Nothing when there are none.
type Lines = Option<Range<usize>>;

fn span(numbers: impl Iterator<Item = usize>) -> Lines {
    numbers.fold(None, |span, number| Some(span.map_or(number..number + 1, |span: Range<usize>| span.start.min(number)..span.end.max(number + 1))))
}

/// The lines that a change removed, or that stand in its place.
fn old_range(hunk: &DiffHunk) -> Lines {
    let removed = hunk.lines.iter().filter(|line| line.kind == LineKind::Deletion).filter_map(|line| line.old_number);
    span(removed).or((hunk.old_count > 0).then(|| hunk.old_start..hunk.old_start + hunk.old_count))
}

fn new_range(hunk: &DiffHunk) -> Lines {
    let added = hunk.lines.iter().filter(|line| line.kind == LineKind::Addition).filter_map(|line| line.new_number);
    span(added).or((hunk.new_count > 0).then(|| hunk.new_start..hunk.new_start + hunk.new_count))
}

/// The lines that a finding changes, without those around them. Nothing when it does not say where it is.
fn changed_ranges(finding: &LandedFinding) -> Option<(Lines, Lines)> {
    let (old, new) = hunk_ranges(&finding.header)?;
    if finding.omitted_lines > 0 || finding.lines.is_empty() {
        return Some((Some(old), Some(new)));
    }
    let (mut at_old, mut at_new) = (old.start, new.start);
    let (mut removed, mut added) = (Vec::new(), Vec::new());
    for line in &finding.lines {
        match line.kind {
            LandedLineKind::Context => (at_old, at_new) = (at_old + 1, at_new + 1),
            LandedLineKind::Removed => {
                removed.push(at_old);
                at_old += 1;
            }
            LandedLineKind::Added => {
                added.push(at_new);
                at_new += 1;
            }
        }
    }
    Some((span(removed.into_iter()), span(added.into_iter())))
}

fn overlaps(finding: &LandedFinding, hunk: &DiffHunk) -> bool {
    let Some((old, new)) = changed_ranges(finding) else { return true };
    let both = |first: Lines, second: Lines| first.zip(second).is_some_and(|(first, second)| overlap(&first, &second));
    both(old, old_range(hunk)) || both(new, new_range(hunk))
}

/// Whether a finding reaches over all of a change, on the side of its removed or of its added lines.
fn covers(finding: &LandedFinding, hunk: &DiffHunk, is_removal: bool) -> bool {
    let target = if is_removal { old_range(hunk) } else { new_range(hunk) };
    match hunk_ranges(&finding.header).zip(target) {
        Some(((old, new), target)) => {
            let own = if is_removal { old } else { new };
            own.start <= target.start && target.end <= own.end
        }
        None => overlaps(finding, hunk),
    }
}

fn is_about_lines(finding: &LandedFinding) -> bool {
    finding.is_gone() && matches!(finding.kind, ChangeKind::Text | ChangeKind::DeletedLines | ChangeKind::NewFile)
}

/// Findings with too many lines to show, with all of them. Git still has the change that they were made from.
pub fn whole_findings(look: &mut Look, stretches: &[Stretch], empty: &str) -> Checked<HashMap<String, FindingLines>> {
    let mut open: Vec<&LandedFinding> = look.arrival.findings.iter().filter(|finding| is_about_lines(finding) && finding.omitted_lines > 0).collect();
    let mut found = HashMap::new();
    for stretch in stretches {
        if open.is_empty() {
            break;
        }
        look.history.check()?;
        let base = stretch.base.as_deref().unwrap_or(empty);
        if base == stretch.tip {
            continue;
        }
        let paths: BTreeSet<String> = open.iter().map(|finding| finding.path.clone()).collect();
        let patches = look.history.patches(base, &stretch.tip, &Vec::from_iter(paths), 3)?;
        open.retain(|finding| {
            let hunk = patches.get(&finding.path).filter(|patch| !patch.is_binary).and_then(|patch| patch.hunks.iter().find(|hunk| hunk.header == finding.header));
            let Some(lines) = hunk.and_then(|hunk| all_lines(finding, hunk)) else { return true };
            found.insert(finding.id.clone(), FindingLines::read(&lines, &finding.header, true));
            false
        });
    }
    Ok(found)
}

pub fn landed_kind(kind: LineKind) -> Option<LandedLineKind> {
    match kind {
        LineKind::Context => Some(LandedLineKind::Context),
        LineKind::Addition => Some(LandedLineKind::Added),
        LineKind::Deletion => Some(LandedLineKind::Removed),
        LineKind::NoNewline => None,
    }
}

/// All lines of a finding that shows only some of them. Nothing when it is not certain which of the others are missing.
fn all_lines(finding: &LandedFinding, hunk: &DiffHunk) -> Option<Vec<LandedLine>> {
    let kinds = hunk.lines.iter().filter_map(|line| Some((landed_kind(line.kind)?, line)));
    let mut whole: Vec<LandedLine> = kinds.map(|(kind, line)| LandedLine { kind, text: line.text.clone(), is_missing: false }).collect();
    let shown = &finding.lines;
    if shown.is_empty() || whole.len() != shown.len() + finding.omitted_lines {
        return None;
    }
    let is_same = |(first, second): (&LandedLine, &LandedLine)| first.kind == second.kind && first.text == second.text;
    let start = whole.windows(shown.len()).position(|window| window.iter().zip(shown).all(is_same))?;
    if shown.iter().filter(|line| line.is_missing).count() == finding.count {
        whole[start..start + shown.len()].clone_from_slice(shown);
        return Some(whole);
    }
    // Otherwise all of it has to be missing. In each place the new lines count, or the old ones when there are none.
    let mut count = 0;
    for group in whole.split_mut(|line| line.kind == LandedLineKind::Context) {
        let has_added = group.iter().any(|line| line.kind == LandedLineKind::Added);
        for line in group.iter_mut().filter(|line| !has_added || line.kind == LandedLineKind::Added) {
            line.is_missing = true;
            count += 1;
        }
    }
    (count == finding.count && whole[start..start + shown.len()] == **shown).then_some(whole)
}

/// Which lines were counted already.
pub struct Ledger {
    known: HashMap<String, FindingLines>,
    /// By file, the removed lines that were not named because the work had moved them.
    skipped: BTreeMap<String, Counts>,
    next_id: usize,
}

impl Ledger {
    pub fn new(known: HashMap<String, FindingLines>, next_id: usize) -> Ledger {
        Ledger { known, skipped: BTreeMap::new(), next_id }
    }

    /// The name for a new finding, which is now known with all its lines.
    pub fn enter(&mut self, path: &str, header: &str, lines: &[LandedLine]) -> String {
        let id = format!("leftout:{}:{path}", self.next_id);
        self.next_id += 1;
        self.known.insert(id.clone(), FindingLines::read(lines, header, true));
        id
    }

    fn lines_of(&self, finding: &LandedFinding) -> Cow<'_, FindingLines> {
        let read = || FindingLines::read(&finding.lines, &finding.header, finding.omitted_lines == 0);
        self.known.get(&finding.id).map_or_else(|| Cow::Owned(read()), Cow::Borrowed)
    }

    /// The lines of a change that no other finding has, by their place in the change. Nothing when all of them are known.
    pub fn uncovered(&mut self, hunk: &DiffHunk, path: &str, findings: &[LandedFinding], merge: &str, base: &Text, tip: &Text) -> Option<BTreeSet<usize>> {
        let is_removal = !hunk.lines.iter().any(|line| line.kind == LineKind::Addition);
        let wanted = if is_removal { LineKind::Deletion } else { LineKind::Addition };
        let lines: Vec<(usize, &DiffLine)> = hunk.lines.iter().enumerate().filter(|(_, line)| line.kind == wanted).collect();
        let (telling, silent): (Vec<_>, Vec<_>) = lines.iter().copied().partition(|(_, line)| is_significant(&canonical(&line.text)));
        let whole = || Some(lines.iter().map(|(index, _)| *index).collect());

        let findings: Vec<&LandedFinding> = findings.iter().filter(|finding| finding.path == path && is_about_lines(finding)).collect();
        let is_hidden = findings.iter().any(|finding| {
            finding.omitted_lines > 0
                && !self.known.contains_key(&finding.id)
                && (is_removal || finding.kind != ChangeKind::DeletedLines)
                && finding.later_commit.as_ref().is_some_and(|commit| commit.oid == merge)
                && overlaps(finding, hunk)
                && covers(finding, hunk, is_removal)
        });
        if lines.is_empty() || is_hidden {
            return None;
        }
        let range = if is_removal { old_range(hunk) } else { new_range(hunk) };
        let (mut covered, mut added, mut removed) = (Counts::new(), Counts::new(), Counts::new());
        for finding in &findings {
            let known = self.lines_of(finding);
            let (counts, places) = if is_removal { (&known.removed, &known.removed_at) } else { (&known.added, &known.added_at) };
            match places.as_ref().zip(range.as_ref()) {
                Some((places, range)) => places.iter().filter(|(number, _)| range.contains(number)).for_each(|(_, key)| add(&mut covered, key.clone(), 1)),
                None if overlaps(finding, hunk) => counts.iter().for_each(|(key, count)| add(&mut covered, key.clone(), *count)),
                None => {}
            }
            known.moved_here.iter().for_each(|(key, count)| add(&mut added, key.clone(), *count));
            known.removed.iter().for_each(|(key, count)| add(&mut removed, key.clone(), *count));
        }
        let checked = if telling.is_empty() { &lines } else { &telling };
        if !is_removal {
            let open: BTreeSet<usize> = checked.iter().filter(|(_, line)| !take(&mut covered, &MoveKey::of(&line.text))).map(|(index, _)| *index).collect();
            return match open.len() {
                0 => None,
                count if count == telling.len() => whole(),
                _ => Some(open),
            };
        }

        // A removed line that is named as an added one already was only moved.
        let skipped = self.skipped.entry(path.to_string()).or_default();
        let count = |counts: &Counts, key: &MoveKey| counts.get(key).copied().unwrap_or(0);
        let mut moved: Counts = added.iter().map(|(key, all)| (key.clone(), all.saturating_sub(count(&removed, key) + count(skipped, key)))).collect();
        let mut newly_skipped = Counts::new();
        let mut open = BTreeSet::new();
        for (index, line) in checked {
            let key = MoveKey::of(&line.text);
            if take(&mut covered, &key) {
                continue;
            }
            if take(&mut moved, &key) {
                add(&mut newly_skipped, key, 1);
            } else {
                open.insert(*index);
            }
        }
        if !telling.is_empty() && open.len() == telling.len() {
            return whole();
        }
        if !telling.is_empty() {
            // Blank lines go the same way as the others, so that one of them does not hide another that was lost elsewhere.
            let copies = |text: &Text, line: &str| text.lines().iter().filter(|other| *other == line).count();
            let mut newly_open = Counts::new();
            for (index, line) in &silent {
                let key = MoveKey::of(&line.text);
                if take(&mut covered, &key) {
                    continue;
                }
                if take(&mut moved, &key) {
                    add(&mut newly_skipped, key, 1);
                    continue;
                }
                let is_both = count(&added, &key) > 0 && count(&removed, &key) > 0;
                let deleted = copies(base, &line.text).saturating_sub(copies(tip, &line.text));
                if is_both || count(&removed, &key) + count(&newly_open, &key) < deleted {
                    open.insert(*index);
                    add(&mut newly_open, key, 1);
                }
            }
        }
        newly_skipped.into_iter().for_each(|(key, count)| add(skipped, key, count));
        (!open.is_empty()).then_some(open)
    }

    /// Takes the removed lines out of the findings that are named as added ones already.
    pub fn drop_moved(&self, arrival: &mut Arrival) -> bool {
        let mut credits: HashMap<String, Counts> = HashMap::new();
        for finding in arrival.findings.iter().filter(|finding| is_about_lines(finding)) {
            let credits = credits.entry(finding.path.clone()).or_default();
            self.lines_of(finding).moved_here.iter().for_each(|(key, count)| add(credits, key.clone(), *count));
        }
        for (path, skipped) in &self.skipped {
            if let Some(credits) = credits.get_mut(path) {
                for (key, used) in skipped {
                    let left = credits.entry(key.clone()).or_default();
                    *left = left.saturating_sub(*used);
                }
            }
        }
        // What was found last goes first.
        let mut order: Vec<usize> = (0..arrival.findings.len()).collect();
        order.sort_by_key(|index| !arrival.findings[*index].id.starts_with("leftout:"));
        let mut dropped: HashSet<usize> = HashSet::new();
        let mut did_change = false;
        for index in order {
            let finding = &mut arrival.findings[index];
            let Some(credits) = credits.get_mut(&finding.path).filter(|_| is_about_lines(finding)) else { continue };
            let known = self.known.get(&finding.id);
            let mut taken = Counts::new();
            match known {
                Some(known) => {
                    for (key, count) in &known.removed {
                        let left = credits.entry(key.clone()).or_default();
                        let count = (*count).min(*left);
                        *left -= count;
                        add(&mut taken, key.clone(), count);
                    }
                }
                None => {
                    for line in finding.lines.iter().filter(|line| line.is_missing && line.kind == LandedLineKind::Removed) {
                        let key = MoveKey::of(&line.text);
                        if take(credits, &key) {
                            add(&mut taken, key, 1);
                        }
                    }
                }
            }
            let count: usize = taken.values().sum();
            if count == 0 {
                continue;
            }
            did_change = true;
            for line in finding.lines.iter_mut().filter(|line| line.is_missing && line.kind == LandedLineKind::Removed) {
                line.is_missing = !take(&mut taken, &MoveKey::of(&line.text));
            }
            let missing = |kind: LandedLineKind| finding.lines.iter().filter(|line| line.is_missing && line.kind == kind).count();
            let (added, removed) = match known {
                Some(known) => (known.added.values().sum(), known.removed.values().sum::<usize>() - count),
                None => (missing(LandedLineKind::Added), missing(LandedLineKind::Removed)),
            };
            let is_whole = known.is_some() || finding.omitted_lines == 0;
            if added == 0 && removed == 0 && is_whole {
                dropped.insert(index);
                continue;
            }
            finding.count = finding.count.saturating_sub(count).max(if is_whole { added } else { 1 });
        }
        if !dropped.is_empty() {
            let mut index = 0;
            arrival.findings.retain(|_| {
                index += 1;
                !dropped.contains(&(index - 1))
            });
        }
        did_change
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::diff::parse;
    use crate::landed::model::LandedStatus;

    fn finding(header: &str, lines: &[(LandedLineKind, &str, bool)]) -> LandedFinding {
        let lines = lines.iter().map(|(kind, text, is_missing)| LandedLine { kind: *kind, text: text.to_string(), is_missing: *is_missing });
        LandedFinding {
            id: "1".into(), status: LandedStatus::Missing, source_id: "work".into(), path: "a".into(), kind: ChangeKind::Text, header: header.into(),
            lines: lines.collect(), omitted_lines: 0, count: 1, reason: String::new(), last_seen_commit: None, later_commit: None, is_taken_back: false,
        }
    }

    fn hunk(text: &str) -> DiffHunk {
        parse(format!("diff --git a/a b/a\n--- a/a\n+++ b/a\n{text}").as_bytes()).remove(0).hunks.remove(0)
    }

    use LandedLineKind::{Added, Context, Removed};

    #[test]
    fn numbers_of_a_header() {
        assert_eq!(hunk_ranges("@@ -3 +4,2 @@ fn a()"), Some((3..4, 4..6)));
        assert_eq!(hunk_ranges("@@ -3,0 +4,2 @@"), Some((3..4, 4..6)));
        assert_eq!(hunk_ranges("renamed from a"), None);
        assert_eq!(span([4, 2, 9].into_iter()), Some(2..10));
    }

    #[test]
    fn the_lines_of_a_finding_with_their_numbers() {
        let lines = [
            (Context, "top", false), (Removed, "f(1)", false), (Added, "f(1,)", true), (Added, "g()", true), (Context, "mid", false),
            (Removed, "h()", true), (Added, "", false),
        ];
        let read = finding("@@ -5,3 +7,5 @@", &lines);
        let read = FindingLines::read(&read.lines, &read.header, true);
        let key = MoveKey::of;
        assert_eq!(read.added, Counts::from([(key("f(1,)"), 1), (key("g()"), 1)]));
        // The first one stands for the old line next to it.
        assert_eq!(read.moved_here, Counts::from([(key("g()"), 1)]));
        assert_eq!(read.added_at, Some(HashMap::from([(8, key("f(1,)")), (9, key("g()"))])));
        assert_eq!(read.removed_at, Some(HashMap::from([(8, key("h()"))])));
        assert!(FindingLines::read(&[], "@@ -5,3 +7,5 @@", false).added_at.is_none());
        assert!(key(" a b") == key("ab ") && key(" ") != key(""));
    }

    #[test]
    fn findings_and_changes_in_the_same_place() {
        let long = |header: &str| LandedFinding { omitted_lines: 1, ..finding(header, &[(Added, "x", true)]) };
        let change = hunk("@@ -10,2 +12,3 @@\n-a\n-b\n+c\n+d\n+e\n");
        assert!(overlaps(&long("@@ -8,3 +90,3 @@"), &change) && overlaps(&long("@@ -1,3 +14,3 @@"), &change) && !overlaps(&long("@@ -8,2 +15,3 @@"), &change));
        assert!(overlaps(&finding("new file", &[]), &change));
        // Only the lines that change count when all of them are shown.
        let near = finding("@@ -8,4 +10,5 @@", &[(Context, "1", false), (Context, "2", false), (Context, "3", false), (Added, "x", true), (Context, "4", false)]);
        assert!(overlaps(&near, &change) && !overlaps(&near, &hunk("@@ -11 +12 @@\n-a\n+b\n")));
        assert!(covers(&long("@@ -10,2 +1 @@"), &change, true) && !covers(&long("@@ -11,2 +12,3 @@"), &change, true));
        assert!(covers(&long("@@ -11,2 +12,3 @@"), &change, false) && !covers(&long("@@ -10,2 +13,3 @@"), &change, false));
        assert!(covers(&finding("new file", &[]), &change, true));
        let deletion = hunk("@@ -10,2 +11,0 @@\n-a\n-b\n");
        assert_eq!((old_range(&deletion), new_range(&deletion)), (Some(10..12), None));
        assert!(covers(&long("@@ -10,2 +11 @@"), &deletion, false));
    }

    #[test]
    fn all_lines_of_a_finding_that_shows_some() {
        let change = hunk("@@ -1,4 +1,4 @@\n top\n-a\n+b\n mid\n-c\n+d\n\\ No newline at end of file\n");
        let shown = |lines: &[(LandedLineKind, &str, bool)], count: usize| {
            let finding = LandedFinding { omitted_lines: 6 - lines.len(), count, ..finding("@@ -1,4 +1,4 @@", lines) };
            all_lines(&finding, &change).map(|lines| lines.iter().map(|line| line.is_missing).collect::<Vec<_>>())
        };
        // All that is missing is in view.
        assert_eq!(shown(&[(Context, "top", false), (Removed, "a", true), (Added, "b", false)], 1), Some(vec![false, true, false, false, false, false]));
        // All of the change is missing.
        assert_eq!(shown(&[(Context, "top", false), (Removed, "a", false), (Added, "b", true)], 2), Some(vec![false, false, true, false, false, true]));
        // Other numbers, other marks, other lines, and no lines.
        assert_eq!(shown(&[(Context, "top", false), (Removed, "a", false), (Added, "b", true)], 3), None);
        assert_eq!(shown(&[(Context, "top", false), (Removed, "a", true), (Added, "b", false)], 2), None);
        assert_eq!(shown(&[(Context, "top", false), (Added, "a", true)], 1), None);
        assert_eq!(shown(&[], 2), None);
    }
}
