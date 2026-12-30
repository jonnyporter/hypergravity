//! The way of finished work from the commit that ended it to the target, one commit after the other.

use super::canonical::{is_distinctive, CanonicalFile};
use super::reader::{Found, RawChange, EXACT};
use super::run::LandedRun;
use super::segment::{ChangeGroup, Commit};
use crate::git::diff::{DiffFile, DiffHunk};
use std::collections::{HashMap, HashSet};
use std::ops::{Add, AddAssign};
use std::sync::Arc;

/// Lines of one file that were added and removed.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Hash)]
pub struct LineCount {
    pub added: usize,
    pub removed: usize,
}

impl Add for LineCount {
    type Output = LineCount;

    fn add(self, other: LineCount) -> LineCount {
        LineCount { added: self.added + other.added, removed: self.removed + other.removed }
    }
}

impl AddAssign for LineCount {
    fn add_assign(&mut self, other: LineCount) {
        *self = *self + other;
    }
}

/// One commit on the way. Each of them has the finished work among its ancestors.
#[derive(Debug, PartialEq)]
pub struct Step {
    pub oid: String,
    /// The parent through which the work came.
    pub from: String,
    /// The other sides of a merge.
    pub others: Vec<String>,
    is_first_parent: bool,
}

#[derive(Debug, Default)]
pub struct Route {
    pub steps: Vec<Arc<Step>>,
    /// All commits up to the end that have the start among their ancestors, and the start itself.
    pub members: HashSet<String>,
}

/// What one step did to one file.
#[derive(Debug)]
pub struct Edit {
    /// Which step of the way it is.
    pub position: usize,
    pub step: Arc<Step>,
    pub commit: Commit,
    pub file: DiffFile,
    pub map: LineMap,
}

/// A line that a step wrote into some file.
#[derive(Debug)]
pub struct NewLine {
    pub path: String,
    pub number: usize,
    pub above: Option<Vec<u8>>,
    pub below: Option<Vec<u8>>,
    pub letters: Vec<u8>,
}

impl LandedRun {
    /// The commits between two, the oldest first. Nothing when the first is not among the ancestors of the second.
    pub fn route(&self, start: &str, end: &str) -> Found<Option<Arc<Route>>> {
        self.cached(|cache| &mut cache.routes, format!("{start} {end}"), || Ok(self.find_route(start, end)?.map(Arc::new)))
    }

    /// All commits on any way between two.
    pub fn members(&self, start: &str, end: &str) -> Found<HashSet<String>> {
        Ok(self.route(start, end)?.map(|route| route.members.clone()).unwrap_or_default())
    }

    fn find_route(&self, start: &str, end: &str) -> Found<Option<Route>> {
        let mut route = Route { steps: Vec::new(), members: HashSet::from([start.to_string()]) };
        if start == end {
            return Ok(Some(route));
        }
        let mut parents: HashMap<String, Vec<String>> = HashMap::new();
        for line in self.git.lines(&["rev-list", "--ancestry-path", "--parents", &format!("{start}..{end}"), "--"])? {
            let mut fields = line.split_whitespace().map(str::to_string);
            parents.extend(fields.next().map(|oid| (oid, fields.collect())));
        }
        route.members.extend(parents.keys().cloned());
        let mut current = end;
        while current != start {
            let Some(all) = parents.get(current) else { return Ok(None) };
            let Some(mut index) = all.iter().position(|parent| route.members.contains(parent)) else { return Ok(None) };
            // A fast-forward can put the previous target on the second side. Follow its edits when both parents knew the work.
            if all[index + 1..].iter().any(|parent| route.members.contains(parent)) {
                let previous = self.previous_target()?;
                let prior = previous.get(current).filter(|prior| route.members.contains(*prior));
                index = prior.and_then(|prior| all.iter().position(|parent| parent == prior)).unwrap_or(index);
            }
            let others = all.iter().enumerate().filter(|(place, _)| *place != index).map(|(_, parent)| parent.clone()).collect();
            route.steps.push(Arc::new(Step { oid: current.to_string(), from: all[index].clone(), others, is_first_parent: index == 0 }));
            current = &all[index];
        }
        route.steps.reverse();
        Ok(Some(route))
    }

    /// Where the target was before each of its newest moves.
    fn previous_target(&self) -> Found<Arc<HashMap<String, String>>> {
        let known = self.cache().previous_target.clone();
        if let Some(known) = known {
            return Ok(known);
        }
        let log = self.git.run(&["rev-list", "--walk-reflogs", "--max-count=1000", &self.target_name, "--"])?.text();
        let tips: Vec<&str> = log.split('\n').filter(|line| !line.is_empty()).collect();
        let mut previous = HashMap::new();
        for pair in tips.windows(2) {
            previous.entry(pair[0].to_string()).or_insert_with(|| pair[1].to_string());
        }
        Ok(self.cache().previous_target.insert(Arc::new(previous)).clone())
    }

    /// The steps that touched a file. All files of the work are read in one go.
    pub fn edits(&self, path: &str, start: &str, end: &str) -> Found<Vec<Arc<Edit>>> {
        let key = format!("{start} {end}");
        let wanted: Vec<String> = {
            let cache = self.cache();
            let known = cache.edits.get(&key);
            if let Some(edits) = known.and_then(|known| known.get(path)) {
                return Ok(edits.clone());
            }
            let all = cache.followed.iter().map(String::as_str).filter(|other| *other != path).chain([path]);
            let mut wanted: Vec<String> = all.filter(|path| !known.is_some_and(|known| known.contains_key(*path))).map(str::to_string).collect();
            wanted.sort();
            wanted
        };
        let mut found: HashMap<String, Vec<Arc<Edit>>> = wanted.iter().map(|path| (path.clone(), Vec::new())).collect();
        let route = self.route(start, end)?;
        let steps = route.as_ref().map(|route| route.steps.as_slice()).unwrap_or_default();
        let mut add = |files: &[DiffFile], position: usize, commit: &Commit| {
            for file in files {
                if let Some(edits) = found.get_mut(&file.path) {
                    let step = steps[position].clone();
                    edits.push(Arc::new(Edit { position, step, commit: commit.clone(), file: file.clone(), map: LineMap::new(&file.hunks) }));
                }
            }
        };
        let mut first = 0;
        while first < steps.len() {
            let mut last = first;
            if steps[first].is_first_parent {
                while steps.get(last + 1).is_some_and(|step| step.is_first_parent) {
                    last += 1;
                }
                let positions: HashMap<&str, usize> = (first..=last).map(|index| (steps[index].oid.as_str(), index)).collect();
                let range = format!("{}..{}", steps[first].from, steps[last].oid);
                let options = ["--first-parent", "--diff-merges=first-parent", "-U0"];
                for commit in self.wide.history(&[&range], &options, Some(&wanted), 64 * 1024 * 1024)?.into_iter().rev() {
                    if let Some(position) = positions.get(commit.oid.as_str()) {
                        let commit = Arc::new(commit);
                        add(&commit.files, *position, &commit);
                    }
                }
            } else {
                let files = self.wide.diff(&steps[first].from, &steps[first].oid, &EXACT, Some(&wanted))?;
                if !files.is_empty() {
                    if let Some(commit) = self.git.commit(&steps[first].oid)? {
                        add(&files, first, &commit.into());
                    }
                }
            }
            first = last + 1;
        }
        let mut cache = self.cache();
        let known = cache.edits.entry(key).or_default();
        for (path, edits) in found {
            known.entry(path).or_insert(edits);
        }
        Ok(known.get(path).cloned().unwrap_or_default())
    }

    /// The same file under another name.
    pub fn renamed(&self, path: &str, step: &Step) -> Found<Option<RawChange>> {
        Ok(self.raw_changes(&step.from, &step.oid)?.iter().find(|change| change.old_path.as_deref() == Some(path)).cloned())
    }

    pub fn merge_bases(&self, first: &str, second: &str) -> Found<Vec<String>> {
        self.cached(|cache| &mut cache.bases, format!("{first} {second}"), || {
            let output = self.git.run(&["merge-base", "--all", first, second])?;
            Ok(output.text().split('\n').filter(|line| !line.is_empty()).take(5).map(str::to_string).collect())
        })
    }
}

/// The same line in the same surroundings. Short ones and those that every program is full of need a neighbour that came
/// along.
pub fn is_same_place(old: &CanonicalFile, index: usize, new: &CanonicalFile, other: usize) -> bool {
    let (own, theirs) = (old.neighbours(index), new.neighbours(other));
    if (own.0.is_some() && own.0 == theirs.0) || (own.1.is_some() && own.1 == theirs.1) || own == (None, None) {
        return true;
    }
    is_distinctive(old.key(index)) && old.heading(index) == new.heading(other)
}

#[derive(Debug, Clone, Copy)]
struct Shift {
    old: usize,
    old_count: usize,
    new: usize,
    new_count: usize,
}

/// Where lines are after a change.
#[derive(Debug, Clone)]
pub struct LineMap(Vec<Shift>);

impl LineMap {
    pub fn new(hunks: &[DiffHunk]) -> LineMap {
        // Where one side has no lines, Git names the one before.
        let first = |start: usize, count: usize| if count == 0 { start + 1 } else { start };
        LineMap(hunks.iter().map(|hunk| Shift {
            old: first(hunk.old_start, hunk.old_count),
            old_count: hunk.old_count,
            new: first(hunk.new_start, hunk.new_count),
            new_count: hunk.new_count,
        }).collect())
    }

    pub fn of_groups(groups: &[ChangeGroup]) -> LineMap {
        let (mut added, mut removed) = (0, 0);
        LineMap(groups.iter().map(|group| {
            let shift = Shift { old: group.position + removed - added, old_count: group.removed.len(), new: group.position, new_count: group.added.len() };
            (added, removed) = (added + group.added.len(), removed + group.removed.len());
            shift
        }).collect())
    }

    /// The way back.
    pub fn reversed(&self) -> LineMap {
        LineMap(self.0.iter().map(|hunk| Shift { old: hunk.new, old_count: hunk.new_count, new: hunk.old, new_count: hunk.old_count }).collect())
    }

    /// The number after the change, or the hunk that took the line out.
    fn find(&self, number: usize) -> Result<usize, Shift> {
        let (mut added, mut removed) = (0, 0);
        for hunk in &self.0 {
            if number < hunk.old {
                break;
            }
            if number < hunk.old + hunk.old_count {
                return Err(*hunk);
            }
            (added, removed) = (added + hunk.new_count, removed + hunk.old_count);
        }
        Ok((number + added).saturating_sub(removed))
    }

    /// Nothing when the line was taken out or changed.
    pub fn place(&self, number: usize) -> Option<usize> {
        self.find(number).ok()
    }

    /// All of these lines, or nothing when one of them is gone.
    pub fn places(&self, numbers: &[usize]) -> Option<Vec<usize>> {
        numbers.iter().map(|number| self.place(*number)).collect()
    }

    /// The same two lines, or the nearest ones above the first and below the second that are still there.
    pub fn edges(&self, numbers: [usize; 2]) -> [usize; 2] {
        [
            self.find(numbers[0]).unwrap_or_else(|hunk| hunk.new - 1),
            self.find(numbers[1]).unwrap_or_else(|hunk| hunk.new + hunk.new_count),
        ]
    }
}
