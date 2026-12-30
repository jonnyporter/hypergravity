//! The windows on the screen. A step may not change what the person sees of theirs, and if an app lifts its window over
//! the one they work in, that one gets its place back.

use crate::answer::Note;
use crate::geometry::Point;
use crate::senses::{Pid, ScreenWindow, WindowId};
use crate::watch::Watch;
use std::collections::HashSet;
use std::sync::Arc;

type Lift = dyn Fn(&ScreenWindow) + Send + Sync;

#[derive(Clone)]
pub struct Stage {
    pub watch: Arc<Watch>,
    /// Puts a window of another app over all others again, without giving it the keyboard. In tests that is only our own.
    pub lift: Arc<Lift>,
}

#[derive(Clone, Debug)]
pub struct Moment {
    pub front: Option<Pid>,
    /// The window that lies on top in the app in front.
    pub top: Option<ScreenWindow>,
    pub windows: Vec<ScreenWindow>,
    taken_count: usize,
}

impl Stage {
    pub fn now(&self) -> Moment {
        let (front, windows) = (self.watch.senses.front(), self.watch.senses.windows());
        let top = windows.iter().find(|window| Some(window.pid) == front && window.level <= 0).copied();
        Moment { front, top, windows, taken_count: self.watch.taken_count() }
    }

    /// Puts back what the app with this pid changed since `before`, and says what that was.
    pub fn put_back(&self, pid: Pid, before: &Moment) -> Vec<Note> {
        if before.front == Some(pid) {
            return Vec::new();
        }
        let now = self.now();
        let mut notes = Vec::new();
        if now.taken_count > before.taken_count {
            notes.push(Note::CameToFront);
        }
        if is_lifted(pid, &before.windows, &now.windows) {
            notes.push(Note::Raised);
            if let Some(top) = before.top.filter(|top| covers(pid, top, &now.windows)) {
                if now.front != Some(pid) || !self.watch.has_person_switched() {
                    (self.lift)(&top);
                }
            }
        }
        notes
    }
}

/// Whether windows of this app lie over more windows of others than before. Each level counts for itself: what an app
/// keeps over everything says nothing about its other windows.
pub fn is_lifted(pid: Pid, before: &[ScreenWindow], now: &[ScreenWindow]) -> bool {
    fn under(pid: Pid, list: &[ScreenWindow], level: i32) -> HashSet<WindowId> {
        let from = list.iter().position(|window| window.pid == pid && window.level == level).unwrap_or(list.len());
        list[from..].iter().filter(|window| window.pid != pid && window.level == level).map(|window| window.id).collect()
    }
    // Windows that are new were never over ours.
    let known: HashSet<WindowId> = before.iter().map(|window| window.id).collect();
    let levels: HashSet<i32> = now.iter().filter(|window| window.pid == pid).map(|window| window.level).collect();
    levels.into_iter().any(|level| {
        let earlier = under(pid, before, level);
        under(pid, now, level).iter().any(|window| known.contains(window) && !earlier.contains(window))
    })
}

/// Whether a window of this app hides a part of the window of the person.
pub fn covers(pid: Pid, top: &ScreenWindow, now: &[ScreenWindow]) -> bool {
    let place = now.iter().position(|window| window.id == top.id).unwrap_or(0);
    now[..place].iter().any(|window| window.pid == pid && window.frame.intersects(top.frame))
}

/// Whether another app lies over this place of a window. Some programs keep a clear window over the whole screen, so when
/// there is one, `app` tells which app a click there reaches. As long as that is not known, the place is covered.
pub fn is_covered(window: WindowId, at: Point, windows: &[ScreenWindow], app: impl Fn(Point) -> Option<Pid>) -> bool {
    let Some(place) = windows.iter().position(|known| known.id == window) else { return true };
    let own = windows[place].pid;
    windows[..place].iter().any(|over| over.pid != own && over.frame.contains(at)) && app(at) != Some(own)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::geometry::Rect;

    fn window(id: WindowId, pid: Pid) -> ScreenWindow {
        ScreenWindow { id, pid, level: 0, frame: Rect::new(0.0, 0.0, 100.0, 100.0) }
    }

    fn at(id: WindowId, pid: Pid, x: f64) -> ScreenWindow {
        ScreenWindow { frame: Rect::new(x, 0.0, 100.0, 100.0), ..window(id, pid) }
    }

    fn high(id: WindowId, pid: Pid) -> ScreenWindow {
        ScreenWindow { level: 25, ..window(id, pid) }
    }

    #[test]
    fn sees_that_a_window_came_up() {
        let (theirs, ours, third) = (window(10, 1), window(20, 2), window(30, 3));
        assert!(is_lifted(2, &[theirs, ours, third], &[ours, theirs, third]));
        assert!(!is_lifted(2, &[theirs, ours, third], &[theirs, ours, third]));
        // Somebody else came up or went away.
        assert!(!is_lifted(2, &[theirs, ours, third], &[theirs, third, ours]));
        assert!(!is_lifted(2, &[theirs, ours], &[theirs, ours, window(40, 4)]));
    }

    #[test]
    fn a_first_window_over_others_came_up_too() {
        assert!(is_lifted(2, &[window(10, 1)], &[window(20, 2), window(10, 1)]));
        assert!(!is_lifted(2, &[window(10, 1)], &[window(10, 1), window(20, 2)]));
    }

    #[test]
    fn what_always_lies_on_top_does_not_count() {
        let bar = high(5, 9);
        assert!(!is_lifted(2, &[bar, window(20, 2)], &[window(20, 2), bar]));
        let (sign, theirs, ours) = (high(21, 2), window(10, 1), window(20, 2));
        assert!(is_lifted(2, &[sign, theirs, ours], &[sign, ours, theirs]));
        assert!(!is_lifted(2, &[sign, theirs, ours], &[sign, theirs, ours]));
        assert!(!is_lifted(2, &[theirs, ours], &[sign, theirs, ours]));
    }

    #[test]
    fn only_a_window_that_hides_something_is_in_the_way() {
        let theirs = window(10, 1);
        assert!(covers(2, &theirs, &[at(20, 2, 50.0), theirs]));
        assert!(!covers(2, &theirs, &[at(20, 2, 200.0), theirs]));
        assert!(!covers(2, &theirs, &[theirs, window(20, 2)]));
    }

    #[test]
    fn a_covered_place_is_no_place_to_drop_things() {
        let list = [at(10, 1, 50.0), window(20, 2)];
        let (covered, free) = (Point::new(75.0, 10.0), Point::new(25.0, 10.0));
        assert!(is_covered(20, covered, &list, |_| None));
        assert!(!is_covered(20, free, &list, |_| None));
        // Windows of the app itself are no strangers, and one that is not on the screen can't be used.
        assert!(!is_covered(20, free, &[window(21, 2), window(20, 2)], |_| None));
        assert!(is_covered(99, Point::default(), &list, |_| None));
        // A clear window over the whole screen covers nothing where a click goes through it.
        assert!(!is_covered(20, covered, &list, |_| Some(2)));
        assert!(is_covered(20, covered, &list, |_| Some(1)));
    }
}
