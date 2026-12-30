//! False alarms: a new line that somebody moved by hand while merging is there, although it is not where it was written.

use super::history::{short, Checked, FileState, History, Step};
use super::text::{canonical, count_canonical, count_letters, is_distinctive, is_significant_line, letters, Text};
use super::{Crossing, Look};
use crate::landed::model::{LandedFinding, LandedLine, LandedLineKind, LandedStatus};
use std::collections::HashSet;

/// Merges into merges are followed this deep.
const DEEPEST: usize = 20;

enum Fate {
    Present,
    EditedLater,
    Lost { oid: String, how: How },
    Unclear { oid: String, reason: String },
}

#[derive(Clone, Copy)]
enum How {
    Revert,
    Merge,
    Edit,
}

enum Verdict {
    AsBefore,
    Gone,
    Now(Box<LandedFinding>),
}

pub fn clear_false_alarms(look: &mut Look, crossing: &Crossing) -> Checked<()> {
    let mut updated = Vec::with_capacity(look.arrival.findings.len());
    let mut did_change = false;
    for finding in look.arrival.findings.clone() {
        look.history.check()?;
        match judge(look, crossing, &finding)? {
            Verdict::AsBefore => updated.push(finding),
            Verdict::Gone => did_change = true,
            Verdict::Now(finding) => {
                did_change = true;
                updated.push(*finding);
            }
        }
    }
    if did_change {
        look.arrival.findings = updated;
        look.did_change = true;
    }
    Ok(())
}

fn is_telling(line: &LandedLine) -> bool {
    line.is_missing && line.kind == LandedLineKind::Added && is_significant_line(&line.text)
}

fn judge(look: &mut Look, crossing: &Crossing, finding: &LandedFinding) -> Checked<Verdict> {
    let is_plain_loss = finding.status == LandedStatus::Missing && !finding.is_taken_back && !finding.reason.contains("old order");
    let merge = finding.later_commit.as_ref().and_then(|commit| crossing.merges.get(&commit.oid));
    let (Some(merge), Some(change), true) = (merge, crossing.change(&finding.path), is_plain_loss && finding.lines.iter().any(is_telling)) else {
        return Ok(Verdict::AsBefore);
    };
    let history = &mut look.history;
    let Some(tip_text) = history.text(&change.new_oid)? else { return Ok(Verdict::AsBefore) };
    let base_text = if change.is_added() { None } else { history.text(&change.old_oid)? };
    let tip_state = change.state();
    let Some(merge_state) = crossing.around(history, &tip_state, &merge.oid)?.and_then(|(_, after)| after) else { return Ok(Verdict::AsBefore) };
    let Some(merge_text) = history.text(&merge_state.oid)? else { return Ok(Verdict::AsBefore) };

    // What the other side of the merge had, so that a line which the target wrote itself is never taken for this work.
    let mut foreign = Vec::from_iter(base_text);
    let mut before_work: HashSet<String> = if change.is_added() { HashSet::new() } else { [change.old_oid.clone()].into() };
    for other in crossing.route.strangers(merge) {
        if let Some(state) = history.file_in_parent(other, &merge.oid, &merge_state.path)? {
            let Some(text) = history.text(&state.oid)? else { return Ok(Verdict::AsBefore) };
            before_work.insert(state.oid);
            foreign.push(text);
        }
    }

    let mut lines = finding.lines.clone();
    let (mut cleared, mut edited, mut left_out) = (0, 0, 0);
    let (mut loss, mut doubt) = (None, None);
    for line in &mut lines {
        history.check()?;
        if !is_telling(line) {
            continue;
        }
        let (key, letters) = (canonical(&line.text), letters(&line.text));
        let needed = count_letters(&letters, tip_text.lines());
        let is_new = is_distinctive(&key) && foreign.iter().all(|text| count_canonical(&key, text.lines()) == 0);
        if !is_new || needed == 0 || count_letters(&letters, merge_text.lines()) < needed {
            left_out += 1;
            continue;
        }
        let trail = Trail {
            key: &key, letters: &letters, needed, before_work: &before_work, tip: (&crossing.tip, &tip_state), members: &crossing.route.members,
        };
        match trail.follow(history, (&merge.oid, &merge_state), &crossing.target, false, 0)? {
            Fate::Present => (line.is_missing, cleared) = (false, cleared + 1),
            Fate::EditedLater => (line.is_missing, cleared, edited) = (false, cleared + 1, edited + 1),
            Fate::Lost { oid, how } => loss = loss.or(Some((oid, how))),
            Fate::Unclear { oid, reason } => doubt = doubt.or(Some((oid, reason))),
        }
    }
    if cleared > 0 && !lines.iter().any(is_telling) {
        // Brackets and blank lines go with the lines that say something.
        for line in lines.iter_mut().filter(|line| line.is_missing && line.kind == LandedLineKind::Added) {
            line.is_missing = false;
            cleared += 1;
        }
    }
    let is_all_there = !lines.iter().any(|line| line.is_missing);
    if is_all_there && finding.omitted_lines > 0 {
        return Ok(Verdict::AsBefore);
    }
    look.arrival.changed += edited;
    if is_all_there {
        return Ok(Verdict::Gone);
    }
    let mut now = finding.clone();
    let is_blamed = left_out == 0 && blame(look, &mut now, loss, doubt)?;
    if cleared == 0 && !is_blamed {
        return Ok(Verdict::AsBefore);
    }
    if cleared > 0 {
        now.lines = lines;
        now.count = finding.count.saturating_sub(cleared).max(1);
    }
    Ok(Verdict::Now(Box::new(now)))
}

/// Every missing line was there after the merge, so a later commit is what took them away.
fn blame(look: &mut Look, finding: &mut LandedFinding, loss: Option<(String, How)>, doubt: Option<(String, String)>) -> Checked<bool> {
    let Some(commit) = (match (&loss, &doubt) {
        (Some((oid, _)), _) | (None, Some((oid, _))) => look.history.commit(oid)?,
        (None, None) => None,
    }) else {
        return Ok(false);
    };
    let name = short(&commit.oid);
    if let Some((_, how)) = loss {
        finding.reason = match how {
            How::Revert => format!("Commit {name} took it back."),
            How::Merge => format!("Merge {name} dropped these lines."),
            How::Edit => format!("Commit {name} put the old version back."),
        };
        finding.is_taken_back |= matches!(how, How::Revert);
    } else if let Some((_, reason)) = doubt {
        (finding.status, finding.reason) = (LandedStatus::Unclear, reason);
        look.added_unclear = true;
    }
    finding.later_commit = Some(commit);
    Ok(true)
}

/// One line on its way from a merge to the target.
struct Trail<'a> {
    key: &'a [u8],
    letters: &'a [u8],
    /// How many of these lines the work had.
    needed: usize,
    /// The versions of the file from before the work.
    before_work: &'a HashSet<String>,
    tip: (&'a str, &'a FileState),
    /// Every commit that knows the work.
    members: &'a HashSet<String>,
}

impl Trail<'_> {
    /// Follows every commit after the start, also those of branches that began after it.
    fn follow(&self, history: &mut History, start: (&str, &FileState), end: &str, is_loose: bool, depth: usize) -> Checked<Fate> {
        let unclear = |oid: &str, reason: &str| Fate::Unclear { oid: oid.to_string(), reason: reason.to_string() };
        if depth >= DEEPEST {
            return Ok(unclear(end, "History was too deep to verify this line."));
        }
        let Some(route) = history.route(start.0, end)? else { return Ok(unclear(end, "History could not be followed.")) };
        let states = history.trace(start.1, &route.steps)?;
        let mut fate = Fate::Present;
        let mut is_reformatted = is_loose;
        for (step, state) in route.steps.iter().zip(&states) {
            history.check()?;
            let text = match state {
                Some(state) => match history.text(&state.oid)? {
                    Some(text) => Some(text),
                    None => {
                        if matches!(fate, Fate::Present) {
                            let label = if step.others.is_empty() { "Commit" } else { "Merge" };
                            fate = unclear(&step.oid, &format!("{label} {} made this file too large to compare, or no text.", short(&step.oid)));
                        }
                        continue;
                    }
                },
                None => None,
            };
            let lines = text.as_deref().map(Text::lines).unwrap_or_default();
            let count = if is_reformatted { count_canonical(self.key, lines) } else { count_letters(self.letters, lines) };
            if count >= self.needed {
                fate = Fate::Present;
            } else if !is_reformatted && step.others.is_empty() && count_canonical(self.key, lines) >= self.needed {
                // A formatter changed commas or quotes of a line that had arrived.
                (is_reformatted, fate) = (true, Fate::Present);
            } else if matches!(fate, Fate::Present) {
                fate = if step.others.is_empty() {
                    self.after_commit(history, step, state.as_ref())?
                } else {
                    self.after_merge(history, step, start, is_loose, &route.members, depth)?
                };
            }
        }
        Ok(fate)
    }

    /// The line is gone in a merge. One of its other sides can have taken it away, or never knew it.
    fn after_merge(
        &self, history: &mut History, step: &Step, start: (&str, &FileState), is_loose: bool, members: &HashSet<String>, depth: usize,
    ) -> Checked<Fate> {
        let (mut loss, mut doubt, mut has_stranger) = (None, None, false);
        for other in &step.others {
            let fate = if members.contains(other) {
                self.follow(history, start, other, is_loose, depth + 1)?
            } else if self.members.contains(other) {
                self.follow(history, self.tip, other, false, depth + 1)?
            } else {
                has_stranger = true;
                continue;
            };
            match fate {
                Fate::Lost { .. } => loss = loss.or(Some(fate)),
                Fate::Unclear { .. } => doubt = doubt.or(Some(fate)),
                Fate::Present | Fate::EditedLater => {}
            }
        }
        Ok(match loss {
            Some(loss) => loss,
            None if has_stranger => Fate::Lost { oid: step.oid.clone(), how: How::Merge },
            None => doubt.unwrap_or(Fate::EditedLater),
        })
    }

    fn after_commit(&self, history: &mut History, step: &Step, state: Option<&FileState>) -> Checked<Fate> {
        let lost = |how: How| Ok(Fate::Lost { oid: step.oid.clone(), how });
        if history.is_revert(&step.oid)? {
            return lost(How::Revert);
        }
        let Some(state) = state else { return Ok(Fate::EditedLater) };
        if history.is_from_stale_branch(state, step, self.tip.0)? {
            return lost(How::Edit);
        }
        if !self.before_work.contains(&state.oid) || history.announces_removal(&step.oid)? {
            return Ok(Fate::EditedLater);
        }
        // Together with other files that is what an old copy does. Alone it can be meant.
        if history.changes(&step.from, &step.oid)?.len() > 1 {
            return lost(How::Edit);
        }
        Ok(Fate::Unclear { oid: step.oid.clone(), reason: format!("Commit {} put the exact old version back.", short(&step.oid)) })
    }
}
