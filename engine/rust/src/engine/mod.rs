//! Answers questions that come as lines of JSON, side by side, until there are no more.

mod checks;
mod clashes;
mod facts;
mod parts;
mod programs;
mod project;
pub mod question;
mod states;
#[cfg(test)]
mod tests;

use crate::checks::room::{computer_is_busy, CheckRoom};
use crate::error::{Error, Result};
use crate::git;
use crate::path;
use crate::process::deck::Deck;
use crate::store::Store;
use crate::task::{self, Task};
use crate::watching::{WatchedFolder, Watcher};
use question::Question;
use serde::Serialize;
use serde_json::{json, value::RawValue};
use std::collections::{BTreeSet, HashMap};
use std::io::Write;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::PathBuf;
use std::sync::{Arc, Condvar, Mutex, MutexGuard};

/// An answer, already in its final form.
pub type Answer = Box<RawValue>;

pub fn answer(value: &impl Serialize) -> Result<Answer> {
    serde_json::value::to_raw_value(value).map_err(|error| Error::Io(error.to_string()))
}

/// What the answers are made from.
pub struct Core {
    pub store: Store,
    pub room: CheckRoom,
    turns: parts::Turns,
    deck: Deck,
    output: Arc<Output>,
}

/// Writes whole lines, one after another.
struct Output(Mutex<Box<dyn Write + Send>>);

impl Output {
    fn send(&self, message: &impl Serialize) {
        let Ok(mut line) = serde_json::to_vec(message) else { return };
        line.push(b'\n');
        let mut output = locked(&self.0);
        // Nobody listens any more when this fails, and the end of the questions follows.
        let _ = output.write_all(&line).and_then(|()| output.flush());
    }

    fn reply(&self, id: Option<i64>, result: Result<Answer>) {
        #[derive(Serialize)]
        struct Reply {
            #[serde(skip_serializing_if = "Option::is_none")]
            id: Option<i64>,
            #[serde(skip_serializing_if = "Option::is_none")]
            ok: Option<Answer>,
            #[serde(skip_serializing_if = "Option::is_none")]
            error: Option<String>,
            #[serde(skip_serializing_if = "Option::is_none")]
            why: Option<&'static str>,
        }
        self.send(&match result {
            Ok(ok) => Reply { id, ok: Some(ok), error: None, why: None },
            Err(error) => Reply { id, ok: None, error: Some(error.to_string()), why: error.why().map(|why| why.word()) },
        });
    }
}

fn locked<T: ?Sized>(what: &Mutex<T>) -> MutexGuard<'_, T> {
    what.lock().unwrap_or_else(|broken| broken.into_inner())
}

/// The questions that nobody has answered yet.
#[derive(Default)]
struct OpenQuestions {
    tasks: Mutex<HashMap<i64, Arc<Task>>>,
    news: Condvar,
}

pub struct Engine {
    core: Arc<Core>,
    open: Arc<OpenQuestions>,
    watcher: Arc<Watcher>,
}

impl Core {
    /// `room` is where programs that run checks see how many there are already.
    pub fn new(store: PathBuf, room: Option<PathBuf>, output: Box<dyn Write + Send>) -> Result<Core> {
        let room = room.unwrap_or_else(|| store.join("Room"));
        Ok(Core { store: Store::open(&store)?, room: CheckRoom::new(room, computer_is_busy), turns: Default::default(), deck: Default::default(), output: Arc::new(Output(Mutex::new(output))) })
    }

    /// Something on the way to an answer.
    pub fn tell(&self, id: i64, event: &str, text: Option<&str>) {
        self.output.send(&match text {
            Some(text) => json!({"id": id, "event": event, "text": text}),
            None => json!({"id": id, "event": event}),
        });
    }

    fn answer(&self, question: &Question, id: i64) -> Result<Answer> {
        match question.verb.as_deref().unwrap_or_default() {
            "facts" => facts::facts(self, question),
            "touched" => clashes::touched(question),
            "clashes" => clashes::clashes(question),
            "clash" => clashes::clash(question),
            "parts" => parts::parts(question),
            "undo_part" => parts::undo_part(self, question),
            "checks" => checks::checks(self, question),
            "run_check" => checks::run_check(self, question, id),
            "save_check" => checks::save_check(self, question),
            "forget_check" => checks::forget_check(self, question),
            "project" => project::project(self, question),
            "piece" => project::piece(self, question),
            "saved" => states::saved(self, question),
            "save" => states::save(self, question),
            "look_back" => states::look_back(self, question),
            "go_back" => states::go_back(self, question),
            "running" => programs::running(self, question),
            "stop" => programs::stop(self, question),
            verb => Err(Error::trouble(format!("Nobody here knows “{verb}”."))),
        }
    }
}

impl Engine {
    pub fn new(core: Core) -> Engine {
        let output = core.output.clone();
        let watcher = Watcher::new(move |path| output.send(&json!({"event": "changed", "path": path})));
        Engine { core: Arc::new(core), open: Arc::default(), watcher: Arc::new(watcher) }
    }

    pub fn take(&self, line: &str) {
        if line.trim().is_empty() {
            return;
        }
        let question = match serde_json::from_str::<Question>(line) {
            Ok(question) if question.verb.is_some() => question,
            _ => {
                let id = serde_json::from_str::<serde_json::Value>(line).ok().and_then(|line| line.get("id")?.as_i64());
                return self.core.output.reply(id, Err(Error::trouble("This line is not a question.")));
            }
        };
        if question.verb.as_deref() == Some("cancel") {
            if let Some(task) = question.id.and_then(|id| locked(&self.open.tasks).get(&id).cloned()) {
                task.cancel();
            }
            return;
        }
        let task = Task::new();
        let id = match question.id {
            Some(id) if !locked(&self.open.tasks).contains_key(&id) => id,
            id => return self.core.output.reply(id, Err(Error::trouble("A question needs a number of its own."))),
        };
        locked(&self.open.tasks).insert(id, task.clone());
        let (core, open, watcher) = (self.core.clone(), self.open.clone(), self.watcher.clone());
        let work = move || {
            let result = catch_unwind(AssertUnwindSafe(|| {
                task::within(Some(task.clone()), || match question.verb.as_deref() {
                    Some("watch") => watch(&watcher, &question),
                    _ => core.answer(&question, id),
                })
            }));
            let result = result.unwrap_or_else(|_| Err(Error::trouble("The engine made a mistake with this question.")));
            core.output.reply(Some(id), result.map_err(|error| if task.is_cancelled() || error.is_stop() { Error::Stopped } else { error }));
            locked(&open.tasks).remove(&id);
            open.news.notify_all();
        };
        if std::thread::Builder::new().stack_size(16 * 1024 * 1024).spawn(work).is_err() {
            locked(&self.open.tasks).remove(&id);
            self.core.output.reply(Some(id), Err(Error::trouble("This computer has no room for another question.")));
        }
    }

    /// Stops what runs, and waits until it has ended.
    pub fn close(&self) {
        self.watcher.watch(vec![]);
        locked(&self.open.tasks).values().for_each(|task| task.cancel());
        self.settle();
    }

    /// Waits until everything asked so far is answered.
    pub fn settle(&self) {
        let mut open = locked(&self.open.tasks);
        while !open.is_empty() {
            open = self.open.news.wait(open).unwrap_or_else(|broken| broken.into_inner());
        }
    }
}

/// Says from now on when files or branches there change. A new list takes the place of the one before.
fn watch(watcher: &Watcher, question: &Question) -> Result<Answer> {
    let asked: BTreeSet<&String> = question.paths.iter().flatten().collect();
    let asked: Vec<&String> = asked.into_iter().filter(|path| question::existing(path).is_ok()).collect();
    // Without Git the files alone count, and that somebody starts using Git.
    let places = task::side_by_side(&asked, 4, |path| {
        let known = git::places(path);
        known.unwrap_or_else(|_| {
            let root = path::real(path);
            let git_dir = path::join(&root, ".git").to_string_lossy().into_owned();
            git::Places { root, common_dir: git_dir.clone(), git_dir }
        })
    });
    let mut folders: Vec<WatchedFolder> = Vec::new();
    for (path, place) in asked.iter().zip(places) {
        match folders.iter_mut().find(|folder| path::same(&folder.root, &place.root)) {
            Some(folder) => folder.names.push(path.to_string()),
            None => folders.push(WatchedFolder { root: place.root, git_dir: place.git_dir, common_dir: place.common_dir, names: vec![path.to_string()] }),
        }
    }
    task::check()?;
    watcher.watch(folders);
    answer(&json!({"paths": asked}))
}
