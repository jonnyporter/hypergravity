//! Pressing a thing by its name, or a place where nothing has one.

use super::{gone, off, outside, place_of, secret, Step};
use crate::win::controls;
use crate::win::desk::is_in_front;
use crate::win::input;
use crate::win::reader::{self, pressable};
use crate::win::uia::{uia, Facts};
use crate::win::window;
use crate::element::Element;
use crate::geometry::Point;
use crate::reading::FIELDS;
use crate::thing::Thing;
use crate::trouble::{Outcome, Trouble};
use crate::watch::Way;
use std::sync::mpsc::channel;
use std::time::Duration;
use windows::Win32::UI::Accessibility::*;

impl Step<'_> {
    pub fn press(&mut self) -> Outcome<&'static str> {
        let question = self.question;
        if question.at.is_some() {
            let Some(at) = question.place() else { return Err(Trouble::unclear("A place has two numbers.")) };
            return self.click(self.view.on_screen(at), question.times, false);
        }
        let thing = self.desk.thing(question.thing, &self.view, question.expect.as_ref(), false)?;
        if thing.is_secret {
            return Err(secret());
        }
        if thing.has("disabled") {
            return Err(off(&thing.name));
        }
        let is_twice = question.times == Some(2);
        let element = thing.element.clone();
        let facts = uia().read(&element).map_err(|_| gone(question.thing))?;
        match thing.role.as_str() {
            "popup" | "menu" => return Err(Trouble::unclear("Use choose, and say what to choose.")),
            "slider" | "stepper" => return Err(Trouble::unclear("Use write, and say the number.")),
            role if FIELDS.contains(&role) => {
                self.begin(false)?;
                self.use_field(&element);
                return Ok("value");
            }
            "row" if !is_twice => {
                self.begin(false)?;
                let row = element.clone();
                self.perform(move || row.select())?;
                if facts.selected.is_some() && self.wait(30, || element.is_selected())? {
                    self.desk.note_used(self.view.window.number, Some(element));
                    return Ok("value");
                }
                if facts.selected.is_none() && facts.can_invoke {
                    return self.perform(move || element.invoke());
                }
            }
            "row" if facts.can_invoke => return self.perform(move || element.invoke()),
            _ if !is_twice && can_press(&facts) => return self.perform(move || press_by_name(&element, &facts)),
            _ => {}
        }
        self.click(place_of(&thing, &self.view)?, question.times, true)
    }

    /// Puts the keyboard into a field. Behind other windows it is only noted, and used when keys go there.
    pub fn use_field(&self, element: &Element) {
        if is_in_front(self.view.window.handle) {
            element.focus();
        }
        self.desk.note_used(self.view.window.number, Some(element.clone()));
    }

    /// An app that asks something answers only when its question was answered. So nobody waits here for long. What it
    /// says about success is no use either: some report an error and did it, others the other way round.
    pub fn perform(&mut self, action: impl FnOnce() -> bool + Send + 'static) -> Outcome<&'static str> {
        self.begin(self.question.what == "keys")?;
        let (done, wait) = channel();
        std::thread::spawn(move || {
            action();
            let _ = done.send(());
        });
        let _ = wait.recv_timeout(Duration::from_millis(350));
        Ok("action")
    }

    /// A click at a place, for things that have no words.
    pub fn click(&mut self, point: Point, times: Option<i64>, is_named: bool) -> Outcome<&'static str> {
        let Some(part) = self.view.part_at(point) else { return Err(outside()) };
        self.must_be_on_screen()?;
        if !is_named {
            self.must_be_nameless(point, &[])?;
        }
        let times = if times == Some(2) { 2 } else { 1 };
        self.begin(false)?;
        self.must_be_free()?;
        let (watch, session) = (self.watch(), self.session);
        let pause = move |milliseconds| watch.pause(milliseconds, session);
        if self.uses_real_pointer(point) {
            input::click_for_real(point, times, &pause)?;
        } else {
            input::click(part, point, times, false, &pause)?;
        }
        Ok("click")
    }

    /// Whether the pointer of the person does the work. They gave the PC away, and the window lies free there.
    pub fn uses_real_pointer(&self, point: Point) -> bool {
        self.way == Way::Shortcut && is_in_front(self.view.window.handle) && window::app_at(point) == Some(self.desk.pid)
    }

    /// What has a number is used by its number. Using it by its place would get around the questions that belong to it.
    pub fn must_be_nameless(&self, point: Point, or_also: &[&str]) -> Outcome<()> {
        if self.view.secrets.iter().any(|place| place.contains(point)) {
            return Err(secret());
        }
        let silent = |role: &str| ["table", "list", "canvas", "group", "image", "text", "heading", "row"].contains(&role) && !or_also.contains(&role);
        let is_here = |thing: &&Thing| !silent(&thing.role) && self.view.found.get(&thing.n).is_some_and(|found| found.frame.contains(point));
        if let Some(thing) = self.view.state.things.iter().filter(is_here).min_by_key(|thing| thing.frame[2] * thing.frame[3]) {
            return Err(Trouble::unclear(format!("e{} {} \"{}\" is at this place. Use its number.", thing.n, thing.role, thing.name)));
        }
        if let Some(other) = self.control_at(point) {
            return Err(Trouble::unclear(format!("The {other} is at this place. Search for it, and use its number.")));
        }
        Ok(())
    }

    /// A control that has no number, because the window has too many things or because it belongs to the window itself.
    /// The window is asked and not the screen, where another one may lie over it.
    pub fn control_at(&self, point: Point) -> Option<String> {
        fn look(facts: &Facts, point: Point, visits: &mut usize) -> Option<String> {
            let inside = uia().inside(&facts.element).unwrap_or_default();
            for child in inside.iter().rev().filter(|child| child.frame.contains(point) && !child.is_offscreen) {
                *visits += 1;
                if *visits > 400 {
                    return None;
                }
                let is_field = child.kind == UIA_EditControlTypeId;
                let kind = if is_field { Some("field") } else { pressable(child) };
                if let Some(kind) = kind.filter(|kind| *kind != "progress") {
                    return Some(format!("{kind} \"{}\"", reader::own_name(child)));
                }
                if let Some(found) = look(child, point, visits) {
                    return Some(found);
                }
            }
            None
        }
        look(&uia().of_window(self.view.part_at(point)?).ok()?, point, &mut 0)
    }

    pub fn must_be_on_screen(&self) -> Outcome<()> {
        match self.view.away() {
            Some(away) => Err(Trouble::impossible(format!("The window is {away}. Only things with a number can be used in it."))),
            None => Ok(()),
        }
    }
}

fn can_press(facts: &Facts) -> bool {
    facts.can_invoke || facts.toggle.is_some() || facts.selected.is_some() || facts.expand.is_some_and(|state| state != 3)
}

pub fn press_by_name(element: &Element, facts: &Facts) -> bool {
    if facts.kind == UIA_TabItemControlTypeId || facts.kind == UIA_RadioButtonControlTypeId {
        return element.select() || element.invoke();
    }
    controls::push(facts)
        || element.invoke()
        || element.toggle()
        || element.select()
        || match facts.expand {
            Some(1 | 2) => element.collapse(),
            _ => element.expand(),
        }
}
