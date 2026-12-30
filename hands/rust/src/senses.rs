//! What can be known about the person without reading what they do: that a key or a button was used, not which one, and
//! where the pointer is. Of the keyboard only Escape and the keys that switch apps are ever looked at.

use crate::geometry::{Point, Rect};

pub type WindowId = i64;
pub type Pid = u32;

/// How closely the person is listened to.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Attention {
    /// Nobody works, so nothing listens.
    None,
    /// Between two messages of a live conversation only the stop keys matter.
    StopKeys,
    All,
}

pub trait Senses: Send + Sync {
    /// Goes up with every key that the person presses. What the hands send is not in it.
    fn keys(&self) -> u32;
    /// Goes up with every click of the person.
    fn clicks(&self) -> u32;
    /// Goes up whenever the person moves the pointer. Where the hands put it is not in it.
    fn moves(&self) -> u32;
    /// Seconds since the person pressed a key or clicked.
    fn idle(&self) -> f64;
    /// Seconds since the person clicked.
    fn since_click(&self) -> f64;
    fn pointer(&self) -> Point;
    fn is_escape_down(&self) -> bool;
    /// A key that switches apps is down: Alt or the Windows key.
    fn is_switch_down(&self) -> bool;
    /// The screen is locked, somebody else is signed in, or Windows itself asks something on its own desktop.
    fn is_locked(&self) -> bool;
    /// The app in front.
    fn front(&self) -> Option<Pid>;
    /// The app whose control currently holds the keyboard.
    fn focused_app(&self) -> Option<Pid> {
        self.front()
    }
    /// The windows on the screen, from the front to the back.
    fn windows(&self) -> Vec<ScreenWindow>;
    /// The app that a click at this place of the screen reaches. `None` when the system doesn't say.
    fn app_at(&self, point: Point) -> Option<Pid>;
    fn attend(&self, _attention: Attention) {}
}

/// What the system knows about a window. Its title and what is in it are never asked for.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ScreenWindow {
    pub id: WindowId,
    pub pid: Pid,
    /// 0 for a usual window. What always lies on top has a higher one.
    pub level: i32,
    pub frame: Rect,
}

/// Seconds that only ever go up.
pub fn uptime() -> f64 {
    use std::sync::OnceLock;
    use std::time::Instant;
    static START: OnceLock<Instant> = OnceLock::new();
    // Far enough from zero that nothing at the start seems to have just happened.
    1_000.0 + START.get_or_init(Instant::now).elapsed().as_secs_f64()
}

/// A person who does what a test says.
#[cfg(test)]
pub mod fake {
    use super::*;
    use std::sync::Mutex;

    #[derive(Clone, Debug, Default)]
    pub struct Facts {
        pub keys: u32,
        pub clicks: u32,
        pub moves: u32,
        pub idle: f64,
        pub since_click: f64,
        pub pointer: Point,
        pub is_escape_down: bool,
        pub is_switch_down: bool,
        pub is_locked: bool,
        pub front: Option<Pid>,
        pub focused_app: Option<Pid>,
        pub windows: Vec<ScreenWindow>,
    }

    pub struct FakeSenses(Mutex<Facts>);

    impl Default for FakeSenses {
        fn default() -> Self {
            FakeSenses(Mutex::new(Facts { idle: 100.0, since_click: 100.0, ..Facts::default() }))
        }
    }

    impl FakeSenses {
        pub fn set(&self, change: impl FnOnce(&mut Facts)) {
            change(&mut self.0.lock().unwrap());
        }

        fn now(&self) -> Facts {
            self.0.lock().unwrap().clone()
        }
    }

    impl Senses for FakeSenses {
        fn keys(&self) -> u32 {
            self.now().keys
        }
        fn clicks(&self) -> u32 {
            self.now().clicks
        }
        fn moves(&self) -> u32 {
            self.now().moves
        }
        fn idle(&self) -> f64 {
            self.now().idle
        }
        fn since_click(&self) -> f64 {
            self.now().since_click
        }
        fn pointer(&self) -> Point {
            self.now().pointer
        }
        fn is_escape_down(&self) -> bool {
            self.now().is_escape_down
        }
        fn is_switch_down(&self) -> bool {
            self.now().is_switch_down
        }
        fn is_locked(&self) -> bool {
            self.now().is_locked
        }
        fn front(&self) -> Option<Pid> {
            self.now().front
        }
        fn focused_app(&self) -> Option<Pid> {
            let now = self.now();
            now.focused_app.or(now.front)
        }
        fn windows(&self) -> Vec<ScreenWindow> {
            self.now().windows
        }
        fn app_at(&self, _: Point) -> Option<Pid> {
            None
        }
    }
}
