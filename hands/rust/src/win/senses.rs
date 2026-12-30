//! What Windows says about the person: that they pressed or clicked, and where their pointer is. The hooks for that are
//! there only while somebody works, and see nothing but Escape and whether any key was pressed.

use super::input::{MARK, OWNER};
use super::window;
use crate::geometry::Point;
use crate::senses::{uptime, Attention, Pid, ScreenWindow, Senses};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering::Relaxed};
use std::sync::mpsc::{channel, Sender};
use std::sync::{Mutex, OnceLock};
use windows::Win32::Foundation::{HANDLE, HWND, LPARAM, LRESULT, POINT, WPARAM};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::RemoteDesktop::{
    WTSFreeMemory, WTSQuerySessionInformationW, WTSSessionInfoEx, WTSINFOEXW, WTS_CURRENT_SERVER_HANDLE, WTS_CURRENT_SESSION,
};
use windows::Win32::System::StationsAndDesktops::{
    CloseDesktop, GetUserObjectInformationW, OpenInputDesktop, DESKTOP_CONTROL_FLAGS, DESKTOP_READOBJECTS, UOI_NAME,
};
use windows::Win32::System::SystemInformation::GetTickCount;
use windows::Win32::System::Threading::GetCurrentThreadId;
use windows::Win32::UI::Input::KeyboardAndMouse::*;
use windows::Win32::UI::WindowsAndMessaging::*;

/// How long a press of Escape is remembered, so that nobody who looks now and then misses a short one.
const HELD: u64 = 40;

#[derive(Default)]
struct Seen {
    keys: AtomicU32,
    clicks: AtomicU32,
    moves: AtomicU32,
    /// Milliseconds of our own clock. 0 for never.
    last_key: AtomicU64,
    last_click: AtomicU64,
    listens_since: AtomicU64,
    is_escape_down: AtomicBool,
    escaped: AtomicU64,
    /// Control and Escape is down right now, so its end belongs to it too.
    is_stopping: AtomicBool,
    is_idle: AtomicBool,
    hook_thread: AtomicU32,
}

static SEEN: OnceLock<Seen> = OnceLock::new();

fn seen() -> &'static Seen {
    SEEN.get_or_init(Seen::default)
}

fn now() -> u64 {
    (uptime() * 1_000.0) as u64
}

/// What the person asked for with a key.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Wish {
    /// Control and Escape.
    Stop,
    /// Escape, while a live conversation waits. The third one stops it.
    Escape(f64),
}

static WISHES: Mutex<Option<Sender<Wish>>> = Mutex::new(None);

/// Calls `hear` for every wish, on a thread of its own: Windows waits for a hook, so nothing may take long there.
pub fn on_wish(hear: impl Fn(Wish) + Send + 'static) {
    let (send, receive) = channel();
    std::thread::spawn(move || receive.into_iter().for_each(hear));
    *WISHES.lock().unwrap_or_else(|broken| broken.into_inner()) = Some(send);
}

fn wish(what: Wish) {
    if let Some(send) = &*WISHES.lock().unwrap_or_else(|broken| broken.into_inner()) {
        let _ = send.send(what);
    }
}

/// While the phone of the person shows the screen, only what is done at the PC itself may stop that.
static IS_FOR_PHONE: AtomicBool = AtomicBool::new(false);

pub fn serve_phone() {
    IS_FOR_PHONE.store(true, Relaxed);
}

fn is_ours(mark: usize) -> bool {
    mark == MARK || mark == OWNER && IS_FOR_PHONE.load(Relaxed)
}

/// Keys that only change others, or that change the sound.
fn is_silent(code: u32) -> bool {
    matches!(code, 0x10..=0x12 | 0x14 | 0x5b | 0x5c | 0xa0..=0xb7)
}

unsafe extern "system" fn on_key(code: i32, message: WPARAM, about: LPARAM) -> LRESULT {
    if code == HC_ACTION as i32 {
        let key = unsafe { &*(about.0 as *const KBDLLHOOKSTRUCT) };
        if !is_ours(key.dwExtraInfo) && note_key(key.vkCode, [WM_KEYDOWN, WM_SYSKEYDOWN].contains(&(message.0 as u32))) {
            return LRESULT(1);
        }
    }
    unsafe { CallNextHookEx(None, code, message, about) }
}

/// Says whether the key ends here.
fn note_key(code: u32, is_down: bool) -> bool {
    let seen = seen();
    if code == u32::from(VK_ESCAPE.0) {
        let was_down = seen.is_escape_down.swap(is_down, Relaxed);
        let is_first = is_down && !was_down;
        if is_down && is_held(VK_CONTROL) && !is_held(VK_SHIFT) && !is_held(VK_MENU) {
            if is_first {
                wish(Wish::Stop);
            }
            seen.is_stopping.store(true, Relaxed);
            return true;
        }
        if !is_down && seen.is_stopping.swap(false, Relaxed) {
            return true;
        }
        if is_first {
            seen.escaped.store(now(), Relaxed);
            if seen.is_idle.load(Relaxed) {
                wish(Wish::Escape(uptime()));
            }
        }
    }
    if is_down && !is_silent(code) {
        seen.keys.fetch_add(1, Relaxed);
        seen.last_key.store(now(), Relaxed);
    }
    false
}

unsafe extern "system" fn on_mouse(code: i32, message: WPARAM, about: LPARAM) -> LRESULT {
    if code == HC_ACTION as i32 {
        let mouse = unsafe { &*(about.0 as *const MSLLHOOKSTRUCT) };
        if !is_ours(mouse.dwExtraInfo) {
            let seen = seen();
            match message.0 as u32 {
                WM_MOUSEMOVE => _ = seen.moves.fetch_add(1, Relaxed),
                WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_MBUTTONDOWN | WM_XBUTTONDOWN => {
                    seen.clicks.fetch_add(1, Relaxed);
                    seen.last_click.store(now(), Relaxed);
                }
                _ => {}
            }
        }
    }
    unsafe { CallNextHookEx(None, code, message, about) }
}

/// Listens until somebody says that it is enough.
fn listen() {
    let (send, receive) = channel();
    std::thread::spawn(move || unsafe {
        let mut message = MSG::default();
        // Asking for a message once gives this thread a place for them.
        let _ = PeekMessageW(&mut message, None, 0, 0, PM_NOREMOVE);
        let _ = send.send(GetCurrentThreadId());
        let own = GetModuleHandleW(None).ok().map(|module| module.into());
        let hooks = [SetWindowsHookExW(WH_KEYBOARD_LL, Some(on_key), own, 0), SetWindowsHookExW(WH_MOUSE_LL, Some(on_mouse), own, 0)];
        while GetMessageW(&mut message, None, 0, 0).as_bool() {}
        for hook in hooks.into_iter().flatten() {
            let _ = UnhookWindowsHookEx(hook);
        }
    });
    let seen = seen();
    seen.hook_thread.store(receive.recv().unwrap_or(0), Relaxed);
    seen.listens_since.store(now(), Relaxed);
}

fn stop_listening() {
    let seen = seen();
    let thread = seen.hook_thread.swap(0, Relaxed);
    if thread != 0 {
        let _ = unsafe { PostThreadMessageW(thread, WM_QUIT, WPARAM(0), LPARAM(0)) };
    }
    seen.listens_since.store(0, Relaxed);
    seen.is_escape_down.store(false, Relaxed);
}

/// `may_listen` is false in tests that must not notice anything of the person. Then it is as if nobody was here.
pub struct RealSenses {
    may_listen: bool,
}

impl RealSenses {
    pub fn new(may_listen: bool) -> RealSenses {
        RealSenses { may_listen }
    }

    /// Seconds since something came from the keyboard or the mouse, also a move, and also from the hands.
    fn since_any_input() -> f64 {
        let mut last = LASTINPUTINFO { cbSize: size_of::<LASTINPUTINFO>() as u32, dwTime: 0 };
        if !unsafe { GetLastInputInfo(&mut last) }.as_bool() {
            return 0.0;
        }
        f64::from(unsafe { GetTickCount() }.wrapping_sub(last.dwTime)) / 1_000.0
    }

    /// The hooks know it exactly. Before they came nothing is known but the last input of any kind.
    fn since(&self, last: u64) -> f64 {
        if !self.may_listen {
            return 3_600.0;
        }
        let since = seen().listens_since.load(Relaxed);
        let passed = |then: u64| now().saturating_sub(then) as f64 / 1_000.0;
        if since == 0 {
            Self::since_any_input()
        } else if last > since {
            passed(last)
        } else {
            passed(since).max(Self::since_any_input())
        }
    }
}

fn is_held(key: VIRTUAL_KEY) -> bool {
    let state = unsafe { GetAsyncKeyState(i32::from(key.0)) };
    state < 0
}

impl Senses for RealSenses {
    fn keys(&self) -> u32 {
        seen().keys.load(Relaxed)
    }

    fn clicks(&self) -> u32 {
        seen().clicks.load(Relaxed)
    }

    fn moves(&self) -> u32 {
        seen().moves.load(Relaxed)
    }

    fn idle(&self) -> f64 {
        self.since(seen().last_key.load(Relaxed)).min(self.since_click())
    }

    fn since_click(&self) -> f64 {
        self.since(seen().last_click.load(Relaxed))
    }

    fn pointer(&self) -> Point {
        let mut place = POINT::default();
        let _ = unsafe { GetCursorPos(&mut place) };
        Point::new(f64::from(place.x), f64::from(place.y))
    }

    fn is_escape_down(&self) -> bool {
        let seen = seen();
        if seen.listens_since.load(Relaxed) == 0 {
            return self.may_listen && is_held(VK_ESCAPE);
        }
        let pressed = seen.escaped.load(Relaxed);
        seen.is_escape_down.load(Relaxed) || pressed != 0 && now().saturating_sub(pressed) < HELD
    }

    fn is_switch_down(&self) -> bool {
        self.may_listen && [VK_MENU, VK_LWIN, VK_RWIN].into_iter().any(is_held)
    }

    fn is_locked(&self) -> bool {
        desktop() != Desktop::Open
    }

    fn front(&self) -> Option<Pid> {
        window::front().map(window::pid)
    }

    fn windows(&self) -> Vec<ScreenWindow> {
        window::on_screen()
    }

    fn app_at(&self, point: Point) -> Option<Pid> {
        window::app_at(point)
    }

    fn attend(&self, attention: Attention) {
        if !self.may_listen {
            return;
        }
        seen().is_idle.store(attention == Attention::StopKeys, Relaxed);
        let is_listening = seen().hook_thread.load(Relaxed) != 0;
        match (attention != Attention::None, is_listening) {
            (true, false) => listen(),
            (false, true) => stop_listening(),
            _ => {}
        }
    }
}

// The screen

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Desktop {
    Open,
    Locked,
    /// Windows asks something on a desktop of its own, such as whether a program may change this PC. Only the person
    /// answers there.
    Asking,
}

/// `session` says whether the session is locked, and `input` is the name of the desktop that gets the keys, if this
/// program may know it. `None`: Windows did not say it.
pub fn judge(session: Option<bool>, input: Option<&str>, is_lock_screen: bool) -> Desktop {
    match (session, input) {
        _ if is_lock_screen => Desktop::Locked,
        (Some(true), _) => Desktop::Locked,
        (_, Some(name)) if name.eq_ignore_ascii_case("Default") => Desktop::Open,
        (Some(false), _) => Desktop::Asking,
        (None, _) => Desktop::Locked,
    }
}

pub fn desktop() -> Desktop {
    let front = window::front();
    let is_lock_screen = front.is_some_and(|front| window::class(front) == "Windows.UI.Core.CoreWindow" && is_lock_app(front));
    judge(is_session_locked(), input_desktop().as_deref(), is_lock_screen)
}

fn is_lock_app(window: HWND) -> bool {
    super::apps::of(window).is_some_and(|app| app.program == "lockapp.exe")
}

fn input_desktop() -> Option<String> {
    unsafe {
        let desktop = OpenInputDesktop(DESKTOP_CONTROL_FLAGS(0), false, DESKTOP_READOBJECTS).ok()?;
        let mut name = [0u16; 128];
        let is_known = GetUserObjectInformationW(HANDLE(desktop.0), UOI_NAME, Some(name.as_mut_ptr().cast()), size_of_val(&name) as u32, None).is_ok();
        let _ = CloseDesktop(desktop);
        is_known.then(|| String::from_utf16_lossy(&name).trim_end_matches('\0').to_owned())
    }
}

/// Asking takes a moment, and this is needed many times a second.
fn is_session_locked() -> Option<bool> {
    static KNOWN: Mutex<Option<(u64, Option<bool>)>> = Mutex::new(None);
    let mut known = KNOWN.lock().unwrap_or_else(|broken| broken.into_inner());
    if let Some((_, answer)) = known.filter(|(when, _)| now().saturating_sub(*when) < 120) {
        return answer;
    }
    let answer = unsafe {
        let (mut data, mut length) = (windows::core::PWSTR::null(), 0);
        let asked = WTSQuerySessionInformationW(Some(WTS_CURRENT_SERVER_HANDLE), WTS_CURRENT_SESSION, WTSSessionInfoEx, &mut data, &mut length);
        if asked.is_ok() && !data.is_null() && length as usize >= size_of::<WTSINFOEXW>() {
            let info = &*data.0.cast::<WTSINFOEXW>();
            let flags = info.Data.WTSInfoExLevel1.SessionFlags;
            WTSFreeMemory(data.0.cast());
            // 0 is locked and 1 is not. Everything else is unknown.
            match flags {
                0 => Some(true),
                1 => Some(false),
                _ => None,
            }
        } else {
            None
        }
    };
    *known = Some((now(), answer));
    answer
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_current_desktop_is_open() {
        assert_eq!(judge(Some(false), Some("Default"), false), Desktop::Open);
        assert_eq!(judge(None, Some("Default"), false), Desktop::Open);
        assert_eq!(judge(Some(true), Some("Default"), false), Desktop::Locked);
        assert_eq!(judge(Some(false), Some("Default"), true), Desktop::Locked);
        // A question of Windows itself has a desktop that nobody else may open.
        assert_eq!(judge(Some(false), None, false), Desktop::Asking);
        assert_eq!(judge(Some(false), Some("Winlogon"), false), Desktop::Asking);
        // What is not known counts as locked.
        assert_eq!(judge(None, None, false), Desktop::Locked);
        assert_eq!(judge(None, Some("Winlogon"), false), Desktop::Locked);
    }

    #[test]
    fn a_key_is_counted_but_not_read() {
        let seen = seen();
        let before = seen.keys.load(Relaxed);
        assert!(!note_key(0x41, true));
        assert!(!note_key(0x41, false));
        // Shift alone, and louder.
        assert!(!note_key(0xa0, true));
        assert!(!note_key(0xaf, true));
        assert_eq!(seen.keys.load(Relaxed), before + 1);
        assert!(!note_key(0x1b, true));
        assert!(seen.is_escape_down.load(Relaxed));
        assert!(!note_key(0x1b, false));
        assert!(!seen.is_escape_down.load(Relaxed));
        assert_eq!(seen.keys.load(Relaxed), before + 2);
    }
}
