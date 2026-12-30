//! The desktop on Windows.

use super::{Escapes, IdleState, LoginState, Notice, NoticeAnswer, SettingsPage, app_id, APP_NAME, LOGIN_FLAG};
use crate::desk::show_main;
use std::ffi::{c_void, OsStr};
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::ptr::{null, null_mut};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::mpsc;
use std::sync::Mutex;
use tauri::{AppHandle, Emitter, Manager, WebviewWindow};
use windows_sys::core::w;
use windows_sys::Win32::Foundation::{CloseHandle, ERROR_FILE_NOT_FOUND, HANDLE, LPARAM, LRESULT, WPARAM};
use windows_sys::Win32::System::Registry::{
    RegCloseKey, RegCreateKeyExW, RegDeleteKeyValueW, RegGetValueW, RegSetValueExW, HKEY, HKEY_CURRENT_USER,
    KEY_SET_VALUE, REG_SZ, RRF_RT_REG_BINARY, RRF_RT_REG_DWORD, RRF_RT_REG_SZ,
};
use windows_sys::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, GetMessageW, GetSystemMetrics, PostThreadMessageW, SetWindowsHookExW, UnhookWindowsHookEx,
    HC_ACTION, KBDLLHOOKSTRUCT, MSG, SM_CXSMICON, WH_KEYBOARD_LL, WM_KEYDOWN, WM_KEYUP, WM_QUIT, WM_SYSKEYDOWN,
    WM_SYSKEYUP,
};

const RUN_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
/// Task Manager keeps here what the person turned off. An odd first byte means off.
const APPROVED_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run";
const NOTICE_GROUP: &str = "hypergravity";

fn wide(text: impl AsRef<OsStr>) -> Vec<u16> {
    text.as_ref().encode_wide().chain(std::iter::once(0)).collect()
}

fn failed(what: &str) -> String {
    format!("{what} {}", std::io::Error::last_os_error())
}

// Registry

fn read_text(key: &str, name: &str) -> Option<String> {
    let (key, name) = (wide(key), wide(name));
    let mut bytes = 0u32;
    unsafe {
        let found = RegGetValueW(HKEY_CURRENT_USER, key.as_ptr(), name.as_ptr(), RRF_RT_REG_SZ, null_mut(), null_mut(), &mut bytes);
        if found != 0 {
            return None;
        }
        let mut text = vec![0u16; bytes as usize / 2 + 1];
        bytes = (text.len() * 2) as u32;
        let read = RegGetValueW(
            HKEY_CURRENT_USER, key.as_ptr(), name.as_ptr(), RRF_RT_REG_SZ, null_mut(), text.as_mut_ptr().cast(), &mut bytes,
        );
        if read != 0 {
            return None;
        }
        let end = text.iter().position(|&unit| unit == 0).unwrap_or(text.len());
        Some(String::from_utf16_lossy(&text[..end]))
    }
}

fn read_bytes<const N: usize>(key: &str, name: &str, kind: u32) -> Option<[u8; N]> {
    let (key, name) = (wide(key), wide(name));
    let mut value = [0u8; N];
    let mut bytes = N as u32;
    let read = unsafe {
        RegGetValueW(HKEY_CURRENT_USER, key.as_ptr(), name.as_ptr(), kind, null_mut(), value.as_mut_ptr().cast(), &mut bytes)
    };
    (read == 0).then_some(value)
}

fn write_text(key: &str, name: &str, text: &str) -> Result<(), String> {
    let (key, name, text) = (wide(key), wide(name), wide(text));
    unsafe {
        let mut open: HKEY = null_mut();
        let made = RegCreateKeyExW(HKEY_CURRENT_USER, key.as_ptr(), 0, null(), 0, KEY_SET_VALUE, null(), &mut open, null_mut());
        if made != 0 {
            return Err("Windows didn’t save this setting.".to_string());
        }
        let wrote = RegSetValueExW(open, name.as_ptr(), 0, REG_SZ, text.as_ptr().cast(), (text.len() * 2) as u32);
        RegCloseKey(open);
        if wrote != 0 {
            return Err("Windows didn’t save this setting.".to_string());
        }
    }
    Ok(())
}

// The app and the taskbar

pub fn prepare(app: &AppHandle) {
    super::set_app_id(&app.config().identifier);
    // Notifications and the taskbar button belong together under this name.
    unsafe { windows_sys::Win32::UI::Shell::SetCurrentProcessExplicitAppUserModelID(wide(app_id()).as_ptr()) };
    let key = format!(r"Software\Classes\AppUserModelId\{}", app_id());
    let _ = write_text(&key, "DisplayName", APP_NAME);
    if let Ok(folder) = app.path().app_local_data_dir() {
        let icon = folder.join("notice.png");
        if std::fs::create_dir_all(&folder).is_ok() && std::fs::write(&icon, include_bytes!("../../icons/icon.png")).is_ok() {
            let _ = write_text(&key, "IconUri", &icon.to_string_lossy());
        }
    }
}

pub fn tray_look() -> (bool, u32) {
    let light = read_bytes::<4>(
        r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        "SystemUsesLightTheme",
        RRF_RT_REG_DWORD,
    );
    let side = unsafe { GetSystemMetrics(SM_CXSMICON) };
    (light.map(u32::from_le_bytes) != Some(1), side.clamp(16, 64) as u32)
}

// Login

fn login_command() -> Result<String, String> {
    let program = std::env::current_exe().map_err(|_| "This setting wasn’t saved.".to_string())?;
    Ok(format!("\"{}\" {LOGIN_FLAG}", program.display()))
}

pub fn login_state() -> Result<LoginState, String> {
    let is_on = read_text(RUN_KEY, APP_NAME).is_some();
    let approved = read_bytes::<12>(APPROVED_KEY, APP_NAME, RRF_RT_REG_BINARY);
    Ok(LoginState { is_on, is_blocked: is_on && approved.is_some_and(|value| value[0] % 2 == 1) })
}

pub fn set_login(enabled: bool) -> Result<(), String> {
    if enabled {
        return write_text(RUN_KEY, APP_NAME, &login_command()?);
    }
    let removed = unsafe { RegDeleteKeyValueW(HKEY_CURRENT_USER, wide(RUN_KEY).as_ptr(), wide(APP_NAME).as_ptr()) };
    if removed != 0 && removed != ERROR_FILE_NOT_FOUND {
        return Err("Windows didn’t save this setting.".to_string());
    }
    Ok(())
}

// Sleep

/// While this lives, the PC does not go to sleep on its own. The display still turns off.
pub struct Awake(isize);

impl Awake {
    pub fn start() -> Result<Self, String> {
        use windows_sys::Win32::System::Power::{PowerCreateRequest, PowerRequestSystemRequired, PowerSetRequest};
        use windows_sys::Win32::System::SystemServices::POWER_REQUEST_CONTEXT_VERSION;
        use windows_sys::Win32::System::Threading::{POWER_REQUEST_CONTEXT_SIMPLE_STRING, REASON_CONTEXT, REASON_CONTEXT_0};
        let mut why = wide("An agent is working in Hypergravity.");
        let context = REASON_CONTEXT {
            Version: POWER_REQUEST_CONTEXT_VERSION,
            Flags: POWER_REQUEST_CONTEXT_SIMPLE_STRING,
            Reason: REASON_CONTEXT_0 { SimpleReasonString: why.as_mut_ptr() },
        };
        unsafe {
            let request = PowerCreateRequest(&context);
            if request.is_null() || request as isize == -1 {
                return Err(failed("This computer may go to sleep."));
            }
            let request = Awake(request as isize);
            if PowerSetRequest(request.0 as HANDLE, PowerRequestSystemRequired) == 0 {
                return Err(failed("This computer may go to sleep."));
            }
            Ok(request)
        }
    }
}

impl Drop for Awake {
    fn drop(&mut self) {
        // Closing the request clears it.
        unsafe { CloseHandle(self.0 as HANDLE) };
    }
}

pub fn idle_state() -> Result<IdleState, String> {
    use windows_sys::Win32::System::SystemInformation::GetTickCount;
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{GetLastInputInfo, LASTINPUTINFO};
    let mut last = LASTINPUTINFO { cbSize: std::mem::size_of::<LASTINPUTINFO>() as u32, dwTime: 0 };
    let idle = unsafe {
        if GetLastInputInfo(&mut last) == 0 {
            return Err(failed("Windows didn’t say when this computer was last used."));
        }
        GetTickCount().wrapping_sub(last.dwTime)
    };
    Ok(IdleState { idle_seconds: u64::from(idle / 1000), is_locked: is_locked(), on_power: is_on_power() })
}

fn is_on_power() -> bool {
    use windows_sys::Win32::System::Power::{GetSystemPowerStatus, SYSTEM_POWER_STATUS};
    let mut status: SYSTEM_POWER_STATUS = unsafe { std::mem::zeroed() };
    // 1 is on power, 0 on a battery. A PC without a battery says 1.
    unsafe { GetSystemPowerStatus(&mut status) != 0 && status.ACLineStatus == 1 }
}

fn is_locked() -> bool {
    use windows_sys::Win32::System::RemoteDesktop::{
        WTSFreeMemory, WTSQuerySessionInformationW, WTSSessionInfoEx, WTSINFOEXW, WTS_CURRENT_SESSION,
    };
    const LOCKED: i32 = 0;
    unsafe {
        let mut raw: *mut u16 = null_mut();
        let mut bytes = 0u32;
        if WTSQuerySessionInformationW(null_mut(), WTS_CURRENT_SESSION, WTSSessionInfoEx, &mut raw, &mut bytes) == 0 || raw.is_null() {
            return false;
        }
        let is_whole = bytes as usize >= std::mem::size_of::<WTSINFOEXW>();
        let info = std::ptr::read_unaligned(raw.cast::<WTSINFOEXW>());
        let locked = is_whole && info.Level == 1 && info.Data.WTSInfoExLevel1.SessionFlags == LOCKED;
        WTSFreeMemory(raw.cast());
        locked
    }
}

// Files, links and other programs

fn shell_open(target: impl AsRef<OsStr>) -> Result<(), String> {
    use windows_sys::Win32::UI::Shell::ShellExecuteW;
    use windows_sys::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
    let target = wide(target);
    let result = unsafe { ShellExecuteW(null_mut(), w!("open"), target.as_ptr(), null(), null(), SW_SHOWNORMAL) };
    // Everything up to 32 is an error.
    if result as isize <= 32 {
        return Err("Windows didn’t open it.".to_string());
    }
    Ok(())
}

pub fn open(path: &Path) -> Result<(), String> {
    shell_open(path)
}

pub fn open_url(url: &str) -> Result<(), String> {
    shell_open(url)
}

pub fn would_run(path: &Path) -> bool {
    use windows_sys::Win32::UI::Shell::AssocIsDangerous;
    const SCRIPTS: [&str; 14] =
        ["py", "pyw", "rb", "pl", "php", "sh", "lua", "tcl", "ahk", "au3", "jar", "url", "appref-ms", "library-ms"];
    let Some(ending) = path.extension() else { return false };
    let is_script = SCRIPTS.iter().any(|one| ending.eq_ignore_ascii_case(one));
    is_script || unsafe { AssocIsDangerous(wide(format!(".{}", ending.to_string_lossy())).as_ptr()) } != 0
}

pub fn reveal(path: &Path) -> Result<(), String> {
    use windows_sys::Win32::System::Com::{CoInitializeEx, CoUninitialize, COINIT_APARTMENTTHREADED};
    use windows_sys::Win32::UI::Shell::{ILCreateFromPathW, ILFree, SHOpenFolderAndSelectItems};
    let path = wide(path);
    let shown = unsafe {
        let started = CoInitializeEx(null(), COINIT_APARTMENTTHREADED as u32) >= 0;
        let item = ILCreateFromPathW(path.as_ptr());
        let shown = !item.is_null() && SHOpenFolderAndSelectItems(item, 0, null(), 0) >= 0;
        if !item.is_null() {
            ILFree(item);
        }
        if started {
            CoUninitialize();
        }
        shown
    };
    if shown { Ok(()) } else { Err("File Explorer didn’t open.".to_string()) }
}

/// Windows Terminal where it is installed, otherwise PowerShell in its own window.
pub fn open_terminal(folder: &Path) -> Result<(), String> {
    const CREATE_NEW_CONSOLE: u32 = 0x10;
    // `wt` splits its arguments at a semicolon, so the folder goes in as the current one.
    if Command::new("wt.exe").args(["-d", "."]).current_dir(folder).spawn().is_ok() {
        return Ok(());
    }
    Command::new("powershell.exe")
        .arg("-NoLogo")
        .current_dir(folder)
        .creation_flags(CREATE_NEW_CONSOLE)
        .spawn()
        .map(|_| ())
        .map_err(|_| "No terminal opened.".to_string())
}

pub fn open_settings(page: SettingsPage) -> Result<(), String> {
    shell_open(match page {
        SettingsPage::Microphone => "ms-settings:privacy-microphone",
        SettingsPage::Notifications => "ms-settings:notifications",
        SettingsPage::Startup => "ms-settings:startupapps",
        SettingsPage::Network => "ms-settings:network-status",
        SettingsPage::Power => "ms-settings:powersleep",
    })
}

// The clipboard

pub fn copy_secret(text: &str) -> Result<(), String> {
    use windows_sys::Win32::Foundation::GlobalFree;
    use windows_sys::Win32::System::DataExchange::{
        CloseClipboard, EmptyClipboard, OpenClipboard, RegisterClipboardFormatW, SetClipboardData,
    };
    use windows_sys::Win32::System::Memory::{GlobalAlloc, GlobalLock, GlobalUnlock, GMEM_MOVEABLE};
    use windows_sys::Win32::System::Ole::CF_UNICODETEXT;

    unsafe fn put(format: u32, bytes: &[u8]) -> bool {
        let memory = GlobalAlloc(GMEM_MOVEABLE, bytes.len());
        if memory.is_null() {
            return false;
        }
        let place = GlobalLock(memory);
        if !place.is_null() {
            std::ptr::copy_nonoverlapping(bytes.as_ptr(), place.cast(), bytes.len());
            GlobalUnlock(memory);
            // From here on it belongs to the clipboard.
            if !SetClipboardData(format, memory).is_null() {
                return true;
            }
        }
        GlobalFree(memory);
        false
    }

    let units = zeroize::Zeroizing::new(wide(text));
    let bytes = zeroize::Zeroizing::new(units.iter().flat_map(|unit| unit.to_le_bytes()).collect::<Vec<u8>>());
    let copied = unsafe {
        // Another program may hold the clipboard for a moment.
        let is_open = (0..10).any(|_| {
            OpenClipboard(null_mut()) != 0 || {
                std::thread::sleep(std::time::Duration::from_millis(20));
                false
            }
        });
        if !is_open {
            return Err("Another program is using the clipboard.".to_string());
        }
        // First what keeps it out of the history, so that nobody sees the text without it.
        let copied = EmptyClipboard() != 0
            && put(RegisterClipboardFormatW(w!("ExcludeClipboardContentFromMonitorProcessing")), &[0; 4])
            && put(RegisterClipboardFormatW(w!("CanIncludeInClipboardHistory")), &[0; 4])
            && put(RegisterClipboardFormatW(w!("CanUploadToCloudClipboard")), &[0; 4])
            && put(CF_UNICODETEXT as u32, &bytes);
        CloseClipboard();
        copied
    };
    if copied { Ok(()) } else { Err(failed("It wasn’t copied.")) }
}

// The emergency stop

struct Watched {
    app: AppHandle,
    escapes: Escapes,
    is_held: bool,
}

static WATCHED: Mutex<Option<Watched>> = Mutex::new(None);

/// Listens for Esc below all windows. A low-level hook needs a thread that waits for messages.
pub struct StopWatch {
    thread: u32,
    worker: Option<std::thread::JoinHandle<()>>,
}

impl StopWatch {
    pub fn start(app: AppHandle) -> Result<Self, String> {
        *WATCHED.lock().unwrap() = Some(Watched { app, escapes: Escapes::default(), is_held: false });
        let (said, heard) = mpsc::channel();
        let worker = std::thread::spawn(move || unsafe {
            use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
            use windows_sys::Win32::System::Threading::GetCurrentThreadId;
            let hook = SetWindowsHookExW(WH_KEYBOARD_LL, Some(on_key), GetModuleHandleW(null()), 0);
            let _ = said.send((!hook.is_null()).then(|| GetCurrentThreadId()));
            if hook.is_null() {
                return;
            }
            let mut message: MSG = std::mem::zeroed();
            while GetMessageW(&mut message, null_mut(), 0, 0) > 0 {}
            UnhookWindowsHookEx(hook);
        });
        match heard.recv() {
            Ok(Some(thread)) => Ok(StopWatch { thread, worker: Some(worker) }),
            _ => Err("Esc doesn’t stop Slingshot in other apps right now.".to_string()),
        }
    }
}

impl Drop for StopWatch {
    fn drop(&mut self) {
        unsafe { PostThreadMessageW(self.thread, WM_QUIT, 0, 0) };
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
        WATCHED.lock().unwrap().take();
    }
}

/// Only looks. Every key still goes to the app that has them.
unsafe extern "system" fn on_key(code: i32, kind: WPARAM, detail: LPARAM) -> LRESULT {
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, VK_CONTROL, VK_ESCAPE, VK_MENU};
    const INJECTED: u32 = 0x10;
    if code == HC_ACTION as i32 {
        let key = &*(detail as *const KBDLLHOOKSTRUCT);
        // What an agent types does not count.
        if key.vkCode == u32::from(VK_ESCAPE) && key.flags & INJECTED == 0 {
            if let Ok(mut watched) = WATCHED.try_lock() {
                if let Some(watched) = watched.as_mut() {
                    match kind as u32 {
                        WM_KEYDOWN | WM_SYSKEYDOWN if !watched.is_held => {
                            watched.is_held = true;
                            let is_down = |key: u16| GetAsyncKeyState(i32::from(key)) < 0;
                            let is_chord = is_down(VK_CONTROL) && is_down(VK_MENU);
                            if is_chord || watched.escapes.press(std::time::Instant::now()) {
                                let app = watched.app.clone();
                                tauri::async_runtime::spawn(async move {
                                    let _ = app.emit("hg-emergency-stop", ());
                                });
                            }
                        }
                        WM_KEYUP | WM_SYSKEYUP => watched.is_held = false,
                        _ => {}
                    }
                }
            }
        }
    }
    CallNextHookEx(null_mut(), code, kind, detail)
}

// Notifications

fn in_xml(text: &str) -> String {
    let mut safe = String::with_capacity(text.len());
    for one in text.chars() {
        match one {
            '&' => safe.push_str("&amp;"),
            '<' => safe.push_str("&lt;"),
            '>' => safe.push_str("&gt;"),
            '"' => safe.push_str("&quot;"),
            '\n' => safe.push('\n'),
            one if one.is_control() => {}
            one => safe.push(one),
        }
    }
    safe
}

fn notice_xml(notice: &Notice) -> String {
    let actions: String = notice
        .actions
        .iter()
        .map(|action| {
            format!(r#"<action content="{}" arguments="{}" activationType="foreground"/>"#, in_xml(&action.title), in_xml(&action.id))
        })
        .collect();
    let actions = if actions.is_empty() { actions } else { format!("<actions>{actions}</actions>") };
    let audio = if notice.sound { "" } else { r#"<audio silent="true"/>"# };
    format!(
        r#"<toast><visual><binding template="ToastGeneric"><text>{}</text><text>{}</text></binding></visual>{actions}{audio}</toast>"#,
        in_xml(&notice.title),
        in_xml(&notice.body),
    )
}

/// Windows allows 64 characters for the name of a notification.
fn tag(id: &str) -> windows::core::HSTRING {
    windows::core::HSTRING::from(id)
}

/// Those on screen. A notification that is let go of no longer says when it is clicked.
static SHOWN: Mutex<Vec<(String, windows::UI::Notifications::ToastNotification)>> = Mutex::new(Vec::new());
static NOTICES: AtomicU32 = AtomicU32::new(0);

pub fn show_notice(app: AppHandle, notice: Notice) -> Result<(), String> {
    use windows::core::{IInspectable, Interface, HSTRING};
    use windows::Data::Xml::Dom::XmlDocument;
    use windows::Foundation::TypedEventHandler;
    use windows::UI::Notifications::{
        ToastActivatedEventArgs, ToastNotification, ToastNotificationManager,
    };
    let show = || -> windows::core::Result<bool> {
        let document = XmlDocument::new()?;
        document.LoadXml(&HSTRING::from(notice_xml(&notice)))?;
        let toast = ToastNotification::CreateToastNotification(&document)?;
        toast.SetTag(&tag(&notice.id))?;
        toast.SetGroup(&HSTRING::from(NOTICE_GROUP))?;
        let id = notice.id.clone();
        toast.Activated(&TypedEventHandler::new(move |_, arguments: windows::core::Ref<'_, IInspectable>| {
            let action = arguments
                .as_ref()
                .and_then(|one| one.cast::<ToastActivatedEventArgs>().ok())
                .and_then(|one| one.Arguments().ok())
                .map(|one| one.to_string())
                .filter(|one| !one.is_empty());
            // Without an action the notification itself was clicked, which leads into the app.
            if action.is_none() {
                show_main(&app);
            }
            let _ = app.emit_to("main", "hg-notice", NoticeAnswer { id: id.clone(), action });
            Ok(())
        }))?;
        let notifier = ToastNotificationManager::CreateToastNotifierWithId(&HSTRING::from(app_id()))?;
        if !notices_allowed() {
            return Ok(false);
        }
        notifier.Show(&toast)?;
        let mut shown = SHOWN.lock().unwrap();
        shown.retain(|(id, _)| *id != notice.id);
        shown.push((notice.id.clone(), toast));
        if shown.len() > 40 {
            shown.remove(0);
        }
        NOTICES.fetch_add(1, Ordering::Relaxed);
        Ok(true)
    };
    match show() {
        Ok(true) => Ok(()),
        Ok(false) => Err("Windows doesn’t allow notifications from Hypergravity.".to_string()),
        Err(problem) => Err(format!("The notification wasn’t shown. {}", problem.message())),
    }
}

pub fn remove_notice(id: &str) -> Result<(), String> {
    use windows::core::HSTRING;
    use windows::UI::Notifications::ToastNotificationManager;
    SHOWN.lock().unwrap().retain(|(shown, _)| shown != id);
    if NOTICES.load(Ordering::Relaxed) > 0 {
        // It may be gone already.
        let _ = ToastNotificationManager::History().and_then(|history| {
            history.RemoveGroupedTagWithId(&tag(id), &HSTRING::from(NOTICE_GROUP), &HSTRING::from(app_id()))
        });
    }
    Ok(())
}

pub fn notices_allowed() -> bool {
    use windows::UI::Notifications::{NotificationSetting, ToastNotificationManager};
    let setting = ToastNotificationManager::CreateToastNotifierWithId(&windows::core::HSTRING::from(app_id())).and_then(|notifier| notifier.Setting());
    // An error here only means that this app has not shown one yet.
    setting.map_or(true, |setting| setting == NotificationSetting::Enabled)
}

// The dialogs for a folder and for files

pub async fn pick_folder(window: &WebviewWindow) -> Result<Option<String>, String> {
    let owner = owner_of(window);
    super::away(move || choose(owner, true, None)).await.map(|all| all.into_iter().next().map(|path| path.to_string_lossy().into_owned()))
}

pub async fn pick_files(window: &WebviewWindow, folder: Option<PathBuf>) -> Result<Vec<PathBuf>, String> {
    let owner = owner_of(window);
    super::away(move || choose(owner, false, folder)).await
}

fn owner_of(window: &WebviewWindow) -> isize {
    window.hwnd().map(|handle| handle.0 as isize).unwrap_or(0)
}

/// Runs on a thread of its own, as each of these dialogs needs one.
fn choose(owner: isize, folders: bool, start: Option<PathBuf>) -> Result<Vec<PathBuf>, String> {
    use windows::core::HSTRING;
    use windows::Win32::Foundation::{ERROR_CANCELLED, HWND};
    use windows::Win32::System::Com::{
        CoCreateInstance, CoInitializeEx, CoTaskMemFree, CoUninitialize, CLSCTX_INPROC_SERVER, COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE,
    };
    use windows::Win32::UI::Shell::{
        FileOpenDialog, IFileOpenDialog, IShellItem, SHCreateItemFromParsingName, FOS_ALLOWMULTISELECT, FOS_FILEMUSTEXIST, FOS_FORCEFILESYSTEM,
        FOS_NOCHANGEDIR, FOS_PICKFOLDERS, SIGDN_FILESYSPATH,
    };

    struct Com(bool);
    impl Drop for Com {
        fn drop(&mut self) {
            if self.0 {
                unsafe { CoUninitialize() };
            }
        }
    }
    let show = || -> windows::core::Result<Vec<PathBuf>> {
        unsafe {
            let _com = Com(CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE).is_ok());
            let dialog: IFileOpenDialog = CoCreateInstance(&FileOpenDialog, None, CLSCTX_INPROC_SERVER)?;
            let kind = if folders { FOS_PICKFOLDERS } else { FOS_ALLOWMULTISELECT | FOS_FILEMUSTEXIST };
            dialog.SetOptions(dialog.GetOptions()? | kind | FOS_FORCEFILESYSTEM | FOS_NOCHANGEDIR)?;
            dialog.SetTitle(&HSTRING::from(if folders { "Choose a folder" } else { "Choose files" }))?;
            if let Some(start) = start {
                if let Ok(item) = SHCreateItemFromParsingName::<_, _, IShellItem>(&HSTRING::from(start.as_path()), None) {
                    let _ = dialog.SetFolder(&item);
                }
            }
            match dialog.Show(Some(HWND(owner as *mut c_void))) {
                Err(error) if error.code() == ERROR_CANCELLED.to_hresult() => return Ok(Vec::new()),
                shown => shown?,
            }
            let chosen = dialog.GetResults()?;
            (0..chosen.GetCount()?)
                .map(|index| {
                    let name = chosen.GetItemAt(index)?.GetDisplayName(SIGDN_FILESYSPATH)?;
                    let path = std::ffi::OsString::from_wide(name.as_wide());
                    CoTaskMemFree(Some(name.0.cast()));
                    Ok(PathBuf::from(path))
                })
                .collect()
        }
    };
    show().map_err(|error| format!("Couldn’t open the dialog ({:#x}).", error.code().0))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::desktop::NoticeAction;

    #[test]
    fn notices_hold_any_text() {
        let xml = notice_xml(&Notice {
            id: "1".into(),
            title: "<b>\"A\" & B\u{7}".into(),
            body: "one\ntwo".into(),
            actions: vec![NoticeAction { id: "allow".into(), title: "Allow".into() }],
            sound: false,
        });
        assert!(xml.contains("<text>&lt;b&gt;&quot;A&quot; &amp; B</text><text>one\ntwo</text>"));
        assert!(xml.contains(r#"arguments="allow""#));
        let document = windows::Data::Xml::Dom::XmlDocument::new().unwrap();
        document.LoadXml(&windows::core::HSTRING::from(xml)).unwrap();
    }

    #[test]
    fn programs_are_shown_and_not_run() {
        for name in ["a.exe", "a.bat", "a.ps1", "a.js", "a.py", "a.lnk", "a.VBS", "a.msi"] {
            assert!(would_run(Path::new(name)), "{name}");
        }
        for name in ["a.txt", "a.png", "a.md", "a.pdf", "Makefile"] {
            assert!(!would_run(Path::new(name)), "{name}");
        }
    }

    #[test]
    fn the_pc_can_stay_awake() {
        let awake = Awake::start().unwrap();
        drop(awake);
        assert!(!idle_state().unwrap().is_locked || std::env::var_os("CI").is_some());
    }
}
