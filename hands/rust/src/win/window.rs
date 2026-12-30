//! The windows on this PC, as Windows itself knows them. Nothing here asks an app, so one that hangs holds up nobody.

use super::uia::share_apartment;
use crate::geometry::{Point, Rect};
use crate::senses::{Pid, ScreenWindow, WindowId};
use std::sync::OnceLock;
use windows::core::BOOL;
use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, RECT, WPARAM};
use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOUNDS};
use windows::Win32::System::Com::{CoCreateInstance, CLSCTX_ALL};
use windows::Win32::UI::HiDpi::{GetDpiForWindow, SetProcessDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2};
use windows::Win32::UI::Input::KeyboardAndMouse::IsWindowEnabled;
use windows::Win32::UI::Shell::{IVirtualDesktopManager, VirtualDesktopManager};
use windows::Win32::UI::WindowsAndMessaging::*;

pub fn number(window: HWND) -> WindowId {
    window.0 as isize as WindowId
}

pub fn handle(number: WindowId) -> HWND {
    HWND(number as isize as *mut _)
}

/// All windows that belong to no other one, from the front to the back.
pub fn all() -> Vec<HWND> {
    unsafe extern "system" fn note(window: HWND, list: LPARAM) -> BOOL {
        unsafe { &mut *(list.0 as *mut Vec<HWND>) }.push(window);
        true.into()
    }
    let mut list = Vec::new();
    let _ = unsafe { EnumWindows(Some(note), LPARAM(&mut list as *mut _ as isize)) };
    list
}

pub fn children(window: HWND) -> Vec<HWND> {
    unsafe extern "system" fn note(window: HWND, list: LPARAM) -> BOOL {
        unsafe { &mut *(list.0 as *mut Vec<HWND>) }.push(window);
        true.into()
    }
    let mut list = Vec::new();
    let _ = unsafe { EnumChildWindows(Some(window), Some(note), LPARAM(&mut list as *mut _ as isize)) };
    list
}

pub fn title(window: HWND) -> String {
    let mut text = [0u16; 512];
    let length = unsafe { InternalGetWindowText(window, &mut text) };
    String::from_utf16_lossy(&text[..length.max(0) as usize])
}

pub fn class(window: HWND) -> String {
    let mut text = [0u16; 256];
    let length = unsafe { GetClassNameW(window, &mut text) };
    String::from_utf16_lossy(&text[..length.max(0) as usize])
}

pub fn style(window: HWND) -> WINDOW_STYLE {
    WINDOW_STYLE(unsafe { GetWindowLongW(window, GWL_STYLE) } as u32)
}

pub fn extended_style(window: HWND) -> WINDOW_EX_STYLE {
    WINDOW_EX_STYLE(unsafe { GetWindowLongW(window, GWL_EXSTYLE) } as u32)
}

pub fn owner(window: HWND) -> Option<HWND> {
    unsafe { GetWindow(window, GW_OWNER) }.ok().filter(|owner| !owner.is_invalid())
}

/// The window that a question or a palette belongs to in the end.
pub fn first_owner(window: HWND) -> HWND {
    let own = pid(window);
    std::iter::successors(Some(window), |one| owner(*one).filter(|owner| pid(*owner) == own)).take(10).last().unwrap_or(window)
}

pub fn root(window: HWND) -> HWND {
    unsafe { GetAncestor(window, GA_ROOT) }
}

pub fn is_visible(window: HWND) -> bool {
    unsafe { IsWindowVisible(window) }.as_bool()
}

pub fn is_there(window: HWND) -> bool {
    unsafe { IsWindow(Some(window)) }.as_bool()
}

pub fn is_minimised(window: HWND) -> bool {
    unsafe { IsIconic(window) }.as_bool()
}

pub fn is_enabled(window: HWND) -> bool {
    unsafe { IsWindowEnabled(window) }.as_bool()
}

pub fn from_edges(edges: RECT) -> Rect {
    Rect::from_edges(f64::from(edges.left), f64::from(edges.top), f64::from(edges.right), f64::from(edges.bottom))
}

/// The whole window with the clear border around it, that only the pointer notices.
pub fn outer_frame(window: HWND) -> Rect {
    let mut edges = RECT::default();
    let _ = unsafe { GetWindowRect(window, &mut edges) };
    from_edges(edges)
}

/// Where the window is on the screen. One that is minimised lies far outside, and has the size it had before.
pub fn frame(window: HWND) -> Rect {
    if is_minimised(window) {
        let mut placement = WINDOWPLACEMENT { length: size_of::<WINDOWPLACEMENT>() as u32, ..Default::default() };
        if unsafe { GetWindowPlacement(window, &mut placement) }.is_ok() {
            let (now, before) = (outer_frame(window), from_edges(placement.rcNormalPosition));
            return Rect::new(now.x, now.y, before.width, before.height);
        }
    }
    let mut edges = RECT::default();
    let size = size_of::<RECT>() as u32;
    match unsafe { DwmGetWindowAttribute(window, DWMWA_EXTENDED_FRAME_BOUNDS, (&mut edges as *mut RECT).cast(), size) } {
        Ok(()) if edges.right > edges.left => from_edges(edges),
        _ => outer_frame(window),
    }
}

/// How many points of the screen are one point for the eye there.
pub fn unit(window: HWND) -> f64 {
    match unsafe { GetDpiForWindow(window) } {
        0 => 1.0,
        dots => f64::from(dots) / 96.0,
    }
}

pub fn thread_of(window: HWND) -> u32 {
    unsafe { GetWindowThreadProcessId(window, None) }
}

pub fn owner_pid(window: HWND) -> Pid {
    let mut pid = 0;
    unsafe { GetWindowThreadProcessId(window, Some(&mut pid)) };
    pid
}

/// The app that a window belongs to. Apps from the store have a frame around them that belongs to Windows.
pub fn pid(window: HWND) -> Pid {
    let own = owner_pid(window);
    if class(window) != "ApplicationFrameWindow" {
        return own;
    }
    let is_core = |window: &HWND| class(*window) == "Windows.UI.Core.CoreWindow";
    let inside = children(window).into_iter().filter(is_core).map(owner_pid).find(|pid| *pid != own);
    // While it is minimised its inside is a window of its own.
    inside
        .or_else(|| {
            let name = title(window);
            let mut others = all().into_iter().filter(is_core).filter(|other| !name.is_empty() && title(*other) == name);
            others.next().map(owner_pid)
        })
        .unwrap_or(own)
}

fn cloaked(window: HWND) -> bool {
    let mut value = 0u32;
    let _ = unsafe { DwmGetWindowAttribute(window, DWMWA_CLOAKED, (&mut value as *mut u32).cast(), 4) };
    value != 0
}

/// Which desktop a window is on, where somebody has more than one.
pub fn is_elsewhere(window: HWND) -> bool {
    struct Desktops(IVirtualDesktopManager);
    unsafe impl Send for Desktops {}
    unsafe impl Sync for Desktops {}
    static DESKTOPS: OnceLock<Option<Desktops>> = OnceLock::new();
    let desktops = DESKTOPS.get_or_init(|| {
        share_apartment();
        unsafe { CoCreateInstance(&VirtualDesktopManager, None, CLSCTX_ALL) }.ok().map(Desktops)
    });
    let Some(Desktops(desktops)) = desktops else { return false };
    unsafe {
        desktops.IsWindowOnCurrentVirtualDesktop(window).is_ok_and(|is_here| !is_here.as_bool())
            && desktops.GetWindowDesktopId(window).is_ok_and(|desktop| desktop != Default::default())
    }
}

/// Hidden by Windows although the app shows it: a store app that sleeps, or a window on another desktop.
pub enum Sight {
    Here,
    Elsewhere,
    Never,
}

pub fn sight(window: HWND) -> Sight {
    if !is_visible(window) {
        Sight::Never
    } else if !cloaked(window) {
        Sight::Here
    } else if is_elsewhere(window) {
        Sight::Elsewhere
    } else {
        Sight::Never
    }
}

const NOTHING_FOR_PEOPLE: [&str; 12] = [
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "tooltips_class32", "SysShadow", "MSCTFIME UI", "IME", "ForegroundStaging",
    "XamlExplorerHostIslandWindow", "Windows.UI.Core.CoreWindow", "ApplicationManager_ImmersiveShellWindow",
];

/// Whether a person would call this a window of the app: it has a place in the taskbar, or is a dialog.
pub fn is_window(window: HWND) -> bool {
    let (style, extended) = (style(window), extended_style(window));
    let has = |flag: WINDOW_EX_STYLE| extended.contains(flag);
    let has_title = style.contains(WS_CAPTION);
    if !style.contains(WS_VISIBLE) || style.contains(WS_CHILD) || NOTHING_FOR_PEOPLE.contains(&class(window).as_str()) {
        return false;
    }
    if has(WS_EX_APPWINDOW) {
        return true;
    }
    match owner(window) {
        // A dialog, or a window of tools with a title.
        Some(_) => has_title,
        None => !has(WS_EX_TOOLWINDOW) && !has(WS_EX_NOACTIVATE) && (has_title || !title(window).is_empty()),
    }
}

/// What hangs over a window and belongs to it: an open list, a card, or a question without a title of its own.
pub fn popovers(window: HWND) -> Vec<HWND> {
    let (thread, own) = (thread_of(window), pid(window));
    let belongs = |other: HWND| {
        let mut above = owner(other);
        for _ in 0..8 {
            match above {
                Some(one) if one == window => return true,
                Some(one) => above = owner(one),
                None => break,
            }
        }
        // An open list says nothing about its owner.
        owner(other).is_none() && thread_of(other) == thread && class(other) == "ComboLBox"
    };
    all()
        .into_iter()
        .filter(|other| *other != window && is_visible(*other) && !is_window(*other) && pid(*other) == own)
        .filter(|other| !NOTHING_FOR_PEOPLE.contains(&class(*other).as_str()) && class(*other) != MENU && belongs(*other) && matches!(sight(*other), Sight::Here))
        .filter(|other| {
            let frame = frame(*other);
            frame.width > 20.0 && frame.height > 20.0
        })
        .collect()
}

/// The class of every menu that Windows itself draws.
pub const MENU: &str = "#32768";

/// Whether everything else in the app waits until this window was answered.
pub fn is_modal(window: HWND) -> bool {
    is_enabled(window) && owner(window).is_some_and(|owner| is_visible(owner) && !is_enabled(owner))
}

/// Whether a window belongs to another one, directly or through others.
pub fn is_over(window: HWND, below: HWND) -> bool {
    std::iter::successors(owner(window), |above| owner(*above)).take(8).any(|above| above == below)
}

/// The next usual window that lies over this one.
pub fn above(window: HWND) -> Option<HWND> {
    let next = |window: HWND| unsafe { GetWindow(window, GW_HWNDPREV) }.ok().filter(|above| !above.is_invalid());
    let is_usual = |above: &HWND| is_visible(*above) && !extended_style(*above).contains(WS_EX_TOPMOST);
    std::iter::successors(next(window), |above| next(*above)).take(500).find(is_usual)
}

/// Puts a window right under another one, without giving it the keyboard.
pub fn put_under(window: HWND, above: HWND) {
    if is_there(above) {
        let _ = unsafe { SetWindowPos(window, Some(above), 0, 0, 0, 0, SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_NOOWNERZORDER | SWP_ASYNCWINDOWPOS) };
    }
}

pub fn front() -> Option<HWND> {
    let window = unsafe { GetForegroundWindow() };
    (!window.is_invalid()).then_some(window)
}

/// Places count in the real points of the screen, on every screen.
pub fn use_real_points() {
    let _ = unsafe { SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2) };
}

/// Puts a window over all others, without giving it the keyboard.
pub fn lift(window: HWND) {
    let _ = unsafe { SetWindowPos(window, Some(HWND_TOP), 0, 0, 0, 0, SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_ASYNCWINDOWPOS) };
}

/// What can be seen right now. The pointer of the hands covers nothing and takes no clicks.
pub fn on_screen() -> Vec<ScreenWindow> {
    let own = std::process::id();
    all()
        .into_iter()
        .filter(|window| is_visible(*window) && !is_minimised(*window) && !cloaked(*window))
        .filter(|window| !["Progman", "WorkerW"].contains(&class(*window).as_str()))
        .filter_map(|window| {
            let (frame, pid) = (frame(window), pid(window));
            let style = extended_style(window);
            let level = i32::from(style.contains(WS_EX_TOPMOST)) * 25;
            (!(pid == own && style.contains(WS_EX_TRANSPARENT)) && frame.width > 0.0 && frame.height > 0.0).then(|| ScreenWindow { id: number(window), pid, level, frame })
        })
        .collect()
}

/// The app that a click at this place reaches.
pub fn app_at(point: Point) -> Option<Pid> {
    let window = unsafe { WindowFromPoint(POINT { x: point.x as i32, y: point.y as i32 }) };
    (!window.is_invalid()).then(|| pid(root(window)))
}

/// Asks a window something, for as long as its app answers within a moment.
pub fn ask(window: HWND, message: u32, w: usize, l: isize) -> Option<isize> {
    let mut answer = 0;
    let sent: LRESULT = unsafe { SendMessageTimeoutW(window, message, WPARAM(w), LPARAM(l), SMTO_ABORTIFHUNG, 400, Some(&mut answer)) };
    (sent.0 != 0).then_some(answer as isize)
}

/// Whether the app takes in what is sent to it.
pub fn is_hung(window: HWND) -> bool {
    unsafe { IsHungAppWindow(window) }.as_bool()
}

pub fn focus_in(thread: u32) -> Option<HWND> {
    let mut info = GUITHREADINFO { cbSize: size_of::<GUITHREADINFO>() as u32, ..Default::default() };
    unsafe { GetGUIThreadInfo(thread, &mut info) }.ok()?;
    [info.hwndFocus, info.hwndActive].into_iter().find(|window| !window.is_invalid())
}
