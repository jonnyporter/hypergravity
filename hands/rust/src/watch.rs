//! Looks after the person while the hands work: stops everything when they say so, stops the work in a window when they
//! use this window themselves, and gives them the front back when an app takes it.

use crate::answer::Event;
use crate::geometry::Point;
use crate::senses::{uptime, Attention, Pid, Senses, WindowId};
use crate::trouble::{Outcome, Trouble, Why};
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, Weak};
use std::time::{Duration, Instant};

/// How a session works.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Way {
    /// Behind the windows of the person.
    Background,
    /// In front, with the real pointer.
    Shortcut,
    /// In front, with a pointer of its own.
    Live,
}

impl Way {
    pub fn works_in_front(self) -> bool {
        self != Way::Background
    }
}

/// A window that a session works in.
#[derive(Clone, Debug, PartialEq)]
pub struct Place {
    pub session: String,
    pub app: String,
    pub pid: Pid,
    pub window: i64,
    /// The window and what lies over it, by the numbers of the system.
    pub ids: BTreeSet<WindowId>,
}

/// What `watch` says about a session that begins.
#[derive(Clone, Copy, Debug, Default)]
pub struct Beginning {
    pub is_timed: bool,
    pub in_front: bool,
    pub live: bool,
    pub idle: bool,
}

#[derive(Default)]
struct State {
    /// Sessions that work. Before that they may only look.
    watched: BTreeSet<String>,
    handed_over: BTreeSet<String>,
    places: BTreeMap<String, Place>,
    /// Sessions that took over the PC: they work in front, until the person takes it back.
    in_front: BTreeSet<String>,
    live: BTreeSet<String>,
    idle: BTreeSet<String>,
    last_input: HashMap<String, f64>,
    moves: u32,
    pointer: Point,
    /// How far the person moved the pointer just now, and since when.
    way: f64,
    way_began: f64,
    /// After "Go on" the person first takes their hand off the mouse. Only what comes after that rest counts.
    is_armed: bool,
    rest_began: Option<f64>,
    arming_began: Option<f64>,
    /// Sessions that were stopped.
    halted: BTreeSet<String>,
    /// A live session goes on after a pause. Other sessions need a word from the person.
    touched: BTreeSet<String>,
    /// Sessions whose step nobody waits for any more. The next one goes on as always.
    interrupted: BTreeSet<String>,
    keys: u32,
    clicks: u32,
    was_escape_down: bool,
    escapes: Vec<f64>,
    /// When a key that switches apps was last down.
    switched: f64,
    is_locked: bool,
    /// The app in front that is none of those somebody works in, and whether the one in front now took its place.
    front: Option<Pid>,
    is_taken: bool,
    taken_count: usize,
    /// How many apps are being opened, whose process nobody knows yet.
    openings: usize,
    /// Set to false to end the thread that looks.
    timer: Option<Arc<AtomicBool>>,
}

/// Escape three times within this many seconds ends everything.
const ESCAPE_TIME: f64 = 1.5;
/// So far the person moves the pointer within `WAY_TIME` seconds to have the PC back. Less can be a bump against the table.
const WAY_BACK: f64 = 24.0;
const WAY_TIME: f64 = 0.6;
pub const REST: f64 = 0.4;
/// A hand that moves for so long without a rest wants the PC.
const RESTLESS: f64 = 2.5;
/// So long after a click or a key that switches apps, a new app in front is what the person wanted.
const SWITCH_TIME: f64 = 1.5;
/// Often enough to see a short press of Escape.
const TICK: Duration = Duration::from_millis(25);

type Focused = Box<dyn Fn(Pid) -> Option<WindowId> + Send + Sync>;
type BringBack = Box<dyn Fn(Pid) + Send + Sync>;
type Tell = Box<dyn Fn(Event) + Send + Sync>;

pub struct Watch {
    pub senses: Arc<dyn Senses>,
    /// The number of the window that has the keyboard inside an app.
    focused: Focused,
    /// Puts an app in front.
    bring_back: BringBack,
    tell: Tell,
    state: Mutex<State>,
    me: Weak<Watch>,
}

fn stopped() -> Trouble {
    Trouble::new(Why::Stopped, "The work was stopped.")
}

fn person() -> Trouble {
    Trouble::new(Why::Person, "The person works in this window.")
}

impl Watch {
    pub fn new(
        senses: Arc<dyn Senses>,
        focused: impl Fn(Pid) -> Option<WindowId> + Send + Sync + 'static,
        bring_back: impl Fn(Pid) + Send + Sync + 'static,
        tell: impl Fn(Event) + Send + Sync + 'static,
    ) -> Arc<Watch> {
        let state = State { switched: f64::NEG_INFINITY, way_began: f64::NEG_INFINITY, ..State::default() };
        Arc::new_cyclic(|me| Watch {
            senses,
            focused: Box::new(focused),
            bring_back: Box::new(bring_back),
            tell: Box::new(tell),
            state: Mutex::new(state),
            me: me.clone(),
        })
    }

    fn state(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|broken| broken.into_inner())
    }

    // What the hands ask

    /// Fails when a session may not go on.
    pub fn check(&self, session: &str) -> Outcome<()> {
        let (is_halted, is_touched) = {
            let state = self.state();
            (state.halted.contains(session) || state.interrupted.contains(session), state.touched.contains(session))
        };
        if is_halted {
            return Err(stopped());
        }
        if is_touched {
            return Err(person());
        }
        if self.senses.is_locked() {
            return Err(Trouble::new(Why::Locked, "The screen is locked."));
        }
        Ok(())
    }

    /// A session begins to work. From now on it can be stopped.
    pub fn begin(&self, session: &str, how: Beginning) {
        let mut state = self.state();
        state.handed_over.remove(session);
        state.watched.insert(session.to_owned());
        if how.live {
            state.live.insert(session.to_owned());
        } else {
            state.live.remove(session);
        }
        if how.live && how.idle {
            state.idle.insert(session.to_owned());
            state.places.remove(session);
            state.last_input.remove(session);
            state.touched.remove(session);
        } else {
            state.idle.remove(session);
        }
        if how.in_front && !how.live {
            // What the person did before does not count.
            if state.in_front.is_empty() {
                self.forget_before(&mut state);
            }
            state.in_front.insert(session.to_owned());
        } else {
            state.in_front.remove(session);
        }
        if how.is_timed {
            self.listen(&mut state);
        }
    }

    fn forget_before(&self, state: &mut State) {
        (state.keys, state.clicks, state.moves) = (self.senses.keys(), self.senses.clicks(), self.senses.moves());
        (state.pointer, state.way) = (self.senses.pointer(), 0.0);
        (state.is_armed, state.rest_began, state.arming_began) = (false, None, None);
    }

    /// Escape also works before the first window and while a script runs.
    fn listen(&self, state: &mut State) {
        if self.attend(state) != Attention::All {
            if let Some(timer) = state.timer.take() {
                timer.store(false, Ordering::Relaxed);
            }
            return;
        }
        if state.timer.is_some() {
            return;
        }
        let goes = Arc::new(AtomicBool::new(true));
        state.timer = Some(goes.clone());
        let me = self.me.clone();
        std::thread::spawn(move || {
            while goes.load(Ordering::Relaxed) {
                let Some(watch) = me.upgrade() else { return };
                watch.look(uptime());
                drop(watch);
                std::thread::sleep(TICK);
            }
        });
    }

    /// Listens to the person only as closely as the work needs it.
    fn attend(&self, state: &State) -> Attention {
        let works = !state.watched.is_subset(&state.idle) || !state.handed_over.is_subset(&state.live);
        let attention = if works {
            Attention::All
        } else if state.watched.is_empty() && state.handed_over.is_empty() {
            Attention::None
        } else {
            Attention::StopKeys
        };
        self.senses.attend(attention);
        attention
    }

    pub fn way(&self, session: &str) -> Way {
        let state = self.state();
        if state.live.contains(session) {
            Way::Live
        } else if state.in_front.contains(session) {
            Way::Shortcut
        } else {
            Way::Background
        }
    }

    pub fn is_idle(&self) -> bool {
        self.state().timer.is_none()
    }

    /// A key instead of a timer while the live conversation waits.
    pub fn escape_while_idle(&self, now: f64) {
        let stops = {
            let mut state = self.state();
            state.timer.is_none() && !state.live.is_empty() && is_third_escape(&mut state, now)
        };
        if stops {
            self.stop(None, "escape");
        }
    }

    /// Fails when nobody could see and stop what a session does.
    pub fn must_be_watched(&self, session: &str) -> Outcome<()> {
        let state = self.state();
        if state.watched.contains(session) && !state.idle.contains(session) {
            Ok(())
        } else {
            Err(Trouble::unclear("Say watch first."))
        }
    }

    /// The person can click between the last tick of the timer and the arrival of the pointer.
    pub fn check_live(&self, session: &str) -> Outcome<()> {
        self.check(session)?;
        self.must_be_watched(session)?;
        if self.way(session) != Way::Live {
            return Err(stopped());
        }
        let place = self.state().places.get(session).cloned();
        if place.is_some_and(|place| self.recently_used(&place)) {
            return Err(person());
        }
        Ok(())
    }

    /// Waits, and fails as soon as the session may not go on.
    pub fn pause(&self, milliseconds: u64, session: &str) -> Outcome<()> {
        let mut left = milliseconds;
        loop {
            self.check(session)?;
            let part = left.min(25);
            std::thread::sleep(Duration::from_millis(part));
            left -= part;
            if left == 0 {
                return Ok(());
            }
        }
    }

    /// A control often answers immediately. Waits only while the old state is still there.
    pub fn wait(&self, up_to: u64, session: &str, mut ready: impl FnMut() -> bool) -> Outcome<bool> {
        let end = Instant::now() + Duration::from_millis(up_to);
        let mut interval = 4;
        loop {
            self.check(session)?;
            let is_ready = ready();
            self.check(session)?;
            if is_ready {
                return Ok(true);
            }
            let left = end.saturating_duration_since(Instant::now()).as_micros().div_ceil(1_000) as u64;
            if left == 0 {
                return Ok(false);
            }
            self.pause(interval.min(left), session)?;
            interval = (interval * 2).min(20);
        }
    }

    /// Notes where a session works, and looks after the person there from now on.
    pub fn work(&self, place: Place, is_timed: bool) {
        // A first step can arrive while the person is already typing or clicking.
        let recent = self.way(&place.session) == Way::Live && self.recently_used(&place);
        let (keys, clicks, front, idle) = (self.senses.keys(), self.senses.clicks(), self.senses.front(), self.senses.idle());
        let mut state = self.state();
        // It ended while a step was under way.
        if !state.watched.contains(&place.session) || state.idle.contains(&place.session) {
            return;
        }
        // What the person did before does not count.
        if state.places.is_empty() && state.openings == 0 {
            (state.keys, state.clicks, state.front, state.is_taken) = (keys, clicks, front, false);
        }
        let session = place.session.clone();
        state.places.insert(session.clone(), place);
        if recent {
            state.touched.insert(session.clone());
            state.last_input.insert(session, uptime() - idle);
        }
        if is_timed {
            self.listen(&mut state);
        }
    }

    /// An app is about to open. It may come to the front before anybody knows which process it is.
    pub fn begin_opening(&self) {
        let (keys, clicks, front) = (self.senses.keys(), self.senses.clicks(), self.senses.front());
        let mut state = self.state();
        if state.places.is_empty() && state.openings == 0 {
            (state.keys, state.clicks, state.front, state.is_taken) = (keys, clicks, front, false);
        }
        state.openings += 1;
    }

    pub fn end_opening(&self) {
        let mut state = self.state();
        state.openings = state.openings.saturating_sub(1);
    }

    /// A session is done. A stop holds until somebody says that it may go on, and so does the person at the window.
    pub fn rest(&self, session: &str, hand_over: bool) {
        let mut state = self.state();
        state.watched.remove(session);
        state.in_front.remove(session);
        state.places.remove(session);
        if state.live.contains(session) {
            state.touched.remove(session);
            state.last_input.remove(session);
        }
        state.idle.remove(session);
        if hand_over {
            state.handed_over.insert(session.to_owned());
        } else {
            state.handed_over.remove(session);
            state.live.remove(session);
        }
        self.attend(&state);
        if state.timer.is_some() {
            self.listen(&mut state);
        }
        if state.watched.is_empty() && state.handed_over.is_empty() {
            state.escapes.clear();
        }
    }

    pub fn places(&self) -> Vec<Place> {
        self.state().places.values().cloned().collect()
    }

    /// How often an app took the front until now.
    pub fn taken_count(&self) -> usize {
        self.state().taken_count
    }

    /// Whether the person switched apps a moment ago.
    pub fn has_person_switched(&self) -> bool {
        let switched = self.state().switched;
        self.senses.since_click() < SWITCH_TIME || self.senses.is_switch_down() || uptime() - switched < SWITCH_TIME
    }

    /// Ends the work of one session, or of all that work now. Each goes on only when somebody says so for this one.
    pub fn stop(&self, session: Option<&str>, by: &str) {
        let new: Vec<String> = {
            let mut state = self.state();
            let all: BTreeSet<String> = match session {
                Some(session) => BTreeSet::from([session.to_owned()]),
                None => state.watched.union(&state.handed_over).cloned().collect(),
            };
            let new: Vec<String> = all.difference(&state.halted).cloned().collect();
            state.halted.extend(new.iter().cloned());
            new
        };
        if !new.is_empty() {
            (self.tell)(Event::Stopped { by: by.to_owned(), sessions: new });
        }
    }

    /// Ends the step that a session is at, and nothing else.
    pub fn interrupt(&self, session: &str) {
        self.state().interrupted.insert(session.to_owned());
    }

    pub fn end_interrupt(&self, session: &str) {
        self.state().interrupted.remove(session);
    }

    /// The person said that it may go on.
    pub fn go_on(&self, session: &str) {
        let mut state = self.state();
        state.halted.remove(session);
        state.touched.remove(session);
        state.last_input.remove(session);
        self.forget_before(&mut state);
    }

    // Looking

    /// One look at the person. A timer calls it while somebody works.
    pub fn look(&self, now: f64) {
        let (is_escape_down, is_locked) = (self.senses.is_escape_down(), self.senses.is_locked());
        let (keys, clicks) = (self.senses.keys(), self.senses.clicks());
        let (places, has_typed, has_clicked, is_newly_locked, is_stop, is_any_in_front) = {
            let mut state = self.state();
            let is_stop = is_escape_down && !state.was_escape_down && is_third_escape(&mut state, now);
            let over: Vec<String> = state.last_input.iter().filter(|(_, time)| now - **time >= REST).map(|(session, _)| session.clone()).collect();
            for session in over {
                state.touched.remove(&session);
                state.last_input.remove(&session);
            }
            let changes = (keys != state.keys, clicks != state.clicks, is_locked != state.is_locked);
            (state.was_escape_down, state.is_locked) = (is_escape_down, is_locked);
            (state.keys, state.clicks) = (keys, clicks);
            (state.places.values().cloned().collect::<Vec<_>>(), changes.0, changes.1, changes.2, is_stop, !state.in_front.is_empty())
        };
        if is_newly_locked {
            (self.tell)(if is_locked { Event::Locked } else { Event::Unlocked });
        }
        if is_stop {
            self.stop(None, "escape");
        }
        if is_any_in_front {
            self.give_back(now, has_typed || has_clicked, is_escape_down);
        }
        self.keep_front(now);
        if places.is_empty() || !has_typed && !has_clicked {
            return;
        }

        let clicked = if has_clicked { self.clicked_window() } else { None };
        // A key that lands in an app only because it took the front was meant for another one.
        let is_taken = self.state().is_taken;
        let focused_app = if has_typed && !is_escape_down && !is_taken { self.senses.focused_app() } else { None };
        for place in places {
            if self.way(&place.session) == Way::Shortcut {
                continue;
            }
            let is_clicked = clicked.is_some_and(|window| place.ids.contains(&window));
            // A key goes to the window in use of the app with the keyboard. Escape is for stopping.
            let is_typed = focused_app == Some(place.pid) && (self.focused)(place.pid).is_some_and(|window| place.ids.contains(&window));
            if !is_clicked && !is_typed {
                continue;
            }
            let is_first = {
                let mut state = self.state();
                if state.places.get(&place.session) != Some(&place) {
                    continue;
                }
                if state.live.contains(&place.session) {
                    state.last_input.insert(place.session.clone(), now);
                }
                state.touched.insert(place.session.clone())
            };
            if is_first {
                (self.tell)(Event::Person { session: place.session, app: place.app, window: place.window });
            }
        }
    }

    fn clicked_window(&self) -> Option<WindowId> {
        let pointer = self.senses.pointer();
        self.senses.windows().into_iter().find(|window| window.frame.contains(pointer)).map(|window| window.id)
    }

    fn recently_used(&self, place: &Place) -> bool {
        let (click, idle) = (self.senses.since_click(), self.senses.idle());
        if idle >= REST {
            return false;
        }
        if click < REST && self.clicked_window().is_some_and(|window| place.ids.contains(&window)) {
            return true;
        }
        idle < click
            && !self.senses.is_escape_down()
            && self.senses.focused_app() == Some(place.pid)
            && (self.focused)(place.pid).is_some_and(|window| place.ids.contains(&window))
    }

    /// Whoever took over the PC gives it back as soon as the person moves the pointer, clicks or presses a key. With Escape
    /// the work ends, and otherwise it waits.
    fn give_back(&self, now: f64, has_used: bool, is_escape: bool) {
        let (moves, pointer) = (self.senses.moves(), self.senses.pointer());
        let (sessions, is_back) = {
            let mut state = self.state();
            let sessions: Vec<String> = state
                .in_front
                .iter()
                .filter(|session| state.watched.contains(*session) && !state.touched.contains(*session) && !state.halted.contains(*session))
                .cloned()
                .collect();
            let is_back = if !state.is_armed {
                if moves != state.moves || state.rest_began.is_none() {
                    state.rest_began = Some(now);
                }
                let arming_began = *state.arming_began.get_or_insert(now);
                state.is_armed = now - state.rest_began.unwrap_or(now) >= REST;
                (state.way, state.way_began) = (0.0, now);
                has_used || !state.is_armed && now - arming_began >= RESTLESS
            } else {
                if now - state.way_began > WAY_TIME {
                    (state.way, state.way_began) = (0.0, now);
                }
                if moves != state.moves {
                    state.way += pointer.distance(state.pointer);
                }
                has_used || state.way >= WAY_BACK
            };
            (state.moves, state.pointer) = (moves, pointer);
            (sessions, is_back)
        };
        if is_escape {
            sessions.iter().for_each(|session| self.stop(Some(session), "escape"));
            return;
        }
        if !is_back {
            return;
        }
        for session in sessions {
            let place = {
                let mut state = self.state();
                state.touched.insert(session.clone());
                state.places.get(&session).cloned()
            };
            let (app, window) = place.map(|place| (place.app, place.window)).unwrap_or_default();
            (self.tell)(Event::Person { session, app, window });
        }
    }

    /// An app that comes to the front because of our work takes the keyboard away from the person. The one they were in
    /// gets it back at once.
    fn keep_front(&self, now: f64) {
        if self.senses.is_switch_down() {
            self.state().switched = now;
        }
        let Some(front) = self.senses.front() else { return };
        let has_clicked = self.senses.since_click() < SWITCH_TIME;
        let (before, app) = {
            let mut state = self.state();
            let is_wanted = has_clicked || now - state.switched < SWITCH_TIME;
            let Some(place) = state.places.values().find(|place| place.pid == front).cloned() else {
                // While an app opens, this may be that one.
                if state.openings == 0 || is_wanted {
                    (state.front, state.is_taken) = (Some(front), false);
                }
                return;
            };
            // There it belongs in front.
            if state.in_front.contains(&place.session) || state.live.contains(&place.session) {
                (state.front, state.is_taken) = (Some(front), false);
                return;
            }
            // It was in front before the work began, or the person went there.
            let Some(before) = state.front.filter(|before| *before != front && !state.is_taken) else { return };
            if is_wanted {
                state.front = Some(front);
                return;
            }
            state.is_taken = true;
            state.taken_count += 1;
            (before, place.app)
        };
        (self.bring_back)(before);
        (self.tell)(Event::CameToFront { app });
    }
}

fn is_third_escape(state: &mut State, now: f64) -> bool {
    state.escapes.retain(|time| now - time < ESCAPE_TIME);
    state.escapes.push(now);
    if state.escapes.len() < 3 {
        return false;
    }
    state.escapes.clear();
    true
}

/// The person has app 1 in front, with window 10. An agent works in app 2, in window 20 at the left and its sheet 21.
#[cfg(test)]
mod tests {
    use super::*;
    use crate::geometry::Rect;
    use crate::senses::fake::{Facts, FakeSenses};
    use crate::senses::ScreenWindow;

    struct Room {
        senses: Arc<FakeSenses>,
        heard: Arc<Mutex<Vec<Event>>>,
        back: Arc<Mutex<Vec<Pid>>>,
        watch: Arc<Watch>,
    }

    fn place(session: &str, app: &str, pid: Pid, ids: &[WindowId]) -> Place {
        Place { session: session.into(), app: app.into(), pid, window: 1, ids: ids.iter().copied().collect() }
    }

    fn window(id: WindowId, pid: Pid, frame: Rect) -> ScreenWindow {
        ScreenWindow { id, pid, level: 0, frame }
    }

    const TIMED: Beginning = Beginning { is_timed: true, in_front: false, live: false, idle: false };
    const QUIET: Beginning = Beginning { is_timed: false, in_front: false, live: false, idle: false };
    const FRONT: Beginning = Beginning { in_front: true, ..QUIET };
    const LIVE: Beginning = Beginning { live: true, ..QUIET };

    fn room() -> Room {
        let senses = Arc::new(FakeSenses::default());
        senses.set(|facts| {
            facts.front = Some(1);
            facts.windows = vec![
                window(10, 1, Rect::new(500.0, 0.0, 400.0, 400.0)),
                window(21, 2, Rect::new(100.0, 100.0, 100.0, 100.0)),
                window(20, 2, Rect::new(0.0, 0.0, 600.0, 400.0)),
            ];
        });
        let (heard, back) = (Arc::new(Mutex::new(Vec::new())), Arc::new(Mutex::new(Vec::new())));
        let (ear, given) = (heard.clone(), back.clone());
        let focused = |pid| Some(if pid == 2 { 20 } else { 10 });
        let watch = Watch::new(senses.clone(), focused, move |pid| given.lock().unwrap().push(pid), move |event| ear.lock().unwrap().push(event));
        watch.begin("a", QUIET);
        watch.work(place("a", "two", 2, &[20, 21]), false);
        Room { senses, heard, back, watch }
    }

    impl Room {
        fn press_with(&self, now: f64, change: impl FnOnce(&mut Facts)) {
            self.senses.set(|facts| {
                facts.keys += 1;
                change(facts);
            });
            self.watch.look(now);
        }

        fn press(&self, now: f64) {
            self.press_with(now, |_| {});
        }

        fn click(&self, x: f64, y: f64) {
            self.senses.set(|facts| {
                facts.clicks += 1;
                facts.pointer = Point::new(x, y);
            });
            self.watch.look(0.0);
        }

        fn escape(&self, now: f64) {
            self.press_with(now, |facts| facts.is_escape_down = true);
            self.senses.set(|facts| facts.is_escape_down = false);
            self.watch.look(now + 0.05);
        }

        fn move_to(&self, x: f64, now: f64, is_person: bool) {
            self.senses.set(|facts| {
                facts.moves += u32::from(is_person);
                facts.pointer = Point::new(x, 0.0);
            });
            self.watch.look(now);
        }

        fn front(&self, pid: Pid) {
            self.senses.set(|facts| facts.front = Some(pid));
        }

        fn heard(&self) -> Vec<Event> {
            self.heard.lock().unwrap().clone()
        }

        fn back(&self) -> Vec<Pid> {
            self.back.lock().unwrap().clone()
        }

        fn why(&self, session: &str) -> Option<Why> {
            self.watch.check(session).err().map(|trouble| trouble.why)
        }

        fn take_over(&self) {
            self.watch.begin("a", FRONT);
            self.watch.look(0.0);
            self.watch.look(0.5);
        }
    }

    fn person_in_two() -> Event {
        Event::Person { session: "a".into(), app: "two".into(), window: 1 }
    }

    fn stopped_by(by: &str, sessions: &[&str]) -> Event {
        Event::Stopped { by: by.into(), sessions: sessions.iter().map(|session| session.to_string()).collect() }
    }

    fn came_to_front(app: &str) -> Event {
        Event::CameToFront { app: app.into() }
    }

    #[test]
    fn leaves_the_person_alone_in_their_own_window() {
        let room = room();
        room.press(0.0);
        room.click(550.0, 50.0);
        assert!(room.heard().is_empty());
        assert_eq!(room.why("a"), None);
    }

    #[test]
    fn stops_when_the_person_clicks_into_the_window() {
        for (x, y) in [(50.0, 50.0), (150.0, 150.0)] {
            let room = room();
            room.click(x, y);
            room.click(x, y);
            assert_eq!(room.heard(), [person_in_two()]);
            assert_eq!(room.watch.check("a"), Err(Trouble::new(Why::Person, "The person works in this window.")));
        }
    }

    #[test]
    fn stops_when_the_person_types_into_the_window() {
        let room = room();
        room.senses.set(|facts| (facts.since_click, facts.front) = (0.1, Some(2)));
        room.watch.look(0.0);
        room.press(1.0);
        assert_eq!(room.heard(), [person_in_two()]);
    }

    #[test]
    fn a_key_that_landed_there_by_mistake_stops_nothing() {
        let room = room();
        room.press_with(0.0, |facts| facts.front = Some(2));
        assert_eq!(room.heard(), [came_to_front("two")]);
        assert_eq!(room.why("a"), None);
    }

    #[test]
    fn goes_on_when_the_person_says_so() {
        let room = room();
        room.click(50.0, 50.0);
        room.watch.go_on("a");
        assert_eq!(room.why("a"), None);
        // What they did before does not count again.
        room.watch.look(1.0);
        assert_eq!(room.why("a"), None);
        room.click(50.0, 50.0);
        assert_eq!(room.heard().len(), 2);
    }

    #[test]
    fn only_the_session_in_this_window_stops() {
        let room = room();
        room.watch.begin("b", QUIET);
        room.watch.work(place("b", "one", 1, &[11]), false);
        room.click(50.0, 50.0);
        assert_eq!(room.why("b"), None);
        assert!(room.why("a").is_some());
    }

    #[test]
    fn three_times_escape_stops_everything() {
        let room = room();
        room.watch.begin("b", QUIET);
        room.watch.work(place("b", "one", 1, &[11]), false);
        [0.0, 0.3, 0.6].into_iter().for_each(|time| room.escape(time));
        assert_eq!(room.heard(), [stopped_by("escape", &["a", "b"])]);
        for session in ["a", "b"] {
            assert_eq!(room.watch.check(session), Err(Trouble::new(Why::Stopped, "The work was stopped.")));
        }
    }

    #[test]
    fn handing_over_hides_the_mark_but_keeps_stop() {
        let room = room();
        room.watch.rest("a", true);
        assert!(room.watch.places().is_empty());
        assert!(room.watch.must_be_watched("a").is_err());
        [0.0, 0.3, 0.6].into_iter().for_each(|time| room.escape(time));
        assert_eq!(room.heard(), [stopped_by("escape", &["a"])]);
    }

    #[test]
    fn stops_without_a_window() {
        for by in ["key", "menu"] {
            let room = room();
            room.watch.rest("a", false);
            room.watch.begin("b", QUIET);
            room.watch.stop(None, by);
            assert_eq!(room.heard(), [stopped_by(by, &["b"])]);
        }
    }

    #[test]
    fn a_stop_of_all_is_lifted_for_each_alone() {
        let room = room();
        room.watch.begin("b", QUIET);
        room.watch.stop(None, "menu");
        room.watch.go_on("a");
        assert_eq!(room.why("a"), None);
        assert!(room.why("b").is_some());
        // Ending the work and beginning again is no way around it.
        room.watch.rest("b", false);
        room.watch.begin("b", QUIET);
        assert!(room.why("b").is_some());
    }

    #[test]
    fn nothing_is_done_without_watch() {
        let room = room();
        assert_eq!(room.watch.must_be_watched("b"), Err(Trouble::unclear("Say watch first.")));
        assert!(room.watch.must_be_watched("a").is_ok());
        room.watch.rest("a", false);
        assert!(room.watch.must_be_watched("a").is_err());
        // A step that was still under way does not bring it back.
        room.watch.work(place("a", "two", 2, &[20]), false);
        assert!(room.watch.places().is_empty());
    }

    #[test]
    fn the_person_at_the_window_stays_there_when_the_work_ends() {
        let room = room();
        room.click(50.0, 50.0);
        room.watch.rest("a", false);
        room.watch.begin("a", QUIET);
        assert_eq!(room.why("a"), Some(Why::Person));
    }

    #[test]
    fn slow_or_held_escape_does_nothing() {
        let room = room();
        [0.0, 1.0, 2.0].into_iter().for_each(|time| room.escape(time));
        room.senses.set(|facts| facts.is_escape_down = true);
        [3.0, 3.1, 3.2, 3.3].into_iter().for_each(|time| room.watch.look(time));
        assert!(room.heard().is_empty());
        assert_eq!(room.why("a"), None);
    }

    #[test]
    fn a_pause_ends_at_once_when_it_is_stopped() {
        let room = room();
        let (watch, start) = (room.watch.clone(), Instant::now());
        let work = std::thread::spawn(move || watch.pause(5_000, "a"));
        std::thread::sleep(Duration::from_millis(60));
        room.watch.stop(None, "menu");
        assert!(work.join().unwrap().is_err());
        assert!(start.elapsed() < Duration::from_millis(500));
    }

    #[test]
    fn one_session_can_be_stopped_alone() {
        let room = room();
        room.watch.stop(Some("b"), "helper");
        assert_eq!(room.why("a"), None);
        assert!(room.why("b").is_some());
        room.watch.go_on("b");
        assert_eq!(room.why("b"), None);
    }

    #[test]
    fn a_locked_pc_rests() {
        let room = room();
        room.senses.set(|facts| facts.is_locked = true);
        room.watch.look(0.0);
        assert_eq!(room.watch.check("a"), Err(Trouble::new(Why::Locked, "The screen is locked.")));
        room.senses.set(|facts| facts.is_locked = false);
        room.watch.look(1.0);
        assert_eq!(room.heard(), [Event::Locked, Event::Unlocked]);
        assert_eq!(room.why("a"), None);
    }

    #[test]
    fn an_app_that_takes_the_front_gives_it_back() {
        let room = room();
        // Also while the person is typing.
        room.senses.set(|facts| (facts.front, facts.idle) = (Some(2), 0.05));
        room.watch.look(10.0);
        room.watch.look(10.03);
        assert_eq!(room.back(), [1]);
        assert_eq!(room.heard(), [came_to_front("two")]);
        assert_eq!(room.watch.taken_count(), 1);
        // And once more, when it does it again.
        room.front(1);
        room.watch.look(11.0);
        room.front(2);
        room.watch.look(12.0);
        assert_eq!(room.back(), [1, 1]);
    }

    #[test]
    fn a_person_who_goes_there_stays_there() {
        let room = room();
        room.senses.set(|facts| facts.is_switch_down = true);
        room.watch.look(10.0);
        room.senses.set(|facts| (facts.is_switch_down, facts.front) = (false, Some(2)));
        room.watch.look(10.4);
        room.watch.look(30.0);
        assert!(room.back().is_empty());
    }

    #[test]
    fn a_person_who_clicks_there_stays_there() {
        let room = room();
        room.senses.set(|facts| (facts.since_click, facts.front) = (0.1, Some(2)));
        room.watch.look(10.0);
        room.senses.set(|facts| facts.since_click = 50.0);
        room.watch.look(60.0);
        assert!(room.back().is_empty());
    }

    #[test]
    fn work_in_the_app_in_front_leaves_it_there() {
        let room = room();
        room.watch.rest("a", false);
        room.front(2);
        room.watch.begin("a", QUIET);
        room.watch.work(place("a", "two", 2, &[20]), false);
        room.watch.look(10.0);
        assert!(room.back().is_empty());
    }

    /// It may be in front before anybody knows its process.
    #[test]
    fn an_app_that_opens_in_front_gives_it_back_too() {
        let room = room();
        room.watch.rest("a", false);
        room.watch.begin("a", QUIET);
        room.watch.begin_opening();
        room.front(3);
        room.watch.look(10.0);
        room.watch.work(place("a", "three", 3, &[]), false);
        room.watch.end_opening();
        room.watch.look(10.1);
        assert_eq!(room.back(), [1]);
        assert_eq!(room.heard(), [came_to_front("three")]);
    }

    #[test]
    fn a_session_works_the_way_it_began() {
        let room = room();
        room.watch.rest("a", false);
        assert_eq!(room.watch.way("a"), Way::Background);
        room.watch.begin("a", FRONT);
        assert_eq!(room.watch.way("a"), Way::Shortcut);
        room.watch.begin("a", Beginning { live: true, ..FRONT });
        assert_eq!(room.watch.way("a"), Way::Live);
        assert!(room.watch.way("a").works_in_front());
        room.watch.rest("a", false);
        assert_eq!(room.watch.way("a"), Way::Background);
    }

    #[test]
    fn the_mouse_and_other_windows_are_free_while_live() {
        let room = room();
        room.watch.begin("a", LIVE);
        room.press(0.0);
        room.click(550.0, 50.0);
        room.front(2);
        (1..=10).for_each(|step| room.move_to(f64::from(step) * 70.0, f64::from(step), true));
        assert!(room.back().is_empty() && room.heard().is_empty());
        assert_eq!(room.why("a"), None);
        room.escape(11.0);
        assert_eq!(room.why("a"), None);
        room.escape(11.4);
        room.escape(11.8);
        assert_eq!(room.heard(), [stopped_by("escape", &["a"])]);
        assert!(room.why("a").is_some());
    }

    #[test]
    fn the_step_waits_for_the_last_key_in_this_window() {
        let room = room();
        room.watch.begin("a", LIVE);
        room.front(2);
        room.click(150.0, 150.0);
        assert!(room.why("a").is_some());
        room.press(0.3);
        room.press(0.6);
        room.watch.look(0.92);
        assert_eq!(room.why("a"), Some(Why::Person));
        assert_eq!(room.heard(), [person_in_two()]);
        room.watch.look(1.1);
        assert_eq!(room.why("a"), None);
        assert!(room.back().is_empty());
    }

    #[test]
    fn the_first_live_step_also_waits_for_typing() {
        let room = room();
        room.watch.begin("a", LIVE);
        room.senses.set(|facts| (facts.front, facts.idle) = (Some(2), 0.1));
        room.watch.work(place("a", "two", 2, &[20]), false);
        assert_eq!(room.why("a"), Some(Why::Person));
    }

    #[test]
    fn typing_elsewhere_does_not_interrupt_the_app_in_front() {
        let room = room();
        room.watch.begin("a", LIVE);
        room.senses.set(|facts| (facts.front, facts.focused_app, facts.idle) = (Some(2), Some(99), 0.05));
        room.watch.work(place("a", "two", 2, &[20]), false);
        assert_eq!(room.why("a"), None);
        assert!(room.watch.check_live("a").is_ok());
        room.press(0.2);
        assert!(room.heard().is_empty());
        assert_eq!(room.why("a"), None);
        // Once the keyboard is back in the app, typing still pauses work there.
        room.senses.set(|facts| facts.focused_app = Some(2));
        room.press(0.4);
        assert_eq!(room.heard(), [person_in_two()]);
    }

    #[test]
    fn a_click_between_two_looks_also_stops_a_live_press() {
        let room = room();
        room.watch.begin("a", LIVE);
        assert!(room.watch.check_live("a").is_ok());
        room.senses.set(|facts| (facts.since_click, facts.idle, facts.pointer) = (0.01, 0.01, Point::new(120.0, 150.0)));
        assert_eq!(room.watch.check_live("a").unwrap_err().why, Why::Person);
        room.senses.set(|facts| facts.pointer = Point::new(610.0, 150.0));
        assert!(room.watch.check_live("a").is_ok());
        room.senses.set(|facts| facts.is_locked = true);
        assert_eq!(room.watch.check_live("a").unwrap_err().why, Why::Locked);
        room.senses.set(|facts| facts.is_locked = false);
        room.watch.begin("a", Beginning { idle: true, ..LIVE });
        assert!(room.watch.check_live("a").is_err());
    }

    #[test]
    fn escape_works_between_tasks_without_a_timer() {
        let room = room();
        let timed = Beginning { is_timed: true, ..LIVE };
        room.watch.begin("a", timed);
        assert!(!room.watch.is_idle());
        room.watch.begin("a", Beginning { idle: true, ..timed });
        assert!(room.watch.is_idle() && room.watch.places().is_empty());
        assert!(room.watch.must_be_watched("a").is_err());
        [0.0, 0.3, 0.6].into_iter().for_each(|time| room.watch.escape_while_idle(time));
        assert_eq!(room.heard(), [stopped_by("escape", &["a"])]);
        room.watch.go_on("a");
        room.watch.stop(None, "key");
        assert_eq!(room.heard().last(), Some(&stopped_by("key", &["a"])));
        room.watch.rest("a", false);
        assert!(room.watch.is_idle());
    }

    #[test]
    fn the_mouse_gives_the_pc_back() {
        let room = room();
        room.take_over();
        // The hands move it too, and that is no person.
        room.move_to(400.0, 1.0, false);
        // A bump against the table is none either.
        room.move_to(404.0, 1.1, true);
        room.move_to(400.0, 1.2, true);
        assert!(room.heard().is_empty());
        room.move_to(430.0, 1.3, true);
        room.move_to(460.0, 1.4, true);
        assert_eq!(room.heard(), [person_in_two()]);
        assert_eq!(room.why("a"), Some(Why::Person));
        // The way back from the button does not take it away again.
        room.watch.go_on("a");
        (1..=5).for_each(|step| room.move_to(460.0 + f64::from(step) * 50.0, 1.5 + f64::from(step) / 10.0, true));
        assert_eq!(room.heard().len(), 1);
        room.watch.look(2.5);
        (1..=3).for_each(|step| room.move_to(710.0 - f64::from(step) * 20.0, 2.5 + f64::from(step) / 10.0, true));
        assert_eq!(room.heard().len(), 2);
    }

    #[test]
    fn a_hand_that_never_rests_gets_it_too() {
        let room = room();
        room.watch.begin("a", FRONT);
        (0..=20).for_each(|step| room.move_to(f64::from(step) * 30.0, f64::from(step) / 10.0, true));
        assert!(room.heard().is_empty());
        (21..=30).for_each(|step| room.move_to(f64::from(step) * 30.0, f64::from(step) / 10.0, true));
        assert_eq!(room.heard(), [person_in_two()]);
    }

    #[test]
    fn so_does_a_key_in_any_window() {
        let room = room();
        room.take_over();
        room.press(0.0);
        assert_eq!(room.heard(), [person_in_two()]);
    }

    #[test]
    fn one_escape_ends_it() {
        let room = room();
        room.take_over();
        room.press_with(0.0, |facts| facts.is_escape_down = true);
        assert_eq!(room.heard(), [stopped_by("escape", &["a"])]);
    }

    #[test]
    fn its_app_stays_in_front() {
        let room = room();
        room.take_over();
        room.front(2);
        room.watch.look(5.0);
        assert!(room.back().is_empty() && room.heard().is_empty());
        // Once it works behind the person again, it does not.
        room.watch.begin("a", QUIET);
        room.front(1);
        room.watch.look(6.0);
        room.front(2);
        room.watch.look(7.0);
        assert_eq!(room.back(), [1]);
    }

    #[test]
    fn a_ready_control_neither_waits_nor_ignores_a_stop() {
        let room = room();
        let mut reads = 0;
        let is_ready = room.watch.wait(20, "a", || {
            reads += 1;
            true
        });
        assert_eq!((is_ready, reads), (Ok(true), 1));
        assert_eq!(room.watch.wait(0, "a", || false), Ok(false));
        room.watch.stop(Some("a"), "escape");
        assert!(room.watch.wait(20, "a", || true).is_err());
    }

    #[test]
    fn a_change_while_waiting_can_still_take_the_pc_back() {
        for ready in [false, true] {
            let room = room();
            let result = room.watch.wait(40, "a", || {
                room.senses.set(|facts| facts.is_locked = true);
                ready
            });
            assert!(result.is_err());
        }
    }

    #[test]
    fn listens_only_while_somebody_works() {
        struct Listening(FakeSenses, Mutex<Vec<Attention>>);
        impl Senses for Listening {
            fn keys(&self) -> u32 {
                self.0.keys()
            }
            fn clicks(&self) -> u32 {
                self.0.clicks()
            }
            fn moves(&self) -> u32 {
                self.0.moves()
            }
            fn idle(&self) -> f64 {
                self.0.idle()
            }
            fn since_click(&self) -> f64 {
                self.0.since_click()
            }
            fn pointer(&self) -> Point {
                self.0.pointer()
            }
            fn is_escape_down(&self) -> bool {
                self.0.is_escape_down()
            }
            fn is_switch_down(&self) -> bool {
                self.0.is_switch_down()
            }
            fn is_locked(&self) -> bool {
                self.0.is_locked()
            }
            fn front(&self) -> Option<Pid> {
                self.0.front()
            }
            fn windows(&self) -> Vec<ScreenWindow> {
                self.0.windows()
            }
            fn app_at(&self, point: Point) -> Option<Pid> {
                self.0.app_at(point)
            }
            fn attend(&self, attention: Attention) {
                self.1.lock().unwrap().push(attention);
            }
        }
        let senses = Arc::new(Listening(FakeSenses::default(), Mutex::new(Vec::new())));
        let watch = Watch::new(senses.clone(), |_| None, |_| {}, |_| {});
        let last = || senses.1.lock().unwrap().last().copied();
        watch.begin("a", TIMED);
        assert_eq!(last(), Some(Attention::All));
        watch.rest("a", true);
        assert_eq!(last(), Some(Attention::All));
        watch.begin("a", Beginning { live: true, idle: true, ..TIMED });
        assert_eq!(last(), Some(Attention::StopKeys));
        watch.rest("a", false);
        assert_eq!(last(), Some(Attention::None));
    }
}
