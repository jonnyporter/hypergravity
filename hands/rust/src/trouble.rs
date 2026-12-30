//! Why something was not done.

use serde::Serialize;

/// The helper goes by `why`, the text is for the record.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Trouble {
    pub text: String,
    pub why: Why,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Why {
    /// The system has not allowed it yet.
    NoPermission,
    /// The screen is locked, or another person is signed in.
    Locked,
    /// Somebody ended the work. It goes on only after `go_on`.
    Stopped,
    /// The person works in this window right now.
    Person,
    /// No yes was given for this app.
    NotAllowed,
    /// This app or this part of it is never offered.
    Never,
    NoApp,
    NoWindow,
    /// The thing with this number is not there any more.
    Gone,
    /// The thing is there, but it is not what it was when somebody decided about it.
    Changed,
    /// A password or the like. The person fills it in.
    Secret,
    /// The thing cannot do this.
    NotPossible,
    /// The app does not answer.
    Busy,
    /// A password is being typed somewhere, so the system keeps all keys to itself.
    SecureInput,
    /// The question makes no sense.
    Unclear,
}

impl Trouble {
    pub fn new(why: Why, text: impl Into<String>) -> Self {
        Trouble { why, text: text.into() }
    }

    pub fn unclear(text: impl Into<String>) -> Self {
        Trouble::new(Why::Unclear, text)
    }

    pub fn impossible(text: impl Into<String>) -> Self {
        Trouble::new(Why::NotPossible, text)
    }

    pub fn secret() -> Self {
        Trouble::new(Why::Secret, "Passwords are for the person.")
    }
}

impl std::fmt::Display for Trouble {
    fn fmt(&self, to: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(to, "{:?}: {}", self.why, self.text)
    }
}

impl std::error::Error for Trouble {}

pub type Outcome<T> = Result<T, Trouble>;
