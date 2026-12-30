//! Keys, and lending an app the keyboard for them.

use super::press::press_by_name;
use super::{gone, off, secret, clipboard_trouble, Step};
use crate::win::desk::{is_in_front, sign_of, View};
use crate::win::input::Keyboard;
use crate::win::menus::{Item, Menus};
use crate::win::reader::is_secret;
use crate::win::uia::{uia, Facts};
use crate::win::window;
use crate::answer::{Meaning, Note, StepAnswer};
use crate::element::Element;
use crate::key::{self, Key};
use crate::reading::FIELDS;
use crate::secret::is_any_secret;
use crate::trouble::{Outcome, Trouble, Why};
use crate::watch::Way;
use windows::Win32::Foundation::HWND;
use windows::Win32::UI::Accessibility::*;

impl Step<'_> {
    pub fn list_of_keys(&self) -> Outcome<Vec<Key>> {
        let window = self.view.top;
        Key::list(self.question.keys.as_deref().unwrap_or(""), &|letter| self.desk.layout(letter, window))
    }

    pub fn keys(&mut self, answer: &mut StepAnswer) -> Outcome<()> {
        let question = self.question;
        let keys = self.list_of_keys()?;
        let Some(first) = keys.first().cloned() else { return Err(Trouble::unclear("Say which keys.")) };
        // What decides something comes alone, so that it is known before what it will do, as in: down down down.
        if keys.len() > 1 && !keys.iter().all(Key::is_move) && !(first.is_delete() && keys.iter().all(|key| *key == first)) {
            return Err(Trouble::unclear("Only keys that move come together, such as: down down tab. Send any other key alone, and look what it did."));
        }
        let mut focused = self.view.state.focused;
        let mut used: Option<Element> = None;
        if let Some(number) = question.thing {
            let thing = self.desk.thing(Some(number), &self.view, question.expect.as_ref(), false)?;
            if thing.is_secret {
                return Err(secret());
            }
            focused = Some(number);
            used = Some(thing.element);
        }
        let (meaning, item) = self.meaning(&first, focused, &self.view);
        answer.means = Some(meaning.clone());
        if question.only_says() {
            return Ok(());
        }
        if meaning.clipboard == Some(true) && question.clipboard != Some(true) {
            return Err(clipboard_trouble());
        }
        // What a key would press is pressed by its name, which works behind other windows.
        if let Some(button) = meaning.thing.filter(|_| meaning.what == "button").and_then(|number| self.view.found.get(&number)).cloned() {
            if button.has("disabled") {
                return Err(off(&button.name));
            }
            let facts = uia().read(&button.element).map_err(|_| gone(meaning.thing))?;
            answer.how = self.perform(move || press_by_name(&button.element, &facts))?.into();
            return Ok(());
        }
        // So is a command of a menu, unless it is one that works in the field with the keyboard.
        if let Some(item) = item.filter(|_| !first.is_for_text() && !is_in_front(self.view.window.handle)) {
            answer.how = "menu".into();
            if !item.entry.is_enabled {
                answer.notes.push(Note::Disabled);
                return self.begin(false);
            }
            self.perform(move || item.press())?;
            return self.pause(60);
        }
        let is_into_secret = focused.and_then(|number| self.view.found.get(&number)).is_some_and(|thing| thing.is_secret);
        if is_into_secret && !keys.iter().all(|key| [key::TAB, key::ESCAPE].contains(&key.code) || key.has_command()) {
            return Err(Trouble::new(Why::Secret, "A password field is in use. Passwords are for the person."));
        }
        answer.how = "keys".into();
        let used = match used {
            Some(element) => Some(uia().read(&element).map_err(|_| gone(question.thing))?),
            None => self.desk.focused(&self.view.window),
        };
        self.in_use(used, |step, keyboard| {
            step.begin(false)?;
            let start = keyboard.target();
            for key in &keys {
                keyboard.press(key)?;
            }
            if keys.last().is_some_and(|key| key.code == key::TAB) && start != step.view.top {
                step.wait(240, || keyboard.target() != start)?;
            }
            step.pause(60)
        })
    }

    /// What a key would do in this window, and the entry of a menu that does the same.
    pub fn meaning(&self, key: &Key, focused: Option<i64>, view: &View) -> (Meaning, Option<Item>) {
        let used = focused.and_then(|number| view.state.thing(number));
        let role = used.map_or("", |used| used.role.as_str());
        let about = |what: &str| (Meaning { thing: used.map(|used| used.n), name: used.map(|used| used.name.clone()), ..Meaning::of(what) }, None);
        let button = |number: i64| (Meaning { thing: Some(number), name: view.found.get(&number).map(|thing| thing.name.clone()), ..Meaning::of("button") }, None);
        if key.has_command() || key.flags.alt || key.is_function() {
            let sign = sign_of(key);
            let last = self.desk.memory().commands.get(&sign).cloned();
            if let Some((path, item)) = Menus::of(view.window.handle).and_then(|menus| menus.command(key, last.as_ref())) {
                self.desk.memory().commands.insert(sign, path.clone());
                let clipboard = item.entry.uses_clipboard().then_some(true);
                return (Meaning { name: Some(item.entry.title.clone()), path: Some(path), clipboard, ..Meaning::of("menu") }, Some(item));
            }
            // Most apps take these keys without a menu.
            return (Meaning { clipboard: key.uses_clipboard().then_some(true), ..Meaning::of("unknown") }, None);
        }
        let is_text = FIELDS.contains(&role);
        if key.letter.is_some() && key.code != key::SPACE {
            return about(if is_text { "text" } else { "unknown" });
        }
        match key.code {
            key::RETURN if role == "textarea" => about("text"),
            key::RETURN => match (used.filter(|_| ["button", "link"].contains(&role)), view.state.default) {
                (Some(used), _) => button(used.n),
                (None, Some(number)) => button(number),
                _ => about("unknown"),
            },
            key::ESCAPE => view.state.cancel.map_or((Meaning::of("move"), None), button),
            key::SPACE if is_text => about("text"),
            key::SPACE => match used.filter(|_| ["button", "link", "checkbox", "radio", "switch"].contains(&role)) {
                Some(used) => button(used.n),
                None => about("unknown"),
            },
            key::BACK | key::DELETE => about(if is_text { "text" } else { "unknown" }),
            _ => (Meaning::of("move"), None),
        }
    }

    /// The person has another window of this app in front. It stays in use, unless nobody was here for a while.
    pub fn must_be_free(&self) -> Outcome<()> {
        let is_theirs = window::front().is_some_and(|front| window::pid(front) == self.desk.pid && !self.view.ids().contains(&window::number(front)));
        if self.way == Way::Background && is_theirs && self.watch().senses.idle() <= 30.0 {
            return Err(Trouble::new(Why::Person, format!("The person uses {} right now.", self.desk.app.name)));
        }
        Ok(())
    }

    /// Does something for which the window has to have the keyboard inside its app, and leaves everything as it was.
    /// `used`: what the keys are meant for.
    pub fn in_use<T>(&mut self, used: Option<Facts>, work: impl FnOnce(&mut Self, &mut Keyboard) -> Outcome<T>) -> Outcome<T> {
        if self.way == Way::Live {
            self.require_front(&self.view)?;
            self.watch().check(self.session)?;
        }
        self.must_be_free()?;
        let (watch, session) = (self.watch(), self.session);
        let pause = move |milliseconds| watch.pause(milliseconds, session);
        let part = used.as_ref().and_then(|facts| self.part_of(facts));
        let mut keyboard = Keyboard::take(self.view.top, part, is_in_front(self.view.window.handle), &pause)?;
        if let Some(facts) = used.filter(|facts| facts.window == 0 || keyboard.is_real()) {
            self.give_keyboard(&facts, keyboard.is_real())?;
        }
        let result = work(self, &mut keyboard);
        if !keyboard.is_real() {
            // The next keys go on where these ended.
            if let Some(now) = self.focused_now(&keyboard).filter(|now| now.window != self.view.top.0 as isize) {
                self.desk.note_used(self.view.window.number, Some(now.element));
            }
        }
        result
    }

    /// Lets something have the keyboard inside its app. Without that a field would lose its text to another one.
    pub fn give_keyboard(&self, facts: &Facts, is_real: bool) -> Outcome<()> {
        let has_it = || uia().read(&facts.element).is_ok_and(|facts| facts.has_focus);
        if has_it() {
            return Ok(());
        }
        if is_real {
            facts.element.focus();
        } else {
            facts.element.focus_quietly();
        }
        let is_field = facts.kind == UIA_EditControlTypeId || facts.kind == UIA_DocumentControlTypeId;
        if self.wait(200, has_it)? || !is_field {
            return Ok(());
        }
        Err(Trouble::new(Why::Changed, "The field is no longer in use."))
    }

    /// The window of a part that gets its keys directly. A page or a window around it gets them through its app.
    pub fn part_of(&self, facts: &Facts) -> Option<HWND> {
        let own = HWND(facts.window as *mut _);
        (facts.window != 0 && facts.framework == "Win32" && !facts.class.starts_with("Chrome_") && own != self.view.top).then_some(own)
    }

    /// What has the keyboard right now, in front or behind.
    pub fn focused_now(&self, keyboard: &Keyboard) -> Option<Facts> {
        if keyboard.is_real() {
            return uia().focused();
        }
        let target = uia().of_window(keyboard.target()).ok()?;
        uia().focus_inside(&target.element).or(Some(target))
    }

    /// Whether the app has a field for a password in use right now.
    pub fn is_at_secret(&self, keyboard: &Keyboard) -> bool {
        self.focused_now(keyboard).is_some_and(|facts| facts.is_password || is_secret(&facts) || facts.kind == UIA_EditControlTypeId && is_any_secret(facts.words()))
    }
}
