//! The screen of the person for their own phone. This is a separate set of commands on a private pipe: no session of an
//! agent can reach it. The mark, the stop keys and the lock are looked after here, also when the phone stops reading.

use crate::answer::{base64, done, Voice};
use crate::owner_input::OwnerInput;
use crate::queue::Queue;
use serde::Deserialize;
use serde_json::json;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

const HOUR: Duration = Duration::from_secs(3_600);
/// A finger that rests repeats its place each second. When nothing comes for so long, nobody holds it any more.
const HELD: Duration = Duration::from_secs(4);

/// Why the viewing ends, or one input is refused.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Failure {
    Locked,
    Permission,
    Secure,
    Invalid,
    Unavailable,
    Stopped,
    Hour,
}

impl Failure {
    pub fn word(self) -> &'static str {
        match self {
            Failure::Locked => "locked",
            Failure::Permission => "permission",
            Failure::Secure => "secure",
            Failure::Invalid => "invalid",
            Failure::Unavailable => "unavailable",
            Failure::Stopped => "stopped",
            Failure::Hour => "hour",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Quality {
    /// The longer edge, in points.
    pub edge: u32,
    pub per_second: u32,
    /// In bits per second.
    pub rate: u32,
}

impl Quality {
    pub const LEVELS: [Quality; 3] = [
        Quality { edge: 1_920, per_second: 30, rate: 4_000_000 },
        Quality { edge: 1_280, per_second: 18, rate: 1_500_000 },
        Quality { edge: 800, per_second: 9, rate: 480_000 },
    ];

    /// Never larger than it is, and always even, as the pictures of a film have to be.
    pub fn size(self, width: u32, height: u32) -> (u32, u32) {
        let scale = (f64::from(self.edge) / f64::from(width.max(height).max(1))).min(1.0);
        let side = |length: u32| ((f64::from(length) * scale) as u32 & !1).max(2);
        (side(width), side(height))
    }
}

/// Only the newest changed picture waits for the phone.
#[derive(Debug)]
pub struct Latest<Value> {
    pending: Option<Value>,
    failure: Option<Failure>,
}

impl<Value> Default for Latest<Value> {
    fn default() -> Self {
        Latest { pending: None, failure: None }
    }
}

impl<Value> Latest<Value> {
    pub fn put(&mut self, value: Value) {
        if self.failure.is_none() {
            self.pending = Some(value);
        }
    }

    pub fn fail(&mut self, reason: Failure) {
        self.pending = None;
        self.failure = Some(reason);
    }

    pub fn failure(&self) -> Option<Failure> {
        self.failure
    }

    pub fn take(&mut self) -> Result<Option<Value>, Failure> {
        self.failure.map_or_else(|| Ok(self.pending.take()), Err)
    }
}

/// Three presses of Escape in one and a half seconds stop the viewing.
#[derive(Debug, Default)]
pub struct EscapePresses {
    times: Vec<f64>,
}

impl EscapePresses {
    /// `now` in seconds. Called once for each press, however long it is held.
    pub fn stops(&mut self, now: f64) -> bool {
        self.times.retain(|time| now - time < 1.5);
        self.times.push(now);
        self.times.len() >= 3
    }
}

/// The mark on the screen, the stop keys and the lock.
pub trait Guard: Send {
    fn show(&mut self, is_controlling: bool) -> Result<(), Failure>;
    fn check(&mut self) -> Result<(), Failure>;
    fn hide(&mut self);
}

/// Where the pictures come from.
pub trait Source: Send + Sync {
    fn failure(&self) -> Option<Failure>;
    fn start(&self) -> Result<(), Failure>;
    /// Waits up to two seconds for a change. None when there was none.
    fn next(&self, level: usize) -> Result<Option<Vec<u8>>, Failure>;
    fn stop(&self);
}

/// Where the input goes.
pub trait Sink: Send {
    fn perform(&mut self, input: &OwnerInput) -> Result<(), Failure>;
    /// Lets go of a button that a drag holds.
    fn release(&mut self);
}

pub type MakeSource = Box<dyn Fn() -> Arc<dyn Source> + Send>;

#[derive(Debug, Deserialize)]
pub struct Request {
    id: i64,
    #[serde(rename = "do")]
    what: String,
    codec: Option<String>,
    mode: Option<String>,
    level: Option<usize>,
    input: Option<OwnerInput>,
}

struct State {
    guard: Box<dyn Guard>,
    sink: Box<dyn Sink>,
    make: MakeSource,
    source: Option<Arc<dyn Source>>,
    is_controlling: bool,
    is_ready: bool,
    is_pulling: bool,
    has_picture: bool,
    has_ended: bool,
    drag_until: Option<Instant>,
}

#[derive(Clone)]
pub struct ScreenOwner(Arc<Inner>);

struct Inner {
    voice: Voice,
    state: Mutex<State>,
    began: Instant,
    /// Whoever waits here for a picture holds up nothing else.
    pictures: Queue,
}

impl ScreenOwner {
    pub fn new(guard: Box<dyn Guard>, sink: Box<dyn Sink>, make: MakeSource, write: impl FnMut(&[u8]) + Send + 'static) -> ScreenOwner {
        let state = State {
            guard,
            sink,
            make,
            source: None,
            is_controlling: false,
            is_ready: false,
            is_pulling: false,
            has_picture: false,
            has_ended: false,
            drag_until: None,
        };
        ScreenOwner(Arc::new(Inner { voice: Voice::new(write), state: Mutex::new(state), began: Instant::now(), pictures: Queue::new("pictures") }))
    }

    pub fn take(&self, line: &[u8]) {
        let Ok(request) = serde_json::from_slice::<Request>(line) else { return self.finish(Failure::Invalid) };
        if request.what == "next" {
            let owner = self.clone();
            self.0.pictures.run(move || owner.handle(&request));
        } else {
            self.handle(&request);
        }
    }

    pub fn handle(&self, request: &Request) {
        if self.state().has_ended {
            return;
        }
        let result = match request.what.as_str() {
            "start" => self.start(request),
            "next" => self.next(request),
            "input" => self.input(request),
            "cancel" => {
                self.state().release_drag();
                Ok(())
            }
            _ => Err(Failure::Invalid),
        };
        if let Err(reason) = result {
            self.finish(reason);
        }
    }

    pub fn close(&self) {
        self.finish(Failure::Stopped);
    }

    pub fn poll(&self, now: Instant) {
        let checked = self.check(&mut self.state(), now);
        if let Err(reason) = checked {
            self.finish(reason);
        }
    }

    fn state(&self) -> MutexGuard<'_, State> {
        self.0.state.lock().unwrap_or_else(|broken| broken.into_inner())
    }

    fn start(&self, request: &Request) -> Result<(), Failure> {
        let mut state = self.state();
        let mode = request.mode.as_deref().unwrap_or("");
        let is_known = ["see", "control"].contains(&mode) && matches!(request.codec.as_deref(), Some("hevc" | "h264"));
        if state.source.is_some() || !is_known {
            return Err(Failure::Invalid);
        }
        let source = (state.make)();
        state.source = Some(source.clone());
        state.is_controlling = mode == "control";
        let is_controlling = state.is_controlling;
        state.guard.show(is_controlling)?;
        self.watch();
        source.start()?;
        self.check(&mut state, Instant::now())?;
        state.is_ready = true;
        self.0.voice.answer(request.id, Ok(done()));
        Ok(())
    }

    /// Looks fifty times a second whether it may still go on.
    fn watch(&self) {
        let owner = self.clone();
        std::thread::spawn(move || {
            while !owner.state().has_ended {
                std::thread::sleep(Duration::from_millis(20));
                owner.poll(Instant::now());
            }
        });
    }

    fn next(&self, request: &Request) -> Result<(), Failure> {
        let (source, level) = {
            let mut state = self.state();
            let (true, false, Some(source), Some(level)) = (state.is_ready, state.is_pulling, state.source.clone(), request.level) else {
                return Err(Failure::Invalid);
            };
            self.check(&mut state, Instant::now())?;
            state.is_pulling = true;
            (source, level)
        };
        let picture = source.next(level);
        let mut state = self.state();
        state.is_pulling = false;
        let picture = picture?;
        self.check(&mut state, Instant::now())?;
        state.has_picture |= picture.is_some();
        let answer = picture.map_or_else(|| json!({ "idle": true }), |picture| json!({ "frame": base64(&picture) }));
        self.0.voice.answer(request.id, Ok(answer));
        Ok(())
    }

    fn input(&self, request: &Request) -> Result<(), Failure> {
        let mut state = self.state();
        let Some(input) = request.input.as_ref().filter(|_| state.is_ready && state.is_controlling && state.has_picture) else {
            return Err(Failure::Invalid);
        };
        self.check(&mut state, Instant::now())?;
        let goes_on = ["dragMove", "dragEnd"].contains(&input.kind.as_str());
        if !goes_on {
            state.release_drag();
        }
        // Moves still in flight after a refusal cannot start another drag.
        if !goes_on || state.drag_until.is_some() {
            match state.sink.perform(input) {
                Ok(()) if ["dragStart", "dragMove"].contains(&input.kind.as_str()) => state.drag_until = Some(Instant::now() + HELD),
                Ok(()) if input.kind == "dragEnd" => state.release_drag(),
                Ok(()) => {}
                Err(Failure::Secure) => {
                    state.release_drag();
                    self.0.voice.answer(request.id, Ok(json!({ "refused": "secure" })));
                    return Ok(());
                }
                Err(reason) => return Err(reason),
            }
        }
        self.0.voice.answer(request.id, Ok(done()));
        Ok(())
    }

    fn check(&self, state: &mut State, now: Instant) -> Result<(), Failure> {
        if state.drag_until.is_some_and(|until| now >= until) {
            state.release_drag();
        }
        if state.has_ended {
            return Err(Failure::Stopped);
        }
        if now.saturating_duration_since(self.0.began) >= HOUR {
            return Err(Failure::Hour);
        }
        if let Some(reason) = state.source.as_ref().and_then(|source| source.failure()) {
            return Err(reason);
        }
        state.guard.check()
    }

    fn finish(&self, reason: Failure) {
        let mut state = self.state();
        if state.has_ended {
            return;
        }
        state.has_ended = true;
        state.release_drag();
        if let Some(source) = state.source.take() {
            source.stop();
        }
        state.guard.hide();
        self.0.voice.say(&json!({ "event": "ended", "reason": reason.word() }));
    }
}

impl State {
    fn release_drag(&mut self) {
        if self.drag_until.take().is_some() {
            self.sink.release();
        }
    }
}

/// The display itself, which may be asleep although the PC works.
pub trait Display {
    fn wake(&mut self) -> Result<(), Failure>;
    fn stay_on(&mut self) -> Result<(), Failure>;
    fn is_asleep(&self) -> bool;
    /// Lets go of both.
    fn let_go(&mut self);
}

/// Wakes only the display of a PC that may be seen, and waits for it at most `patience`.
pub fn wake(display: &mut impl Display, mut check: impl FnMut() -> Result<(), Failure>, patience: Duration) -> Result<(), Failure> {
    check()?;
    let mut work = || {
        display.wake()?;
        display.stay_on()?;
        let until = Instant::now() + patience;
        while display.is_asleep() {
            if Instant::now() >= until {
                return Err(Failure::Unavailable);
            }
            std::thread::sleep(Duration::from_millis(40));
            check()?;
        }
        check()
    };
    let result = work();
    if result.is_err() {
        display.let_go();
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::geometry::{Point, Rect};
    use crate::key::Flags;
    use crate::owner_input::Action;

    #[derive(Default)]
    struct Fake {
        inputs: Vec<Action>,
        refusal: Option<Failure>,
        releases: usize,
        failure: Option<Failure>,
        is_shown: bool,
        has_begun: bool,
        is_stopped: bool,
        pictures: Latest<Vec<u8>>,
        /// Happens while somebody waits for a picture.
        during_read: Option<Failure>,
    }

    #[derive(Clone, Default)]
    struct Screen(Arc<Mutex<Fake>>);

    impl Screen {
        fn get(&self) -> MutexGuard<'_, Fake> {
            self.0.lock().unwrap()
        }
    }

    impl Guard for Screen {
        fn show(&mut self, _: bool) -> Result<(), Failure> {
            self.check()?;
            self.get().is_shown = true;
            Ok(())
        }
        fn check(&mut self) -> Result<(), Failure> {
            self.get().failure.map_or(Ok(()), Err)
        }
        fn hide(&mut self) {
            self.get().is_shown = false;
        }
    }

    impl Source for Screen {
        fn failure(&self) -> Option<Failure> {
            self.get().pictures.failure()
        }
        fn start(&self) -> Result<(), Failure> {
            let mut fake = self.get();
            assert!(fake.is_shown, "The mark comes first.");
            fake.has_begun = true;
            Ok(())
        }
        fn next(&self, _: usize) -> Result<Option<Vec<u8>>, Failure> {
            let mut fake = self.get();
            if fake.during_read.is_some() {
                fake.failure = fake.during_read;
            }
            fake.pictures.take()
        }
        fn stop(&self) {
            self.get().is_stopped = true;
        }
    }

    impl Sink for Screen {
        fn perform(&mut self, input: &OwnerInput) -> Result<(), Failure> {
            let mut fake = self.get();
            if let Some(refusal) = fake.refusal {
                return Err(refusal);
            }
            let action = input.action(Rect::new(0.0, 0.0, 801.0, 601.0), &|_| None)?;
            fake.inputs.push(action);
            Ok(())
        }
        fn release(&mut self) {
            self.get().releases += 1;
        }
    }

    struct Stand {
        screen: Screen,
        owner: ScreenOwner,
        heard: Arc<Mutex<Vec<String>>>,
    }

    impl Stand {
        fn new() -> Stand {
            let screen = Screen::default();
            let heard = Arc::new(Mutex::new(Vec::new()));
            let (ear, source) = (heard.clone(), screen.clone());
            let owner = ScreenOwner::new(
                Box::new(screen.clone()),
                Box::new(screen.clone()),
                Box::new(move || Arc::new(source.clone())),
                move |line| ear.lock().unwrap().push(String::from_utf8_lossy(line).trim().to_owned()),
            );
            Stand { screen, owner, heard }
        }

        /// Already shows a picture.
        fn begun(mode: &str) -> Stand {
            let stand = Stand::new();
            stand.start(mode);
            stand.screen.get().pictures.put(vec![1]);
            stand.next();
            stand
        }

        fn ask(&self, request: serde_json::Value) {
            self.owner.handle(&serde_json::from_value(request).unwrap());
        }

        fn start(&self, mode: &str) {
            self.ask(json!({ "id": 1, "do": "start", "codec": "h264", "mode": mode }));
        }

        fn next(&self) {
            self.ask(json!({ "id": 2, "do": "next", "level": 0 }));
        }

        fn point(&self, kind: &str, x: f64, y: f64) {
            self.ask(json!({ "id": 3, "do": "input", "input": { "kind": kind, "at": [x, y] } }));
        }

        fn last(&self) -> String {
            self.heard.lock().unwrap().last().cloned().unwrap_or_default()
        }
    }

    #[test]
    fn shows_only_changes_and_stops_before_giving_away_a_locked_picture() {
        let stand = Stand::new();
        stand.ask(json!({ "id": 1, "do": "start", "codec": "hevc", "mode": "see" }));
        assert!(stand.screen.get().is_shown && stand.screen.get().has_begun);
        stand.next();
        stand.screen.get().pictures.put(vec![1]);
        stand.screen.get().pictures.put(vec![2]);
        stand.next();
        stand.screen.get().pictures.put(vec![3]);
        stand.screen.get().during_read = Some(Failure::Locked);
        stand.next();
        assert!(stand.screen.get().is_stopped && !stand.screen.get().is_shown);
        let expected = [
            r#"{"id":1,"ok":{"done":true}}"#,
            r#"{"id":2,"ok":{"idle":true}}"#,
            r#"{"id":2,"ok":{"frame":"Ag=="}}"#,
            r#"{"event":"ended","reason":"locked"}"#,
        ];
        assert_eq!(*stand.heard.lock().unwrap(), expected);
    }

    #[test]
    fn cannot_begin_locked_and_stops_without_permission_also_when_idle() {
        let denied = Stand::new();
        denied.screen.get().failure = Some(Failure::Locked);
        denied.start("see");
        assert!(!denied.screen.get().has_begun && !denied.screen.get().is_shown);
        let live = Stand::new();
        live.start("see");
        live.screen.get().failure = Some(Failure::Permission);
        live.owner.poll(Instant::now());
        assert!(live.screen.get().is_stopped && !live.screen.get().is_shown);
        assert_eq!(live.last(), r#"{"event":"ended","reason":"permission"}"#);
    }

    #[test]
    fn a_failed_capture_ends_control_while_the_phone_still_draws() {
        let stand = Stand::begun("control");
        stand.screen.get().pictures.fail(Failure::Permission);
        stand.owner.poll(Instant::now());
        assert!(stand.screen.get().is_stopped && !stand.screen.get().is_shown);
        stand.ask(json!({ "id": 3, "do": "input", "input": { "kind": "key", "key": "return" } }));
        assert!(stand.screen.get().inputs.is_empty());
    }

    #[test]
    fn escape_needs_three_presses_close_together() {
        let mut keys = EscapePresses::default();
        assert_eq!([0.0, 0.2, 0.6].map(|now| keys.stops(now)), [false, false, true]);
        let mut keys = EscapePresses::default();
        assert_eq!([0.0, 1.0, 1.6, 3.2, 3.4, 3.6].map(|now| keys.stops(now)), [false, false, false, false, false, true]);
    }

    #[test]
    fn a_secure_field_refuses_one_input_and_leaves_the_viewing_open() {
        let stand = Stand::begun("control");
        stand.screen.get().refusal = Some(Failure::Secure);
        stand.point("tap", 0.0, 0.0);
        assert!(stand.screen.get().inputs.is_empty() && stand.screen.get().is_shown);
        assert_eq!(stand.last(), r#"{"id":3,"ok":{"refused":"secure"}}"#);
        stand.ask(json!({ "id": 3, "do": "cancel" }));
        stand.screen.get().refusal = None;
        stand.point("tap", 0.0, 0.0);
        assert!(stand.screen.get().inputs.len() == 1 && !stand.screen.get().is_stopped);
        stand.owner.close();
    }

    #[test]
    fn a_drag_follows_the_finger_and_always_lets_go() {
        for end in ["finger", "secure", "cancel", "stop", "locked", "pipe", "idle", "other"] {
            let stand = Stand::begun("control");
            let screen = &stand.screen;
            stand.point("dragMove", 1.0, 1.0);
            stand.point("dragStart", 0.0, 0.0);
            stand.point("dragMove", 0.25, 1.0);
            assert_eq!(screen.get().inputs, [Action::DragStart(Point::default()), Action::DragMove(Point::new(200.0, 600.0))]);
            assert_eq!(screen.get().releases, 0);
            match end {
                "finger" => {
                    stand.point("dragEnd", 1.0, 0.0);
                    assert_eq!(screen.get().inputs.last(), Some(&Action::DragEnd(Point::new(800.0, 0.0))));
                }
                "secure" => {
                    screen.get().refusal = Some(Failure::Secure);
                    stand.point("dragMove", 1.0, 1.0);
                    screen.get().refusal = None;
                    assert!(screen.get().is_shown);
                }
                "cancel" => stand.ask(json!({ "id": 3, "do": "cancel" })),
                "stop" | "locked" => {
                    screen.get().failure = Some(if end == "stop" { Failure::Stopped } else { Failure::Locked });
                    stand.owner.poll(Instant::now());
                }
                "pipe" => stand.owner.close(),
                "idle" => {
                    stand.owner.poll(Instant::now() + Duration::from_secs(5));
                    assert!(screen.get().is_shown);
                }
                _ => stand.point("double", 0.0, 0.0),
            }
            assert_eq!(screen.get().releases, 1, "{end}");
            let count = screen.get().inputs.len();
            stand.point("dragEnd", 0.5, 0.5);
            stand.owner.close();
            assert!(screen.get().inputs.len() == count && screen.get().releases == 1, "{end}");
        }
    }

    #[test]
    fn input_needs_control_a_visible_picture_and_an_open_desktop() {
        for mode in ["see", "control"] {
            let stand = Stand::begun(mode);
            stand.point("right", 0.25, 1.0);
            stand.screen.get().failure = Some(Failure::Locked);
            stand.point("right", 0.25, 1.0);
            assert!(stand.screen.get().is_stopped);
            let click = Action::Tap { at: Point::new(200.0, 600.0), is_right: true, count: 1, flags: Flags::default() };
            assert_eq!(stand.screen.get().inputs, if mode == "see" { vec![] } else { vec![click] });
        }
        // Nobody clicks into something that they have not seen.
        let blind = Stand::new();
        blind.start("control");
        blind.point("tap", 0.0, 0.0);
        assert!(blind.screen.get().inputs.is_empty() && blind.screen.get().is_stopped);
    }

    #[test]
    fn ends_after_an_hour_and_at_what_it_does_not_understand() {
        let stand = Stand::begun("see");
        stand.owner.poll(Instant::now() + HOUR);
        assert_eq!(stand.last(), r#"{"event":"ended","reason":"hour"}"#);
        for wrong in ["{", r#"{"id":4,"do":"apps"}"#, r#"{"id":4,"do":"start","codec":"h264","mode":"see"}"#] {
            let stand = Stand::begun("see");
            stand.owner.take(wrong.as_bytes());
            assert_eq!(stand.last(), r#"{"event":"ended","reason":"invalid"}"#, "{wrong}");
        }
    }

    #[test]
    fn a_lower_rate_comes_with_a_smaller_picture() {
        let sizes = Quality::LEVELS.map(|level| level.size(5_120, 2_880));
        assert_eq!(sizes, [(1_920, 1_080), (1_280, 720), (800, 450)]);
        assert_eq!(Quality::LEVELS.map(|level| level.per_second), [30, 18, 9]);
        assert!(Quality::LEVELS.windows(2).all(|pair| pair[0].rate > pair[1].rate));
        assert_eq!(Quality::LEVELS[0].size(1_367, 769), (1_366, 768));
        assert_eq!(Quality::LEVELS[2].size(1_440, 2_560), (450, 800));
    }

    struct FakeDisplay {
        end: &'static str,
        took: Vec<&'static str>,
        let_go: usize,
    }

    impl Display for FakeDisplay {
        fn wake(&mut self) -> Result<(), Failure> {
            self.took.push("wake");
            Ok(())
        }
        fn stay_on(&mut self) -> Result<(), Failure> {
            if self.end == "denied" {
                return Err(Failure::Unavailable);
            }
            self.took.push("stay on");
            Ok(())
        }
        fn is_asleep(&self) -> bool {
            self.end == "asleep"
        }
        fn let_go(&mut self) {
            self.let_go += 1;
        }
    }

    #[test]
    fn wakes_only_the_display_of_a_pc_that_may_be_seen_and_lets_go_of_it() {
        let cases: [(&str, Result<(), Failure>, &[&str]); 5] = [
            ("locked", Err(Failure::Locked), &[]),
            ("denied", Err(Failure::Unavailable), &["wake"]),
            ("asleep", Err(Failure::Unavailable), &["wake", "stay on"]),
            ("locks", Err(Failure::Locked), &["wake", "stay on"]),
            ("awake", Ok(()), &["wake", "stay on"]),
        ];
        for (end, expected, took) in cases {
            let mut display = FakeDisplay { end, took: Vec::new(), let_go: 0 };
            let mut checks = 0;
            let check = || {
                checks += 1;
                if end == "locked" || end == "locks" && checks > 1 { Err(Failure::Locked) } else { Ok(()) }
            };
            assert_eq!(wake(&mut display, check, Duration::from_millis(60)), expected, "{end}");
            assert_eq!(display.took, took, "{end}");
            assert_eq!(display.let_go, usize::from(expected.is_err() && end != "locked"), "{end}");
        }
    }
}
