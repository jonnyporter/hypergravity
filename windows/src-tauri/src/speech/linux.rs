//! Linux has no recognizer of its own.

use super::{ClipEvent, Hearing, SpeechEvent, SpeechSupport, Trouble};

pub fn support() -> SpeechSupport {
    SpeechSupport {
        is_there: false,
        languages: Vec::new(),
        note: Some("Linux has no speech recognition that stays on this computer.".to_string()),
    }
}

pub struct Listener;

impl Listener {
    pub fn start(
        _language: String,
        _words: Vec<String>,
        tell: impl Fn(SpeechEvent) -> bool + Send + 'static,
    ) -> Result<Self, String> {
        tell(SpeechEvent::Error { reason: Trouble::Unavailable });
        Ok(Self)
    }
}

impl Hearing for Listener {}

pub struct Recorder;

impl Recorder {
    pub fn start(tell: impl Fn(ClipEvent) -> bool + Send + 'static) -> Result<Self, String> {
        tell(ClipEvent::Error { reason: Trouble::Unavailable });
        Ok(Self)
    }
}

impl Hearing for Recorder {}
