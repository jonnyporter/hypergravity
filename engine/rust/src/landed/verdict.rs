//! Step 2: the text is not in the target now. Did it ever arrive, and if so, what took it away?

use super::canonical::{self, is_distinctive};
use super::compare::{Lost, Pending};
use super::decision::telling_lines;
use super::model::LandedStatus;
use super::reader::Found;
use super::run::LandedRun;
use super::segment::{ChangeResult, Commit, DropEvidence, Relation, Segment};
use super::wording::{announces_removal, is_revert};
use crate::git::diff::{is_lockfile, LineKind};
use std::collections::{HashMap, HashSet};

#[derive(Debug, Clone, Default)]
pub struct Verdict {
    /// Nothing means that it never arrived, so the kind of work decides what to call it.
    pub status: Option<LandedStatus>,
    pub reason: String,
    pub commit: Option<Commit>,
    pub is_old_copy: bool,
    pub is_announced: bool,
    /// The text from before the work is back, not just the new text gone.
    pub restores_old_text: bool,
    /// The numbers of the lines that this is about. Nothing means all of them.
    pub only: Option<HashSet<usize>>,
    /// Whoever made the commit had the lines in front of them, so a doubt is no more than that.
    pub is_known: bool,
    /// None of the commits of the target ever had it.
    pub never_arrived: bool,
}

impl Verdict {
    pub fn new(status: LandedStatus, reason: impl Into<String>, commit: &Commit) -> Verdict {
        Verdict { status: Some(status), reason: reason.into(), commit: Some(commit.clone()), ..Verdict::default() }
    }

    /// It never arrived, as far as anybody knows.
    pub fn open(reason: impl Into<String>) -> Verdict {
        Verdict { reason: reason.into(), ..Verdict::default() }
    }

    /// A commit that says in its message that it takes something back.
    pub fn taken_back(commit: &Commit) -> Option<Verdict> {
        let verdict = || Verdict::new(LandedStatus::ChangedLater, format!("Commit {} took it back.", commit.title()), commit);
        announces_removal(commit).then(|| Verdict { is_announced: true, ..verdict() })
    }

    /// A revert took it out again, although it had arrived.
    fn is_taken_back(&self) -> bool {
        self.is_announced && self.commit.as_ref().is_some_and(|commit| is_revert(commit))
    }

    fn is_gone(&self) -> bool {
        self.status == Some(LandedStatus::Missing) || self.is_taken_back()
    }

    fn settled(&self) -> LandedStatus {
        self.status.unwrap_or(LandedStatus::Missing)
    }
}

/// What one commit did to some of the lines of a hunk.
type Part<'a> = Vec<(&'a Lost, Verdict)>;

impl LandedRun {
    pub fn explain(&self, mut pending: Vec<Pending>, segment: &Segment) -> Found<Vec<ChangeResult>> {
        if pending.iter().all(|item| item.lost.is_empty()) {
            return Ok(pending.into_iter().map(|item| item.result).collect());
        }
        for lost in pending.iter_mut().flat_map(|item| &mut item.lost).filter(|lost| lost.verdict.is_none()) {
            if let Some(now) = lost.target_path.as_ref().filter(|now| **now != lost.change.path) {
                lost.former_names = self.former_names(now, segment.fork.as_deref())?;
            }
        }
        let open = pending.iter().flat_map(|item| &item.lost).filter(|lost| lost.verdict.is_none());
        let paths: Vec<&str> = open.flat_map(Lost::history_paths).collect();
        let history = self.target_history(segment.fork.as_deref(), paths)?;

        let mut verdicts: Vec<Vec<Verdict>> = Vec::new();
        for item in &pending {
            verdicts.push(item.lost.iter().map(|lost| self.judge(lost, &history, segment)).collect::<Found<_>>()?);
        }

        // How much of this work the target has or once had. A branch with little of it there was not merged.
        let total: usize = pending.iter().map(|item| item.lost.len().max(1)).sum();
        let arrived = pending.iter().zip(&verdicts).map(|(item, list)| match item.lost.len() {
            0 => 1,
            _ => list.iter().filter(|verdict| verdict.status.is_some()).count(),
        });
        let arrived: usize = arrived.sum();

        let mut results = Vec::new();
        for (item, list) in pending.iter().zip(verdicts) {
            let settled: Part = item.lost.iter().zip(list.into_iter().map(|verdict| self.settle(verdict, segment, arrived * 3 >= total, arrived * 2 >= total))).collect();
            if settled.is_empty() {
                results.push(item.result.clone());
            }
            results.extend(parts(settled).iter().map(|part| result_of(part, item, segment.is_guess)));
        }
        let results = self.name_origins(spread_old_copies(results), segment)?;
        self.mark_included(results, &pending, segment)
    }

    /// Which of the missing changes were made already when the rest of the work came into the target, so somebody left them
    /// out. What was made after that is simply still open.
    fn mark_included(&self, mut results: Vec<ChangeResult>, pending: &[Pending], segment: &Segment) -> Found<Vec<ChangeResult>> {
        let is_open = results.iter().any(|result| result.never_arrived && result.status == LandedStatus::Missing);
        let (Relation::Branch, Some(commits), true) = (&segment.relation, &segment.commits, is_open) else { return Ok(results) };
        let own = self.own_history(commits, pending.iter().map(|item| item.result.path.as_str()))?;
        let mut writers: HashMap<(&str, Vec<u8>), usize> = HashMap::new();
        for (index, commit) in own.iter().enumerate() {
            for file in &commit.files {
                for (_, key) in telling_lines(LineKind::Addition, &file.hunks) {
                    writers.entry((&file.path, key)).or_insert(index);
                }
            }
        }
        // The newest commit of the work that the target got something from.
        let mut newest = usize::MAX;
        for item in pending {
            let path = item.result.path.as_str();
            let Some(hunk) = &item.hunk else {
                if item.lost.is_empty() {
                    newest = newest.min(own.iter().position(|commit| commit.files.iter().any(|file| file.path == path)).unwrap_or(usize::MAX));
                }
                continue;
            };
            let gone: HashSet<usize> = item.lost.iter().filter(|lost| !lost.is_deletion).flat_map(|lost| &lost.lines).map(|line| line.number).collect();
            for line in hunk.lines.iter().filter(|line| line.kind == LineKind::Addition && !gone.contains(&line.new_number.unwrap_or(0))) {
                let key = canonical::line(line.text.as_bytes());
                if is_distinctive(&key) {
                    newest = newest.min(writers.get(&(path, key)).copied().unwrap_or(usize::MAX));
                }
            }
        }
        for result in &mut results {
            let index = result.introduced_by.as_ref().and_then(|by| own.iter().position(|commit| commit.oid == by.oid));
            result.was_included = index.is_some_and(|index| index >= newest);
        }
        Ok(results)
    }

    /// Turns "never arrived" into a status that fits the kind of work.
    fn settle(&self, mut verdict: Verdict, segment: &Segment, most_arrived: bool, half_arrived: bool) -> Verdict {
        if verdict.status.is_some() {
            return verdict;
        }
        let target = &self.target_name;
        let (status, reason) = match &segment.relation {
            Relation::Merged(merge) => {
                verdict.commit.get_or_insert_with(|| merge.clone());
                (LandedStatus::Missing, format!("Merge {} brought this work in but left this part out.", merge.title()))
            }
            Relation::Branch if most_arrived => (LandedStatus::Missing, format!("Other work from here is in {target}, but not this part.")),
            Relation::Branch => (LandedStatus::NeverMerged, format!("This work was not merged into {target}.")),
            Relation::Uncommitted => (LandedStatus::Uncommitted, "This change is only in the working files.".into()),
            Relation::Stash => (LandedStatus::Uncommitted, "This change is only in a stash.".into()),
            Relation::Dropped { event, evidence: DropEvidence::Rebase } => (LandedStatus::Missing, event.clone()),
            Relation::Dropped { event, evidence: DropEvidence::Reset } => (LandedStatus::Unclear, event.clone()),
            Relation::Dropped { event, .. } if half_arrived => {
                (LandedStatus::Unclear, format!("{event} Most of it is in {target}, so this may be an earlier version."))
            }
            Relation::Dropped { event, .. } => (LandedStatus::Missing, event.clone()),
            Relation::Checkpoint { current: None } => (LandedStatus::Missing, "Only a checkpoint still has this change.".into()),
            Relation::Checkpoint { .. } => {
                (LandedStatus::Unclear, "Only a checkpoint still has this change. It was taken out of the worktree later, on purpose or not.".into())
            }
        };
        verdict.never_arrived = true;
        verdict.status = Some(status);
        verdict.reason = if verdict.reason.is_empty() { reason } else { format!("{reason} {}", verdict.reason) };
        verdict
    }

    /// Where each change came from.
    fn name_origins(&self, mut results: Vec<ChangeResult>, segment: &Segment) -> Found<Vec<ChangeResult>> {
        let is_open = |result: &&mut ChangeResult| result.status != LandedStatus::Landed;
        let paths: Vec<String> = results.iter().filter(|result| result.status != LandedStatus::Landed).map(|result| result.path.clone()).collect();
        let Some(commits) = segment.commits.as_ref().filter(|_| !paths.is_empty()) else { return Ok(results) };
        let own = self.own_history(commits, paths.iter().map(String::as_str))?;
        for result in results.iter_mut().filter(is_open) {
            let wanted: HashSet<Vec<u8>> = result.lines.iter().filter(|line| line.is_missing).map(|line| canonical::line(line.text.as_bytes())).collect();
            let files = |commit: &'_ Commit| commit.files.iter().filter(|file| file.path == result.path).flat_map(|file| &file.hunks).flat_map(|hunk| &hunk.lines).any(|line| {
                line.kind != LineKind::Context && wanted.contains(&canonical::line(line.text.as_bytes()))
            });
            let touching = || own.iter().filter(|commit| commit.files.iter().any(|file| file.path == result.path));
            result.introduced_by = touching().find(|commit| files(commit)).or(touching().next()).cloned();
        }
        Ok(results)
    }
}

/// In one hunk, a merge can drop a line, a revert take back the next one, and somebody who knew it change the one after
/// that. So each commit that made lines go away gets a result of its own.
fn parts(settled: Part) -> Vec<Part> {
    fn add<'a>(item: (&'a Lost, Verdict), parts: &mut Vec<Part<'a>>) {
        let oid = |verdict: &Verdict| verdict.commit.as_ref().map(|commit| commit.oid.clone());
        let same = oid(&item.1);
        match parts.iter_mut().find(|part| oid(&part[0].1) == same) {
            Some(part) => part.push(item),
            None => parts.push(vec![item]),
        }
    }
    let (mut dropped, mut taken_back, mut others): (Vec<Part>, Vec<Part>, Part) = (Vec::new(), Vec::new(), Vec::new());
    for item in settled {
        if !item.1.is_gone() {
            others.push(item);
        } else if item.1.is_taken_back() {
            add(item, &mut taken_back);
        } else {
            add(item, &mut dropped);
        }
    }
    match dropped.first_mut() {
        Some(first) => first.extend(others),
        None if !others.is_empty() => dropped.push(others),
        None => {}
    }
    dropped.extend(taken_back);
    dropped
}

fn result_of(parts: &Part, item: &Pending, is_guess: bool) -> ChangeResult {
    let worst = parts.iter().map(|(_, verdict)| verdict).min_by_key(|verdict| (verdict.settled(), verdict.is_known)).expect("a part has something in it");
    let status = worst.settled();
    let mut result = item.result.clone();
    if let Some(hunk) = &item.hunk {
        // Lines next to these that were only changed later are not part of the loss, unless an old copy undid them all.
        let about = parts.iter().filter(|(_, verdict)| worst.is_old_copy || verdict.settled() == status).map(|(lost, verdict)| {
            let mut part = (*lost).clone();
            if let (false, Some(only)) = (worst.is_old_copy, &verdict.only) {
                part.lines.retain(|line| only.contains(&line.number));
            }
            part
        });
        result = Pending::of_hunk(&item.lost[0].change, hunk, about.collect()).result;
    }
    result.status = if is_guess { status.max(LandedStatus::Unclear) } else { status };
    result.reason = worst.reason.clone();
    result.later = worst.commit.clone();
    result.is_old_copy = worst.is_old_copy;
    result.is_announced = worst.is_announced;
    result.is_taken_back = worst.is_taken_back();
    (result.is_known, result.never_arrived) = (worst.is_known, worst.never_arrived);
    for (lost, verdict) in parts.iter().filter(|(lost, _)| !lost.is_deletion) {
        let mut part = (*lost).clone();
        let is_change = verdict.settled() == LandedStatus::ChangedLater || (verdict.settled() == LandedStatus::Unclear && verdict.is_known);
        part.lines.retain(|line| match &verdict.only {
            Some(only) => !only.contains(&line.number),
            None => is_change,
        });
        result.changed += if part.lines.is_empty() { 0 } else { part.block().len() };
    }
    if result.status == LandedStatus::Missing && is_lockfile(&item.result.path) {
        result.status = LandedStatus::Unclear;
        result.reason += " This is a lock file that tools rewrite, so it may still be right.";
    }
    result
}

/// A commit that was made from an old copy undoes everything that had arrived in the meantime, so what it removed without a
/// trace in the same go was lost in the same way.
pub fn spread_old_copies(mut results: Vec<ChangeResult>) -> Vec<ChangeResult> {
    let mut old_copies: HashMap<String, HashSet<String>> = HashMap::new();
    for result in results.iter().filter(|result| result.is_old_copy) {
        let oid = result.later.as_ref().map(|later| later.oid.clone()).unwrap_or_default();
        old_copies.entry(oid).or_default().insert(result.path.clone());
    }
    for result in results.iter_mut().filter(|result| !result.is_announced) {
        let Some(later) = &result.later else { continue };
        let Some(paths) = old_copies.get(&later.oid) else { continue };
        if result.status == LandedStatus::Unclear || (result.status == LandedStatus::ChangedLater && paths.contains(&result.path)) {
            result.reason = format!("Commit {} wrote back an old copy of files that had changed since.", later.title());
            result.status = LandedStatus::Missing;
        }
    }
    results
}
