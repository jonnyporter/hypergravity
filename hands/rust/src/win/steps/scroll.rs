//! Scrolling, and bringing something into sight.

use super::{gone, outside, Step};
use crate::win::controls;
use crate::win::input;
use crate::win::uia::{uia, Facts};
use crate::win::window;
use crate::element::Element;
use crate::geometry::Rect;
use crate::question::Target;
use crate::reading::Found;
use crate::trouble::{Outcome, Trouble};

impl Step<'_> {
    pub fn scroll(&mut self) -> Outcome<&'static str> {
        let question = self.question;
        self.begin(false)?;
        let word = match &question.to {
            Some(Target::Thing(number)) => {
                let thing = self.desk.thing(Some(*number), &self.view, None, true)?;
                return self.reveal(&thing);
            }
            Some(Target::Word(word)) => word.as_str(),
            None => "down",
            Some(Target::Place(_)) => return Err(Trouble::unclear("Say up, down, left, right, top, bottom or a thing.")),
        };
        if !["up", "down", "left", "right", "top", "bottom"].contains(&word) {
            return Err(Trouble::unclear("Say up, down, left, right, top or bottom."));
        }
        let pages = question.pages.filter(|pages| pages.is_finite()).unwrap_or(1.0).clamp(0.1, 20.0);
        let is_across = ["left", "right"].contains(&word);
        let thing = match question.thing {
            Some(_) => Some(self.desk.thing(question.thing, &self.view, None, false)?),
            None => None,
        };
        let own = thing.as_ref().and_then(|thing| scroll_area(&thing.element, is_across));
        let area = own.or_else(|| self.view.scroller.as_ref().and_then(|scroller| uia().read(&scroller.element).ok()));
        let Some(area) = area else {
            // Nothing says that it scrolls. A drawing or a page may still do so.
            let frame = thing.as_ref().map(|thing| thing.seen).filter(|seen| seen.is_seen()).unwrap_or(self.view.top_frame);
            return self.wheel(word, pages, frame);
        };
        match controls::scroll(&area, word, pages) {
            controls::Scrolled::AtTheEnd => return Ok("nothing"),
            controls::Scrolled::From(before) => {
                // Pages move only a moment later.
                if self.wait(240, || controls::position(&area, is_across) != Some(before))? {
                    return Ok("value");
                }
            }
            controls::Scrolled::Unknown => {}
        }
        self.wheel(word, if word == "top" || word == "bottom" { 20.0 } else { pages }, area.frame.intersection(self.view.top_frame))
    }

    /// Brings something into sight.
    pub fn reveal(&mut self, thing: &Found) -> Outcome<&'static str> {
        let element = thing.element.clone();
        let facts = uia().read(&element).map_err(|_| gone(self.question.thing))?;
        if facts.can_come_into_sight {
            return self.perform(move || element.show());
        }
        let no = || Trouble::impossible(format!("{} \"{}\" can't be scrolled to.", thing.role, thing.name));
        let area = scroll_area(&thing.element, false).ok_or_else(no)?;
        let (Some((_, now)), Some((_, view))) = (area.element.scrolled(), area.element.scroll_view()) else { return Err(no()) };
        if view >= 100.0 || now < 0.0 || area.frame.height <= 0.0 {
            return Err(no());
        }
        // Into the middle, so that its neighbors are visible too.
        let whole = area.frame.height * 100.0 / view;
        let from_top = facts.frame.middle().y - area.frame.y + now / 100.0 * (whole - area.frame.height);
        self.begin(false)?;
        area.element.scroll_to(None, Some((from_top - area.frame.height / 2.0) / (whole - area.frame.height) * 100.0));
        Ok("value")
    }

    pub fn wheel(&mut self, word: &str, pages: f64, frame: Rect) -> Outcome<&'static str> {
        self.must_be_on_screen()?;
        let is_across = word == "left" || word == "right";
        let size = (if is_across { frame.width } else { frame.height }) * 0.9 * pages;
        let length = if ["up", "left", "top"].contains(&word) { size } else { -size };
        let point = frame.middle();
        let Some(part) = self.view.part_at(point) else { return Err(outside()) };
        let (watch, session) = (self.watch(), self.session);
        let pause = move |milliseconds| watch.pause(milliseconds, session);
        let (across, down) = if is_across { (length, 0.0) } else { (0.0, length) };
        input::wheel(part, point, across, down, window::unit(part), &pause)?;
        Ok("wheel")
    }
}

/// The next thing around it that can scroll this way.
fn scroll_area(element: &Element, is_across: bool) -> Option<Facts> {
    let first = uia().read(element).ok();
    std::iter::successors(first, |facts| uia().parent(&facts.element)).take(30).find(|facts| controls::position(facts, is_across).is_some())
}
