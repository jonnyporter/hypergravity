//! What can be run to see whether the work is fine, and what it said.

use super::question::{needed, Question};
use super::{answer, Answer, Core};
use crate::checkpoints::snapshot::current_tree;
use crate::checks::{end_of, written, Checks, Conditions};
use crate::date::Date;
use crate::error::{Error, Result, Why};
use crate::git::read_folder;
use crate::path;
use crate::store::{GateObstacle, GateRun, GateSpec, GateStatus};
use crate::task;
use serde::Serialize;
use serde_json::json;
use std::sync::{Condvar, Mutex};
use std::time::Duration;

#[derive(Serialize)]
struct Check {
    id: String,
    name: String,
    command: String,
    /// Below the root of the repository, empty for the root.
    folder: String,
    /// A person wrote it. The others were found in the project.
    is_ours: bool,
    /// The newest result, one for exactly the files as they are before any other.
    #[serde(skip_serializing_if = "Option::is_none")]
    last: Option<CheckResult>,
    #[serde(skip_serializing_if = "Option::is_none")]
    is_current: Option<bool>,
}

impl Check {
    fn new(spec: &GateSpec, is_ours: bool) -> Check {
        let folder = place_of(spec).to_string();
        Check { id: spec.id.to_lowercase(), name: spec.name.clone(), command: spec.summary(), folder, is_ours, last: None, is_current: None }
    }
}

fn place_of(spec: &GateSpec) -> &str {
    if spec.folder == "." { "" } else { &spec.folder }
}

#[derive(Serialize)]
pub struct CheckResult {
    id: String,
    check: String,
    name: String,
    state: &'static str,
    /// `time`, `no_folder` or `no_program`.
    #[serde(skip_serializing_if = "Option::is_none")]
    reason: Option<&'static str>,
    /// Whether the tool said how many tests there were. Without it the three numbers are 0.
    is_counted: bool,
    passed: usize,
    failed: usize,
    skipped: usize,
    seconds: f64,
    started_at: Date,
    #[serde(skip_serializing_if = "Option::is_none")]
    ended_at: Option<Date>,
    #[serde(skip_serializing_if = "Option::is_none")]
    first_failure: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    failures: Option<Vec<String>>,
    #[serde(rename = "where")]
    place: &'static str,
    /// The mark of the content that it ran on, as in `facts`.
    tree: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    output: Option<String>,
}

impl CheckResult {
    pub fn new(run: GateRun, with_output: bool) -> CheckResult {
        let results = run.results.unwrap_or_default();
        CheckResult {
            id: run.id.to_lowercase(),
            check: run.gate_id.to_lowercase(),
            name: run.gate_name,
            state: match run.status {
                GateStatus::Passed => "passed",
                GateStatus::Failed | GateStatus::TimedOut => "failed",
                // It could not start.
                GateStatus::Blocked => "blocked",
                // It ran in the folder itself, and files changed meanwhile. So it is the result of nothing in particular.
                GateStatus::Stale => "old",
                // One that still runs is asked about by whoever started it. Here it is one that nobody could finish.
                GateStatus::Cancelled | GateStatus::Queued | GateStatus::Running => "stopped",
            },
            reason: match (run.status, run.obstacle) {
                (GateStatus::TimedOut, _) => Some("time"),
                (_, Some(GateObstacle::NoFolder)) => Some("no_folder"),
                (_, Some(GateObstacle::NoProgram)) => Some("no_program"),
                _ => None,
            },
            is_counted: results.is_counted,
            passed: results.passed,
            failed: results.failed,
            skipped: results.skipped,
            seconds: (run.duration_seconds * 10.0).round() / 10.0,
            started_at: run.started_at,
            ended_at: run.finished_at,
            first_failure: results.first_failure,
            failures: results.failures,
            place: if run.ran_in_folder == Some(true) { "folder" } else { "copy" },
            tree: run.tree,
            output: with_output.then_some(run.log_excerpt),
        }
    }
}

fn service(core: &Core) -> Checks<'_> {
    Checks { store: &core.store, room: &core.room }
}

pub fn checks(core: &Core, question: &Question) -> Result<Answer> {
    let path = question.place()?;
    let folder = match read_folder(path) {
        Ok(folder) => folder.worktree,
        // A result belongs to a content, and only Git can say which one it is.
        Err(Error::NotARepository(_)) => return answer(&json!({"checks": []})),
        Err(error) => return Err(error),
    };
    let service = service(core);
    let near = path::below(&path::real(&folder.root), &path::real(path)).unwrap_or_default();
    let (tree, (found, ours)) = task::both(|| current_tree(&folder, None, true), || (service.suggested(&folder, &near), service.saved_ids(&folder)));
    let current = service.results(&folder, &tree?)?;
    let runs = core.store.runs(&folder.id, 100)?;
    let checks: Vec<Check> = found
        .iter()
        .map(|spec| {
            let now = current.iter().find(|run| run.gate_id == spec.id);
            let last = now.or_else(|| runs.iter().find(|run| run.gate_id == spec.id));
            let mut check = Check::new(spec, ours.contains(&spec.id));
            check.is_current = last.map(|_| now.is_some());
            check.last = last.map(|run| CheckResult::new(run.clone(), true));
            check
        })
        .collect();
    answer(&json!({"checks": checks}))
}

fn as_id(text: &str) -> Option<String> {
    uuid::Uuid::parse_str(text).ok().map(|id| id.hyphenated().to_string().to_uppercase())
}

pub fn run_check(core: &Core, question: &Question, id: i64) -> Result<Answer> {
    let folder = read_folder(question.place()?)?.worktree;
    if question.sandbox.is_some() {
        return Err(Error::trouble("Only a Mac can keep a check inside its folder."));
    }
    let service = service(core);
    let asked = question.check.as_deref().and_then(as_id);
    let known = service.suggested(&folder, "").into_iter().find(|spec| Some(&spec.id) == asked.as_ref());
    let spec = match (known, &question.command) {
        (Some(spec), _) => spec,
        // One that was chosen once and is not found any more, for example because its script is gone. It has to say so.
        (None, Some(command)) => {
            let written = written(command, question.name.as_deref(), question.folder.as_deref().unwrap_or(""), &folder);
            GateSpec { id: asked.unwrap_or(written.id), ..written }
        }
        (None, None) => return Err(Error::because("This check is not there any more.", Why::NoCheck)),
    };
    let pace = Pace::default();
    let run = std::thread::scope(|scope| {
        scope.spawn(|| pace.pass_on(|text| core.tell(id, "output", Some(text))));
        let conditions = Conditions {
            on_wait: &|| core.tell(id, "waiting", None),
            on_start: &|| core.tell(id, "started", None),
            on_output: &|text| pace.take(text),
        };
        let _end = AtTheEnd(&pace);
        service.run(&spec, &folder, &conditions)
    })?;
    answer(&CheckResult::new(run, true))
}

pub fn save_check(core: &Core, question: &Question) -> Result<Answer> {
    let folder = read_folder(question.place()?)?.worktree;
    let command = needed(question.command.as_deref().map(str::trim), "a command")?;
    let place = question.folder.as_deref().unwrap_or("");
    if place.starts_with(['/', '\\']) || path::is_absolute(place) || place.split(['/', '\\']).any(|part| part == ".." || part.contains(':')) {
        return Err(Error::because("This folder is outside of the project.", Why::Outside));
    }
    let service = service(core);
    // One that the project brings along stays what it is.
    if let Some(found) = service.suggested(&folder, "").iter().find(|spec| spec.summary() == command && place_of(spec) == place) {
        return answer(&Check::new(found, service.saved_ids(&folder).contains(&found.id)));
    }
    let spec = written(command, question.name.as_deref(), place, &folder);
    core.store.save_spec(&spec)?;
    answer(&Check::new(&spec, true))
}

pub fn forget_check(core: &Core, question: &Question) -> Result<Answer> {
    let folder = read_folder(question.place()?)?.worktree;
    let id = as_id(needed(question.check.as_deref(), "a check")?).filter(|id| service(core).saved_ids(&folder).contains(id));
    match id {
        Some(id) => core.store.delete_spec(&id)?,
        None => return Err(Error::because("Only a check that somebody wrote can be taken away.", Why::NotOurs)),
    }
    answer(&json!({}))
}

/// Passes on what a check writes a few times a second, and only the end when it is a lot. The answer has the end as well.
#[derive(Default)]
struct Pace {
    waiting: Mutex<(String, bool)>,
    wake: Condvar,
}

struct AtTheEnd<'a>(&'a Pace);

impl Drop for AtTheEnd<'_> {
    fn drop(&mut self) {
        self.0.finish();
    }
}

impl Pace {
    const MOST: usize = 8000;

    fn take(&self, text: &str) {
        let mut waiting = self.waiting.lock().unwrap_or_else(|broken| broken.into_inner());
        waiting.0.push_str(text);
        if waiting.0.len() > 8 * Pace::MOST {
            waiting.0 = end_of(&waiting.0, Pace::MOST).to_string();
        }
        self.wake.notify_all();
    }

    fn finish(&self) {
        self.waiting.lock().unwrap_or_else(|broken| broken.into_inner()).1 = true;
        self.wake.notify_all();
    }

    /// Returns when all is said.
    fn pass_on(&self, send: impl Fn(&str)) {
        loop {
            let waiting = self.waiting.lock().unwrap_or_else(|broken| broken.into_inner());
            let waiting = self.wake.wait_while(waiting, |(text, is_over)| text.is_empty() && !*is_over).unwrap_or_else(|broken| broken.into_inner());
            let (mut waiting, _) = self.wake.wait_timeout_while(waiting, Duration::from_millis(200), |(_, is_over)| !*is_over).unwrap_or_else(|broken| broken.into_inner());
            let (text, is_over) = (std::mem::take(&mut waiting.0), waiting.1);
            drop(waiting);
            if !text.is_empty() {
                send(end_of(&text, Pace::MOST));
            }
            if is_over {
                return;
            }
        }
    }
}
