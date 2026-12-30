//! Reads one window: what is visible and of use, in the order in which a person would read it.

use super::uia::{uia, Facts, Silence};
use super::window::{self, ask};
use crate::element::Element;
use crate::geometry::Rect;
use crate::reading::{in_lines, short, Found, Reading, MAX_THINGS, POPOVER, TOOLBAR};
use crate::secret::{self, is_any_secret, is_secret_label, is_secret_value};
use crate::site::{self, MAX_TEXT};
use std::time::{Duration, Instant};
use windows::Win32::Foundation::HWND;
use windows::Win32::UI::Accessibility::*;
use windows::Win32::UI::WindowsAndMessaging::{CBS_DROPDOWNLIST, LB_GETCOUNT, LB_GETTOPINDEX, WM_GETTEXTLENGTH, WS_CHILD, WS_VSCROLL};

const LIST_COUNT: u32 = 0x1004;
const LIST_TOP: u32 = 0x1027;
const LIST_PAGE: u32 = 0x1028;
/// Shown by programs for people who can't see: the button that Return presses, a page that is not complete yet.
const DEFAULT: i32 = 0x100;
const BUSY: i32 = 0x800;

const MAX_ROWS: usize = 200;

#[derive(Clone, Default)]
struct Place {
    section: Option<String>,
    clip: Rect,
    row: Option<Element>,
    is_web: bool,
    site: Option<String>,
}

/// A page, or a part that may become one, that has not said yet what is in it. Browsers begin with that only when somebody
/// asks.
#[derive(Clone, Debug)]
pub struct Silent {
    pub element: Element,
    pub is_page: bool,
    pub frame: Rect,
}

/// What scrolls: by itself, or through the bar at the edge of its window.
#[derive(Clone, Debug)]
pub struct Scroller {
    pub element: Element,
    pub window: isize,
    pub frame: Rect,
    pub percent: Option<i64>,
}

pub struct Reader {
    pub reading: Reading,
    pub more: usize,
    /// The largest thing that scrolls, and how far down it is.
    pub scroller: Option<Scroller>,
    /// Whether the app did not answer everything in time.
    pub is_slow: bool,
    /// Whether there was more than anybody can read.
    pub is_too_much: bool,
    pub silent: Vec<Silent>,
    /// Whether a web page in it is not complete yet.
    pub is_loading: bool,
    /// What Return and Escape press.
    pub default: Option<Element>,
    pub cancel: Option<Element>,
    visits: usize,
    end: Instant,
    max_things: usize,
    max_visits: usize,
    /// Everything counts as seen in a window that lies nowhere on the screen.
    is_away: bool,
}

pub struct Part {
    pub window: HWND,
    pub frame: Rect,
    pub facts: Facts,
    pub inside: Vec<Facts>,
    /// It hangs over the window that is read.
    pub is_popover: bool,
}

impl Part {
    pub fn read(window: HWND, is_popover: bool) -> Result<Part, Silence> {
        let (facts, inside) = uia().window(window)?;
        Ok(Part { window, frame: window::frame(window), facts, inside, is_popover })
    }
}

impl Reader {
    /// Reads what is inside the parts of a window, as far as its frame shows it. `title` is known already and not worth a
    /// line. `is_whole`: everything, however much it is. A picture shows more than four hundred things too, and one of them
    /// may be a password.
    pub fn read(parts: Vec<Part>, title: &str, is_whole: bool, patience: Duration) -> Reader {
        let patience = if is_whole { patience.max(Duration::from_secs(3)) } else { patience };
        let (max_things, max_visits) = if is_whole { (usize::MAX, 12_000) } else { (MAX_THINGS, 4_000) };
        let mut reader = Reader {
            reading: Reading::default(),
            more: 0,
            scroller: None,
            is_slow: false,
            is_too_much: false,
            silent: Vec::new(),
            is_loading: false,
            default: None,
            cancel: None,
            visits: 0,
            end: Instant::now() + patience,
            max_things,
            max_visits,
            is_away: false,
        };
        let top = parts.first().map(|part| (part.frame, window::unit(part.window)));
        for part in parts {
            reader.is_away = window::is_minimised(part.window);
            reader.reading.unit = window::unit(part.window);
            let clip = if reader.is_away { Rect::new(-1e6, -1e6, 2e6, 2e6) } else { part.frame };
            let place = Place { section: part.is_popover.then(|| POPOVER.to_owned()), clip, ..Place::default() };
            reader.note_scroll(&part.facts);
            reader.walk_all(part.inside, &place);
        }
        if let Some((frame, unit)) = top {
            reader.reading.unit = unit;
            reader.reading.found.retain(|thing| thing.role != "text" || title.is_empty() || thing.name != title || thing.frame.bottom() >= frame.y + 60.0 * unit);
        }
        reader.reading.join_labels();
        reader.reading.drop_echoes();
        reader
    }

    pub fn is_complete(&self) -> bool {
        !self.is_slow && !self.is_too_much
    }

    fn may_go_on(&mut self) -> bool {
        if self.visits >= self.max_visits {
            self.is_too_much = true;
        } else if Instant::now() >= self.end {
            self.is_slow = true;
        } else {
            return true;
        }
        false
    }

    fn inside(&mut self, element: &Element) -> Vec<Facts> {
        self.note(|| uia().inside(element))
    }

    fn note(&mut self, ask: impl FnOnce() -> Result<Vec<Facts>, Silence>) -> Vec<Facts> {
        if !self.may_go_on() {
            return Vec::new();
        }
        ask().unwrap_or_else(|why| {
            self.is_slow |= why == Silence::Slow;
            Vec::new()
        })
    }

    /// Pages have their own order already.
    fn walk_all(&mut self, children: Vec<Facts>, place: &Place) {
        if place.is_web {
            return children.into_iter().for_each(|child| self.walk(child, place));
        }
        let order = in_lines(&children.iter().map(|child| child.frame).collect::<Vec<_>>());
        let mut children: Vec<Option<Facts>> = children.into_iter().map(Some).collect();
        for index in order {
            if let Some(child) = children[index].take() {
                self.walk(child, place);
            }
        }
    }

    /// Walks what is inside a thing. Says how many parts it has.
    fn into(&mut self, facts: &Facts, place: &Place) -> usize {
        if is_leaf(facts) {
            return 0;
        }
        let children = self.inside(&facts.element);
        let count = children.len();
        self.walk_all(children, place);
        count
    }

    fn walk(&mut self, facts: Facts, place: &Place) {
        self.visits += 1;
        if !self.may_go_on() || is_ignored(&facts) || is_own_window(&facts) {
            return;
        }
        // Groups sometimes have no size of their own, so only a real one can hide what is inside.
        let frame = if facts.frame.width <= 0.0 && facts.frame.height <= 0.0 { Rect::NULL } else { facts.frame };
        let seen = frame.intersection(place.clip);
        let is_real = !frame.is_null() && frame.width >= 1.0 && frame.height >= 1.0;
        if is_real && !seen.is_seen() {
            return;
        }
        if is_secret(&facts) {
            self.reading.secrets.push(frame);
            let name = own_name(&facts);
            return self.add(Found { is_secret: true, ..Found::new(facts.element.clone(), "password", name, frame) }, place, &facts);
        }
        if facts.is_offscreen && is_real && !self.is_away {
            return;
        }
        if facts.heading || facts.aria_role == "heading" {
            let text = words_inside(&facts, 20).join(" ");
            let name = if text.is_empty() { own_name(&facts) } else { text };
            return self.add(Found::new(facts.element.clone(), "heading", name, frame), place, &facts);
        }
        let kind = facts.kind;
        if kind == UIA_TextControlTypeId {
            self.add_text(&facts, frame, place);
        } else if kind == UIA_EditControlTypeId || kind == UIA_DocumentControlTypeId && !facts.is_web() || kind == UIA_ComboBoxControlTypeId && can_write(&facts) {
            self.add_field(&facts, frame, place);
        } else if kind == UIA_DocumentControlTypeId {
            self.walk_page(&facts, frame, seen, place);
        } else if is_row(&facts) {
            self.add_row(&facts, frame, place);
        } else if is_list(&facts) {
            self.walk_list(&facts, frame, place);
        } else if kind == UIA_ImageControlTypeId {
            let name = own_name(&facts);
            if name.is_empty() {
                self.into(&facts, place);
            } else {
                self.add(Found::new(facts.element.clone(), "image", name, frame), place, &facts);
            }
        } else if kind == UIA_ToolBarControlTypeId {
            self.into(&facts, &Place { section: Some(TOOLBAR.into()), ..place.clone() });
        } else if kind == UIA_TabControlTypeId {
            self.walk_tabs(&facts, place);
        } else if let Some(role) = pressable(&facts) {
            self.add_pressable(&facts, role, frame, place);
        } else {
            self.walk_group(&facts, frame, seen, place);
        }
    }

    fn walk_group(&mut self, facts: &Facts, frame: Rect, seen: Rect, place: &Place) {
        let mut inside = place.clone();
        let title = facts.name.trim().to_owned();
        let is_titled = !title.is_empty() && title != facts.class && !facts.class.starts_with("Chrome_") && facts.class != "RootView" && !is_cell(facts);
        if is_titled && title.chars().count() < 60 {
            inside.section = Some(short(&title));
        }
        if self.note_scroll(facts) {
            inside.clip = place.clip.intersection(frame);
        }
        let (before, more) = (self.reading.found.len(), self.more);
        let is_empty = self.into(facts, &inside) == 0;
        if self.reading.found.len() != before || self.more != more {
            return;
        }
        // Something that has a name and says nothing more, such as a place to drop things on.
        if is_titled {
            // An entry of a list in a page has no words inside it, because it is those words.
            let is_text = place.is_web && is_empty && facts.kind == UIA_ListItemControlTypeId;
            self.add(Found::new(facts.element.clone(), if is_text { "text" } else { "group" }, short(&title), frame), place, facts);
        } else if is_empty && seen.is_seen() && seen.area() > 60_000.0 && is_browser(facts) {
            self.silent.push(Silent { element: facts.element.clone(), is_page: !place.is_web, frame: seen });
        }
    }

    fn walk_page(&mut self, facts: &Facts, frame: Rect, seen: Rect, place: &Place) {
        let address = facts.element.value().and_then(|address| site::clean(&address));
        let mut inside = Place { is_web: true, row: None, ..place.clone() };
        inside.site = site::of(address.as_deref(), place.site.as_deref());
        self.reading.note_page(seen, frame, inside.site.clone(), address);
        let title = own_name(facts);
        inside.section = Some(if title.is_empty() { "Page".into() } else { format!("Page \"{title}\"") });
        if !frame.is_null() {
            inside.clip = place.clip.intersection(frame);
        }
        self.is_loading |= facts.old_state & BUSY != 0;
        self.note_scroll(facts);
        // What is out of sight says enough: the page is there.
        if self.into(facts, &inside) == 0 {
            self.silent.push(Silent { element: facts.element.clone(), is_page: true, frame: seen });
        }
    }

    fn add(&mut self, thing: Found, place: &Place, facts: &Facts) {
        if self.reading.found.len() >= self.max_things {
            self.more += 1;
            return;
        }
        let identifier = facts.identifier.trim();
        // Names that were given by a machine are different the next time.
        let is_name = !identifier.is_empty() && identifier.len() < 80 && !identifier.chars().all(|letter| letter.is_ascii_digit());
        let is_native = facts.framework == "Win32" && !identifier.is_empty() && identifier.len() < 6 && identifier != "0";
        self.reading.found.push(Found {
            identifier: (is_name || is_native).then(|| identifier.to_owned()),
            section: place.section.clone(),
            row: place.row.clone(),
            is_web: place.is_web,
            site: if place.is_web { place.site.clone() } else { None },
            seen: thing.frame.intersection(place.clip),
            ..thing
        });
    }

    // Kinds of things

    fn add_text(&mut self, facts: &Facts, frame: Rect, place: &Place) {
        let mut text = facts.name.trim().to_owned();
        if text.is_empty() {
            text = facts.element.value().unwrap_or_default().trim().to_owned();
        }
        if text.is_empty() {
            return;
        }
        if is_secret_value(&text) {
            self.reading.secrets.push(frame);
            return self.add(Found { is_secret: true, ..Found::new(facts.element.clone(), "password", "", frame) }, place, facts);
        }
        let length = text.chars().count();
        let next = Found {
            section: place.section.clone(),
            row: place.row.clone(),
            is_web: place.is_web,
            site: if place.is_web { place.site.clone() } else { None },
            ..Found::new(facts.element.clone(), "text", text.clone(), frame)
        };
        // In a page one sentence often comes in pieces: a word in bold, a link, the rest.
        if self.reading.found.last().is_some_and(|last| self.reading.joins_text(last, &next)) {
            let index = self.reading.found.len() - 1;
            let last = &mut self.reading.found[index];
            last.name = format!("{} {text}", last.name);
            last.frame = last.frame.union(frame);
            last.seen = last.seen.union(frame.intersection(place.clip));
            if is_secret_value(&last.name) {
                last.name.clear();
                self.reading.hide(index);
            }
            return;
        }
        let name = if length > MAX_TEXT { text.chars().take(MAX_TEXT).collect() } else { text };
        self.add(Found { name, length: (length > MAX_TEXT).then_some(length), ..next }, place, facts);
    }

    fn add_field(&mut self, facts: &Facts, frame: Rect, place: &Place) {
        let (name, scrolls) = (own_name(facts), self.note_scroll(facts));
        // Some never say how many lines they have. A name may stand over the field and count as a part of it.
        let is_high = !place.is_web && frame.height > self.reading.unit * if facts.framework == "XAML" { 92.0 } else { 44.0 };
        let is_large = facts.kind == UIA_DocumentControlTypeId || facts.has_aria("multiline=true") || scrolls && !place.is_web || is_high;
        let is_search = facts.aria_role == "searchbox" || facts.kind_name.eq_ignore_ascii_case("search box") || facts.class == "SearchBox";
        let role = if is_large {
            "textarea"
        } else if facts.aria_role == "combobox" || facts.expand.is_some_and(|state| state != 3) {
            "combobox"
        } else if is_search {
            "search"
        } else {
            "field"
        };
        let (beginning, length) = text_of(facts, MAX_TEXT);
        if is_secret_value(&beginning) {
            self.reading.secrets.push(frame);
            return self.add(Found { is_secret: true, ..Found::new(facts.element.clone(), "password", name, frame) }, place, facts);
        }
        let shown = beginning.chars().count();
        let mut thing = Found::new(facts.element.clone(), role, name, frame);
        thing.length = (length > shown).then_some(length);
        if !facts.is_enabled {
            thing.states.push("disabled".into());
        }
        // A text that nobody can change reads like any other text.
        if role != "combobox" && facts.is_read_only.unwrap_or(!facts.is_focusable) && facts.is_enabled && !facts.has_focus {
            if beginning.is_empty() {
                return;
            }
            thing.role = "text".into();
            thing.is_fixed = thing.name.is_empty();
            thing.name = if thing.name.is_empty() { beginning } else { format!("{}: {beginning}", thing.name) };
        } else {
            thing.value = Some(beginning);
        }
        self.add(thing, place, facts);
    }

    fn add_pressable(&mut self, facts: &Facts, role: &str, frame: Rect, place: &Place) {
        let mut thing = Found::new(facts.element.clone(), role, own_name(facts), frame);
        let mut say = |state: &str| thing.states.push(state.into());
        if !facts.is_enabled {
            say("disabled");
        }
        match role {
            "checkbox" | "switch" => say(match facts.toggle {
                Some(1) => "on",
                Some(2) => "mixed",
                _ => "off",
            }),
            "radio" | "tab" if facts.selected == Some(true) => say("selected"),
            "item" if facts.toggle == Some(1) => say("on"),
            "button" | "menu" if facts.expand == Some(1) => say("open"),
            _ => {}
        }
        match role {
            "popup" => thing.value = facts.element.value().filter(|value| !value.is_empty()).or_else(|| facts.element.chosen()),
            "slider" | "stepper" | "progress" => {
                thing.value = facts.number.map(|number| {
                    let number = (number * 100.0).round() / 100.0;
                    if number == number.round() { format!("{number:.0}") } else { number.to_string() }
                });
            }
            "link" => thing.address = facts.element.value().and_then(|address| site::clean(&address)),
            _ => {}
        }
        if thing.name.is_empty() && ["link", "button", "menu", "item", "tab"].contains(&role) {
            thing.name = short(&words_inside(facts, if role == "link" { 12 } else { 6 }).join(" "));
        }
        if role == "button" && facts.kind == UIA_ButtonControlTypeId && !place.is_web {
            if facts.old_state & DEFAULT != 0 && facts.is_enabled {
                self.default = Some(facts.element.clone());
            } else if facts.identifier == "2" && facts.class == "Button" {
                self.cancel = Some(facts.element.clone());
            }
        }
        thing.value = thing.value.filter(|value| !value.is_empty());
        // A popup without a name of its own carries its choice as the name.
        if thing.value.as_ref() == Some(&thing.name) {
            thing.name.clear();
        }
        self.add(thing, place, facts);
    }

    // Lists

    fn walk_list(&mut self, facts: &Facts, frame: Rect, place: &Place) {
        let name = own_name(facts);
        self.note_scroll(facts);
        let (parts, place_in_list) = if self.may_go_on() { visible_rows(facts, self.is_away) } else { (Vec::new(), None) };
        let is_table = facts.kind == UIA_TableControlTypeId || facts.kind == UIA_DataGridControlTypeId || facts.grid.is_some_and(|(_, columns)| columns > 1);
        let role = if is_table { "table" } else { "list" };
        let mut inside = Place { clip: place.clip.intersection(frame), ..place.clone() };
        let kind = if is_table { "Table" } else { "List" };
        inside.section = Some(if name.is_empty() { kind.into() } else { format!("{kind} \"{name}\"") });
        let (mut header, mut rows, mut rest) = (Vec::new(), Vec::new(), Vec::new());
        for part in parts {
            if part.kind == UIA_HeaderControlTypeId {
                header = words_inside(&part, 20);
            } else if is_row(&part) {
                rows.push(part);
            } else {
                rest.push(part);
            }
        }
        let mut about = Vec::new();
        if !header.is_empty() {
            about.push(header.join(" | "));
        }
        if let (Some((first, count)), false) = (place_in_list, rows.is_empty()) {
            about.push(format!("rows {} to {} of {count}", first + 1, (first + rows.len()).min(count)));
        }
        let value = (!about.is_empty()).then(|| about.join(", "));
        self.add(Found { value, ..Found::new(facts.element.clone(), role, name, frame) }, &inside, facts);
        rows.into_iter().take(MAX_ROWS).for_each(|row| self.walk(row, &inside));
        self.walk_all(rest, &inside);
    }

    fn add_row(&mut self, facts: &Facts, frame: Rect, place: &Place) {
        let mut row = RowParts { left: 60, ..RowParts::default() };
        let children = if is_leaf(facts) { Vec::new() } else { self.note(|| inside(facts)) };
        self.gather(children, &mut row);
        // Many rows say it themselves, and some have nothing inside.
        let own = short(&facts.name);
        if row.texts.is_empty() && !own.is_empty() && !row.has_secret {
            let cell = secret::scrub_cell(&own, "");
            if cell.is_secret {
                self.reading.secrets.push(frame);
            }
            row.texts.push(cell.shown);
        }
        let mut thing = Found::new(facts.element.clone(), "row", row.texts.join(" | ").chars().take(MAX_TEXT).collect::<String>(), frame);
        if !facts.is_enabled {
            thing.states.push("disabled".into());
        }
        if facts.selected == Some(true) {
            thing.states.push("selected".into());
        }
        match facts.toggle {
            Some(1) => thing.states.push("on".into()),
            Some(0) => thing.states.push("off".into()),
            _ => {}
        }
        match facts.expand {
            Some(1 | 2) => thing.states.push("open".into()),
            Some(0) => thing.states.push("closed".into()),
            _ => {}
        }
        self.add(thing, place, facts);
        let inside = Place { row: Some(facts.element.clone()), ..place.clone() };
        for (control, label) in row.controls {
            if let Some(label) = label {
                self.reading.secrets.push(control.frame);
                self.add(Found { is_secret: true, ..Found::new(control.element.clone(), "password", label, control.frame) }, &inside, &control);
            } else {
                self.walk(control, &inside);
            }
        }
        // The branches of a tree are rows of their own.
        self.walk_all(row.rows, place);
    }

    /// The words of a row, and what can be pressed or filled in inside it.
    fn gather(&mut self, children: Vec<Facts>, row: &mut RowParts) {
        for child in children {
            if row.left == 0 {
                return;
            }
            row.left -= 1;
            // Hidden like everywhere else, also when nobody can change it.
            let is_control = is_secret(&child)
                // A frame has its own site and must not be folded into the row around it.
                || child.kind == UIA_DocumentControlTypeId
                || child.kind == UIA_EditControlTypeId && child.is_read_only == Some(false)
                || pressable(&child).is_some();
            if is_row(&child) {
                row.rows.push(child);
            } else if is_control {
                let is_named_secret = child.kind == UIA_EditControlTypeId && is_secret_label(&row.label);
                let label = is_named_secret.then(|| row.label.trim_matches([':', ' ']).to_owned());
                row.has_secret |= is_named_secret || is_secret(&child);
                row.controls.push((child, label));
                row.label.clear();
            } else if child.kind == UIA_TextControlTypeId || child.kind == UIA_EditControlTypeId || is_cell(&child) && is_leaf(&child) {
                let text = if child.kind == UIA_EditControlTypeId { text_of(&child, MAX_TEXT).0 } else { child.name.clone() };
                let text = text.trim();
                if text.is_empty() {
                    continue;
                }
                let cell = secret::scrub_cell(text, &row.label);
                if cell.is_secret {
                    row.has_secret = true;
                    self.reading.secrets.push(child.frame);
                }
                row.texts.push(cell.shown);
                row.label = cell.next_label;
            } else if child.kind == UIA_ImageControlTypeId {
                if !child.name.trim().is_empty() {
                    row.texts.push(short(&child.name));
                }
                row.label.clear();
            } else {
                let count = row.texts.len() + row.controls.len();
                let inside = if is_leaf(&child) { Vec::new() } else { self.inside(&child.element) };
                self.gather(inside, row);
                if count == row.texts.len() + row.controls.len() && !child.name.trim().is_empty() {
                    let cell = secret::scrub_cell(child.name.trim(), &row.label);
                    row.texts.push(cell.shown);
                    row.label = cell.next_label;
                }
            }
        }
    }

    fn walk_tabs(&mut self, facts: &Facts, place: &Place) {
        let (tabs, rest): (Vec<Facts>, Vec<Facts>) = self.inside(&facts.element).into_iter().partition(|child| child.kind == UIA_TabItemControlTypeId);
        let shown = tabs.iter().find(|tab| tab.selected == Some(true)).map(|tab| short(&tab.name)).filter(|name| !name.is_empty());
        // Some apps put what a tab shows into the tab itself.
        let open: Vec<Facts> = tabs.iter().filter(|tab| tab.selected == Some(true) && !tab.is_web()).cloned().collect();
        self.walk_all(tabs, place);
        let inside = Place { section: shown.or_else(|| place.section.clone()), ..place.clone() };
        for tab in open {
            let parts = self.inside(&tab.element).into_iter().filter(|part| part.kind != UIA_TextControlTypeId && part.kind != UIA_ImageControlTypeId).collect();
            self.walk_all(parts, &inside);
        }
        self.walk_all(rest, &inside);
    }

    /// Whether it scrolls. The largest one is what a window scrolls by itself.
    fn note_scroll(&mut self, facts: &Facts) -> bool {
        let bar = || {
            let window = HWND(facts.window as *mut _);
            (facts.window != 0 && window::style(window).contains(WS_VSCROLL)).then(|| super::input::bar(window, false)).flatten()
        };
        let percent = match facts.scroll {
            Some(scroll) if scroll.is_down => scroll.percent,
            Some(scroll) if scroll.is_across => -1.0,
            _ => match bar() {
                Some(bar) => bar.percent(),
                None => return false,
            },
        };
        let is_down = percent >= 0.0;
        if is_down && self.scroller.as_ref().is_none_or(|known| known.frame.area() < facts.frame.area()) {
            let percent = Some(percent.round() as i64);
            self.scroller = Some(Scroller { element: facts.element.clone(), window: facts.window, frame: facts.frame, percent });
        }
        true
    }
}

/// Long lists would take seconds, so only the rows that can be seen are asked for. With them comes where the first one is,
/// and how many there are, when the list says so.
pub fn visible_rows(list: &Facts, is_away: bool) -> (Vec<Facts>, Option<(usize, usize)>) {
    let window = HWND(list.window as *mut _);
    let number = |message: u32| ask(window, message, 0, 0).and_then(|answer| usize::try_from(answer).ok());
    if list.window != 0 && list.class.contains("ListView32") {
        if let (Some(count), Some(top), Some(page)) = (number(LIST_COUNT), number(LIST_TOP), number(LIST_PAGE)) {
            if count > MAX_ROWS && list.grid.is_some() {
                let rows = list.element.grid_rows(top..count.min(top + page + 1).min(top + MAX_ROWS));
                let first = rows.first().map(|_| (top, count));
                return (rows, first);
            }
            return (uia().seen_inside(&list.element, true), Some((top, count)));
        }
    }
    let place = (list.window != 0 && list.class.contains("ListBox")).then(|| Some((number(LB_GETTOPINDEX)?, number(LB_GETCOUNT)?))).flatten();
    let rows = if is_away { uia().inside(&list.element).unwrap_or_default() } else { uia().seen_inside(&list.element, false) };
    (rows, place)
}

/// How many rows a list has, when it says so.
pub fn count_of(list: &Facts) -> usize {
    let window = HWND(list.window as *mut _);
    let number = |message: u32| ask(window, message, 0, 0).and_then(|answer| usize::try_from(answer).ok());
    let own = match list.window {
        0 => None,
        _ if list.class.contains("ListView32") => number(LIST_COUNT),
        _ if list.class.contains("ListBox") => number(LB_GETCOUNT),
        _ => None,
    };
    own.unwrap_or_else(|| list.grid.map_or(0, |(rows, _)| rows.max(0) as usize))
}

/// The words inside a thing, from a row or a button.
/// What is in a row or a cell. Every row of a list that Windows draws has its number in its identifier.
fn inside(facts: &Facts) -> Result<Vec<Facts>, Silence> {
    let is_drawn = facts.framework == "Win32" && facts.identifier.starts_with("ListViewItem-");
    if is_drawn { uia().cells(&facts.element) } else { uia().inside(&facts.element) }
}

pub fn words_inside(facts: &Facts, limit: usize) -> Vec<String> {
    fn look(facts: &Facts, limit: usize, left: &mut usize, texts: &mut Vec<String>) {
        if is_leaf(facts) {
            return;
        }
        for child in inside(facts).unwrap_or_default() {
            if *left == 0 || texts.len() >= limit {
                return;
            }
            *left -= 1;
            if is_secret(&child) {
                continue;
            }
            if child.name.trim().is_empty() {
                look(&child, limit, left, texts);
            } else {
                texts.push(short(&child.name));
            }
        }
    }
    let mut texts = Vec::new();
    look(facts, limit, &mut (limit * 3), &mut texts);
    texts
}

#[derive(Default)]
struct RowParts {
    texts: Vec<String>,
    controls: Vec<(Facts, Option<String>)>,
    rows: Vec<Facts>,
    label: String,
    left: usize,
    has_secret: bool,
}

/// The text of a field. In a long one only the part that can be seen, and how long the whole is.
pub fn text_of(facts: &Facts, limit: usize) -> (String, usize) {
    let most = limit as i32 + 1;
    let given = facts.has_text.then(|| facts.element.text(most)).flatten().or_else(|| facts.element.value()).unwrap_or_default();
    let text = plain(&given);
    if text.chars().count() <= limit {
        let length = text.chars().count();
        return (text, length);
    }
    let whole = match facts.window {
        0 => None,
        window => ask(HWND(window as *mut _), WM_GETTEXTLENGTH, 0, 0).filter(|length| *length > 0).map(|length| length as usize),
    };
    let length = whole.unwrap_or_else(|| facts.element.text(1_000_000).map_or(text.chars().count(), |whole| whole.chars().count()));
    let visible = facts.element.visible_text(most).map(|text| plain(&text)).filter(|text| !text.is_empty()).unwrap_or(text);
    (visible.chars().take(limit).collect(), length.max(limit + 1))
}

/// Lines end in one way only, whatever the app writes at their end.
pub fn plain(text: &str) -> String {
    // Browsers put this sign where there is something that is no text.
    text.replace("\r\n", "\n").replace('\r', "\n").replace('\u{fffc}', "")
}

/// The name of a thing. In windows without a language for it the label before a field is its name, with its colon.
pub fn own_name(facts: &Facts) -> String {
    let name = [&facts.name, &facts.description, &facts.help].into_iter().find(|name| !name.trim().is_empty());
    short(name.map_or("", |name| name.trim().trim_end_matches(':')))
}

pub fn is_ignored(facts: &Facts) -> bool {
    const PARTS_OF_OTHERS: [UIA_CONTROLTYPE_ID; 7] = [
        UIA_ScrollBarControlTypeId, UIA_ThumbControlTypeId, UIA_TitleBarControlTypeId, UIA_SeparatorControlTypeId, UIA_ToolTipControlTypeId,
        UIA_MenuBarControlTypeId, UIA_HeaderControlTypeId,
    ];
    PARTS_OF_OTHERS.contains(&facts.kind) || super::menus::is_bar(facts) || facts.class.contains("CaptionButton")
}

/// Windows lists a question that belongs to a window as a part of it. It is read by itself.
fn is_own_window(facts: &Facts) -> bool {
    facts.window != 0 && !window::style(HWND(facts.window as *mut _)).contains(WS_CHILD)
}

pub fn is_secret(facts: &Facts) -> bool {
    let is_field = facts.kind == UIA_EditControlTypeId || facts.kind == UIA_ComboBoxControlTypeId || facts.kind == UIA_DocumentControlTypeId && !facts.is_web();
    facts.is_password || is_field && is_any_secret(facts.words())
}

pub fn is_row(facts: &Facts) -> bool {
    // In a page an entry of a list is a part of the text, unless it can be chosen.
    facts.kind == UIA_DataItemControlTypeId && !is_cell(facts)
        || facts.kind == UIA_TreeItemControlTypeId
        || facts.kind == UIA_ListItemControlTypeId && (!facts.is_web() || facts.selected.is_some())
}

pub fn is_list(facts: &Facts) -> bool {
    let is_kind = [UIA_ListControlTypeId, UIA_TreeControlTypeId, UIA_DataGridControlTypeId, UIA_TableControlTypeId].contains(&facts.kind);
    is_kind && (!facts.is_web() || facts.aria_role != "list")
}

pub fn is_cell(facts: &Facts) -> bool {
    ["gridcell", "cell", "columnheader", "rowheader"].contains(&facts.aria_role.as_str()) || facts.class == "DataGridCell"
}

/// Nothing is ever inside these, so nobody has to ask.
pub fn is_leaf(facts: &Facts) -> bool {
    let is_simple = [UIA_TextControlTypeId, UIA_SeparatorControlTypeId, UIA_ProgressBarControlTypeId].contains(&facts.kind);
    // Parts that Windows itself draws.
    let is_native = facts.framework == "Win32" && ["Static", "Button", "Edit"].contains(&facts.class.as_str());
    is_simple || is_native
}

/// A part that may be filled later, with a page.
fn is_browser(facts: &Facts) -> bool {
    facts.is_web() || ["Chrome", "Cef", "WebView", "Mozilla"].iter().any(|name| facts.class.contains(name))
}

/// What it is for whoever presses it.
#[allow(non_upper_case_globals)]
pub fn pressable(facts: &Facts) -> Option<&'static str> {
    let has_popup = facts.aria.to_lowercase().contains("haspopup=") && !facts.aria.to_lowercase().contains("haspopup=false");
    Some(match facts.kind {
        UIA_ButtonControlTypeId if facts.toggle.is_some() => "switch",
        UIA_ButtonControlTypeId if has_popup || facts.expand.is_some() && !facts.can_invoke => "menu",
        UIA_ButtonControlTypeId | UIA_SplitButtonControlTypeId | UIA_HeaderItemControlTypeId => "button",
        UIA_HyperlinkControlTypeId => "link",
        UIA_CheckBoxControlTypeId if facts.aria_role == "switch" || facts.class == "ToggleSwitch" => "switch",
        UIA_CheckBoxControlTypeId => "checkbox",
        UIA_RadioButtonControlTypeId => "radio",
        UIA_ComboBoxControlTypeId => "popup",
        UIA_SliderControlTypeId => "slider",
        UIA_SpinnerControlTypeId if facts.number.is_some() => "stepper",
        UIA_ProgressBarControlTypeId => "progress",
        UIA_MenuItemControlTypeId => "item",
        UIA_TabItemControlTypeId => "tab",
        _ => return None,
    })
}

/// Whether one can also write into a list that opens.
fn can_write(facts: &Facts) -> bool {
    if facts.class == "ComboBox" && facts.window != 0 {
        return window::style(HWND(facts.window as *mut _)).0 & 3 != CBS_DROPDOWNLIST as u32;
    }
    uia().inside(&facts.element).is_ok_and(|parts| parts.iter().any(|part| part.kind == UIA_EditControlTypeId))
}
