//! Waits for the click, reads the window through UI Automation, draws it, and looks for words in the picture where
//! the app says none.

use super::{cleaned, fitted, is_blocked, label, CaptureEvent, Refusal, Words};
use base64::Engine;
use std::cell::RefCell;
use std::sync::atomic::{AtomicBool, Ordering::SeqCst};
use std::sync::{mpsc, Arc};
use std::time::{Duration, Instant};
use windows::core::{Interface, BSTR, PWSTR};
use windows::Graphics::Imaging::{BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap};
use windows::Media::Ocr::OcrEngine;
use windows::Storage::Streams::DataWriter;
use windows::Win32::Foundation::{CloseHandle, HANDLE, HWND, LPARAM, LRESULT, POINT, RECT, WPARAM};
use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_EXTENDED_FRAME_BOUNDS};
use windows::Win32::Graphics::Gdi::{
    CreateCompatibleDC, CreateDIBSection, DeleteDC, DeleteObject, GdiFlush, SelectObject, BITMAPINFO, BITMAPINFOHEADER, DIB_RGB_COLORS,
};
use windows::Win32::Graphics::Imaging::*;
use windows::Win32::Security::{GetSidSubAuthority, GetSidSubAuthorityCount, GetTokenInformation, TokenIntegrityLevel, TOKEN_MANDATORY_LABEL, TOKEN_QUERY};
use windows::Win32::Storage::Xps::{PrintWindow, PRINT_WINDOW_FLAGS};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoUninitialize, IStream, CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED, STATFLAG_NONAME, STATSTG, STREAM_SEEK_SET,
};
use windows::Win32::System::Threading::{
    GetCurrentProcess, GetCurrentProcessId, GetCurrentThreadId, OpenProcess, OpenProcessToken, QueryFullProcessImageNameW, PROCESS_NAME_WIN32,
    PROCESS_QUERY_LIMITED_INFORMATION,
};
use windows::Win32::UI::Accessibility::*;
use windows::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, VK_CONTROL, VK_ESCAPE, VK_LWIN, VK_MENU, VK_RWIN, VK_SHIFT};
use windows::Win32::UI::Shell::SHCreateMemStream;
use windows::Win32::UI::WindowsAndMessaging::*;

// Waiting for the click

/// What the hooks of the waiting thread share.
struct Looking {
    thread: u32,
    /// A click or Esc was taken. What follows it, until it is let go, goes to no app either.
    has_taken: bool,
    clicked: Option<POINT>,
}

thread_local! {
    static LOOKING: RefCell<Option<Looking>> = const { RefCell::new(None) };
}

const TAKEN: u32 = WM_APP + 1;
const LET_GO: u32 = WM_APP + 2;

/// Low-level hooks need a thread that waits for messages.
pub struct Watch {
    thread: u32,
    is_wanted: Arc<AtomicBool>,
    worker: Option<std::thread::JoinHandle<()>>,
}

impl Watch {
    pub fn start(on_event: impl Fn(CaptureEvent) + Send + Sync + 'static) -> Result<Self, String> {
        let (said, heard) = mpsc::channel();
        let is_wanted = Arc::new(AtomicBool::new(true));
        let still = is_wanted.clone();
        let worker = std::thread::Builder::new().name("capture".into()).spawn(move || unsafe { wait(&said, Arc::new(on_event), &still) }).map_err(|error| error.to_string())?;
        match heard.recv() {
            Ok(thread) => Ok(Watch { thread, is_wanted, worker: Some(worker) }),
            Err(_) => Err("Couldn’t capture that window.".to_string()),
        }
    }
}

impl Drop for Watch {
    fn drop(&mut self) {
        self.is_wanted.store(false, SeqCst);
        let _ = unsafe { PostThreadMessageW(self.thread, WM_QUIT, WPARAM(0), LPARAM(0)) };
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

unsafe fn wait(said: &mpsc::Sender<u32>, on_event: Arc<impl Fn(CaptureEvent) + Send + Sync + 'static>, is_wanted: &Arc<AtomicBool>) {
    let thread = GetCurrentThreadId();
    LOOKING.set(Some(Looking { thread, has_taken: false, clicked: None }));
    let Ok(mouse) = SetWindowsHookExW(WH_MOUSE_LL, Some(on_mouse), None, 0) else { return };
    let Ok(keys) = SetWindowsHookExW(WH_KEYBOARD_LL, Some(on_key), None, 0) else {
        let _ = UnhookWindowsHookEx(mouse);
        return;
    };
    let _ = said.send(thread);
    let mut message = MSG::default();
    while GetMessageW(&mut message, None, 0, 0).as_bool() {
        match message.message {
            TAKEN => {
                // Somebody may hold the button for long, but not forever.
                SetTimer(None, 0, 10_000, None);
                match LOOKING.with_borrow(|looking| looking.as_ref().and_then(|looking| looking.clicked)) {
                    None => on_event(CaptureEvent::Cancelled),
                    Some(point) => {
                        on_event(CaptureEvent::Capturing);
                        let (on_event, is_wanted) = (on_event.clone(), is_wanted.clone());
                        std::thread::spawn(move || {
                            let found = capture(point).unwrap_or_else(|reason| CaptureEvent::Refused { reason });
                            if is_wanted.load(SeqCst) {
                                on_event(found);
                            }
                        });
                    }
                }
            }
            LET_GO | WM_TIMER => break,
            _ => {}
        }
    }
    let _ = UnhookWindowsHookEx(keys);
    let _ = UnhookWindowsHookEx(mouse);
}

fn is_down(key: windows::Win32::UI::Input::KeyboardAndMouse::VIRTUAL_KEY) -> bool {
    unsafe { GetAsyncKeyState(i32::from(key.0)) < 0 }
}

/// Whether this one is ours. `change` runs once, for the press that ends the waiting.
fn take(starts: bool, ends: bool, change: impl FnOnce(&mut Looking)) -> bool {
    LOOKING.with_borrow_mut(|looking| {
        let Some(looking) = looking else { return false };
        let tell = |message| unsafe { PostThreadMessageW(looking.thread, message, WPARAM(0), LPARAM(0)) };
        if looking.has_taken {
            if ends {
                let _ = tell(LET_GO);
            }
            return starts || ends;
        }
        if starts {
            let _ = tell(TAKEN);
            looking.has_taken = true;
            change(looking);
        }
        starts
    })
}

unsafe extern "system" fn on_mouse(code: i32, kind: WPARAM, detail: LPARAM) -> LRESULT {
    if code == HC_ACTION as i32 {
        let is_chord = || is_down(VK_CONTROL) && is_down(VK_SHIFT) && !is_down(VK_MENU) && !is_down(VK_LWIN) && !is_down(VK_RWIN);
        let point = (*(detail.0 as *const MSLLHOOKSTRUCT)).pt;
        let is_ours = match kind.0 as u32 {
            WM_LBUTTONDOWN if is_chord() => take(true, false, |looking| looking.clicked = Some(point)),
            WM_LBUTTONUP => take(false, true, |_| {}),
            _ => false,
        };
        if is_ours {
            return LRESULT(1);
        }
    }
    CallNextHookEx(None, code, kind, detail)
}

unsafe extern "system" fn on_key(code: i32, kind: WPARAM, detail: LPARAM) -> LRESULT {
    if code == HC_ACTION as i32 && (*(detail.0 as *const KBDLLHOOKSTRUCT)).vkCode == u32::from(VK_ESCAPE.0) {
        let is_other = || is_down(VK_CONTROL) || is_down(VK_MENU) || is_down(VK_LWIN) || is_down(VK_RWIN);
        let is_ours = match kind.0 as u32 {
            WM_KEYDOWN if !is_other() => take(true, false, |_| {}),
            WM_KEYUP => take(false, true, |_| {}),
            _ => false,
        };
        if is_ours {
            return LRESULT(1);
        }
    }
    CallNextHookEx(None, code, kind, detail)
}

// The window

struct Target {
    window: HWND,
    app: String,
    title: String,
}

struct Com(bool);
impl Drop for Com {
    fn drop(&mut self) {
        if self.0 {
            unsafe { CoUninitialize() };
        }
    }
}

fn capture(point: POINT) -> Result<CaptureEvent, Refusal> {
    let _com = Com(unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) }.is_ok());
    let target = find(point)?;
    take_in(&target)
}

fn take_in(target: &Target) -> Result<CaptureEvent, Refusal> {
    let mut text = cleaned(&read(target.window)?);
    let picture = draw(target.window).ok_or(Refusal::Failed)?;
    if text.is_empty() {
        text = cleaned(&words_in(&picture).unwrap_or_default());
    }
    let png = png(&picture).map_err(|_| Refusal::Failed)?;
    let app = label(&target.app, "Window", 80);
    Ok(CaptureEvent::Captured {
        title: label(&target.title, &app, 160),
        source: format!("window:{app}"),
        text,
        picture: base64::engine::general_purpose::STANDARD.encode(png),
    })
}

fn find(point: POINT) -> Result<Target, Refusal> {
    let window = unsafe { GetAncestor(WindowFromPoint(point), GA_ROOT) };
    if window.is_invalid() {
        return Err(Refusal::Failed);
    }
    look_at(window)
}

fn look_at(window: HWND) -> Result<Target, Refusal> {
    let class = text_of(|room| unsafe { GetClassNameW(window, room) });
    if ["Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"].contains(&class.as_str()) {
        return Err(Refusal::Failed);
    }
    let title = text_of(|room| unsafe { GetWindowTextW(window, room) });
    // Apps from the Store live inside a frame of the system.
    let inner = (class == "ApplicationFrameWindow").then(|| unsafe { FindWindowExW(Some(window), None, windows::core::w!("Windows.UI.Core.CoreWindow"), None) }.ok()).flatten();
    let mut pid = 0;
    unsafe { GetWindowThreadProcessId(inner.unwrap_or(window), Some(&mut pid)) };
    if pid == unsafe { GetCurrentProcessId() } {
        return Err(Refusal::BlockedApp);
    }
    let process = Handle(unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) }.map_err(|_| Refusal::Unverified)?);
    let path = text_of(|room| {
        let mut size = room.len() as u32;
        unsafe { QueryFullProcessImageNameW(process.0, PROCESS_NAME_WIN32, PWSTR(room.as_mut_ptr()), &mut size) }.map_or(0, |()| size as i32)
    });
    let program = std::path::Path::new(&path).file_stem().map(|name| name.to_string_lossy().into_owned()).unwrap_or_default();
    let app = name_of(&path).filter(|name| !name.trim().is_empty()).unwrap_or_else(|| program.clone());
    if program.is_empty() || is_blocked(&program, &app) {
        return Err(Refusal::BlockedApp);
    }
    // Windows keeps what an app with more rights says to itself.
    if level(process.0).zip(level(unsafe { GetCurrentProcess() })).is_none_or(|(theirs, ours)| theirs > ours) {
        return Err(Refusal::Unverified);
    }
    Ok(Target { window, app, title })
}

struct Handle(HANDLE);
impl Drop for Handle {
    fn drop(&mut self) {
        let _ = unsafe { CloseHandle(self.0) };
    }
}

fn text_of(read: impl FnOnce(&mut [u16]) -> i32) -> String {
    let mut room = [0u16; 1024];
    let size = read(&mut room).max(0) as usize;
    String::from_utf16_lossy(&room[..size.min(room.len())])
}

fn level(process: HANDLE) -> Option<u32> {
    unsafe {
        let mut token = HANDLE::default();
        OpenProcessToken(process, TOKEN_QUERY, &mut token).ok()?;
        let token = Handle(token);
        let mut room = [0u64; 16];
        let mut size = 0;
        GetTokenInformation(token.0, TokenIntegrityLevel, Some(room.as_mut_ptr().cast()), size_of_val(&room) as u32, &mut size).ok()?;
        let sid = (*room.as_ptr().cast::<TOKEN_MANDATORY_LABEL>()).Label.Sid;
        Some(*GetSidSubAuthority(sid, u32::from(*GetSidSubAuthorityCount(sid)) - 1))
    }
}

/// The name that a program gives itself, such as “Google Chrome”.
fn name_of(path: &str) -> Option<String> {
    use windows_sys::Win32::Storage::FileSystem::{GetFileVersionInfoSizeW, GetFileVersionInfoW, VerQueryValueW};
    let wide = |text: &str| text.encode_utf16().chain([0]).collect::<Vec<u16>>();
    let file = wide(path);
    unsafe {
        let size = GetFileVersionInfoSizeW(file.as_ptr(), std::ptr::null_mut());
        let mut room = vec![0u8; size as usize];
        if size == 0 || GetFileVersionInfoW(file.as_ptr(), 0, size, room.as_mut_ptr().cast()) == 0 {
            return None;
        }
        let ask = |key: &str| {
            let (mut found, mut length) = (std::ptr::null_mut(), 0u32);
            let is_there = VerQueryValueW(room.as_ptr().cast(), wide(key).as_ptr(), &mut found, &mut length) != 0 && !found.is_null() && length > 0;
            is_there.then_some((found.cast::<u16>(), length as usize))
        };
        let (language, _) = ask("\\VarFileInfo\\Translation")?;
        let (language, codepage) = (*language, *language.add(1));
        let (name, length) = ask(&format!("\\StringFileInfo\\{language:04x}{codepage:04x}\\FileDescription"))?;
        let name = String::from_utf16_lossy(std::slice::from_raw_parts(name, length));
        Some(name.trim_end_matches('\0').to_string())
    }
}

// What it says

const MOST_PARTS: usize = 2000;
/// Windows puts more frames around a page than the Mac, where 24 are enough.
const DEEPEST: usize = 64;
const LONGEST: Duration = Duration::from_secs(2);
/// A browser says what is in a page only once somebody has asked for it.
const PATIENCE: Duration = Duration::from_millis(1500);

fn read(window: HWND) -> Result<String, Refusal> {
    let began = Instant::now();
    let reader = Reader::new().map_err(|_| Refusal::Unverified)?;
    loop {
        let (words, has_empty_page) = reader.read(window)?;
        if !has_empty_page {
            return Ok(words.parts.join("\n"));
        }
        if began.elapsed() > PATIENCE {
            return Err(Refusal::Unverified);
        }
        std::thread::sleep(Duration::from_millis(250));
    }
}

struct Reader {
    automation: IUIAutomation,
    /// Everything that is asked of a part, for all parts at once.
    wanted: IUIAutomationCacheRequest,
    every: IUIAutomationCondition,
}

impl Reader {
    fn new() -> windows::core::Result<Self> {
        unsafe {
            let automation: IUIAutomation = CoCreateInstance(&CUIAutomation8, None, CLSCTX_INPROC_SERVER)?;
            let patient: IUIAutomation2 = automation.cast()?;
            patient.SetAutoSetFocus(false)?;
            patient.SetConnectionTimeout(1000)?;
            patient.SetTransactionTimeout(1000)?;
            let wanted = automation.CreateCacheRequest()?;
            wanted.SetTreeFilter(&automation.RawViewCondition()?)?;
            for property in [UIA_IsPasswordPropertyId, UIA_ControlTypePropertyId, UIA_NamePropertyId, UIA_ValueValuePropertyId, UIA_ClassNamePropertyId, UIA_FrameworkIdPropertyId] {
                wanted.AddProperty(property)?;
            }
            Ok(Reader { every: automation.CreateTrueCondition()?, automation, wanted })
        }
    }

    /// The words, and whether a page in there has not said anything yet. Whatever can't be looked at ends it.
    fn read(&self, window: HWND) -> Result<(Words, bool), Refusal> {
        let until = Instant::now() + LONGEST;
        let unverified = |_| Refusal::Unverified;
        let mut words = Words::default();
        let mut has_empty_page = false;
        let mut seen = 0;
        let mut waiting = vec![(unsafe { self.automation.ElementFromHandleBuildCache(window, &self.wanted) }.map_err(unverified)?, 0, false)];
        while let Some((part, depth, is_frame)) = waiting.pop() {
            seen += 1;
            if seen > MOST_PARTS || Instant::now() >= until {
                return Err(Refusal::Unverified);
            }
            if unsafe { part.CachedIsPassword() }.map_err(unverified)?.as_bool() {
                return Err(Refusal::SecureField);
            }
            let kind = unsafe { part.CachedControlType() }.map_err(unverified)?;
            let inside = unsafe { part.FindAllBuildCache(TreeScope_Children, &self.every, &self.wanted) }.map_err(unverified)?;
            let count = unsafe { inside.Length() }.map_err(unverified)?;
            if depth >= DEEPEST && count > 0 {
                return Err(Refusal::Unverified);
            }
            has_empty_page |= count == 0 && is_page(&part, kind);
            // The buttons and bars around a window are no words of it, but they are checked like the rest.
            let is_frame = is_frame || kind == UIA_TitleBarControlTypeId || kind == UIA_ScrollBarControlTypeId;
            if !is_frame {
                words.add(&said(&part, kind));
            }
            for index in (0..count).rev() {
                waiting.push((unsafe { inside.GetElement(index) }.map_err(unverified)?, depth + 1, is_frame));
            }
        }
        Ok((words, has_empty_page))
    }
}

fn is_page(part: &IUIAutomationElement, kind: UIA_CONTROLTYPE_ID) -> bool {
    let is = |text: windows::core::Result<BSTR>, own: &str| text.is_ok_and(|text| text == own);
    unsafe { is(part.CachedClassName(), "Chrome_RenderWidgetHostHWND") || kind == UIA_DocumentControlTypeId && is(part.CachedFrameworkId(), "Chrome") }
}

#[allow(non_upper_case_globals)]
fn said(part: &IUIAutomationElement, kind: UIA_CONTROLTYPE_ID) -> String {
    let name = || unsafe { part.CachedName() }.unwrap_or_default().to_string();
    let value = || unsafe { part.GetCachedPropertyValue(UIA_ValueValuePropertyId) }.ok().and_then(|value| BSTR::try_from(&value).ok()).unwrap_or_default().to_string();
    match kind {
        UIA_EditControlTypeId => Some(value()).filter(|value| !value.is_empty()).unwrap_or_else(|| written(part)),
        // The value of a page is its address.
        UIA_DocumentControlTypeId if unsafe { part.CachedFrameworkId() }.is_ok_and(|name| name == "Chrome" || name == "Gecko") => name(),
        UIA_DocumentControlTypeId => written(part),
        UIA_TextControlTypeId | UIA_HyperlinkControlTypeId | UIA_ButtonControlTypeId | UIA_SplitButtonControlTypeId | UIA_CheckBoxControlTypeId
        | UIA_RadioButtonControlTypeId | UIA_MenuItemControlTypeId | UIA_TabItemControlTypeId | UIA_ListItemControlTypeId | UIA_TreeItemControlTypeId
        | UIA_DataItemControlTypeId | UIA_HeaderItemControlTypeId => name(),
        _ => String::new(),
    }
}

fn written(part: &IUIAutomationElement) -> String {
    let read = || unsafe { part.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)?.DocumentRange()?.GetText(super::LONGEST_TEXT as i32) };
    read().unwrap_or_default().to_string().replace('\r', "\n")
}

// How it looks

/// Four bytes for each point: blue, green, red and one that means nothing.
struct Picture {
    width: u32,
    height: u32,
    points: Vec<u8>,
}

fn draw(window: HWND) -> Option<Picture> {
    let mut protection = 0;
    let is_kept = unsafe { GetWindowDisplayAffinity(window, &mut protection) }.is_ok() && protection != WDA_NONE.0;
    if is_kept || unsafe { IsIconic(window).as_bool() || IsHungAppWindow(window).as_bool() } {
        return None;
    }
    let (mut outer, mut inner) = (RECT::default(), RECT::default());
    unsafe { GetWindowRect(window, &mut outer) }.ok()?;
    // The shadow belongs to a window, but nobody sees it as a part of it.
    let is_known = unsafe { DwmGetWindowAttribute(window, DWMWA_EXTENDED_FRAME_BOUNDS, (&raw mut inner).cast(), size_of::<RECT>() as u32) }.is_ok();
    if !is_known || inner.left < outer.left || inner.top < outer.top || inner.right > outer.right || inner.bottom > outer.bottom {
        inner = outer;
    }
    let (width, height) = (outer.right - outer.left, outer.bottom - outer.top);
    if width <= 0 || height <= 0 || i64::from(width) * i64::from(height) > 100_000_000 {
        return None;
    }
    let whole = unsafe { print(window, width, height) }?;
    let (left, right) = ((inner.left - outer.left) as usize, (inner.right - outer.left) as usize);
    let (top, bottom) = ((inner.top - outer.top) as usize, (inner.bottom - outer.top) as usize);
    let row = width as usize * 4;
    let points = (top..bottom).flat_map(|line| &whole[line * row + left * 4..line * row + right * 4]).copied().collect();
    Some(Picture { width: (right - left) as u32, height: (bottom - top) as u32, points })
}

/// Asks the window to draw itself, also what the graphics card drew and what others cover.
unsafe fn print(window: HWND, width: i32, height: i32) -> Option<Vec<u8>> {
    const EVERYTHING: PRINT_WINDOW_FLAGS = PRINT_WINDOW_FLAGS(2);
    let canvas = CreateCompatibleDC(None);
    let about = BITMAPINFO {
        bmiHeader: BITMAPINFOHEADER { biSize: size_of::<BITMAPINFOHEADER>() as u32, biWidth: width, biHeight: -height, biPlanes: 1, biBitCount: 32, ..Default::default() },
        ..Default::default()
    };
    let mut points = std::ptr::null_mut();
    let picture = CreateDIBSection(Some(canvas), &about, DIB_RGB_COLORS, &mut points, None, 0).ok().and_then(|bitmap| {
        let before = SelectObject(canvas, bitmap.into());
        let is_drawn = PrintWindow(window, canvas, EVERYTHING).as_bool();
        let _ = GdiFlush();
        let bytes = std::slice::from_raw_parts(points.cast::<u8>(), width as usize * height as usize * 4);
        // Nothing at all means that Windows could not reach what is drawn there.
        let copy = (is_drawn && bytes.iter().any(|byte| *byte != 0)).then(|| bytes.to_vec());
        SelectObject(canvas, before);
        let _ = DeleteObject(bitmap.into());
        copy
    });
    let _ = DeleteDC(canvas);
    picture
}

fn png(picture: &Picture) -> windows::core::Result<Vec<u8>> {
    unsafe {
        let factory: IWICImagingFactory = CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER)?;
        let points = factory.CreateBitmapFromMemory(picture.width, picture.height, &GUID_WICPixelFormat32bppBGR, picture.width * 4, &picture.points)?;
        let (width, height) = fitted(picture.width, picture.height);
        let small = factory.CreateBitmapScaler()?;
        small.Initialize(&points, width, height, WICBitmapInterpolationModeFant)?;
        let stream: IStream = SHCreateMemStream(None).ok_or_else(windows::core::Error::empty)?;
        let encoder = factory.CreateEncoder(&GUID_ContainerFormatPng, std::ptr::null())?;
        encoder.Initialize(&stream, WICBitmapEncoderNoCache)?;
        let mut frame = None;
        encoder.CreateNewFrame(&mut frame, std::ptr::null_mut())?;
        let frame = frame.ok_or_else(windows::core::Error::empty)?;
        frame.Initialize(None)?;
        frame.SetSize(width, height)?;
        let mut format = GUID_WICPixelFormat24bppBGR;
        frame.SetPixelFormat(&mut format)?;
        frame.WriteSource(&WICConvertBitmapSource(&format, &small)?, std::ptr::null())?;
        frame.Commit()?;
        encoder.Commit()?;
        let mut about = STATSTG::default();
        stream.Stat(&mut about, STATFLAG_NONAME)?;
        let mut data = vec![0u8; about.cbSize as usize];
        stream.Seek(0, STREAM_SEEK_SET, None)?;
        stream.Read(data.as_mut_ptr().cast(), data.len() as u32, None).ok()?;
        Ok(data)
    }
}

/// The words that Windows finds in the picture. It has a reader for each language that is set up.
fn words_in(picture: &Picture) -> windows::core::Result<String> {
    if picture.width.max(picture.height) > OcrEngine::MaxImageDimension()? {
        return Ok(String::new());
    }
    let writer = DataWriter::new()?;
    writer.WriteBytes(&picture.points)?;
    let points = writer.DetachBuffer()?;
    let bitmap = SoftwareBitmap::CreateCopyWithAlphaFromBuffer(&points, BitmapPixelFormat::Bgra8, picture.width as i32, picture.height as i32, BitmapAlphaMode::Ignore)?;
    let found = OcrEngine::TryCreateFromUserProfileLanguages()?.RecognizeAsync(&bitmap)?.join()?;
    let lines = found.Lines()?.into_iter().filter_map(|line| line.Text().ok()).map(|line| line.to_string()).collect::<Vec<_>>();
    Ok(lines.join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use windows::core::{w, PCWSTR};
    use windows::Win32::Graphics::Dwm::{DwmFlush, DwmSetWindowAttribute, DWMWA_TRANSITIONS_FORCEDISABLED};
    use windows::Win32::Graphics::Gdi::{
        CreateFontW, RedrawWindow, CLEARTYPE_QUALITY, CLIP_DEFAULT_PRECIS, DEFAULT_CHARSET, HBRUSH, OUT_DEFAULT_PRECIS,
        RDW_ALLCHILDREN, RDW_INVALIDATE, RDW_UPDATENOW,
    };

    /// A window of this test beyond the edge of the screen, with a sentence and a field in it.
    fn with_window<T>(style: WINDOW_STYLE, words: PCWSTR, check: impl FnOnce(HWND) -> T + Send + 'static) -> T
    where
        T: Send + 'static,
    {
        unsafe extern "system" fn on_message(window: HWND, message: u32, one: WPARAM, two: LPARAM) -> LRESULT {
            DefWindowProcW(window, message, one, two)
        }
        unsafe {
            let class = WNDCLASSW { lpfnWndProc: Some(on_message), lpszClassName: w!("HypergravityCaptureTest"), hbrBackground: HBRUSH(6 as _), ..Default::default() };
            RegisterClassW(&class);
            let window = CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, class.lpszClassName, w!("Harbor \u{202e}notes"), WS_OVERLAPPEDWINDOW, -4000, -4000, 420, 240, None, None, None, None).unwrap();
            let font = CreateFontW(-22, 0, 0, 0, 400, 0, 0, 0, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, 0, w!("Segoe UI"));
            for (class, text, style, top) in [(w!("STATIC"), words, WINDOW_STYLE(0), 10), (w!("EDIT"), w!("Friday in Boise"), style, 60)] {
                let part = CreateWindowExW(WINDOW_EX_STYLE(0), class, text, WS_CHILD | WS_VISIBLE | style, 10, top, 380, 40, Some(window), None, None, None).unwrap();
                SendMessageW(part, WM_SETFONT, Some(WPARAM(font.0 as usize)), None);
            }
            // Disable the opening animation for this fixture only. During the transition
            // PrintWindow can return just the title, even after the controls painted.
            let disabled = 1i32;
            let _ = DwmSetWindowAttribute(window, DWMWA_TRANSITIONS_FORCEDISABLED, (&raw const disabled).cast(), size_of::<i32>() as u32);
            let _ = ShowWindow(window, SW_SHOWNOACTIVATE);
            assert!(RedrawWindow(Some(window), None, None, RDW_INVALIDATE | RDW_ALLCHILDREN | RDW_UPDATENOW).as_bool());
            let _ = GdiFlush();
            let _ = DwmFlush();
            let thread = GetCurrentThreadId();
            let place = window.0 as usize;
            let worker = std::thread::spawn(move || {
                let _com = Com(CoInitializeEx(None, COINIT_MULTITHREADED).is_ok());
                let found = check(HWND(place as _));
                let _ = PostThreadMessageW(thread, WM_QUIT, WPARAM(0), LPARAM(0));
                found
            });
            let mut message = MSG::default();
            while GetMessageW(&mut message, None, 0, 0).as_bool() {
                DispatchMessageW(&message);
            }
            let found = worker.join().unwrap();
            let _ = DestroyWindow(window);
            let _ = DeleteObject(font.into());
            found
        }
    }

    fn target(window: HWND) -> Target {
        Target { window, app: "Test".into(), title: "Harbor \u{202e}notes".into() }
    }

    #[test]
    #[ignore = "opens a window of its own"]
    fn a_window_is_read_and_drawn() {
        let found = with_window(WINDOW_STYLE(0), w!("The cutoff is at five."), |window| {
            let picture = draw(window).unwrap();
            assert!(picture.width > 380 && picture.height > 200, "{} {}", picture.width, picture.height);
            (take_in(&target(window)), words_in(&picture).unwrap())
        });
        let (Ok(CaptureEvent::Captured { title, source, text, picture }), drawn) = found else { panic!("{:?}", found.0) };
        assert_eq!((title.as_str(), source.as_str()), ("Harbor notes", "window:Test"));
        assert_eq!(text, "The cutoff is at five.\nFriday in Boise");
        let picture = base64::engine::general_purpose::STANDARD.decode(picture).unwrap();
        assert!(picture.starts_with(b"\x89PNG") && picture.len() > 500);
        assert!(drawn.contains("cutoff") && drawn.contains("Boise"), "{drawn}");
    }

    #[test]
    #[ignore = "opens a window of its own"]
    fn a_window_with_a_password_field_is_left_alone() {
        assert_eq!(with_window(WINDOW_STYLE(ES_PASSWORD as u32), w!("Sign in"), |window| take_in(&target(window))), Err(Refusal::SecureField));
    }

    #[test]
    #[ignore = "opens a window of its own"]
    fn our_own_windows_are_blocked() {
        assert_eq!(with_window(WINDOW_STYLE(0), w!("Hello"), |window| look_at(window).err()), Some(Refusal::BlockedApp));
    }
}
