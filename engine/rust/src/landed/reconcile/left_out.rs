//! Permissions and exact changes that a merge left out, although nothing in the target says so.

use super::drops::{find_change, find_mode, is_change_undone_by_own, is_mode_undone_by_own, LeftOut, Modes};
use super::history::{short, Checked, FileState, History, RawFile};
use super::merges::changed_lines;
use super::moves::{landed_kind, Ledger};
use super::text::{count_letters, is_lockfile, is_significant_line, letters, Blocks, Text};
use super::{Crossing, Look};
use crate::git::diff::{DiffHunk, DiffLine, LineKind};
use crate::landed::model::{ChangeKind, LandedCommit, LandedFinding, LandedLine, LandedStatus};
use std::collections::{BTreeSet, HashSet};
use std::rc::Rc;

const SHOWN_LINES: usize = 200;

pub fn add_modes(look: &mut Look, crossing: &Crossing) -> Checked<()> {
    for change in &crossing.changes {
        let is_mode = !change.is_added() && !change.is_deleted() && !change.is_submodule() && change.old_mode != change.new_mode;
        if !is_mode || change.old_mode.get(..3) != change.new_mode.get(..3) {
            continue;
        }
        look.history.check()?;
        if look.arrival.findings.iter().any(|finding| finding.is_gone() && finding.path == change.path && finding.kind == ChangeKind::Mode) {
            continue;
        }
        let Some(left_out) = left_out_mode(&mut look.history, crossing, change)? else { continue };
        let commit = look.history.commit(&left_out.step.oid)?;
        let end = |mode: &str| mode[mode.len().saturating_sub(3)..].to_string();
        look.arrival.findings.push(LandedFinding {
            id: format!("mode:{}:{}", look.arrival.findings.len(), change.path),
            status: LandedStatus::Missing,
            source_id: "work".into(),
            path: change.path.clone(),
            kind: ChangeKind::Mode,
            header: format!("permissions {} to {}", end(&change.old_mode), end(&change.new_mode)),
            lines: vec![],
            omitted_lines: 0,
            count: 0,
            reason: format!("Merge {} put the old permissions back.", name(&commit)),
            last_seen_commit: None,
            later_commit: commit,
            is_taken_back: false,
        });
        look.did_change = true;
    }
    Ok(())
}

fn name(commit: &Option<LandedCommit>) -> &str {
    commit.as_ref().map_or("", |commit| short(&commit.oid))
}

fn left_out_mode(history: &mut History, crossing: &Crossing, change: &RawFile) -> Checked<Option<LeftOut>> {
    if let Some(end_tip) = &crossing.end_tip {
        if is_mode_undone_by_own(history, (&crossing.tip, &change.state()), end_tip, &crossing.later, 0)? {
            return Ok(None);
        }
    }
    let Some(start) = crossing.start_of(history, change)?.filter(|state| state.mode == change.new_mode) else { return Ok(None) };
    let modes = Modes { old: &change.old_mode, new: &change.new_mode };
    let Some(left_out) = find_mode(history, crossing, &start, modes, &crossing.route, 0)? else { return Ok(None) };
    let path = left_out.state.as_ref().map_or(&start.path, |state| &state.path);
    let mut had_old = false;
    for other in left_out.route.strangers(&left_out.step) {
        had_old = had_old || history.file_in_parent(other, &left_out.step.oid, path)?.is_some_and(|there| there.mode == change.old_mode);
    }
    Ok(had_old.then_some(left_out))
}

/// A changed file with its texts, on its way to the target.
struct Changed<'a> {
    change: &'a RawFile,
    base: Rc<Text>,
    tip: Rc<Text>,
    start: FileState,
    start_text: Rc<Text>,
    states: Vec<Option<FileState>>,
    target: Rc<Text>,
}

pub fn add_hunks(look: &mut Look, crossing: &Crossing, ledger: &mut Ledger) -> Checked<()> {
    let is_text = |change: &&RawFile| {
        !change.is_added() && !change.is_deleted() && change.old_mode.starts_with("100") && change.new_mode.starts_with("100") && change.old_oid != change.new_oid
    };
    let changes: Vec<&RawFile> = crossing.changes.iter().filter(is_text).collect();
    if changes.is_empty() {
        return Ok(());
    }
    let paths: BTreeSet<&String> = changes.iter().flat_map(|change| [Some(&change.path), change.old_path.as_ref()]).flatten().collect();
    let patches = look.history.patches(&crossing.base, &crossing.tip, &Vec::from_iter(paths.into_iter().cloned()), 0)?;
    for change in changes {
        look.history.check()?;
        let is_doubted = |finding: &LandedFinding| finding.path == change.path && finding.status == LandedStatus::Unclear;
        if is_lockfile(&change.path) && look.arrival.findings.iter().any(is_doubted) {
            continue;
        }
        let Some(patch) = patches.get(&change.path).filter(|patch| !patch.is_binary && !patch.hunks.is_empty()) else { continue };
        let Some(changed) = read(&mut look.history, crossing, change)? else { continue };
        // The new place of a moved line comes before its old one, so that the old one is known by then.
        let is_removal = |hunk: &&DiffHunk| !hunk.lines.iter().any(|line| line.kind == LineKind::Addition);
        let (removals, others): (Vec<&DiffHunk>, Vec<&DiffHunk>) = patch.hunks.iter().partition(is_removal);
        for hunk in others.into_iter().chain(removals) {
            look.history.check()?;
            if let Some(merge) = left_out_hunk(&mut look.history, crossing, &changed, hunk)? {
                add_hunk(look, ledger, &changed, hunk, &merge)?;
            }
        }
    }
    Ok(())
}

fn read<'a>(history: &mut History, crossing: &Crossing, change: &'a RawFile) -> Checked<Option<Changed<'a>>> {
    let (Some(base), Some(tip)) = (history.text(&change.old_oid)?, history.text(&change.new_oid)?) else { return Ok(None) };
    let Some(start) = crossing.start_of(history, change)? else { return Ok(None) };
    let Some(start_text) = history.text(&start.oid)? else { return Ok(None) };
    let states = history.trace(&start, &crossing.route.steps)?;
    let Some(Some(last)) = states.last() else { return Ok(None) };
    let Some(target) = history.text(&last.oid)? else { return Ok(None) };
    Ok(Some(Changed { change, base, tip, start, start_text, states, target }))
}

/// The merge that left a change out to the letter.
fn left_out_hunk(history: &mut History, crossing: &Crossing, changed: &Changed, hunk: &DiffHunk) -> Checked<Option<String>> {
    let is_change = |line: &&DiffLine| matches!(line.kind, LineKind::Addition | LineKind::Deletion);
    if !hunk.lines.iter().any(|line| is_change(&line)) {
        return Ok(None);
    }
    // After a squash, blank lines and lone brackets alone are no loss.
    if crossing.is_held && !hunk.lines.iter().filter(is_change).any(|line| is_significant_line(&line.text)) {
        return Ok(None);
    }
    let Some(blocks) = Blocks::of(hunk, &changed.base, &changed.tip) else { return Ok(None) };
    if crossing.is_held && (!blocks.has_new(&changed.start_text) || blocks.has_old(&changed.start_text)) {
        return Ok(None);
    }
    if !blocks.has_old(&changed.target) || blocks.has_new(&changed.target) {
        return Ok(None);
    }
    if let Some(end_tip) = &crossing.end_tip {
        if is_change_undone_by_own(history, (&crossing.tip, &changed.change.state(), &changed.tip), &blocks, end_tip, &crossing.later, 0)? {
            return Ok(None);
        }
    }
    let start = (&changed.start, &*changed.start_text);
    let Some(left_out) = find_change(history, crossing, start, &blocks, &crossing.route, &changed.states, 0)? else { return Ok(None) };
    let path = left_out.state.as_ref().map_or(&changed.start.path, |state| &state.path);
    let mut others = Vec::new();
    for other in left_out.route.strangers(&left_out.step) {
        if let Some(there) = history.file_in_parent(other, &left_out.step.oid, path)? {
            others.extend(history.text(&there.oid)?);
        }
    }
    if !others.iter().any(|text| blocks.has_old(text)) {
        return Ok(None);
    }
    let merged = match &left_out.state {
        Some(state) => history.text(&state.oid)?,
        None => None,
    };
    let is_moved = merged.is_some_and(|merged| is_only_moved(hunk, changed, &others, &merged));
    Ok((!is_moved).then_some(left_out.step.oid))
}

/// When every new line of a change is in the merge, on top of what the other sides had, the merge put them somewhere else
/// and left nothing out.
fn is_only_moved(hunk: &DiffHunk, changed: &Changed, others: &[Rc<Text>], merged: &Text) -> bool {
    let written = hunk.lines.iter().filter(|line| line.kind == LineKind::Addition && is_significant_line(&line.text)).filter_map(|line| {
        let letters = letters(&line.text);
        let (before, after) = (count_letters(&letters, changed.base.lines()), count_letters(&letters, changed.tip.lines()));
        (after > before).then_some((letters, before, after))
    });
    let mut written = written.peekable();
    written.peek().is_some()
        && written.all(|(letters, before, after)| {
            let there = others.iter().map(|text| count_letters(&letters, text.lines())).max().unwrap_or(before);
            count_letters(&letters, merged.lines()) >= after.max(there + after - before)
        })
}

fn add_hunk(look: &mut Look, ledger: &mut Ledger, changed: &Changed, hunk: &DiffHunk, merge: &str) -> Checked<()> {
    let path = &changed.change.path;
    let Some(missing) = ledger.uncovered(hunk, path, &look.arrival.findings, merge, &changed.base, &changed.tip) else { return Ok(()) };
    let is_removal = !hunk.lines.iter().any(|line| line.kind == LineKind::Addition);
    let is_lockfile = is_lockfile(path);
    if !is_lockfile {
        // A doubt about the same lines in the same merge is settled now.
        let texts: HashSet<&str> = missing.iter().map(|index| hunk.lines[*index].text.as_str()).collect();
        let changed_count = &mut look.arrival.changed;
        look.arrival.findings.retain(|finding| {
            let is_same_merge = finding.later_commit.as_ref().is_some_and(|commit| commit.oid == merge);
            if finding.is_gone() || finding.path != *path || !is_same_merge {
                return true;
            }
            let mut lines = finding.lines.iter().filter(|line| line.is_missing).peekable();
            if lines.peek().is_none() || !lines.all(|line| texts.contains(line.text.as_str())) {
                return true;
            }
            if finding.status == LandedStatus::ChangedLater && finding.kind != ChangeKind::DeletedLines {
                *changed_count = changed_count.saturating_sub(changed_lines(finding));
            }
            false
        });
    }
    let lines = hunk.lines.iter().enumerate().filter_map(|(index, line)| {
        Some(LandedLine { kind: landed_kind(line.kind)?, text: line.text.clone(), is_missing: missing.contains(&index) })
    });
    let mut lines: Vec<LandedLine> = lines.collect();
    let id = ledger.enter(path, &hunk.header, &lines);
    let mut omitted_lines = 0;
    if lines.len() > SHOWN_LINES {
        // Keeps the part that matters in view.
        let first = lines.iter().position(|line| line.is_missing).unwrap_or(0).saturating_sub(3);
        let all = lines.len();
        lines = lines.into_iter().skip(first).take(SHOWN_LINES).collect();
        omitted_lines = all - lines.len();
    }
    let commit = look.history.commit(merge)?;
    let mut reason = format!("Merge {} left this change out.", name(&commit));
    if is_lockfile {
        reason += " This is a lock file that tools rewrite, so it may still be right.";
        look.added_unclear = true;
    }
    look.arrival.findings.push(LandedFinding {
        id,
        status: if is_lockfile { LandedStatus::Unclear } else { LandedStatus::Missing },
        source_id: "work".into(),
        path: path.clone(),
        kind: if is_removal { ChangeKind::DeletedLines } else { ChangeKind::Text },
        header: hunk.header.clone(),
        lines,
        omitted_lines,
        count: missing.len(),
        reason,
        last_seen_commit: None,
        later_commit: commit,
        is_taken_back: false,
    });
    look.did_change = true;
    Ok(())
}
