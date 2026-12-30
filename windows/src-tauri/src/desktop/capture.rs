//! Takes in one window of another app for a message: how it looks and what it says. The person picks it with
//! Ctrl+Shift-click. A window that can't be checked for password fields is never taken.

use crate::require_trusted;
use serde::Serialize;
use std::sync::Mutex;
use tauri::ipc::Channel;
use tauri::{State, WebviewWindow};

#[cfg(windows)]
#[path = "capture_windows.rs"]
mod system;
#[cfg(not(windows))]
mod system {
    pub struct Watch;
    impl Watch {
        pub fn start(_: impl Fn(super::CaptureEvent) + Send + Sync + 'static) -> Result<Self, String> {
            Err("Windows can’t be captured on this computer.".to_string())
        }
    }
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum CaptureEvent {
    /// A window was clicked, and is being read.
    Capturing,
    Cancelled,
    /// `picture` is a PNG in base64.
    Captured { title: String, source: String, text: String, picture: String },
    Refused { reason: Refusal },
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Refusal {
    BlockedApp,
    SecureField,
    /// Something in the window could not be looked at.
    Unverified,
    Failed,
}

/// One window of the app at a time waits for a click.
#[derive(Default)]
pub struct CaptureState(Mutex<Option<(String, system::Watch)>>);

impl CaptureState {
    pub fn close_owner(&self, window: &str) {
        self.0.lock().unwrap().take_if(|(owner, _)| owner == window);
    }

    pub fn release(&self) {
        self.0.lock().unwrap().take();
    }
}

#[tauri::command]
pub fn capture_arm(window: WebviewWindow, on_event: Channel<CaptureEvent>, state: State<'_, CaptureState>) -> Result<(), String> {
    require_trusted(&window)?;
    let mut waiting = state.0.lock().unwrap();
    waiting.take();
    let watch = system::Watch::start(move |event| drop(on_event.send(event)))?;
    *waiting = Some((window.label().to_string(), watch));
    Ok(())
}

#[tauri::command]
pub fn capture_disarm(window: WebviewWindow, state: State<'_, CaptureState>) -> Result<(), String> {
    require_trusted(&window)?;
    state.close_owner(window.label());
    Ok(())
}

// What may be taken, and how it is written down

/// Apps that hold passwords, keys or the approvals of the system, by the name of their program or their own name.
const BLOCKED: &[&str] = &[
    "1password", "authenticator", "authy", "bitwarden", "buttercup", "consent", "credential manager", "credentialenrollmentmanager",
    "credentialuibroker", "credwiz", "dashlane", "enpass", "hypergravity", "icloud passwords", "keepass", "keepassxc", "keeper",
    "keeperpasswordmanager", "kleopatra", "lastpass", "lockapp", "logonui", "netplwiz", "nordpass", "padloc", "passwords", "proton pass",
    "protonpass", "roboform", "sechealthui", "secrets", "securityhealthsystray", "stickypassword", "strongbox", "useraccountcontrolsettings",
    "winauth", "windows security", "yubico authenticator", "yubioath-desktop",
];
/// Windows Settings never says in its title which page is open, so none of them can be told from the one for passwords.
const SETTINGS: &[&str] = &["systemsettings", "settings"];

fn is_blocked(program: &str, name: &str) -> bool {
    let is_one = |own: &str| {
        let own = own.trim().to_lowercase();
        SETTINGS.contains(&own.as_str()) || BLOCKED.iter().any(|one| own == *one || own.strip_prefix(one).is_some_and(|rest| rest.starts_with(' ')))
    };
    is_one(program) || is_one(name)
}

const LONGEST_TEXT: usize = 16 * 1024;

fn is_hidden(one: char) -> bool {
    matches!(one, '\u{ad}' | '\u{61c}' | '\u{feff}' | '\u{200b}'..='\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2060}'..='\u{206f}')
}

/// What the window says, without signs that nobody can see.
fn cleaned(text: &str) -> String {
    let mut text: String = text.replace("\r\n", "\n").chars().filter(|one| !is_hidden(*one) && (!one.is_control() || matches!(one, '\n' | '\t'))).collect();
    if text.len() > LONGEST_TEXT {
        text.truncate((0..=LONGEST_TEXT).rev().find(|at| text.is_char_boundary(*at)).unwrap_or(0));
    }
    text.trim().to_string()
}

/// A name in one line.
fn label(raw: &str, otherwise: &str, longest: usize) -> String {
    let line: String = raw.chars().filter(|one| !is_hidden(*one)).collect();
    let line = line.split(|one: char| one.is_whitespace() || one.is_control()).filter(|word| !word.is_empty()).collect::<Vec<_>>().join(" ");
    if line.is_empty() { otherwise.to_string() } else { line.chars().take(longest).collect() }
}

/// What was read, in the order in which it stands there. Links and headings often say their words twice.
#[derive(Default)]
struct Words {
    parts: Vec<String>,
    size: usize,
}

impl Words {
    fn add(&mut self, text: &str) {
        let text = text.trim();
        if self.size >= LONGEST_TEXT || text.is_empty() || self.parts.last().is_some_and(|last| last == text) {
            return;
        }
        self.size += text.len() + 1;
        self.parts.push(text.to_string());
    }
}

/// The size of a picture whose longer side is no longer than this.
fn fitted(width: u32, height: u32) -> (u32, u32) {
    const LONGEST: f64 = 2560.0;
    let scale = (LONGEST / f64::from(width.max(height).max(1))).min(1.0);
    let part = |side: u32| ((f64::from(side) * scale).round() as u32).max(1);
    (part(width), part(height))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn apps_with_passwords_are_blocked() {
        for (program, name) in [
            ("1Password", ""), ("KeePassXC", "KeePassXC"), ("app", "Bitwarden"), ("Keeper", "Keeper Password Manager"), ("CredentialUIBroker", ""),
            ("SystemSettings", "Settings"), ("Hypergravity", "Hypergravity"), ("x", "Yubico Authenticator 7"),
        ] {
            assert!(is_blocked(program, name), "{program} {name}");
        }
        for (program, name) in [("notepad", "Notepad"), ("msedge", "Microsoft Edge"), ("keepassage", "Keepassage"), ("", "")] {
            assert!(!is_blocked(program, name), "{program} {name}");
        }
    }

    #[test]
    fn what_was_read_is_cleaned_and_cut() {
        assert_eq!(cleaned("a\u{200b}b\r\nc\u{0}\td\u{2066}"), "ab\nc\td");
        assert_eq!(cleaned(&"é".repeat(LONGEST_TEXT)).len(), LONGEST_TEXT);
        assert_eq!(cleaned(&format!("a{}", "é".repeat(LONGEST_TEXT))).len(), LONGEST_TEXT - 1);
        assert_eq!(label(" Notes\n of\tJo \u{202e}", "x", 80), "Notes of Jo");
        assert_eq!(label("\u{200b}", "Notepad", 80), "Notepad");
        assert_eq!(label(&"x".repeat(200), "", 160).len(), 160);
        let mut words = Words::default();
        ["Home", "Home ", "", "News", "Home"].iter().for_each(|text| words.add(text));
        assert_eq!(words.parts, ["Home", "News", "Home"]);
    }

    #[test]
    fn a_large_picture_is_made_smaller() {
        assert_eq!(fitted(1200, 800), (1200, 800));
        assert_eq!(fitted(5120, 1440), (2560, 720));
        assert_eq!(fitted(10, 100_000), (1, 2560));
    }

    #[test]
    fn events_have_the_shape_the_page_reads() {
        let json = |event| serde_json::to_string(&event).unwrap();
        assert_eq!(json(CaptureEvent::Capturing), r#"{"kind":"capturing"}"#);
        assert_eq!(json(CaptureEvent::Refused { reason: Refusal::SecureField }), r#"{"kind":"refused","reason":"secureField"}"#);
    }
}
