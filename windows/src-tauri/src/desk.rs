//! The windows of the app, as `Desk.swift` keeps them on the Mac: the main window, windows of
//! their own for a session, a file or a request, the fixed ones, and the panels that float above
//! every app. Also the mark in the tray and the shortcuts that work everywhere.

use crate::mark::tray_mark;
use crate::{desktop, require_trusted, trusted_url, AppState};
use base64::Engine;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::image::Image;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::webview::NewWindowResponse;
use tauri::window::Color;
use tauri::{
    AppHandle, Emitter, LogicalSize, Manager, Monitor, PhysicalPosition, PhysicalSize, Rect, State, WebviewUrl,
    WebviewWindow, WebviewWindowBuilder,
};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};

const TRAY: &str = "hypergravity-tray";
/// Around a panel its window has room for the shadow that the page draws. The page has the same
/// number in `panels.css`.
const SHADOW: f64 = 24.0;
/// A click on the mark takes the focus from the panel, which closes it, and must not open it again.
const REOPEN: Duration = Duration::from_millis(300);
/// For every window, since all of them share one browser. The first two are what wry sets by itself and this
/// replaces: compare them after an update of wry. With the last one no address leads anywhere. What the app shows
/// comes from the app, and the rules of a page from a tool don't cover links that are fetched ahead of time.
const BROWSER_ARGUMENTS: &str = "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection --autoplay-policy=no-user-gesture-required --host-resolver-rules=\"MAP * ~NOTFOUND\"";

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Main,
    Settings,
    About,
    Pair,
    Welcome,
    Slingshot,
    Quick,
    Tray,
    Session,
    File,
    Request,
}

impl Kind {
    fn is_panel(self) -> bool {
        matches!(self, Kind::Slingshot | Kind::Quick | Kind::Tray)
    }

    /// These close when the person goes on somewhere else.
    fn is_passing(self) -> bool {
        matches!(self, Kind::Quick | Kind::Tray)
    }

    fn size(self) -> (f64, f64) {
        match self {
            Kind::Main => (1180.0, 760.0),
            Kind::Settings => (780.0, 600.0),
            Kind::About => (440.0, 480.0),
            Kind::Pair => (880.0, 460.0),
            Kind::Welcome => (920.0, 448.0),
            Kind::Slingshot => (340.0, 220.0),
            Kind::Quick => (620.0, 110.0),
            Kind::Tray => (360.0, 360.0),
            Kind::Session => (860.0, 700.0),
            Kind::File => (860.0, 720.0),
            Kind::Request => (1180.0, 820.0),
        }
    }

    /// The least size, where the person can change it.
    fn least(self) -> Option<(f64, f64)> {
        match self {
            Kind::Main => Some((720.0, 480.0)),
            Kind::Session | Kind::File | Kind::Request => Some((480.0, 480.0)),
            _ => None,
        }
    }

    fn name(self) -> &'static str {
        match self {
            Kind::Main => "main",
            Kind::Settings => "settings",
            Kind::About => "about",
            Kind::Pair => "pair",
            Kind::Welcome => "welcome",
            Kind::Slingshot => "slingshot",
            Kind::Quick => "quick",
            Kind::Tray => "tray",
            Kind::Session => "session",
            Kind::File => "file",
            Kind::Request => "request",
        }
    }

    fn title(self) -> &'static str {
        match self {
            Kind::Settings => "Settings",
            Kind::About => "About Hypergravity",
            Kind::Pair => "Pair a phone",
            Kind::Welcome => "Welcome",
            Kind::Slingshot => "Slingshot",
            Kind::Quick => "Quick Question",
            Kind::Session => "Session",
            Kind::File => "File",
            Kind::Request => "Request",
            Kind::Main | Kind::Tray => "Hypergravity",
        }
    }

    pub fn of_label(label: &str) -> Option<Kind> {
        const ALL: [Kind; 11] = [
            Kind::Main, Kind::Settings, Kind::About, Kind::Pair, Kind::Welcome, Kind::Slingshot, Kind::Quick,
            Kind::Tray, Kind::Session, Kind::File, Kind::Request,
        ];
        let name = label.split('-').next()?;
        let kind = ALL.into_iter().find(|kind| kind.name() == name)?;
        let has_many = matches!(kind, Kind::Session | Kind::File | Kind::Request);
        (has_many == label.contains('-')).then_some(kind)
    }
}

/// Whether this label belongs to a window that the app opens itself.
pub fn is_own_label(label: &str) -> bool {
    Kind::of_label(label).is_some()
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Place {
    pub kind: Kind,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub path: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub line: Option<u32>,
    /// A message that a session shows first.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub message: Option<String>,
}

impl Place {
    fn only(kind: Kind) -> Self {
        Place { kind, id: None, path: None, line: None, message: None }
    }

    /// The same place always gets the same window.
    fn label(&self) -> Result<String, String> {
        let name = self.kind.name();
        let id = self.id.as_deref().unwrap_or_default();
        let path = self.path.as_deref().unwrap_or_default();
        if id.len() > 200 || path.len() > 32_000 {
            return Err("This window can’t open.".to_string());
        }
        match self.kind {
            Kind::Session | Kind::Request if id.is_empty() => Err("This window can’t open.".to_string()),
            Kind::Session | Kind::Request => Ok(format!("{name}-{:016x}", mix(&[id]))),
            Kind::File if path.is_empty() => Err("This window can’t open.".to_string()),
            Kind::File => Ok(format!("{name}-{:016x}", mix(&[id, path]))),
            _ => Ok(name.to_string()),
        }
    }
}

/// FNV-1a, for names of windows only.
fn mix(parts: &[&str]) -> u64 {
    let mut value = 0xcbf2_9ce4_8422_2325_u64;
    for byte in parts.iter().flat_map(|part| part.bytes().chain([0])) {
        value = (value ^ u64::from(byte)).wrapping_mul(0x0100_0000_01b3);
    }
    value
}

/// Where a window was, in pixels of the screen.
#[derive(Clone, Copy, Debug, Default, Serialize, Deserialize)]
struct Frame {
    x: i32,
    y: i32,
    width: u32,
    height: u32,
    #[serde(default)]
    is_maximized: bool,
}

#[derive(Default)]
pub struct DeskState {
    stays: AtomicBool,
    has_no_tray: AtomicBool,
    waiting: AtomicUsize,
    frames: Mutex<HashMap<String, Frame>>,
    frames_file: Mutex<Option<PathBuf>>,
    /// When a passing panel lost the focus, and where the mark in the tray was last seen.
    left: Mutex<Option<(Kind, Instant)>>,
    mark: Mutex<Option<Rect>>,
    keys: Mutex<Vec<(String, Shortcut)>>,
    opened: Mutex<Option<Opened>>,
}

impl DeskState {
    fn load(&self, file: PathBuf) {
        if let Some(kept) = std::fs::read(&file).ok().and_then(|bytes| serde_json::from_slice(&bytes).ok()) {
            *self.frames.lock().unwrap() = kept;
        }
        *self.frames_file.lock().unwrap() = Some(file);
    }

    /// Whether the app goes on without a window. Without the mark in the tray nobody could get back to it.
    fn stays(&self) -> bool {
        self.stays.load(Ordering::Relaxed) && !self.has_no_tray.load(Ordering::Relaxed)
    }

    pub fn has_no_tray(&self) {
        self.has_no_tray.store(true, Ordering::Relaxed);
    }

    fn save(&self) {
        let Some(file) = self.frames_file.lock().unwrap().clone() else { return };
        let Ok(text) = serde_json::to_vec_pretty(&*self.frames.lock().unwrap()) else { return };
        let _ = file.parent().map(std::fs::create_dir_all);
        let _ = std::fs::write(file, text);
    }
}

// Windows

/// The part of a screen without the taskbar, as left, top, right and bottom.
fn room(screen: &Monitor) -> (i32, i32, i32, i32) {
    let area = screen.work_area();
    let (x, y) = (area.position.x, area.position.y);
    (x, y, x + area.size.width as i32, y + area.size.height as i32)
}

/// The screen that a point is on, or the first one.
fn screen_at(app: &AppHandle, x: f64, y: f64) -> Option<Monitor> {
    let found = app.monitor_from_point(x, y).ok().flatten();
    found.or_else(|| app.primary_monitor().ok().flatten())
}

/// The screen where the person is.
fn screen_in_use(app: &AppHandle) -> Option<Monitor> {
    let pointer = app.cursor_position().ok();
    pointer.and_then(|at| screen_at(app, at.x, at.y)).or_else(|| app.primary_monitor().ok().flatten())
}

fn within(x: i32, y: i32, size: PhysicalSize<u32>, room: (i32, i32, i32, i32)) -> PhysicalPosition<i32> {
    let (left, top, right, bottom) = room;
    PhysicalPosition::new(
        x.min(right - size.width as i32).max(left),
        // The title bar stays in reach, also where the window is higher than the screen.
        y.min(bottom - size.height as i32).max(top),
    )
}

pub fn open(app: &AppHandle, place: &Place) -> Result<WebviewWindow, String> {
    let label = place.label()?;
    if let Some(window) = app.get_webview_window(&label) {
        let was_visible = window.is_visible().unwrap_or(false);
        if place.kind.is_panel() && !was_visible {
            settle(app, &window, place.kind);
        }
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
        if place.kind.is_panel() {
            let _ = window.emit_to(&label, "hg-panel-shown", ());
        } else if place.kind == Kind::Settings && place.path.is_some() {
            let _ = window.emit_to(&label, "hg-settings-page", &place.path);
        } else if place.kind == Kind::File && place.line.is_some() {
            let _ = window.emit_to(&label, "hg-file-line", place.line);
        } else if place.kind == Kind::Session && place.message.is_some() {
            let _ = window.emit_to(&label, "hg-session-message", &place.message);
        }
        return Ok(window);
    }
    let window = make(app, place, &label).map_err(|problem| {
        crate::supervisor::note(format_args!("A window did not open: {problem}"));
        "This window didn’t open.".to_string()
    })?;
    settle(app, &window, place.kind);
    let _ = window.show();
    let _ = window.set_focus();
    Ok(window)
}

fn make(app: &AppHandle, place: &Place, label: &str) -> tauri::Result<WebviewWindow> {
    let kind = place.kind;
    let is_panel = kind.is_panel();
    let edge = if is_panel { 2.0 * SHADOW } else { 0.0 };
    let (width, height) = kind.size();
    let script = format!(
        "Object.defineProperty(window, '__HG_WINDOW__', {{ value: Object.freeze({}) }});",
        serde_json::to_string(place).unwrap_or_else(|_| "{}".to_string())
    );
    let mut builder = WebviewWindowBuilder::new(app, label, WebviewUrl::App("index.html".into()))
        .title(kind.title())
        .inner_size(width + edge, height + edge)
        .resizable(kind.least().is_some())
        .maximizable(kind.least().is_some())
        .minimizable(kind.least().is_some())
        .decorations(false)
        .shadow(!is_panel)
        .always_on_top(is_panel)
        .skip_taskbar(is_panel)
        .visible(false)
        .devtools(cfg!(debug_assertions))
        .initialization_script(script)
        .on_navigation(trusted_url)
        // A link in the page of a session opens in the browser. Nothing else in the app opens a window like this.
        .on_new_window(move |url, _| {
            if kind == Kind::Request {
                crate::desktop::open_link(url.to_string());
            }
            NewWindowResponse::Deny
        });
    if let Some((width, height)) = kind.least() {
        builder = builder.min_inner_size(width, height);
    }
    builder = if is_panel {
        builder.transparent(true)
    } else {
        builder.background_color(Color(0x0A, 0x0A, 0x0E, 0xFF))
    };
    // In development the pages come from a server at an address.
    if !tauri::is_dev() {
        builder = builder.additional_browser_args(BROWSER_ARGUMENTS);
    }
    let window = builder.build()?;
    if let Some(icon) = crate::chosen_icon().or_else(|| app.default_window_icon().cloned()) {
        let _ = window.set_icon(icon);
    }
    Ok(window)
}

/// Puts a window where it was, or where it belongs.
fn settle(app: &AppHandle, window: &WebviewWindow, kind: Kind) {
    let state = app.state::<DeskState>();
    let kept = state.frames.lock().unwrap().get(kind.name()).copied();
    let Ok(size) = window.outer_size() else { return };
    let scale = window.scale_factor().unwrap_or(1.0);
    let place = match kind {
        Kind::Tray => tray_place(app, size),
        Kind::Quick => screen_in_use(app).map(|screen| {
            let (left, top, right, bottom) = room(&screen);
            let edge = (SHADOW * screen.scale_factor()) as i32;
            PhysicalPosition::new((left + right - size.width as i32) / 2, top + (bottom - top) / 5 - edge)
        }),
        Kind::Slingshot => slingshot_place(app, size, kept),
        Kind::Main | Kind::Session | Kind::File | Kind::Request => {
            if let Some(frame) = kept.filter(|frame| frame.width > 0 && frame.height > 0) {
                let middle = (f64::from(frame.x) + f64::from(frame.width) / 2.0, f64::from(frame.y) + f64::from(frame.height) / 2.0);
                let Some(screen) = screen_at(app, middle.0, middle.1) else { return };
                let area = room(&screen);
                let size = PhysicalSize::new(frame.width.min((area.2 - area.0) as u32), frame.height.min((area.3 - area.1) as u32));
                // More windows of a kind lie a little below each other.
                let others = app.webview_windows().keys().filter(|label| Kind::of_label(label) == Some(kind)).count() as i32 - 1;
                let step = (24.0 * scale) as i32 * others.max(0);
                let _ = window.set_position(within(frame.x + step, frame.y + step, size, area));
                let _ = window.set_size(size);
                if frame.is_maximized && kind == Kind::Main {
                    let _ = window.maximize();
                }
                return;
            }
            middle_place(app, size)
        }
        _ => middle_place(app, size),
    };
    if let Some(place) = place {
        let _ = window.set_position(place);
    }
}

/// In the middle of the main window, or of the screen when there is none.
fn middle_place(app: &AppHandle, size: PhysicalSize<u32>) -> Option<PhysicalPosition<i32>> {
    let main = app.get_webview_window("main").filter(|main| {
        main.is_visible().unwrap_or(false) && !main.is_minimized().unwrap_or(false)
    });
    let over = main.and_then(|main| Some((main.outer_position().ok()?, main.outer_size().ok()?)));
    let (x, y) = match over {
        Some((at, of)) => (at.x + of.width as i32 / 2, at.y + of.height as i32 / 2),
        None => {
            let (left, top, right, bottom) = room(&screen_in_use(app)?);
            ((left + right) / 2, (top + bottom) / 2)
        }
    };
    let screen = screen_at(app, f64::from(x), f64::from(y))?;
    Some(within(x - size.width as i32 / 2, y - size.height as i32 / 2, size, room(&screen)))
}

/// Where it was left, or 20 from the lower right corner. The shadow may reach over the edge.
fn slingshot_place(app: &AppHandle, size: PhysicalSize<u32>, kept: Option<Frame>) -> Option<PhysicalPosition<i32>> {
    let corner = kept.map(|frame| (frame.x + frame.width as i32, frame.y + frame.height as i32));
    let screen = match corner {
        Some((x, y)) => screen_at(app, f64::from(x), f64::from(y))?,
        None => screen_in_use(app)?,
    };
    let (left, top, right, bottom) = room(&screen);
    let scale = screen.scale_factor();
    let (edge, margin) = ((SHADOW * scale) as i32, (20.0 * scale) as i32);
    let (x, y) = corner.unwrap_or((right - margin + edge, bottom - margin + edge));
    let area = (left - edge, top - edge, right + edge, bottom + edge);
    Some(within(x - size.width as i32, y - size.height as i32, size, area))
}

/// Beside the mark: above a taskbar at the lower edge, below one at the upper.
fn tray_place(app: &AppHandle, size: PhysicalSize<u32>) -> Option<PhysicalPosition<i32>> {
    let mark = *app.state::<DeskState>().mark.lock().unwrap();
    let place = mark.map(|mark| {
        let at = mark.position.to_physical::<f64>(1.0);
        let of = mark.size.to_physical::<f64>(1.0);
        (at.x + of.width / 2.0, at.y + of.height / 2.0)
    });
    let screen = match place {
        Some((x, y)) => screen_at(app, x, y)?,
        None => screen_in_use(app)?,
    };
    let (left, top, right, bottom) = room(&screen);
    let scale = screen.scale_factor();
    let (edge, margin) = ((SHADOW * scale) as i32, (8.0 * scale) as i32);
    let area = (left + margin - edge, top + margin - edge, right - margin + edge, bottom - margin + edge);
    let (x, y) = place.map_or((right, bottom), |(x, y)| (x as i32, y as i32));
    let y = if y < (top + bottom) / 2 { area.1 } else { area.3 - size.height as i32 };
    Some(within(x - size.width as i32 / 2, y, size, area))
}

pub fn show_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// A panel stays loaded, so that it is there at once the next time.
fn hide(window: &WebviewWindow, kind: Kind) {
    if kind == Kind::Slingshot {
        remember(window, kind);
        window.state::<DeskState>().save();
    }
    let _ = window.hide();
}

fn remember(window: &WebviewWindow, kind: Kind) {
    if window.is_minimized().unwrap_or(false) || !window.is_visible().unwrap_or(false) {
        return;
    }
    let is_maximized = window.is_maximized().unwrap_or(false);
    let (Ok(at), Ok(outer), Ok(inner)) = (window.outer_position(), window.outer_size(), window.inner_size()) else { return };
    let state = window.state::<DeskState>();
    let mut frames = state.frames.lock().unwrap();
    if is_maximized {
        // The size from before stays for when it is no longer maximized.
        frames.entry(kind.name().to_string()).or_default().is_maximized = true;
        return;
    }
    let size = if kind.is_panel() { outer } else { inner };
    frames.insert(kind.name().to_string(), Frame { x: at.x, y: at.y, width: size.width, height: size.height, is_maximized });
}

fn toggle(app: &AppHandle, kind: Kind) {
    let state = app.state::<DeskState>();
    let just_left = state.left.lock().unwrap().take().is_some_and(|(left, when)| left == kind && when.elapsed() < REOPEN);
    let shown = app.get_webview_window(kind.name()).filter(|window| window.is_visible().unwrap_or(false));
    match shown {
        // Slingshot decides itself: it may be listening, working or waiting for an answer.
        Some(window) if kind == Kind::Slingshot => {
            let _ = window.emit_to(kind.name(), "hg-global-key", kind.name());
        }
        Some(window) => hide(&window, kind),
        None if just_left => {}
        None => open_later(app, Place::only(kind)),
    }
}

/// A webview can't be made while an event is handled, so this happens right after it.
fn open_later(app: &AppHandle, place: Place) {
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let _ = open(&app, &place);
    });
}

fn is_any_shown(app: &AppHandle, but: &str) -> bool {
    app.webview_windows().iter().any(|(label, window)| {
        label != but && Kind::of_label(label).is_some_and(|kind| !kind.is_panel()) && window.is_visible().unwrap_or(false)
    })
}

/// Returns whether the window must stay loaded.
pub fn on_close(window: &tauri::Window) -> bool {
    let app = window.app_handle();
    let Some(kind) = Kind::of_label(window.label()) else { return false };
    if let Some(webview) = app.get_webview_window(window.label()) {
        if kind.is_panel() {
            hide(&webview, kind);
            return true;
        }
        if kind.least().is_some() {
            remember(&webview, kind);
            app.state::<DeskState>().save();
        }
    }
    if kind == Kind::Pair {
        // Its code stops working first. The page does that and then closes for good.
        let _ = app.emit_to("pair", "hg-close-asked", ());
        let app = app.clone();
        std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_secs(3));
            if let Some(window) = app.get_webview_window("pair") {
                let _ = window.destroy();
            }
        });
        return true;
    }
    if kind != Kind::Main {
        return false;
    }
    let state = app.state::<DeskState>();
    if state.stays() || is_any_shown(app, "main") {
        let _ = window.hide();
        if !is_any_shown(app, "main") {
            let _ = app.emit_to("main", "hg-left-alone", ());
        }
        return true;
    }
    app.exit(0);
    true
}

/// Keeps where the windows are, also when the app quits from the tray.
pub fn on_exit(app: &AppHandle) {
    for (label, window) in app.webview_windows() {
        if let Some(kind) = Kind::of_label(&label).filter(|kind| kind.least().is_some() || *kind == Kind::Slingshot) {
            remember(&window, kind);
        }
    }
    app.state::<DeskState>().save();
    // The titles of sessions don't stay behind in the taskbar.
    desktop::offer_sessions(app, &[]);
}

pub fn on_destroyed(window: &tauri::Window) {
    let app = window.app_handle();
    // What this window still listened to ends with it.
    app.state::<AppState>().ws.close_owner(window.label());
    let is_over = Kind::of_label(window.label()).is_some_and(|kind| kind != Kind::Main) && !is_any_shown(app, window.label());
    if is_over && !app.state::<DeskState>().stays() {
        app.exit(0);
    }
}

pub fn on_focus(window: &tauri::Window, is_focused: bool) {
    let Some(kind) = Kind::of_label(window.label()).filter(|kind| kind.is_passing() && !is_focused) else { return };
    let app = window.app_handle();
    *app.state::<DeskState>().left.lock().unwrap() = Some((kind, Instant::now()));
    let _ = window.hide();
}

#[tauri::command]
pub async fn open_window(window: WebviewWindow, place: Place) -> Result<(), String> {
    require_trusted(&window)?;
    open(window.app_handle(), &place).map(|_| ())
}

#[tauri::command]
pub fn close_this_window(window: WebviewWindow) -> Result<(), String> {
    require_trusted(&window)?;
    let is_pair = Kind::of_label(window.label()) == Some(Kind::Pair);
    if is_pair { window.destroy() } else { window.close() }.map_err(|_| "This window didn’t close.".to_string())
}

/// Gives a window the size of what it shows. `slingshot` and `tray` keep their lower edge.
#[tauri::command]
pub fn fit_this_window(window: WebviewWindow, width: f64, height: f64) -> Result<(), String> {
    require_trusted(&window)?;
    let kind = Kind::of_label(window.label()).ok_or("Unauthorized window.")?;
    if kind.least().is_some() || !(80.0..=2000.0).contains(&width) || !(40.0..=2000.0).contains(&height) {
        return Err("This window keeps its size.".to_string());
    }
    let failed = |_| "This window kept its size.".to_string();
    let edge = if kind.is_panel() { 2.0 * SHADOW } else { 0.0 };
    let scale = window.scale_factor().map_err(failed)?;
    let size: PhysicalSize<u32> = LogicalSize::new(width + edge, height + edge).to_physical(scale);
    let (at, before) = (window.outer_position().map_err(failed)?, window.outer_size().map_err(failed)?);
    if size == before {
        return Ok(());
    }
    let is_below = match kind {
        Kind::Slingshot => true,
        // The panel of a taskbar at the upper edge hangs from it.
        Kind::Tray => window.current_monitor().ok().flatten().is_none_or(|screen| {
            let (_, top, _, bottom) = room(&screen);
            at.y + before.height as i32 / 2 > (top + bottom) / 2 || at.y > top + (40.0 * scale) as i32
        }),
        _ => false,
    };
    let (wider, higher) = (size.width as i32 - before.width as i32, size.height as i32 - before.height as i32);
    let mut place = PhysicalPosition::new(
        if kind == Kind::Slingshot { at.x - wider } else { at.x - wider / 2 },
        if is_below { at.y - higher } else { at.y },
    );
    if let Some(screen) = window.current_monitor().ok().flatten() {
        let (left, top, right, bottom) = room(&screen);
        let reach = (edge / 2.0 * scale) as i32;
        place = within(place.x, place.y, size, (left - reach, top - reach, right + reach, bottom + reach));
    }
    // A window that grows upwards moves first, so that its lower edge does not jump.
    window.set_position(place).map_err(failed)?;
    window.set_size(size).map_err(failed)
}

#[tauri::command]
pub fn set_stay_in_tray(window: WebviewWindow, enabled: bool, state: State<'_, DeskState>) -> Result<(), String> {
    require_trusted(&window)?;
    state.stays.store(enabled, Ordering::Relaxed);
    if let Some(tray) = window.app_handle().tray_by_id(TRAY) {
        let _ = tray.set_visible(enabled);
    }
    Ok(())
}

#[tauri::command]
pub fn quit_app(window: WebviewWindow) -> Result<(), String> {
    require_trusted(&window)?;
    window.app_handle().exit(0);
    Ok(())
}

// The mark in the tray

fn draw_mark(app: &AppHandle) {
    let (is_dark, side) = desktop::tray_look();
    let waits = app.state::<DeskState>().waiting.load(Ordering::Relaxed) > 0;
    if let Some(tray) = app.tray_by_id(TRAY) {
        let _ = tray.set_icon(Some(tray_mark(side, waits, is_dark)));
    }
}

#[derive(Debug, Deserialize)]
pub struct Waiting {
    id: String,
    title: String,
}

/// `badge` is a small PNG with the number, for the button in the taskbar.
#[tauri::command]
pub fn show_waiting(
    window: WebviewWindow,
    count: usize,
    label: String,
    badge: Option<String>,
    sessions: Vec<Waiting>,
    state: State<'_, DeskState>,
) -> Result<(), String> {
    require_trusted(&window)?;
    let app = window.app_handle();
    let known = |id: &str| !id.is_empty() && id.len() <= 64 && id.bytes().all(|sign| sign.is_ascii_alphanumeric() || b"-_".contains(&sign));
    let offered: Vec<_> = sessions.into_iter().filter(|one| known(&one.id)).take(12).map(|one| (one.title, one.id)).collect();
    desktop::offer_sessions(app, &offered);
    state.waiting.store(count, Ordering::Relaxed);
    draw_mark(app);
    if let Some(tray) = app.tray_by_id(TRAY) {
        // Windows cuts a longer one off.
        let _ = tray.set_tooltip(Some(label.chars().take(120).collect::<String>()));
    }
    let picture = badge
        .filter(|text| count > 0 && text.len() < 60_000)
        .and_then(|text| base64::engine::general_purpose::STANDARD.decode(text).ok());
    #[cfg(windows)]
    if let Some(main) = app.get_webview_window("main") {
        let _ = main.set_overlay_icon(picture.as_deref().and_then(|bytes| Image::from_bytes(bytes).ok()));
    }
    #[cfg(not(windows))]
    if let Some(main) = app.get_webview_window("main") {
        let _ = (picture, None::<Image<'_>>);
        let _ = main.set_badge_count((count > 0).then_some(count as i64));
    }
    Ok(())
}

fn go(app: &AppHandle, place: serde_json::Value) {
    show_main(app);
    let _ = app.emit_to("main", "hg-go-to", place);
}

pub fn set_up_tray(app: &tauri::App) -> tauri::Result<()> {
    let item = |id: &str, title: &str| MenuItem::with_id(app, id, title, true, None::<&str>);
    let line = || PredefinedMenuItem::separator(app);
    let menu = Menu::with_items(
        app,
        &[
            &item("open", "Open Hypergravity")?,
            &item("new", "New session")?,
            &line()?,
            &item("slingshot", "Slingshot")?,
            &item("quick", "Quick Question")?,
            &line()?,
            &item("settings", "Settings")?,
            &item("about", "About Hypergravity")?,
            &line()?,
            &item("quit", "Quit Hypergravity")?,
        ],
    )?;
    let (is_dark, side) = desktop::tray_look();
    TrayIconBuilder::with_id(TRAY)
        .icon(tray_mark(side, false, is_dark))
        .tooltip("Hypergravity")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "open" => show_main(app),
            "new" => go(app, serde_json::json!({ "to": "start" })),
            "slingshot" => open_later(app, Place::only(Kind::Slingshot)),
            "quick" => open_later(app, Place::only(Kind::Quick)),
            "settings" => open_later(app, Place::only(Kind::Settings)),
            "about" => open_later(app, Place::only(Kind::About)),
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            let app = tray.app_handle();
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state, rect, .. } = event {
                *app.state::<DeskState>().mark.lock().unwrap() = Some(rect);
                if button_state == MouseButtonState::Up {
                    toggle(app, Kind::Tray);
                }
            }
        })
        .build(app)?;
    Ok(())
}

pub fn on_theme(app: &AppHandle) {
    draw_mark(app);
}

pub fn prepare(app: &AppHandle) {
    if let Ok(folder) = app.path().app_config_dir() {
        app.state::<DeskState>().load(folder.join("windows.json"));
    }
}

/// At login the app stays in the tray.
pub fn open_first(app: &tauri::App) -> tauri::Result<()> {
    let handle = app.handle();
    let window = make(handle, &Place::only(Kind::Main), "main")?;
    settle(handle, &window, Kind::Main);
    if !std::env::args().any(|argument| argument == desktop::LOGIN_FLAG) {
        window.show()?;
        window.set_focus()?;
    }
    Ok(())
}

// What the app is opened with

/// A folder that somebody dropped on the app or named with `hyg`, or a link of ours from another program.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Opened {
    Folder(String),
    Link(String),
    /// The button in the taskbar asked for a new session.
    New(bool),
}

const LONGEST_LINK: usize = 64 * 1024;

fn opened_with(arguments: &[String], folder: &Path) -> Option<Opened> {
    arguments.iter().skip(1).filter(|argument| *argument != desktop::LOGIN_FLAG).find_map(|argument| {
        if argument == desktop::NEW_SESSION_FLAG {
            return Some(Opened::New(true));
        }
        if argument.get(..13).is_some_and(|start| start.eq_ignore_ascii_case("hypergravity:")) {
            return (argument.len() <= LONGEST_LINK).then(|| Opened::Link(argument.clone()));
        }
        let path = std::path::absolute(folder.join(argument)).ok().filter(|path| path.is_dir())?;
        Some(Opened::Folder(path.to_string_lossy().into_owned()))
    })
}

/// Keeps it until the page asks, which may not be there yet.
pub fn opened(app: &AppHandle, arguments: &[String], folder: &Path) {
    if let Some(found) = opened_with(arguments, folder) {
        *app.state::<DeskState>().opened.lock().unwrap() = Some(found);
        let _ = app.emit_to("main", "hg-opened", ());
    }
}

#[tauri::command]
pub fn take_opened(window: WebviewWindow, state: State<'_, DeskState>) -> Result<Option<Opened>, String> {
    require_trusted(&window)?;
    Ok(if window.label() == "main" { state.opened.lock().unwrap().take() } else { None })
}

// Shortcuts in every app

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GlobalKeys {
    slingshot: Option<String>,
    quick_question: Option<String>,
}

/// Returns those that another program already holds.
#[tauri::command]
pub fn set_global_keys(window: WebviewWindow, keys: GlobalKeys, state: State<'_, DeskState>) -> Result<Vec<String>, String> {
    require_trusted(&window)?;
    let app = window.app_handle();
    let shortcuts = app.global_shortcut();
    let mut held = state.keys.lock().unwrap();
    let mut taken = Vec::new();
    for (name, kind, wanted) in [
        ("slingshot", Kind::Slingshot, keys.slingshot),
        ("quickQuestion", Kind::Quick, keys.quick_question),
    ] {
        let wanted = match wanted.filter(|text| !text.is_empty()) {
            Some(text) => match text.parse::<Shortcut>() {
                // A key without Ctrl or Alt would be gone from every other app.
                Ok(shortcut) if text.contains("Ctrl") || text.contains("Alt") || text.contains("Win") => Some(shortcut),
                _ => {
                    taken.push(name.to_string());
                    continue;
                }
            },
            None => None,
        };
        let now = held.iter().position(|(one, _)| one == name);
        if now.map(|place| held[place].1) == wanted {
            continue;
        }
        if let Some(place) = now {
            let _ = shortcuts.unregister(held.remove(place).1);
        }
        let Some(shortcut) = wanted else { continue };
        let registered = shortcuts.on_shortcut(shortcut, move |app, _, event| {
            if event.state() == ShortcutState::Pressed {
                toggle(app, kind);
            }
        });
        match registered {
            Ok(()) => held.push((name.to_string(), shortcut)),
            Err(_) => taken.push(name.to_string()),
        }
    }
    Ok(taken)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_folder_or_a_link_opens_and_nothing_else() {
        let here = std::env::temp_dir();
        let folder = here.join(format!("hg-opened {}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let name = folder.file_name().unwrap().to_string_lossy().into_owned();
        let with = |given: &[&str]| {
            let all: Vec<String> = std::iter::once("app").chain(given.iter().copied()).map(str::to_string).collect();
            opened_with(&all, &here)
        };
        assert_eq!(with(&[&name]), Some(Opened::Folder(folder.to_string_lossy().into_owned())));
        assert_eq!(with(&["--login", folder.to_str().unwrap()]), Some(Opened::Folder(folder.to_string_lossy().into_owned())));
        assert_eq!(with(&["Hypergravity://decisions"]), Some(Opened::Link("Hypergravity://decisions".into())));
        assert_eq!(with(&[desktop::NEW_SESSION_FLAG]), Some(Opened::New(true)));
        assert_eq!(with(&[]), None);
        assert_eq!(with(&["--login"]), None);
        assert_eq!(with(&["not there", "https://example.com"]), None);
        assert_eq!(with(&[&format!("hypergravity://{}", "a".repeat(LONGEST_LINK))]), None);
        std::fs::remove_dir(&folder).unwrap();
    }

    #[test]
    fn labels_belong_to_known_windows() {
        for label in ["main", "settings", "slingshot", "tray", "session-0011", "file-ab"] {
            assert!(is_own_label(label), "{label}");
        }
        for label in ["", "main-2", "session", "other", "settings-1", "file"] {
            assert!(!is_own_label(label), "{label}");
        }
    }

    #[test]
    fn one_place_has_one_window() {
        let session = |id: &str| Place { id: Some(id.into()), ..Place::only(Kind::Session) }.label();
        assert_eq!(session("a").unwrap(), session("a").unwrap());
        assert_ne!(session("a").unwrap(), session("b").unwrap());
        assert!(session("").is_err());
        assert!(Place::only(Kind::File).label().is_err());
        assert_eq!(Place::only(Kind::Settings).label().unwrap(), "settings");
    }

    #[test]
    fn windows_stay_on_their_screen() {
        let size = PhysicalSize::new(400, 300);
        assert_eq!(within(1900, 1000, size, (0, 0, 1920, 1040)), PhysicalPosition::new(1520, 740));
        assert_eq!(within(-50, -50, size, (0, 0, 1920, 1040)), PhysicalPosition::new(0, 0));
        // Too high for the screen: the top stays in reach.
        assert_eq!(within(0, 10, PhysicalSize::new(400, 2000), (0, 0, 1920, 1040)).y, 0);
    }

    #[test]
    fn the_usual_shortcuts_are_understood() {
        for text in ["Alt+Shift+Space", "Ctrl+Alt+Space", "Ctrl+Alt+J", "Ctrl+Alt+Escape"] {
            assert!(text.parse::<Shortcut>().is_ok(), "{text}");
        }
    }
}
