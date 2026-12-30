//! What a merge did in a file that has another name on its other side, and imports that it brought back.

use super::history::{short, Checked};
use super::text::{canonical, is_import, is_lockfile, is_significant};
use super::{Crossing, Look};
use crate::git::diff::{DiffHunk, LineKind};
use crate::landed::model::{ChangeKind, LandedFinding, LandedLineKind, LandedStatus};
use std::collections::{BTreeSet, HashSet};

/// A merge that only took the text of its other side did not write anything of its own. That is hard to see when the file has
/// another name there.
pub fn recheck_renamed(look: &mut Look, crossing: &Crossing) -> Checked<()> {
    for index in 0..look.arrival.findings.len() {
        look.history.check()?;
        let finding = &look.arrival.findings[index];
        let is_doubt = matches!(finding.status, LandedStatus::ChangedLater | LandedStatus::Unclear)
            && !is_lockfile(&finding.path)
            && (finding.reason.contains("wrote both versions into one") || finding.reason.contains("neither side had"));
        if !is_doubt || !took_other_side(look, crossing, index)? {
            continue;
        }
        let finding = &mut look.arrival.findings[index];
        if finding.status == LandedStatus::ChangedLater && finding.kind != ChangeKind::DeletedLines {
            look.arrival.changed = look.arrival.changed.saturating_sub(changed_lines(finding));
        }
        finding.status = LandedStatus::Missing;
        finding.reason = format!("Merge {} dropped these lines.", short(finding.later_commit.as_ref().map_or("", |commit| &commit.oid)));
        look.did_change = true;
    }
    Ok(())
}

/// How many lines of a finding were counted as changed later.
pub fn changed_lines(finding: &LandedFinding) -> usize {
    finding.count.max(finding.lines.iter().filter(|line| line.is_missing && line.kind == LandedLineKind::Added).count())
}

/// Whether all that the merge wrote in the place of these lines was in one of its sides, or in what both started from.
fn took_other_side(look: &mut Look, crossing: &Crossing, index: usize) -> Checked<bool> {
    let (history, finding) = (&mut look.history, &look.arrival.findings[index]);
    let Some(merge) = finding.later_commit.as_ref().and_then(|commit| crossing.merges.get(&commit.oid)) else { return Ok(false) };
    let around = match crossing.any_change(&finding.path) {
        Some(change) => crossing.around(history, &change.state(), &merge.oid)?,
        None => None,
    };
    let from_own = history.changes(&merge.from, &merge.oid)?;
    let (before, path) = match around {
        Some((before, after)) => {
            let before = before.map_or(finding.path.clone(), |state| state.path);
            let path = after.map_or(before.clone(), |state| state.path);
            (before, path)
        }
        None => {
            let moved = from_own.iter().find(|file| file.old_path.as_ref() == Some(&finding.path));
            (finding.path.clone(), moved.map_or(&finding.path, |file| &file.path).clone())
        }
    };

    let mut other_name = None;
    for other in crossing.route.strangers(merge) {
        let changes = history.changes(other, &merge.oid)?;
        other_name = changes.iter().find(|file| file.path == path && file.old_path.is_some()).cloned();
        if other_name.is_some() {
            break;
        }
    }
    let (Some(other_file), Some(own_file)) = (other_name, from_own.iter().find(|file| file.path == path && !file.is_deleted())) else { return Ok(false) };
    let (Some(own_text), Some(other_text)) = (history.text(&own_file.old_oid)?, history.text(&other_file.old_oid)?) else { return Ok(false) };
    let mut known: HashSet<Vec<u8>> = own_text.lines().iter().chain(other_text.lines()).map(|line| canonical(line)).collect();
    for other in crossing.route.strangers(merge) {
        let Some(base) = history.merge_base(&merge.from, other)? else { continue };
        let changes = history.changes(&base, &merge.from)?;
        let old_path = changes.iter().find(|file| file.path == before && !file.is_deleted()).and_then(|file| file.old_path.as_ref());
        if let Some(state) = history.file(old_path.unwrap_or(&before), &base)? {
            if let Some(text) = history.text(&state.oid)? {
                known.extend(text.lines().iter().map(|line| canonical(line)));
            }
        }
    }

    let wanted: HashSet<Vec<u8>> = finding.lines.iter().filter(|line| line.is_missing).map(|line| canonical(&line.text)).collect();
    let mut hunks = history.hunks(&own_file.old_oid, &own_file.new_oid)?;
    hunks.retain(|hunk| hunk.lines.iter().any(|line| line.kind == LineKind::Deletion && wanted.contains(&canonical(&line.text))));
    let mut written = hunks.iter().flat_map(|hunk| &hunk.lines).filter(|line| line.kind == LineKind::Addition).map(|line| canonical(&line.text));
    Ok(!hunks.is_empty() && written.all(|key| !is_significant(&key) || known.contains(&key)))
}

/// An import that the work deleted, and that a merge kept as its other side had it, is back by accident.
pub fn recheck_restored_imports(look: &mut Look, crossing: &Crossing) -> Checked<()> {
    for index in 0..look.arrival.findings.len() {
        look.history.check()?;
        let finding = &look.arrival.findings[index];
        if finding.status != LandedStatus::ChangedLater || !finding.reason.contains("added these lines again.") {
            continue;
        }
        let restored = restored_imports(look, crossing, index)?;
        if restored.is_empty() {
            continue;
        }
        let finding = &mut look.arrival.findings[index];
        let name = short(finding.later_commit.as_ref().map_or("", |commit| &commit.oid));
        finding.reason = format!("Merge {name} brought back lines that this change had removed.");
        finding.status = LandedStatus::Missing;
        if is_lockfile(&finding.path) {
            finding.reason += " This is a lock file that tools rewrite, so it may still be right.";
            finding.status = LandedStatus::Unclear;
            look.added_unclear = true;
        }
        let is_back = |line: &usize| finding.lines[*line].is_missing && finding.lines[*line].kind == LandedLineKind::Removed;
        let others: Vec<usize> = (0..finding.lines.len()).filter(is_back).filter(|line| !restored.contains(line)).collect();
        if !others.is_empty() {
            others.into_iter().for_each(|line| finding.lines[line].is_missing = false);
            finding.count = restored.len();
        }
        look.did_change = true;
    }
    Ok(())
}

/// The imports of a finding that the merge has from its other side, and not from this one.
fn restored_imports(look: &mut Look, crossing: &Crossing, index: usize) -> Checked<BTreeSet<usize>> {
    let (history, finding) = (&mut look.history, &look.arrival.findings[index]);
    let nothing = Ok(BTreeSet::new());
    let merge = finding.later_commit.as_ref().and_then(|commit| crossing.merges.get(&commit.oid));
    let (Some(merge), Some(change)) = (merge, crossing.change(&finding.path)) else { return nothing };
    let lines = finding.lines.iter().enumerate();
    let imports: Vec<usize> = lines.filter(|(_, line)| line.is_missing && line.kind == LandedLineKind::Removed && is_import(&line.text)).map(|(at, _)| at).collect();
    if imports.is_empty() {
        return nothing;
    }
    let Some(start) = crossing.start_of(history, change)? else { return nothing };
    let Some((Some(before), Some(after))) = crossing.around(history, &start, &merge.oid)? else { return nothing };
    let Some(text) = history.text(&after.oid)? else { return nothing };
    let from_own = history.hunks(&before.oid, &after.oid)?;
    let mut from_others = Vec::new();
    for other in crossing.route.strangers(merge) {
        if let Some(state) = history.file_in_parent(other, &merge.oid, &after.path)? {
            from_others.push(history.hunks(&state.oid, &after.oid)?);
        }
    }
    let is_restored = |line: &usize| {
        let key = canonical(&finding.lines[*line].text);
        let mut places = text.lines().iter().enumerate().filter(|(_, line)| canonical(line) == key).map(|(at, _)| at + 1);
        places.any(|number| !is_untouched(number, &from_own) && from_others.iter().any(|hunks| is_untouched(number, hunks)))
    };
    Ok(imports.into_iter().filter(is_restored).collect())
}

/// Whether a line of the new version was in the old one as well.
fn is_untouched(number: usize, hunks: &[DiffHunk]) -> bool {
    hunks.iter().all(|hunk| number < hunk.new_start || hunk.new_count == 0 || number >= hunk.new_start + hunk.new_count)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::diff::parse;

    #[test]
    fn a_line_is_untouched_outside_of_every_change() {
        let diff = b"diff --git a/a b/a\nindex 1..2 100644\n--- a/a\n+++ b/a\n@@ -2 +2,2 @@\n-b\n+B\n+C\n@@ -6,2 +6,0 @@\n-f\n-g\n@@ -9,0 +8 @@\n+k\n";
        let hunks = &parse(diff)[0].hunks;
        let untouched: Vec<usize> = (1..=10).filter(|number| is_untouched(*number, hunks)).collect();
        assert_eq!(untouched, [1, 4, 5, 6, 7, 9, 10]);
        assert!(is_untouched(1, &[]));
    }
}
