//! What can go wrong, in the words that reach a person.

use std::fmt;

/// Something that a person can run into has a word for it, since the helper has the sentences.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Why {
    NoFolder,
    NoCommit,
    NoCheck,
    NotOurs,
    Outside,
    NotComparable,
    NotRunning,
    NoState,
    TreeChanged,
}

impl Why {
    pub fn word(self) -> &'static str {
        match self {
            Why::NoFolder => "no_folder",
            Why::NoCommit => "no_commit",
            Why::NoCheck => "no_check",
            Why::NotOurs => "not_ours",
            Why::Outside => "outside",
            Why::NotComparable => "not_comparable",
            Why::NotRunning => "not_running",
            Why::NoState => "no_state",
            Why::TreeChanged => "tree_changed",
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum Error {
    InvalidPath(String),
    NotARepository(String),
    CommandFailed { program: String, code: i32, words: String },
    TimedOut { program: String, seconds: f64 },
    LockPresent(String),
    SafetyCheckpoint(String),
    Verification(String),
    PatchConflict(String),
    Protected { pid: u32, reason: String },
    AnotherProcess(u32),
    NoProcess(u32),
    SignalFailed { pid: u32, code: i32 },
    Store(String),
    GateBlocked(String),
    Cancelled,
    /// The question was taken back.
    Stopped,
    Trouble { words: String, why: Option<Why> },
    Io(String),
}

pub type Result<T> = std::result::Result<T, Error>;

impl Error {
    pub fn trouble(words: impl Into<String>) -> Error {
        Error::Trouble { words: words.into(), why: None }
    }

    pub fn because(words: impl Into<String>, why: Why) -> Error {
        Error::Trouble { words: words.into(), why: Some(why) }
    }

    pub fn why(&self) -> Option<Why> {
        match self {
            Error::Trouble { why, .. } => *why,
            _ => None,
        }
    }

    pub fn is_stop(&self) -> bool {
        matches!(self, Error::Stopped | Error::Cancelled)
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::InvalidPath(path) => write!(f, "Invalid path: {path}"),
            Error::NotARepository(path) => write!(f, "Not a Git repository: {path}"),
            Error::CommandFailed { program, code, words } => match words.trim() {
                "" => write!(f, "{program} exited with code {code}."),
                words => write!(f, "{program} failed ({code}): {words}"),
            },
            Error::TimedOut { program, seconds } => write!(f, "{program} timed out after {}s.", *seconds as i64),
            Error::LockPresent(path) => {
                write!(f, "Git index lock is held by another process ({path}). Wait for the active agent to finish and retry.")
            }
            Error::SafetyCheckpoint(detail) => {
                write!(f, "Safety checkpoint failed. Restore aborted without modifying files: {detail}")
            }
            Error::Verification(detail) => write!(f, "Restore verification failed: {detail}"),
            Error::PatchConflict(detail) => write!(f, "Patch could not be applied cleanly: {detail}"),
            Error::Protected { pid, reason } => write!(f, "Blocked signal to protected PID {pid}: {reason}"),
            Error::AnotherProcess(pid) => write!(f, "Process identity for PID {pid} changed before signaling. Signal aborted."),
            Error::NoProcess(pid) => write!(f, "Process PID {pid} is no longer running."),
            Error::SignalFailed { pid, code } => write!(f, "Failed to signal PID {pid} (errno {code})."),
            Error::Store(detail) => write!(f, "Local storage error: {detail}"),
            Error::GateBlocked(detail) => write!(f, "Gate blocked: {detail}"),
            Error::Cancelled => write!(f, "Operation cancelled."),
            Error::Stopped => write!(f, "Stopped."),
            Error::Trouble { words, .. } => write!(f, "{words}"),
            Error::Io(words) => write!(f, "{words}"),
        }
    }
}

impl std::error::Error for Error {}

impl From<std::io::Error> for Error {
    fn from(error: std::io::Error) -> Error {
        Error::Io(error.to_string())
    }
}
