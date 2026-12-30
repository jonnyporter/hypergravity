//! One press of a key, such as `ctrl+shift+s` or `return`.
//!
//! The helper and the models speak of `cmd` on every system. Here that is the Control key, and the few commands whose keys
//! have another place on Windows are pressed there.

use crate::trouble::{Outcome, Trouble};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Hash)]
pub struct Flags {
    pub ctrl: bool,
    pub shift: bool,
    pub alt: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Key {
    /// The number that Windows has for the key.
    pub code: u16,
    pub flags: Flags,
    /// The letter, for finding the command in the menus that has this key.
    pub letter: Option<char>,
    /// Shift is there only because this keyboard needs it for the letter, as for the plus.
    pub is_shift_of_keyboard: bool,
}

pub const BACK: u16 = 0x08;
pub const TAB: u16 = 0x09;
pub const RETURN: u16 = 0x0d;
pub const ESCAPE: u16 = 0x1b;
pub const SPACE: u16 = 0x20;
pub const PAGE_UP: u16 = 0x21;
pub const PAGE_DOWN: u16 = 0x22;
pub const END: u16 = 0x23;
pub const HOME: u16 = 0x24;
pub const LEFT: u16 = 0x25;
pub const UP: u16 = 0x26;
pub const RIGHT: u16 = 0x27;
pub const DOWN: u16 = 0x28;
pub const INSERT: u16 = 0x2d;
pub const DELETE: u16 = 0x2e;
pub const WINDOWS: u16 = 0x5b;
pub const F1: u16 = 0x70;
pub const F4: u16 = 0x73;
pub const F12: u16 = 0x7b;

const MOVES: [u16; 9] = [TAB, UP, DOWN, LEFT, RIGHT, HOME, END, PAGE_UP, PAGE_DOWN];

const NAMED: [(&str, u16); 18] = [
    ("return", RETURN), ("enter", RETURN), ("tab", TAB), ("space", SPACE), ("escape", ESCAPE), ("esc", ESCAPE), ("delete", BACK),
    ("backspace", BACK), ("forwarddelete", DELETE), ("insert", INSERT), ("up", UP), ("down", DOWN), ("left", LEFT), ("right", RIGHT),
    ("home", HOME), ("end", END), ("pageup", PAGE_UP), ("pagedown", PAGE_DOWN),
];

/// Where a letter is on the keyboard in use, and whether it needs Shift there.
pub type Layout<'a> = &'a dyn Fn(char) -> Option<(u16, bool)>;

impl Key {
    pub fn plain(code: u16) -> Key {
        Key { code, flags: Flags::default(), letter: None, is_shift_of_keyboard: false }
    }

    fn with(code: u16, flags: Flags) -> Key {
        Key { flags, ..Key::plain(code) }
    }

    pub fn has_command(&self) -> bool {
        self.flags.ctrl
    }

    /// Goes somewhere else, and decides nothing. With Alt an arrow leaves the page.
    pub fn is_move(&self) -> bool {
        self.letter.is_none() && !self.flags.ctrl && !self.flags.alt && MOVES.contains(&self.code)
    }

    pub fn is_delete(&self) -> bool {
        self.letter.is_none() && !self.flags.ctrl && !self.flags.alt && [BACK, DELETE].contains(&self.code)
    }

    /// F1 to F12.
    pub fn is_function(&self) -> bool {
        self.letter.is_none() && (F1..=F12).contains(&self.code)
    }

    /// Copy, Cut and Paste, also by their old keys.
    pub fn uses_clipboard(&self) -> bool {
        self.flags.ctrl && matches!(self.letter, Some('c' | 'x' | 'v'))
            || self.code == INSERT && (self.flags.ctrl || self.flags.shift)
            || self.code == DELETE && self.flags.shift
    }

    /// A command for the text with the keyboard: also what an app has in a menu for it looks only there.
    pub fn is_for_text(&self) -> bool {
        self.uses_clipboard() || self.flags.ctrl && !self.flags.alt && matches!(self.letter, Some('a' | 'z' | 'y'))
    }

    /// Several presses, with a space between them.
    pub fn list(text: &str, layout: Layout) -> Outcome<Vec<Key>> {
        let words: Vec<&str> = text.split(' ').filter(|word| !word.is_empty()).collect();
        if words.is_empty() || words.len() > 50 {
            return Err(Trouble::unclear("Say which keys, for example: ctrl+s, or: down down return."));
        }
        words.into_iter().map(|word| Key::named(word, layout)).collect()
    }

    pub fn named(name: &str, layout: Layout) -> Outcome<Key> {
        let key = Key::read(name, layout)?;
        if key.belongs_to_system() {
            return Err(Trouble::unclear(format!("{name} belongs to the system, and does nothing in this window.")));
        }
        Ok(key)
    }

    /// What the person presses on their phone. Theirs are also the keys that belong to the system.
    pub fn of_owner(name: &str, layout: Layout) -> Outcome<Key> {
        match name.to_lowercase().as_str() {
            "cmd+tab" => Key::read("alt+tab", layout),
            "cmd+shift+tab" => Key::read("alt+shift+tab", layout),
            // There a Mac searches, as Windows does in its start menu.
            "cmd+space" => Ok(Key::plain(WINDOWS)),
            _ => Key::read(name, layout),
        }
    }

    /// No program may press these three together. Windows keeps them for the person at the keyboard.
    pub fn is_secure_attention(&self) -> bool {
        self.flags.ctrl && self.flags.alt && self.code == DELETE
    }

    fn read(name: &str, layout: Layout) -> Outcome<Key> {
        let no = |name: &str| Trouble::unclear(format!("There is no key {name}."));
        let lower = name.to_lowercase();
        // The plus key itself.
        let (modifiers, last) = match lower.strip_suffix("++") {
            _ if lower == "+" => (None, "+"),
            Some(modifiers) => (Some(modifiers), "+"),
            None => lower.rsplit_once('+').map_or((None, lower.as_str()), |(modifiers, last)| (Some(modifiers), last)),
        };
        if last.is_empty() {
            return Err(no(name));
        }
        let (mut flags, mut is_mac) = (Flags::default(), false);
        for part in modifiers.into_iter().flat_map(|modifiers| modifiers.split('+')) {
            match part {
                "cmd" | "command" | "meta" => (flags.ctrl, is_mac) = (true, true),
                "ctrl" | "control" => flags.ctrl = true,
                "shift" => flags.shift = true,
                "alt" | "option" | "opt" => flags.alt = true,
                "win" | "windows" | "super" => return Err(Trouble::unclear("The Windows key is for the person.")),
                _ => return Err(no(part)),
            }
        }
        if is_mac {
            if let Some(key) = Key::elsewhere(last, flags) {
                return Ok(key);
            }
        }
        let code = NAMED.iter().find(|(name, _)| *name == last).map(|(_, code)| *code).or_else(|| function(last));
        match (code, single(last)) {
            (Some(code), _) => Ok(Key::with(code, flags)),
            (None, Some(letter)) => {
                // Without a place for it any other key would be pressed, and with Control that can be the one that closes.
                let Some((code, needs_shift)) = layout(letter) else {
                    return Err(Trouble::unclear(format!("This keyboard has no key {letter}.")));
                };
                let is_shift_of_keyboard = needs_shift && !flags.shift;
                Ok(Key { code, flags: Flags { shift: flags.shift || needs_shift, ..flags }, letter: Some(letter), is_shift_of_keyboard })
            }
            _ => Err(no(last)),
        }
    }

    /// Commands that everybody knows, whose keys are other ones on Windows.
    fn elsewhere(last: &str, flags: Flags) -> Option<Key> {
        let (ctrl, shift, alt) = (Flags { ctrl: true, ..Flags::default() }, flags.shift, Flags { alt: true, ..Flags::default() });
        if flags.alt {
            return None;
        }
        let moving = |flags: Flags| Flags { shift, ..flags };
        Some(match (last, shift) {
            ("[", false) => Key::with(LEFT, alt),
            ("]", false) => Key::with(RIGHT, alt),
            ("q", false) => Key::with(F4, alt),
            ("z", true) => Key { letter: Some('y'), ..Key::with(u16::from(b'Y'), ctrl) },
            ("left", _) => Key::with(HOME, moving(Flags::default())),
            ("right", _) => Key::with(END, moving(Flags::default())),
            ("up", _) => Key::with(HOME, moving(ctrl)),
            ("down", _) => Key::with(END, moving(ctrl)),
            _ => return None,
        })
    }

    /// Keys that reach the system whatever window is in front: another app, the start menu, the task manager.
    fn belongs_to_system(&self) -> bool {
        self.flags.alt && [TAB, ESCAPE].contains(&self.code) || self.flags.ctrl && self.code == ESCAPE || self.is_secure_attention()
    }

    /// The key as it is written in menus, such as `Ctrl+Shift+S` or `Strg+Umschalt+S`.
    pub fn written(text: &str) -> Option<Key> {
        let text = text.trim().to_lowercase();
        let (modifiers, last) = if text.ends_with("++") { (&text[..text.len() - 2], "+") } else { text.rsplit_once('+').unwrap_or(("", &text)) };
        let mut flags = Flags::default();
        for part in modifiers.split('+').map(str::trim).filter(|part| !part.is_empty()) {
            match part {
                "ctrl" | "strg" | "control" | "ctl" => flags.ctrl = true,
                "shift" | "umschalt" | "maj" | "mayús" | "maiusc" => flags.shift = true,
                "alt" => flags.alt = true,
                _ => return None,
            }
        }
        let last = last.trim();
        let code = match last {
            "del" | "delete" | "entf" | "suppr" | "supr" | "canc" => Some(DELETE),
            "backspace" | "bksp" | "rück" => Some(BACK),
            "enter" | "return" | "eingabe" | "entrée" | "intro" | "invio" => Some(RETURN),
            "ins" | "insert" | "einfg" => Some(INSERT),
            "esc" | "escape" => Some(ESCAPE),
            "space" | "leertaste" => Some(SPACE),
            "home" | "pos1" => Some(HOME),
            "end" | "ende" => Some(END),
            "pgup" | "page up" => Some(PAGE_UP),
            "pgdn" | "page down" => Some(PAGE_DOWN),
            "left" | "left arrow" => Some(LEFT),
            "right" | "right arrow" => Some(RIGHT),
            "up" | "up arrow" => Some(UP),
            "down" | "down arrow" => Some(DOWN),
            "tab" => Some(TAB),
            _ => function(last),
        };
        match (code, single(last)) {
            (Some(code), _) => Some(Key::with(code, flags)),
            (None, Some(letter)) => Some(Key { letter: Some(letter), ..Key::with(0, flags) }),
            _ => None,
        }
    }

    /// Whether this press is the one that a menu has written beside a command.
    pub fn is_same_as(&self, written: &Key) -> bool {
        let shift = self.flags.shift && !self.is_shift_of_keyboard;
        let flags = Flags { shift, ..self.flags };
        (flags == written.flags || self.flags == written.flags)
            && match (self.letter, written.letter) {
                (Some(one), Some(other)) => one == other,
                (None, None) => self.code == written.code,
                _ => false,
            }
    }

    /// As the helper and the models write it.
    pub fn spelled(&self) -> Option<String> {
        let last = match self.letter {
            Some(letter) => letter.to_string(),
            None if self.is_function() => format!("f{}", self.code - F1 + 1),
            None => NAMED.iter().find(|(_, code)| *code == self.code)?.0.to_owned(),
        };
        let names = [(self.flags.ctrl, "ctrl+"), (self.flags.alt, "alt+"), (self.flags.shift, "shift+")];
        Some(names.iter().filter(|(is_held, _)| *is_held).map(|(_, name)| *name).collect::<String>() + &last)
    }
}

fn function(name: &str) -> Option<u16> {
    let number: u16 = name.strip_prefix('f')?.parse().ok()?;
    (1..=12).contains(&number).then_some(F1 + number - 1)
}

fn single(name: &str) -> Option<char> {
    let mut letters = name.chars();
    letters.next().filter(|_| letters.next().is_none())
}

/// Where letters are on a keyboard that has them in the usual places. Good enough for commands, whose keys keep the names
/// of their letters.
pub fn usual_place(letter: char) -> Option<(u16, bool)> {
    letter.is_ascii_alphanumeric().then(|| (letter.to_ascii_uppercase() as u16, false))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A keyboard as in the United States, as far as these tests need it.
    fn place(letter: char) -> Option<(u16, bool)> {
        match letter {
            '+' => Some((0xbb, true)),
            '=' => Some((0xbb, false)),
            '-' => Some((0xbd, false)),
            '[' => Some((0xdb, false)),
            _ => usual_place(letter),
        }
    }

    fn key(name: &str) -> Key {
        Key::named(name, &place).unwrap()
    }

    const CTRL: Flags = Flags { ctrl: true, shift: false, alt: false };
    const ALT: Flags = Flags { ctrl: false, shift: false, alt: true };

    #[test]
    fn reads_keys() {
        for name in ["cmd+shift+s", "ctrl+shift+s", "Control+Shift+S"] {
            let save = key(name);
            assert_eq!(save.flags, Flags { shift: true, ..CTRL });
            assert_eq!(save.letter, Some('s'));
            assert!(save.has_command());
        }
        assert_eq!(key("Return"), Key::plain(RETURN));
        let codes: Vec<u16> = Key::list("down  down return", &place).unwrap().iter().map(|key| key.code).collect();
        assert_eq!(codes, [DOWN, DOWN, RETURN]);
    }

    #[test]
    fn the_plus_key_is_a_key() {
        for name in ["cmd++", "+"] {
            let plus = key(name);
            assert_eq!(plus.letter, Some('+'));
            assert!(plus.flags.shift && plus.is_shift_of_keyboard);
        }
        assert!(key("ctrl++").flags.ctrl);
    }

    #[test]
    fn knows_function_keys() {
        for number in 1..=12 {
            assert!(key(&format!("f{number}")).is_function());
        }
        for name in ["f", "forwarddelete", "return"] {
            assert!(!key(name).is_function());
        }
    }

    #[test]
    fn refuses() {
        for name in ["", "cmd+", "hyper+s", "nothing", "cmd+nothing", "cmd+я", "win+r", "+s", "alt+tab", "ctrl+escape", "ctrl+shift+escape", "ctrl+alt+forwarddelete"] {
            assert!(Key::list(name, &place).is_err(), "{name}");
        }
    }

    #[test]
    fn knows_what_only_moves() {
        for name in ["down", "tab", "shift+tab", "shift+left", "pagedown", "end"] {
            assert!(key(name).is_move(), "{name}");
        }
        for name in ["d", "f5", "return", "cmd+down", "ctrl+a", "delete", "space", "escape", "alt+left"] {
            assert!(!key(name).is_move(), "{name}");
        }
    }

    /// The server sends the keys of a Mac for these.
    #[test]
    fn commands_of_a_mac_have_the_keys_of_windows() {
        assert_eq!(key("cmd+["), Key::with(LEFT, ALT));
        assert_eq!(key("cmd+]"), Key::with(RIGHT, ALT));
        assert_eq!((key("cmd+shift+z").letter, key("cmd+shift+z").flags), (Some('y'), CTRL));
        assert_eq!(key("cmd+q"), Key::with(F4, ALT));
        assert_eq!(key("cmd+down"), Key::with(END, CTRL));
        // Whoever says Control means it.
        assert_eq!((key("ctrl+shift+z").letter, key("ctrl+[").flags), (Some('z'), CTRL));
    }

    #[test]
    fn the_clipboard_has_more_than_one_key() {
        for name in ["cmd+c", "ctrl+x", "ctrl+v", "ctrl+shift+v", "shift+insert", "ctrl+insert", "shift+forwarddelete"] {
            assert!(key(name).uses_clipboard(), "{name}");
        }
        for name in ["c", "ctrl+a", "shift+delete", "forwarddelete", "insert"] {
            assert!(!key(name).uses_clipboard(), "{name}");
        }
    }

    #[test]
    fn finds_the_key_that_a_menu_shows() {
        for (written, pressed) in [
            ("Ctrl+S", "cmd+s"), ("Strg+Umschalt+S", "ctrl+shift+s"), ("Ctrl++", "ctrl++"), ("Del", "forwarddelete"), ("F5", "f5"), ("Alt+F4", "cmd+q"),
            ("Ctrl+Enter", "cmd+return"), ("Shift+F10", "shift+f10"),
        ] {
            assert!(key(pressed).is_same_as(&Key::written(written).unwrap()), "{written}");
        }
        assert!(!key("ctrl+s").is_same_as(&Key::written("Ctrl+Shift+S").unwrap()));
        assert!(Key::written("Double click").is_none());
        assert_eq!(Key::written("Ctrl+Shift+S").unwrap().spelled().as_deref(), Some("ctrl+shift+s"));
        assert_eq!(Key::written("F5").unwrap().spelled().as_deref(), Some("f5"));
    }
}
