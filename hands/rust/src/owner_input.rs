//! What the person does on their phone, for the screen of their PC. Keys and clicks are complete. Only an active drag can
//! hold a button down.

use crate::geometry::{Point, Rect};
use crate::key::{Flags, Key, Layout};
use crate::screen::Failure;
use serde::Deserialize;

#[derive(Clone, Debug, Default, Deserialize)]
pub struct OwnerInput {
    pub kind: String,
    pub at: Option<Vec<f64>>,
    pub to: Option<Vec<f64>>,
    pub dy: Option<i64>,
    pub text: Option<String>,
    pub key: Option<String>,
    pub modifiers: Option<Vec<String>>,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Action {
    Tap { at: Point, is_right: bool, count: u32, flags: Flags },
    DragStart(Point),
    DragMove(Point),
    DragEnd(Point),
    Drag(Point, Point),
    /// In points, and up is positive.
    Scroll(Point, i32),
    Key(Key),
    Type(String),
}

impl OwnerInput {
    /// `bounds`: the screen that the phone shows.
    pub fn action(&self, bounds: Rect, layout: Layout) -> Result<Action, Failure> {
        let point = |pair: &Option<Vec<f64>>| match pair.as_deref() {
            Some([x, y]) if [x, y].iter().all(|side| (0.0..=1.0).contains(*side)) && bounds.width > 1.0 && bounds.height > 1.0 => {
                Ok(Point::new(bounds.x + x * (bounds.width - 1.0), bounds.y + y * (bounds.height - 1.0)))
            }
            _ => Err(Failure::Invalid),
        };
        let flags = self.flags()?;
        Ok(match self.kind.as_str() {
            "tap" | "right" | "double" => {
                Action::Tap { at: point(&self.at)?, is_right: self.kind == "right", count: if self.kind == "double" { 2 } else { 1 }, flags }
            }
            "dragStart" => Action::DragStart(point(&self.at)?),
            "dragMove" => Action::DragMove(point(&self.at)?),
            "dragEnd" => Action::DragEnd(point(&self.at)?),
            "drag" => Action::Drag(point(&self.at)?, point(&self.to)?),
            "scroll" => {
                let length = self.dy.filter(|dy| *dy != 0 && (-2_000..=2_000).contains(dy)).ok_or(Failure::Invalid)?;
                Action::Scroll(point(&self.at)?, length as i32)
            }
            "key" => {
                let name = self.key.as_deref().filter(|key| key.len() <= 64 && !key.contains(char::is_whitespace)).ok_or(Failure::Invalid)?;
                Action::Key(Key::of_owner(name, layout).map_err(|_| Failure::Invalid)?)
            }
            "text" => {
                let is_fine = |text: &&str| !text.is_empty() && text.chars().count() <= 64 && !text.contains(is_unprintable);
                Action::Type(self.text.as_deref().filter(is_fine).ok_or(Failure::Invalid)?.to_owned())
            }
            _ => return Err(Failure::Invalid),
        })
    }

    /// Held for one click alone. The Command key of the phone is the Control key here.
    fn flags(&self) -> Result<Flags, Failure> {
        let Some(modifiers) = &self.modifiers else { return Ok(Flags::default()) };
        let count = |name: &str| modifiers.iter().filter(|modifier| *modifier == name).count();
        let (control, shift) = (count("cmd"), count("shift"));
        let is_fine = ["tap", "right", "double"].contains(&self.kind.as_str()) && control <= 1 && shift <= 1 && control + shift == modifiers.len();
        if !is_fine || modifiers.is_empty() {
            return Err(Failure::Invalid);
        }
        Ok(Flags { ctrl: control == 1, shift: shift == 1, alt: false })
    }
}

/// Also what only begins a new line or a new paragraph.
fn is_unprintable(letter: char) -> bool {
    letter.is_control() || matches!(letter, '\u{2028}' | '\u{2029}')
}

/// Looks again before every eight letters where they go.
pub fn type_out(text: &str, mut check: impl FnMut() -> Result<(), Failure>, mut send: impl FnMut(char) -> Result<(), Failure>) -> Result<(), Failure> {
    for (index, letter) in text.chars().enumerate() {
        if index % 8 == 0 {
            check()?;
        }
        send(letter)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::key;
    use std::cell::RefCell;

    const AREA: Rect = Rect { x: 0.0, y: 0.0, width: 101.0, height: 51.0 };

    fn layout(letter: char) -> Option<(u16, bool)> {
        letter.is_ascii_alphanumeric().then(|| (letter.to_ascii_uppercase() as u16, false))
    }

    fn read(input: &OwnerInput) -> Result<Action, Failure> {
        input.action(AREA, &layout)
    }

    fn at(kind: &str, x: f64, y: f64) -> OwnerInput {
        OwnerInput { kind: kind.into(), at: Some(vec![x, y]), ..OwnerInput::default() }
    }

    fn held(kind: &str, modifiers: &[&str]) -> OwnerInput {
        OwnerInput { modifiers: Some(modifiers.iter().map(|name| name.to_string()).collect()), ..at(kind, 0.0, 0.0) }
    }

    fn key(name: &str) -> OwnerInput {
        OwnerInput { kind: "key".into(), key: Some(name.into()), ..OwnerInput::default() }
    }

    fn text(text: &str) -> OwnerInput {
        OwnerInput { kind: "text".into(), text: Some(text.into()), ..OwnerInput::default() }
    }

    #[test]
    fn stays_on_the_screen_that_is_shown() {
        let zero = Point::default();
        let both = Flags { ctrl: true, shift: true, alt: false };
        assert_eq!(read(&held("double", &["shift", "cmd"])), Ok(Action::Tap { at: zero, is_right: false, count: 2, flags: both }));
        assert_eq!(read(&at("tap", 0.0, 0.0)), Ok(Action::Tap { at: zero, is_right: false, count: 1, flags: Flags::default() }));
        let drag = OwnerInput { to: Some(vec![0.75, 0.5]), ..at("drag", 0.0, 0.0) };
        assert_eq!(read(&drag), Ok(Action::Drag(zero, Point::new(75.0, 25.0))));
        assert_eq!(read(&OwnerInput { dy: Some(-12), ..at("scroll", 0.0, 0.0) }), Ok(Action::Scroll(zero, -12)));
        assert_eq!(read(&text("hé")), Ok(Action::Type("hé".into())));
        assert_eq!(read(&key("shift+tab")), Ok(Action::Key(Key::named("shift+tab", &layout).unwrap())));
        // On a screen that lies beside another one.
        let beside = Rect::new(-101.0, 20.0, 101.0, 51.0);
        assert_eq!(at("dragMove", 1.0, 1.0).action(beside, &layout), Ok(Action::DragMove(Point::new(-1.0, 70.0))));
    }

    #[test]
    fn takes_nothing_else() {
        let wrong = [
            held("tap", &["cmd", "cmd"]),
            held("dragMove", &["shift"]),
            held("double", &["ctrl"]),
            held("tap", &[]),
            at("tap", -1.0, 0.0),
            OwnerInput { dy: Some(i64::MAX), ..at("scroll", 0.0, 0.0) },
            OwnerInput { dy: Some(0), ..at("scroll", 0.0, 0.0) },
            OwnerInput { to: Some(vec![0.0, f64::NAN]), ..at("drag", 1.0, 0.0) },
            key("return return"),
            key("nothing"),
            text("first\nsecond"),
            text(""),
            text(&"a".repeat(65)),
            OwnerInput { kind: "press".into(), ..OwnerInput::default() },
        ];
        for input in wrong {
            assert_eq!(read(&input), Err(Failure::Invalid), "{input:?}");
        }
    }

    #[test]
    fn the_person_may_press_what_belongs_to_the_system() {
        let press = |name: &str| match read(&key(name)) {
            Ok(Action::Key(key)) => (key.code, key.flags),
            other => panic!("{name}: {other:?}"),
        };
        let (alt, none) = (Flags { alt: true, ..Flags::default() }, Flags::default());
        assert_eq!(press("cmd+c"), (u16::from(b'C'), Flags { ctrl: true, ..none }));
        // Another app is chosen with other keys than on a Mac.
        assert_eq!(press("cmd+tab"), (key::TAB, alt));
        assert_eq!(press("cmd+shift+tab"), (key::TAB, Flags { shift: true, ..alt }));
        assert_eq!(press("cmd+space"), (0x5b, none));
        assert_eq!(press("opt+tab"), (key::TAB, alt));
        assert!(Key::named("alt+tab", &layout).is_err());
        let Ok(Action::Key(attention)) = read(&key("ctrl+opt+forwarddelete")) else { panic!("no key") };
        assert!(attention.is_secure_attention());
    }

    #[test]
    fn looks_before_each_eight_letters_and_stops_at_the_next_secure_field() {
        let (checked, sent) = (RefCell::new(Vec::new()), RefCell::new(String::new()));
        let text = "é".repeat(64);
        let length = || sent.borrow().chars().count();
        let send = |letter| {
            sent.borrow_mut().push(letter);
            Ok(())
        };
        let check = || {
            checked.borrow_mut().push(length());
            Ok(())
        };
        assert_eq!(type_out(&text, check, send), Ok(()));
        assert_eq!(*sent.borrow(), text);
        assert_eq!(*checked.borrow(), [0, 8, 16, 24, 32, 40, 48, 56]);
        sent.borrow_mut().clear();
        let refuses = || if length() == 8 { Err(Failure::Secure) } else { Ok(()) };
        assert_eq!(type_out(&text, refuses, send), Err(Failure::Secure));
        assert_eq!(length(), 8);
    }
}
