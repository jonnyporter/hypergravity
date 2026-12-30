//! Which apps there are, what they are called, and how they are started.

use super::input::nudge;
use super::uia::share_apartment;
use super::window::{self, Sight};
use crate::answer::AppInfo;
use crate::apps::{fits, Offer};
use crate::machine::{Opening, Running};
use crate::rules::Known;
use crate::senses::Pid;
use crate::trouble::{Outcome, Trouble, Why};
use std::collections::{HashMap, HashSet};
use std::ffi::c_void;
use std::path::Path;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};
use windows::core::{Interface, BSTR, HSTRING, PCWSTR, PWSTR};
use windows::Win32::Foundation::{CloseHandle, ERROR_ELEVATION_REQUIRED, HANDLE, HWND};
use windows::Win32::Security::{GetSidSubAuthority, GetSidSubAuthorityCount, GetTokenInformation, TokenIntegrityLevel, TOKEN_MANDATORY_LABEL, TOKEN_QUERY};
use windows::Win32::Storage::EnhancedStorage::{PKEY_AppUserModel_ID, PKEY_Link_Arguments, PKEY_Link_TargetParsingPath};
use windows::Win32::Storage::FileSystem::{GetFileVersionInfoSizeW, GetFileVersionInfoW, VerQueryValueW};
use windows::Win32::Storage::Packaging::Appx::GetApplicationUserModelId;
use windows::Win32::System::Com::{CoCreateInstance, CoTaskMemFree, CLSCTX_ALL};
use windows::Win32::System::Environment::{CreateEnvironmentBlock, DestroyEnvironmentBlock};
use windows::Win32::System::Threading::*;
use windows::Win32::UI::Shell::PropertiesSystem::{IPropertyStore, SHGetPropertyStoreForWindow};
use windows::Win32::UI::Shell::{
    ApplicationActivationManager, BHID_EnumItems, IApplicationActivationManager, IEnumShellItems, IShellItem, IShellItem2, IShellItemArray,
    SHCreateItemFromParsingName, SHCreateShellItemArrayFromShellItem, ACTIVATEOPTIONS, AO_NOERRORUI, SIGDN_NORMALDISPLAY, SIGDN_PARENTRELATIVEPARSING,
};
use windows::Win32::UI::WindowsAndMessaging::{GetShellWindow, SetForegroundWindow, ShowWindow, SW_RESTORE, SW_SHOWNOACTIVATE, SW_SHOWNORMAL};

/// Closes what Windows opened for us.
struct Open(HANDLE);

impl Drop for Open {
    fn drop(&mut self) {
        let _ = unsafe { CloseHandle(self.0) };
    }
}

fn process(pid: Pid) -> Option<Open> {
    unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) }.ok().map(Open)
}

fn path_of(process: &Open) -> Option<String> {
    let mut path = [0u16; 1_024];
    let mut length = path.len() as u32;
    unsafe { QueryFullProcessImageNameW(process.0, PROCESS_NAME_WIN32, PWSTR(path.as_mut_ptr()), &mut length) }.ok()?;
    Some(String::from_utf16_lossy(&path[..length as usize]))
}

/// The program of a process, with its whole path.
pub fn program_of(pid: Pid) -> Option<String> {
    path_of(&process(pid)?)
}

/// The name that a store app has in Windows.
fn package_of(process: &Open) -> Option<String> {
    let mut name = [0u16; 512];
    let mut length = name.len() as u32;
    let error = unsafe { GetApplicationUserModelId(process.0, &mut length, Some(PWSTR(name.as_mut_ptr()))) };
    (error.is_ok() && length > 1).then(|| String::from_utf16_lossy(&name[..length as usize - 1]))
}

fn name_of_window(window: HWND) -> Option<String> {
    unsafe {
        let store: IPropertyStore = SHGetPropertyStoreForWindow(window).ok()?;
        BSTR::try_from(&store.GetValue(&PKEY_AppUserModel_ID).ok()?).ok().map(|name| name.to_string()).filter(|name| !name.is_empty())
    }
}

pub fn is_running(pid: Pid) -> bool {
    let Ok(process) = (unsafe { OpenProcess(PROCESS_SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, false, pid) }).map(Open) else { return false };
    unsafe { WaitForSingleObject(process.0, 0) }.0 == 258
}

/// How much a program may do. Windows lets nobody use the windows of one that may do more.
fn rights(process: HANDLE) -> Option<u32> {
    unsafe {
        let mut token = HANDLE::default();
        OpenProcessToken(process, TOKEN_QUERY, &mut token).ok()?;
        let token = Open(token);
        let mut data = [0u64; 16];
        let mut length = 0;
        GetTokenInformation(token.0, TokenIntegrityLevel, Some(data.as_mut_ptr().cast()), size_of_val(&data) as u32, &mut length).ok()?;
        let sid = (*data.as_ptr().cast::<TOKEN_MANDATORY_LABEL>()).Label.Sid;
        Some(*GetSidSubAuthority(sid, u32::from(*GetSidSubAuthorityCount(sid)).checked_sub(1)?))
    }
}

pub fn own_rights() -> u32 {
    rights(unsafe { GetCurrentProcess() }).unwrap_or(0)
}

/// Whether an app runs as administrator while the hands do not.
pub fn is_out_of_reach(pid: Pid) -> bool {
    process(pid).and_then(|process| rights(process.0)).is_none_or(|theirs| theirs > own_rights())
}

pub fn file_name(path: &str) -> String {
    Path::new(path).file_name().map(|name| name.to_string_lossy().to_lowercase()).unwrap_or_default()
}

/// What the maker calls the program.
fn description(path: &str) -> Option<String> {
    unsafe {
        let wide = HSTRING::from(path);
        let size = GetFileVersionInfoSizeW(&wide, None);
        let mut data = vec![0u8; size as usize];
        GetFileVersionInfoW(&wide, None, size, data.as_mut_ptr().cast()).ok()?;
        let ask = |what: &str| {
            let (mut found, mut length) = (std::ptr::null_mut::<c_void>(), 0);
            let is_there = VerQueryValueW(data.as_ptr().cast(), &HSTRING::from(what), &mut found, &mut length).as_bool();
            (is_there && length > 0).then_some((found, length))
        };
        let (codes, _) = ask(r"\VarFileInfo\Translation")?;
        let [language, page] = *codes.cast::<[u16; 2]>();
        let (text, length) = ask(&format!(r"\StringFileInfo\{language:04x}{page:04x}\FileDescription"))?;
        let text = String::from_utf16_lossy(std::slice::from_raw_parts(text.cast::<u16>(), length as usize));
        Some(text.trim_end_matches('\0').trim().to_owned()).filter(|text| !text.is_empty())
    }
}

/// An app that somebody can start.
#[derive(Clone, Debug, Default)]
pub struct Installed {
    pub id: String,
    pub name: String,
    pub program: String,
    /// The program behind it.
    path: String,
    arguments: String,
}

fn is_part_of_browser(name: &str) -> bool {
    name.contains("_crx_")
}

/// Everything in the start menu. It takes a moment, so it is kept for a while.
pub fn installed() -> Arc<Vec<Installed>> {
    type Known = Mutex<Option<(Instant, Arc<Vec<Installed>>)>>;
    static KNOWN: OnceLock<Known> = OnceLock::new();
    let mut known = KNOWN.get_or_init(Known::default).lock().unwrap_or_else(|broken| broken.into_inner());
    if let Some((_, apps)) = known.as_ref().filter(|(when, _)| when.elapsed() < Duration::from_secs(120)) {
        return apps.clone();
    }
    let apps = Arc::new(list().unwrap_or_default());
    *known = Some((Instant::now(), apps.clone()));
    apps
}

fn taken(text: windows::core::Result<PWSTR>) -> String {
    let Ok(text) = text else { return String::new() };
    unsafe {
        let copy = text.to_string().unwrap_or_default();
        CoTaskMemFree(Some(text.0.cast()));
        copy
    }
}

fn list() -> windows::core::Result<Vec<Installed>> {
    share_apartment();
    let mut apps = Vec::new();
    unsafe {
        let folder: IShellItem = SHCreateItemFromParsingName(&HSTRING::from("shell:AppsFolder"), None)?;
        let items: IEnumShellItems = folder.BindToHandler(None, &BHID_EnumItems)?;
        loop {
            let mut item = [None];
            let mut count = 0;
            if items.Next(&mut item, Some(&mut count)).is_err() || count == 0 {
                break;
            }
            let [Some(item)] = item else { break };
            let (name, place) = (taken(item.GetDisplayName(SIGDN_NORMALDISPLAY)), taken(item.GetDisplayName(SIGDN_PARENTRELATIVEPARSING)));
            let about = item.cast::<IShellItem2>();
            let text = |key| about.as_ref().map(|item| taken(item.GetString(key))).unwrap_or_default();
            let (mut path, arguments) = (text(&PKEY_Link_TargetParsingPath), text(&PKEY_Link_Arguments));
            if place.eq_ignore_ascii_case("Microsoft.Windows.Explorer") {
                // Its entry is no link to a program.
                path = std::env::var("SystemRoot").map(|folder| format!(r"{folder}\explorer.exe")).unwrap_or_default();
            }
            // Some installers start an app through a program that brings it up to date first.
            let started = arguments.split_once("--processStart ").map(|(_, rest)| rest.trim_start_matches('"').split(['"', ' ']).next().unwrap_or(""));
            let program = started.map(str::to_lowercase).unwrap_or_else(|| file_name(&path));
            let is_package = place.contains('!');
            if name.is_empty() || !is_package && !program.ends_with(".exe") {
                continue;
            }
            let id = if is_package || is_part_of_browser(&place) { place.clone() } else { program.clone() };
            apps.push(Installed { id, name, program, path, arguments });
        }
    }
    Ok(apps)
}

/// What a program is called, by its path. Asking the file takes a moment.
fn name_by_path(path: &str) -> String {
    static KNOWN: OnceLock<Mutex<HashMap<String, String>>> = OnceLock::new();
    let mut known = KNOWN.get_or_init(Mutex::default).lock().unwrap_or_else(|broken| broken.into_inner());
    known
        .entry(path.to_lowercase())
        .or_insert_with(|| {
            let program = file_name(path);
            let is_same = |app: &&Installed| app.id == program && (app.path.is_empty() || app.path.eq_ignore_ascii_case(path));
            let stem = || Path::new(path).file_stem().map(|stem| stem.to_string_lossy().into_owned()).unwrap_or_default();
            installed().iter().find(is_same).map(|app| app.name.clone()).or_else(|| description(path)).unwrap_or_else(stem)
        })
        .clone()
}

/// The app that a window belongs to.
pub fn of(window: HWND) -> Option<Running> {
    let pid = window::pid(window);
    let process = process(pid)?;
    let path = path_of(&process)?;
    let program = file_name(&path);
    let own_name = name_of_window(window::first_owner(window));
    let special = own_name.filter(|name| is_part_of_browser(name) || name.to_lowercase().starts_with("net.oovra.hypergravity"));
    let id = special.or_else(|| package_of(&process)).unwrap_or_else(|| program.clone());
    let name = if id == program {
        name_by_path(&path)
    } else {
        installed().iter().find(|app| app.id.eq_ignore_ascii_case(&id)).map(|app| app.name.clone()).unwrap_or_else(|| name_by_path(&path))
    };
    Some(Running { id, name, pid, program, is_offered: true })
}

/// All windows of an app that a person can go to, from the front to the back.
pub fn windows_of(pid: Pid, id: &str) -> Vec<HWND> {
    let is_same = |window: &HWND| window::pid(*window) == pid && of(*window).is_some_and(|app| app.id.eq_ignore_ascii_case(id));
    let is_shown = |window: &HWND| !matches!(window::sight(*window), Sight::Never);
    window::all().into_iter().filter(|window| window::is_window(*window) && is_shown(window)).filter(is_same).collect()
}

/// Every app with a window, once for each process, from the front to the back.
pub fn all_running() -> Vec<Running> {
    let own = std::process::id();
    let mut known = HashSet::new();
    window::all()
        .into_iter()
        .filter(|window| window::is_window(*window) && !matches!(window::sight(*window), Sight::Never) && window::pid(*window) != own)
        .filter_map(of)
        .filter(|app| known.insert((app.pid, app.id.to_lowercase())))
        .collect()
}

pub fn running(offer: &Offer, relaxed: bool) -> Vec<AppInfo> {
    let front = window::front().map(window::pid);
    all_running().iter().filter(|app| !offer.is_never(app.known(), relaxed)).map(|app| app.info(front)).collect()
}

pub fn found(offer: &Offer, search: &str, relaxed: bool) -> Vec<AppInfo> {
    if offer.only.is_some() || search.chars().count() < 2 {
        return Vec::new();
    }
    let mut known = HashSet::new();
    let is_offered = |app: &&Installed| {
        let what = Known { id: &app.id, program: &app.program, name: &app.name };
        fits(search, &app.id, &app.name) && !offer.is_never(what, relaxed) && !app.name.to_lowercase().contains("uninstall")
    };
    let mut apps: Vec<AppInfo> = installed()
        .iter()
        .filter(is_offered)
        .filter(|app| known.insert(app.id.to_lowercase()))
        .map(|app| AppInfo { id: app.id.clone(), name: app.name.clone(), ..AppInfo::default() })
        .collect();
    apps.sort_by(|one, other| one.name.cmp(&other.name));
    apps
}

/// The app with this name. When it runs more than once, the one in front, or else the one that was used last.
pub fn find(id: &str, pid: Option<Pid>) -> Option<Running> {
    let is_same = |app: &Running| app.id.eq_ignore_ascii_case(id) && pid.is_none_or(|pid| pid == app.pid);
    all_running().into_iter().find(is_same)
}

// Starting

fn no_app(id: &str) -> Trouble {
    Trouble::new(Why::NoApp, format!("There is no app {id} on this computer."))
}

/// Starts an app or brings it to the front, with a file or a page if there is one.
pub fn open(offer: &Offer, what: &Opening) -> Outcome<Running> {
    let there = find(what.app, what.pid);
    if let (None, None, Some(app)) = (what.file, what.url, &there) {
        if what.in_front {
            bring_to_front(app);
        }
        return Ok(app.clone());
    }
    if offer.only.is_some() {
        // In tests nothing else is ever started.
        return there.ok_or_else(|| no_app(what.app));
    }
    let known = installed().iter().find(|app| app.id.eq_ignore_ascii_case(what.app)).cloned();
    let path = there.as_ref().and_then(|app| process(app.pid)).and_then(|process| path_of(&process));
    let before: HashSet<isize> = all_windows(what.app);
    if what.app.contains('!') && !is_part_of_browser(what.app) {
        activate(what)?;
    } else {
        let known = known.or_else(|| path.map(|path| Installed { path, ..Installed::default() })).ok_or_else(|| no_app(what.app))?;
        let given = what.url.map(|url| url.trim().replace('"', "%22")).or(what.file.map(str::to_owned));
        let arguments = match given {
            Some(given) => format!("{} \"{given}\"", known.arguments),
            None => known.arguments.clone(),
        };
        if known.path.is_empty() || known.path.starts_with("shell:") {
            return Err(Trouble::new(Why::NoApp, format!("Windows does not say how {} is started. Open it yourself.", known.name)));
        }
        start(&known.path, &arguments, what.in_front)?;
    }
    // Some hand over to a program that runs already, so what counts is the window.
    let end = Instant::now() + Duration::from_secs(12);
    loop {
        let is_new = all_windows(what.app).difference(&before).next().is_some();
        if let Some(app) = find(what.app, None).filter(|_| is_new || Instant::now() + Duration::from_secs(9) > end) {
            if what.in_front {
                bring_to_front(&app);
            }
            return Ok(app);
        }
        if Instant::now() > end {
            return Err(Trouble::new(Why::NoApp, "The app was started, but no window of it came."));
        }
        std::thread::sleep(Duration::from_millis(60));
    }
}

fn all_windows(id: &str) -> HashSet<isize> {
    let is_same = |window: &HWND| of(*window).is_some_and(|app| app.id.eq_ignore_ascii_case(id));
    window::all().into_iter().filter(|window| window::is_window(*window)).filter(is_same).map(|window| window.0 as isize).collect()
}

fn not_started(error: windows::core::Error) -> Trouble {
    if error.code() == ERROR_ELEVATION_REQUIRED.to_hresult() {
        return Trouble::impossible("This app runs only as administrator. Windows asks the person about that, so they start it themselves.");
    }
    Trouble::new(Why::NoApp, error.message())
}

fn activate(what: &Opening) -> Outcome<()> {
    share_apartment();
    let work = || -> windows::core::Result<()> {
        unsafe {
            let manager: IApplicationActivationManager = CoCreateInstance(&ApplicationActivationManager, None, CLSCTX_ALL)?;
            let id = HSTRING::from(what.app);
            let Some(thing) = what.url.or(what.file) else {
                manager.ActivateApplication(&id, PCWSTR::null(), ACTIVATEOPTIONS(AO_NOERRORUI.0))?;
                return Ok(());
            };
            let item: IShellItem = SHCreateItemFromParsingName(&HSTRING::from(thing.trim()), None)?;
            let items: IShellItemArray = SHCreateShellItemArrayFromShellItem(&item)?;
            if what.url.is_some() {
                manager.ActivateForProtocol(&id, &items)?;
            } else {
                manager.ActivateForFile(&id, &items, PCWSTR::null())?;
            }
            Ok(())
        }
    };
    work().map_err(not_started)
}

/// As a child of the desktop, the way the start menu does it. As our own child it would end together with us. A program
/// that wants to be administrator is not started at all.
fn start(path: &str, arguments: &str, in_front: bool) -> Outcome<()> {
    let work = || -> windows::core::Result<()> {
        unsafe {
            let shell = OpenProcess(PROCESS_CREATE_PROCESS, false, window::owner_pid(GetShellWindow())).map(Open)?;
            let mut size = 0;
            let _ = InitializeProcThreadAttributeList(None, 1, None, &mut size);
            let mut room = vec![0u64; size.div_ceil(8)];
            let list = LPPROC_THREAD_ATTRIBUTE_LIST(room.as_mut_ptr().cast());
            InitializeProcThreadAttributeList(Some(list), 1, None, &mut size)?;
            let parent = shell.0;
            UpdateProcThreadAttribute(list, 0, PROC_THREAD_ATTRIBUTE_PARENT_PROCESS as usize, Some((&parent as *const HANDLE).cast()), size_of::<HANDLE>(), None, None)?;

            // Ours has only what the hands need.
            let (mut token, mut surroundings) = (HANDLE::default(), std::ptr::null_mut());
            OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token)?;
            let token = Open(token);
            CreateEnvironmentBlock(&mut surroundings, Some(token.0), false)?;

            let mut line: Vec<u16> = format!("\"{path}\" {}", arguments.trim()).encode_utf16().chain([0]).collect();
            let folder = Path::new(path).parent().map(|folder| HSTRING::from(folder.as_os_str())).unwrap_or_default();
            let about = STARTUPINFOEXW {
                StartupInfo: STARTUPINFOW {
                    cb: size_of::<STARTUPINFOEXW>() as u32,
                    dwFlags: STARTF_USESHOWWINDOW,
                    wShowWindow: if in_front { SW_SHOWNORMAL } else { SW_SHOWNOACTIVATE }.0 as u16,
                    ..Default::default()
                },
                lpAttributeList: list,
            };
            let mut made = PROCESS_INFORMATION::default();
            let result = CreateProcessW(
                &HSTRING::from(path), Some(PWSTR(line.as_mut_ptr())), None, None, false, EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT,
                Some(surroundings), &folder, &about.StartupInfo, &mut made,
            );
            let _ = DestroyEnvironmentBlock(surroundings);
            DeleteProcThreadAttributeList(list);
            result?;
            let _ = (CloseHandle(made.hThread), CloseHandle(made.hProcess));
            Ok(())
        }
    };
    work().map_err(not_started)
}

pub fn bring_to_front(app: &Running) {
    if let Some(window) = windows_of(app.pid, &app.id).first() {
        to_front(*window);
    }
}

pub fn to_front(window: HWND) {
    unsafe {
        if window::is_minimised(window) {
            let _ = ShowWindow(window, SW_RESTORE);
        }
        nudge();
        let _ = SetForegroundWindow(window);
    }
}
