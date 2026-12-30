//! What is said back, and the voice that says it.

use crate::thing::{Thing, WindowState};
use crate::trouble::{Outcome, Trouble};
use serde::Serialize;
use serde_json::{json, Value};
use std::sync::Mutex;

/// What a step did, and how the window looks after it.
#[derive(Clone, Debug, Default, Serialize)]
pub struct StepAnswer {
    /// action, value, text, keys, click, drag, wheel, menu, open or nothing
    pub how: String,
    pub changed: bool,
    /// The window as it is now. If a window came up that has to be answered first, it is that one.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub state: Option<WindowState>,
    pub notes: Vec<Note>,
    /// What the keys stand for.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub means: Option<Meaning>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub choices: Option<Vec<Choice>>,
    /// The step was interrupted when it had begun already. Nobody knows how much of it was done, so it must not simply be
    /// done again. An error means that nothing was done.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cut: Option<Cut>,
}

/// `Secret`: the next field was one for a password, so the rest was not typed.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Cut {
    Person,
    Locked,
    Stopped,
    Secret,
}

impl Cut {
    pub fn of(trouble: &Trouble) -> Option<Cut> {
        use crate::trouble::Why;
        match trouble.why {
            Why::Person => Some(Cut::Person),
            Why::Locked => Some(Cut::Locked),
            Why::Stopped => Some(Cut::Stopped),
            Why::Secret => Some(Cut::Secret),
            _ => None,
        }
    }
}

/// Things worth knowing that can't be seen in the window. In the order of their names, as the helper knows them.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Note {
    AppClosed,
    /// The app came to the front by itself. The person has theirs back.
    CameToFront,
    /// The app made something else of what was written.
    ChangedByApp,
    /// The command was switched off, so probably nothing happened.
    Disabled,
    /// No word changed, but the picture did.
    LooksDifferent,
    /// Its window came up over the others for a moment.
    Raised,
    /// The app took the drag as a drag of files or rows, and it may have ended somewhere else.
    SystemDrag,
    /// The text was not found, or was still there, when the time was over.
    TimeOver,
    WindowClosed,
}

/// What pressing keys stands for, so that somebody can decide about it before.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct Meaning {
    /// button, menu, text, move or unknown
    pub what: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub thing: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub path: Option<Vec<String>>,
    /// The command takes from the clipboard or puts something there.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub clipboard: Option<bool>,
}

impl Meaning {
    pub fn of(what: &str) -> Meaning {
        Meaning { what: what.into(), ..Meaning::default() }
    }
}

/// One entry of a menu.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct Choice {
    pub title: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub keys: Option<String>,
    /// disabled, on, more (it has entries of its own)
    pub states: Vec<String>,
}

#[derive(Clone, Debug, Serialize)]
pub struct TextAnswer {
    pub text: String,
    pub length: usize,
}

#[derive(Clone, Debug, Serialize)]
pub struct FoundAnswer {
    pub things: Vec<Thing>,
    pub is_complete: bool,
}

#[derive(Clone, Debug, Serialize)]
pub struct PictureAnswer {
    /// A JPEG in base64.
    pub picture: String,
    /// Its width and height, and how many of its points are one point of the window.
    pub size: [i64; 2],
    pub scale: f64,
    /// How many passwords, and pages that don't say what is in them, were blacked out.
    pub hidden: usize,
    /// The mark of the window that the picture shows.
    pub mark: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct PermissionsAnswer {
    pub accessibility: bool,
    pub screen: bool,
    /// Whether the permissions belong to this program, and not to the one that started it.
    pub is_own: bool,
    pub system: String,
}

/// An app as the agents see it.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct AppInfo {
    pub id: String,
    pub name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pid: Option<i64>,
    pub is_running: bool,
    pub is_front: bool,
    /// A window of it can be seen right now.
    pub is_on_screen: bool,
    /// The person's pointer sits over a window of this app right now.
    pub is_hovered: bool,
}

#[derive(Clone, Debug, Serialize)]
pub struct AppsAnswer {
    pub apps: Vec<AppInfo>,
}

#[derive(Clone, Debug, Serialize)]
pub struct OpenAnswer {
    pub app: AppInfo,
    pub notes: Vec<Note>,
}

/// No window contents, names of programs or typed characters leave the PC.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct MacCheck {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub locked: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub battery: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub lid_closed: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub question: Option<bool>,
    pub recording: bool,
    pub accessibility: bool,
}

/// Something the helper is told without having asked.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum Event {
    Stopped { by: String, sessions: Vec<String> },
    /// The person used a window that a session works in.
    Person { session: String, app: String, window: i64 },
    /// An app that somebody works in came to the front by itself. The person has theirs back.
    CameToFront { app: String },
    Locked,
    Unlocked,
}

/// Bytes as text, for a picture in a line.
pub fn base64(data: &[u8]) -> String {
    const LETTERS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut text = String::with_capacity(data.len().div_ceil(3) * 4);
    for part in data.chunks(3) {
        let bits = part.iter().enumerate().fold(0u32, |bits, (place, byte)| bits | u32::from(*byte) << (16 - 8 * place));
        for place in 0..4 {
            text.push(if place <= part.len() { char::from(LETTERS[(bits >> (18 - 6 * place)) as usize & 63]) } else { '=' });
        }
    }
    text
}

pub fn done() -> Value {
    json!({ "done": true })
}

/// Whatever is said back, as it is written.
pub fn value(answer: impl Serialize) -> Value {
    serde_json::to_value(answer).unwrap_or(Value::Null)
}

type Write = Box<dyn FnMut(&[u8]) + Send>;

/// Writes lines, one at a time, from any thread.
pub struct Voice {
    write: Mutex<Write>,
}

impl Voice {
    pub fn new(write: impl FnMut(&[u8]) + Send + 'static) -> Self {
        Voice { write: Mutex::new(Box::new(write)) }
    }

    pub fn answer(&self, id: i64, result: Outcome<Value>) {
        match result {
            Ok(answer) => self.say(&json!({ "id": id, "ok": answer })),
            Err(trouble) => self.say(&json!({ "id": id, "error": trouble })),
        }
    }

    pub fn say(&self, what: &Value) {
        let mut line = what.to_string().into_bytes();
        line.push(b'\n');
        let mut write = self.write.lock().unwrap_or_else(|broken| broken.into_inner());
        write(&line);
    }

    pub fn tell(&self, event: &Event) {
        self.say(&value(event));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn writes_bytes_as_text() {
        let texts = ["", "f", "fo", "foo", "foob", "fooba", "foobar"].map(|text| base64(text.as_bytes()));
        assert_eq!(texts, ["", "Zg==", "Zm8=", "Zm9v", "Zm9vYg==", "Zm9vYmE=", "Zm9vYmFy"]);
        assert_eq!(base64(&[255, 254, 253]), "//79");
    }
    use crate::trouble::Why;
    use std::sync::Arc;

    #[test]
    fn answers_in_one_line() {
        let heard = Arc::new(Mutex::new(String::new()));
        let ear = heard.clone();
        let voice = Voice::new(move |line| ear.lock().unwrap().push_str(std::str::from_utf8(line).unwrap()));
        voice.answer(3, Ok(value(TextAnswer { text: "a\nb \"c\" /d".into(), length: 9 })));
        voice.answer(4, Err(Trouble::new(Why::Gone, "It is gone.")));
        voice.tell(&Event::Person { session: "s".into(), app: "x".into(), window: 2 });
        voice.tell(&Event::CameToFront { app: "x".into() });
        voice.tell(&Event::Stopped { by: "escape".into(), sessions: vec!["a".into(), "b".into()] });
        voice.tell(&Event::Locked);
        let expected = [
            r#"{"id":3,"ok":{"length":9,"text":"a\nb \"c\" /d"}}"#,
            r#"{"error":{"text":"It is gone.","why":"gone"},"id":4}"#,
            r#"{"app":"x","event":"person","session":"s","window":2}"#,
            r#"{"app":"x","event":"came_to_front"}"#,
            r#"{"by":"escape","event":"stopped","sessions":["a","b"]}"#,
            r#"{"event":"locked"}"#,
        ];
        assert_eq!(heard.lock().unwrap().lines().collect::<Vec<_>>(), expected);
    }

    #[test]
    fn leaves_out_what_is_not_known() {
        let answer = StepAnswer { how: "nothing".into(), notes: vec![Note::TimeOver], ..StepAnswer::default() };
        assert_eq!(value(answer).to_string(), r#"{"changed":false,"how":"nothing","notes":["time_over"]}"#);
        let info = AppInfo { id: "a".into(), name: "A".into(), ..AppInfo::default() };
        assert!(!value(info).as_object().unwrap().contains_key("pid"));
        assert_eq!(value(MacCheck { accessibility: true, ..MacCheck::default() }).to_string(), r#"{"accessibility":true,"recording":false}"#);
    }

    #[test]
    fn notes_are_in_the_order_of_their_names() {
        let mut notes = vec![Note::WindowClosed, Note::TimeOver, Note::SystemDrag, Note::Raised, Note::LooksDifferent, Note::Disabled, Note::ChangedByApp, Note::CameToFront, Note::AppClosed];
        notes.sort();
        let names: Vec<String> = notes.iter().map(|note| value(note).to_string()).collect();
        let mut sorted = names.clone();
        sorted.sort();
        assert_eq!(names, sorted);
    }
}
