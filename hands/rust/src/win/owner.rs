//! What the person does on their phone, done here with the real pointer and real keys. It has a name of its own, so that no
//! agent takes it for its own work. Nothing goes into a password, to a question of Windows, or to an app that runs as
//! administrator.

use super::input::{button, held_keys, moved, place_of, real_key, send_as, whole_press, OWNER};
use super::machine::is_prompt;
use super::senses::{desktop, Desktop};
use super::uia::uia;
use super::viewing::main_screen;
use super::{apps, window};
use crate::geometry::Point;
use crate::key::Flags;
use crate::owner_input::{type_out, Action, OwnerInput};
use crate::screen::{Failure, Sink};
use crate::senses::Pid;
use std::time::Duration;
use windows::Win32::UI::Input::KeyboardAndMouse::*;

/// Up is positive on both systems. One notch of a wheel is about a hundred points.
const PER_POINT: f64 = 120.0 / 100.0;

#[derive(Default)]
pub struct OwnerEvents {
    /// Where a drag holds the button.
    held: Option<Point>,
}

/// `program`: the file name of the app, in lower case.
fn is_protected(program: Option<&str>, is_password: bool, is_out_of_reach: bool) -> bool {
    is_password || is_out_of_reach || program.is_some_and(is_prompt)
}

fn is_app_protected(pid: Pid) -> bool {
    is_protected(apps::program_of(pid).map(|path| apps::file_name(&path)).as_deref(), false, apps::is_out_of_reach(pid))
}

fn must_be_open() -> Result<(), Failure> {
    match desktop() {
        Desktop::Open => Ok(()),
        Desktop::Asking => Err(Failure::Secure),
        Desktop::Locked => Err(Failure::Locked),
    }
}

/// Looks before each input where it goes. What Windows does not know, such as a part of a drawing, is no reason to refuse.
fn check(targets: &[Point]) -> Result<(), Failure> {
    must_be_open()?;
    let front = window::front().map(window::pid);
    let is_in_password = || uia().focused().is_some_and(|facts| facts.is_password);
    let goes_wrong = |point: &Point| {
        uia().at(*point).is_some_and(|facts| facts.is_password) || window::app_at(*point).is_some_and(is_app_protected)
    };
    if front.is_some_and(is_app_protected) || is_in_password() || targets.iter().any(goes_wrong) {
        return Err(Failure::Secure);
    }
    // The other app may have taken a moment to answer.
    must_be_open()
}

/// Windows says only that nothing went through, not why.
fn send(inputs: Vec<INPUT>) -> Result<(), Failure> {
    if send_as(OWNER, inputs) {
        return Ok(());
    }
    must_be_open()?;
    Err(Failure::Secure)
}

fn holding(flags: Flags, is_down: bool) -> impl Iterator<Item = INPUT> {
    held_keys(flags).map(move |key| real_key(key, 0, if is_down { KEYBD_EVENT_FLAGS(0) } else { KEYEVENTF_KEYUP }))
}

fn click(at: Point, is_right: bool, flags: Flags) -> Vec<INPUT> {
    let (down, up) = button(is_right);
    let press = [moved(at, MOUSE_EVENT_FLAGS(0)), moved(at, down), moved(at, up)];
    holding(flags, true).chain(press).chain(holding(flags, false)).collect()
}

fn wheel(at: Point, points: i32) -> Vec<INPUT> {
    let mut turn = moved(at, MOUSEEVENTF_WHEEL);
    turn.Anonymous.mi = MOUSEINPUT { dx: 0, dy: 0, mouseData: (f64::from(points) * PER_POINT).round() as i32 as u32, dwFlags: MOUSEEVENTF_WHEEL, ..Default::default() };
    // What lies under the pointer is what turns.
    vec![moved(at, MOUSE_EVENT_FLAGS(0)), turn]
}

fn letter(letter: char) -> Vec<INPUT> {
    let mut units = [0u16; 2];
    let units = letter.encode_utf16(&mut units);
    units.iter().flat_map(|unit| [KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP].map(|flags| real_key(VIRTUAL_KEY(0), *unit, flags))).collect()
}

impl OwnerEvents {
    fn hold(&mut self, at: Point) -> Result<(), Failure> {
        let (down, _) = button(false);
        self.held = Some(at);
        send(vec![moved(at, MOUSE_EVENT_FLAGS(0)), moved(at, down)])
    }

    fn drag(&mut self, to: Point) -> Result<(), Failure> {
        match self.held {
            Some(held) if held != to => {
                self.held = Some(to);
                send(vec![moved(to, MOUSE_EVENT_FLAGS(0))])
            }
            _ => Ok(()),
        }
    }

    fn do_action(&mut self, action: Action) -> Result<(), Failure> {
        match action {
            Action::Tap { at, is_right, count, flags } => {
                check(&[at])?;
                for time in 0..count {
                    if time > 0 {
                        must_be_open()?;
                    }
                    send(click(at, is_right, flags))?;
                }
                Ok(())
            }
            Action::DragStart(at) => {
                check(&[at])?;
                self.hold(at)
            }
            Action::DragMove(at) | Action::DragEnd(at) => {
                check(&[at])?;
                self.drag(at)
            }
            Action::Drag(from, to) => {
                check(&[from, to])?;
                self.hold(from)?;
                let result = (1..=12).try_for_each(|step| {
                    must_be_open()?;
                    std::thread::sleep(Duration::from_millis(8));
                    self.drag(super::input::on_the_way(from, to, f64::from(step) / 12.0))
                });
                self.release();
                result
            }
            Action::Scroll(at, points) => {
                check(&[at])?;
                send(wheel(at, points))
            }
            // Windows takes these three only from the keyboard itself.
            Action::Key(key) if key.is_secure_attention() => Err(Failure::Secure),
            Action::Key(key) => {
                check(&[])?;
                send(whole_press(&key))
            }
            Action::Type(text) => type_out(&text, || check(&[]), |next| {
                must_be_open()?;
                send(letter(next))
            }),
        }
    }
}

/// Where the letters are on the keyboard of whatever is in front.
fn layout(letter: char) -> Option<(u16, bool)> {
    place_of(letter, window::front().map_or(0, window::thread_of))
}

impl Sink for OwnerEvents {
    fn perform(&mut self, input: &OwnerInput) -> Result<(), Failure> {
        let (screen, _) = main_screen().ok_or(Failure::Locked)?;
        self.do_action(input.action(screen, &layout)?)
    }

    fn release(&mut self) {
        if let Some(held) = self.held.take() {
            let (_, up) = button(false);
            send_as(OWNER, vec![moved(held, up)]);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::key::{self, Key};

    #[test]
    fn unknown_targets_are_allowed_unless_something_else_protects_them() {
        assert!(!is_protected(None, false, false));
        assert!(!is_protected(Some("paint.exe"), false, false));
        assert!(is_protected(Some("chrome.exe"), true, false));
        assert!(is_protected(Some("taskmgr.exe"), false, true));
        for program in ["consent.exe", "credentialuibroker.exe", "coreauthenticationui.exe"] {
            assert!(is_protected(Some(program), false, false), "{program}");
        }
    }

    fn mouse(input: &INPUT) -> MOUSEINPUT {
        assert_eq!(input.r#type, INPUT_MOUSE);
        unsafe { input.Anonymous.mi }
    }

    fn keys(input: &INPUT) -> (u16, u16, bool) {
        assert_eq!(input.r#type, INPUT_KEYBOARD);
        let key = unsafe { input.Anonymous.ki };
        (key.wVk.0, key.wScan, key.dwFlags.contains(KEYEVENTF_KEYUP))
    }

    #[test]
    fn whatever_goes_down_comes_up_again() {
        let both = Flags { ctrl: true, shift: true, alt: false };
        let inputs = click(Point::new(10.0, 10.0), false, both);
        let held: Vec<_> = [0, 1, 5, 6].iter().map(|index| keys(&inputs[*index])).map(|(key, _, is_up)| (key, is_up)).collect();
        assert_eq!(held, [(0x11, false), (0x10, false), (0x11, true), (0x10, true)]);
        let (down, up) = button(false);
        assert!(mouse(&inputs[3]).dwFlags.contains(down) && mouse(&inputs[4]).dwFlags.contains(up));
        // A letter that needs two units.
        let units: Vec<_> = letter('\u{1f600}').iter().map(keys).collect();
        assert_eq!(units, [(0, 0xd83d, false), (0, 0xd83d, true), (0, 0xde00, false), (0, 0xde00, true)]);
        let press: Vec<_> = whole_press(&Key { flags: Flags { alt: true, ..Flags::default() }, ..Key::plain(key::TAB) }).iter().map(keys).map(|(key, _, is_up)| (key, is_up)).collect();
        assert_eq!(press, [(0x12, false), (key::TAB, false), (key::TAB, true), (0x12, true)]);
    }

    #[test]
    fn the_wheel_turns_where_the_finger_is() {
        let inputs = wheel(Point::new(10.0, 10.0), -50);
        assert!(mouse(&inputs[0]).dwFlags.contains(MOUSEEVENTF_MOVE));
        assert_eq!((mouse(&inputs[1]).dwFlags, mouse(&inputs[1]).mouseData as i32), (MOUSEEVENTF_WHEEL, -60));
    }
}
