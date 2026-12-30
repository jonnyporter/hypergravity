//! What the person sees while an agent works: a small mark on the window it works in, a place beside the clock, and in a
//! live session a pointer. The mark and the place can stop it, and so can Escape three times or Control and Escape. All of
//! it has one thread of its own, takes the front from nobody, and is in no picture.

use super::window;
use crate::geometry::{Point, Rect};
use crate::machine::Signs;
use crate::picture::Picture;
use crate::pointer::{draw, on_the_way, Canvas, Display, Look, Mode, Pointer, REACH};
use crate::question::Words;
use crate::senses::ScreenWindow;
use crate::watch::Watch;
use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet, VecDeque};
use std::sync::mpsc::channel;
use std::sync::{Arc, Mutex, OnceLock, Weak};
use std::time::{Duration, Instant};
use windows::core::{w, BOOL, HSTRING, PCWSTR};
use windows::Win32::Foundation::{COLORREF, HINSTANCE, HWND, LPARAM, LRESULT, POINT, RECT, SIZE, WPARAM};
use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CAPTION_BUTTON_BOUNDS};
use windows::Win32::Graphics::Gdi::*;
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Registry::{RegGetValueW, HKEY_CURRENT_USER, RRF_RT_REG_DWORD};
use windows::Win32::UI::Accessibility::{SetWinEventHook, UnhookWinEvent, HWINEVENTHOOK};
use windows::Win32::UI::HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI};
use windows::Win32::UI::Input::KeyboardAndMouse::{RegisterHotKey, UnregisterHotKey, MOD_CONTROL, MOD_NOREPEAT, VK_ESCAPE};
use windows::Win32::UI::Shell::{Shell_NotifyIconW, NIF_ICON, NIF_MESSAGE, NIF_SHOWTIP, NIF_TIP, NIM_ADD, NIM_DELETE, NOTIFYICONDATAW};
use windows::Win32::UI::WindowsAndMessaging::*;

const TASK: u32 = WM_APP + 1;
const TRAY: u32 = WM_APP + 2;
const STOP_KEY: i32 = 1;
const FOLLOW: usize = 1;
const MOVE: usize = 2;

type Task = Box<dyn FnOnce(&mut Shown) + Send>;

/// The thread that shows things. It begins with the first of them.
#[derive(Clone, Default)]
pub struct Ui(Arc<UiState>);

#[derive(Default)]
struct UiState {
    tasks: Mutex<VecDeque<Task>>,
    window: OnceLock<isize>,
}

thread_local!(static SHOWN: RefCell<Option<Shown>> = const { RefCell::new(None) });

impl Ui {
    fn run(&self, task: impl FnOnce(&mut Shown) + Send + 'static) {
        self.0.tasks.lock().unwrap_or_else(|broken| broken.into_inner()).push_back(Box::new(task));
        let window = *self.0.window.get_or_init(|| {
            let (send, receive) = channel();
            let ui = self.clone();
            std::thread::spawn(move || ui.serve(&send));
            receive.recv().unwrap_or(0)
        });
        let _ = unsafe { PostMessageW(Some(HWND(window as *mut _)), TASK, WPARAM(0), LPARAM(0)) };
    }

    /// Without this the place beside the clock would stay there until somebody points at it.
    pub fn close(&self) {
        if self.0.window.get().is_none() {
            return;
        }
        let (send, receive) = channel();
        self.run(move |shown| {
            for session in shown.sessions.clone() {
                shown.hide(&session);
            }
            let _ = send.send(());
        });
        let _ = receive.recv_timeout(Duration::from_millis(500));
    }

    fn serve(&self, ready: &std::sync::mpsc::Sender<isize>) {
        let window = make_window(w!("HypergravitySigns"), WINDOW_EX_STYLE(0), Some(HWND_MESSAGE));
        SHOWN.set(Some(Shown::new(self.clone(), window)));
        let _ = ready.send(window.0 as isize);
        let mut message = MSG::default();
        while unsafe { GetMessageW(&mut message, None, 0, 0) }.as_bool() {
            unsafe {
                let _ = TranslateMessage(&message);
                DispatchMessageW(&message);
            }
        }
    }

    fn next(&self) -> Option<Task> {
        self.0.tasks.lock().unwrap_or_else(|broken| broken.into_inner()).pop_front()
    }
}

fn make_window(class: PCWSTR, style: WINDOW_EX_STYLE, parent: Option<HWND>) -> HWND {
    unsafe {
        let own: HINSTANCE = GetModuleHandleW(None).map(Into::into).unwrap_or_default();
        let about = WNDCLASSW { lpfnWndProc: Some(on_message), hInstance: own, lpszClassName: class, ..Default::default() };
        RegisterClassW(&about);
        CreateWindowExW(style, class, w!(""), WS_POPUP, 0, 0, 0, 0, parent, None, Some(own), None).unwrap_or_default()
    }
}

/// Runs something with what is shown, unless that is in use already: Windows may call back while it is being changed.
fn with_shown(work: impl FnOnce(&mut Shown)) {
    SHOWN.with(|shown| {
        if let Ok(mut shown) = shown.try_borrow_mut() {
            if let Some(shown) = shown.as_mut() {
                work(shown);
            }
        }
    });
}

unsafe extern "system" fn on_message(window: HWND, message: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    match message {
        TASK => with_shown(|shown| {
            while let Some(task) = shown.ui.next() {
                task(shown);
            }
        }),
        WM_TIMER if w.0 == FOLLOW => with_shown(Shown::follow),
        WM_TIMER if w.0 == MOVE => with_shown(Shown::move_pointer),
        WM_HOTKEY => with_shown(|shown| shown.stop("key")),
        TRAY if [WM_LBUTTONUP, WM_RBUTTONUP].contains(&(l.0 as u32)) => with_shown(|shown| shown.stop("menu")),
        // A click on the mark takes the front from nobody.
        WM_MOUSEACTIVATE => return LRESULT(MA_NOACTIVATE as isize),
        WM_LBUTTONUP => {
            let x = f64::from(l.0 as i16);
            with_shown(|shown| {
                if shown.badges.values().any(|badge| badge.window == window && x >= badge.stop) {
                    shown.stop("badge");
                }
            });
        }
        WM_SETCURSOR => unsafe {
            let cursor = LoadCursorW(None, IDC_HAND).unwrap_or_default();
            SetCursor(Some(cursor));
            return LRESULT(1);
        },
        _ => return unsafe { DefWindowProcW(window, message, w, l) },
    }
    LRESULT(0)
}

struct Badge {
    window: HWND,
    size: SIZE,
    unit: f64,
    /// Where the word that stops begins.
    stop: f64,
}

struct Shown {
    ui: Ui,
    /// Gets the messages, and shows nothing.
    window: HWND,
    watch: Weak<Watch>,
    pointer: Weak<Pointer>,
    words: Words,
    sessions: BTreeSet<String>,
    badges: BTreeMap<String, Badge>,
    has_tray: bool,
    is_following: bool,
    mark: Option<PointerMark>,
}

impl Shown {
    fn new(ui: Ui, window: HWND) -> Shown {
        Shown {
            ui,
            window,
            watch: Weak::new(),
            pointer: Weak::new(),
            words: Words::default(),
            sessions: BTreeSet::new(),
            badges: BTreeMap::new(),
            has_tray: false,
            is_following: false,
            mark: None,
        }
    }

    fn stop(&mut self, by: &'static str) {
        if let Some(watch) = self.watch.upgrade() {
            watch.stop(None, by);
        }
    }

    // The place beside the clock

    fn tray(&self) -> NOTIFYICONDATAW {
        NOTIFYICONDATAW { cbSize: size_of::<NOTIFYICONDATAW>() as u32, hWnd: self.window, uID: 1, ..Default::default() }
    }

    fn show(&mut self, session: String, words: Words) {
        self.words = words;
        self.sessions.insert(session);
        if !self.has_tray {
            self.has_tray = true;
            let mut tray = self.tray();
            tray.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP | NIF_SHOWTIP;
            tray.uCallbackMessage = TRAY;
            tray.hIcon = stop_icon();
            for (place, letter) in tray.szTip.iter_mut().zip(self.words.stop.encode_utf16().take(127)) {
                *place = letter;
            }
            unsafe {
                let _ = Shell_NotifyIconW(NIM_ADD, &tray);
                let _ = DestroyIcon(tray.hIcon);
                let _ = RegisterHotKey(Some(self.window), STOP_KEY, MOD_CONTROL | MOD_NOREPEAT, u32::from(VK_ESCAPE.0));
            }
        }
        self.update();
    }

    fn hide(&mut self, session: &str) {
        self.sessions.remove(session);
        self.update();
        if self.sessions.is_empty() && self.has_tray {
            self.has_tray = false;
            unsafe {
                let _ = Shell_NotifyIconW(NIM_DELETE, &self.tray());
                let _ = UnregisterHotKey(Some(self.window), STOP_KEY);
            }
        }
    }

    /// Between tasks no window needs following.
    fn update(&mut self) {
        self.follow();
        let is_wanted = !self.sessions.is_empty() && self.watch.upgrade().is_some_and(|watch| !watch.is_idle());
        if is_wanted && !self.is_following {
            unsafe { SetTimer(Some(self.window), FOLLOW, 400, None) };
        } else if !is_wanted && self.is_following {
            let _ = unsafe { KillTimer(Some(self.window), FOLLOW) };
        }
        self.is_following = is_wanted;
    }

    // The mark on the window

    /// Puts the mark on each window that is worked in, right over it and under everything that covers it.
    fn follow(&mut self) {
        let Some(watch) = self.watch.upgrade() else { return };
        let places: Vec<_> = watch.places().into_iter().filter(|place| self.sessions.contains(&place.session)).collect();
        self.badges.retain(|session, badge| {
            let is_wanted = places.iter().any(|place| place.session == *session);
            if !is_wanted {
                let _ = unsafe { DestroyWindow(badge.window) };
            }
            is_wanted
        });
        if places.is_empty() {
            return;
        }
        let windows = watch.senses.windows();
        for place in places {
            let window = windows.iter().find(|window| place.ids.contains(&window.id) && window.frame.width > 160.0);
            match window {
                Some(window) => self.put_badge(&place.session, window),
                None => {
                    if let Some(badge) = self.badges.get(&place.session) {
                        let _ = unsafe { ShowWindow(badge.window, SW_HIDE) };
                    }
                }
            }
        }
    }

    fn put_badge(&mut self, session: &str, over: &ScreenWindow) {
        let below = window::handle(over.id);
        let unit = window::unit(below);
        if self.badges.get(session).is_none_or(|badge| badge.unit != unit) {
            let badge = make_badge(&self.words, unit);
            if let Some(old) = self.badges.insert(session.to_owned(), badge) {
                let _ = unsafe { DestroyWindow(old.window) };
            }
        }
        let Some(badge) = self.badges.get(session) else { return };
        let place = badge_place(over.frame, buttons(below), f64::from(badge.size.cx), unit);
        let above = unsafe { GetWindow(below, GW_HWNDPREV) }.ok().filter(|above| !above.is_invalid());
        let flags = SWP_NOACTIVATE | SWP_NOSIZE | SWP_SHOWWINDOW | SWP_NOOWNERZORDER;
        let is_on_top = |window: HWND| window::extended_style(window).contains(WS_EX_TOPMOST);
        let (after, flags) = match above {
            Some(above) if above == badge.window => (None, flags | SWP_NOZORDER),
            // Behind a window that always lies on top it would become one of those.
            Some(above) if is_on_top(above) == is_on_top(below) => (Some(above), flags),
            _ => (Some(if is_on_top(below) { HWND_TOPMOST } else { HWND_TOP }), flags),
        };
        let _ = unsafe { SetWindowPos(badge.window, after, place.x as i32, place.y as i32, 0, 0, flags) };
    }

    // The pointer

    fn move_pointer(&mut self) {
        if self.mark.as_mut().is_some_and(|mark| !mark.go_on()) {
            let _ = unsafe { KillTimer(Some(self.window), MOVE) };
        }
    }

    fn change_pointer(&mut self, change: impl FnOnce(&mut PointerMark)) {
        if let Some(mark) = self.mark.as_mut() {
            change(mark);
            if mark.go_on() {
                unsafe { SetTimer(Some(self.window), MOVE, 10, None) };
            }
        }
    }
}

/// Beside the title, on the right, and left of the buttons there.
fn badge_place(window: Rect, buttons: f64, width: f64, unit: f64) -> Point {
    let x = window.right() - buttons - width - 8.0 * unit;
    Point::new(x.max(window.x + 8.0 * unit).round(), (window.y + 5.0 * unit).round())
}

/// How much of the title the buttons take that close a window and make it larger.
fn buttons(window: HWND) -> f64 {
    let mut edges = RECT::default();
    let size = size_of::<RECT>() as u32;
    let is_known = unsafe { DwmGetWindowAttribute(window, DWMWA_CAPTION_BUTTON_BOUNDS, (&mut edges as *mut RECT).cast(), size) }.is_ok();
    if is_known { f64::from(edges.right - edges.left).max(0.0) } else { 0.0 }
}

const TRAITS: WINDOW_EX_STYLE = WINDOW_EX_STYLE(WS_EX_LAYERED.0 | WS_EX_NOACTIVATE.0 | WS_EX_TOOLWINDOW.0);

/// Pictures and recordings of the screen are for the models or for others, and this is not for them.
fn leave_out_of_pictures(window: HWND) {
    let _ = unsafe { SetWindowDisplayAffinity(window, WDA_EXCLUDEFROMCAPTURE) };
}

fn is_dark() -> bool {
    let (mut value, mut size) = (1u32, 4u32);
    let place = w!("Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize");
    let _ = unsafe { RegGetValueW(HKEY_CURRENT_USER, place, w!("AppsUseLightTheme"), RRF_RT_REG_DWORD, None, Some((&mut value as *mut u32).cast()), Some(&mut size)) };
    value == 0
}

/// A canvas in memory that Windows can draw into and show.
pub struct Sheet {
    canvas: HDC,
    bitmap: HBITMAP,
    before: HGDIOBJ,
    points: *mut u8,
    pub size: SIZE,
}

impl Sheet {
    fn new(width: i32, height: i32) -> Option<Sheet> {
        unsafe {
            let canvas = CreateCompatibleDC(None);
            let header = BITMAPINFOHEADER { biSize: size_of::<BITMAPINFOHEADER>() as u32, biWidth: width, biHeight: -height, biPlanes: 1, biBitCount: 32, ..Default::default() };
            let mut points = std::ptr::null_mut();
            let about = BITMAPINFO { bmiHeader: header, ..Default::default() };
            let Ok(bitmap) = CreateDIBSection(Some(canvas), &about, DIB_RGB_COLORS, &mut points, None, 0) else {
                let _ = DeleteDC(canvas);
                return None;
            };
            let before = SelectObject(canvas, bitmap.into());
            Some(Sheet { canvas, bitmap, before, points: points.cast(), size: SIZE { cx: width, cy: height } })
        }
    }

    fn points(&mut self) -> &mut [u8] {
        let _ = unsafe { GdiFlush() };
        unsafe { std::slice::from_raw_parts_mut(self.points, (self.size.cx * self.size.cy * 4) as usize) }
    }

    pub fn show(&self, window: HWND, place: Option<Point>) {
        let at = place.map(|place| POINT { x: place.x.round() as i32, y: place.y.round() as i32 });
        let mix = BLENDFUNCTION { BlendOp: AC_SRC_OVER as u8, SourceConstantAlpha: 255, AlphaFormat: AC_SRC_ALPHA as u8, ..Default::default() };
        let from = POINT::default();
        let _ = unsafe {
            UpdateLayeredWindow(window, None, at.as_ref().map(|at| at as *const _), Some(&self.size), Some(self.canvas), Some(&from), COLORREF(0), Some(&mix), ULW_ALPHA)
        };
    }
}

impl Drop for Sheet {
    fn drop(&mut self) {
        unsafe {
            SelectObject(self.canvas, self.before);
            let _ = DeleteObject(self.bitmap.into());
            let _ = DeleteDC(self.canvas);
        }
    }
}

fn font(unit: f64, weight: i32) -> HFONT {
    let height = -(12.0 * unit).round() as i32;
    unsafe {
        CreateFontW(height, 0, 0, 0, weight, 0, 0, 0, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, ANTIALIASED_QUALITY, 0, w!("Segoe UI"))
    }
}

fn make_badge(words: &Words, unit: f64) -> Badge {
    let window = make_window(w!("HypergravityBadge"), TRAITS, None);
    leave_out_of_pictures(window);
    let Some((sheet, stop)) = draw_badge(words, unit) else { return Badge { window, size: SIZE::default(), unit, stop: 0.0 } };
    sheet.show(window, None);
    Badge { window, size: sheet.size, unit, stop }
}

/// The words of the mark side by side, and where the one that stops begins.
pub fn draw_badge(words: &Words, unit: f64) -> Option<(Sheet, f64)> {
    let texts = [(&words.badge, 400), (&words.stop, 600)].map(|(text, weight)| (HSTRING::from(text), font(unit, weight)));
    let measure = |canvas: HDC, (text, font): &(HSTRING, HFONT)| unsafe {
        let before = SelectObject(canvas, (*font).into());
        let mut size = SIZE::default();
        let _ = GetTextExtentPoint32W(canvas, text, &mut size);
        SelectObject(canvas, before);
        size
    };
    let screen = unsafe { CreateCompatibleDC(None) };
    let [said, stop] = [measure(screen, &texts[0]), measure(screen, &texts[1])];
    let _ = unsafe { DeleteDC(screen) };
    let points = |length: f64| (length * unit).round() as i32;
    let (edge, gap, margin) = (points(9.0), points(9.0), points(3.0));

    let mut sheet = Sheet::new(edge * 2 + gap + said.cx + stop.cx, said.cy.max(stop.cy) + margin * 2)?;
    let (back, ink, line) = if is_dark() { ([44u8, 44, 44], 0x00ff_ffff, 90u8) } else { ([249, 249, 249], 0x001b_1b1b, 200) };
    for point in sheet.points().chunks_exact_mut(4) {
        point[..3].copy_from_slice(&back);
    }
    unsafe {
        SetBkMode(sheet.canvas, TRANSPARENT);
        SetTextColor(sheet.canvas, COLORREF(ink));
        for ((text, font), x) in texts.iter().zip([edge, edge + said.cx + gap]) {
            let before = SelectObject(sheet.canvas, (*font).into());
            let _ = TextOutW(sheet.canvas, x, margin, text);
            SelectObject(sheet.canvas, before);
            let _ = DeleteObject((*font).into());
        }
    }
    let size = sheet.size;
    round_off(sheet.points(), size, 8.0 * unit, line);
    Some((sheet, f64::from(edge + said.cx + gap / 2)))
}

/// Round corners and a thin line around the edge.
fn round_off(points: &mut [u8], size: SIZE, radius: f64, line: u8) {
    let (width, height) = (f64::from(size.cx), f64::from(size.cy));
    let radius = radius.min(height / 2.0);
    for (index, point) in points.chunks_exact_mut(4).enumerate() {
        let (x, y) = ((index % size.cx as usize) as f64 + 0.5, (index / size.cx as usize) as f64 + 0.5);
        let (across, down) = ((x - width / 2.0).abs() - width / 2.0 + radius, (y - height / 2.0).abs() - height / 2.0 + radius);
        let outside = across.max(0.0).hypot(down.max(0.0)) + across.max(down).min(0.0) - radius;
        let (cover, edge) = ((0.5 - outside).clamp(0.0, 1.0), (1.5 + outside).clamp(0.0, 1.0));
        for color in &mut point[..3] {
            let mixed = f64::from(*color) * (1.0 - edge) + f64::from(line) * edge;
            *color = (mixed * cover).round() as u8;
        }
        point[3] = (255.0 * cover).round() as u8;
    }
}

/// A circle with a square in it, in the color of the taskbar's own signs.
fn stop_icon() -> HICON {
    let side = unsafe { GetSystemMetrics(SM_CXSMICON) }.max(16);
    let color = if is_dark() { 255u8 } else { 40 };
    let Some(mut sheet) = Sheet::new(side, side) else { return HICON::default() };
    let middle = f64::from(side) / 2.0;
    for (index, point) in sheet.points().chunks_exact_mut(4).enumerate() {
        let (x, y) = ((index as i32 % side) as f64 + 0.5 - middle, (index as i32 / side) as f64 + 0.5 - middle);
        let ring = (x.hypot(y) - middle * 0.86).abs() - middle * 0.08;
        let square = x.abs().max(y.abs()) - middle * 0.34;
        let cover = (0.5 - ring.min(square)).clamp(0.0, 1.0);
        point[..3].fill((f64::from(color) * cover).round() as u8);
        point[3] = (255.0 * cover).round() as u8;
    }
    unsafe {
        let empty = CreateBitmap(side, side, 1, 1, None);
        let icon = CreateIconIndirect(&ICONINFO { fIcon: true.into(), xHotspot: 0, yHotspot: 0, hbmMask: empty, hbmColor: sheet.bitmap });
        let _ = DeleteObject(empty.into());
        icon.unwrap_or_default()
    }
}

// The pointer on the screen

struct PointerMark {
    window: HWND,
    from: Point,
    to: Point,
    began: Instant,
    milliseconds: u64,
    mode: Mode,
    since: Instant,
    pressed: Option<Instant>,
    is_reduced: bool,
    unit: f64,
    shown: Option<(Look, f64)>,
    observer: HWINEVENTHOOK,
}

unsafe extern "system" fn on_front(_: HWINEVENTHOOK, _: u32, _: HWND, _: i32, _: i32, _: u32, _: u32) {
    with_shown(|shown| {
        if let Some(pointer) = shown.pointer.upgrade() {
            // Not from here: it asks this thread to move the pointer.
            std::thread::spawn(move || pointer.look_around());
        }
    });
}

impl PointerMark {
    fn new() -> PointerMark {
        let window = make_window(w!("HypergravityPointer"), WINDOW_EX_STYLE(TRAITS.0 | WS_EX_TRANSPARENT.0 | WS_EX_TOPMOST.0), None);
        leave_out_of_pictures(window);
        let flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS;
        let observer = unsafe { SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None, Some(on_front), 0, 0, flags) };
        let now = Instant::now();
        PointerMark {
            window,
            from: Point::default(),
            to: Point::default(),
            began: now,
            milliseconds: 0,
            mode: Mode::Rest,
            since: now,
            pressed: None,
            is_reduced: is_reduced(),
            unit: 1.0,
            shown: None,
            observer,
        }
    }

    fn place(&self) -> Point {
        let part = if self.milliseconds == 0 { 1.0 } else { self.began.elapsed().as_secs_f64() * 1_000.0 / self.milliseconds as f64 };
        if part >= 1.0 { self.to } else { on_the_way(self.from, self.to, part) }
    }

    fn look(&self) -> Look {
        // It breathes in and out while it works.
        let breath = (self.since.elapsed().as_secs_f64() / 1.35 * std::f64::consts::PI).cos() * 0.26 + 0.74;
        let glow = match (self.mode, self.is_reduced) {
            (Mode::Rest, _) => 0.22,
            (_, true) => 1.0,
            // In steps, so that not every moment needs a drawing of its own.
            _ => (breath * 24.0).round() / 24.0,
        };
        let length = if self.is_reduced { 0.16 } else { 0.36 };
        let ring = self.pressed.map(|pressed| pressed.elapsed().as_secs_f64() / length).filter(|part| *part < 1.0);
        let grown = |part: f64| if self.is_reduced { 1.0 } else { 0.28 + 0.72 * (1.0 - (1.0 - part).powi(2)) };
        Look { glow, is_writing: self.mode == Mode::Write, ring: ring.map(|part| (grown(part), 1.0 - part)) }
    }

    /// Shows how it is at this moment. Says whether it changes any more.
    fn go_on(&mut self) -> bool {
        let (place, look) = (self.place(), self.look());
        let corner = Point::new(place.x - REACH * self.unit, place.y - REACH * self.unit);
        if self.shown != Some((look, self.unit)) {
            let picture: Picture = draw(look, self.unit);
            if let Some(mut sheet) = Sheet::new(picture.width as i32, picture.height as i32) {
                sheet.points().copy_from_slice(&picture.points);
                sheet.show(self.window, Some(corner));
            }
            self.shown = Some((look, self.unit));
        }
        let flags = SWP_NOACTIVATE | SWP_NOSIZE | SWP_SHOWWINDOW;
        let _ = unsafe { SetWindowPos(self.window, Some(HWND_TOPMOST), corner.x.round() as i32, corner.y.round() as i32, 0, 0, flags) };
        let is_moving = self.milliseconds > 0 && self.began.elapsed().as_millis() < u128::from(self.milliseconds);
        is_moving || look.ring.is_some() || self.mode != Mode::Rest && !self.is_reduced
    }
}

impl Drop for PointerMark {
    fn drop(&mut self) {
        unsafe {
            let _ = UnhookWinEvent(self.observer);
            let _ = DestroyWindow(self.window);
        }
    }
}

fn is_reduced() -> bool {
    let mut has_motion = BOOL(1);
    let _ = unsafe { SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, Some((&mut has_motion as *mut BOOL).cast()), SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0)) };
    !has_motion.as_bool()
}

pub fn displays() -> Vec<Display> {
    unsafe extern "system" fn note(monitor: HMONITOR, _: HDC, _: *mut RECT, list: LPARAM) -> BOOL {
        let mut about = MONITORINFO { cbSize: size_of::<MONITORINFO>() as u32, ..Default::default() };
        let (mut across, mut down) = (96, 96);
        unsafe {
            let _ = GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, &mut across, &mut down);
            if GetMonitorInfoW(monitor, &mut about).as_bool() {
                let rect = |edges: RECT| Rect::from_edges(f64::from(edges.left), f64::from(edges.top), f64::from(edges.right), f64::from(edges.bottom));
                let display = Display { frame: rect(about.rcMonitor), free: rect(about.rcWork), unit: f64::from(across) / 96.0 };
                (*(list.0 as *mut Vec<Display>)).push(display);
            }
        }
        true.into()
    }
    let mut list: Vec<Display> = Vec::new();
    let _ = unsafe { EnumDisplayMonitors(None, None, Some(note), LPARAM(&mut list as *mut _ as isize)) };
    list
}

/// Shows the pointer of a live session.
pub struct Screen(pub Ui);

impl Canvas for Screen {
    fn displays(&self) -> Vec<Display> {
        displays()
    }

    fn is_reduced(&self) -> bool {
        is_reduced()
    }

    fn show(&self, is_shown: bool) {
        self.0.run(move |shown| shown.mark = is_shown.then(|| shown.mark.take().unwrap_or_else(PointerMark::new)));
    }

    fn go(&self, to: Point, milliseconds: u64) {
        let unit = displays().iter().find(|display| display.frame.contains(to)).map_or(1.0, |display| display.unit);
        self.0.run(move |shown| {
            shown.mark.get_or_insert_with(PointerMark::new);
            shown.change_pointer(|mark| {
                mark.from = if milliseconds == 0 { to } else { mark.place() };
                (mark.to, mark.milliseconds, mark.began, mark.unit) = (to, milliseconds, Instant::now(), unit);
            });
        });
    }

    fn mode(&self, mode: Mode) {
        self.0.run(move |shown| {
            shown.change_pointer(|mark| {
                if mark.mode == Mode::Rest {
                    mark.since = Instant::now();
                }
                mark.mode = mode;
            });
        });
    }

    fn press(&self, _: Point) {
        self.0.run(|shown| shown.change_pointer(|mark| mark.pressed = Some(Instant::now())));
    }
}

/// Both kinds of signs together.
pub struct WinSigns {
    ui: Ui,
    watch: Arc<Watch>,
    pointer: Arc<Pointer>,
}

impl WinSigns {
    pub fn new(ui: Ui, watch: Arc<Watch>, pointer: Arc<Pointer>) -> WinSigns {
        WinSigns { ui, watch, pointer }
    }

    fn change(&self, change: impl FnOnce(&mut Shown) + Send + 'static) {
        let (watch, pointer) = (Arc::downgrade(&self.watch), Arc::downgrade(&self.pointer));
        self.ui.run(move |shown| {
            (shown.watch, shown.pointer) = (watch, pointer);
            change(shown);
        });
    }
}

impl Signs for WinSigns {
    fn begin(&self, session: &str, words: Option<&Words>, live: bool, idle: bool) {
        if let Some(words) = words.cloned() {
            let session = session.to_owned();
            self.change(move |shown| shown.show(session, words));
        }
        if live {
            self.pointer.show(session, idle);
        } else {
            self.pointer.hide(session);
        }
    }

    fn end(&self, session: &str, hand_over: bool) {
        if hand_over {
            self.change(Shown::update);
            self.pointer.rest(session);
        } else {
            let gone = session.to_owned();
            self.change(move |shown| shown.hide(&gone));
            self.pointer.hide(session);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_mark_lies_beside_the_buttons_of_the_title() {
        let window = Rect::new(100.0, 50.0, 800.0, 600.0);
        assert_eq!(badge_place(window, 140.0, 200.0, 1.0), Point::new(552.0, 55.0));
        assert_eq!(badge_place(window, 210.0, 300.0, 1.5), Point::new(378.0, 58.0));
        // In a small window it begins at the left edge.
        assert_eq!(badge_place(Rect::new(0.0, 0.0, 170.0, 100.0), 140.0, 200.0, 1.0), Point::new(8.0, 5.0));
    }

    #[test]
    fn the_mark_has_round_corners_and_two_words() {
        let words = Words { badge: "Hypergravity works here".into(), stop: "Stop".into() };
        let (mut sheet, stop) = draw_badge(&words, 1.0).unwrap();
        let (width, height) = (sheet.size.cx as usize, sheet.size.cy as usize);
        assert!(stop > width as f64 / 2.0 && stop < width as f64);
        let solid = |points: &[u8], x: usize, y: usize| points[(y * width + x) * 4 + 3];
        let points = sheet.points();
        assert_eq!((solid(points, 0, 0), solid(points, width - 1, height - 1), solid(points, width / 2, height / 2)), (0, 0, 255));
        // No color is stronger than its point is solid, as Windows wants it.
        assert!(points.chunks_exact(4).all(|point| point[..3].iter().all(|color| *color <= point[3])));
        let (larger, _) = draw_badge(&words, 2.0).unwrap();
        assert!(larger.size.cx > sheet.size.cx * 3 / 2);
    }
}
