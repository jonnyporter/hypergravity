//! The menus of a window. Those that Windows itself draws can be read and used without opening them. All others have to
//! be open for that.

use super::uia::{uia, Facts};
use super::window::{self, ask};
use crate::answer::Choice;
use crate::element::Element;
use crate::geometry::Point;
use crate::key::Key;
use crate::menu::{best, Entry};
use crate::trouble::{Outcome, Trouble};
use std::collections::HashSet;
use std::time::{Duration, Instant};
use windows::core::PWSTR;
use windows::Win32::Foundation::{HWND, LPARAM, RECT, WPARAM};
use windows::Win32::UI::Accessibility::*;
use windows::Win32::UI::WindowsAndMessaging::*;

/// Asks an open menu which one it is.
const GET_MENU: u32 = 0x01e1;

/// How an entry is used.
#[derive(Clone, Debug)]
pub enum Way {
    /// By the number that the app gave it, or by its place where the app wants that.
    Command { window: isize, number: usize },
    Place { window: isize, menu: isize, place: usize },
    /// An entry of a list that opens, while it stays closed.
    List { window: isize, index: usize },
    /// By the thing itself, in an open menu.
    Live(Element),
}

#[derive(Clone, Debug)]
pub struct Item {
    pub entry: Entry,
    pub way: Way,
    submenu: Option<isize>,
}

impl Item {
    pub fn new(entry: Entry, way: Way) -> Item {
        Item { entry, way, submenu: None }
    }

    pub fn press(&self) -> bool {
        match &self.way {
            Way::Command { window, number } => post(*window, WM_COMMAND, *number, 0),
            Way::Place { window, menu, place } => post(*window, WM_MENUCOMMAND, *place, *menu),
            Way::List { window, index } => super::controls::pick(*window, *index),
            Way::Live(element) => element.invoke() || element.select() || element.toggle() || element.expand(),
        }
    }

    pub fn live(facts: &Facts) -> Item {
        let (title, key) = Entry::read(&facts.name);
        let entry = Entry {
            title,
            shortcut: key.or_else(|| Key::written(&facts.accelerator)),
            is_enabled: facts.is_enabled,
            has_mark: facts.toggle == Some(1) || facts.selected == Some(true),
            has_more: facts.expand.is_some_and(|state| state != 3),
        };
        Item::new(entry, Way::Live(facts.element.clone()))
    }
}

fn post(window: isize, message: u32, w: usize, l: isize) -> bool {
    unsafe { PostMessageW(Some(HWND(window as *mut _)), message, WPARAM(w), LPARAM(l)) }.is_ok()
}

fn read(window: HWND, menu: HMENU) -> Vec<Item> {
    let mut about = MENUINFO { cbSize: size_of::<MENUINFO>() as u32, fMask: MIM_STYLE, ..Default::default() };
    let _ = unsafe { GetMenuInfo(menu, &mut about) };
    let is_by_place = about.dwStyle.contains(MNS_NOTIFYBYPOS);
    let count = unsafe { GetMenuItemCount(Some(menu)) }.max(0) as u32;
    (0..count)
        .filter_map(|place| {
            let mut text = [0u16; 512];
            let mut info = MENUITEMINFOW {
                cbSize: size_of::<MENUITEMINFOW>() as u32,
                fMask: MIIM_STRING | MIIM_STATE | MIIM_ID | MIIM_SUBMENU | MIIM_FTYPE,
                dwTypeData: PWSTR(text.as_mut_ptr()),
                cch: text.len() as u32 - 1,
                ..Default::default()
            };
            unsafe { GetMenuItemInfoW(menu, place, true, &mut info) }.ok()?;
            let (title, shortcut) = Entry::read(&String::from_utf16_lossy(&text[..(info.cch as usize).min(text.len())]));
            if title.is_empty() || info.fType.contains(MFT_SEPARATOR) {
                return None;
            }
            let submenu = (!info.hSubMenu.is_invalid()).then_some(info.hSubMenu.0 as isize);
            let entry = Entry {
                title,
                shortcut,
                is_enabled: !info.fState.contains(MFS_DISABLED),
                has_mark: info.fState.contains(MFS_CHECKED),
                has_more: submenu.is_some(),
            };
            let window = window.0 as isize;
            let way = if is_by_place {
                Way::Place { window, menu: menu.0 as isize, place: place as usize }
            } else {
                Way::Command { window, number: info.wID as usize }
            };
            Some(Item { entry, way, submenu })
        })
        .collect()
}

pub struct Found {
    pub item: Option<Item>,
    /// The path as it is written in the menus.
    pub path: Vec<String>,
    pub choices: Vec<Choice>,
}

/// The menus at the top of a window, as Windows itself has them.
pub struct Menus {
    window: HWND,
    menu: HMENU,
}

impl Menus {
    pub fn of(window: HWND) -> Option<Menus> {
        let menu = unsafe { GetMenu(window) };
        let menus = Menus { window, menu };
        (!menu.is_invalid() && !menus.titles().is_empty()).then_some(menus)
    }

    /// The app brings its menus up to date when somebody is about to open them.
    fn inside(&self, menu: isize, place: usize) -> Vec<Item> {
        let menu = HMENU(menu as *mut _);
        ask(self.window, WM_INITMENUPOPUP, menu.0 as usize, place as isize);
        let items = read(self.window, menu);
        ask(self.window, WM_UNINITMENUPOPUP, menu.0 as usize, 0);
        items
    }

    fn all(&self) -> Vec<Item> {
        ask(self.window, WM_INITMENU, self.menu.0 as usize, 0);
        read(self.window, self.menu)
    }

    pub fn titles(&self) -> Vec<Item> {
        read(self.window, self.menu)
    }

    pub fn names(&self) -> Vec<Choice> {
        self.titles().iter().map(|item| item.entry.choice()).collect()
    }

    /// The command at the end of a path such as `["File", "Export", "PDF"]`, or what there is to choose from.
    pub fn find(&self, path: &[String]) -> Outcome<Found> {
        walk(path, self.all(), |item, place| item.submenu.map(|menu| self.inside(menu, place)))
    }

    /// The command that has this key. `last` is the way to it the last time.
    pub fn command(&self, key: &Key, last: Option<&Vec<String>>) -> Option<(Vec<String>, Item)> {
        fn look(menus: &Menus, items: Vec<Item>, path: &[String], key: &Key, depth: usize, end: Instant) -> Option<(Vec<String>, Item)> {
            for (place, item) in items.into_iter().enumerate() {
                if Instant::now() > end {
                    return None;
                }
                let here = || path.iter().cloned().chain([item.entry.title.clone()]).collect::<Vec<_>>();
                match item.submenu {
                    Some(menu) if depth < 4 => {
                        if let Some(found) = look(menus, menus.inside(menu, place), &here(), key, depth + 1, end) {
                            return Some(found);
                        }
                    }
                    None if item.entry.shortcut.as_ref().is_some_and(|written| key.is_same_as(written)) => return Some((here(), item)),
                    _ => {}
                }
            }
            None
        }
        if let Some(Found { item: Some(item), path, .. }) = last.and_then(|last| self.find(last).ok()) {
            if item.entry.shortcut.as_ref().is_some_and(|written| key.is_same_as(written)) {
                return Some((path, item));
            }
        }
        look(self, self.all(), &[], key, 0, Instant::now() + Duration::from_secs(2))
    }
}

/// Goes down a path of names, menu by menu.
pub fn walk(path: &[String], first: Vec<Item>, mut inside: impl FnMut(&Item, usize) -> Option<Vec<Item>>) -> Outcome<Found> {
    let (mut items, mut names) = (first, Vec::new());
    for (depth, name) in path.iter().enumerate() {
        let titles: Vec<&str> = items.iter().map(|item| item.entry.title.as_str()).collect();
        let Some(index) = best(name, &titles, true) else {
            let what = if depth == 0 { "menu " } else { "" };
            return Err(Trouble::unclear(format!("There is no {what}{name}. There are: {}.", titles[..titles.len().min(40)].join(", "))));
        };
        let item = items.swap_remove(index);
        names.push(item.entry.title.clone());
        match inside(&item, index) {
            Some(next) => items = next,
            None if depth + 1 == path.len() => return Ok(Found { item: Some(item), path: names, choices: Vec::new() }),
            None => return Err(Trouble::unclear(format!("{} has no more entries.", item.entry.title))),
        }
    }
    Ok(Found { item: None, path: names, choices: items.iter().map(|item| item.entry.choice()).collect() })
}

/// Where on the screen a menu with this name can be opened.
pub fn place_of(window: HWND, title: &str) -> Option<Point> {
    if let Some(menus) = Menus::of(window) {
        let titles: Vec<String> = menus.titles().into_iter().map(|item| item.entry.title).collect();
        let index = best(title, &titles, true)?;
        let mut edges = RECT::default();
        unsafe { GetMenuItemRect(Some(window), menus.menu, index as u32, &mut edges) }.ok()?;
        return Some(Point::new(f64::from(edges.left + edges.right) / 2.0, f64::from(edges.top + edges.bottom) / 2.0));
    }
    let bar = live_bar(&uia().of_window(window).ok()?.element)?;
    let titles: Vec<String> = bar.iter().map(|item| Entry::read(&item.name).0).collect();
    Some(bar[best(title, &titles, true)?].frame.middle())
}

/// The menus and lists that lie open in a page.
pub fn in_page(top: HWND) -> Vec<Element> {
    let Ok(facts) = uia().of_window(top) else { return Vec::new() };
    let found = uia().all_inside(&facts.element, &[UIA_MenuControlTypeId, UIA_ListControlTypeId]);
    found.into_iter().filter(|facts| facts.is_web() && !facts.is_offscreen).map(|facts| facts.element).collect()
}

/// The menus of a window, and not those of a thing in it.
pub fn is_bar(facts: &Facts) -> bool {
    facts.kind == UIA_MenuBarControlTypeId && facts.identifier != "SystemMenuBar" || facts.kind == UIA_MenuControlTypeId && facts.framework == "WPF" && facts.class == "Menu"
}

/// The menus that an app draws itself, at the top of its window.
pub fn live_bar(top: &Element) -> Option<Vec<Facts>> {
    fn look(element: &Element, depth: usize) -> Option<Vec<Facts>> {
        let parts = uia().inside(element).ok()?;
        if let Some(bar) = parts.iter().find(|part| is_bar(part)) {
            let items: Vec<Facts> = uia().inside(&bar.element).ok()?.into_iter().filter(|part| part.kind == UIA_MenuItemControlTypeId).collect();
            if !items.is_empty() {
                return Some(items);
            }
        }
        let is_place = |part: &&Facts| {
            !part.is_web() && [UIA_PaneControlTypeId, UIA_CustomControlTypeId, UIA_GroupControlTypeId, UIA_WindowControlTypeId].contains(&part.kind)
        };
        if depth == 0 {
            return None;
        }
        parts.iter().filter(is_place).take(12).find_map(|part| look(&part.element, depth - 1))
    }
    look(top, 4)
}

/// Every window that an app has right now, to see later which one is new.
pub fn windows_of(pid: u32) -> HashSet<isize> {
    window::all().into_iter().filter(|other| window::is_visible(*other) && window::pid(*other) == pid).map(|other| other.0 as isize).collect()
}

/// A menu that is open.
pub struct Open {
    pub items: Vec<Item>,
    /// The window that it is drawn in, when it has one of its own.
    window: Option<HWND>,
    is_drawn_by_windows: bool,
}

/// Looks for a menu that opened after `before` was noted: one that Windows draws, one in a window of its own, or one that
/// opened inside of `thing`.
pub fn opened(pid: u32, before: &HashSet<isize>, thing: Option<&Element>) -> Option<Open> {
    let is_new = |window: &HWND| !before.contains(&(window.0 as isize)) && window::is_visible(*window) && window::pid(*window) == pid;
    for window in window::all().into_iter().filter(is_new) {
        let is_drawn_by_windows = window::class(window) == window::MENU;
        let items = if is_drawn_by_windows {
            let menu = HMENU(ask(window, GET_MENU, 0, 0)? as *mut _);
            let mut items = read(window, menu);
            // Only the open menu itself brings the command about.
            let live = uia().window(window).map(|(_, parts)| parts).unwrap_or_default();
            for item in &mut items {
                if let Some(facts) = live.iter().find(|facts| Entry::read(&facts.name).0 == item.entry.title) {
                    item.way = Way::Live(facts.element.clone());
                }
            }
            items
        } else {
            let Ok(facts) = uia().of_window(window) else { continue };
            entries(&facts.element)
        };
        if !items.is_empty() {
            return Some(Open { items, window: Some(window), is_drawn_by_windows });
        }
    }
    let items = entries(thing?);
    (!items.is_empty()).then_some(Open { items, window: None, is_drawn_by_windows: false })
}

fn entries(element: &Element) -> Vec<Item> {
    let found = uia().all_inside(element, &[UIA_MenuItemControlTypeId, UIA_ListItemControlTypeId]);
    found.iter().filter(|facts| !facts.name.trim().is_empty()).map(Item::live).collect()
}

impl Open {
    /// A menu that a page draws in itself. None when there is nothing in it.
    pub fn in_page(menu: &Element) -> Option<Open> {
        let items = entries(menu);
        (!items.is_empty()).then_some(Open { items, window: None, is_drawn_by_windows: false })
    }

    pub fn is_there(&self) -> bool {
        self.window.is_some_and(|window| window::is_there(window) && window::is_visible(window))
    }

    /// Closes it without choosing anything.
    pub fn close(&self, thing: Option<&Element>) {
        if let Some(window) = self.window.filter(|_| self.is_there()) {
            let escape = usize::from(crate::key::ESCAPE);
            if self.is_drawn_by_windows {
                post(window.0 as isize, WM_KEYDOWN, escape, 1);
            } else if !thing.is_some_and(Element::collapse) {
                post(window.0 as isize, WM_KEYDOWN, escape, 1);
                post(window.0 as isize, WM_KEYUP, escape, 1);
            }
        } else if self.window.is_none() {
            thing.map(Element::collapse);
        }
    }
}
