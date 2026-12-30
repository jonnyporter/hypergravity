//! Choosing: an entry of a list that opens, of the menu that belongs to a thing, or of the menus of the window.

use super::menus::{self, Item, Menus, Open, Way};
use super::steps::{clipboard_trouble, gone, place_of, secret, Step};
use super::uia::{uia, Facts};
use super::{controls, input};
use crate::answer::{Choice, Meaning, StepAnswer};
use crate::element::Element;
use crate::menu::{best, Entry};
use crate::reading::Found;
use crate::trouble::{Outcome, Trouble};
use std::collections::HashSet;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};
use windows::Win32::UI::Accessibility::{UIA_ListItemControlTypeId, UIA_MenuItemControlTypeId};

/// How many menus were opened until now.
static OPENED: AtomicUsize = AtomicUsize::new(0);

fn pick(option: &str, items: &[Item]) -> Outcome<Item> {
    // Only these words, and not something that begins so: whoever judged this step judged the name that was given.
    let titles: Vec<&str> = items.iter().map(|item| item.entry.title.as_str()).collect();
    match best(option, &titles, false) {
        Some(index) => Ok(items[index].clone()),
        None => Err(Trouble::unclear(format!("There is no {option}. There are: {}.", titles[..titles.len().min(60)].join(", ")))),
    }
}

fn may_use(item: &Item, name: &str, may_use_clipboard: bool) -> Outcome<()> {
    if !item.entry.is_enabled {
        return Err(Trouble::impossible(format!("{name} is switched off.")));
    }
    if item.entry.uses_clipboard() && !may_use_clipboard { Err(clipboard_trouble()) } else { Ok(()) }
}

fn meaning(item: &Item) -> Meaning {
    Meaning { name: Some(item.entry.title.clone()), clipboard: item.entry.uses_clipboard().then_some(true), ..Meaning::of("menu") }
}

impl Step<'_> {
    fn may_use_clipboard(&self) -> bool {
        self.question.clipboard == Some(true)
    }

    pub fn choose(&mut self, answer: &mut StepAnswer) -> Outcome<()> {
        let question = self.question;
        if let Some(path) = &question.path {
            return self.command(path, answer);
        }
        let thing = self.desk.thing(question.thing, &self.view, question.expect.as_ref(), false)?;
        if thing.has("disabled") {
            return Err(Trouble::impossible(format!("\"{}\" is switched off.", thing.name)));
        }
        if thing.is_secret {
            return Err(secret());
        }
        let facts = uia().read(&thing.element).map_err(|_| gone(question.thing))?;
        let option = question.option.as_deref().filter(|option| !option.is_empty());
        let closed = closed_entries(&thing, &facts);
        answer.how = "open".into();
        let Some(option) = option else {
            let list = |items: &[Item]| items.iter().map(|item| item.entry.choice()).collect::<Vec<Choice>>();
            answer.choices = Some(match &closed {
                Some(items) => list(items),
                None => self.open(&thing, &facts, false, |_, items| Ok(list(items)))?,
            });
            return Ok(());
        };
        if question.only_says() {
            let item = match &closed {
                Some(items) => pick(option, items)?,
                None => self.open(&thing, &facts, false, |_, items| pick(option, items))?,
            };
            answer.means = Some(Meaning { thing: question.thing, ..meaning(&item) });
            return Ok(());
        }
        let may_use_clipboard = self.may_use_clipboard();
        if let Some(items) = &closed {
            if let Ok(item) = pick(option, items) {
                may_use(&item, &item.entry.title, may_use_clipboard)?;
                let (title, element) = (item.entry.title.clone(), thing.element.clone());
                if thing.value.as_deref() == Some(title.as_str()) {
                    answer.how = "nothing".into();
                    return Ok(());
                }
                self.perform(move || item.press())?;
                let shown = move || element.value().filter(|value| !value.is_empty()).or_else(|| element.chosen());
                if self.wait(240, || shown().is_some_and(|value| value == title))? {
                    answer.how = "value".into();
                    return Ok(());
                }
            } else if thing.role == "popup" {
                pick(option, items)?;
            }
        }
        if thing.role == "combobox" {
            let number = question.thing.unwrap_or_default();
            answer.how = self.fill(number, &thing, option, answer)?.into();
            return Ok(());
        }
        self.open(&thing, &facts, true, |step, items| {
            let item = pick(option, items)?;
            may_use(&item, &item.entry.title, may_use_clipboard)?;
            step.perform(move || item.press()).map(|_| ())
        })
    }

    /// A menu lies over everything on the screen, so this waits for a moment in which the person does nothing.
    fn wait_for_quiet(&self) -> Outcome<()> {
        let end = Instant::now() + Duration::from_secs(10);
        while self.watch().senses.idle() < 0.5 && Instant::now() < end {
            self.pause(50)?;
        }
        Ok(())
    }

    /// Opens a menu, does something with its entries, and closes it again if it is still there. `picks`: one of the
    /// entries is pressed, and that closes it.
    fn open<T>(&mut self, thing: &Found, facts: &Facts, picks: bool, work: impl FnOnce(&mut Self, &[Item]) -> Outcome<T>) -> Outcome<T> {
        self.wait_for_quiet()?;
        let before = menus::windows_of(self.desk.pid);
        let in_page = if thing.is_web { menus::in_page(self.view.top) } else { Vec::new() };
        let in_page = thing.is_web.then_some(&*in_page);
        let number = OPENED.fetch_add(1, Ordering::Relaxed) + 1;
        let element = thing.element.clone();
        if thing.is(&["popup", "menu", "combobox"]) {
            let can_expand = facts.expand.is_some();
            self.perform(move || can_expand && element.expand() || element.invoke())?;
        } else if facts.framework == "Win32" {
            self.click_for_menu(thing)?;
        } else {
            self.perform(move || element.show_menu())?;
        }
        let opened = self.wait_for_menu(&before, in_page, &thing.element, Duration::from_millis(500))?;
        let opened = match opened {
            Some(opened) => opened,
            None => {
                // An app that still answers isn't busy, so nothing will open later by itself, and another way opens it.
                if !thing.is(&["popup", "menu", "combobox"]) && facts.framework != "Win32" {
                    self.click_for_menu(thing)?;
                }
                match self.wait_for_menu(&before, in_page, &thing.element, Duration::from_millis(1_500))? {
                    Some(opened) => opened,
                    None => {
                        self.close_late(before, thing.element.clone(), number);
                        return Err(Trouble::impossible(format!("\"{}\" opened no menu.", thing.name)));
                    }
                }
            }
        };
        let result = work(self, &opened.items);
        if picks && result.is_ok() {
            // An entry that was picked closes the menu itself, after a moment.
            let end = Instant::now() + Duration::from_millis(500);
            while opened.is_there() && Instant::now() < end {
                std::thread::sleep(Duration::from_millis(10));
            }
        }
        if !picks || result.is_err() || opened.is_there() {
            opened.close(Some(&thing.element));
        }
        result
    }

    fn click_for_menu(&mut self, thing: &Found) -> Outcome<()> {
        self.must_be_on_screen()?;
        let place = place_of(thing, &self.view)?;
        self.begin(false)?;
        let part = self.view.part_at(place).unwrap_or(self.view.top);
        let (watch, session) = (self.watch(), self.session);
        input::click(part, place, 1, true, &move |milliseconds| watch.pause(milliseconds, session))
    }

    /// `in_page`: what lay open in the page before, when it may open there.
    fn wait_for_menu(&self, before: &HashSet<isize>, in_page: Option<&[Element]>, thing: &Element, patience: Duration) -> Outcome<Option<Open>> {
        let end = Instant::now() + patience;
        loop {
            if let Some(opened) = menus::opened(self.desk.pid, before, Some(thing)) {
                return Ok(Some(opened));
            }
            if let Some(known) = in_page {
                let new = menus::in_page(self.view.top).into_iter().filter(|menu| !known.contains(menu));
                if let Some(opened) = new.filter_map(|menu| Open::in_page(&menu)).next() {
                    return Ok(Some(opened));
                }
            }
            if Instant::now() > end {
                return Ok(None);
            }
            self.pause(10)?;
        }
    }

    /// An app that is busy opens its menu later, when nobody waits for it any more. It must not stay open. One that comes
    /// right after a click of the person is theirs.
    fn close_late(&self, before: HashSet<isize>, thing: Element, number: usize) {
        let (senses, pid) = (self.watch().senses.clone(), self.desk.pid);
        std::thread::spawn(move || {
            let end = Instant::now() + Duration::from_secs(10);
            while Instant::now() < end && OPENED.load(Ordering::Relaxed) == number {
                std::thread::sleep(Duration::from_millis(50));
                if let Some(late) = menus::opened(pid, &before, None) {
                    if senses.idle() > 0.5 {
                        late.close(Some(&thing));
                    }
                    return;
                }
            }
        });
    }

    // The menus of the window

    fn command(&mut self, path: &[String], answer: &mut StepAnswer) -> Outcome<()> {
        if let Some(menus) = Menus::of(self.view.window.handle) {
            if path.is_empty() {
                answer.choices = Some(menus.names());
                return Ok(());
            }
            let found = menus.find(path)?;
            return self.use_command(found, answer);
        }
        let bar = uia().of_window(self.view.window.handle).ok().and_then(|top| menus::live_bar(&top.element));
        let Some(bar) = bar else { return Err(Trouble::impossible("This app has no menus.")) };
        if path.is_empty() {
            answer.choices = Some(bar.iter().map(|item| Item::live(item).entry.choice()).collect());
            return Ok(());
        }
        self.wait_for_quiet()?;
        let mut open: Vec<(Open, Element)> = Vec::new();
        let result = self.walk_live(path, bar.iter().map(Item::live).collect(), &mut open).and_then(|found| self.use_command(found, answer));
        for (menu, thing) in open.iter().rev() {
            if menu.is_there() || result.is_err() || answer.choices.is_some() || self.question.only_says() {
                menu.close(Some(thing));
            }
        }
        result
    }

    /// Menus that an app draws itself have entries only while they are open.
    fn walk_live(&mut self, path: &[String], first: Vec<Item>, open: &mut Vec<(Open, Element)>) -> Outcome<menus::Found> {
        let mut trouble = None;
        let found = menus::walk(path, first, |item, _| {
            let Way::Live(element) = item.way.clone() else { return None };
            if !item.entry.has_more {
                return None;
            }
            let (before, thing) = (menus::windows_of(self.desk.pid), element.clone());
            let opened = self.perform(move || element.expand()).and_then(|_| self.wait_for_menu(&before, None, &thing, Duration::from_secs(2)));
            match opened {
                Ok(Some(menu)) => {
                    let items = menu.items.clone();
                    open.push((menu, thing));
                    Some(items)
                }
                Ok(None) => {
                    trouble = Some(Trouble::impossible(format!("The menu {} is empty.", item.entry.title)));
                    None
                }
                Err(why) => {
                    trouble = Some(why);
                    None
                }
            }
        });
        trouble.map_or(found, Err)
    }

    fn use_command(&mut self, found: menus::Found, answer: &mut StepAnswer) -> Outcome<()> {
        let Some(item) = found.item else {
            answer.choices = Some(found.choices);
            return Ok(());
        };
        let path = found.path.join(" > ");
        answer.means = Some(Meaning { path: Some(found.path), ..meaning(&item) });
        if self.question.only_says() {
            return Ok(());
        }
        if item.entry.uses_clipboard() && !self.may_use_clipboard() {
            return Err(clipboard_trouble());
        }
        may_use(&item, &path, true)?;
        answer.how = "menu".into();
        self.perform(move || item.press())?;
        self.pause(80)
    }
}

/// The entries of a list that opens, as far as they can be known while it is closed.
fn closed_entries(thing: &Found, facts: &Facts) -> Option<Vec<Item>> {
    if !thing.is(&["popup", "combobox"]) {
        return None;
    }
    if let Some(names) = controls::names_of_list(facts) {
        let entry = |title: String| Entry { title, is_enabled: true, ..Entry::default() };
        let item = |(index, title)| Item::new(entry(title), Way::List { window: facts.window, index });
        return Some(names.into_iter().enumerate().map(item).collect());
    }
    let items = uia().all_inside(&thing.element, &[UIA_ListItemControlTypeId, UIA_MenuItemControlTypeId]);
    let items: Vec<Item> = items.iter().filter(|item| !item.name.trim().is_empty() && item.selected.is_some()).map(Item::live).collect();
    (!items.is_empty()).then_some(items)
}
