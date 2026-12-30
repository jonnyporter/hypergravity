//! What there is to say about the work in a folder.

use super::checks::CheckResult;
use super::question::Question;
use super::{answer, Answer, Core};
use crate::checks::Checks;
use crate::date::Date;
use crate::error::{Error, Result, Why};
use crate::git::{read_folder, FileHeaps, Worktree};
use crate::landed::history::CountedCommit;
use crate::landed::model::{Arrival, FolderFacts, LandedCommit, WorkRange};
use crate::landed::reconcile::reconcile_arrival;
use crate::landed;
use crate::path;
use serde::Serialize;
use serde_json::json;
use std::time::{Duration, Instant};

const MOST_FILES: usize = 2000;

#[derive(Serialize)]
struct File {
    path: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    old_path: Option<String>,
    kind: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    added: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    removed: Option<usize>,
    committed: bool,
}

/// New files in the thousands, from a build or an installation. They are in no other number.
#[derive(Serialize)]
struct LeftOut {
    files: usize,
    places: Vec<String>,
}

impl LeftOut {
    fn new(heaps: &FileHeaps) -> Option<LeftOut> {
        let places = heaps.folders.keys().chain(heaps.files.iter().take(5)).cloned().collect();
        (!heaps.is_empty()).then(|| LeftOut { files: heaps.count(), places })
    }
}

#[derive(Serialize)]
struct Landed {
    state: &'static str,
    lines: usize,
    missing: usize,
    /// Lines that arrived and were changed by something later.
    changed: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    lost_in: Option<Commit>,
    #[serde(skip_serializing_if = "Option::is_none")]
    at: Option<Date>,
    /// Where the work ended. The folder can be further on, with the work of others.
    #[serde(skip_serializing_if = "Option::is_none")]
    tip: Option<String>,
    is_complete: bool,
}

impl Landed {
    fn new(arrival: Arrival, tip: Option<String>) -> Landed {
        Landed {
            state: arrival.state.word(),
            lines: arrival.lines,
            missing: arrival.missing,
            changed: arrival.changed,
            lost_in: arrival.lost_in.map(Commit::new),
            at: arrival.arrived_with.map(|commit| commit.date),
            tip,
            is_complete: arrival.is_complete,
        }
    }
}

#[derive(Serialize)]
pub struct Commit {
    commit: String,
    title: String,
    author: String,
    at: Date,
    #[serde(skip_serializing_if = "Option::is_none")]
    added: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    removed: Option<usize>,
}

impl Commit {
    pub fn new(commit: LandedCommit) -> Commit {
        Commit { commit: commit.oid, title: commit.subject, author: commit.author, at: commit.date, added: None, removed: None }
    }

    pub fn counted(commit: CountedCommit) -> Commit {
        Commit { added: Some(commit.added), removed: Some(commit.removed), ..Commit::new(commit.commit) }
    }
}

#[derive(Serialize)]
struct Facts {
    is_repo: bool,
    root: String,
    /// The main folder of the repository, which is the same for all of its folders.
    project: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    branch: Option<String>,
    is_own_folder: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    target: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    target_tip: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    tip: Option<String>,
    tree: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    base: Option<String>,
    files: Vec<File>,
    /// Files beyond the ones that are listed.
    more_files: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    left_out: Option<LeftOut>,
    added: usize,
    removed: usize,
    open_files: usize,
    commits: usize,
    ahead: usize,
    behind: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    remote: Option<String>,
    unpushed: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    clash: Option<Vec<String>>,
    same_files: Vec<String>,
    landed: Landed,
    /// What the checks said about exactly this content, without their output.
    results: Vec<CheckResult>,
}

impl Facts {
    fn new(facts: FolderFacts, folder: &Worktree, results: Vec<CheckResult>) -> Facts {
        Facts {
            is_repo: true,
            root: path::real(&facts.root),
            project: folder.project(),
            is_own_folder: !folder.is_main,
            more_files: facts.files.len().saturating_sub(MOST_FILES),
            left_out: LeftOut::new(&facts.heaps),
            added: facts.files.iter().filter_map(|file| file.added).sum(),
            removed: facts.files.iter().filter_map(|file| file.removed).sum(),
            open_files: facts.open_files(),
            files: facts.files.into_iter().take(MOST_FILES).map(|file| File {
                path: file.path,
                old_path: file.old_path,
                kind: file.kind.word(),
                added: file.added,
                removed: file.removed,
                committed: file.is_committed,
            }).collect(),
            branch: facts.branch,
            target: facts.target,
            target_tip: facts.target_tip,
            tip: facts.tip,
            tree: facts.tree,
            base: facts.base,
            commits: facts.commits,
            ahead: facts.ahead,
            behind: facts.behind,
            remote: facts.remote,
            unpushed: facts.unpushed,
            clash: facts.clash,
            same_files: facts.also_changed,
            landed: Landed::new(facts.arrival, facts.end),
            results,
        }
    }
}

/// When the time for an answer is over. No question waits for longer than a day.
pub fn deadline(question: &Question, usual: f64) -> Instant {
    Instant::now() + Duration::from_secs_f64(question.seconds.unwrap_or(usual).clamp(0.0, 86400.0))
}

pub fn seconds_until(deadline: Instant) -> f64 {
    deadline.saturating_duration_since(Instant::now()).as_secs_f64()
}

pub fn facts(core: &Core, question: &Question) -> Result<Answer> {
    let deadline = deadline(question, 30.0);
    let folder = match read_folder(question.place()?) {
        Ok(folder) => folder,
        Err(Error::NotARepository(_)) => return answer(&json!({"is_repo": false})),
        Err(error) => return Err(error),
    };
    let paths = question.files.as_ref().map(|files| files.iter().cloned().collect());
    let range = WorkRange { tip: question.tip.clone(), start: question.from.clone(), paths };
    let left = seconds_until(deadline).max(0.2);
    let mut facts = landed::facts(&folder, question.target.as_deref(), &range, false, left).map_err(|error| match error {
        Error::InvalidPath(_) if question.tip.is_some() => Error::because("Git does not have this commit any more.", Why::NoCommit),
        error => error,
    })?;

    let is_open = !folder.merging.is_empty() || folder.open_paths.iter().any(|path| range.paths.as_ref().is_none_or(|paths| paths.contains(path)));
    if range.tip.is_some() || !is_open {
        reconcile_arrival(&mut facts, range.paths.as_ref(), deadline)?;
    }
    let results = Checks { store: &core.store, room: &core.room }.results(&folder.worktree, &facts.tree)?;
    let results = results.into_iter().map(|run| CheckResult::new(run, false)).collect();
    answer(&Facts::new(facts, &folder.worktree, results))
}
