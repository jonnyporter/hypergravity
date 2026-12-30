//! Hears what the person says, on this computer alone. `windows.rs` does it with the recognizer
//! that comes with Windows, and no sound or word goes anywhere but to the page that asked.

#[cfg(not(windows))]
mod linux;
#[cfg(not(windows))]
use linux as system;
#[cfg(windows)]
mod clip;
#[cfg(windows)]
mod windows;
#[cfg(windows)]
mod system {
    pub use super::clip::Recorder;
    pub use super::windows::{support, Listener};
}

use crate::require_trusted;
use serde::Serialize;
use std::sync::Mutex;
use tauri::ipc::Channel;
use tauri::{State, WebviewWindow};

const MOST_WORDS: usize = 100;
const LONGEST_WORD: usize = 64;

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SpeechSupport {
    pub is_there: bool,
    /// Such as `en-US`.
    pub languages: Vec<String>,
    pub note: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(not(windows), allow(dead_code))]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum SpeechEvent {
    /// The microphone is open.
    Ready,
    /// A new hypothesis takes the place of the one before. The final one ends the segment, and is
    /// empty when what sounded like words was none.
    Segment {
        words: String,
        #[serde(rename = "final")]
        is_final: bool,
    },
    /// How loud the microphone is, from 0 to 1, about 20 times a second.
    Level { rms: f32 },
    /// Nothing comes after this one, nor after an error.
    Ended,
    Error { reason: Trouble },
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
#[cfg_attr(not(windows), allow(dead_code))]
#[serde(rename_all = "camelCase")]
pub enum Trouble {
    NotAllowed,
    NoMicrophone,
    MissingLanguage,
    Unavailable,
}

/// What comes of recording. The clip ends it, also when nobody stopped it, and so does an error.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(not(windows), allow(dead_code))]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum ClipEvent {
    /// The microphone is open.
    Ready,
    /// An `.m4a` in base64, and its size without that.
    Clip { data: String, seconds: f64, size: usize },
    Error { reason: Trouble },
}

/// Has the microphone until it is dropped.
trait Hearing: Send {
    fn finish_segment(&self) {}
}

/// The one listener of the whole app.
#[derive(Default)]
pub struct SpeechState(Mutex<Listeners>);

#[derive(Default)]
struct Listeners {
    last_id: u32,
    current: Option<Listening>,
}

struct Listening {
    id: u32,
    window: String,
    listener: Box<dyn Hearing>,
}

impl SpeechState {
    /// Whoever had the microphone gives it up first.
    fn open<T: Hearing + 'static>(&self, window: &WebviewWindow, start: impl FnOnce() -> Result<T, String>) -> Result<u32, String> {
        let mut listeners = self.0.lock().unwrap();
        listeners.current.take();
        listeners.last_id += 1;
        let id = listeners.last_id;
        listeners.current = Some(Listening { id, window: window.label().to_string(), listener: Box::new(start()?) });
        Ok(id)
    }

    /// Ends the listening of a window that closes or loads another page.
    pub fn close_owner(&self, window: &str) {
        self.0.lock().unwrap().current.take_if(|current| current.window == window);
    }

    pub fn release(&self) {
        self.0.lock().unwrap().current.take();
    }
}

/// Names go into a grammar, so they are only what a person can say.
fn sayable(words: Vec<String>) -> Vec<String> {
    let mut names: Vec<String> = words
        .iter()
        .map(|name| name.split(|c: char| !c.is_alphanumeric() && c != '\'').filter(|part| !part.is_empty()).collect::<Vec<_>>().join(" "))
        .filter(|name| !name.is_empty() && name.chars().count() <= LONGEST_WORD)
        .collect();
    let mut seen = std::collections::HashSet::new();
    names.retain(|name| seen.insert(name.to_lowercase()));
    names.truncate(MOST_WORDS);
    names
}

#[tauri::command]
pub async fn speech_support(window: WebviewWindow) -> Result<SpeechSupport, String> {
    require_trusted(&window)?;
    tauri::async_runtime::spawn_blocking(system::support).await.map_err(|_| "That did not finish.".to_string())
}

/// Opens the microphone. Who listened before hears `ended`.
#[tauri::command]
pub fn speech_start(
    window: WebviewWindow,
    language: String,
    words: Vec<String>,
    on_event: Channel<SpeechEvent>,
    state: State<'_, SpeechState>,
) -> Result<u32, String> {
    require_trusted(&window)?;
    state.open(&window, || system::Listener::start(language, sayable(words), move |event| on_event.send(event).is_ok()))
}

/// Records what is said. `speech_stop` ends it.
#[tauri::command]
pub fn clip_start(window: WebviewWindow, on_event: Channel<ClipEvent>, state: State<'_, SpeechState>) -> Result<u32, String> {
    require_trusted(&window)?;
    state.open(&window, || system::Recorder::start(move |event| on_event.send(event).is_ok()))
}

/// The caller took the words heard so far. Their final form may still come, then a new segment.
#[tauri::command]
pub fn speech_finish_segment(window: WebviewWindow, id: u32, state: State<'_, SpeechState>) -> Result<(), String> {
    require_trusted(&window)?;
    if let Some(current) = state.0.lock().unwrap().current.as_ref().filter(|current| current.id == id) {
        current.listener.finish_segment();
    }
    Ok(())
}

/// Closes the microphone at once. The last words still come, then `ended`.
#[tauri::command]
pub fn speech_stop(window: WebviewWindow, id: u32, state: State<'_, SpeechState>) -> Result<(), String> {
    require_trusted(&window)?;
    state.0.lock().unwrap().current.take_if(|current| current.id == id);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn events_have_the_shape_the_page_reads() {
        let json = |event| serde_json::to_string(&event).unwrap();
        assert_eq!(json(SpeechEvent::Ready), r#"{"kind":"ready"}"#);
        assert_eq!(
            json(SpeechEvent::Segment { words: "open notes".into(), is_final: true }),
            r#"{"kind":"segment","words":"open notes","final":true}"#
        );
        assert_eq!(json(SpeechEvent::Level { rms: 0.5 }), r#"{"kind":"level","rms":0.5}"#);
        assert_eq!(json(SpeechEvent::Error { reason: Trouble::NoMicrophone }), r#"{"kind":"error","reason":"noMicrophone"}"#);
        assert_eq!(
            serde_json::to_string(&ClipEvent::Clip { data: "AAAA".into(), seconds: 1.5, size: 3 }).unwrap(),
            r#"{"kind":"clip","data":"AAAA","seconds":1.5,"size":3}"#
        );
        let support = SpeechSupport { is_there: true, languages: vec!["en-US".into()], note: None };
        assert_eq!(serde_json::to_string(&support).unwrap(), r#"{"isThere":true,"languages":["en-US"],"note":null}"#);
    }

    #[test]
    fn only_names_that_can_be_said_are_passed_on() {
        let names = ["Claude Duet", "claude  duet", "web-app", "  ", "…", "O'Connor"].map(String::from).to_vec();
        assert_eq!(sayable(names), ["Claude Duet", "web app", "O'Connor"]);
        assert_eq!(sayable(vec!["x".repeat(65)]).len(), 0);
        assert_eq!(sayable((0..300).map(|n| format!("name {n}")).collect()).len(), MOST_WORDS);
    }
}
