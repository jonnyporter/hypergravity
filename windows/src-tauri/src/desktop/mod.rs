//! What the interface asks of the desktop itself. `windows.rs` and `linux.rs` do it, and each
//! command here checks first who asks and what for.

#[cfg(not(windows))]
mod linux;
pub mod capture;
pub mod given;
#[cfg(windows)]
mod jump_list;
#[cfg_attr(not(windows), path = "preview_none.rs")]
pub mod preview;
pub mod terminal_tool;
#[cfg(not(windows))]
use linux as system;
#[cfg(windows)]
mod windows;
#[cfg(windows)]
use windows as system;

use crate::require_trusted;
use serde::{Deserialize, Serialize};
use std::path::{Component, Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use tauri::{AppHandle, State, WebviewWindow};

pub const APP_ID: &str = "net.oovra.hypergravity.windows";
pub const APP_NAME: &str = "Hypergravity";
/// How the system starts the app at login. It then stays in the tray.
pub const LOGIN_FLAG: &str = "--login";
/// How the button in the taskbar starts a new session.
pub const NEW_SESSION_FLAG: &str = "--new-session";

static OWN_ID: OnceLock<String> = OnceLock::new();

/// The name that the system knows this app by. A build with another identifier has notifications and a button of its own.
pub fn app_id() -> &'static str {
    OWN_ID.get().map_or(APP_ID, String::as_str)
}

fn set_app_id(id: &str) {
    let _ = OWN_ID.set(id.to_string());
}

/// Gives the button in the taskbar the sessions that wait, as titles with ids.
pub fn offer_sessions(app: &AppHandle, sessions: &[(String, String)]) {
    #[cfg(windows)]
    if let Err(problem) = jump_list::show(sessions) {
        crate::supervisor::note(format_args!("The list of the taskbar button stays as it is: {problem}"));
    }
    #[cfg(not(windows))]
    let _ = sessions;
    let _ = app;
}

/// Without the `\\?\` in front that other programs do not know.
fn without_prefix(path: &Path) -> PathBuf {
    let text = path.to_string_lossy();
    match text.strip_prefix(r"\\?\") {
        Some(plain) if !plain.starts_with("UNC") => PathBuf::from(plain),
        _ => path.to_path_buf(),
    }
}

#[derive(Default)]
pub struct DesktopState {
    awake: Mutex<Option<system::Awake>>,
    stop_watch: Mutex<Option<system::StopWatch>>,
}

impl DesktopState {
    pub fn release(&self) {
        self.awake.lock().unwrap().take();
        self.stop_watch.lock().unwrap().take();
    }
}

#[derive(Clone, Copy, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LoginState {
    pub is_on: bool,
    pub is_blocked: bool,
}

#[derive(Clone, Copy, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct IdleState {
    pub idle_seconds: u64,
    pub is_locked: bool,
    /// Not running on a battery.
    pub on_power: bool,
}

#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum SettingsPage {
    Microphone,
    Notifications,
    Startup,
    Network,
    Power,
}

#[derive(Clone, Debug, Deserialize)]
pub struct NoticeAction {
    pub id: String,
    pub title: String,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Notice {
    pub id: String,
    pub title: String,
    pub body: String,
    #[serde(default)]
    pub actions: Vec<NoticeAction>,
    /// With the sound that the person chose for notifications.
    #[serde(default)]
    pub sound: bool,
}

/// What the page hears as `hg-notice`.
#[derive(Clone, Debug, Serialize)]
pub struct NoticeAnswer {
    pub id: String,
    pub action: Option<String>,
}

/// Settles things that must be known to the system before the first window opens.
pub fn prepare(app: &AppHandle) {
    system::prepare(app);
}

/// Whether the taskbar is dark, and how many pixels an icon in it has.
pub fn tray_look() -> (bool, u32) {
    system::tray_look()
}

async fn away<T: Send + 'static>(
    work: impl FnOnce() -> Result<T, String> + Send + 'static,
) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(work)
        .await
        .map_err(|_| "That did not finish.".to_string())?
}

/// A file or folder on this PC. Paths come from the helper and from what an agent wrote, and
/// opening one on another computer would send it this person's sign-in.
fn local_path(path: &str) -> Result<PathBuf, String> {
    let refused = || "This is not a file on this computer.".to_string();
    if path.len() > 32_000 || path.chars().any(|c| c.is_control()) {
        return Err(refused());
    }
    let path = Path::new(path);
    if !path.is_absolute() || path.components().any(|part| part == Component::ParentDir) {
        return Err(refused());
    }
    #[cfg(windows)]
    if let Some(Component::Prefix(prefix)) = path.components().next() {
        use std::path::Prefix;
        let is_here = match prefix.kind() {
            Prefix::Disk(_) => true,
            Prefix::UNC(server, _) => {
                server.eq_ignore_ascii_case("wsl.localhost") || server.eq_ignore_ascii_case("wsl$")
            }
            _ => false,
        };
        if !is_here {
            return Err(refused());
        }
    }
    if !path.exists() {
        return Err("This file no longer exists.".to_string());
    }
    Ok(path.to_path_buf())
}

/// Only a web address, never a program or a file.
fn web_address(url: &str) -> Result<String, String> {
    let refused = || "Only https links open in the browser.".to_string();
    if url.len() > 2048 || url.bytes().any(|b| b <= 0x20 || b == 0x7F || b == b'"') {
        return Err(refused());
    }
    let parsed = tauri::Url::parse(url).map_err(|_| refused())?;
    let is_plain = parsed.username().is_empty() && parsed.password().is_none();
    if parsed.scheme() != "https" || parsed.host_str().is_none() || !is_plain {
        return Err(refused());
    }
    Ok(parsed.to_string())
}

#[tauri::command]
pub async fn get_open_at_login(window: WebviewWindow) -> Result<LoginState, String> {
    require_trusted(&window)?;
    away(system::login_state).await
}

#[tauri::command]
pub async fn set_open_at_login(window: WebviewWindow, enabled: bool) -> Result<LoginState, String> {
    require_trusted(&window)?;
    away(move || {
        system::set_login(enabled)?;
        system::login_state()
    })
    .await
}

#[tauri::command]
pub fn keep_awake(window: WebviewWindow, active: bool, state: State<'_, DesktopState>) -> Result<(), String> {
    require_trusted(&window)?;
    let mut awake = state.awake.lock().unwrap();
    if !active {
        awake.take();
    } else if awake.is_none() {
        *awake = Some(system::Awake::start()?);
    }
    Ok(())
}

/// While Slingshot works, Esc three times or Ctrl+Alt+Esc stops it, whatever app has the keys.
#[tauri::command]
pub fn watch_emergency_stop(
    window: WebviewWindow,
    active: bool,
    app: AppHandle,
    state: State<'_, DesktopState>,
) -> Result<(), String> {
    require_trusted(&window)?;
    let mut watch = state.stop_watch.lock().unwrap();
    if !active {
        watch.take();
    } else if watch.is_none() {
        *watch = Some(system::StopWatch::start(app)?);
    }
    Ok(())
}

#[tauri::command]
pub async fn get_idle_state(window: WebviewWindow) -> Result<IdleState, String> {
    require_trusted(&window)?;
    away(system::idle_state).await
}

#[tauri::command]
pub async fn reveal_path(window: WebviewWindow, path: String) -> Result<(), String> {
    require_trusted(&window)?;
    away(move || system::reveal(&local_path(&path)?)).await
}

/// Opens a file with the app that belongs to it. What would run instead is only shown.
#[tauri::command]
pub async fn open_path(window: WebviewWindow, path: String) -> Result<(), String> {
    require_trusted(&window)?;
    away(move || {
        let path = local_path(&path)?;
        if path.is_file() && system::would_run(&path) {
            return system::reveal(&path);
        }
        system::open(&path)
    })
    .await
}

#[tauri::command]
pub async fn open_terminal_at(window: WebviewWindow, path: String) -> Result<(), String> {
    require_trusted(&window)?;
    away(move || {
        let path = local_path(&path)?;
        let folder = if path.is_dir() { path.as_path() } else { path.parent().unwrap_or(&path) };
        system::open_terminal(folder)
    })
    .await
}

#[tauri::command]
pub async fn open_system_settings(window: WebviewWindow, page: SettingsPage) -> Result<(), String> {
    require_trusted(&window)?;
    away(move || system::open_settings(page)).await
}

#[tauri::command]
pub async fn open_external_url(window: WebviewWindow, url: String) -> Result<(), String> {
    require_trusted(&window)?;
    let url = web_address(&url)?;
    away(move || system::open_url(&url)).await
}

/// For a link that the window itself hands over, without a command.
pub fn open_link(url: String) {
    tauri::async_runtime::spawn_blocking(move || web_address(&url).and_then(|url| system::open_url(&url)));
}

#[tauri::command]
pub async fn pick_folder(window: WebviewWindow) -> Result<Option<String>, String> {
    require_trusted(&window)?;
    system::pick_folder(&window).await
}

/// Copies words that no clipboard history and no other device may keep.
#[tauri::command]
pub async fn copy_secret(window: WebviewWindow, text: String) -> Result<(), String> {
    require_trusted(&window)?;
    away(move || system::copy_secret(&zeroize::Zeroizing::new(text))).await
}

#[tauri::command]
pub async fn show_notice(window: WebviewWindow, notice: Notice, app: AppHandle) -> Result<(), String> {
    require_trusted(&window)?;
    if notice.id.is_empty() || notice.id.len() > 60 || notice.actions.len() > 3 {
        return Err("This notification can’t be shown.".to_string());
    }
    away(move || system::show_notice(app, notice)).await
}

/// Whether the system lets this app show notifications at all.
#[tauri::command]
pub async fn notices_allowed(window: WebviewWindow) -> Result<bool, String> {
    require_trusted(&window)?;
    away(|| Ok(system::notices_allowed())).await
}

#[tauri::command]
pub async fn remove_notice(window: WebviewWindow, id: String) -> Result<(), String> {
    require_trusted(&window)?;
    away(move || system::remove_notice(&id)).await
}

/// Counts presses of Esc: three within 0.7 s of each other, as `SlingshotEscape` on the Mac.
#[derive(Default)]
#[cfg_attr(not(windows), allow(dead_code))]
struct Escapes {
    presses: u8,
    last: Option<std::time::Instant>,
}

#[cfg_attr(not(windows), allow(dead_code))]
impl Escapes {
    fn press(&mut self, now: std::time::Instant) -> bool {
        let is_quick = self
            .last
            .is_some_and(|last| now.duration_since(last) < std::time::Duration::from_millis(700));
        self.presses = if is_quick { self.presses + 1 } else { 1 };
        self.last = Some(now);
        if self.presses < 3 {
            return false;
        }
        self.presses = 0;
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{Duration, Instant};

    #[test]
    fn three_quick_escapes_stop() {
        let mut escapes = Escapes::default();
        let start = Instant::now();
        assert!(!escapes.press(start));
        assert!(!escapes.press(start + Duration::from_millis(500)));
        assert!(escapes.press(start + Duration::from_millis(1000)));
        assert!(!escapes.press(start + Duration::from_millis(1100)));
        assert!(!escapes.press(start + Duration::from_millis(2000)));
        assert!(!escapes.press(start + Duration::from_millis(2100)));
        assert!(escapes.press(start + Duration::from_millis(2200)));
    }

    #[test]
    fn only_paths_on_this_pc() {
        assert!(local_path("relative.txt").is_err());
        let here = std::env::temp_dir();
        assert!(local_path(here.to_str().unwrap()).is_ok());
        assert!(local_path(here.join("..").to_str().unwrap()).is_err());
        assert!(local_path(here.join("not-there-at-all").to_str().unwrap()).is_err());
        #[cfg(windows)]
        {
            assert!(local_path(r"\\server\share\file.txt").is_err());
            assert!(local_path(r"\\?\C:\Windows").is_err());
            assert!(local_path(r"\\.\pipe\x").is_err());
        }
    }

    #[test]
    fn only_web_addresses() {
        assert!(web_address("https://github.com/a/b").is_ok());
        for bad in ["http://a.com", "file:///c:/x", "https://user@a.com", "https://a.com/\" x", "ms-settings:privacy", ""] {
            assert!(web_address(bad).is_err(), "{bad}");
        }
    }
}
