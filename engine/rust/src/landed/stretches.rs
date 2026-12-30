//! The parts of a piece of work: when each of them went into the target, and what the folder had taken in in between.

use super::model::{HistoryCommit, Stretch, WorkRange};
use super::reader::{Found, Reader};
use super::survey::Survey;
use crate::git::names;
use crate::task;
use std::collections::{BTreeSet, HashMap, HashSet};

/// One of the commits that the folder was on.
pub struct Moment {
    commit: String,
    /// How it got there.
    action: String,
    /// Whether it was made in this folder, and did not just come there.
    is_made_here: bool,
}

/// Whether an entry of the reflog says that a commit was made in this folder, and did not just come there.
fn is_made_there(entry: &str) -> bool {
    !entry.ends_with("Fast-forward")
        && !["checkout:", "reset:", "branch:", "clone:"].iter().any(|start| entry.starts_with(start))
        && !["(start)", "(finish)", "(abort)"].iter().any(|part| entry.contains(part))
}

fn except(commit: &str) -> Option<String> {
    Some(format!("^{commit}")).filter(|_| !commit.is_empty())
}

pub fn is_ancestor(git: &Reader, first: &str, second: &str) -> Found<bool> {
    Ok(git.run(&["merge-base", "--is-ancestor", first, second])?.succeeded())
}

/// The commits up to a tip that are not in the other ones, asked with some options.
fn commits(git: &Reader, options: &[&str], tip: &str, without: impl IntoIterator<Item = String>) -> Found<Vec<String>> {
    let without: Vec<String> = without.into_iter().collect();
    let args: Vec<&str> = ["rev-list"].iter().chain(options).copied().chain([tip]).chain(without.iter().map(String::as_str)).chain(["--"]).collect();
    git.lines(&args)
}

impl Stretch {
    pub fn new(base: Option<String>, tip: String) -> Stretch {
        Stretch { base, tip, merge: None, is_contained: true, goes_on: true, held_by: None, is_within: false, is_left_behind: false }
    }

    fn merged(base: Option<String>, tip: String, merge: Option<HistoryCommit>) -> Stretch {
        Stretch { merge, ..Stretch::new(base, tip) }
    }

    pub fn is_empty(&self) -> bool {
        self.base.as_ref() == Some(&self.tip)
    }
}

/// What the folder remembers since the work started, the newest first.
pub fn moments(git: &Reader, range: &WorkRange) -> Found<Vec<Moment>> {
    let Some(start) = range.start.as_ref().filter(|_| range.tip.is_none()) else { return Ok(Vec::new()) };
    let told = git.run(&["log", "--walk-reflogs", "--max-count=1000", "--format=%H %gs", "HEAD", "--"])?.text();
    let mut result: Vec<Moment> = told.split('\n').filter_map(|line| line.split_once(' ')).filter(|(_, action)| !action.is_empty()).map(|(commit, action)| {
        Moment { commit: commit.to_string(), action: action.to_string(), is_made_here: is_made_there(action) }
    }).collect();
    result.truncate(result.iter().rposition(|moment| moment.commit == *start).unwrap_or(result.len()));
    // Whoever merges the target into this branch somewhere else, as the helper does, moves the folder on to that merge.
    let is_moved = |moment: &Moment| !moment.is_made_here && moment.action.ends_with("Fast-forward");
    let moved: BTreeSet<String> = result.iter().filter(|moment| is_moved(moment)).map(|moment| moment.commit.clone()).collect();
    if moved.is_empty() {
        return Ok(result);
    }
    let moved: Vec<String> = moved.into_iter().collect();
    let mut parents: HashMap<String, Vec<String>> = HashMap::new();
    for line in git.lines_for(&["rev-list", "--no-walk=unsorted", "--parents", "--stdin"], &moved)? {
        let mut fields = line.split_whitespace().map(str::to_string);
        parents.extend(fields.next().map(|oid| (oid, fields.collect())));
    }
    for index in (0..result.len() - 1).rev() {
        let before = &result[index + 1];
        let is_merge_on_top = |sides: &Vec<String>| sides.len() > 1 && sides[0] == before.commit;
        if before.is_made_here && parents.get(&result[index].commit).is_some_and(is_merge_on_top) {
            result[index].is_made_here = true;
        }
    }
    Ok(result)
}

/// What is asked about: the newest commit of the work, and where the folder is.
pub struct Asked<'a> {
    pub point: &'a str,
    pub range: &'a WorkRange,
    pub branch: Option<&'a str>,
    pub moments: &'a [Moment],
}

impl Survey {
    /// The parts of the work that the target contains, the newest first. What the folder had taken in in between, by a merge
    /// or a rebase, is the work of others. Without a start, only merged stretches off the target line are followed.
    pub fn landed_stretches(&mut self, fork: Option<&str>, asked: &Asked) -> Found<Vec<Stretch>> {
        let git = self.git.clone();
        let is_target = asked.branch == Some(self.target.name.as_str());
        let mut result: Vec<Stretch> = Vec::new();
        let mut current = asked.point.to_string();
        // The folder can also have been put where the target is. Then only what was made here before that is its work.
        let mut times = asked.moments.iter().filter(|moment| moment.commit == asked.point).peekable();
        let has_only_come = !is_target && times.peek().is_some() && !times.any(|moment| moment.is_made_here);
        let before = match fork {
            Some(fork) => Some(fork),
            None if has_only_come && self.merge_that_brought(asked.point)?.is_none() => Some(asked.point),
            None => None,
        };
        if let Some(before) = before {
            let Some(earlier) = self.made_before(before, asked)? else { return Ok(result) };
            current = earlier;
        }
        for _ in 0..20 {
            let merge = self.merge_that_brought(&current)?;
            let base_of = |merge: &HistoryCommit| git.line(&["merge-base", &merge.parents[0], &current]);
            let Some(start) = asked.range.start.as_deref() else {
                let Some(merge) = merge else { return Ok(result) };
                let base = base_of(&merge)?;
                let stretch = Stretch::merged(base.clone(), current.clone(), Some((*merge).clone()));
                if !stretch.is_empty() {
                    result.push(stretch);
                }
                let Some(base) = base.filter(|base| *base != current) else { return Ok(result) };
                current = base;
                continue;
            };
            if start == current {
                if let Some(merge) = merge {
                    result.push(Stretch::merged(base_of(&merge)?, current.clone(), Some((*merge).clone())));
                }
                return Ok(result);
            }
            let is_on_target = merge.is_none() && (asked.range.tip.is_some() || is_target);
            let base = if let Some(merge) = &merge {
                let base = base_of(merge)?;
                // What was there before the start belongs to something else.
                let is_older = match base.as_deref().filter(|base| *base != start && !start.is_empty()) {
                    Some(base) => is_ancestor(&git, base, start)? && is_ancestor(&git, start, &current)?,
                    None => false,
                };
                if is_older { Some(start.to_string()) } else { base }
            } else if start.is_empty() {
                None
            } else {
                if !is_ancestor(&git, start, &current)? {
                    return Ok(result);
                }
                // What is committed on the target itself is all that was made since then.
                Some(if is_on_target { start.to_string() } else { self.base_after(&current, start)? })
            };
            if is_on_target {
                let own = |base: Option<String>, tip: String| Stretch { goes_on: false, ..Stretch::new(base, tip) };
                // Others bring their work in here as well. What was there before such a merge has to come out of it again.
                for line in commits(&git, &["--first-parent", "--merges", "--parents", "--max-count=20"], &current, base.as_deref().and_then(except))? {
                    let [merge, before, ..] = line.split_whitespace().collect::<Vec<_>>()[..] else { continue };
                    if merge != current {
                        result.push(own(Some(merge.to_string()), current));
                    }
                    current = before.to_string();
                }
                result.extend(Some(own(base.clone(), current.clone())).filter(|stretch| !stretch.is_empty()));
            } else {
                let stretch = Stretch::merged(base.clone(), current.clone(), merge.map(|merge| (*merge).clone()));
                result.extend(Some(stretch).filter(|stretch| !stretch.is_empty()));
            }
            let Some(base) = base else { return Ok(result) };
            let Some(before) = self.made_before(&base, asked)?.filter(|before| *before != current) else { return Ok(result) };
            current = before;
        }
        Ok(result)
    }

    /// The newest commit that was made here before this one, but after the start.
    fn made_before(&self, base: &str, asked: &Asked) -> Found<Option<String>> {
        let Some(start) = asked.range.start.as_deref().filter(|start| *start != base) else { return Ok(None) };
        let own: HashSet<String> = commits(&self.git, &[], base, except(start))?.into_iter().collect();
        if !asked.moments.is_empty() {
            return Ok(asked.moments.iter().find(|moment| moment.is_made_here && own.contains(&moment.commit)).map(|moment| moment.commit.clone()));
        }
        // Without a reflog, follow this commit's first-parent line for earlier merged stretches off mainline.
        let chain = commits(&self.git, &["--first-parent", "--max-count=1000"], asked.point, except(start))?;
        let mainline: HashSet<&String> = self.mainline.iter().map(|(oid, _)| oid).collect();
        Ok(chain.into_iter().find(|commit| own.contains(commit) && !mainline.contains(commit)))
    }

    /// Where a stretch of work starts when the target was simply put where the branch is. Only the reflogs still know what
    /// the target had before that.
    fn base_after(&self, tip: &str, start: &str) -> Found<String> {
        let (git, target) = (&self.git, &self.target);
        let server = git.line(&["rev-parse", "--abbrev-ref", &format!("{}@{{upstream}}", target.name)])?;
        let mut after: HashSet<String> = git.lines(&["rev-list", "--ancestry-path", &format!("{tip}..{}", target.commit.oid)])?.into_iter().collect();
        after.insert(tip.to_string());
        let mut best: Option<String> = None;
        for name in std::iter::once(&target.name).chain(&server) {
            let told = git.run(&["rev-list", "--walk-reflogs", "--max-count=1000", name, "--"])?.text();
            let Some(old) = told.split('\n').find(|commit| !commit.is_empty() && !after.contains(*commit)) else { continue };
            let Some(base) = git.line(&["merge-base", old, tip])? else { continue };
            let is_better = match &best {
                Some(known) => is_ancestor(git, known, &base)?,
                None => true,
            };
            if is_better {
                best = Some(base);
            }
        }
        match best {
            Some(best) if is_ancestor(git, start, &best)? => Ok(best),
            _ => Ok(start.to_string()),
        }
    }
}

/// Finds what the target already had of the work each time that the folder took it in.
struct Held<'a> {
    git: &'a Reader,
    start: &'a str,
    seen: HashSet<String>,
}

impl Held<'_> {
    fn files(&self, old: &str, new: &str) -> Found<HashSet<String>> {
        Ok(names(&self.git.data(&["diff-tree", "-r", "--name-only", "--no-renames", "-z", old, new])?).collect())
    }

    fn stretch(&mut self, tip: &str, other: &str, is_left_behind: bool) -> Found<Option<Stretch>> {
        if self.seen.contains(tip) {
            return Ok(None);
        }
        let Some(fork) = self.git.line(&["merge-base", tip, other])?.filter(|base| base != tip && base != other) else { return Ok(None) };
        let own = || -> Found<(String, HashSet<String>)> {
            // What was there before the start belongs to something else.
            let start = self.start;
            let is_older = fork != start && !start.is_empty() && is_ancestor(self.git, &fork, start)? && is_ancestor(self.git, start, tip)?;
            let base = if is_older { start.to_string() } else { fork.clone() };
            let files = if base == tip { HashSet::new() } else { self.files(&base, tip)? };
            Ok((base, files))
        };
        let (theirs, own) = task::both(|| self.files(&fork, other), own);
        let (theirs, (base, ours)) = (theirs?, own?);
        // Most of the time the target has not touched any of these files.
        if ours.is_disjoint(&theirs) {
            return Ok(None);
        }
        self.seen.insert(tip.to_string());
        let stretch = Stretch::new(Some(base), tip.to_string());
        Ok(Some(Stretch { is_contained: false, held_by: Some(other.to_string()), is_within: !is_left_behind, is_left_behind, ..stretch }))
    }

    fn taken_in(&mut self, tip: &str, base: &str, result: &mut Vec<Stretch>) -> Found<()> {
        let limits: BTreeSet<String> = [base, self.start].into_iter().filter_map(except).collect();
        for line in commits(self.git, &["--first-parent", "--merges", "--parents", "--max-count=20"], tip, limits)? {
            let parents: Vec<&str> = line.split_whitespace().skip(1).collect();
            for side in &parents[1..] {
                if *side == base || is_ancestor(self.git, side, base)? {
                    result.extend(self.stretch(parents[0], side, false)?);
                }
            }
        }
        Ok(())
    }

    fn add_to(&mut self, stretches: impl IntoIterator<Item = Stretch>) -> Found<Vec<Stretch>> {
        let mut result = Vec::new();
        for stretch in stretches {
            let (tip, base) = (stretch.tip.clone(), stretch.base.clone().filter(|_| stretch.goes_on));
            result.push(stretch);
            if let Some(base) = base {
                self.taken_in(&tip, &base, &mut result)?;
            }
        }
        Ok(result)
    }
}

/// The newest stretch and the older ones, which are looked for meanwhile, and what the target already had of the work each
/// time that the folder took it in. Work that was merged as one commit or picked has no merge that names it, and from then
/// on nothing between the two shows it.
pub fn with_held(
    git: &Reader, newest: Option<Stretch>, older: impl FnOnce() -> Found<Vec<Stretch>> + Send, start: &str, moments: &[Moment], target: &str,
) -> Found<Vec<Stretch>> {
    let mut held = Held { git, start, seen: HashSet::new() };
    let (older, newest) = task::both(older, || held.add_to(newest));
    let (older, mut result) = (older?, newest?);
    result.extend(held.add_to(older)?);
    // After a rebase, or when the folder was put where the target is, only its memory still has what was there before.
    let is_jump = |pair: &&[Moment]| !pair[0].is_made_here && !pair[0].action.ends_with("Fast-forward") && pair[0].commit != pair[1].commit;
    for pair in moments.windows(2).filter(is_jump).take(20) {
        let Some(there) = git.line(&["merge-base", &pair[0].commit, target])? else { continue };
        let Some(found) = held.stretch(&pair[1].commit, &there, true)? else { continue };
        let base = found.base.clone().unwrap_or_default();
        result.push(found);
        held.taken_in(&pair[1].commit, &base, &mut result)?;
    }
    Ok(result)
}
