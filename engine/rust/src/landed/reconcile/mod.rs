//! Looks again at work that crossed a merge which did not know about it. Such a merge can leave out a permission or a small
//! change without a trace, and a line that somebody moved by hand while merging can look lost although it is there.

mod arrived;
mod drops;
mod history;
mod left_out;
mod merges;
mod moves;
#[cfg(test)]
mod tests;
mod text;

use super::model::{Arrival, ArrivalState, ChangeKind, ChangedFile, FileKind, FolderFacts, LandedStatus, Stretch};
use crate::error::{Error, Result};
use history::{Checked, FileState, History, RawFile, Route, Step};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::Path;
use std::rc::Rc;
use std::time::Instant;

const MOST_FILES: usize = 4000;

/// Why a look at the history ended before its end.
#[derive(Debug)]
pub enum CheckStop {
    TimeLimit,
    TooLarge,
    Other(Error),
}

impl From<Error> for CheckStop {
    fn from(error: Error) -> CheckStop {
        CheckStop::Other(error)
    }
}

/// Finds permissions and exact changes that a merge left out, also under a new name of the file, and takes back false alarms
/// about lines that arrived. `range_paths` are the only files that count, if there are any.
pub fn reconcile_arrival(facts: &mut FolderFacts, range_paths: Option<&BTreeSet<String>>, deadline: Instant) -> Result<()> {
    let is_settled = matches!(facts.arrival.state, ArrivalState::Open | ArrivalState::Nothing);
    let Some(target_tip) = facts.target_tip.clone().filter(|_| facts.arrival.is_complete && !is_settled && !facts.stretches.is_empty()) else { return Ok(()) };
    let root = facts.root.clone();
    let mut look = Look { history: History::new(Path::new(&root), deadline), arrival: facts.arrival.clone(), did_change: false, added_unclear: false };
    match look.go(facts, &target_tip, range_paths) {
        Ok(()) => {}
        Err(CheckStop::Other(error)) => return Err(error),
        Err(CheckStop::TimeLimit | CheckStop::TooLarge) => {
            look.arrival.is_complete = false;
            if look.arrival.state == ArrivalState::Arrived {
                look.arrival.state = ArrivalState::Unclear;
            }
        }
    }
    facts.arrival = look.arrival;
    Ok(())
}

/// Whether a merge between this commit and the target did not know about it.
pub fn has_ignorant_merge(root: &str, tip: &str, target_tip: &str, deadline: Instant) -> std::result::Result<bool, CheckStop> {
    if tip == target_tip {
        return Ok(false);
    }
    let mut history = History::new(Path::new(root), deadline);
    let start = if history.is_ancestor(tip, target_tip)? { Some(tip.to_string()) } else { history.merge_base(tip, target_tip)?.filter(|base| base != target_tip) };
    let Some(start) = start else { return Ok(false) };
    Ok(history.route(&start, target_tip)?.is_some_and(|route| route.ignorant_merges().next().is_some()))
}

/// What all steps of one look share.
struct Look<'a> {
    history: History<'a>,
    arrival: Arrival,
    did_change: bool,
    /// Something is now in doubt that was not before.
    added_unclear: bool,
}

/// A stretch of work with a merge on its way to the target that did not know about it.
struct Crossing {
    base: String,
    tip: String,
    /// Where the way to the target starts: the tip, or the commit of the target that already had the work.
    start: String,
    is_held: bool,
    target: String,
    changes: Vec<RawFile>,
    by_path: HashMap<String, usize>,
    route: Rc<Route>,
    merges: HashMap<String, Step>,
    /// The newest commit of the work, when it came after this stretch.
    end_tip: Option<String>,
    /// The commits of the newer stretches.
    later: HashSet<String>,
}

impl Crossing {
    fn any_change(&self, path: &str) -> Option<&RawFile> {
        self.by_path.get(path).map(|index| &self.changes[*index])
    }

    /// The change to a file that is still there and can be read.
    fn change(&self, path: &str) -> Option<&RawFile> {
        self.any_change(path).filter(|change| !change.is_deleted() && !change.is_submodule())
    }

    /// The file just before and just after a merge. Nothing when there is no way to it.
    fn around(&self, history: &mut History, start: &FileState, merge: &str) -> Checked<Option<(Option<FileState>, Option<FileState>)>> {
        let mut states = if let Some(index) = self.route.steps.iter().position(|step| step.oid == merge) {
            history.trace(start, &self.route.steps[..=index])?
        } else if let Some(route) = history.route(&self.start, merge)? {
            history.trace(start, &route.steps)?
        } else {
            return Ok(None);
        };
        let Some(after) = states.pop() else { return Ok(None) };
        Ok(Some((states.pop().unwrap_or_else(|| Some(start.clone())), after)))
    }

    /// The file where the way to the target starts.
    fn start_of(&self, history: &mut History, change: &RawFile) -> Checked<Option<FileState>> {
        if !self.is_held {
            return Ok(Some(change.state()));
        }
        if let Some(state) = history.file(&change.path, &self.start)? {
            return Ok(Some(state));
        }
        let changes = history.changes(&self.tip, &self.start)?;
        Ok(changes.iter().find(|file| file.old_path.as_ref() == Some(&change.path) && !file.is_deleted()).map(RawFile::state))
    }
}

impl Look<'_> {
    fn go(&mut self, facts: &FolderFacts, target_tip: &str, range_paths: Option<&BTreeSet<String>>) -> Checked<()> {
        let empty = self.history.empty_tree()?;
        self.name_pure_renames(facts, &empty)?;
        let end_tip = &facts.stretches[0].tip;
        let mut later: HashSet<String> = HashSet::new();
        let mut crossings = Vec::new();
        for (index, stretch) in facts.stretches.iter().enumerate() {
            self.history.check()?;
            if let Some(mut crossing) = self.crossing(stretch, &empty, target_tip, range_paths, &later)? {
                if !crossing.is_held && index > 0 && self.history.is_ancestor(&stretch.tip, end_tip)? {
                    crossing.end_tip = Some(end_tip.clone());
                }
                if !crossing.is_held {
                    arrived::clear_false_alarms(self, &crossing)?;
                    merges::recheck_renamed(self, &crossing)?;
                }
                merges::recheck_restored_imports(self, &crossing)?;
                crossings.push(crossing);
            }
            if index + 1 < facts.stretches.len() && !stretch.is_within {
                later.extend(self.history.commits_between(stretch.base.as_deref(), &stretch.tip)?);
            }
        }
        // Only when all that is there is settled can a moved line be told from a second loss.
        let known = moves::whole_findings(self, &facts.stretches, &empty)?;
        let mut ledger = moves::Ledger::new(known, self.arrival.findings.len());
        for crossing in &crossings {
            left_out::add_modes(self, crossing)?;
            left_out::add_hunks(self, crossing, &mut ledger)?;
        }
        self.did_change |= ledger.drop_moved(&mut self.arrival);
        if self.did_change {
            recount(&mut self.arrival, self.added_unclear);
        }
        Ok(())
    }

    /// Nothing when every merge on the way knew about the work.
    fn crossing(
        &mut self, stretch: &Stretch, empty: &str, target_tip: &str, range_paths: Option<&BTreeSet<String>>, later: &HashSet<String>,
    ) -> Checked<Option<Crossing>> {
        let base = stretch.base.as_deref().unwrap_or(empty);
        if base == stretch.tip {
            return Ok(None);
        }
        let start = stretch.held_by.as_ref().unwrap_or(&stretch.tip);
        let is_held = stretch.held_by.is_some();
        if (is_held && (start == base || *start == stretch.tip)) || !self.history.is_ancestor(start, target_tip)? {
            return Ok(None);
        }
        let Some(route) = self.history.route(start, target_tip)? else { return Ok(None) };
        let merges: HashMap<String, Step> = route.ignorant_merges().filter(|step| !later.contains(&step.oid)).map(|step| (step.oid.clone(), step)).collect();
        if merges.is_empty() {
            return Ok(None);
        }
        let changes = self.changes_of(base, &stretch.tip)?;
        let counts = |change: &&RawFile| {
            range_paths.is_none_or(|paths| paths.contains(&change.path) || change.old_path.as_ref().is_some_and(|path| paths.contains(path)))
        };
        let changes: Vec<RawFile> = changes.iter().filter(counts).cloned().collect();
        let mut by_path = HashMap::new();
        for (index, change) in changes.iter().enumerate() {
            by_path.entry(change.path.clone()).or_insert(index);
        }
        Ok(Some(Crossing {
            base: base.to_string(),
            tip: stretch.tip.clone(),
            start: start.clone(),
            is_held,
            target: target_tip.to_string(),
            changes,
            by_path,
            route,
            merges,
            end_tip: None,
            later: later.clone(),
        }))
    }

    fn changes_of(&mut self, base: &str, tip: &str) -> Checked<Rc<Vec<RawFile>>> {
        let changes = self.history.changes(base, tip)?;
        if changes.len() > MOST_FILES { Err(CheckStop::TooLarge) } else { Ok(changes) }
    }

    /// Git tells a file that was moved, with another one written at its old place, as a new file with all its lines. When
    /// such a file is gone, only its name is lost.
    fn name_pure_renames(&mut self, facts: &FolderFacts, empty: &str) -> Checked<()> {
        let is_pure = |file: &&ChangedFile| file.kind == FileKind::Renamed && file.added == Some(0) && file.removed == Some(0);
        let mut renames: HashMap<&str, &str> = HashMap::new();
        for file in facts.files.iter().filter(is_pure) {
            if let Some(old_path) = &file.old_path {
                renames.entry(&file.path).or_insert(old_path);
            }
        }
        if !self.arrival.findings.iter().any(|finding| finding.is_gone() && finding.kind == ChangeKind::NewFile && renames.contains_key(finding.path.as_str())) {
            return Ok(());
        }
        let mut proven: HashMap<&str, &str> = HashMap::new();
        for stretch in &facts.stretches {
            self.history.check()?;
            let base = stretch.base.as_deref().unwrap_or(empty);
            if base == stretch.tip {
                continue;
            }
            let changes = self.changes_of(base, &stretch.tip)?;
            let change = |path: &str| changes.iter().find(|change| change.path == path).filter(|change| !change.is_deleted() && !change.is_submodule());
            for (path, old_path) in &renames {
                let (added, replaced) = (change(path).filter(|change| change.is_added()), change(old_path).filter(|change| !change.is_added()));
                if added.zip(replaced).is_some_and(|(added, replaced)| replaced.old_oid == added.new_oid) {
                    proven.insert(path, old_path);
                }
            }
        }
        let named = self.arrival.findings.iter().filter(|finding| finding.is_gone() && finding.kind == ChangeKind::Rename);
        let mut named: HashSet<String> = named.map(|finding| finding.path.clone()).collect();
        let mut did_change = false;
        self.arrival.findings.retain_mut(|finding| {
            let old_path = proven.get(finding.path.as_str()).filter(|_| finding.is_gone() && finding.kind == ChangeKind::NewFile);
            let Some(old_path) = old_path else { return true };
            did_change = true;
            (finding.kind, finding.header, finding.count) = (ChangeKind::Rename, format!("renamed from {old_path}"), 0);
            (finding.lines, finding.omitted_lines) = (vec![], 0);
            named.insert(finding.path.clone())
        });
        self.did_change |= did_change;
        Ok(())
    }
}

/// Counts again what is gone, and names the commit that dropped the most.
fn recount(arrival: &mut Arrival, added_unclear: bool) {
    let mut missing = 0;
    let mut per_commit: BTreeMap<&str, usize> = BTreeMap::new();
    for finding in arrival.findings.iter().filter(|finding| finding.is_gone()) {
        let count = finding.count.max(1);
        missing += count;
        if let Some(commit) = &finding.later_commit {
            *per_commit.entry(&commit.oid).or_default() += count;
        }
    }
    let most = per_commit.values().max().copied();
    let worst = per_commit.iter().find(|(_, count)| Some(**count) == most).map(|(oid, _)| oid.to_string());
    let mut commits = arrival.findings.iter().filter(|finding| finding.is_gone()).filter_map(|finding| finding.later_commit.as_ref());
    arrival.lost_in = commits.find(|commit| Some(&commit.oid) == worst.as_ref()).cloned();
    arrival.missing = missing;
    if arrival.findings.iter().any(|finding| finding.is_gone()) {
        arrival.state = ArrivalState::Lost;
    } else if added_unclear {
        arrival.state = ArrivalState::Unclear;
    } else if arrival.state == ArrivalState::Lost {
        let is_unclear = arrival.findings.iter().any(|finding| finding.status == LandedStatus::Unclear);
        arrival.state = if is_unclear { ArrivalState::Unclear } else { ArrivalState::Arrived };
    }
}
