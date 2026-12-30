//! What the hands need from the system they run on.

use crate::answer::{AppInfo, MacCheck, PermissionsAnswer};
use crate::apps::Offer;
use crate::numbers::Counter;
use crate::question::{Question, Words};
use crate::queue::Queue;
use crate::rules::Known;
use crate::senses::{Pid, ScreenWindow, WindowId};
use crate::stage::Stage;
use crate::thing::{AppName, WindowState};
use crate::trouble::{Outcome, Trouble};
use crate::watch::Watch;
use serde_json::Value;
use std::sync::Arc;

/// An app that runs.
#[derive(Clone, Debug, Default)]
pub struct Running {
    pub id: String,
    pub name: String,
    pub pid: Pid,
    /// The file name of its program.
    pub program: String,
    /// It has a window that a person can go to.
    pub is_offered: bool,
}

impl Running {
    pub fn known(&self) -> Known<'_> {
        Known { id: &self.id, program: &self.program, name: &self.name }
    }

    pub fn info(&self, front: Option<Pid>) -> AppInfo {
        AppInfo {
            id: self.id.clone(),
            name: self.name.clone(),
            pid: Some(i64::from(self.pid)),
            is_running: true,
            is_front: front == Some(self.pid),
            ..AppInfo::default()
        }
    }
}

/// What all desks share.
#[derive(Clone)]
pub struct Room {
    pub watch: Arc<Watch>,
    pub stage: Stage,
    /// The numbers of all things and of all windows, in every app.
    pub things: Arc<Counter>,
    pub windows: Arc<Counter>,
}

/// What is asked for with `open`.
pub struct Opening<'a> {
    pub app: &'a str,
    pub pid: Option<Pid>,
    pub file: Option<&'a str>,
    pub url: Option<&'a str>,
    pub in_front: bool,
}

pub trait Machine: Send + Sync {
    /// Fails where no window of another app can be used at all.
    fn must_be_able(&self) -> Outcome<()> {
        Ok(())
    }
    /// Takes away everything that the person sees, right before the program ends.
    fn leave(&self) {}
    fn check(&self) -> MacCheck;
    fn permissions(&self, ask: Option<&str>) -> PermissionsAnswer;
    /// Apps with a window that a person can go to, without those that are never offered.
    fn running(&self, offer: &Offer, relaxed: bool) -> Vec<AppInfo>;
    /// Apps that are on this PC, whether they run or not.
    fn installed(&self, offer: &Offer, search: &str, relaxed: bool) -> Vec<AppInfo>;
    fn find(&self, id: &str, pid: Option<Pid>) -> Option<Running>;
    fn open(&self, offer: &Offer, what: &Opening) -> Outcome<Running>;
    fn desk(&self, app: &Running, room: Room) -> Outcome<Arc<dyn Desk>>;
    /// Gives the front back to the app of the person.
    fn bring_back(&self, pid: Pid);
    /// The window that has the keyboard inside an app.
    fn focused(&self, pid: Pid) -> Option<WindowId>;
    /// Puts a window over all others again, without giving it the keyboard.
    fn lift(&self, window: &ScreenWindow);
    fn signs(&self, watch: &Arc<Watch>) -> Arc<dyn Signs>;
}

/// What the person sees of the work: the badge at each window, the way to stop, and the pointer of a live session.
pub trait Signs: Send + Sync {
    fn begin(&self, session: &str, words: Option<&Words>, live: bool, idle: bool);
    fn end(&self, session: &str, hand_over: bool);
}

/// The work in one running app. All of it is called on the thread of its queue.
pub trait Desk: Send + Sync {
    fn app(&self) -> &AppName;
    fn pid(&self) -> Pid;
    fn queue(&self) -> &Queue;
    fn is_running(&self) -> bool;
    fn look(&self, question: &Question, session: &str) -> Outcome<Value>;
    fn picture(&self, question: &Question, session: &str) -> Outcome<Value>;
    fn step(&self, question: &Question, session: &str) -> Outcome<Value>;
    /// The window as it is now, without waiting for anything.
    fn state(&self, window: Option<i64>, session: &str) -> Outcome<WindowState>;
    /// Nobody works here any more.
    fn sleep(&self) {}
}

/// Whether what somebody waits for is there now, or is gone.
pub fn is_there(question: &Question, state: &WindowState) -> Outcome<bool> {
    let is_gone = question.gone == Some(true);
    if let Some(number) = question.thing {
        return Ok(state.thing(number).is_some() != is_gone);
    }
    let Some(text) = question.text.as_deref().map(str::to_lowercase).filter(|text| !text.is_empty()) else {
        return Err(Trouble::unclear("Say what to wait for."));
    };
    let has = |words: &str| words.to_lowercase().contains(&text);
    let is_found = has(&state.title)
        || state.things.iter().any(|thing| has(&thing.name) || thing.value.as_deref().is_some_and(has))
        || state.others.iter().any(|window| has(&window.title));
    Ok(is_found != is_gone)
}
