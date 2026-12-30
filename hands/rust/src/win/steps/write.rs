//! Writing into fields, and setting what has a value.

use super::{gone, off, secret, Step};
use crate::win::controls;
use crate::win::desk::is_in_front;
use crate::win::input::{Field, Keyboard};
use crate::win::reader::{is_secret, plain};
use crate::win::uia::{uia, Facts};
use crate::win::window::ask;
use crate::answer::{Meaning, Note, StepAnswer};
use crate::element::Element;
use crate::key::{self, Key};
use crate::reading::{Found, FIELDS, POPOVER, TOOLBAR};
use crate::thing::Thing;
use crate::trouble::{Outcome, Trouble, Why};
use windows::core::HSTRING;
use windows::Win32::Foundation::HWND;

const EM_SETSEL: u32 = 0x00b1;
const EM_REPLACESEL: u32 = 0x00c2;

impl Step<'_> {
    pub fn write(&mut self, answer: &mut StepAnswer) -> Outcome<&'static str> {
        let question = self.question;
        let Some(given) = &question.text else { return Err(Trouble::unclear("Say what to write.")) };
        let text = plain(given);
        // As keys these would do something instead of writing it.
        let is_control = |letter: char| (letter < ' ' || letter == '\u{7f}' || ('\u{f700}'..='\u{f8ff}').contains(&letter)) && letter != '\n' && letter != '\t';
        if text.chars().any(is_control) {
            return Err(Trouble::unclear("There are characters in this text that nobody can write."));
        }
        let Some(number) = question.thing else { return self.type_text(&text, answer) };
        let thing = self.desk.thing(Some(number), &self.view, question.expect.as_ref(), false)?;
        if thing.is_secret {
            return Err(secret());
        }
        if thing.has("disabled") {
            return Err(off(&thing.name));
        }
        if thing.is(&["slider", "stepper"]) {
            return self.set(&text, &thing);
        }
        if !FIELDS.contains(&thing.role.as_str()) {
            return Err(Trouble::impossible(format!("Nothing can be written into this {}.", thing.role)));
        }
        self.fill(number, &thing, &text, answer)
    }

    pub fn fill(&mut self, number: i64, thing: &Found, text: &str, answer: &mut StepAnswer) -> Outcome<&'static str> {
        if thing.role != "textarea" && text.contains(['\n', '\t']) {
            return Err(Trouble::unclear(format!("Only one line fits into this {}.", thing.role)));
        }
        let element = thing.element.clone();
        let facts = uia().read(&element).map_err(|_| gone(Some(number)))?;
        if facts.is_password || is_secret(&facts) {
            return Err(secret());
        }
        let now = |facts: &Facts| whole_text(facts);
        let (old, is_more) = (now(&facts), self.question.how.as_deref() == Some("append"));
        let wanted = if is_more { format!("{old}{text}") } else { text.to_owned() };
        self.begin(false)?;
        let is_front = is_in_front(self.view.window.handle);
        self.use_field(&element);
        if is_front {
            self.wait(20, || uia().read(&element).is_ok_and(|facts| facts.has_focus))?;
        }
        let mut how = "text";
        if let Some(edit) = edit_of(&facts).filter(|_| !thing.is_web) {
            // In place of what is selected, as if it was typed. So the app learns of it like of any typing.
            let from = if is_more { isize::MAX as usize & 0x7fff_ffff } else { 0 };
            ask(edit, EM_SETSEL, from, if is_more { from as isize } else { -1 });
            let wide = HSTRING::from(text.replace('\n', "\r\n"));
            ask(edit, EM_REPLACESEL, 1, wide.as_ptr() as isize);
            self.wait(20, || now(&facts) != old || wanted == old)?;
        }
        if wanted != old && now(&facts) == old {
            how = "value";
            element.set_value(&if thing.is_web { wanted.clone() } else { wanted.replace('\n', "\r\n") });
            self.wait(40, || now(&facts) != old)?;
            element.go_to_end();
        }
        if wanted != old && now(&facts) == old {
            how = "keys";
            self.may_type()?;
            let (role, is_web) = (thing.role.clone(), thing.is_web);
            self.in_use(Some(facts.clone()), |step, keyboard| {
                if !is_more {
                    keyboard.press(&select_all())?;
                }
                step.type_into(keyboard, text, Field::of(&role, is_web), role == "textarea")
            })?;
        }
        self.deed.written = Some((number, wanted.clone()));
        self.leave(number, thing, &facts)?;
        // Some apps look at a text only after the field was left, and then take it back or write it in their own way.
        if !self.wait(40, || now(&facts) == wanted)? {
            answer.notes.push(Note::ChangedByApp);
        }
        // What is written into the large field of a page is mostly a message, and Return sends it only from there.
        if thing.is_web && thing.role == "textarea" {
            self.use_field(&element);
        }
        Ok(how)
    }

    /// Goes on to the next field, as with the Tab key. Many apps learn of a text only then.
    pub fn leave(&mut self, number: i64, thing: &Found, facts: &Facts) -> Outcome<()> {
        // In a toolbar it is an address or a search. It goes where Return sends it, and is lost when somebody leaves it.
        if !thing.is(&["field", "combobox", "date"]) || thing.is_web || thing.section.as_deref() == Some(TOOLBAR) {
            return Ok(());
        }
        let next = self.next_field(number, thing);
        if is_in_front(self.view.window.handle) {
            // The only one. Something else has the keyboard for a moment and gives it back. Nothing is pressed by that.
            if let Some(next) = next.or_else(|| self.next_thing(number, thing)) {
                next.focus();
                self.wait(20, || !uia().read(&thing.element).is_ok_and(|facts| facts.has_focus))?;
                if self.next_field(number, thing).is_none() {
                    thing.element.focus();
                }
            }
            return Ok(());
        }
        let Some(edit) = edit_of(facts) else { return Ok(()) };
        let next = next.or_else(|| self.next_thing(number, thing)).and_then(|next| uia().read(&next).ok()).map(|facts| HWND(facts.window as *mut _));
        self.in_use(None, |step, keyboard| {
            // The app sees somebody come and go again.
            keyboard.give(edit);
            step.pause(8)?;
            keyboard.give(next.filter(|next| !next.is_invalid()).unwrap_or(step.view.top));
            Ok(())
        })?;
        self.desk.note_used(self.view.window.number, Some(thing.element.clone()));
        Ok(())
    }

    pub fn next_field(&self, number: i64, thing: &Found) -> Option<Element> {
        self.neighbor(number, thing, &["field", "textarea", "combobox"])
    }

    pub fn next_thing(&self, number: i64, thing: &Found) -> Option<Element> {
        self.neighbor(number, thing, &["popup", "checkbox", "switch", "radio", "slider", "button", "table", "list"])
    }

    /// What comes next in the window, or else what comes right before. A popover is a window of its own.
    pub fn neighbor(&self, number: i64, thing: &Found, roles: &[&str]) -> Option<Element> {
        let things = &self.view.state.things;
        let place = things.iter().position(|other| other.n == number).unwrap_or(0);
        let is_popover = |section: &Option<String>| section.as_deref() == Some(POPOVER);
        let fits = |other: &&Thing| {
            let is_open = !other.is_web && !other.states.iter().any(|state| state == "disabled");
            roles.contains(&other.role.as_str()) && is_open && is_popover(&other.section) == is_popover(&thing.section)
        };
        let next = things.iter().skip(place + 1).find(fits).or_else(|| things[..place.min(things.len())].iter().rev().find(fits))?;
        self.view.found.get(&next.n).map(|found| found.element.clone())
    }

    /// Writes with keys into whatever the window has in use, for tables and drawings that have no fields.
    pub fn type_text(&mut self, text: &str, answer: &mut StepAnswer) -> Outcome<&'static str> {
        if text.chars().count() > 2_000 {
            return Err(Trouble::unclear("This is too long to type. Write it into a field."));
        }
        let state = &self.view.state;
        let used = state.focused.and_then(|number| state.thing(number)).cloned();
        let role = used.as_ref().map_or("", |used| used.role.as_str()).to_owned();
        // Outside of a text letters are keys, and an app may do anything with them.
        let what = if FIELDS.contains(&role.as_str()) { "text" } else { "unknown" };
        answer.means = Some(Meaning { thing: used.as_ref().map(|used| used.n), name: used.as_ref().map(|used| used.name.clone()), ..Meaning::of(what) });
        if self.question.only_says() {
            return Ok("nothing");
        }
        if role != "textarea" && text.contains(['\n', '\t']) {
            let meaning = self.meaning(&Key::plain(key::RETURN), state.focused, &self.view).0;
            if meaning.what == "button" {
                let name = meaning.name.unwrap_or_default();
                return Err(Trouble::unclear(format!("A new line would press \"{name}\" here. Send return alone.")));
            }
            if !self.view.secrets.is_empty() {
                return Err(Trouble::unclear("A tab or a new line could lead into a password here. Write into each field by its number."));
            }
        }
        self.may_type()?;
        let is_web = used.as_ref().is_some_and(|used| used.is_web);
        self.in_use(self.desk.focused(&self.view.window), |step, keyboard| {
            step.begin(false)?;
            step.type_into(keyboard, text, Field::of(&role, is_web), role == "textarea")
        })?;
        Ok("keys")
    }

    /// `must_stay`: in some apps a tab leaves a large field, and the rest of the text would end up in whatever comes next.
    pub fn type_into(&self, keyboard: &mut Keyboard, text: &str, field: Field, must_stay: bool) -> Outcome<()> {
        if self.is_at_secret(keyboard) {
            return Err(secret());
        }
        let place = if must_stay { self.focused_now(keyboard).map(|facts| facts.element) } else { None };
        let moved = |keyboard: &Keyboard| -> Outcome<()> {
            self.pause(30)?;
            // Tab and Return can lead anywhere, also to a field that is out of sight.
            if self.is_at_secret(keyboard) {
                return Err(Trouble::new(Why::Secret, "The next field is one for a password."));
            }
            if place.is_some() && self.focused_now(keyboard).map(|facts| facts.element) != place {
                return Err(Trouble::unclear("A tab leaves this field, so only the text before it was written. Write it without tabs."));
            }
            Ok(())
        };
        keyboard.write(text, field, &moved)
    }

    /// Whether keys may be sent now: not into a password.
    pub fn may_type(&self) -> Outcome<()> {
        if self.view.state.focused.and_then(|number| self.view.found.get(&number)).is_some_and(|thing| thing.is_secret) {
            return Err(Trouble::new(Why::Secret, "A password field is in use. Passwords are for the person."));
        }
        Ok(())
    }

    pub fn set(&mut self, text: &str, thing: &Found) -> Outcome<&'static str> {
        let Ok(wanted) = text.trim().replace(',', ".").parse::<f64>() else { return Err(Trouble::unclear("Write a number.")) };
        let element = thing.element.clone();
        let facts = uia().read(&element).map_err(|_| gone(self.question.thing))?;
        let now = || element.number().unwrap_or(f64::NAN);
        let last = now();
        self.begin(false)?;
        element.set_number(wanted);
        controls::tell_about_slider(&facts);
        if self.wait(40, || (now() - wanted).abs() < 0.001)? {
            return Ok("value");
        }
        // Some take only certain numbers, and then the nearest one is there now.
        if now() != last {
            return Ok("value");
        }
        Err(Trouble::impossible(format!("This {} takes no number. Press the keys up and down in it.", thing.role)))
    }
}

/// The window of a field that Windows itself, or something like it, draws.
fn edit_of(facts: &Facts) -> Option<HWND> {
    let class = facts.class.to_lowercase();
    let is_edit = class.contains("edit") && !class.contains("combo") && !class.contains("scintilla");
    (facts.window != 0 && facts.framework == "Win32" && is_edit).then_some(HWND(facts.window as *mut _))
}

fn whole_text(facts: &Facts) -> String {
    let given = if facts.has_text { facts.element.text(1_000_000) } else { None };
    plain(&given.or_else(|| facts.element.value()).unwrap_or_default())
}

fn select_all() -> Key {
    let (code, _) = key::usual_place('a').unwrap_or((0x41, false));
    Key { flags: key::Flags { ctrl: true, ..key::Flags::default() }, letter: Some('a'), ..Key::plain(code) }
}
