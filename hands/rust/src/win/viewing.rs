//! What the person at the PC sees while their phone shows the screen: a mark at the top that says so and stops it. Three
//! presses of Escape stop it too. The display is woken for that and stays on, and nothing is shown while the PC is locked.

use super::input::{moved, send_as, OWNER};
use super::senses::{desktop, on_wish, Desktop, RealSenses, Wish};
use super::signs::draw_badge;
use super::window;
use crate::geometry::{Point, Rect};
use crate::question::Words;
use crate::screen::{wake, Display, EscapePresses, Failure, Guard};
use crate::senses::{Attention, Senses};
use std::cell::Cell;
use std::ffi::c_void;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering::Relaxed};
use std::sync::mpsc::channel;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use windows::core::{w, PWSTR};
use windows::Win32::Foundation::{CloseHandle, HANDLE, HINSTANCE, HWND, LPARAM, LRESULT, POINT, WPARAM};
use windows::Win32::Graphics::Gdi::{GetMonitorInfoW, MonitorFromPoint, MONITORINFO, MONITOR_DEFAULTTOPRIMARY};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Power::*;
use windows::Win32::System::SystemServices::{GUID_SESSION_DISPLAY_STATUS, POWER_REQUEST_CONTEXT_VERSION};
use windows::Win32::System::Threading::{POWER_REQUEST_CONTEXT_SIMPLE_STRING, REASON_CONTEXT, REASON_CONTEXT_0};
use windows::Win32::UI::HiDpi::GetDpiForSystem;
use windows::Win32::UI::Input::KeyboardAndMouse::MOUSE_EVENT_FLAGS;
use windows::Win32::UI::WindowsAndMessaging::*;

/// The main screen: all of it, and what the taskbar leaves of it.
pub fn main_screen() -> Option<(Rect, Rect)> {
    let mut about = MONITORINFO { cbSize: size_of::<MONITORINFO>() as u32, ..Default::default() };
    let is_known = unsafe { GetMonitorInfoW(MonitorFromPoint(POINT::default(), MONITOR_DEFAULTTOPRIMARY), &mut about) }.as_bool();
    is_known.then(|| (window::from_edges(about.rcMonitor), window::from_edges(about.rcWork)))
}

// The display

/// 0 for a display that is off, 1 for one that is on, 2 for one that is only darker.
static DISPLAY: AtomicU32 = AtomicU32::new(1);

unsafe extern "system" fn on_display(_: *const c_void, _: u32, about: *const c_void) -> u32 {
    let about = unsafe { &*about.cast::<POWERBROADCAST_SETTING>() };
    if about.PowerSetting == GUID_SESSION_DISPLAY_STATUS && about.DataLength as usize >= size_of::<u32>() {
        DISPLAY.store(unsafe { about.Data.as_ptr().cast::<u32>().read_unaligned() }, Relaxed);
    }
    0
}

#[derive(Default)]
struct RealDisplay {
    request: Option<HANDLE>,
    news: Option<HPOWERNOTIFY>,
}

// Both are numbers that Windows knows from every thread.
unsafe impl Send for RealDisplay {}

impl Display for RealDisplay {
    fn wake(&mut self) -> Result<(), Failure> {
        // Windows says at once how it is, and later whenever that changes.
        let about = DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS { Callback: Some(on_display), Context: std::ptr::null_mut() };
        let mut news = std::ptr::null_mut();
        let done = unsafe {
            PowerSettingRegisterNotification(&GUID_SESSION_DISPLAY_STATUS, DEVICE_NOTIFY_CALLBACK, HANDLE((&raw const about).cast_mut().cast()), &mut news)
        };
        self.news = done.is_ok().then_some(HPOWERNOTIFY(news as isize));
        if self.is_asleep() {
            // A move to where the pointer is already.
            let place = RealSenses::new(true).pointer();
            send_as(OWNER, vec![moved(place, MOUSE_EVENT_FLAGS(0))]);
        }
        Ok(())
    }

    fn stay_on(&mut self) -> Result<(), Failure> {
        let mut why: Vec<u16> = "Viewing this computer from your phone\0".encode_utf16().collect();
        let about = REASON_CONTEXT {
            Version: POWER_REQUEST_CONTEXT_VERSION,
            Flags: POWER_REQUEST_CONTEXT_SIMPLE_STRING,
            Reason: REASON_CONTEXT_0 { SimpleReasonString: PWSTR(why.as_mut_ptr()) },
        };
        let request = unsafe { PowerCreateRequest(&about) }.map_err(|_| Failure::Unavailable)?;
        self.request = Some(request);
        unsafe { PowerSetRequest(request, PowerRequestDisplayRequired) }.map_err(|_| Failure::Unavailable)
    }

    fn is_asleep(&self) -> bool {
        DISPLAY.load(Relaxed) == 0
    }

    fn let_go(&mut self) {
        unsafe {
            if let Some(request) = self.request.take() {
                let _ = PowerClearRequest(request, PowerRequestDisplayRequired);
                let _ = CloseHandle(request);
            }
            if let Some(news) = self.news.take() {
                let _ = PowerSettingUnregisterNotification(news);
            }
        }
    }
}

// The mark

const ON_TOP: usize = 1;

thread_local! {
    /// Where the word that stops begins in the mark.
    static STOP: Cell<f64> = const { Cell::new(0.0) };
    static ON_STOP: Cell<Option<Arc<AtomicBool>>> = const { Cell::new(None) };
}

unsafe extern "system" fn on_mark(window: HWND, message: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    let is_at_stop = |x: i32| f64::from(x) >= STOP.get();
    match message {
        WM_MOUSEACTIVATE => return LRESULT(MA_NOACTIVATE as isize),
        WM_LBUTTONUP if is_at_stop(i32::from(l.0 as i16)) => {
            if let Some(stop) = ON_STOP.take() {
                stop.store(true, Relaxed);
            }
        }
        // Whatever else wants to be on top, this lies over it again.
        WM_TIMER => put(window, None),
        WM_DESTROY => unsafe { PostQuitMessage(0) },
        _ => return unsafe { DefWindowProcW(window, message, w, l) },
    }
    LRESULT(0)
}

fn put(window: HWND, place: Option<Point>) {
    let stays = if place.is_some() { SET_WINDOW_POS_FLAGS(0) } else { SWP_NOMOVE };
    let at = place.unwrap_or_default();
    let _ = unsafe { SetWindowPos(window, Some(HWND_TOPMOST), at.x as i32, at.y as i32, 0, 0, SWP_NOACTIVATE | SWP_NOSIZE | SWP_SHOWWINDOW | stays) };
}

fn words(is_controlling: bool) -> Words {
    let badge = if is_controlling { "Your phone controls this computer" } else { "Your phone sees this computer" };
    Words { badge: badge.into(), stop: "Stop".into() }
}

/// Shows the mark on a thread of its own, and gives back its window once it can be seen.
fn show_mark(is_controlling: bool, room: Rect, stop: Arc<AtomicBool>) -> Option<isize> {
    let (send, receive) = channel();
    std::thread::spawn(move || {
        let make = || unsafe {
            let own: HINSTANCE = GetModuleHandleW(None).ok()?.into();
            let class = w!("HypergravityScreenMark");
            let cursor = LoadCursorW(None, IDC_HAND).unwrap_or_default();
            RegisterClassW(&WNDCLASSW { lpfnWndProc: Some(on_mark), hInstance: own, lpszClassName: class, hCursor: cursor, ..Default::default() });
            let traits = WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST;
            // Larger than the mark of an agent: this is about the whole screen.
            let unit = f64::from(GetDpiForSystem()) / 96.0 * 14.0 / 11.0;
            let (sheet, begin) = draw_badge(&words(is_controlling), unit)?;
            STOP.set(begin);
            ON_STOP.set(Some(stop));
            let window = CreateWindowExW(traits, class, w!(""), WS_POPUP, 0, 0, 0, 0, None, None, Some(own), None).ok()?;
            sheet.show(window, None);
            put(window, Some(Point::new((room.middle().x - f64::from(sheet.size.cx) / 2.0).round(), (room.y + 8.0 * unit).round())));
            SetTimer(Some(window), ON_TOP, 500, None);
            Some(window.0 as isize)
        };
        let window = make();
        let _ = send.send(window);
        let mut message = MSG::default();
        while window.is_some() && unsafe { GetMessageW(&mut message, None, 0, 0) }.as_bool() {
            unsafe { DispatchMessageW(&message) };
        }
    });
    receive.recv_timeout(Duration::from_secs(2)).ok().flatten()
}

// The guard

pub struct ScreenGuard {
    senses: RealSenses,
    display: RealDisplay,
    bounds: Option<Rect>,
    mark: Option<isize>,
    is_stopped: Arc<AtomicBool>,
}

impl Default for ScreenGuard {
    fn default() -> Self {
        ScreenGuard {
            senses: RealSenses::new(true),
            display: RealDisplay::default(),
            bounds: main_screen().map(|(all, _)| all),
            mark: None,
            is_stopped: Arc::default(),
        }
    }
}

/// `must_be_open`: also no question of Windows itself. One that comes later only takes no input, and the last picture stays.
fn authorize(bounds: Option<Rect>, must_be_open: bool) -> Result<(), Failure> {
    let state = desktop();
    let is_same = bounds.is_some() && main_screen().map(|(all, _)| all) == bounds;
    if state == Desktop::Locked || must_be_open && state != Desktop::Open || !is_same {
        return Err(Failure::Locked);
    }
    Ok(())
}

impl Guard for ScreenGuard {
    fn show(&mut self, is_controlling: bool) -> Result<(), Failure> {
        let bounds = self.bounds;
        wake(&mut self.display, || authorize(bounds, true), Duration::from_secs(2))?;
        self.check()?;
        let (_, room) = main_screen().ok_or(Failure::Locked)?;
        self.mark = Some(show_mark(is_controlling, room, self.is_stopped.clone()).ok_or(Failure::Unavailable)?);
        let (presses, stop) = (Mutex::new(EscapePresses::default()), self.is_stopped.clone());
        on_wish(move |wish| {
            let stops = match wish {
                Wish::Stop => true,
                Wish::Escape(when) => presses.lock().unwrap_or_else(|broken| broken.into_inner()).stops(when),
            };
            if stops {
                stop.store(true, Relaxed);
            }
        });
        self.senses.attend(Attention::StopKeys);
        Ok(())
    }

    fn check(&mut self) -> Result<(), Failure> {
        authorize(self.bounds, false)?;
        if self.display.is_asleep() {
            return Err(Failure::Locked);
        }
        let is_hidden = self.mark.is_some_and(|mark| !window::is_visible(HWND(mark as *mut _)));
        if is_hidden || self.is_stopped.load(Relaxed) { Err(Failure::Stopped) } else { Ok(()) }
    }

    fn hide(&mut self) {
        self.senses.attend(Attention::None);
        if let Some(mark) = self.mark.take() {
            let _ = unsafe { PostMessageW(Some(HWND(mark as *mut _)), WM_CLOSE, WPARAM(0), LPARAM(0)) };
        }
        self.display.let_go();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nothing_is_shown_of_another_screen() {
        let Some((all, _)) = main_screen() else { return };
        assert_eq!(authorize(None, false), Err(Failure::Locked));
        assert_eq!(authorize(Some(Rect { width: all.width + 1.0, ..all }), false), Err(Failure::Locked));
    }

    #[test]
    #[ignore = "shows the mark at the top of the screen for a moment, and listens for Escape as long"]
    fn the_mark_is_on_top_takes_nothing_and_stops() {
        let front = window::front();
        let mut guard = ScreenGuard::default();
        guard.show(false).unwrap();
        let mark = HWND(guard.mark.unwrap() as *mut _);
        assert_eq!(guard.check(), Ok(()));
        assert!(window::is_visible(mark) && window::extended_style(mark).contains(WS_EX_TOPMOST));
        assert_eq!(window::front(), front);
        let click = |x: isize| unsafe { SendMessageW(mark, WM_LBUTTONUP, None, Some(LPARAM(x))) };
        click(5);
        assert_eq!(guard.check(), Ok(()));
        click(window::frame(mark).width as isize - 10);
        assert_eq!(guard.check(), Err(Failure::Stopped));
        guard.hide();
        std::thread::sleep(Duration::from_millis(100));
        assert!(!window::is_there(mark) && guard.display.request.is_none());
    }
}
