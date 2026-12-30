//! Keys, clicks and the wheel for one window of one app. They go to that app only: the pointer, the keyboard and the
//! window in front of the person stay as they are. Real keys are only for an app that works in front.

use super::window::{self, ask, focus_in, is_hung, thread_of};
use crate::geometry::Point;
use crate::key::{self, Flags, Key};
use crate::trouble::{Outcome, Trouble, Why};
use std::thread::sleep;
use std::time::Duration;
use windows::Win32::Foundation::{HWND, LPARAM, POINT, WPARAM};
use windows::Win32::Graphics::Gdi::ScreenToClient;
use windows::Win32::System::Threading::{AttachThreadInput, GetCurrentThreadId};
use windows::Win32::UI::Input::KeyboardAndMouse::*;
use windows::Win32::UI::WindowsAndMessaging::*;

/// Written into every real key and move, so that nobody takes one of ours for one of the person's.
pub const MARK: usize = 0x4879_7065;

/// The same for what the person does on their phone. For an agent that is the person.
pub const OWNER: usize = 0x0048_4750_484f_4e45;

/// Waits some milliseconds, and says so when the work was stopped in the meantime.
pub type Pause<'a> = &'a dyn Fn(u64) -> Outcome<()>;

const LEFT_HELD: usize = 1;
const RIGHT_HELD: usize = 2;

// Scroll bars

/// The bar at the edge of a window.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Bar {
    pub from: i32,
    pub to: i32,
    pub page: i32,
    pub place: i32,
}

impl Bar {
    fn last(self) -> i32 {
        self.to - self.page.max(1) + 1
    }

    pub fn percent(self) -> f64 {
        match self.last() - self.from {
            room if room <= 0 => -1.0,
            room => f64::from(self.place - self.from) * 100.0 / f64::from(room),
        }
    }
}

pub fn bar(window: HWND, is_across: bool) -> Option<Bar> {
    let mut info = SCROLLINFO { cbSize: size_of::<SCROLLINFO>() as u32, fMask: SIF_RANGE | SIF_PAGE | SIF_POS, ..Default::default() };
    unsafe { GetScrollInfo(window, if is_across { SB_HORZ } else { SB_VERT }, &mut info) }.ok()?;
    let bar = Bar { from: info.nMin, to: info.nMax, page: info.nPage as i32, place: info.nPos };
    (bar.last() > bar.from).then_some(bar)
}

/// Turns a window by its bar. Whole pages, or to one end.
pub fn turn(window: HWND, is_across: bool, command: SCROLLBAR_COMMAND) -> bool {
    let message = if is_across { WM_HSCROLL } else { WM_VSCROLL };
    let is_taken = ask(window, message, command.0 as usize, 0).is_some();
    ask(window, message, SB_ENDSCROLL.0 as usize, 0);
    is_taken
}

// The pointer

fn words(point: POINT) -> LPARAM {
    LPARAM(((point.y as i16 as u16 as u32) << 16 | point.x as i16 as u16 as u32) as i32 as isize)
}

fn post(window: HWND, message: u32, w: usize, l: LPARAM) -> bool {
    unsafe { PostMessageW(Some(window), message, WPARAM(w), l) }.is_ok()
}

/// The innermost part of a window at a place of the screen, whatever lies over the window.
pub fn part_at(top: HWND, point: Point) -> (HWND, POINT) {
    let (mut window, on_screen) = (top, POINT { x: point.x.round() as i32, y: point.y.round() as i32 });
    loop {
        let mut here = on_screen;
        let _ = unsafe { ScreenToClient(window, &mut here) };
        let inside = unsafe { RealChildWindowFromPoint(window, here) };
        if inside.is_invalid() || inside == window {
            return (window, here);
        }
        window = inside;
    }
}

fn no_answer() -> Trouble {
    Trouble::new(Why::Busy, "The app does not answer.")
}

/// A click at a place in a window, also when others lie over it. The pointer of the person stays where it is.
pub fn click(top: HWND, point: Point, times: i64, is_right: bool, pause: Pause) -> Outcome<()> {
    let (window, here) = part_at(top, point);
    if is_hung(top) {
        return Err(no_answer());
    }
    let (down, up, twice, held) =
        if is_right { (WM_RBUTTONDOWN, WM_RBUTTONUP, WM_RBUTTONDBLCLK, RIGHT_HELD) } else { (WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK, LEFT_HELD) };
    if !post(window, WM_MOUSEMOVE, 0, words(here)) {
        return Err(Trouble::impossible("Windows lets nothing be clicked in this window."));
    }
    pause(15)?;
    for time in 0..times.max(1) {
        // Not interrupted between down and up, so that no button stays pressed.
        post(window, if time == 0 { down } else { twice }, held, words(here));
        sleep(Duration::from_millis(20));
        post(window, up, 0, words(here));
        if time + 1 < times {
            pause(70)?;
        }
    }
    Ok(())
}

/// Turns the wheel. Up and left are positive, in points of the screen.
pub fn wheel(top: HWND, point: Point, across: f64, down: f64, unit: f64, pause: Pause) -> Outcome<()> {
    let (window, _) = part_at(top, point);
    if is_hung(top) {
        return Err(no_answer());
    }
    // One notch is three lines, and that is about a hundred points in most apps.
    let (length, message) = if across != 0.0 { (-across, WM_MOUSEHWHEEL) } else { (down, WM_MOUSEWHEEL) };
    let notches = (length / (100.0 * unit)).abs().round().clamp(1.0, 200.0) as usize;
    let place = words(POINT { x: point.x as i32, y: point.y as i32 });
    let turn = (120.0 * length.signum()) as i16;
    for _ in 0..notches {
        if !post(window, message, (turn as u16 as usize) << 16, place) {
            return Err(Trouble::impossible("Windows lets nothing be scrolled in this window."));
        }
        pause(8)?;
    }
    Ok(())
}

/// Whether two places belong to the same innermost part of a window.
pub fn is_one_part(top: HWND, one: Point, other: Point) -> bool {
    part_at(top, one).0 == part_at(top, other).0
}

/// Between how many places a drag stops on its way.
fn steps(from: Point, to: Point) -> usize {
    ((from.distance(to) / 12.0) as usize).clamp(8, 40)
}

/// The place after so many steps of a way.
pub fn on_the_way(from: Point, to: Point, part: f64) -> Point {
    Point::new(from.x + (to.x - from.x) * part, from.y + (to.y - from.y) * part)
}

/// Drags inside one part of a window, such as a drawing. The button never really goes down, so nothing that the system
/// drags may begin there: Windows would drop it where the pointer of the person is.
pub fn drag_inside(top: HWND, from: Point, to: Point, follow: &dyn Fn(Point) -> Outcome<()>, pause: Pause) -> Outcome<()> {
    let (window, start) = part_at(top, from);
    if is_hung(top) {
        return Err(no_answer());
    }
    let offset = Point::new(f64::from(start.x) - from.x.round(), f64::from(start.y) - from.y.round());
    let here = |point: Point| words(POINT { x: (point.x + offset.x).round() as i32, y: (point.y + offset.y).round() as i32 });
    post(window, WM_MOUSEMOVE, 0, here(from));
    pause(15)?;
    post(window, WM_LBUTTONDOWN, LEFT_HELD, here(from));
    let work = || -> Outcome<()> {
        pause(30)?;
        let count = steps(from, to);
        for step in 1..=count {
            let place = on_the_way(from, to, step as f64 / count as f64);
            follow(place)?;
            post(window, WM_MOUSEMOVE, LEFT_HELD, here(place));
            pause(12)?;
        }
        pause(48)
    };
    let result = work();
    // Whoever stops this wants nothing dropped anywhere. Back where it came from is the only place that changes nothing.
    let end = if result.is_ok() { to } else { from };
    if result.is_err() {
        let _ = follow(from);
        for _ in 0..4 {
            post(window, WM_MOUSEMOVE, LEFT_HELD, here(from));
            sleep(Duration::from_millis(16));
        }
    }
    post(window, WM_LBUTTONUP, 0, here(end));
    result
}

// Real input, only for work in front of the person

fn send(inputs: &[INPUT]) -> bool {
    unsafe { SendInput(inputs, size_of::<INPUT>() as i32) as usize == inputs.len() }
}

/// Sends it under another name than that of the hands.
pub fn send_as(mark: usize, mut inputs: Vec<INPUT>) -> bool {
    for input in &mut inputs {
        if input.r#type == INPUT_MOUSE {
            input.Anonymous.mi.dwExtraInfo = mark;
        } else {
            input.Anonymous.ki.dwExtraInfo = mark;
        }
    }
    send(&inputs)
}

/// Down and up of the button that presses things, or of the other one. The person may have changed their places.
pub fn button(is_right: bool) -> (MOUSE_EVENT_FLAGS, MOUSE_EVENT_FLAGS) {
    let is_swapped = unsafe { GetSystemMetrics(SM_SWAPBUTTON) } != 0;
    if is_right != is_swapped { (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP) } else { (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP) }
}

pub fn moved(point: Point, flags: MOUSE_EVENT_FLAGS) -> INPUT {
    let side = |index: SYSTEM_METRICS_INDEX| f64::from(unsafe { GetSystemMetrics(index) });
    let (left, top, width, height) = (side(SM_XVIRTUALSCREEN), side(SM_YVIRTUALSCREEN), side(SM_CXVIRTUALSCREEN), side(SM_CYVIRTUALSCREEN));
    let place = |at: f64, from: f64, size: f64| ((at - from) * 65_535.0 / (size - 1.0).max(1.0)).round() as i32;
    INPUT {
        r#type: INPUT_MOUSE,
        Anonymous: INPUT_0 {
            mi: MOUSEINPUT {
                dx: place(point.x, left, width),
                dy: place(point.y, top, height),
                mouseData: 0,
                dwFlags: flags | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK | MOUSEEVENTF_MOVE,
                time: 0,
                dwExtraInfo: MARK,
            },
        },
    }
}

/// Moves the pointer of the person. Only while they gave the PC away.
pub fn point_at(point: Point) {
    send(&[moved(point, MOUSE_EVENT_FLAGS(0))]);
}

/// A click with the real pointer.
pub fn click_for_real(point: Point, times: i64, pause: Pause) -> Outcome<()> {
    let (down, up) = button(false);
    point_at(point);
    pause(15)?;
    for time in 0..times.max(1) {
        // Not interrupted between down and up, so that no button stays pressed.
        let is_sent = send(&[moved(point, down)]);
        sleep(Duration::from_millis(20));
        send(&[moved(point, up)]);
        if !is_sent {
            return Err(blocked());
        }
        if time + 1 < times {
            pause(70)?;
        }
    }
    Ok(())
}

/// A drag with the real pointer, that every app takes, also with files and rows.
pub fn drag_for_real(from: Point, to: Point, pause: Pause) -> Outcome<()> {
    let (down, up) = button(false);
    point_at(from);
    pause(15)?;
    if !send(&[moved(from, down)]) {
        return Err(blocked());
    }
    let work = || -> Outcome<()> {
        pause(60)?;
        let count = steps(from, to);
        for step in 1..=count {
            point_at(on_the_way(from, to, step as f64 / count as f64));
            pause(12)?;
        }
        // What is dropped somewhere has to be noticed there first.
        pause(150)
    };
    let result = work();
    let end = if result.is_ok() { to } else { from };
    if result.is_err() {
        point_at(from);
        sleep(Duration::from_millis(60));
    }
    send(&[moved(end, up)]);
    result
}

fn blocked() -> Trouble {
    Trouble::impossible("Windows lets no keys or clicks through right now.")
}

pub fn real_key(code: VIRTUAL_KEY, letter: u16, flags: KEYBD_EVENT_FLAGS) -> INPUT {
    INPUT { r#type: INPUT_KEYBOARD, Anonymous: INPUT_0 { ki: KEYBDINPUT { wVk: code, wScan: letter, dwFlags: flags, time: 0, dwExtraInfo: MARK } } }
}

/// Brings nothing about, but whoever sent the last real input may put a window in front.
pub fn nudge() {
    send(&[real_key(VIRTUAL_KEY(0), 0, KEYEVENTF_KEYUP)]);
}

pub fn held_keys(flags: Flags) -> impl Iterator<Item = VIRTUAL_KEY> {
    [(flags.ctrl, VK_CONTROL), (flags.alt, VK_MENU), (flags.shift, VK_SHIFT)].into_iter().filter(|(is_held, _)| *is_held).map(|(_, key)| key)
}

/// Those at the right of the keyboard that also exist among the numbers.
fn is_extended(code: u16) -> bool {
    [key::PAGE_UP, key::PAGE_DOWN, key::END, key::HOME, key::LEFT, key::UP, key::RIGHT, key::DOWN, key::INSERT, key::DELETE, key::WINDOWS].contains(&code)
}

fn scan(code: u16) -> u16 {
    unsafe { MapVirtualKeyW(u32::from(code), MAPVK_VK_TO_VSC) as u16 }
}

/// Down and up of a key, and of what is held with it.
pub fn whole_press(key: &Key) -> Vec<INPUT> {
    let extended = if is_extended(key.code) { KEYEVENTF_EXTENDEDKEY } else { KEYBD_EVENT_FLAGS(0) };
    let code = VIRTUAL_KEY(key.code);
    let mut inputs: Vec<INPUT> = held_keys(key.flags).map(|held| real_key(held, scan(held.0), KEYBD_EVENT_FLAGS(0))).collect();
    inputs.push(real_key(code, scan(key.code), extended));
    inputs.push(real_key(code, scan(key.code), extended | KEYEVENTF_KEYUP));
    let mut held: Vec<VIRTUAL_KEY> = held_keys(key.flags).collect();
    held.reverse();
    inputs.extend(held.into_iter().map(|held| real_key(held, scan(held.0), KEYEVENTF_KEYUP)));
    inputs
}

fn press_for_real(key: &Key) -> Outcome<()> {
    if send(&whole_press(key)) { Ok(()) } else { Err(blocked()) }
}

// Keys

/// Where a letter is on the keyboard that an app uses, and whether it needs Shift there.
pub fn place_of(letter: char, thread: u32) -> Option<(u16, bool)> {
    let mut units = [0u16; 2];
    let [unit] = letter.encode_utf16(&mut units) else { return None };
    let found = unsafe { VkKeyScanExW(*unit, GetKeyboardLayout(thread)) };
    let (code, state) = (found as u16 & 0xff, (found >> 8) as u8);
    // With Control or Alt it would be another command.
    (found != -1 && state & !1 == 0).then_some((code, state & 1 != 0))
}

/// Where a text goes. In a large field Return often sends a message, so a new line is written with Shift there. In a page a
/// tab leaves the field, so there it is written as spaces.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Field {
    Line,
    Large,
    Page,
}

impl Field {
    pub fn of(role: &str, is_web: bool) -> Field {
        match (role, is_web) {
            ("textarea", true) => Field::Page,
            ("textarea", false) => Field::Large,
            _ => Field::Line,
        }
    }
}

/// The keyboard of an app, for as long as one step takes. While the app is not in front, its window gets the keyboard only
/// inside the app itself: Windows keeps the window of the person in front the whole time.
pub struct Keyboard<'a> {
    top: HWND,
    thread: u32,
    is_real: bool,
    is_joined: bool,
    /// The part that gets the keys although nothing says that it has the keyboard.
    part: Option<HWND>,
    before: Before,
    pause: Pause<'a>,
}

/// What had the keyboard in the app, and what lay over the window. Windows lifts whatever gets the keyboard.
#[derive(Default)]
struct Before {
    focus: Option<HWND>,
    above: Option<HWND>,
}

impl<'a> Keyboard<'a> {
    /// `part`: what gets the keys, when it has a window of its own. `is_real`: the window is in front and works there.
    pub fn take(top: HWND, part: Option<HWND>, is_real: bool, pause: Pause<'a>) -> Outcome<Keyboard<'a>> {
        let thread = thread_of(top);
        let mut keyboard = Keyboard { top, thread, is_real, is_joined: false, part: None, before: Before::default(), pause };
        if is_real {
            return Ok(keyboard);
        }
        // Whoever joins an app that hangs would hang too.
        if is_hung(top) || ask(top, WM_NULL, 0, 0).is_none() {
            return Err(no_answer());
        }
        keyboard.is_joined = unsafe { AttachThreadInput(GetCurrentThreadId(), thread, true) }.as_bool();
        if !keyboard.is_joined {
            return Err(Trouble::impossible("Windows lets no keys through to this window."));
        }
        // Some apps come to the front by themselves when they get the keyboard. Windows does not let them now.
        let _ = unsafe { LockSetForegroundWindow(LSFW_LOCK) };
        let focus = focus_in(thread);
        keyboard.before = Before { focus, above: window::above(top) };
        let is_inside = |window: HWND| window == top || window::root(window) == top;
        if part.is_some() {
            keyboard.part = part.filter(|part| focus != Some(*part));
        } else if !focus.is_some_and(is_inside) {
            // A window that comes into use gives the keyboard to the part that had it the last time.
            let _ = unsafe { SetActiveWindow(top) };
            if focus_in(thread).is_none() {
                let _ = unsafe { SetFocus(Some(top)) };
            }
            keyboard.lie_down();
            pause(20)?;
        }
        Ok(keyboard)
    }

    fn focus_moved(&self) -> bool {
        focus_in(self.thread).is_none_or(|focus| window::root(focus) != self.before.focus.map_or(self.top, window::root))
    }

    /// Puts the window back under the one that lay over it.
    fn lie_down(&self) {
        if let Some(above) = self.before.above.filter(|above| window::above(self.top) != Some(*above)) {
            window::put_under(self.top, above);
        }
    }

    pub fn is_real(&self) -> bool {
        self.is_real
    }

    /// Gives the keyboard to a part of the window.
    pub fn give(&mut self, part: HWND) {
        self.part = None;
        let _ = unsafe { SetFocus(Some(part)) };
        self.lie_down();
    }

    /// The part of the window that has the keyboard now.
    pub fn target(&self) -> HWND {
        self.part.or_else(|| focus_in(self.thread).filter(|window| window::root(*window) == window::root(self.top))).unwrap_or(self.top)
    }

    /// Real keys go wherever the keyboard is, so the window has to be in front for every single one.
    fn must_be_in_front(&self) -> Outcome<()> {
        let is_in_front = window::front().is_some_and(|front| front == self.top || thread_of(front) == self.thread && window::is_over(front, self.top));
        if is_in_front { Ok(()) } else { Err(Trouble::new(Why::Changed, "The window is no longer in front.")) }
    }

    pub fn press(&mut self, key: &Key) -> Outcome<()> {
        if self.is_real {
            self.must_be_in_front()?;
            press_for_real(key)?;
            return (self.pause)(20);
        }
        // The next part is the one after that which has the keyboard, so now it has to be true.
        if let Some(part) = self.part.filter(|_| key.code == key::TAB) {
            self.give(part);
        }
        let mut before = [0u8; 256];
        let is_known = unsafe { GetKeyboardState(&mut before) }.is_ok();
        let mut now = [0u8; 256];
        held_keys(key.flags).for_each(|held| now[held.0 as usize] = 0x80);
        let _ = unsafe { SetKeyboardState(&now) };
        let alt = key.flags.alt && !key.flags.ctrl;
        let (down, up) = if alt { (WM_SYSKEYDOWN, WM_SYSKEYUP) } else { (WM_KEYDOWN, WM_KEYUP) };
        let about = 1 | i32::from(scan(key.code)) << 16 | i32::from(is_extended(key.code)) << 24 | i32::from(alt) << 29;
        let window = self.target();
        post(window, down, key.code as usize, LPARAM(about as isize));
        sleep(Duration::from_millis(8));
        post(window, up, key.code as usize, LPARAM((about | 0x3 << 30) as isize));
        // The app looks at Control and Shift only when it comes to the key.
        for _ in 0..5 {
            sleep(Duration::from_millis(5));
            // Answered as soon as the app looks for its next message, so once for every one before it.
            ask(window, WM_NULL, 0, 0);
        }
        if is_known {
            let _ = unsafe { SetKeyboardState(&before) };
        }
        (self.pause)(4)
    }

    /// One letter at a time. `moved` is called whenever another field may be in use.
    pub fn write(&mut self, text: &str, field: Field, moved: &dyn Fn(&Keyboard) -> Outcome<()>) -> Outcome<()> {
        let text = if field == Field::Page { text.replace('\t', "    ") } else { text.to_owned() };
        for letter in text.chars() {
            match letter {
                '\t' => {
                    self.press(&Key::plain(key::TAB))?;
                    moved(self)?;
                }
                '\n' => {
                    let shift = field == Field::Page;
                    self.press(&Key { flags: Flags { shift, ..Flags::default() }, ..Key::plain(key::RETURN) })?;
                    moved(self)?;
                }
                _ => {
                    let mut units = [0u16; 2];
                    for unit in letter.encode_utf16(&mut units) {
                        if self.is_real {
                            self.must_be_in_front()?;
                            let flags = [KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP];
                            if !send(&flags.map(|flags| real_key(VIRTUAL_KEY(0), *unit, flags))) {
                                return Err(blocked());
                            }
                        } else {
                            post(self.target(), WM_CHAR, *unit as usize, LPARAM(1));
                        }
                    }
                    (self.pause)(6)?;
                }
            }
        }
        Ok(())
    }
}

impl Drop for Keyboard<'_> {
    fn drop(&mut self) {
        if !self.is_joined {
            return;
        }
        unsafe {
            // If the person went to this app in the meantime, it really is in use now and has to stay so.
            if window::front().is_none_or(|front| thread_of(front) != self.thread) {
                match self.before.focus.filter(|focus| window::is_there(*focus)) {
                    Some(focus) if self.focus_moved() => _ = SetFocus(Some(focus)),
                    Some(_) => {}
                    // The title must not look as if the window was in use.
                    None => _ = ask(self.top, WM_NCACTIVATE, 0, 0),
                }
                self.lie_down();
            }
            let _ = AttachThreadInput(GetCurrentThreadId(), self.thread, false);
            let _ = LockSetForegroundWindow(LSFW_UNLOCK);
        }
    }
}
