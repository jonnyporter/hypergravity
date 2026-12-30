//! Finds all places that hold work, runs the comparison on each, and puts the report together.

use super::model::{HistoryCommit, LandedFinding, LandedStatus};
use super::reader::{empty_tree, Found, Reader, Stop};
use super::run::{LandedRun, Rival};
use super::segment::{ChangeResult, Commit, Relation, Segment, TreeEntry};
use super::source::{Counts, Report, Source, SourceKind};
use super::target::{self, Target};
use crate::checkpoints::snapshot::make_objects;
use crate::error::{Error, Result};
use crate::git::names;
use crate::git::worktrees::ListedWorktree;
use crate::path::TemporaryFolder;
use crate::store::Store;
use crate::task;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

pub const SINCE: &str = "--since=30.days.ago";
pub const MOST_COMMITS: usize = 300;

/// One place that holds work, with the stretches of it that are compared.
#[derive(Debug, Clone)]
pub struct Work {
    pub source: Source,
    pub segments: Vec<Segment>,
}

pub struct Survey {
    pub git: Reader,
    pub folders: Vec<ListedWorktree>,
    pub target: Target,
    pub empty_tree: &'static str,
    pub is_shallow: bool,
    /// The target's own line of commits, the newest first, each with its parents.
    pub mainline: Vec<(String, Vec<String>)>,
    pub works: Vec<Work>,
    pub is_complete: bool,
    /// Merges whose other side is looked at already as a part of some branch.
    pub claimed: HashSet<(String, String)>,
    target_tips: Option<Vec<String>>,
    target_tree: Option<HashMap<String, TreeEntry>>,
}

/// An object store of its own on top of the repository's, so that nothing is written there.
pub struct Objects {
    _folder: TemporaryFolder,
    pub place: PathBuf,
}

impl Objects {
    pub fn new(common_dir: &str) -> Result<Objects> {
        let folder = TemporaryFolder::new("deckel-landed")?;
        Ok(Objects { place: make_objects(folder.path(), common_dir)?, _folder: folder })
    }

    pub fn reader(&self, folder: &Path, seconds: f64) -> Reader {
        let mut git = Reader::new(folder, Instant::now() + Duration::from_secs_f64(seconds.max(0.0)));
        git.vars.push(("GIT_OBJECT_DIRECTORY".into(), self.place.to_string_lossy().into_owned()));
        git
    }
}

/// Did all finished work make it into the target branch? It only reads.
pub fn check(folders: Vec<ListedWorktree>, wanted: Option<&str>, seconds: f64, store: &Store) -> Result<Report> {
    let Some(main) = target::main_folder(&folders) else { return Err(Error::InvalidPath(String::new())) };
    let objects = Objects::new(&main.worktree.common_dir)?;
    let git = objects.reader(main.worktree.folder(), seconds);
    // Without even the list of branches there is nothing to show.
    let report = || {
        let target = target::resolve(&git, &folders, wanted)?;
        Survey::new(git.clone(), folders.clone(), target).report(&objects.place, store)
    };
    report().map_err(|stop: Stop| stop.told(seconds, "This repository is too large to compare."))
}

impl Survey {
    pub fn new(git: Reader, folders: Vec<ListedWorktree>, target: Target) -> Survey {
        // Git itself only looks whether this file is there.
        let is_shallow = target::main_folder(&folders).is_some_and(|main| Path::new(&main.worktree.common_dir).join("shallow").exists());
        Survey {
            empty_tree: empty_tree(&target.commit.oid),
            git,
            folders,
            target,
            is_shallow,
            mainline: Vec::new(),
            target_tree: None,
            works: Vec::new(),
            // Work older than the first commit of a shallow clone cannot be judged.
            is_complete: !is_shallow,
            claimed: HashSet::new(),
            target_tips: None,
        }
    }

    pub fn read_mainline(&mut self) -> Found<()> {
        self.mainline = self.commits_of_target()?;
        Ok(())
    }

    /// The same together with the files that the target has now, for whoever needs both.
    pub fn read_target(&mut self) -> Found<()> {
        let (mainline, tree) = task::both(|| self.commits_of_target(), || self.files_of_target());
        (self.mainline, self.target_tree) = (mainline?, Some(tree?));
        Ok(())
    }

    fn commits_of_target(&self) -> Found<Vec<(String, Vec<String>)>> {
        let lines = self.git.lines(&["rev-list", "--first-parent", "--parents", "--max-count=20000", &self.target.commit.oid])?;
        let commits = lines.iter().map(|line| line.split_whitespace().map(str::to_string));
        Ok(commits.filter_map(|mut fields| Some((fields.next()?, fields.collect()))).collect())
    }

    pub fn start(&mut self) -> Found<LandedRun> {
        let tree = match self.target_tree.take() {
            Some(tree) => tree,
            None => self.files_of_target()?,
        };
        Ok(LandedRun::new(&self.git, self.target.commit.clone(), &self.target.name, self.empty_tree, tree))
    }

    fn files_of_target(&self) -> Found<HashMap<String, TreeEntry>> {
        let output = self.git.data(&["ls-tree", "-r", "-l", "-z", "--full-tree", &self.target.commit.oid])?;
        let entries = names(&output).filter_map(|line| {
            // <mode> <type> <oid> <size>\t<path>
            let (told, path) = line.split_once('\t')?;
            let [mode, _, oid, size] = told.split_whitespace().collect::<Vec<_>>()[..] else { return None };
            Some((path.to_string(), TreeEntry { mode: mode.into(), oid: oid.into(), size: size.parse().unwrap_or(0) }))
        });
        Ok(entries.collect())
    }

    pub fn report(mut self, objects: &Path, store: &Store) -> Found<Report> {
        let mut run = self.start()?;
        let (results, recent, mut is_late) = self.compare(&mut run, objects, store)?;
        let known: HashSet<String> = results.iter().flatten().filter(|change| change.status != LandedStatus::Landed).flat_map(|change| change.keys.iter().cloned()).collect();
        let (mut sources, mut findings) = self.assemble(&results);
        if !recent.is_empty() && !is_late {
            match self.losses(&recent, &run, known) {
                Ok(None) => {}
                Ok(Some((source, lost))) => {
                    sources.push(source);
                    findings.extend(lost);
                }
                Err(Stop::TimeLimit) => is_late = true,
                Err(_) => self.is_complete = false,
            }
        }
        // The answer is for the commit that the target was on at the start.
        if let Some(reference) = &self.target.reference {
            let now = self.git.object(&format!("{reference}^{{commit}}")).unwrap_or_default();
            self.is_complete &= now.is_none_or(|now| now == self.target.commit.oid);
        }
        task::check()?;
        Ok(Report {
            is_complete: self.is_complete && !is_late && sources.iter().all(|source| source.is_complete),
            target: self.target.name,
            target_commit: self.target.commit.summary(),
            sources,
            findings,
        })
    }

    /// The results for each place, the newest commits of the target, and whether the time is over. Whatever was found before
    /// that is still worth showing.
    fn compare(&mut self, run: &mut LandedRun, objects: &Path, store: &Store) -> Found<(Vec<Vec<ChangeResult>>, Vec<Commit>, bool)> {
        let (mut results, mut recent, mut is_late) = (Vec::new(), Vec::new(), false);
        let mut all = || {
            self.read_mainline()?;
            let live = self.add_live_sources(objects)?;
            self.add_merged_branches()?;
            let former = self.former_commits()?;
            run.set_surroundings(self.rivals_among_works(), &former.all, live.tips.clone());
            self.add_dropped_commits(&former, run)?;
            self.add_checkpoints(store, &live)?;
            self.add_stashes()?;
            is_late = self.evaluate_all(run, &mut results);
            recent = self.recent_mainline()?;
            Ok(())
        };
        match all() {
            Err(Stop::TimeLimit) => is_late = true,
            other => other?,
        }
        for work in &mut self.works[results.len()..] {
            work.source.is_complete = false;
            results.push(Vec::new());
        }
        Ok((results, recent, is_late))
    }

    /// Splits the history of a tip into the part that was not merged and the parts that merges brought in.
    pub fn add_commits(&mut self, tip: &str, work: &mut Work) -> Found<()> {
        let mut current = tip.to_string();
        let target = self.target.commit.oid.clone();
        let Some(fork) = self.git.line(&["merge-base", &current, &target])? else {
            // No common commit. The whole content counts as its work.
            work.segments.push(Segment { tip: current.clone(), commits: Some(current), is_guess: self.is_shallow, ..Segment::default() });
            work.source.is_complete &= !self.is_shallow;
            return Ok(());
        };
        if fork != current {
            work.segments.push(Segment {
                commits: Some(format!("{fork}..{current}")),
                base: Some(fork.clone()),
                fork: Some(fork.clone()),
                tip: current,
                ..Segment::default()
            });
            current = fork;
        }
        for _ in 0..20 {
            let Some(merge) = self.merge_that_brought(&current)? else { return Ok(()) };
            let base = self.git.line(&["merge-base", &merge.parents[0], &current])?;
            if base.as_ref() == Some(&current) {
                return Ok(());
            }
            self.claimed.insert((merge.oid.clone(), current.clone()));
            work.segments.push(self.merged_segment(merge, base.as_deref(), &current));
            let Some(base) = base else { return Ok(()) };
            current = base;
        }
        Ok(())
    }

    pub fn merged_segment(&self, merge: Commit, base: Option<&str>, tip: &str) -> Segment {
        Segment {
            base: base.map(str::to_string),
            tip: tip.to_string(),
            relation: Relation::Merged(merge),
            fork: base.map(str::to_string),
            commits: Some(base.map_or_else(|| tip.to_string(), |base| format!("{base}..{tip}"))),
            is_guess: base.is_none() && self.is_shallow,
            ..Segment::default()
        }
    }

    /// The merge on the target's own line that made this commit part of it. Nothing when the commit is on that line itself.
    pub fn merge_that_brought(&mut self, commit: &str) -> Found<Option<Commit>> {
        if self.mainline.iter().any(|(oid, _)| oid == commit) {
            return Ok(None);
        }
        // A later fast-forward to a copy that merged the target can put all of the earlier target history on a second parent.
        // Prefer its recorded landing.
        let range = format!("{commit}..{}", self.target.commit.oid);
        let (after, tips) = task::both(|| self.git.lines(&["rev-list", "--ancestry-path", &range]), || self.tips_of_target());
        let after: HashSet<String> = after?.into_iter().collect();
        self.target_tips = Some(tips?);
        let Some((first, _)) = self.mainline.iter().rev().find(|(oid, _)| after.contains(oid)).filter(|(_, parents)| parents.len() > 1) else { return Ok(None) };
        let tips = self.target_tips.as_deref().unwrap_or_default();
        if let Some(previous) = tips.iter().position(|tip| tip != commit && !after.contains(tip)).filter(|previous| *previous > 0) {
            let landed = &tips[previous - 1];
            if landed == commit {
                return Ok(None);
            }
            if landed != first {
                let actual = self.git.commit(landed)?;
                let is_landing = |actual: &HistoryCommit| actual.parents.first() == Some(&tips[previous]) && actual.parents[1..].iter().any(|parent| parent == commit);
                if let Some(actual) = actual.filter(is_landing) {
                    return Ok(Some(Arc::new(actual)));
                }
            }
        }
        Ok(self.git.commit(first)?.map(Arc::new))
    }

    /// Where the target was, the newest first.
    fn tips_of_target(&self) -> Found<Vec<String>> {
        if let Some(known) = &self.target_tips {
            return Ok(known.clone());
        }
        let log = self.git.run(&["rev-list", "--walk-reflogs", "--max-count=1000", &self.target.name, "--"])?;
        Ok(log.text().split('\n').filter(|line| !line.is_empty()).map(str::to_string).collect())
    }

    fn rivals_among_works(&self) -> Vec<Rival> {
        let mut seen: HashSet<(&String, &String)> = HashSet::new();
        let mut rivals = Vec::new();
        for work in &self.works {
            for segment in work.segments.iter().filter(|segment| segment.commits.is_some()) {
                let Some(base) = segment.base.as_ref().filter(|base| seen.insert((base, &segment.tip))) else { continue };
                rivals.push(Rival { name: work.source.name.clone(), base: base.clone(), tip: segment.tip.clone() });
            }
        }
        rivals
    }

    // Comparing

    /// True when the time was over before the end.
    fn evaluate_all(&mut self, run: &LandedRun, results: &mut Vec<Vec<ChangeResult>>) -> bool {
        let jobs: Vec<(usize, &Segment)> = self.works.iter().enumerate().flat_map(|(index, work)| work.segments.iter().map(move |segment| (index, segment))).collect();
        let outcomes = task::side_by_side(&jobs, 4, |(index, segment)| (*index, run.evaluate(segment).and_then(|found| run.without_kept(found, segment))));
        results.resize_with(self.works.len(), Vec::new);
        let mut is_late = false;
        for (index, outcome) in outcomes {
            match outcome {
                Ok(changes) => results[index].extend(changes),
                Err(stop) => {
                    is_late |= matches!(stop, Stop::TimeLimit);
                    self.works[index].source.is_complete = false;
                }
            }
        }
        is_late
    }

    fn assemble(&self, results: &[Vec<ChangeResult>]) -> (Vec<Source>, Vec<LandedFinding>) {
        let (mut sources, mut findings) = (Vec::new(), Vec::new());
        // The same loss can show up in a branch, in its checkpoints and in a branch built on it.
        let mut known: HashSet<&BTreeSet<String>> = HashSet::new();
        for (work, changes) in self.works.iter().zip(results) {
            let mut source = work.source.clone();
            let is_secondary = matches!(source.kind, SourceKind::Checkpoint | SourceKind::DroppedCommits | SourceKind::Stash);
            for change in changes {
                let is_known = || known.contains(&change.keys) || is_secondary && known.iter().any(|keys| change.keys.is_subset(keys));
                if change.status != LandedStatus::Landed {
                    if !change.keys.is_empty() && is_known() {
                        continue;
                    }
                    known.insert(&change.keys);
                    findings.push(source.finding(change, findings.len()));
                }
                source.counts.add(change.status);
            }
            // Places without a result of their own would only make the list longer.
            if is_secondary && source.is_complete && source.counts.total() == source.counts.of(LandedStatus::Landed) {
                source.counts = Counts::default();
            }
            if source.counts.total() > 0 || !source.is_complete || matches!(source.kind, SourceKind::Worktree | SourceKind::Branch) {
                sources.push(source);
            }
        }
        (sources, findings)
    }

    // Work that was committed on the target itself

    /// Squash merges leave no branch behind, so the target's own recent commits are looked at as well.
    pub fn recent_mainline(&self) -> Found<Vec<Commit>> {
        let most = format!("--max-count={MOST_COMMITS}");
        let options = ["--first-parent", "--diff-merges=first-parent", "-U0", SINCE, &most];
        match self.git.history(&[&self.target.commit.oid], &options, None, 48 * 1024 * 1024) {
            Ok(commits) => Ok(commits.into_iter().map(Arc::new).collect()),
            // Too large to look at them one by one.
            Err(Stop::TooLarge) => Ok(Vec::new()),
            Err(stop) => Err(stop),
        }
    }

    pub fn losses(&self, commits: &[Commit], run: &LandedRun, known: HashSet<String>) -> Found<Option<(Source, Vec<LandedFinding>)>> {
        let name = &self.target.name;
        let mut source = Source::new(format!("target:{name}"), name, SourceKind::TargetCommits, Some(&self.target.commit.oid));
        let (mut findings, mut seen) = (Vec::new(), known);
        for change in run.mainline_losses(commits)? {
            if change.keys.iter().all(|key| seen.contains(key)) {
                continue;
            }
            seen.extend(change.keys.iter().cloned());
            source.counts.add(change.status);
            findings.push(source.finding(&change, 1_000_000 + findings.len()));
        }
        Ok(Some((source, findings)).filter(|(_, findings)| !findings.is_empty()))
    }
}
