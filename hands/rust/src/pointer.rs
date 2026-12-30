//! The pointer of a live session. It goes to a place before something is done there, so that the person sees where the
//! work goes on, and it never is the pointer of the person.

use crate::geometry::{Point, Rect};
use crate::picture::Picture;
use crate::senses::Senses;
use crate::trouble::{Outcome, Trouble, Why};
use crate::watch::Watch;
use std::collections::HashSet;
use std::sync::{Arc, Mutex, MutexGuard};

/// One display, and the part of it that the taskbar leaves free.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Display {
    pub frame: Rect,
    pub free: Rect,
    /// How many points of the screen are one point for the eye.
    pub unit: f64,
}

impl Display {
    /// Where the pointer waits: beside a window, and never over the taskbar.
    pub fn beside(&self, window: Option<Rect>) -> Point {
        let (free, unit) = (self.free, self.unit);
        let part = window.map_or(free, |window| window.intersection(free));
        let near = if part.is_null() || part.area() <= 0.0 { free } else { part };
        let right = near.right() + 12.0 * unit;
        let x = if right + 35.0 * unit < free.right() {
            right
        } else if near.x - 35.0 * unit > free.x {
            near.x - 35.0 * unit
        } else {
            free.right() - 42.0 * unit
        };
        Point::new(x, (near.y + 55.0 * unit).max(free.y + 18.0 * unit).min(free.bottom() - 42.0 * unit))
    }
}

/// What shows the pointer on the screen.
pub trait Canvas: Send + Sync {
    fn displays(&self) -> Vec<Display>;
    /// The person wants less motion.
    fn is_reduced(&self) -> bool;
    fn show(&self, is_shown: bool);
    /// Goes there in so many milliseconds, or at once.
    fn go(&self, to: Point, milliseconds: u64);
    fn mode(&self, mode: Mode);
    fn press(&self, at: Point);
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    Rest,
    Work,
    Write,
}

pub fn milliseconds(distance: f64, is_batch: bool, is_reduced: bool) -> u64 {
    match (is_reduced || distance < 1.0, is_batch) {
        (true, _) => 0,
        (_, true) => 22,
        _ => 120 + (distance / 6.0).min(160.0) as u64,
    }
}

struct State {
    sessions: HashSet<String>,
    /// The session whose step uses it right now.
    owner: Option<String>,
    position: Option<Point>,
    is_resting: bool,
}

pub struct Pointer {
    senses: Arc<dyn Senses>,
    canvas: Arc<dyn Canvas>,
    state: Mutex<State>,
}

fn lost() -> Trouble {
    Trouble::new(Why::Changed, "The pointer lost its place.")
}

impl Pointer {
    pub fn new(senses: Arc<dyn Senses>, canvas: Arc<dyn Canvas>) -> Pointer {
        let state = State { sessions: HashSet::new(), owner: None, position: None, is_resting: true };
        Pointer { senses, canvas, state: Mutex::new(state) }
    }

    fn state(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|broken| broken.into_inner())
    }

    fn contains(&self, point: Point) -> bool {
        self.canvas.displays().iter().any(|display| display.frame.contains(point))
    }

    fn go(&self, state: &mut State, to: Point, milliseconds: u64) {
        state.position = Some(to);
        self.canvas.go(to, milliseconds);
    }

    pub fn show(&self, session: &str, is_idle: bool) {
        let mut state = self.state();
        let is_first = state.sessions.is_empty();
        state.sessions.insert(session.to_owned());
        if is_first {
            self.park(&mut state);
            self.canvas.show(true);
        }
        if is_idle && state.owner.as_deref().is_none_or(|owner| owner == session) {
            self.let_go(&mut state, session);
            state.is_resting = true;
            self.park(&mut state);
        }
    }

    pub fn hide(&self, session: &str) {
        let mut state = self.state();
        if !state.sessions.remove(session) {
            return;
        }
        self.let_go(&mut state, session);
        if state.sessions.is_empty() {
            self.canvas.show(false);
            (state.position, state.owner, state.is_resting) = (None, None, true);
        }
    }

    /// Another app is in front, or a display came or went.
    pub fn look_around(&self) {
        let mut state = self.state();
        if state.sessions.is_empty() {
            return;
        }
        match state.position.filter(|position| !state.is_resting && self.contains(*position)) {
            Some(position) => self.go(&mut state, position, 0),
            None => self.park(&mut state),
        }
    }

    /// Beside the window of the person.
    fn park(&self, state: &mut State) {
        let front = self.senses.front();
        let is_theirs = |window: &&crate::senses::ScreenWindow| Some(window.pid) == front && window.level == 0 && window.frame.width > 80.0;
        let window = self.senses.windows().iter().find(is_theirs).map(|window| window.frame);
        let shared = |display: &Display| {
            let part = window.map_or(Rect::NULL, |window| window.intersection(display.free));
            if part.is_null() { 0.0 } else { part.area() }
        };
        // The first one where nothing is better.
        let displays = self.canvas.displays();
        let Some(best) = displays.iter().rev().max_by(|one, other| shared(one).total_cmp(&shared(other))) else { return };
        let place = best.beside(window);
        self.go(state, place, 0);
    }

    /// Goes to a place and waits until it is there. Stop and a locked screen can cut this short.
    pub fn travel(&self, to: Point, is_batch: bool, session: &str, watch: &Watch) -> Outcome<()> {
        watch.check_live(session)?;
        let duration = {
            let mut state = self.state();
            if !state.sessions.contains(session) || !self.contains(to) {
                return Err(Trouble::new(Why::Gone, "The point is off the screen."));
            }
            if state.owner.as_deref().is_some_and(|owner| owner != session) {
                return Err(Trouble::new(Why::Changed, "Another step is using the pointer."));
            }
            (state.owner, state.is_resting) = (Some(session.to_owned()), false);
            let way = state.position.map_or(0.0, |from| from.distance(to));
            let duration = milliseconds(way, is_batch, self.canvas.is_reduced());
            self.canvas.mode(Mode::Work);
            self.go(&mut state, to, duration);
            duration
        };
        watch.pause(duration, session)?;
        {
            let mut state = self.state();
            self.require(&state, to, session)?;
            self.go(&mut state, to, 0);
        }
        watch.check_live(session)
    }

    fn require(&self, state: &State, point: Point, session: &str) -> Outcome<()> {
        let is_there = state.sessions.contains(session) && state.owner.as_deref() == Some(session) && state.position == Some(point);
        if is_there && self.contains(point) { Ok(()) } else { Err(lost()) }
    }

    pub fn act(&self, what: &str, at: Point, session: &str) -> Outcome<()> {
        self.require(&self.state(), at, session)?;
        match what {
            "press" | "choose" | "drag" => self.canvas.press(at),
            "write" => self.canvas.mode(Mode::Write),
            _ => {}
        }
        Ok(())
    }

    pub fn drag(&self, to: Point, session: &str) -> Outcome<()> {
        let mut state = self.state();
        if state.owner.as_deref() != Some(session) || !self.contains(to) {
            return Err(Trouble::new(Why::Stopped, "The pointer lost its place."));
        }
        self.go(&mut state, to, 0);
        Ok(())
    }

    pub fn rest(&self, session: &str) {
        self.let_go(&mut self.state(), session);
    }

    fn let_go(&self, state: &mut State, session: &str) {
        if state.owner.as_deref() == Some(session) {
            self.canvas.mode(Mode::Rest);
            state.owner = None;
        }
    }
}

// How it looks

const ACCENT: [f64; 3] = [146.0, 151.0, 255.0];
const EDGE: [f64; 3] = [255.0, 255.0, 255.0];
const INK: [f64; 3] = [33.0, 33.0, 74.0];

/// What the drawing shows at one moment.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Look {
    /// How bright the light around it is, from 0 to 1.
    pub glow: f64,
    pub is_writing: bool,
    /// The ring of a press: how large it is, and how much of it can still be seen.
    pub ring: Option<(f64, f64)>,
}

/// So far around its tip the drawing goes, in points for the eye.
pub const REACH: f64 = 40.0;

/// How a point moves from one place to another: along a slight bend, quick at first and slow at the end.
pub fn on_the_way(from: Point, to: Point, part: f64) -> Point {
    let part = slowing(part.clamp(0.0, 1.0));
    let (across, down) = (to.x - from.x, to.y - from.y);
    let bend = (45.0 / across.hypot(down).max(1.0)).min(0.12);
    let turn = Point::new(from.x + across / 2.0 + down * bend, from.y + down / 2.0 - across * bend);
    let mix = |from: f64, turn: f64, to: f64| (1.0 - part).powi(2) * from + 2.0 * (1.0 - part) * part * turn + part * part * to;
    Point::new(mix(from.x, turn.x, to.x), mix(from.y, turn.y, to.y))
}

/// The curve 0.22, 0.1, 0.18, 1 of the animations on the other systems.
fn slowing(time: f64) -> f64 {
    let curve = |one: f64, two: f64, at: f64| 3.0 * (1.0 - at).powi(2) * at * one + 3.0 * (1.0 - at) * at * at * two + at.powi(3);
    let (mut low, mut high) = (0.0, 1.0);
    for _ in 0..24 {
        let middle = (low + high) / 2.0;
        if curve(0.22, 0.18, middle) < time {
            low = middle;
        } else {
            high = middle;
        }
    }
    curve(0.1, 1.0, (low + high) / 2.0)
}

/// Its outline, from the tip.
fn outline() -> Vec<Point> {
    let mut line = [(0.0, 0.0), (2.5, 21.0), (8.0, 15.6), (12.6, 24.5)].map(|(x, y)| Point::new(x, y)).to_vec();
    let mut bend = |turn: (f64, f64), to: (f64, f64)| {
        let from = *line.last().unwrap_or(&Point::default());
        for step in 1..=4 {
            let part = f64::from(step) / 4.0;
            let mix = |from: f64, turn: f64, to: f64| (1.0 - part).powi(2) * from + 2.0 * (1.0 - part) * part * turn + part * part * to;
            line.push(Point::new(mix(from.x, turn.0, to.0), mix(from.y, turn.1, to.1)));
        }
    };
    bend((13.0, 25.4), (13.9, 25.0));
    bend((16.5, 23.7), (16.5, 23.7));
    bend((17.5, 23.3), (17.0, 22.3));
    line.extend([(12.4, 13.5), (20.3, 13.2)].map(|(x, y)| Point::new(x, y)));
    line
}

/// How far a point is from a closed line. Inside it is below zero.
fn distance(point: Point, line: &[Point]) -> f64 {
    let (mut nearest, mut is_inside) = (f64::INFINITY, false);
    for (index, end) in line.iter().enumerate() {
        let start = line[(index + line.len() - 1) % line.len()];
        nearest = nearest.min(distance_to_side(point, start, *end));
        if (end.y > point.y) != (start.y > point.y) && point.x < (start.x - end.x) * (point.y - end.y) / (start.y - end.y) + end.x {
            is_inside = !is_inside;
        }
    }
    if is_inside { -nearest } else { nearest }
}

fn distance_to_side(point: Point, start: Point, end: Point) -> f64 {
    let (across, down) = (end.x - start.x, end.y - start.y);
    let length = across * across + down * down;
    let part = if length == 0.0 { 0.0 } else { (((point.x - start.x) * across + (point.y - start.y) * down) / length).clamp(0.0, 1.0) };
    point.distance(Point::new(start.x + across * part, start.y + down * part))
}

/// Draws it with its tip in the middle. Each color is multiplied with how much of it covers what is behind, as Windows
/// wants it.
pub fn draw(look: Look, unit: f64) -> Picture {
    let side = (REACH * 2.0 * unit).ceil() as usize;
    let mut picture = Picture::new(side, side);
    let line = outline();
    for (index, place) in picture.points.chunks_exact_mut(4).enumerate() {
        let point = Point::new((index % side) as f64 + 0.5, (index / side) as f64 + 0.5);
        let point = Point::new(point.x / unit - REACH, point.y / unit - REACH);
        let mut color = [0.0f64; 4];
        let mut paint = |with: [f64; 3], cover: f64| {
            let cover = cover.clamp(0.0, 1.0);
            for (old, new) in color.iter_mut().zip([with[2], with[1], with[0], 255.0]) {
                *old = *old * (1.0 - cover) + new * cover;
            }
        };
        // How much of a point a shape covers whose edge is so far away.
        let covered = |distance: f64| 0.5 - distance * unit;

        if let Some((size, strength)) = look.ring {
            let ring = (point.distance(Point::default()) - 19.0 * size).abs() - 0.9;
            paint(ACCENT, covered(ring) * strength);
        }
        let light = point.distance(Point::new(9.0, 12.0)) / 28.8;
        let light = if light < 0.5 { 0.62 - light * 0.76 } else { (0.24 - (light - 0.5) * 0.48).max(0.0) };
        paint(ACCENT, light * look.glow);
        let shadow = distance(Point::new(point.x, point.y - 1.2), &line);
        paint(INK, 0.55 * (1.0 - (shadow + 2.4) / 4.8).clamp(0.0, 1.0));
        let face = distance(point, &line);
        paint(ACCENT, covered(face));
        paint(EDGE, covered(face.abs() - 0.75) * 0.98);
        if look.is_writing {
            let from = point.distance(Point::new(20.0, 2.0));
            paint(INK, covered(from - 7.0));
            paint(EDGE, covered((from - 7.0).abs() - 0.5));
            let sign = [((20.0, -1.0), (20.0, 5.0)), ((18.0, -1.5), (22.0, -1.5)), ((18.0, 5.5), (22.0, 5.5))];
            for ((x, y), (to_x, to_y)) in sign {
                paint(EDGE, covered(distance_to_side(point, Point::new(x, y), Point::new(to_x, to_y)) - 0.62));
            }
        }
        for (place, color) in place.iter_mut().zip(color) {
            *place = color.round() as u8;
        }
    }
    picture
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::senses::{fake::FakeSenses, ScreenWindow};
    use crate::watch::Beginning;
    use std::time::{Duration, Instant};

    const MAIN: Rect = Rect { x: 0.0, y: 0.0, width: 1440.0, height: 900.0 };
    const FREE: Rect = Rect { x: 0.0, y: 30.0, width: 1440.0, height: 810.0 };

    #[derive(Default)]
    struct Shown {
        displays: Vec<Display>,
        is_reduced: bool,
        place: Point,
        left: u64,
        mode: Option<Mode>,
        presses: Vec<Point>,
        is_shown: bool,
    }

    #[derive(Default)]
    struct FakeCanvas(Mutex<Shown>);

    impl FakeCanvas {
        fn now(&self) -> MutexGuard<'_, Shown> {
            self.0.lock().unwrap()
        }
    }

    impl Canvas for FakeCanvas {
        fn displays(&self) -> Vec<Display> {
            self.now().displays.clone()
        }
        fn is_reduced(&self) -> bool {
            self.now().is_reduced
        }
        fn show(&self, is_shown: bool) {
            self.now().is_shown = is_shown;
        }
        fn go(&self, to: Point, milliseconds: u64) {
            let mut now = self.now();
            (now.place, now.left) = (to, milliseconds);
        }
        fn mode(&self, mode: Mode) {
            self.now().mode = Some(mode);
        }
        fn press(&self, at: Point) {
            self.now().presses.push(at);
        }
    }

    fn display(frame: Rect, free: Rect) -> Display {
        Display { frame, free, unit: 1.0 }
    }

    struct Stage {
        senses: Arc<FakeSenses>,
        canvas: Arc<FakeCanvas>,
        pointer: Arc<Pointer>,
        watch: Arc<Watch>,
    }

    fn stage(displays: Vec<Display>, is_reduced: bool) -> Stage {
        let senses = Arc::new(FakeSenses::default());
        let canvas = Arc::new(FakeCanvas(Mutex::new(Shown { displays, is_reduced, ..Shown::default() })));
        let pointer = Arc::new(Pointer::new(senses.clone(), canvas.clone()));
        let watch = Watch::new(senses.clone(), |_| None, |_| {}, |_| {});
        watch.begin("a", Beginning { live: true, ..Beginning::default() });
        Stage { senses, canvas, pointer, watch }
    }

    #[test]
    fn uses_the_right_display_and_avoids_the_taskbar() {
        let screen = display(MAIN, FREE);
        let window = Rect::new(300.0, 210.0, 450.0, 600.0);
        let at = screen.beside(Some(window));
        assert!(at.x > window.right() && screen.free.contains(at));
        let full = screen.beside(Some(MAIN));
        assert!(screen.free.inset(30.0, 30.0).contains(full));
        let left = Rect::new(-1920.0, -280.0, 1920.0, 1080.0);
        let other = display(left, left);
        let point = Point::new(-50.0, -210.0);
        assert!(other.frame.contains(point) && !screen.frame.contains(point));
        assert_eq!(screen.beside(Some(left)), screen.beside(None));
    }

    #[test]
    fn motion_by_distance() {
        assert_eq!(milliseconds(20.0, false, false), 123);
        assert_eq!(milliseconds(300.0, false, false), 170);
        assert_eq!(milliseconds(5000.0, false, false), 280);
        assert_eq!(milliseconds(5000.0, true, false), 22);
        assert_eq!(milliseconds(5000.0, false, true), 0);
        assert_eq!(milliseconds(5000.0, true, true), 0);
    }

    #[test]
    fn goes_there_before_it_acts() {
        let stage = stage(vec![display(MAIN, FREE)], false);
        stage.pointer.show("a", true);
        assert!(stage.canvas.now().is_shown);
        let start = Instant::now();
        let targets: Vec<Point> = (0..6).map(|step| Point::new(if step % 2 == 0 { 30.0 } else { 1340.0 }, 44.0 + f64::from(step) * 21.0)).collect();
        for target in &targets {
            stage.pointer.travel(*target, true, "a", &stage.watch).unwrap();
            assert_eq!(stage.canvas.now().place, *target);
            assert_eq!(stage.canvas.now().left, 0);
            stage.pointer.act("write", *target, "a").unwrap();
            assert_eq!(stage.canvas.now().mode, Some(Mode::Write));
            stage.pointer.rest("a");
            assert_eq!(stage.canvas.now().mode, Some(Mode::Rest));
        }
        assert!(start.elapsed() >= Duration::from_millis(22 * 6));
        let began = Instant::now();
        stage.pointer.travel(targets[1], false, "a", &stage.watch).unwrap();
        stage.pointer.travel(targets[0], false, "a", &stage.watch).unwrap();
        assert!(began.elapsed() >= Duration::from_millis(280));
        stage.pointer.act("press", targets[0], "a").unwrap();
        assert_eq!(stage.canvas.now().presses, [targets[0]]);
        stage.pointer.show("a", true);
        assert_eq!(stage.canvas.now().place, display(MAIN, FREE).beside(None));
        stage.pointer.hide("a");
        assert!(!stage.canvas.now().is_shown);
    }

    #[test]
    fn unplugging_the_target_display_cancels_the_press() {
        let left = Rect::new(-1440.0, -80.0, 1440.0, 900.0);
        let (first, second) = (display(MAIN, FREE), display(left, left));
        let stage = stage(vec![first, second], true);
        let window = Rect::new(-900.0, 60.0, 480.0, 680.0);
        stage.senses.set(|facts| {
            facts.front = Some(2);
            facts.windows = vec![ScreenWindow { id: 10, pid: 2, level: 0, frame: window }];
        });
        stage.pointer.show("a", true);
        assert_eq!(stage.canvas.now().place, second.beside(Some(window)));
        let target = Point::new(-660.0, 120.0);
        stage.pointer.travel(target, false, "a", &stage.watch).unwrap();
        assert_eq!(stage.canvas.now().place, target);
        stage.canvas.now().displays = vec![first];
        stage.pointer.look_around();
        assert_eq!(stage.canvas.now().place, first.beside(Some(window)));
        assert!(stage.pointer.act("press", target, "a").is_err());
        assert!(stage.pointer.drag(target, "a").is_err());
        stage.pointer.hide("a");
    }

    #[test]
    fn a_stop_in_flight_prevents_the_action() {
        let stage = stage(vec![display(MAIN, FREE)], false);
        stage.pointer.show("a", true);
        let target = Point::new(20.0, 420.0);
        let (pointer, watch) = (stage.pointer.clone(), stage.watch.clone());
        let step = std::thread::spawn(move || {
            pointer.travel(target, false, "a", &watch)?;
            pointer.act("write", target, "a")
        });
        while stage.canvas.now().place != target {
            std::thread::sleep(Duration::from_millis(5));
        }
        stage.watch.stop(None, "key");
        assert_eq!(step.join().unwrap(), Err(Trouble::new(Why::Stopped, "The work was stopped.")));
        assert_ne!(stage.canvas.now().mode, Some(Mode::Write));
    }

    #[test]
    fn stands_still_after_a_stop_and_with_less_motion() {
        let stage = stage(vec![display(MAIN, FREE)], true);
        stage.pointer.show("a", true);
        let target = Point::new(128.0, 80.0);
        stage.pointer.travel(target, false, "a", &stage.watch).unwrap();
        stage.watch.stop(Some("a"), "key");
        assert!(stage.pointer.travel(Point::new(700.0, 600.0), true, "a", &stage.watch).is_err());
        assert_eq!(stage.canvas.now().place, target);
    }

    #[test]
    fn two_steps_never_share_it() {
        let stage = stage(vec![display(MAIN, FREE)], true);
        stage.watch.begin("b", Beginning { live: true, ..Beginning::default() });
        stage.pointer.show("a", false);
        stage.pointer.show("b", false);
        stage.pointer.travel(Point::new(100.0, 100.0), true, "a", &stage.watch).unwrap();
        assert_eq!(stage.pointer.travel(Point::new(200.0, 100.0), true, "b", &stage.watch).unwrap_err().why, Why::Changed);
        assert_eq!(stage.pointer.drag(Point::new(200.0, 100.0), "b").unwrap_err().why, Why::Stopped);
        stage.pointer.rest("a");
        stage.pointer.travel(Point::new(200.0, 100.0), true, "b", &stage.watch).unwrap();
    }

    #[test]
    fn the_way_begins_and_ends_where_it_should() {
        let (from, to) = (Point::new(10.0, 20.0), Point::new(510.0, 320.0));
        assert!(on_the_way(from, to, 0.0).distance(from) < 0.01);
        assert!(on_the_way(from, to, 1.0).distance(to) < 0.01);
        // Most of the way is behind it early on.
        assert!(on_the_way(from, to, 0.5).distance(to) < from.distance(to) * 0.3);
    }

    #[test]
    fn is_drawn_with_its_tip_in_the_middle() {
        let look = Look { glow: 0.0, is_writing: false, ring: None };
        let picture = draw(look, 1.0);
        let at = |x: usize, y: usize| picture.points[(y * picture.width + x) * 4 + 3];
        assert_eq!((picture.width, picture.height), (80, 80));
        // Nothing in the corners, and all of it inside the arrow.
        assert_eq!([at(1, 1), at(78, 78)], [0, 0]);
        assert_eq!(at(46, 52), 255);
        assert!(picture.points.chunks_exact(4).all(|point| point[..3].iter().all(|color| *color <= point[3])));
        assert_ne!(draw(Look { is_writing: true, ..look }, 1.0), picture);
        assert_ne!(draw(Look { ring: Some((1.0, 1.0)), ..look }, 1.0), picture);
        assert_eq!(draw(look, 2.0).width, 160);
    }
}
