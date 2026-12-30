//! The work in one running app. Everything here happens one after the other, on a thread of its own, so that an app that
//! hangs holds up nobody else.

use super::reader::{self, count_of, is_ignored, is_list, is_row, is_secret, own_name, pressable, text_of, visible_rows, words_inside, Part, Reader, Scroller, Silent};
use super::uia::{uia, Facts, Silence};
use super::window::{self, Sight};
use super::{apps, pictures};
use crate::answer::{base64, value, FoundAnswer, PictureAnswer, TextAnswer};
use crate::element::Element;
use crate::geometry::{Point, Rect};
use crate::key::Key;
use crate::machine::{Room, Running};
use crate::numbers::{Numbers, Sign};
use crate::picture::{largest_blank, Picture};
use crate::pointer::Pointer;
use crate::question::{Expected, Question};
use crate::queue::Queue;
use crate::reading::{self, describe, enrich, must_be_as_expected, Found};
use crate::rules;
use crate::secret::{is_secret_label, is_secret_name, is_secret_value};
use crate::senses::{Pid, WindowId};
use crate::site::{self, MAX_TEXT};
use crate::stage::is_covered;
use crate::thing::{AppName, OtherWindow, Thing, WindowState};
use crate::trouble::{Outcome, Trouble, Why};
use serde_json::Value;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};
use windows::Win32::Foundation::HWND;
use windows::Win32::Globalization::GetUserDefaultUILanguage;
use windows::Win32::UI::Accessibility::*;

/// The most letters of one text that are read at once.
const LONG_TEXT: usize = 20_000;
const MAX_KNOWN: usize = 4_000;

#[derive(Clone)]
pub struct Window {
    pub number: i64,
    pub handle: HWND,
    pub title: String,
    pub frame: Rect,
    pub is_modal: bool,
    pub is_minimised: bool,
}

/// A window at one moment, with everything that is needed to work in it.
pub struct View {
    pub window: Window,
    /// The window, or the question without a title that lies over it.
    pub top: HWND,
    pub top_frame: Rect,
    /// What hangs over it, from the front to the back.
    pub popovers: Vec<HWND>,
    pub state: WindowState,
    pub found: HashMap<i64, Found>,
    pub secrets: Vec<Rect>,
    pub scroller: Option<Scroller>,
    /// Parts that will probably say more in a moment.
    pub silent: Vec<Silent>,
    /// All silent parts, also those that nobody waits for any more. Pictures are blacked out there.
    pub all_silent: Vec<Silent>,
}

impl View {
    /// The window and what lies over it.
    pub fn ids(&self) -> BTreeSet<WindowId> {
        [self.window.handle, self.top].iter().chain(&self.popovers).map(|window| window::number(*window)).collect()
    }

    /// The place on the screen of something in the window.
    pub fn on_screen(&self, point: Point) -> Point {
        Point::new(self.window.frame.x + point.x, self.window.frame.y + point.y)
    }

    /// The window that a place belongs to: what hangs over it there, or the window itself.
    pub fn part_at(&self, point: Point) -> Option<HWND> {
        let popover = self.popovers.iter().find(|popover| window::frame(**popover).contains(point)).copied();
        popover.or_else(|| self.top_frame.contains(point).then_some(self.top))
    }

    pub fn away(&self) -> Option<&str> {
        ["minimised", "elsewhere"].into_iter().find(|state| self.state.has(state))
    }
}

/// What a desk remembers from one question to the next.
#[derive(Default)]
pub struct Memory {
    windows: HashMap<isize, i64>,
    numbers: HashMap<i64, Numbers>,
    /// Everything that ever got a number, by window.
    things: HashMap<i64, HashMap<i64, Found>>,
    /// Parts that stayed silent, so that nobody waits for them again and again.
    silent: HashSet<Element>,
    /// How often a thing changed while nobody did anything to it.
    changes: HashMap<i64, usize>,
    /// The last state of each window.
    last: HashMap<i64, WindowState>,
    /// Whether something is drawn in a part without words, by window and place.
    drawings: HashMap<String, bool>,
    /// Where in the menus the command of a key was the last time.
    pub commands: HashMap<String, Vec<String>>,
    /// The field that was used last in a window. While the app is not in front, Windows knows of none.
    used: HashMap<i64, Element>,
}

pub struct WinDesk {
    pub app: AppName,
    pub pid: Pid,
    pub room: Room,
    pub pointer: Arc<Pointer>,
    queue: Queue,
    memory: Mutex<Memory>,
}

impl WinDesk {
    pub fn new(app: &Running, room: Room, pointer: Arc<Pointer>) -> WinDesk {
        let queue = Queue::new(&format!("desk of {}", app.pid));
        WinDesk { app: AppName { id: app.id.clone(), name: app.name.clone() }, pid: app.pid, room, pointer, queue, memory: Mutex::default() }
    }

    pub fn memory(&self) -> MutexGuard<'_, Memory> {
        self.memory.lock().unwrap_or_else(|broken| broken.into_inner())
    }

    fn is_alive(&self) -> bool {
        apps::is_running(self.pid)
    }

    // Reading

    fn windows(&self) -> Vec<Window> {
        let handles = apps::windows_of(self.pid, &self.app.id);
        let mut memory = self.memory();
        memory.windows.retain(|handle, _| window::is_there(HWND(*handle as *mut _)));
        handles
            .into_iter()
            .map(|handle| {
                let number = *memory.windows.entry(handle.0 as isize).or_insert_with(|| self.room.windows.next());
                let (title, frame) = (window::title(handle), window::frame(handle));
                Window { number, handle, title, frame, is_modal: window::is_modal(handle), is_minimised: window::is_minimised(handle) }
            })
            .filter(|window| window.frame.width > 20.0 && window.frame.height > 20.0)
            .collect()
    }

    /// Reads a window. Browsers and apps made with web pages say what is in them only a moment after the first question,
    /// so a session can wait for them until stopped.
    pub fn view(&self, number: Option<i64>, waiting_for: Option<&str>) -> Outcome<View> {
        let mut view = self.read(number)?;
        let Some(session) = waiting_for.filter(|_| !view.silent.is_empty()) else { return Ok(view) };
        let (start, mut interval) = (Instant::now(), 20);
        let patience = |view: &View| Duration::from_secs(if view.silent.iter().any(|part| part.is_page) { 4 } else { 1 });
        while !view.silent.is_empty() && start.elapsed() < patience(&view) {
            self.room.watch.pause(interval, session)?;
            interval = (interval * 2).min(80);
            self.room.watch.check(session)?;
            view = self.read(number)?;
        }
        if view.silent.is_empty() {
            // Its first words come before the values that belong to them.
            for _ in 0..6 {
                self.room.watch.pause(60, session)?;
                let last = std::mem::replace(&mut view, self.read(number)?);
                if last.state.things == view.state.things {
                    break;
                }
            }
        }
        self.memory().silent.extend(view.silent.iter().map(|part| part.element.clone()));
        Ok(view)
    }

    /// The window that was asked for. Otherwise one that has to be answered before anything else, or the one in use.
    fn choose(&self, number: Option<i64>, all: &[Window]) -> Option<Window> {
        let find = |fits: &dyn Fn(&&Window) -> bool| all.iter().find(fits).cloned();
        match number {
            Some(number) => find(&|window| window.number == number),
            None => find(&|window| window.is_modal)
                .or_else(|| find(&|window| is_in_front(window.handle)))
                .or_else(|| find(&|window| !window.is_minimised))
                .or_else(|| all.first().cloned()),
        }
    }

    fn slow(&self) -> Trouble {
        Trouble::new(Why::Busy, format!("{} does not answer right now.", self.app.name))
    }

    /// The window and what hangs over it. A question without a title of its own has to be answered first, so then only
    /// that one is read.
    fn parts(&self, window: &Window) -> Outcome<(Vec<Part>, HWND, Rect, Option<&'static str>)> {
        let popovers = if window.is_minimised { Vec::new() } else { window::popovers(window.handle) };
        let mut parts: Vec<Part> = popovers.into_iter().filter_map(|popover| Part::read(popover, true).ok()).collect();
        if let Some(place) = parts.iter().position(|part| part.facts.is_dialog) {
            let mut question = parts.swap_remove(place);
            question.is_popover = false;
            let (top, frame) = (question.window, question.frame);
            return Ok((vec![question], top, frame, Some("sheet")));
        }
        let own = Part::read(window.handle, false).map_err(|why| match why {
            Silence::Gone => Trouble::new(Why::NoWindow, format!("There is no window {} any more.", window.number)),
            Silence::Slow => self.slow(),
        })?;
        parts.insert(0, own);
        Ok((parts, window.handle, window.frame, None))
    }

    fn read(&self, number: Option<i64>) -> Outcome<View> {
        let all = self.windows();
        if all.is_empty() {
            return Err(if self.is_alive() {
                Trouble::new(Why::NoWindow, format!("{} has no open window.", self.app.name))
            } else {
                Trouble::new(Why::NoApp, format!("{} is not running any more.", self.app.name))
            });
        }
        let Some(window) = self.choose(number, &all) else {
            return Err(Trouble::new(Why::NoWindow, format!("There is no window {} any more.", number.unwrap_or(0))));
        };
        if rules::is_closed_panel(&self.app.id, &window.title) {
            return Err(closed_part());
        }
        if window::is_hung(window.handle) {
            return Err(self.slow());
        }

        let (parts, top, top_frame, over) = self.parts(&window)?;
        let popovers: Vec<HWND> = parts.iter().filter(|part| part.is_popover).map(|part| part.window).collect();
        let own = parts[0].facts.element.clone();
        let mut reader = Reader::read(parts, &window.title, false, Duration::from_millis(1_500));
        if reader.is_slow {
            // A busy app is quicker the second time. Without all of its fields a window would be judged wrongly.
            reader = Reader::read(self.parts(&window)?.0, &window.title, false, Duration::from_secs(4));
        }
        if rules::is_settings(&self.app.id) && is_closed_page(&reader.reading.found) {
            return Err(closed_part());
        }
        let is_complete = reader.is_complete();
        let mut found = std::mem::take(&mut reader.reading.found);
        // Tabs identify pages. Even a document with many tabs may be a drawing.
        if reader.reading.page.is_none() && found.iter().filter(|thing| thing.role != "tab").take(8).count() < 8 {
            found.extend(self.canvas(&window, top, top_frame, &reader, &found, own));
        }

        let signs: Vec<(Element, Sign)> = found.iter().map(sign).collect();
        let (numbers, silent, restless) = {
            let mut memory = self.memory();
            let counted = memory.numbers.entry(window.number).or_insert_with(|| Numbers::new(self.room.things.clone()));
            let numbers = if is_complete { counted.number(&signs) } else { counted.number_some(&signs) };
            let things = memory.things.entry(window.number).or_default();
            if things.len() > MAX_KNOWN {
                things.clear();
            }
            things.extend(numbers.iter().copied().zip(found.iter().cloned()));
            let silent: Vec<Silent> = reader.silent.iter().filter(|part| !memory.silent.contains(&part.element)).cloned().collect();
            (numbers, silent, restless(&memory))
        };
        let mut by_element: HashMap<Element, i64> = HashMap::new();
        for (thing, number) in found.iter().zip(&numbers) {
            by_element.entry(thing.element.clone()).or_insert(*number);
        }
        let things = numbers.iter().zip(&found).map(|(number, thing)| describe(*number, thing, window.frame, &by_element)).collect();
        let found: HashMap<i64, Found> = numbers.into_iter().zip(found).collect();

        let mut states = states(&window);
        if window.is_modal {
            // A window that is asked for by its number, although another one has to be answered first, says so in the list.
            states.push("modal".into());
        }
        if reader.is_loading {
            states.push("loading".into());
        }
        if !is_complete {
            states.push("incomplete".into());
        }
        let secrets = reader.reading.secrets.clone();
        let (hovered, pointer) = self.hover(&window, top, &by_element, &found, &secrets);
        let number_of = |element: &Option<Element>| element.as_ref().and_then(|element| by_element.get(element).copied());
        let (site, address) = reader.reading.page.as_ref().map_or((None, None), |page| (page.site.clone(), page.address.clone()));
        let mut state = WindowState {
            app: self.app.clone(),
            window: window.number,
            title: window.title.clone(),
            file: None,
            site,
            address,
            size: [window.frame.width.round() as i64, window.frame.height.round() as i64],
            states,
            over: over.map(str::to_owned),
            things,
            more: reader.more,
            focused: self.focus(&window, &by_element),
            hovered,
            pointer,
            default: number_of(&reader.default),
            cancel: number_of(&reader.cancel),
            scroll: reader.scroller.as_ref().and_then(|scroller| scroller.percent),
            others: all.iter().filter(|other| other.number != window.number).map(other_window).collect(),
            mark: String::new(),
        };
        state.mark = state.make_mark(&restless);
        Ok(View { window, top, top_frame, popovers, state, found, secrets, scroller: reader.scroller, silent, all_silent: reader.silent })
    }

    /// The largest part without words, if something is drawn there.
    fn canvas(&self, window: &Window, top: HWND, frame: Rect, reader: &Reader, found: &[Found], element: Element) -> Option<Found> {
        if !reader.is_complete() || !reader.silent.iter().all(|part| self.memory().silent.contains(&part.element)) || window.is_minimised {
            return None;
        }
        let things: Vec<Rect> = found.iter().filter(|thing| !thing.is(&["table", "list"])).map(|thing| thing.frame).collect();
        let blank = largest_blank(frame, &things, window::unit(top))?;
        let place = blank.offset(-frame.x, -frame.y);
        let key = format!("{} {} {} {} {} {}", window.number, top.0 as isize, place.x, place.y, place.width, place.height);
        let known = self.memory().drawings.get(&key).copied();
        let is_drawn = known.unwrap_or_else(|| {
            let is_drawn = pictures::whole(top).is_ok_and(|picture| picture.part(place).shrunk(96).is_drawn());
            let mut memory = self.memory();
            if memory.drawings.len() > 200 {
                memory.drawings.clear();
            }
            memory.drawings.insert(key, is_drawn);
            is_drawn
        });
        is_drawn.then(|| Found { seen: blank, ..Found::new(element, "canvas", "", blank) })
    }

    /// The thing that the keyboard writes into, if it is in this window.
    fn focus(&self, window: &Window, numbers: &HashMap<Element, i64>) -> Option<i64> {
        let mut place = self.focused(window);
        // The field that is edited is sometimes inside the one that has the number.
        for _ in 0..4 {
            let here = place?;
            if here.kind == UIA_WindowControlTypeId {
                return None;
            }
            if let Some(number) = numbers.get(&here.element) {
                return Some(*number);
            }
            place = uia().parent(&here.element);
        }
        None
    }

    /// What has the keyboard in a window. Behind other windows only the app itself knows, or we do, when we used it.
    pub fn focused(&self, window: &Window) -> Option<Facts> {
        if is_in_front(window.handle) {
            return uia().focused().filter(|facts| self.is_of_app(facts));
        }
        let used = self.memory().used.get(&window.number).cloned();
        if let Some(facts) = used.and_then(|element| uia().read(&element).ok()) {
            return Some(facts);
        }
        let focus = window::focus_in(window::thread_of(window.handle)).filter(|focus| window::root(*focus) == window.handle && *focus != window.handle)?;
        uia().of_window(focus).ok()
    }

    /// Pages in a window can be programs of their own, so the window counts and not the program.
    fn is_of_app(&self, facts: &Facts) -> bool {
        let front = window::front().map(window::pid);
        facts.pid == self.pid || front == Some(self.pid)
    }

    pub fn note_used(&self, window: i64, element: Option<Element>) {
        let mut memory = self.memory();
        match element {
            Some(element) => memory.used.insert(window, element),
            None => memory.used.remove(&window),
        };
    }

    /// The thing under the pointer of the person in this window, and where in the window that is.
    fn hover(&self, window: &Window, top: HWND, numbers: &HashMap<Element, i64>, found: &HashMap<i64, Found>, secrets: &[Rect]) -> (Option<i64>, Option<[i64; 2]>) {
        let senses = &self.room.watch.senses;
        let pointer = senses.pointer();
        let is_here = !window.is_minimised && window.frame.contains(pointer);
        if !is_here || is_covered(window::number(top), pointer, &senses.windows(), |point| senses.app_at(point)) {
            return (None, None);
        }
        reading::hover(pointer, window.frame, numbers, found, secrets, || {
            let first = uia().at(pointer).filter(|facts| self.is_of_app(facts) || facts.pid == self.pid);
            std::iter::successors(first, |facts| uia().parent(&facts.element))
                .take(4)
                .take_while(|facts| facts.kind != UIA_WindowControlTypeId)
                .map(|facts| facts.element)
                .collect()
        })
    }

    // What never rests

    /// Things such as a clock, that change by themselves again and again. They are no answer to a step.
    pub fn restless(&self) -> HashSet<i64> {
        restless(&self.memory())
    }

    /// Compares a window with how it was after the last step, and notes what changed although nobody did anything.
    pub fn note_what_changed_meanwhile(&self, now: &WindowState) {
        let mut memory = self.memory();
        let Some(before) = memory.last.get(&now.window) else { return };
        let known: HashMap<i64, &Thing> = before.things.iter().map(|thing| (thing.n, thing)).collect();
        // What is in a field changes only because somebody writes.
        let may_tick = |thing: &&Thing| ["text", "image", "progress", "slider"].contains(&thing.role.as_str());
        let is_new = |thing: &&Thing| known.get(&thing.n).is_some_and(|old| old.name != thing.name || old.value != thing.value);
        let changed: Vec<i64> = now.things.iter().filter(may_tick).filter(is_new).map(|thing| thing.n).collect();
        for number in changed {
            *memory.changes.entry(number).or_default() += 1;
        }
        if memory.changes.len() > 1_000 {
            memory.changes.retain(|_, count| *count >= 3);
        }
    }

    pub fn remember(&self, state: Option<&WindowState>) {
        if let Some(state) = state {
            self.memory().last.insert(state.window, state.clone());
        }
    }

    pub fn note_that_it_never_rests(&self, number: i64) {
        let mut memory = self.memory();
        let count = memory.changes.entry(number).or_default();
        *count = (*count).max(3);
    }

    // Finding

    /// The thing with a number, as it is now.
    pub fn thing(&self, number: Option<i64>, view: &View, expect: Option<&Expected>, may_be_hidden: bool) -> Outcome<Found> {
        let Some(number) = number else { return Err(Trouble::unclear("Say which thing.")) };
        let known = view.found.get(&number).cloned().or_else(|| self.memory().things.get(&view.window.number)?.get(&number).cloned());
        let Some(mut thing) = known else {
            return Err(Trouble::new(Why::Gone, format!("There is no e{number} in this window. Look again.")));
        };
        if !view.found.contains_key(&number) {
            // Rows that were searched for may be out of sight. Anything else that is out of sight is gone for the person too.
            let is_row = thing.is(&["row", "item"]) && view.found.values().any(|other| other.is(&["table", "list"]));
            if !is_row && !may_be_hidden {
                let text = format!("e{number} {} \"{}\" is not visible any more. Look again.", thing.role, thing.name);
                return Err(Trouble::new(Why::Gone, text));
            }
            let Ok(facts) = uia().read(&thing.element) else {
                return Err(Trouble::new(Why::Gone, format!("e{number} is gone. Look again.")));
            };
            (thing.frame, thing.seen) = (facts.frame, Rect::NULL);
        }
        must_be_as_expected(number, &thing, expect)?;
        Ok(thing)
    }

    /// Everything in the window that has these words, also what is out of sight.
    fn search(&self, words: &str, view: &View, session: &str) -> Outcome<FoundAnswer> {
        let wanted = reading::words(words);
        let mut search = Search::new(&wanted);
        if !wanted.is_empty() {
            for part in [view.top].iter().chain(&view.popovers) {
                if let Ok(facts) = uia().of_window(*part) {
                    search.look(&facts, false);
                }
            }
        }
        if let (true, Some(table)) = (search.found.is_empty(), search.long_tables.first()) {
            let is_complete = self.turn_pages(table, session, &wanted)?;
            let now = self.view(Some(view.window.number), None)?;
            let is_match = |thing: &Thing| ["row", "text"].contains(&thing.role.as_str()) && reading::fits(&thing.name, &wanted);
            let things: Vec<Thing> = now.state.things.into_iter().filter(is_match).collect();
            return Ok(FoundAnswer { is_complete: !things.is_empty() || is_complete, things });
        }
        // What is hidden in a look is not found either.
        let is_open = |thing: &Found| thing.role == "row" || !view.secrets.iter().any(|secret| secret.intersects(thing.frame));
        let mut found: Vec<Found> = search.found.into_iter().filter(is_open).collect();
        let top = uia().of_window(view.top).ok().map(|facts| facts.element);
        let mut memory = self.memory();
        let counted = memory.numbers.entry(view.window.number).or_insert_with(|| Numbers::new(self.room.things.clone()));
        let numbers = counted.number_some(&found.iter().map(sign).collect::<Vec<_>>());
        for (number, thing) in numbers.iter().zip(&mut found) {
            enrich(thing, view.found.get(number), |element| site_of(element, top.as_ref()), |element| element.value().and_then(|address| site::clean(&address)));
        }
        memory.things.entry(view.window.number).or_default().extend(numbers.iter().copied().zip(found.iter().cloned()));
        let by_element: HashMap<Element, i64> = found.iter().map(|thing| thing.element.clone()).zip(numbers.iter().copied()).collect();
        let things = numbers.iter().zip(&found).map(|(number, thing)| describe(*number, thing, view.window.frame, &by_element)).collect();
        Ok(FoundAnswer { things, is_complete: search.is_complete })
    }

    /// Goes through a long table like a person does, from the top to the bottom, and stops where a row fits. If none does,
    /// the table is as it was. Says whether all rows were seen.
    fn turn_pages(&self, table: &Facts, session: &str, wanted: &[String]) -> Outcome<bool> {
        let area = &table.element;
        let (Some((_, before)), Some((_, view))) = (area.scrolled(), area.scroll_view()) else { return Ok(false) };
        if before < 0.0 || view >= 100.0 {
            return Ok(false);
        }
        let page = (0.9 * view / (100.0 - view) * 100.0).max(0.05);
        let (end, mut seen, mut place) = (Instant::now() + Duration::from_secs(12), HashSet::new(), 0.0);
        loop {
            area.scroll_to(None, Some(place));
            self.room.watch.pause(20, session)?;
            for row in visible_rows(table, false).0.into_iter().filter(is_row) {
                if seen.insert(row.element.clone()) && reading::fits(&words_of_row(&row), wanted) {
                    return Ok(true);
                }
            }
            if place >= 100.0 || Instant::now() >= end {
                break;
            }
            place = (place + page).min(100.0);
        }
        area.scroll_to(None, Some(before));
        Ok(place >= 100.0)
    }

    /// The whole text of one thing.
    fn text(&self, number: i64, view: &View) -> Outcome<TextAnswer> {
        let thing = self.thing(Some(number), view, None, false)?;
        if thing.is_secret {
            return Err(Trouble::new(Why::Secret, format!("What is in e{number} is not read.")));
        }
        let facts = uia().read(&thing.element).map_err(|_| Trouble::new(Why::Gone, format!("e{number} is gone. Look again.")))?;
        if thing.is(&["text", "row", "heading"]) {
            let own = [facts.element.value().unwrap_or_default(), facts.name].into_iter().max_by_key(|text| text.len()).unwrap_or_default();
            let whole = if own.chars().count() > thing.name.chars().count() { reader::plain(&own) } else { thing.name };
            return Ok(TextAnswer { length: whole.chars().count(), text: whole.chars().take(LONG_TEXT).collect() });
        }
        let (text, length) = text_of(&facts, LONG_TEXT);
        Ok(TextAnswer { text, length })
    }

    // Pictures

    /// The window with what hangs over it, one point of the picture for each of the screen.
    pub fn photo(&self, view: &View) -> Outcome<Picture> {
        let mut picture = pictures::whole(view.window.handle)?;
        let over = [view.top].into_iter().filter(|top| *top != view.window.handle);
        for part in view.popovers.iter().rev().copied().chain(over) {
            let frame = window::frame(part);
            if let Ok(above) = pictures::whole(part) {
                picture.put(&above, (frame.x - view.window.frame.x) as i64, (frame.y - view.window.frame.y) as i64);
            }
        }
        Ok(picture)
    }

    /// A picture of a window or of one thing in it. Passwords are black, and so are pages that don't say what is in them.
    fn take_picture(&self, question: &Question, session: &str) -> Outcome<PictureAnswer> {
        let (mut view, mut tries) = (self.view(question.window, Some(session))?, 0);
        let most = question.most.unwrap_or(1_280).clamp(64, 2_560) as usize;
        loop {
            let frame = view.window.frame;
            let mut part = Rect::new(0.0, 0.0, frame.width, frame.height);
            if let Some(number) = question.thing {
                let shown = self.thing(Some(number), &view, None, false)?.frame.inset(-8.0, -8.0).intersection(frame);
                if shown.is_null() || shown.width <= 4.0 || shown.height <= 4.0 {
                    return Err(Trouble::new(Why::Gone, format!("e{number} is not visible.")));
                }
                part = shown.offset(-frame.x, -frame.y);
            }
            let mut hidden = self.hidden(&view)?;
            let photo = self.photo(&view)?;
            // Asked again, because the window may have changed in the meantime. Browsers say so a moment later.
            if view.found.values().any(|thing| thing.is_web) {
                std::thread::sleep(Duration::from_millis(60));
            }
            let after = self.view(Some(view.window.number), None)?;
            hidden.extend(self.hidden(&after)?);
            // The mark says what a person sees in the picture, so both have to show the same.
            let is_same = after.state.mark == view.state.mark && (after.window.frame.width, after.window.frame.height) == (frame.width, frame.height);
            if !is_same {
                if tries >= 3 {
                    return Err(Trouble::new(Why::Changed, "The window keeps changing."));
                }
                (tries, view) = (tries + 1, after);
                continue;
            }
            let margin = (window::unit(view.window.handle) - 1.0).max(0.0) * -4.0;
            let mut boxes: Vec<Rect> = Vec::new();
            for place in hidden.iter().map(|place| place.whole().inset(margin, margin).offset(-part.x, -part.y)) {
                if place.intersects(Rect::new(0.0, 0.0, part.width, part.height)) && !boxes.contains(&place) {
                    boxes.push(place);
                }
            }
            let mut picture = photo.part(part);
            // Black before it gets smaller, so that nothing of a secret is mixed into the points around it.
            picture.hide(&boxes, 1.0);
            let picture = picture.shrunk(most);
            let scale = picture.width as f64 / part.width.max(1.0);
            return Ok(PictureAnswer {
                picture: base64(&pictures::jpeg(&picture)?),
                size: [picture.width as i64, picture.height as i64],
                scale: (scale * 1_000.0).round() / 1_000.0,
                hidden: boxes.len(),
                mark: view.state.mark,
            });
        }
    }

    /// What nobody may see in a picture, by its place in the window: in the window itself and in everything over it.
    fn hidden(&self, view: &View) -> Outcome<Vec<Rect>> {
        let is_whole = view.top == view.window.handle && !view.state.has("incomplete") && view.state.more == 0;
        let found: Vec<Rect> = if is_whole {
            view.secrets.iter().copied().chain(view.all_silent.iter().filter(|part| part.is_page).map(|part| part.frame)).collect()
        } else {
            let mut parts = Vec::new();
            for part in [view.window.handle].iter().chain(Some(&view.top).filter(|top| **top != view.window.handle)).chain(&view.popovers) {
                parts.push(Part::read(*part, *part != view.window.handle).map_err(|_| self.slow())?);
            }
            let reader = Reader::read(parts, "", true, Duration::from_secs(3));
            if !reader.is_complete() {
                return Err(Trouble::new(Why::Busy, format!("{} answers too slowly to find the passwords in its window.", self.app.name)));
            }
            reader.reading.secrets.iter().copied().chain(reader.silent.iter().filter(|part| part.is_page).map(|part| part.frame)).collect()
        };
        Ok(found.into_iter().filter(|place| !place.is_null()).map(|place| place.offset(-view.window.frame.x, -view.window.frame.y)).collect())
    }

    /// Where on the keyboard of this app a letter is.
    pub fn layout(&self, letter: char, window: HWND) -> Option<(u16, bool)> {
        super::input::place_of(letter, window::thread_of(window))
    }
}

impl crate::machine::Desk for WinDesk {
    fn app(&self) -> &AppName {
        &self.app
    }

    fn pid(&self) -> Pid {
        self.pid
    }

    fn queue(&self) -> &Queue {
        &self.queue
    }

    fn is_running(&self) -> bool {
        self.is_alive()
    }

    fn look(&self, question: &Question, session: &str) -> Outcome<Value> {
        self.room.watch.check(session)?;
        let view = self.view(question.window, Some(session))?;
        if let Some(number) = question.thing {
            return self.text(number, &view).map(value);
        }
        if let Some(words) = &question.search {
            return self.search(words, &view, session).map(value);
        }
        self.note_what_changed_meanwhile(&view.state);
        self.remember(Some(&view.state));
        Ok(value(view.state))
    }

    fn picture(&self, question: &Question, session: &str) -> Outcome<Value> {
        self.room.watch.check(session)?;
        self.take_picture(question, session).map(value)
    }

    fn step(&self, question: &Question, session: &str) -> Outcome<Value> {
        self.do_step(question, session).map(value)
    }

    fn state(&self, window: Option<i64>, session: &str) -> Outcome<WindowState> {
        self.room.watch.check(session)?;
        Ok(self.view(window, None)?.state)
    }
}

fn closed_part() -> Trouble {
    Trouble::new(Why::Never, "This part of the settings is for the person only.")
}

fn is_closed_page(found: &[Found]) -> bool {
    let is_english = unsafe { GetUserDefaultUILanguage() } & 0x3ff == 0x09;
    let parts: Vec<&str> = found.iter().filter(|thing| thing.role == "heading" || thing.has("selected")).map(|thing| thing.name.as_str()).collect();
    rules::is_closed_part(&parts, is_english)
}

/// Whether the person has this window in front, or something that belongs to it.
pub fn is_in_front(window: HWND) -> bool {
    window::front().is_some_and(|front| front == window || window::is_over(front, window) && !window::is_window(front))
}

fn states(window: &Window) -> Vec<String> {
    let state = if window.is_minimised {
        "minimised"
    } else if !matches!(window::sight(window.handle), Sight::Here) {
        "elsewhere"
    } else if is_in_front(window.handle) {
        "front"
    } else {
        return Vec::new();
    };
    vec![state.into()]
}

fn other_window(window: &Window) -> OtherWindow {
    OtherWindow { window: window.number, title: window.title.clone(), states: states(window), is_modal: window.is_modal }
}

fn restless(memory: &Memory) -> HashSet<i64> {
    memory.changes.iter().filter(|(_, count)| **count >= 3).map(|(number, _)| *number).collect()
}

fn sign(thing: &Found) -> (Element, Sign) {
    (thing.element.clone(), reading::sign(thing))
}

/// The site of a thing that was searched for: that of the page around it, or of the frame in the page.
fn site_of(element: &Element, top: Option<&Element>) -> Option<String> {
    let mut addresses = Vec::new();
    let mut place = uia().read(element).ok();
    for _ in 0..200 {
        let Some(here) = place else { break };
        if here.kind == UIA_DocumentControlTypeId && here.is_web() {
            addresses.push(here.element.value().and_then(|address| site::clean(&address)));
        }
        if Some(&here.element) == top || here.kind == UIA_WindowControlTypeId {
            break;
        }
        place = uia().parent(&here.element);
    }
    site::nested(addresses.iter().rev().map(Option::as_deref))
}

fn words_of_row(row: &Facts) -> String {
    let words = words_inside(row, 20);
    if words.is_empty() { row.name.trim().to_owned() } else { words.join(" | ") }
}

/// Looks for words in the whole window, also in what is scrolled out of sight.
struct Search<'a> {
    found: Vec<Found>,
    long_tables: Vec<Facts>,
    is_complete: bool,
    words: &'a [String],
    visits: usize,
    end: Instant,
}

const MAX_FOUND: usize = 30;
const MAX_VISITS: usize = 12_000;
/// Longer tables are better gone through page by page.
const MAX_ROWS: usize = 60;

impl<'a> Search<'a> {
    fn new(words: &'a [String]) -> Search<'a> {
        Search { found: Vec::new(), long_tables: Vec::new(), is_complete: true, words, visits: 0, end: Instant::now() + Duration::from_secs(3) }
    }

    fn look(&mut self, facts: &Facts, is_web: bool) {
        let mut before = String::new();
        for child in uia().inside(&facts.element).unwrap_or_default() {
            self.visits += 1;
            if self.visits >= MAX_VISITS || self.found.len() >= MAX_FOUND || Instant::now() >= self.end {
                self.is_complete = false;
                return;
            }
            if is_ignored(&child) || is_secret(&child) {
                continue;
            }
            let is_field = [UIA_EditControlTypeId, UIA_ComboBoxControlTypeId].contains(&child.kind) || child.kind == UIA_DocumentControlTypeId && !child.is_web();
            let is_heading = child.heading || child.aria_role == "heading";
            if is_row(&child) {
                let text = words_of_row(&child);
                if !is_secret_value(&text) && self.fits(&text) {
                    self.add(&child, "row", text, is_web);
                }
                if child.kind == UIA_TreeItemControlTypeId {
                    self.look(&child, is_web);
                }
            } else if child.kind == UIA_TextControlTypeId || is_heading {
                let own = child.name.trim();
                let text = if own.is_empty() { words_inside(&child, 20).join(" ") } else { own.to_owned() };
                let is_hidden = is_secret_label(&before) || is_secret_value(&text);
                before.clone_from(&text);
                if !is_hidden && self.fits(&text) {
                    self.add(&child, if is_heading { "heading" } else { "text" }, text, is_web);
                }
                if is_heading {
                    self.look(&child, is_web);
                }
            } else if is_field {
                // Only by its name. Whether what is in it may be told is known only when it is seen together with what stands
                // beside it, and answers to many small questions would spell out a password.
                let name = own_name(&child);
                if !name.is_empty() && !child.words().iter().any(|word| is_secret_name(word)) && self.fits(&name) {
                    let role = if child.kind == UIA_DocumentControlTypeId { "textarea" } else { "field" };
                    self.add(&child, role, name, is_web);
                }
            } else if is_list(&child) && count_of(&child) > MAX_ROWS {
                self.long_tables.push(child);
            } else if is_list(&child) && !is_web && child.scroll.is_some_and(|scroll| scroll.is_down) {
                // Many lists know only the rows that can be seen.
                self.look(&child, is_web);
                self.long_tables.push(child);
            } else if let Some(role) = pressable(&child) {
                let name = own_name(&child);
                let text = if name.is_empty() { words_inside(&child, 8).join(" ") } else { name };
                if self.fits(&text) {
                    self.add(&child, role, text, is_web);
                }
            } else {
                let is_page = child.kind == UIA_DocumentControlTypeId;
                self.look(&child, is_web || is_page);
            }
        }
    }

    fn fits(&self, text: &str) -> bool {
        reading::fits(text, self.words)
    }

    fn add(&mut self, facts: &Facts, role: &str, name: String, is_web: bool) {
        let name: String = name.chars().take(MAX_TEXT).collect();
        self.found.push(Found { is_web, ..Found::new(facts.element.clone(), role, name, facts.frame) });
    }
}

/// How the command of a key is remembered.
pub fn sign_of(key: &Key) -> String {
    format!("{} {:?}", key.code, key.flags)
}
