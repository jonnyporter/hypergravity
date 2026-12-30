//! Takes the questions, one line each, and brings them to the app they are about.

use crate::answer::{done, value, AppsAnswer, Note, OpenAnswer, StepAnswer, Voice};
use crate::apps::{self, Offer};
use crate::machine::{is_there, Desk, Machine, Opening, Room};
use crate::numbers::Counter;
use crate::question::Question;
use crate::queue::Queue;
use crate::rules::{self, Known};
use crate::senses::{Pid, Senses};
use crate::site;
use crate::stage::Stage;
use crate::trouble::{Outcome, Trouble, Why};
use crate::watch::{Beginning, Place, Watch};
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

#[derive(Default)]
struct State {
    /// The apps that somebody said yes to, by session.
    allowed: HashMap<String, HashSet<String>>,
    /// Sessions that may use dev and AI apps, in Slingshot when it is not strict.
    relaxed: HashSet<String>,
    desks: HashMap<(Pid, String), Arc<dyn Desk>>,
    /// Questions about apps that have no answer yet, those that are worked on right now with their session and app, and
    /// those that nobody waits for any more.
    asked: HashSet<i64>,
    running: HashMap<i64, (String, String)>,
    cancelled: HashSet<i64>,
}

impl State {
    fn is_allowed(&self, app: &str, session: &str) -> bool {
        self.allowed.get(session).is_some_and(|apps| apps.contains(&app.to_lowercase()))
    }
}

struct Inner {
    machine: Arc<dyn Machine>,
    offer: Offer,
    voice: Arc<Voice>,
    watch: Arc<Watch>,
    stage: Stage,
    things: Arc<Counter>,
    windows: Arc<Counter>,
    state: Mutex<State>,
    /// For questions that are about no app in particular.
    desk: Queue,
}

#[derive(Clone)]
pub struct Hands(Arc<Inner>);

fn never() -> Trouble {
    Trouble::new(Why::Never, "This app is never offered.")
}

fn not_allowed() -> Trouble {
    Trouble::new(Why::NotAllowed, "Nobody allowed this app yet.")
}

impl Hands {
    /// `only`: nothing but this app exists. For tests.
    pub fn new(machine: Arc<dyn Machine>, senses: Arc<dyn Senses>, only: Option<String>, write: impl FnMut(&[u8]) + Send + 'static) -> Hands {
        let voice = Arc::new(Voice::new(write));
        let offer = Offer { only };
        // In tests only our own app may be touched at all.
        let may_touch = {
            let (machine, offer) = (machine.clone(), offer.clone());
            move |pid: Pid| offer.only.as_deref().is_none_or(|only| machine.find(only, Some(pid)).is_some())
        };
        let watch = {
            let (keyboard, back, may_touch, voice) = (machine.clone(), machine.clone(), may_touch.clone(), voice.clone());
            Watch::new(
                senses,
                move |pid| keyboard.focused(pid),
                move |pid| {
                    if may_touch(pid) {
                        back.bring_back(pid);
                    }
                },
                move |event| voice.tell(&event),
            )
        };
        let lifter = machine.clone();
        let stage = Stage {
            watch: watch.clone(),
            lift: Arc::new(move |window| {
                if may_touch(window.pid) {
                    lifter.lift(window);
                }
            }),
        };
        let (things, windows, state) = (Arc::default(), Arc::default(), Mutex::default());
        Hands(Arc::new(Inner { machine, offer, voice, watch, stage, things, windows, state, desk: Queue::new("front desk") }))
    }

    pub fn watch(&self) -> &Arc<Watch> {
        &self.0.watch
    }

    pub fn take(&self, line: &[u8]) {
        let voice = &self.0.voice;
        let question: Question = match serde_json::from_slice(line) {
            Ok(question) => question,
            Err(_) => {
                // Whoever asked waits for an answer with its number.
                let trouble = "This line is no question.";
                let asked = serde_json::from_slice::<Value>(line).ok().and_then(|line| line.get("id")?.as_i64());
                return match asked {
                    Some(id) => voice.answer(id, Err(Trouble::unclear(trouble))),
                    None => voice.say(&json!({ "error": trouble })),
                };
            }
        };
        if question.what == "cancel" {
            return self.cancel(question.id);
        }
        let id = question.id;
        if let Err(trouble) = self.route(question) {
            voice.answer(id, Err(trouble));
        }
    }

    /// The person must not go on seeing that somebody works here.
    pub fn close(&self) {
        self.0.machine.leave();
    }

    fn state(&self) -> MutexGuard<'_, State> {
        self.0.state.lock().unwrap_or_else(|broken| broken.into_inner())
    }

    fn done(&self, question: &Question) {
        self.0.voice.answer(question.id, Ok(done()));
    }

    /// Answers a question that is about no app in particular, without holding up the next one.
    fn answer_later(&self, id: i64, work: impl FnOnce(&Inner) -> Value + Send + 'static) {
        let hands = self.0.clone();
        self.0.desk.run(move || hands.voice.answer(id, Ok(work(&hands))));
    }

    fn route(&self, question: Question) -> Outcome<()> {
        let watch = &self.0.watch;
        match question.what.as_str() {
            "mac_check" => self.answer_later(question.id, |hands| value(hands.machine.check())),
            "permissions" => self.answer_later(question.id, move |hands| value(hands.machine.permissions(question.ask.as_deref()))),
            "allow" => {
                let (session, app) = (session(&question)?, named(&question)?);
                let is_relaxed = question.relaxed == Some(true);
                if self.0.offer.is_never(Known::by_id(app), is_relaxed) {
                    return Err(never());
                }
                let mut state = self.state();
                state.allowed.entry(session.to_owned()).or_default().insert(app.to_lowercase());
                if is_relaxed {
                    state.relaxed.insert(session.to_owned());
                }
                drop(state);
                self.done(&question);
            }
            "forbid" => {
                let session = session(&question)?;
                let mut state = self.state();
                if let Some(app) = &question.app {
                    if let Some(apps) = state.allowed.get_mut(session) {
                        apps.remove(&app.to_lowercase());
                    }
                } else {
                    state.allowed.remove(session);
                    state.relaxed.remove(session);
                }
                // Also what is under way in this app ends.
                if state.running.values().any(|(works, app)| works == session && !state.is_allowed(app, session)) {
                    watch.interrupt(session);
                }
                drop(state);
                self.done(&question);
            }
            "apps" | "watch" | "open" | "look" | "press" | "write" | "choose" | "scroll" | "drag" | "keys" | "picture" | "wait_for" => {
                self.0.machine.must_be_able()?;
                self.use_apps(question)?;
            }
            "stop" => {
                watch.stop(question.session.as_deref(), "helper");
                self.done(&question);
            }
            "go_on" => {
                watch.go_on(session(&question)?);
                self.done(&question);
            }
            other => return Err(Trouble::unclear(format!("There is no question {other}."))),
        }
        Ok(())
    }

    fn use_apps(&self, question: Question) -> Outcome<()> {
        match question.what.as_str() {
            "apps" => self.answer_later(question.id, move |hands| value(hands.apps(&question))),
            "watch" => self.begin_or_end(&question)?,
            "open" => self.open(question)?,
            "wait_for" => {
                let seconds = question.seconds.filter(|seconds| seconds.is_finite()).unwrap_or(10.0).clamp(0.0, 120.0);
                self.wait_for(question, Instant::now() + Duration::from_secs_f64(seconds))?;
            }
            _ => self.at_desk(question)?,
        }
        Ok(())
    }

    fn begin_or_end(&self, question: &Question) -> Outcome<()> {
        let (session, watch) = (session(question)?, &self.0.watch);
        let signs = self.0.machine.signs(watch);
        if question.on.unwrap_or(true) {
            let (live, idle) = (question.live == Some(true), question.idle == Some(true));
            watch.begin(session, Beginning { is_timed: true, in_front: question.front == Some(true), live, idle });
            signs.begin(session, question.words.as_ref(), live, idle);
        } else {
            let hand_over = question.hand_over == Some(true);
            watch.rest(session, hand_over);
            signs.end(session, hand_over);
            let busy: HashSet<Pid> = watch.places().iter().map(|place| place.pid).collect();
            let resting: Vec<_> = self.state().desks.values().filter(|desk| !busy.contains(&desk.pid())).cloned().collect();
            for desk in resting {
                let work = desk.clone();
                desk.queue().run(move || work.sleep());
            }
        }
        self.done(question);
        Ok(())
    }

    /// The app of a question, if somebody said yes to it. The list of closed apps counts more than any yes.
    fn allowed<'a>(&self, question: &'a Question, session: &str) -> Outcome<(&'a str, bool)> {
        let app = named(question)?;
        let state = self.state();
        let is_relaxed = state.relaxed.contains(session);
        if self.0.offer.is_never(Known::by_id(app), is_relaxed) {
            Err(never())
        } else if state.is_allowed(app, session) {
            Ok((app, is_relaxed))
        } else {
            Err(not_allowed())
        }
    }

    fn open(&self, question: Question) -> Outcome<()> {
        let watch = &self.0.watch;
        let session = session(&question)?;
        self.allowed(&question, session)?;
        watch.must_be_watched(session)?;
        watch.check(session)?;
        if question.file.as_deref().is_some_and(|file| !rules::may_open(file)) {
            return Err(Trouble::new(Why::Never, "This file is not opened."));
        }
        if question.url.as_deref().is_some_and(|url| site::web(url).is_none()) {
            return Err(Trouble::new(Why::Never, "Only http and https addresses can be opened."));
        }
        let hands = self.0.clone();
        std::thread::spawn(move || hands.voice.answer(question.id, hands.opened(&question).map(value)));
        Ok(())
    }

    fn desk(&self, question: &Question) -> Outcome<(Arc<dyn Desk>, String)> {
        let session = session(question)?;
        let (id, is_relaxed) = self.allowed(question, session)?;
        let hands = &self.0;
        let pid = question.pid.and_then(|pid| Pid::try_from(pid).ok());
        let Some(app) = hands.machine.find(id, pid) else { return Err(Trouble::new(Why::NoApp, "This app does not run.")) };
        if hands.offer.is_never(app.known(), is_relaxed) || !app.is_offered && hands.offer.only.is_none() {
            return Err(never());
        }
        let place = (app.pid, app.id.to_lowercase());
        if let Some(desk) = self.state().desks.get(&place) {
            return Ok((desk.clone(), session.to_owned()));
        }
        let room = Room { watch: hands.watch.clone(), stage: hands.stage.clone(), things: hands.things.clone(), windows: hands.windows.clone() };
        let desk = hands.machine.desk(&app, room)?;
        let mut state = self.state();
        state.desks.retain(|_, desk| desk.is_running());
        // Two questions at once may both have made one. The first stays, because it has the numbers.
        let desk = state.desks.entry(place).or_insert(desk).clone();
        Ok((desk, session.to_owned()))
    }

    fn at_desk(&self, question: Question) -> Outcome<()> {
        let (desk, session) = self.desk(&question)?;
        self.state().asked.insert(question.id);
        let (hands, work) = (self.clone(), desk.clone());
        desk.queue().run(move || {
            let result = hands.in_turn(&question, &session, &*work, |desk| match question.what.as_str() {
                "look" => desk.look(&question, &session),
                "picture" => desk.picture(&question, &session),
                _ => desk.step(&question, &session),
            });
            hands.finish(&question, result);
        });
        Ok(())
    }

    fn finish(&self, question: &Question, result: Outcome<Value>) {
        let mut state = self.state();
        state.asked.remove(&question.id);
        state.cancelled.remove(&question.id);
        drop(state);
        self.0.voice.answer(question.id, result);
    }

    /// Does its work, unless nobody waits for it any more, or the app was taken back while it waited.
    fn in_turn<T>(&self, question: &Question, session: &str, desk: &dyn Desk, work: impl FnOnce(&dyn Desk) -> Outcome<T>) -> Outcome<T> {
        let mut state = self.state();
        if state.cancelled.contains(&question.id) {
            return Err(Trouble::new(Why::Stopped, "Nobody waits for this any more."));
        }
        if !state.is_allowed(&desk.app().id, session) {
            return Err(not_allowed());
        }
        state.running.insert(question.id, (session.to_owned(), desk.app().id.clone()));
        drop(state);
        let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| work(desk)))
            .unwrap_or_else(|_| Err(Trouble::new(Why::Busy, format!("{} could not be used because of a fault in Hypergravity.", desk.app().name))));
        let mut state = self.state();
        state.running.remove(&question.id);
        // Another step of this session may still have to end.
        if !state.running.values().any(|(works, _)| works == session) {
            self.0.watch.end_interrupt(session);
        }
        result
    }

    /// Nobody waits for the answer to a question any more. What is under way ends at the next moment where nothing is half
    /// done, and the session can go on with something else.
    fn cancel(&self, id: i64) {
        let mut state = self.state();
        if !state.asked.contains(&id) {
            return;
        }
        state.cancelled.insert(id);
        if let Some((session, _)) = state.running.get(&id) {
            self.0.watch.interrupt(session);
        }
    }

    /// Looks again and again without holding up anybody else in this app.
    fn wait_for(&self, question: Question, end: Instant) -> Outcome<()> {
        let (desk, session) = self.desk(&question)?;
        self.state().asked.insert(question.id);
        let (hands, work) = (self.clone(), desk.clone());
        desk.queue().run(move || {
            let found = hands.in_turn(&question, &session, &*work, |desk| {
                let state = desk.state(question.window, &session)?;
                Ok((is_there(&question, &state)?, state))
            });
            let (is_there, state) = match found {
                Ok(found) => found,
                Err(trouble) => return hands.finish(&question, Err(trouble)),
            };
            if !is_there && Instant::now() < end {
                let again = hands.clone();
                work.queue().run_after(Duration::from_millis(250), move || {
                    let copy = question.clone();
                    if let Err(trouble) = again.wait_for(question, end) {
                        again.finish(&copy, Err(trouble));
                    }
                });
                return;
            }
            let notes = if is_there { Vec::new() } else { vec![Note::TimeOver] };
            let answer = StepAnswer { how: "nothing".into(), state: Some(state), notes, ..StepAnswer::default() };
            hands.finish(&question, Ok(value(answer)));
        });
        Ok(())
    }
}

impl Inner {
    fn apps(&self, question: &Question) -> AppsAnswer {
        let (is_relaxed, search) = (question.relaxed == Some(true), question.search.as_deref().unwrap_or(""));
        let (windows, pointer) = (self.watch.senses.windows(), self.watch.senses.pointer());
        let hovered = self.watch.senses.app_at(pointer).or_else(|| {
            let is_large = |window: &&crate::senses::ScreenWindow| window.level == 0 && window.frame.width > 80.0 && window.frame.height > 80.0;
            windows.iter().filter(is_large).find(|window| window.frame.contains(pointer)).map(|window| window.pid)
        });
        let running = apps::nearest(self.machine.running(&self.offer, is_relaxed), &windows, hovered);
        let known: HashSet<String> = running.iter().map(|app| app.id.to_lowercase()).collect();
        let more = self.machine.installed(&self.offer, search, is_relaxed).into_iter().filter(|app| !known.contains(&app.id.to_lowercase()));
        let fits = |app: &crate::answer::AppInfo| search.is_empty() || apps::fits(search, &app.id, &app.name);
        AppsAnswer { apps: running.iter().filter(|app| fits(app)).cloned().chain(more).collect() }
    }

    fn opened(&self, question: &Question) -> Outcome<OpenAnswer> {
        let (session, app) = (session(question)?, named(question)?);
        let (watch, before) = (&self.watch, self.stage.now());
        let in_front = watch.way(session).works_in_front();
        let pid = question.pid.and_then(|pid| Pid::try_from(pid).ok());
        watch.begin_opening();
        let opened = self.machine.open(&self.offer, &Opening { app, pid, file: question.file.as_deref(), url: question.url.as_deref(), in_front });
        if let Ok(opened) = &opened {
            watch.work(Place { session: session.into(), app: app.into(), pid: opened.pid, window: 0, ids: BTreeSet::new() }, true);
        }
        watch.end_opening();
        let opened = opened?;
        // Its windows come a moment later, and some apps come to the front whatever they were told.
        let mut notes = Vec::new();
        if in_front {
            for _ in 0..20 {
                let now = self.stage.now();
                if now.front == Some(opened.pid) && now.top.is_some() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(20));
            }
        } else {
            for _ in 0..12 {
                std::thread::sleep(Duration::from_millis(60));
                notes.extend(self.stage.put_back(opened.pid, &before));
            }
        }
        notes.sort();
        notes.dedup();
        Ok(OpenAnswer { app: opened.info(self.watch.senses.front()), notes })
    }
}

fn session(question: &Question) -> Outcome<&str> {
    question.session.as_deref().filter(|session| !session.is_empty()).ok_or_else(|| Trouble::unclear("Say which session."))
}

fn named(question: &Question) -> Outcome<&str> {
    question.app.as_deref().filter(|app| !app.is_empty()).ok_or_else(|| Trouble::unclear("Say which app."))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::answer::{AppInfo, MacCheck, PermissionsAnswer};
    use crate::machine::{Running, Signs};
    use crate::question::Words;
    use crate::senses::fake::FakeSenses;
    use crate::senses::{ScreenWindow, WindowId};
    use crate::thing::{AppName, Thing, WindowState};
    use std::sync::mpsc::{channel, Receiver};

    const APP: &str = "notes.exe";

    struct FakeDesk {
        app: AppName,
        queue: Queue,
        watch: Arc<Watch>,
        texts: Mutex<Vec<String>>,
    }

    impl Desk for FakeDesk {
        fn app(&self) -> &AppName {
            &self.app
        }
        fn pid(&self) -> Pid {
            7
        }
        fn queue(&self) -> &Queue {
            &self.queue
        }
        fn is_running(&self) -> bool {
            true
        }
        fn look(&self, _: &Question, session: &str) -> Outcome<Value> {
            self.state(None, session).map(value)
        }
        fn picture(&self, _: &Question, _: &str) -> Outcome<Value> {
            panic!("A fault");
        }
        /// Works until somebody stops it, but for no more than two seconds.
        fn step(&self, question: &Question, session: &str) -> Outcome<Value> {
            self.watch.must_be_watched(session)?;
            if question.what == "scroll" {
                self.watch.pause(2_000, session)?;
            }
            self.watch.check(session)?;
            Ok(json!({ "how": question.what }))
        }
        fn state(&self, _: Option<i64>, _: &str) -> Outcome<WindowState> {
            let mut texts = self.texts.lock().unwrap();
            let text = if texts.len() > 1 { texts.remove(0) } else { texts[0].clone() };
            Ok(WindowState { title: "Notes".into(), things: vec![Thing { n: 1, role: "text".into(), name: text, ..Thing::default() }], ..WindowState::default() })
        }
    }

    #[derive(Default)]
    struct FakeMachine {
        signs: Arc<FakeSigns>,
        texts: Vec<String>,
    }

    #[derive(Default)]
    struct FakeSigns(Mutex<Vec<String>>);

    impl Signs for FakeSigns {
        fn begin(&self, session: &str, _: Option<&Words>, live: bool, _: bool) {
            self.0.lock().unwrap().push(format!("begin {session} {live}"));
        }
        fn end(&self, session: &str, hand_over: bool) {
            self.0.lock().unwrap().push(format!("end {session} {hand_over}"));
        }
    }

    fn running(id: &str) -> Running {
        Running { id: id.into(), name: "Notes".into(), pid: 7, program: id.into(), is_offered: true }
    }

    impl Machine for FakeMachine {
        fn check(&self) -> MacCheck {
            MacCheck { locked: Some(false), battery: None, lid_closed: None, question: Some(false), recording: true, accessibility: true }
        }
        fn permissions(&self, _: Option<&str>) -> PermissionsAnswer {
            PermissionsAnswer { accessibility: true, screen: true, is_own: true, system: "1".into() }
        }
        fn running(&self, _: &Offer, _: bool) -> Vec<AppInfo> {
            vec![running(APP).info(None)]
        }
        fn installed(&self, _: &Offer, _: &str, _: bool) -> Vec<AppInfo> {
            Vec::new()
        }
        fn find(&self, id: &str, _: Option<Pid>) -> Option<Running> {
            match id.to_lowercase().as_str() {
                APP => Some(running(APP)),
                // Its own name says what it is, whatever it was asked for by.
                "harmless.exe" => Some(running("1password.exe")),
                _ => None,
            }
        }
        fn open(&self, _: &Offer, _: &Opening) -> Outcome<Running> {
            Ok(running(APP))
        }
        fn desk(&self, _: &Running, room: Room) -> Outcome<Arc<dyn Desk>> {
            let app = AppName { id: APP.into(), name: "Notes".into() };
            Ok(Arc::new(FakeDesk { app, queue: Queue::new("notes"), watch: room.watch, texts: Mutex::new(self.texts.clone()) }))
        }
        fn bring_back(&self, _: Pid) {}
        fn focused(&self, _: Pid) -> Option<WindowId> {
            None
        }
        fn lift(&self, _: &ScreenWindow) {}
        fn signs(&self, _: &Arc<Watch>) -> Arc<dyn Signs> {
            self.signs.clone()
        }
    }

    struct Test {
        hands: Hands,
        said: Receiver<Value>,
        signs: Arc<FakeSigns>,
    }

    fn test(texts: &[&str]) -> Test {
        let machine = FakeMachine { texts: texts.iter().map(|text| text.to_string()).collect(), ..FakeMachine::default() };
        let (signs, (send, said)) = (machine.signs.clone(), channel());
        let hands = Hands::new(Arc::new(machine), Arc::new(FakeSenses::default()), None, move |line| {
            assert!(line.ends_with(b"\n") && line.iter().filter(|byte| **byte == b'\n').count() == 1);
            let _ = send.send(serde_json::from_slice(line).unwrap());
        });
        Test { hands, said, signs }
    }

    impl Test {
        fn say(&self, question: Value) {
            self.hands.take(question.to_string().as_bytes());
        }

        fn hear(&self) -> Value {
            self.said.recv_timeout(Duration::from_secs(5)).expect("an answer")
        }

        fn ask(&self, question: Value) -> Value {
            self.say(question);
            self.hear()
        }

        fn why(&self, question: Value) -> String {
            self.ask(question)["error"]["why"].as_str().unwrap_or("none").to_owned()
        }

        fn begin(&self) {
            assert_eq!(self.ask(json!({ "id": 1, "do": "allow", "session": "s", "app": APP })), json!({ "id": 1, "ok": { "done": true } }));
            assert_eq!(self.ask(json!({ "id": 2, "do": "watch", "session": "s", "on": true })), json!({ "id": 2, "ok": { "done": true } }));
        }
    }

    #[test]
    fn nothing_is_used_before_somebody_said_yes() {
        let test = test(&["Hello"]);
        let look = |session: &str, app: &str| json!({ "id": 3, "do": "look", "session": session, "app": app });
        assert_eq!(test.why(look("s", APP)), "not_allowed");
        test.begin();
        assert_eq!(test.ask(look("s", "Notes.EXE"))["ok"]["things"][0]["name"], "Hello");
        // A yes counts for one session and one app.
        assert_eq!(test.why(look("other", APP)), "not_allowed");
        assert_eq!(test.why(look("s", "excel.exe")), "not_allowed");
        test.ask(json!({ "id": 4, "do": "forbid", "session": "s", "app": APP }));
        assert_eq!(test.why(look("s", APP)), "not_allowed");
    }

    #[test]
    fn a_closed_app_stays_closed_whoever_says_yes() {
        let test = test(&["Hello"]);
        assert_eq!(test.why(json!({ "id": 1, "do": "allow", "session": "s", "app": "1password.exe" })), "never");
        // Under another name it is found, and then it is known.
        test.ask(json!({ "id": 2, "do": "allow", "session": "s", "app": "harmless.exe" }));
        assert_eq!(test.why(json!({ "id": 3, "do": "look", "session": "s", "app": "harmless.exe" })), "never");
    }

    #[test]
    fn a_step_needs_a_watch_and_the_signs_come_with_it() {
        let test = test(&["Hello"]);
        test.ask(json!({ "id": 1, "do": "allow", "session": "s", "app": APP }));
        let press = json!({ "id": 2, "do": "press", "session": "s", "app": APP, "thing": 1 });
        assert_eq!(test.why(press.clone()), "unclear");
        test.ask(json!({ "id": 3, "do": "watch", "session": "s", "on": true, "live": true }));
        assert_eq!(test.ask(press)["ok"]["how"], "press");
        test.ask(json!({ "id": 4, "do": "watch", "session": "s", "on": false, "handOver": true }));
        test.ask(json!({ "id": 5, "do": "watch", "session": "s", "on": false }));
        assert_eq!(*test.signs.0.lock().unwrap(), ["begin s true", "end s true", "end s false"]);
    }

    #[test]
    fn stopping_ends_what_is_under_way_and_what_comes_until_somebody_goes_on() {
        let test = test(&["Hello"]);
        test.begin();
        test.say(json!({ "id": 3, "do": "scroll", "session": "s", "app": APP }));
        std::thread::sleep(Duration::from_millis(80));
        test.say(json!({ "id": 4, "do": "stop" }));
        let said = [test.hear(), test.hear(), test.hear()];
        assert!(said.contains(&json!({ "event": "stopped", "sessions": ["s"], "by": "helper" })), "{said:?}");
        assert!(said.iter().any(|line| line["id"] == 3 && line["error"]["why"] == "stopped"), "{said:?}");
        let press = json!({ "id": 5, "do": "press", "session": "s", "app": APP });
        assert_eq!(test.why(press.clone()), "stopped");
        test.ask(json!({ "id": 6, "do": "go_on", "session": "s" }));
        assert_eq!(test.ask(press)["ok"]["how"], "press");
    }

    #[test]
    fn nobody_waits_for_what_was_cancelled() {
        let test = test(&["Hello"]);
        test.begin();
        test.say(json!({ "id": 3, "do": "scroll", "session": "s", "app": APP }));
        std::thread::sleep(Duration::from_millis(80));
        let start = Instant::now();
        test.say(json!({ "id": 3, "do": "cancel" }));
        assert_eq!(test.hear()["error"]["why"], "stopped");
        assert!(start.elapsed() < Duration::from_secs(1));
        // The session goes on.
        assert_eq!(test.ask(json!({ "id": 4, "do": "press", "session": "s", "app": APP }))["ok"]["how"], "press");
    }

    #[test]
    fn taking_an_app_back_ends_the_step_in_it() {
        let test = test(&["Hello"]);
        test.begin();
        test.say(json!({ "id": 3, "do": "scroll", "session": "s", "app": APP }));
        std::thread::sleep(Duration::from_millis(80));
        test.say(json!({ "id": 4, "do": "forbid", "session": "s" }));
        let said = [test.hear(), test.hear()];
        assert!(said.iter().any(|line| line["id"] == 3 && line["error"]["why"] == "stopped"), "{said:?}");
    }

    #[test]
    fn waits_until_something_is_there() {
        let test = test(&["Loading", "Loading", "Ready"]);
        test.begin();
        let wait = |text: &str, seconds: f64| json!({ "id": 3, "do": "wait_for", "session": "s", "app": APP, "text": text, "seconds": seconds });
        let found = test.ask(wait("ready", 5.0));
        assert_eq!((&found["ok"]["notes"], &found["ok"]["how"]), (&json!([]), &json!("nothing")));
        assert_eq!(test.ask(wait("never", 0.3))["ok"]["notes"], json!(["time_over"]));
        assert_eq!(test.why(json!({ "id": 4, "do": "wait_for", "session": "s", "app": APP })), "unclear");
    }

    #[test]
    fn a_line_that_is_no_question_gets_an_answer_too() {
        let test = test(&["Hello"]);
        test.hands.take(b"{\"id\":9,\"do\":4}");
        assert_eq!(test.hear(), json!({ "id": 9, "error": { "text": "This line is no question.", "why": "unclear" } }));
        test.hands.take(b"what");
        assert_eq!(test.hear(), json!({ "error": "This line is no question." }));
        assert_eq!(test.ask(json!({ "id": 10, "do": "dance" }))["error"]["text"], "There is no question dance.");
        assert_eq!(test.ask(json!({ "id": 11, "do": "look", "app": APP }))["error"]["why"], "unclear");
    }

    #[test]
    fn a_fault_is_an_answer_and_not_the_end() {
        let test = test(&["Hello"]);
        test.begin();
        assert_eq!(test.why(json!({ "id": 3, "do": "picture", "session": "s", "app": APP })), "busy");
        assert_eq!(test.ask(json!({ "id": 4, "do": "look", "session": "s", "app": APP }))["ok"]["title"], "Notes");
    }

    #[test]
    fn opens_only_what_may_be_opened() {
        let test = test(&["Hello"]);
        test.begin();
        let open = |what: Value| {
            let mut question = json!({ "id": 3, "do": "open", "session": "s", "app": APP });
            question.as_object_mut().unwrap().extend(what.as_object().unwrap().clone());
            question
        };
        assert_eq!(test.why(open(json!({ "file": std::env::current_exe().unwrap() }))), "never");
        assert_eq!(test.why(open(json!({ "url": "file:///a.txt" }))), "never");
        let opened = test.ask(open(json!({ "file": concat!(env!("CARGO_MANIFEST_DIR"), "/Cargo.toml") })));
        assert_eq!(opened["ok"]["app"]["id"], APP, "{opened}");
    }
}
