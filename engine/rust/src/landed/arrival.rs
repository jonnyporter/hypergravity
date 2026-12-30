//! Whether one piece of work is in the target.

use super::model::{Arrival, ArrivalState, LandedStatus};
use super::places::branch_name;
use super::reader::{short, Found, Stop};
use super::route::LineCount;
use super::run::{LandedRun, Rival};
use super::segment::{ChangeResult, Relation, Segment};
use super::source::Source;
use super::survey::Survey;
use std::collections::{BTreeMap, BTreeSet, HashSet};

/// The answer, the lines of each file that are no part of the work after all, and the files of which the target had
/// something without a merge.
#[derive(Default)]
pub struct Compared {
    pub arrival: Arrival,
    pub uncounted: BTreeMap<String, LineCount>,
    pub held: BTreeSet<String>,
}

/// A branch goes on after part of it was brought in. What never arrived is simply still open.
fn is_lost(segment: &Segment, change: &ChangeResult) -> bool {
    let is_brought_in = segment.can_be_followed() || !change.never_arrived || change.was_included;
    !matches!(segment.relation, Relation::Uncommitted) && (change.is_taken_back || (change.status == LandedStatus::Missing && is_brought_in))
}

fn is_open(segment: &Segment, change: &ChangeResult) -> bool {
    match segment.relation {
        Relation::Uncommitted => change.is_taken_back || !matches!(change.status, LandedStatus::Landed | LandedStatus::ChangedLater),
        _ => !is_lost(segment, change) && change.status.is_outstanding(),
    }
}

impl Survey {
    /// Compares one piece of work. What else happened in the repository is only read when something is not there: it
    /// explains a loss, and collecting it takes long in a large repository.
    pub fn arrival(&mut self, segments: &[Segment], source: &Source, lines: usize, is_thorough: bool) -> Found<Compared> {
        let mut result = Compared { arrival: Arrival { state: ArrivalState::Open, lines, ..Arrival::default() }, ..Compared::default() };
        match self.compare_with_target(segments, source, is_thorough, &mut result) {
            Err(Stop::TimeLimit | Stop::TooLarge) => (result.arrival.state, result.arrival.is_complete) = (ArrivalState::Unclear, false),
            other => other?,
        }
        Ok(result)
    }

    fn compare_with_target(&mut self, segments: &[Segment], source: &Source, is_thorough: bool, result: &mut Compared) -> Found<()> {
        let mut run = self.start()?;
        let evaluate = |run: &LandedRun| -> Found<Vec<(usize, ChangeResult)>> {
            let mut found = Vec::new();
            for (index, segment) in segments.iter().enumerate() {
                found.extend(run.evaluate(segment)?.into_iter().map(|change| (index, change)));
            }
            Ok(found)
        };
        let mut changes = evaluate(&run)?;
        if changes.iter().any(|(_, change)| !matches!(change.status, LandedStatus::Landed | LandedStatus::NeverMerged | LandedStatus::Uncommitted)) {
            let fork = segments.last().and_then(|segment| segment.fork.as_deref());
            let former = if is_thorough { self.former_commits()?.all } else { Vec::new() };
            let tips: Vec<&str> = segments.iter().map(|segment| segment.tip.as_str()).collect();
            run.set_surroundings(self.rivals_since(fork, &tips)?, &former, Vec::new());
            changes = evaluate(&run)?;
        }

        let (mut lost, mut open, mut others): (Vec<ChangeResult>, Vec<ChangeResult>, Vec<ChangeResult>) = (vec![], vec![], vec![]);
        let arrival = &mut result.arrival;
        arrival.changed = changes.iter().filter(|(_, change)| !change.is_taken_back).map(|(_, change)| change.changed).sum();
        for (index, change) in changes {
            let list = if is_lost(&segments[index], &change) {
                &mut lost
            } else if is_open(&segments[index], &change) {
                &mut open
            } else {
                &mut others
            };
            list.push(change);
        }
        arrival.state = if !open.is_empty() {
            // Bringing it in can still put right what was lost before.
            ArrivalState::Open
        } else if !lost.is_empty() {
            ArrivalState::Lost
        } else if others.iter().any(|change| change.status == LandedStatus::Unclear && !change.is_known) {
            ArrivalState::Unclear
        } else {
            ArrivalState::Arrived
        };
        let mut per_commit: BTreeMap<&str, usize> = BTreeMap::new();
        for change in &lost {
            let count = change.count.max(1);
            arrival.missing += count;
            if let Some(later) = &change.later {
                *per_commit.entry(&later.oid).or_default() += count;
            }
        }
        let worst = per_commit.iter().rev().max_by_key(|(_, count)| **count).map(|(oid, _)| *oid);
        arrival.lost_in = lost.iter().filter_map(|change| change.later.as_ref()).find(|later| Some(later.oid.as_str()) == worst).map(|later| later.summary());
        // A change that never arrived is still open, even alongside a real loss.
        for change in open.iter_mut().filter(|change| change.status == LandedStatus::Missing) {
            change.status = LandedStatus::NeverMerged;
        }
        others.retain(|change| matches!(change.status, LandedStatus::Unclear | LandedStatus::ChangedLater));
        arrival.findings = lost.iter().chain(&open).chain(&others).enumerate().map(|(number, change)| source.finding(change, number)).collect();
        let cache = run.cache();
        for (path, count) in cache.uncounted.values().flatten() {
            *result.uncounted.entry(path.clone()).or_default() += *count;
        }
        result.held = cache.held_paths.clone();
        drop(cache);
        arrival.lines = arrival.lines.saturating_sub(result.uncounted.values().map(|count| count.added).sum());
        if self.is_shallow && matches!(arrival.state, ArrivalState::Lost | ArrivalState::Unclear) && self.is_cut(segments)? {
            (arrival.state, arrival.is_complete) = (ArrivalState::Unclear, false);
        }
        Ok(())
    }

    /// Whether the history that matters here ends in a commit whose parents were left out when this was cloned.
    fn is_cut(&self, segments: &[Segment]) -> Found<bool> {
        let place = self.git.line(&["rev-parse", "--git-path", "shallow"])?;
        let Some(told) = place.and_then(|place| std::fs::read_to_string(self.git.folder.join(place)).ok()) else { return Ok(true) };
        let ends: HashSet<&str> = told.lines().filter(|line| !line.is_empty()).collect();
        for segment in segments {
            let Some(base) = &segment.base else { return Ok(true) };
            if matches!(segment.relation, Relation::Uncommitted) {
                continue;
            }
            let commits = self.git.lines(&["rev-list", &self.target.commit.oid, &segment.tip, &format!("^{base}"), "--"])?;
            if commits.iter().any(|commit| ends.contains(commit.as_str())) {
                return Ok(true);
            }
        }
        Ok(false)
    }

    /// Other work that went into the target since then, or is on a branch. One of them may have replaced something.
    fn rivals_since(&self, fork: Option<&str>, except: &[&str]) -> Found<Vec<Rival>> {
        let mut result: Vec<Rival> = Vec::new();
        let merges = self.mainline.iter().take_while(|(oid, _)| Some(oid.as_str()) != fork).filter(|(_, parents)| parents.len() > 1);
        for (oid, parents) in merges.take(50) {
            for side in parents[1..].iter().filter(|side| !except.contains(&side.as_str())) {
                let Some(base) = self.git.line(&["merge-base", &parents[0], side])?.filter(|base| base != side) else { continue };
                let subject = self.git.commit(oid)?.map(|commit| commit.subject).unwrap_or_default();
                result.push(Rival { name: branch_name(&subject).unwrap_or_else(|| short(side).to_string()), base, tip: side.clone() });
            }
        }
        for line in self.git.lines(&["for-each-ref", "--format=%(objectname) %(refname:short)", "--sort=-committerdate", "--count=30", "refs/heads"])? {
            let Some((tip, name)) = line.split_once(' ') else { continue };
            if except.contains(&tip) || name == self.target.name || result.iter().any(|rival| rival.tip == tip) {
                continue;
            }
            let Some(base) = self.fork_of(tip)?.filter(|base| base != tip) else { continue };
            result.push(Rival { name: name.to_string(), base, tip: tip.to_string() });
        }
        Ok(result)
    }
}
