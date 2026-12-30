//! The commits behind a report. The check itself compares content and does not need them, but people know their work by its
//! commits and by the time it was merged. It only reads.

use super::model::LandedCommit;
use super::reader::{Found, Reader};
use super::source::{Report, Source, SourceKind};
use super::survey::SINCE;
use crate::date::Date;
use crate::error::Result;
use crate::git::names;
use std::collections::{HashMap, HashSet};

const FORMAT: &str = "%H%x00%P%x00%an%x00%ct%x00%s";
/// Sets the commit apart from what follows it.
const MARKED: &str = "--format=%x01%H%x00%P%x00%an%x00%ct%x00%s";

/// Where the work of one place comes from.
#[derive(Debug, Clone, Default)]
pub struct Origin {
    pub count: usize,
    pub first: Option<LandedCommit>,
    pub last: Option<LandedCommit>,
    /// The commit that brought it into the target.
    pub landed_by: Option<LandedCommit>,
}

#[derive(Debug, Default)]
pub struct History {
    /// By the id of the source.
    pub origins: HashMap<String, Origin>,
    /// Commits on the target that no other piece of work claims, the newest first.
    pub direct: Vec<LandedCommit>,
    pub last_merge: Option<LandedCommit>,
}

/// A commit with the lines that it added and removed.
#[derive(Debug, Clone)]
pub struct CountedCommit {
    pub commit: LandedCommit,
    pub added: usize,
    pub removed: usize,
}

struct MainlineCommit {
    commit: LandedCommit,
    parents: Vec<String>,
    paths: HashSet<String>,
}

fn record(fields: &[String]) -> Option<(LandedCommit, Vec<String>)> {
    let [oid, parents, author, time, subject] = fields else { return None };
    let commit = LandedCommit { oid: oid.clone(), subject: subject.clone(), author: author.clone(), date: Date(time.parse().ok()?) };
    Some((commit, parents.split_whitespace().map(str::to_string).collect()))
}

/// The commits of a list with marks, each with what is told about it.
fn records(output: &[u8]) -> impl Iterator<Item = (LandedCommit, Vec<String>, Vec<String>)> + '_ {
    output.split(|byte| *byte == 1).filter_map(|chunk| {
        let mut fields: Vec<String> = chunk.split(|byte| *byte == 0).map(|field| String::from_utf8_lossy(field).into_owned()).collect();
        let rest = if fields.len() >= 5 { fields.split_off(5) } else { return None };
        let (commit, parents) = record(&fields)?;
        Some((commit, parents, rest.iter().map(|field| field.trim_matches(['\n', '\r']).to_string()).collect()))
    })
}

fn origin(commits: Vec<LandedCommit>, landed_by: Option<LandedCommit>) -> Origin {
    Origin { count: commits.len(), first: commits.last().cloned(), last: commits.into_iter().next(), landed_by }
}

pub fn history(git: &Reader, report: &Report) -> Result<History> {
    let seconds = git.deadline.saturating_duration_since(std::time::Instant::now()).as_secs_f64();
    Look { git, target: &report.target_commit.oid }.history(&report.sources).map_err(|stop| stop.told(seconds, "This repository is too large to compare."))
}

/// The commits between two points, newest first, whether or not the target has them. Without a start, everything up to the
/// tips.
pub fn counted_commits(git: &Reader, start: Option<&str>, tips: &[&str]) -> Found<Vec<CountedCommit>> {
    let mut args = vec!["log", "-z", "--no-merges", "--topo-order", "--numstat", "--no-renames", MARKED, "--max-count=500"];
    args.extend(tips);
    args.extend(start.iter().flat_map(|start| ["--not", start]));
    args.push("--");
    let output = git.data(&args)?;
    Ok(records(&output).map(|(commit, _, lines)| {
        let (mut added, mut removed) = (0, 0);
        // Binary files show dashes and count as nothing.
        for line in &lines {
            let mut fields = line.splitn(3, '\t');
            if let (Some(Ok(more)), Some(Ok(less))) = (fields.next().map(str::parse::<usize>), fields.next().map(str::parse::<usize>)) {
                (added, removed) = (added + more, removed + less);
            }
        }
        CountedCommit { commit, added, removed }
    }).collect())
}

struct Look<'a> {
    git: &'a Reader,
    target: &'a str,
}

impl Look<'_> {
    fn history(&self, sources: &[Source]) -> Found<History> {
        let mainline = self.mainline()?;
        let mut merge_of: HashMap<&str, &LandedCommit> = HashMap::new();
        for entry in &mainline {
            for side in entry.parents.iter().skip(1) {
                merge_of.entry(side).or_insert(&entry.commit);
            }
        }
        let mut origins: HashMap<String, Origin> = HashMap::new();
        for source in sources {
            let Some(tip) = source.tip.as_deref() else { continue };
            let found = match source.kind {
                SourceKind::Worktree | SourceKind::Branch => self.open_or_merged(source, tip, &mainline, &merge_of)?,
                SourceKind::MergedBranch => Some(self.merged(tip, merge_of.get(tip).copied())?),
                SourceKind::DroppedCommits => Some(origin(self.commits(&["--no-merges", tip, "--not", self.target])?, None)),
                SourceKind::Stash | SourceKind::Checkpoint => Some(origin(self.commits(&[tip, "--max-count=1"])?, None)),
                SourceKind::TargetCommits => None,
            };
            origins.extend(found.map(|found| (source.id.clone(), found)));
        }
        let claimed: HashSet<&str> = origins.values().filter_map(|origin| origin.landed_by.as_ref()).map(|commit| commit.oid.as_str()).collect();
        let is_direct = |entry: &&MainlineCommit| entry.parents.len() < 2 && !claimed.contains(entry.commit.oid.as_str());
        Ok(History {
            direct: mainline.iter().filter(is_direct).map(|entry| entry.commit.clone()).collect(),
            last_merge: mainline.iter().find(|entry| entry.parents.len() > 1).map(|entry| entry.commit.clone()),
            origins,
        })
    }

    fn open_or_merged(&self, source: &Source, tip: &str, mainline: &[MainlineCommit], merge_of: &HashMap<&str, &LandedCommit>) -> Found<Option<Origin>> {
        let open = self.commits(&["--no-merges", tip, "--not", self.target])?;
        let Some(last) = open.first() else {
            // Everything is in the target. A branch that never had commits of its own has no merge either.
            let mut merge = merge_of.get(tip).copied();
            if merge.is_none() && !mainline.iter().any(|entry| entry.commit.oid == tip) {
                let after: HashSet<String> = self.git.lines(&["rev-list", "--ancestry-path", &format!("{tip}..{}", self.target)])?.into_iter().collect();
                let first = mainline.iter().rev().find(|entry| after.contains(&entry.commit.oid));
                merge = first.filter(|entry| entry.parents.len() > 1).map(|entry| &entry.commit);
            }
            return merge.map(|merge| self.merged(tip, Some(merge))).transpose();
        };
        if source.counts.outstanding() > 0 || source.counts.total() == 0 {
            return Ok(Some(origin(open, None)));
        }
        // The content is in the target under other commits. A squash commit is the first later one that touches all of its
        // files.
        let Some(fork) = self.git.line(&["merge-base", tip, self.target])? else { return Ok(Some(origin(open, None))) };
        let paths: HashSet<String> = names(&self.git.data(&["diff-tree", "-r", "--name-only", "--no-renames", "-z", &fork, tip])?).collect();
        let is_landing = |entry: &&MainlineCommit| entry.commit.date.0 >= last.date.0 && entry.parents.len() < 2 && entry.paths.is_superset(&paths);
        let landing = mainline.iter().rev().find(is_landing).filter(|_| !paths.is_empty()).map(|entry| entry.commit.clone());
        Ok(Some(origin(open, landing)))
    }

    fn merged(&self, tip: &str, merge: Option<&LandedCommit>) -> Found<Origin> {
        let Some(merge) = merge else { return Ok(origin(self.commits(&["--no-merges", tip, "--max-count=1"])?, None)) };
        Ok(origin(self.commits(&["--no-merges", tip, "--not", &format!("{}^1", merge.oid)])?, Some(merge.clone())))
    }

    fn commits(&self, range: &[&str]) -> Found<Vec<LandedCommit>> {
        let format = format!("--format={FORMAT}");
        let args: Vec<&str> = ["log", "-z", "--topo-order", &format, "--max-count=500"].iter().chain(range).copied().chain(["--"]).collect();
        let output = self.git.run(&args)?;
        // A branch that was deleted in the meantime is no reason to give up on the others.
        if !output.succeeded() {
            return Ok(Vec::new());
        }
        let fields: Vec<String> = output.stdout.split(|byte| *byte == 0).map(|field| String::from_utf8_lossy(field).into_owned()).collect();
        Ok(fields.chunks_exact(5).filter_map(record).map(|(commit, _)| commit).collect())
    }

    fn mainline(&self) -> Found<Vec<MainlineCommit>> {
        let output = self.git.data(&[
            "log", "-z", "--first-parent", "--diff-merges=off", "--name-only", "--no-renames", MARKED, SINCE, "--max-count=2000", self.target, "--",
        ])?;
        // <commit> NUL <parents> NUL <author> NUL <time> NUL <subject> NUL, then a line break and the paths, each closed by NUL.
        let commits = records(&output).map(|(commit, parents, paths)| MainlineCommit { commit, parents, paths: paths.into_iter().filter(|path| !path.is_empty()).collect() });
        Ok(commits.collect())
    }
}
