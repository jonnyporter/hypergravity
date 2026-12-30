//! Dragging from one place to another.

use super::{outside, place_of, secret, Step};
use crate::win::desk::View;
use crate::win::input;
use crate::win::window;
use crate::geometry::Point;
use crate::question::Target;
use crate::reading::{is_pressable, Found};
use crate::stage::is_covered;
use crate::trouble::{Outcome, Trouble};

impl Step<'_> {
    pub fn drag(&mut self) -> Outcome<&'static str> {
        let question = self.question;
        self.must_be_on_screen()?;
        let middle = |view: &View, thing: &Found| if thing.is_secret { Err(secret()) } else { place_of(thing, view) };
        let dragged = match question.at {
            Some(_) => None,
            None => Some(self.desk.thing(question.thing, &self.view, question.expect.as_ref(), false)?),
        };
        let start = match (&dragged, question.place()) {
            (Some(thing), _) => middle(&self.view, thing)?,
            (None, Some(at)) => self.view.on_screen(at),
            (None, None) => return Err(Trouble::unclear("A place has two numbers.")),
        };
        let end = match &question.to {
            Some(Target::Thing(number)) => middle(&self.view, &self.desk.thing(Some(*number), &self.view, None, false)?)?,
            Some(Target::Place([x, y])) => self.view.on_screen(Point::new(*x, *y)),
            _ => return Err(Trouble::unclear("Say where to: a thing or a place.")),
        };
        if !self.view.top_frame.contains(start) || !self.view.top_frame.contains(end) {
            return Err(outside());
        }
        // Down and up again in one place, or inside one button, is a click.
        let is_click = dragged.as_ref().is_some_and(|thing| is_pressable(&thing.role) && thing.frame.contains(end));
        if start.distance(end) < 4.0 || is_click {
            return Err(Trouble::unclear("This ends where it begins. Use press."));
        }
        // Text is selected like this, and that stays inside its field.
        let holds_both = |thing: &Found| thing.is(&["textarea", "field"]) && !thing.is_secret && thing.frame.contains(start) && thing.frame.contains(end);
        let is_in_text = self.view.found.values().any(holds_both);
        if !is_in_text {
            if question.at.is_some() {
                self.must_be_nameless(start, &[])?;
            }
            // What it is dropped on decides what happens, such as a folder.
            if matches!(question.to, Some(Target::Place(_))) {
                self.must_be_nameless(end, &["row"])?;
            }
        }
        // Dragged files and rows land in whatever lies on top, also when it is another app.
        let senses = &self.watch().senses;
        let windows = senses.windows();
        let is_free = |step: i32| !is_covered(window::number(self.view.top), input::on_the_way(start, end, f64::from(step) / 20.0), &windows, |point| senses.app_at(point));
        if !(0..=20).all(is_free) {
            return Err(Trouble::impossible("Another window lies over the way. Dragging works only where nothing covers it."));
        }
        let (watch, session) = (self.watch(), self.session);
        let pause = move |milliseconds| watch.pause(milliseconds, session);
        if self.uses_real_pointer(start) {
            self.begin(false)?;
            input::drag_for_real(start, end, &pause)?;
            return Ok("drag");
        }
        // Without the real pointer Windows drops files and rows wherever the person has theirs.
        let is_drawing = |thing: &Found| thing.is(&["canvas", "slider", "group"]) && thing.frame.contains(start);
        let is_other = |thing: &Found| thing.is(&["row", "image", "text", "link", "heading"]) && thing.frame.contains(start);
        let stays_inside = is_in_text || self.view.found.values().any(is_drawing) && !self.view.found.values().any(is_other);
        if !stays_inside || !input::is_one_part(self.view.top, start, end) {
            return Err(Trouble::impossible("Windows drags this only with the real pointer. That works while Hypergravity has taken over the PC, not behind other windows."));
        }
        self.begin(false)?;
        let pointer = self.pointer();
        let follow = |point: Point| pointer.map_or(Ok(()), |pointer| pointer.drag(point, session));
        input::drag_inside(self.view.top, start, end, &follow, &pause)?;
        Ok("drag")
    }
}
