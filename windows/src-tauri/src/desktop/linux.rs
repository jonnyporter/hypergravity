//! The desktop on Linux, through what freedesktop.org desktops have in common.

use super::{IdleState, LoginState, Notice, NoticeAnswer, SettingsPage, APP_NAME, LOGIN_FLAG};
use crate::desk::show_main;
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use tauri::{AppHandle, Emitter, WebviewWindow};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

/// The name of the desktop file that the packages install. The picture has the one of the program, which is the same.
const DESKTOP_ID: &str = "Hypergravity";

pub fn prepare(_app: &AppHandle) {}

pub fn tray_look() -> (bool, u32) {
    // Panels on Linux are dark almost everywhere, and none says which it is.
    (true, 32)
}

/// Starts a program that goes on without the app and says nothing here.
fn start(program: &str, arguments: &[&str], folder: Option<&Path>) -> bool {
    let mut command = Command::new(program);
    command.args(arguments).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    if let Some(folder) = folder {
        command.current_dir(folder);
    }
    match command.spawn() {
        Ok(mut child) => {
            std::thread::spawn(move || child.wait());
            true
        }
        Err(_) => false,
    }
}

/// What a program prints, when it ends well.
fn ask(program: &str, arguments: &[&str]) -> Option<String> {
    let output = Command::new(program).args(arguments).stdin(Stdio::null()).output().ok()?;
    output.status.success().then(|| String::from_utf8_lossy(&output.stdout).into_owned())
}

// Login

fn config_folder() -> Result<PathBuf, String> {
    std::env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
        .or_else(|| std::env::var_os("HOME").map(|home| PathBuf::from(home).join(".config")))
        .ok_or_else(|| "There is no home folder.".to_string())
}

fn autostart_file() -> Result<PathBuf, String> {
    Ok(config_folder()?.join("autostart").join("net.oovra.hypergravity.desktop"))
}

pub fn login_state() -> Result<LoginState, String> {
    let entry = std::fs::read_to_string(autostart_file()?).unwrap_or_default();
    let is_off = entry.lines().any(|line| {
        let line = line.replace(' ', "").to_ascii_lowercase();
        line == "hidden=true" || line == "x-gnome-autostart-enabled=false"
    });
    Ok(LoginState { is_on: !entry.is_empty() && !is_off, is_blocked: false })
}

/// As the desktop entry format wants it: in quotes, with its own signs escaped.
fn quoted(path: &str) -> String {
    let mut text = String::from("\"");
    for one in path.chars() {
        match one {
            '"' | '`' | '$' => {
                text.push_str("\\\\");
                text.push(one);
            }
            '\\' => text.push_str("\\\\\\\\"),
            '%' => text.push_str("%%"),
            one => text.push(one),
        }
    }
    text.push('"');
    text
}

pub fn set_login(enabled: bool) -> Result<(), String> {
    let file = autostart_file()?;
    if !enabled {
        return match std::fs::remove_file(&file) {
            Err(problem) if problem.kind() != std::io::ErrorKind::NotFound => Err("This setting wasn’t saved.".to_string()),
            _ => Ok(()),
        };
    }
    // An AppImage runs from a folder that is gone afterwards, so the file itself has to start.
    let program = std::env::var_os("APPIMAGE")
        .map(PathBuf::from)
        .or_else(|| std::env::current_exe().ok())
        .ok_or_else(|| "This setting wasn’t saved.".to_string())?;
    let entry = format!(
        "[Desktop Entry]\nType=Application\nName={APP_NAME}\nExec={} {LOGIN_FLAG}\nTerminal=false\nX-GNOME-Autostart-enabled=true\n",
        quoted(&program.to_string_lossy()),
    );
    let saved = file.parent().map(std::fs::create_dir_all).transpose().and_then(|_| std::fs::write(&file, entry));
    saved.map_err(|_| "This setting wasn’t saved.".to_string())
}

// Sleep

/// While this lives, the computer does not go to sleep on its own.
pub struct Awake(Child);

impl Awake {
    pub fn start() -> Result<Self, String> {
        Command::new("systemd-inhibit")
            .args(["--what=idle:sleep", "--mode=block"])
            .arg(format!("--who={APP_NAME}"))
            .args(["--why=An agent is working.", "cat"])
            // `cat` ends with this pipe, also when the app is killed.
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .map(Awake)
            .map_err(|_| "This computer may go to sleep.".to_string())
    }
}

impl Drop for Awake {
    fn drop(&mut self) {
        self.0.stdin.take();
        let _ = self.0.wait();
    }
}

pub fn idle_state() -> Result<IdleState, String> {
    let locked = ask("loginctl", &["show-session", "self", "--property=LockedHint", "--value"]);
    // Only GNOME says how long ago the last input was: `(uint64 12345,)`.
    let idle = ask(
        "gdbus",
        &[
            "call", "--session", "--dest", "org.gnome.Mutter.IdleMonitor",
            "--object-path", "/org/gnome/Mutter/IdleMonitor/Core",
            "--method", "org.gnome.Mutter.IdleMonitor.GetIdletime",
        ],
    );
    let milliseconds = idle
        .and_then(|text| text.split(|one: char| !one.is_ascii_digit()).filter(|part| !part.is_empty()).last()?.parse::<u64>().ok())
        .unwrap_or(0);
    Ok(IdleState { idle_seconds: milliseconds / 1000, is_locked: locked.is_some_and(|text| text.trim() == "yes"), on_power: is_on_power() })
}

/// On power unless a battery says that it is being used. A PC without a battery has none that could.
fn is_on_power() -> bool {
    let Ok(supplies) = std::fs::read_dir("/sys/class/power_supply") else { return true };
    !supplies.flatten().any(|one| {
        let read = |name: &str| std::fs::read_to_string(one.path().join(name)).unwrap_or_default();
        read("type").trim() == "Battery" && read("scope").trim() != "Device" && read("status").trim() == "Discharging"
    })
}

// Files, links and other programs

pub fn open(path: &Path) -> Result<(), String> {
    if start("xdg-open", &[&path.to_string_lossy()], None) { Ok(()) } else { Err("It didn’t open.".to_string()) }
}

pub fn open_url(url: &str) -> Result<(), String> {
    if start("xdg-open", &[url], None) { Ok(()) } else { Err("The browser didn’t open.".to_string()) }
}

pub fn would_run(path: &Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    let is_starter = path.extension().is_some_and(|ending| ending.eq_ignore_ascii_case("desktop"));
    is_starter || path.metadata().is_ok_and(|file| file.permissions().mode() & 0o111 != 0)
}

pub fn reveal(path: &Path) -> Result<(), String> {
    let address = tauri::Url::from_file_path(path).map_err(|()| "This is not a file on this computer.".to_string())?;
    let shown = ask(
        "gdbus",
        &[
            "call", "--session", "--dest", "org.freedesktop.FileManager1",
            "--object-path", "/org/freedesktop/FileManager1",
            "--method", "org.freedesktop.FileManager1.ShowItems",
            // An apostrophe would end the text.
            &format!("['{}']", address.as_str().replace('\'', "%27")), "",
        ],
    );
    match shown {
        Some(_) => Ok(()),
        None => open(path.parent().unwrap_or(path)),
    }
}

pub fn open_terminal(folder: &Path) -> Result<(), String> {
    let chosen = std::env::var("TERMINAL").ok();
    let known = [
        "x-terminal-emulator", "ptyxis", "kgx", "gnome-terminal", "konsole", "xfce4-terminal", "kitty", "alacritty", "foot", "wezterm", "xterm",
    ];
    let opened = chosen.as_deref().into_iter().chain(known).any(|program| match program {
        // This one asks a program that is already running, which has its own folder.
        "gnome-terminal" => start(program, &[&format!("--working-directory={}", folder.display())], Some(folder)),
        "ptyxis" => start(program, &["--new-window", "-d", &folder.to_string_lossy()], Some(folder)),
        _ => start(program, &[], Some(folder)),
    });
    if opened { Ok(()) } else { Err("No terminal opened.".to_string()) }
}

pub fn open_settings(page: SettingsPage) -> Result<(), String> {
    let (gnome, kde) = match page {
        SettingsPage::Microphone => ("sound", "kcm_pulseaudio"),
        SettingsPage::Notifications => ("notifications", "kcm_notifications"),
        SettingsPage::Startup => ("applications", "kcm_autostart"),
        SettingsPage::Network => ("network", "kcm_networkmanagement"),
        SettingsPage::Power => ("power", "kcm_powerdevilprofilesconfig"),
    };
    let is_kde = std::env::var("XDG_CURRENT_DESKTOP").is_ok_and(|name| name.to_ascii_uppercase().contains("KDE"));
    let opened = if is_kde { start("systemsettings", &[kde], None) } else { start("gnome-control-center", &[gnome], None) };
    if opened { Ok(()) } else { Err("Open the settings of your desktop.".to_string()) }
}

pub fn copy_secret(_text: &str) -> Result<(), String> {
    // The page copies it itself. No clipboard on Linux has a common word for a secret.
    Err("unsupported".to_string())
}

// The emergency stop

const STOP_KEYS: &str = "Ctrl+Alt+Escape";

/// Ctrl+Alt+Esc in every app. Nothing here can watch Esc alone while another app has the keys.
pub struct StopWatch(AppHandle);

impl StopWatch {
    pub fn start(app: AppHandle) -> Result<Self, String> {
        app.global_shortcut()
            .on_shortcut(STOP_KEYS, |app, _, event| {
                if event.state() == ShortcutState::Pressed {
                    let _ = app.emit("hg-emergency-stop", ());
                }
            })
            .map_err(|_| "Ctrl+Alt+Esc belongs to another program.".to_string())?;
        Ok(StopWatch(app))
    }
}

impl Drop for StopWatch {
    fn drop(&mut self) {
        let _ = self.0.global_shortcut().unregister(STOP_KEYS);
    }
}

// Notifications

static SHOWN: Mutex<Option<HashMap<String, u32>>> = Mutex::new(None);

pub fn show_notice(app: AppHandle, notice: Notice) -> Result<(), String> {
    use notify_rust::{Hint, Notification};
    let earlier = SHOWN.lock().unwrap().as_ref().and_then(|shown| shown.get(&notice.id).copied());
    let mut made = Notification::new();
    made.appname(APP_NAME)
        .icon(APP_NAME)
        .summary(&notice.title)
        // Some desktops read tags in it.
        .body(&notice.body.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;"))
        .hint(Hint::DesktopEntry(DESKTOP_ID.to_string()))
        .hint(if notice.sound { Hint::SoundName("message-new-instant".to_string()) } else { Hint::SuppressSound(true) })
        .action("default", "Open");
    if let Some(earlier) = earlier {
        made.id(earlier);
    }
    for action in &notice.actions {
        made.action(&action.id, &action.title);
    }
    let shown = made.show().map_err(|_| "The notification wasn’t shown.".to_string())?;
    SHOWN.lock().unwrap().get_or_insert_with(HashMap::new).insert(notice.id.clone(), shown.id());
    std::thread::spawn(move || {
        shown.wait_for_action(|action| {
            let action = match action {
                "__closed" => return,
                "default" => {
                    show_main(&app);
                    None
                }
                other => Some(other.to_string()),
            };
            let _ = app.emit_to("main", "hg-notice", NoticeAnswer { id: notice.id.clone(), action });
        });
    });
    Ok(())
}

pub fn remove_notice(id: &str) -> Result<(), String> {
    let shown = SHOWN.lock().unwrap().as_mut().and_then(|shown| shown.remove(id));
    if let Some(shown) = shown {
        ask(
            "gdbus",
            &[
                "call", "--session", "--dest", "org.freedesktop.Notifications",
                "--object-path", "/org/freedesktop/Notifications",
                "--method", "org.freedesktop.Notifications.CloseNotification", &shown.to_string(),
            ],
        );
    }
    Ok(())
}

/// Each desktop decides about this in its own way, and none of them says how.
pub fn notices_allowed() -> bool {
    true
}

// The dialogs for a folder and for files

pub async fn pick_files(window: &WebviewWindow, folder: Option<PathBuf>) -> Result<Vec<PathBuf>, String> {
    let _ = window;
    let mut dialog = rfd::AsyncFileDialog::new().set_title("Choose files");
    if let Some(folder) = folder {
        dialog = dialog.set_directory(folder);
    }
    let picked = dialog.pick_files().await.unwrap_or_default();
    Ok(picked.iter().map(|file| file.path().to_path_buf()).collect())
}

pub async fn pick_folder(window: &WebviewWindow) -> Result<Option<String>, String> {
    let _ = window;
    let picked = rfd::AsyncFileDialog::new().set_title("Choose a folder").pick_folder().await;
    Ok(picked.map(|folder| folder.path().to_string_lossy().into_owned()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_autostart_entry_holds_any_path() {
        assert_eq!(quoted("/opt/My App/hg"), "\"/opt/My App/hg\"");
        assert_eq!(quoted("/a$b%c"), "\"/a\\\\$b%%c\"");
    }
}
