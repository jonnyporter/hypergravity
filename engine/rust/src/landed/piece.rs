//! One place that holds work, by itself.

use super::facts::facts;
use super::history::{counted_commits, CountedCommit};
use super::model::{Arrival, ArrivalState, FolderFacts, LandedStatus, WorkRange};
use super::places::Live;
use super::reader::{short, Found, Reader};
use super::source::{Source, SourceKind};
use super::survey::{Objects, Survey};
use super::target::{self, main_folder};
use crate::error::{Error, Result};
use crate::git::worktrees::ListedWorktree;
use crate::git::{read_folder, FileHeaps, FolderReading, Worktree};
use crate::path;
use crate::runner::git;
use crate::store::Store;
use std::collections::{BTreeSet, HashSet};
use std::time::{Duration, Instant};

pub struct PieceDetail {
    pub source: Source,
    /// What it changed. Nothing for places that are only compared line by line, such as a stash.
    pub facts: Option<FolderFacts>,
    pub arrival: Arrival,
    /// Newest first.
    pub commits: Vec<CountedCommit>,
}

/// What is asked about a piece of work.
pub struct Wanted<'a> {
    /// The id that a picture gives it. "range:<start>..<tip>" and "commit:<commit>" work as well, for work that no picture
    /// names.
    pub id: &'a str,
    pub target: Option<&'a str>,
    /// Where the work of a folder or a branch began. Without it only the last part counts that went into the target.
    pub start: Option<&'a str>,
    pub seconds: f64,
}

/// A folder whose files are not asked for.
pub fn unread(worktree: &Worktree) -> FolderReading {
    FolderReading { worktree: worktree.clone(), open_paths: BTreeSet::new(), merging: Vec::new(), unmerged: BTreeSet::new(), heaps: FileHeaps::default() }
}

pub fn piece(wanted: &Wanted, folders: Vec<ListedWorktree>, store: &Store) -> Result<PieceDetail> {
    let unknown = || Error::InvalidPath(wanted.id.to_string());
    let (kind, name) = wanted.id.split_once(':').filter(|(_, name)| !name.is_empty()).ok_or_else(unknown)?;
    let main = main_folder(&folders).ok_or_else(unknown)?.worktree.clone();
    // Only its commits are asked for here, so its open files are not read.
    let anywhere = unread(&main);
    let range = |tip: &str, start: Option<&str>| WorkRange { tip: Some(tip.to_string()), start: start.map(str::to_string), paths: None };
    match kind {
        "worktree" => {
            // The same folder can have two names.
            let real = path::real(name);
            let is_known = |folder: &&ListedWorktree| folder.worktree.id == name || path::same(&path::real(&folder.worktree.root), &real);
            let known = folders.iter().find(is_known).ok_or_else(|| Error::InvalidPath(name.to_string()))?;
            let folder = read_folder(&known.worktree.root)?;
            let range = WorkRange { start: wanted.start.map(str::to_string), ..WorkRange::default() };
            wanted.detail(&folder, &main, range, SourceKind::Worktree, &folder.worktree.shown_branch())
        }
        "branch" => wanted.detail(&anywhere, &main, range(&format!("refs/heads/{name}"), wanted.start), SourceKind::Branch, name),
        "merge" => {
            // merge:<merge>:<side>
            let side = name.rsplit(':').next().unwrap_or(name);
            wanted.detail(&anywhere, &main, range(side, None), SourceKind::MergedBranch, short(side))
        }
        "range" => {
            let (start, tip) = name.split_once("..").filter(|(_, tip)| !tip.contains("..")).ok_or_else(unknown)?;
            wanted.detail(&anywhere, &main, range(tip, Some(start)), SourceKind::Branch, short(tip))
        }
        "commit" => {
            let parent = format!("{name}^");
            let has_parent = git(main.folder(), &["rev-parse", "--verify", "-q", &parent]).go().is_ok_and(|output| output.succeeded());
            wanted.detail(&anywhere, &main, range(name, Some(if has_parent { &parent } else { "" })), SourceKind::TargetCommits, short(name))
        }
        _ => {
            let objects = Objects::new(&main.common_dir)?;
            let git = objects.reader(main.folder(), wanted.seconds);
            let detail = wanted.rare_detail(&git, folders, store).map_err(|stop| stop.told(wanted.seconds, "This is too large to compare."))?;
            detail.ok_or_else(unknown)
        }
    }
}

fn commits(main: &Worktree, start: Option<&str>, tips: &[&str]) -> Result<Vec<CountedCommit>> {
    let git = Reader::new(main.folder(), Instant::now() + Duration::from_secs(20));
    counted_commits(&git, start, tips).map_err(|stop| stop.told(20.0, "This is too large to compare."))
}

impl Wanted<'_> {
    fn detail(&self, folder: &FolderReading, main: &Worktree, range: WorkRange, kind: SourceKind, name: &str) -> Result<PieceDetail> {
        let facts = facts(folder, self.target, &range, true, self.seconds)?;
        let tip = range.tip.as_ref().or(folder.worktree.head.as_ref());
        let mut source = Source::new(self.id.to_string(), name, kind, tip.map(String::as_str));
        source.folder = Some(folder.worktree.root.clone()).filter(|_| kind == SourceKind::Worktree);
        let mut found = Vec::new();
        for (index, stretch) in facts.stretches.iter().enumerate().filter(|(_, stretch)| !stretch.is_empty() && !stretch.is_within) {
            // A merge that is not finished is no commit yet. The ones that it joins are.
            let joined = tip.into_iter().chain(&folder.merging).map(String::as_str);
            let tips = if facts.is_merging && index == 0 { joined.collect() } else { vec![stretch.tip.as_str()] };
            found.extend(commits(main, stretch.base.as_deref(), &tips)?);
        }
        Ok(PieceDetail { source, arrival: facts.arrival.clone(), facts: Some(facts), commits: found })
    }

    /// Stashes, saved states, commits that no branch holds, and losses among the commits of the target itself.
    fn rare_detail(&self, git: &Reader, folders: Vec<ListedWorktree>, store: &Store) -> Found<Option<PieceDetail>> {
        let target = target::resolve(git, &folders, self.target)?;
        let mut survey = Survey::new(git.clone(), folders, target);
        survey.read_target()?;
        let mut run = survey.start()?;
        let id = self.id;
        if id.starts_with("target:") {
            let Some((source, findings)) = survey.losses(&survey.recent_mainline()?, &run, HashSet::new())? else { return Ok(None) };
            let missing = || findings.iter().filter(|finding| finding.status == LandedStatus::Missing);
            let arrival = Arrival {
                state: if missing().next().is_some() { ArrivalState::Lost } else { ArrivalState::Unclear },
                missing: missing().map(|finding| finding.count.max(1)).sum(),
                lost_in: missing().next().and_then(|finding| finding.later_commit.clone()),
                findings: findings.clone(),
                ..Arrival::default()
            };
            return Ok(Some(PieceDetail { source, facts: None, arrival, commits: Vec::new() }));
        }
        if id.starts_with("stash:") {
            survey.add_stashes()?;
        }
        if id.starts_with("dropped:") {
            let former = survey.former_commits()?;
            run.set_surroundings(Vec::new(), &former.all, Vec::new());
            survey.add_dropped_commits(&former, &run)?;
        }
        if id.starts_with("checkpoint:") {
            survey.add_checkpoints(store, &Live::default())?;
        }
        let Some(work) = survey.works.iter().find(|work| work.source.id == id) else { return Ok(None) };
        let mut changes = Vec::new();
        for segment in &work.segments {
            changes.extend(run.without_kept(run.evaluate(segment)?, segment)?);
        }
        changes.retain(|change| change.status != LandedStatus::Landed);
        let lost = || changes.iter().filter(|change| change.status == LandedStatus::Missing);
        let arrival = Arrival {
            state: if lost().next().is_some() {
                ArrivalState::Lost
            } else if changes.iter().any(|change| change.status.is_outstanding()) {
                ArrivalState::Open
            } else if changes.iter().any(|change| change.status == LandedStatus::Unclear) {
                ArrivalState::Unclear
            } else {
                ArrivalState::Arrived
            },
            missing: lost().map(|change| change.count.max(1)).sum(),
            lost_in: lost().find_map(|change| change.later.as_ref()).map(|later| later.summary()),
            findings: changes.iter().enumerate().map(|(number, change)| work.source.finding(change, number)).collect(),
            ..Arrival::default()
        };
        let commits = match work.segments.first().filter(|_| id.starts_with("dropped:")) {
            Some(segment) => {
                let git = Reader { deadline: Instant::now() + Duration::from_secs(20), ..git.clone() };
                counted_commits(&git, segment.base.as_deref(), &[&segment.tip])?
            }
            None => Vec::new(),
        };
        Ok(Some(PieceDetail { source: work.source.clone(), facts: None, arrival, commits }))
    }
}
