//! What Windows itself draws and what scrolls: used by asking it, without opening or pressing anything.

use super::input::{bar, turn};
use super::uia::Facts;
use super::window::{self, ask};
use windows::Win32::Foundation::{HWND, LPARAM, WPARAM};
use windows::Win32::UI::WindowsAndMessaging::*;

fn handle(facts: &Facts) -> HWND {
    HWND(facts.window as *mut _)
}

/// Tells whoever a part belongs to what happened to it, as it would do itself.
fn tell(part: HWND, note: u32) {
    let Ok(parent) = (unsafe { GetParent(part) }) else { return };
    let number = unsafe { GetDlgCtrlID(part) } as u32 & 0xffff;
    ask(parent, WM_COMMAND, (note << 16 | number) as usize, part.0 as isize);
}

// Buttons

/// Presses a button as it does itself: it tells the window around it. A click by name would first bring its app to life.
/// Says whether it is such a button at all.
pub fn push(facts: &Facts) -> bool {
    let window = handle(facts);
    let is_push = facts.window != 0 && facts.class == "Button" && [BS_PUSHBUTTON, BS_DEFPUSHBUTTON].contains(&(window::style(window).0 as i32 & BS_TYPEMASK));
    let Ok(parent) = (unsafe { GetParent(window) }) else { return false };
    let number = unsafe { GetDlgCtrlID(window) } as usize & 0xffff;
    is_push && unsafe { PostMessageW(Some(parent), WM_COMMAND, WPARAM(number | (BN_CLICKED as usize) << 16), LPARAM(window.0 as isize)) }.is_ok()
}

// Lists that open

/// The entries of a list that opens, when Windows draws it. They are read and chosen while it stays closed.
pub fn names_of_list(facts: &Facts) -> Option<Vec<String>> {
    let window = handle(facts);
    let class = facts.class.to_uppercase();
    if facts.window == 0 || facts.framework != "Win32" || !class.contains("COMBOBOX") {
        return None;
    }
    let style = window::style(window).0;
    let is_drawn_by_app = style & (CBS_OWNERDRAWFIXED | CBS_OWNERDRAWVARIABLE) as u32 != 0;
    if is_drawn_by_app && style & CBS_HASSTRINGS as u32 == 0 {
        return None;
    }
    let count = ask(window, CB_GETCOUNT, 0, 0)?.clamp(0, 2_000) as usize;
    let name = |index: usize| {
        let length = ask(window, CB_GETLBTEXTLEN, index, 0).filter(|length| (0..4_096).contains(length))?;
        let mut text = vec![0u16; length as usize + 1];
        let length = ask(window, CB_GETLBTEXT, index, text.as_mut_ptr() as isize).filter(|length| *length >= 0)?;
        Some(String::from_utf16_lossy(&text[..(length as usize).min(text.len())]))
    };
    let names: Vec<String> = (0..count).map_while(name).collect();
    (!names.is_empty()).then_some(names)
}

pub fn pick(window: isize, index: usize) -> bool {
    let window = HWND(window as *mut _);
    let is_there = ask(window, CB_SETCURSEL, index, 0) == Some(index as isize);
    if is_there {
        tell(window, CBN_SELENDOK);
        tell(window, CBN_SELCHANGE);
    }
    is_there
}

// Sliders

const TB_THUMBPOSITION: usize = 4;
const TB_ENDTRACK: usize = 8;
const TBM_GETPOS: u32 = 0x0400;

/// A slider that was moved from outside does not say so to its app.
pub fn tell_about_slider(facts: &Facts) {
    if facts.window == 0 || facts.class != "msctls_trackbar32" {
        return;
    }
    let slider = handle(facts);
    let (Ok(parent), Some(place)) = (unsafe { GetParent(slider) }, ask(slider, TBM_GETPOS, 0, 0)) else { return };
    let message = if window::style(slider).0 & 2 != 0 { WM_VSCROLL } else { WM_HSCROLL };
    ask(parent, message, TB_THUMBPOSITION | (place as usize & 0xffff) << 16, slider.0 as isize);
    ask(parent, message, TB_ENDTRACK, slider.0 as isize);
}

// What scrolls

pub enum Scrolled {
    /// It can't go any further this way.
    AtTheEnd,
    /// It was told to move, and was here before.
    From(f64),
    Unknown,
}

fn has_bar(facts: &Facts, is_across: bool) -> bool {
    let wanted = if is_across { WS_HSCROLL } else { WS_VSCROLL };
    facts.window != 0 && window::style(handle(facts)).contains(wanted)
}

/// How far something is scrolled, in percent. None when it doesn't scroll this way.
pub fn position(facts: &Facts, is_across: bool) -> Option<f64> {
    if facts.scroll.is_some_and(|scroll| if is_across { scroll.is_across } else { scroll.is_down }) {
        let (across, down) = facts.element.scrolled()?;
        return Some(if is_across { across } else { down }).filter(|percent| *percent >= 0.0);
    }
    if !has_bar(facts, is_across) {
        return None;
    }
    bar(handle(facts), is_across).map(|bar| bar.percent())
}

pub fn scroll(area: &Facts, word: &str, pages: f64) -> Scrolled {
    let (is_across, is_back) = (["left", "right"].contains(&word), ["up", "left", "top"].contains(&word));
    let Some(now) = position(area, is_across) else { return Scrolled::Unknown };
    if if is_back { now <= 0.01 } else { now >= 99.99 } {
        return Scrolled::AtTheEnd;
    }
    let is_to_the_end = word == "top" || word == "bottom";
    if area.scroll.is_some() {
        let Some((across, down)) = area.element.scroll_view() else { return Scrolled::Unknown };
        let view = if is_across { across } else { down }.clamp(0.01, 99.99);
        let step = pages * 0.9 * view / (100.0 - view) * 100.0;
        let to = match (is_to_the_end, is_back) {
            (true, true) => 0.0,
            (true, false) => 100.0,
            (false, true) => (now - step).max(0.0),
            (false, false) => (now + step).min(100.0),
        };
        let (across, down) = if is_across { (Some(to), None) } else { (None, Some(to)) };
        return if area.element.scroll_to(across, down) { Scrolled::From(now) } else { Scrolled::Unknown };
    }
    let window = handle(area);
    let (command, count) = match (is_to_the_end, is_back, pages < 1.0) {
        (true, true, _) => (SB_TOP, 1),
        (true, false, _) => (SB_BOTTOM, 1),
        (false, true, false) => (SB_PAGEUP, pages.round() as usize),
        (false, false, false) => (SB_PAGEDOWN, pages.round() as usize),
        (false, _, true) => {
            let lines = bar(window, is_across).map_or(3.0, |bar| f64::from(bar.page) * pages).clamp(1.0, 100.0);
            (if is_back { SB_LINEUP } else { SB_LINEDOWN }, lines as usize)
        }
    };
    if (0..count).all(|_| turn(window, is_across, command)) { Scrolled::From(now) } else { Scrolled::Unknown }
}
