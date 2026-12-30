//! The steps in a window. Whatever can be done by naming a thing is done so: it works behind other windows and touches
//! neither the pointer nor the keyboard of the person. Keys and clicks come only where there is no other way.

mod drag;
mod keys;
mod press;
mod scroll;
mod write;

use super::desk::{is_in_front, View, WinDesk};
use super::input;
use super::window;
use super::apps;
use crate::answer::{Cut, Note, StepAnswer};
use crate::geometry::Point;
use crate::picture::Picture;
use crate::pointer::Pointer;
use crate::question::Question;
use crate::reading::Found;
use crate::stage::Moment;
use crate::thing::{Thing, WindowState};
use crate::trouble::{Outcome, Trouble, Why};
use crate::watch::{Place, Watch, Way};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::time::{Duration, Instant};
use windows::Win32::Foundation::HWND;

const FIRST_READ: u64 = 12;
const QUIET_READ: u64 = 28;

/// What was done until now.
struct Deed {
    has_begun: bool,
    moved: bool,
    target: Option<Point>,
    is_revealing: bool,
    written: Option<(i64, String)>,
    /// The mark of the window that somebody said yes to, and when it was last compared.
    mark: Option<String>,
    looked: Instant,
}

/// What a step holds in its hands.
pub struct Step<'a> {
    pub desk: &'a WinDesk,
    pub question: &'a Question,
    pub session: &'a str,
    pub way: Way,
    pub view: View,
    before: Moment,
    /// What lay over the window. It comes back there when the app lifted it.
    above: Option<HWND>,
    deed: Deed,
}

pub fn secret() -> Trouble {
    Trouble::secret()
}

fn changed() -> Trouble {
    Trouble::new(Why::Changed, "The window is not what it was any more.")
}

fn not_in_front() -> Trouble {
    Trouble::new(Why::Changed, "The window is no longer in front.")
}

fn outside() -> Trouble {
    Trouble::unclear("This place is outside the window.")
}

fn off(name: &str) -> Trouble {
    Trouble::impossible(format!("\"{name}\" is switched off."))
}

fn compare(state: &WindowState, mark: &str) -> Outcome<()> {
    if mark == state.mark { Ok(()) } else { Err(changed()) }
}

impl WinDesk {
    pub fn do_step(&self, question: &Question, session: &str) -> Outcome<StepAnswer> {
        let watch = &*self.room.watch;
        watch.must_be_watched(session)?;
        watch.check(session)?;
        let mut view = self.view(question.window, None)?;
        self.note_what_changed_meanwhile(&view.state);
        let mark = question.mark();
        if let Some(mark) = mark {
            compare(&view.state, mark)?;
        }
        watch.work(self.place(session, &view), true);
        watch.check(session)?;
        let way = watch.way(session);
        if way.works_in_front() && self.come_forward(&view, session)? {
            // Some apps read their files again when they come to the front.
            let now = self.view(Some(view.window.number), None)?;
            if mark.is_some_and(|mark| now.state.things != view.state.things || now.state.mark != mark) {
                return Err(changed());
            }
            view = now;
        }
        let deed = Deed {
            has_begun: false,
            moved: false,
            target: None,
            is_revealing: false,
            written: None,
            mark: mark.map(str::to_owned).or_else(|| (way == Way::Live).then(|| view.state.mark.clone())),
            looked: Instant::now(),
        };
        let above = window::above(view.window.handle);
        let mut step = Step { desk: self, question, session, way, view, before: self.room.stage.now(), above, deed };
        let result = step.go();
        let keeps_pointer = result.is_ok() && question.is_quick();
        if way == Way::Live && !keeps_pointer {
            self.pointer.rest(session);
        }
        result
    }

    pub fn place(&self, session: &str, view: &View) -> Place {
        Place { session: session.into(), app: self.app.id.clone(), pid: self.pid, window: view.window.number, ids: view.ids() }
    }

    /// Whoever takes over the PC works in front of the person. Says whether the window had to be brought there.
    fn come_forward(&self, view: &View, session: &str) -> Outcome<bool> {
        let window = view.window.handle;
        if is_in_front(window) || view.ids().contains(&window::front().map_or(0, window::number)) {
            return Ok(false);
        }
        self.room.watch.check(session)?;
        apps::to_front(view.top);
        let end = Instant::now() + Duration::from_millis(500);
        while !is_in_front(window) && Instant::now() < end {
            self.room.watch.pause(10, session)?;
        }
        Ok(true)
    }
}

impl<'a> Step<'a> {
    pub fn watch(&self) -> &'a Watch {
        &self.desk.room.watch
    }

    /// Waits some milliseconds, and fails as soon as the work was stopped or the person is at the window.
    pub fn pause(&self, milliseconds: u64) -> Outcome<()> {
        self.watch().pause(milliseconds, self.session)
    }

    pub fn wait(&self, up_to: u64, ready: impl FnMut() -> bool) -> Outcome<bool> {
        self.watch().wait(up_to, self.session, ready)
    }

    fn pointer(&self) -> Option<&Pointer> {
        (self.way == Way::Live).then_some(&*self.desk.pointer)
    }

    fn arrive(&mut self, target: Point, is_batch: bool, is_revealing: bool) -> Outcome<()> {
        self.desk.pointer.travel(target, is_batch, self.session, self.watch())?;
        (self.deed.target, self.deed.is_revealing, self.deed.moved) = (Some(target), is_revealing, true);
        Ok(())
    }

    /// Fails when the window has another mark now.
    fn confirm(&mut self, mark: &str) -> Outcome<()> {
        let current = self.desk.view(Some(self.view.window.number), None)?;
        compare(&current.state, mark)?;
        if self.way == Way::Live {
            self.require_front(&current)?;
            if let Some(target) = self.deed.target {
                if self.destination(&current)? != target {
                    return Err(Trouble::new(Why::Changed, "The target moved."));
                }
            }
        }
        Ok(())
    }

    /// Comes right before whatever changes something in the app: the last moment to find out that it should not be done
    /// any more. From then on nobody can say that nothing was done.
    pub fn begin(&mut self, presses_button: bool) -> Outcome<()> {
        self.watch().check(self.session)?;
        if !self.deed.has_begun && (self.deed.moved || self.deed.looked.elapsed() > Duration::from_millis(250)) {
            if let Some(mark) = self.deed.mark.clone() {
                self.confirm(&mark)?;
                self.watch().check(self.session)?;
            }
        }
        if let Some(pointer) = self.pointer() {
            self.watch().check_live(self.session)?;
            if let Some(target) = self.deed.target.filter(|_| !self.deed.has_begun) {
                let sign = if self.deed.is_revealing {
                    "scroll"
                } else if presses_button {
                    "press"
                } else {
                    self.question.what.as_str()
                };
                pointer.act(sign, target, self.session)?;
            }
        }
        self.deed.has_begun = true;
        Ok(())
    }

    // One step

    fn go(&mut self) -> Outcome<StepAnswer> {
        let question = self.question;
        let mark = question.mark();
        if self.way == Way::Live {
            self.require_front(&self.view)?;
        }
        // A row that was searched for may be out of sight. A person would go there first.
        if let Some(hidden) = question.thing.filter(|number| !self.view.found.contains_key(number) && question.what != "scroll") {
            let row = self.desk.thing(Some(hidden), &self.view, question.expect.as_ref(), false)?;
            if self.way == Way::Live {
                let target = self.destination(&self.view)?;
                self.arrive(target, true, true)?;
                self.begin(false)?;
            }
            self.reveal(&row)?;
            let end = Instant::now() + Duration::from_millis(80);
            loop {
                self.pause(10)?;
                self.view = self.desk.view(Some(self.view.window.number), None)?;
                if self.view.found.contains_key(&hidden) || Instant::now() >= end {
                    break;
                }
            }
            // Scrolling may have brought other fields into sight. Keep the mark that was judged.
            (self.deed.has_begun, self.deed.looked) = (false, Instant::now());
            if let Some(mark) = mark {
                compare(&self.view.state, mark)?;
            }
        }
        // A preview of a popup actually opens it. A preview of a key only looks up its meaning.
        if !question.only_says() || self.way == Way::Live && question.what == "choose" && question.thing.is_some() {
            match self.way {
                Way::Background => {}
                Way::Shortcut => {
                    if let Some(place) = self.shown_place() {
                        self.point_for_shortcut(place)?;
                    }
                }
                Way::Live => {
                    let target = self.destination(&self.view)?;
                    self.arrive(target, question.batch == Some(true) || question.is_quick(), false)?;
                }
            }
        }
        let mut answer = StepAnswer { how: "nothing".into(), ..StepAnswer::default() };
        let eyes = if self.needs_eyes() { self.eyes() } else { None };
        match self.act(&mut answer, eyes) {
            Ok(()) => Ok(answer),
            Err(trouble) => {
                // Also a step that went wrong may have brought the app to the front.
                let notes = self.restore();
                let Some(cut) = Cut::of(&trouble).filter(|_| self.deed.has_begun) else { return Err(trouble) };
                answer.cut = Some(cut);
                answer.notes = sorted(answer.notes.iter().copied().chain(notes));
                // When it was the person who came, the agent goes on later, and wants to know where it was.
                if cut == Cut::Person || cut == Cut::Secret {
                    answer.state = self.desk.view(Some(self.view.window.number), None).ok().map(|view| view.state);
                }
                answer.changed = answer.state.as_ref() != Some(&self.view.state);
                Ok(answer)
            }
        }
    }

    fn act(&mut self, answer: &mut StepAnswer, eyes: Option<Picture>) -> Outcome<()> {
        let question = self.question;
        match question.what.as_str() {
            "press" => answer.how = self.press()?.into(),
            "write" => answer.how = self.write(answer)?.into(),
            "choose" => self.choose(answer)?,
            "scroll" => answer.how = self.scroll()?.into(),
            "drag" => answer.how = self.drag()?.into(),
            "keys" => self.keys(answer)?,
            other => return Err(Trouble::unclear(format!("There is no step {other}."))),
        }
        // Somebody only wanted to know something. To find out, a menu may have been open for a moment.
        if answer.choices.is_some() || question.only_says() {
            answer.state = Some(self.view.state.clone());
            answer.notes = self.restore();
            return Ok(());
        }
        // A live viewport move has already read back how far it is. Waiting for the visible labels to change can add
        // 1.5 seconds in a text editor. Wheels, targets and batches of a model settle as always.
        let is_plain_scroll = question.what == "scroll" && question.thing.is_none() && question.expect.is_none() && question.batch != Some(true);
        if self.way == Way::Live && question.is_quick() && is_plain_scroll && ["value", "nothing"].contains(&answer.how.as_str()) {
            self.watch().check(self.session)?;
            let after = self.desk.view(Some(self.view.window.number), None)?;
            self.require_front(&after)?;
            self.desk.remember(Some(&after.state));
            answer.state = Some(after.state);
            answer.changed = answer.how == "value";
            answer.notes = self.restore();
            return Ok(());
        }
        self.settle(eyes, question.is_quick() && self.opens_nothing(), answer)
    }

    // In front

    /// Gives back what the app took: the front, and the place of its window behind others.
    fn restore(&self) -> Vec<Note> {
        if self.way == Way::Live {
            return Vec::new();
        }
        let window = self.view.window.handle;
        let is_behind = self.way == Way::Background && window::front().map(window::pid) != Some(self.desk.pid);
        if let Some(above) = self.above.filter(|above| is_behind && window::above(window) != Some(*above)) {
            window::put_under(window, above);
        }
        self.desk.room.stage.put_back(self.desk.pid, &self.before)
    }

    fn require_front(&self, view: &View) -> Outcome<()> {
        let is_here = view.away().is_none() && window::front().is_some_and(|front| view.ids().contains(&window::number(front)));
        if is_here { Ok(()) } else { Err(not_in_front()) }
    }

    /// Takes the pointer there, so that the person sees where the work goes on. It is quick, and slows down at the end.
    fn point_for_shortcut(&mut self, end: Point) -> Outcome<()> {
        let start = self.watch().senses.pointer();
        let way = start.distance(end);
        if way <= 3.0 {
            return Ok(());
        }
        let count = ((way / 100.0) as i32).clamp(3, 6);
        self.deed.moved = true;
        for step in 1..=count {
            self.watch().check(self.session)?;
            if self.watch().way(self.session) != Way::Shortcut {
                return Err(Trouble::new(Why::Stopped, "The work was stopped."));
            }
            let left = (1.0 - f64::from(step) / f64::from(count)).powi(3);
            input::point_at(Point::new(end.x + (start.x - end.x) * left, end.y + (start.y - end.y) * left));
            if step < count {
                self.pause(4)?;
            }
        }
        Ok(())
    }

    /// Where a person would point for this step.
    fn shown_place(&self) -> Option<Point> {
        if let Some(at) = self.question.place() {
            return Some(self.view.on_screen(at));
        }
        let seen = self.view.found.get(&self.question.thing?)?.seen;
        (!seen.is_null() && seen.width > 1.0 && seen.height > 1.0).then(|| seen.middle())
    }

    fn destination(&self, view: &View) -> Outcome<Point> {
        let question = self.question;
        if let Some(at) = question.place() {
            let point = view.on_screen(at);
            return if view.part_at(point).is_some() { Ok(point) } else { Err(outside()) };
        }
        if let Some(point) = question.path.as_ref().and_then(|path| path.first()).and_then(|title| super::menus::place_of(view.top, title)) {
            return Ok(point);
        }
        let mut number = question.thing;
        if question.what == "keys" || question.what == "write" {
            number = number.or(view.state.focused);
            if question.what == "keys" {
                let keys = self.list_of_keys()?;
                if let Some(key) = keys.first().filter(|key| !key.has_command() && !key.flags.alt && !key.is_function()) {
                    let what = self.meaning(key, number, view).0;
                    if what.what == "button" {
                        number = what.thing;
                    }
                }
            }
        }
        if let Some(item) = number.and_then(|number| view.found.get(&number)) {
            if item.is_secret {
                return Err(secret());
            }
            return place_of(item, view);
        }
        if question.what == "scroll" || number.is_some() {
            if let Some(shown) = view.scroller.as_ref().map(|scroller| scroller.frame.intersection(view.top_frame)).filter(|shown| shown.is_seen()) {
                return Ok(shown.middle());
            }
        }
        Ok(view.top_frame.middle())
    }

    fn role_of_thing(&self) -> &str {
        self.question.thing.and_then(|number| self.view.found.get(&number)).map_or("", |thing| thing.role.as_str())
    }

    /// Whether a step only changes the thing itself, as far as anybody can know.
    fn opens_nothing(&self) -> bool {
        let role = self.role_of_thing();
        self.question.what == "write" && !role.is_empty() || self.question.what == "press" && ["checkbox", "switch", "radio"].contains(&role)
    }

    /// Whether a step works on something without words. Then only a picture can say if anything happened.
    fn needs_eyes(&self) -> bool {
        self.question.at.is_some() || self.question.what == "drag" || ["canvas", "image", "group"].contains(&self.role_of_thing())
    }

    fn eyes(&self) -> Option<Picture> {
        self.desk.photo(&self.view).ok().map(|picture| picture.shrunk(640))
    }

    /// Waits until the window is quiet: until it changed and two readings in a row say the same, or nothing happened for
    /// a while. A clock never says the same twice, so what changes with every reading does not hold this up. `is_quick`:
    /// the first change is enough.
    fn settle(&mut self, eyes: Option<Picture>, is_quick: bool, answer: &mut StepAnswer) -> Outcome<()> {
        let (start, resting) = (Instant::now(), self.desk.restless());
        let mut notes: BTreeSet<Note> = answer.notes.iter().copied().collect();
        let mut ticks: HashMap<i64, usize> = HashMap::new();
        let mut last: Option<WindowState> = None;
        let mut quiet_since = start;
        let first = self.view.window.number;
        let known: HashSet<i64> = self.view.state.others.iter().map(|other| other.window).chain([first]).collect();
        let (mut number, mut next_read) = (Some(first), FIRST_READ);
        let mut final_view: Option<View>;
        if !is_quick {
            self.pause(FIRST_READ)?;
        }
        let ignored = |ticks: &HashMap<i64, usize>| -> HashSet<i64> {
            resting.iter().copied().chain(ticks.iter().filter(|(_, count)| **count >= 3).map(|(number, _)| *number)).collect()
        };
        loop {
            self.watch().check(self.session)?;
            notes.extend(self.restore());
            // A part that says nothing yet, such as a page that opens, is waited for.
            final_view = self.desk.view(number, last.as_ref().map(|_| self.session)).ok();
            // A window that came up and has to be answered first is the one to go on with.
            let modal = final_view.as_ref().and_then(|view| view.state.others.iter().find(|other| other.is_modal && !known.contains(&other.window)));
            if let Some(modal) = modal.map(|modal| modal.window) {
                number = Some(modal);
                final_view = self.desk.view(number, None).ok();
            }
            if final_view.is_none() && number.is_some() && last.is_none() && start.elapsed() > Duration::from_millis(300) {
                // The window was closed. The app goes on with another one, or has none.
                notes.insert(if apps::is_running(self.desk.pid) { Note::WindowClosed } else { Note::AppClosed });
                number = None;
                final_view = self.desk.view(None, None).ok();
            }
            self.watch().check(self.session)?;
            let state = final_view.as_ref().map(|view| view.state.clone());
            let mut is_quiet = false;
            if let Some(state) = &state {
                let previous = last.as_ref().unwrap_or(&self.view.state);
                let old: HashMap<i64, &Thing> = previous.things.iter().map(|thing| (thing.n, thing)).collect();
                for thing in state.things.iter().filter(|thing| thing.role == "text") {
                    if old.get(&thing.n).is_some_and(|was| was.role == thing.role && (was.name != thing.name || was.value != thing.value)) {
                        *ticks.entry(thing.n).or_default() += 1;
                        quiet_since = Instant::now();
                    }
                }
                is_quiet = last.is_some() && state.is_like(previous, &ignored(&ticks));
                // A ticking label alone should not count as confirmation of a click.
                if is_quiet && !ticks.is_empty() && quiet_since.elapsed() < Duration::from_millis(130) {
                    let changing: HashSet<i64> = resting.iter().chain(ticks.keys()).copied().collect();
                    is_quiet = !state.is_like(&self.view.state, &changing);
                }
            }
            let is_changed = state.as_ref().is_none_or(|state| !state.is_like(&self.view.state, &ignored(&ticks)));
            let has_state = state.is_some();
            last = state;
            if is_changed && (is_quiet || is_quick && has_state) {
                break;
            }
            if !is_changed {
                if let (Some(before), Some(now)) = (&eyes, eyes.as_ref().and_then(|_| self.eyes())) {
                    if before.is_different(&now) {
                        notes.insert(Note::LooksDifferent);
                        break;
                    }
                }
            }
            if start.elapsed() > Duration::from_millis(1_500) {
                break;
            }
            if is_changed && has_state {
                self.pause(QUIET_READ)?;
                next_read = FIRST_READ;
            } else {
                self.pause(next_read)?;
                next_read = (next_read * 2).min(80);
            }
        }
        for (number, _) in ticks.iter().filter(|(_, count)| **count >= 3) {
            self.desk.note_that_it_never_rests(*number);
        }
        if was_changed_by_app(self.deed.written.as_ref(), last.as_ref()) {
            notes.insert(Note::ChangedByApp);
        }
        self.desk.remember(last.as_ref());
        let is_other = last.as_ref().is_none_or(|last| !last.is_like(&self.view.state, &self.desk.restless()));
        answer.changed = is_other || notes.contains(&Note::LooksDifferent);
        if answer.changed {
            notes.remove(&Note::Disabled);
        }
        answer.state = last;
        answer.notes = notes.into_iter().collect();
        if let Some(view) = final_view {
            self.watch().work(self.desk.place(self.session, &view), true);
        }
        Ok(())
    }
}

fn sorted(notes: impl Iterator<Item = Note>) -> Vec<Note> {
    notes.collect::<BTreeSet<_>>().into_iter().collect()
}

pub fn gone(number: Option<i64>) -> Trouble {
    Trouble::new(Why::Gone, format!("e{} is gone. Look again.", number.unwrap_or(0)))
}

pub fn clipboard_trouble() -> Trouble {
    Trouble::new(Why::NotAllowed, "The clipboard belongs to the person.")
}

/// Where to point at something. The part of it that its list cuts off lies behind something else.
pub fn place_of(thing: &Found, view: &View) -> Outcome<Point> {
    let seen = thing.seen;
    if seen.is_null() || seen.width <= 1.0 || seen.height <= 1.0 || view.part_at(seen.middle()).is_none() {
        return Err(Trouble::new(Why::Gone, format!("{} \"{}\" is out of sight. Scroll to it first.", thing.role, thing.name)));
    }
    Ok(seen.middle())
}

/// Whether the field says something else than what was written, after everything came to rest.
pub fn was_changed_by_app(written: Option<&(i64, String)>, last: Option<&WindowState>) -> bool {
    let (Some((number, text)), Some(last)) = (written, last) else { return false };
    let Some(field) = last.thing(*number).filter(|field| !field.is_secret && field.length.is_none()) else { return false };
    field.value.as_deref().unwrap_or("") != text
}

#[cfg(test)]
mod tests {
    use super::*;

    fn state(field: Thing) -> WindowState {
        WindowState { things: vec![field], ..WindowState::default() }
    }

    #[test]
    fn notes_what_an_app_made_of_a_text() {
        let written = (4, "12.5".to_owned());
        let field = Thing { n: 4, role: "field".into(), value: Some("12.5".into()), ..Thing::default() };
        assert!(!was_changed_by_app(Some(&written), Some(&state(field.clone()))));
        assert!(was_changed_by_app(Some(&written), Some(&state(Thing { value: Some("$12.50".into()), ..field.clone() }))));
        assert!(was_changed_by_app(Some(&written), Some(&state(Thing { value: None, ..field.clone() }))));
        // Nothing is said about a password, a long text or a field that is gone.
        assert!(!was_changed_by_app(Some(&written), Some(&state(Thing { is_secret: true, value: None, ..field.clone() }))));
        assert!(!was_changed_by_app(Some(&written), Some(&state(Thing { length: Some(9_000), value: Some("a".into()), ..field.clone() }))));
        assert!(!was_changed_by_app(Some(&written), Some(&state(Thing { n: 5, ..field }))));
        assert!(!was_changed_by_app(None, Some(&WindowState::default())));
    }
}
