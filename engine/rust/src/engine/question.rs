//! One line from the helper. What a question needs depends on `do`.

use crate::error::{Error, Result, Why};
use crate::path;
use serde::{Deserialize, Deserializer};
use std::path::Path;

#[derive(Debug, Default, Deserialize)]
#[serde(default)]
pub struct Question {
    pub id: Option<i64>,
    #[serde(rename = "do")]
    pub verb: Option<String>,
    pub path: Option<String>,
    pub paths: Option<Vec<String>>,
    /// Those of `paths` that are different since the last time.
    pub changed: Option<Vec<String>>,
    pub target: Option<String>,
    pub from: Option<String>,
    pub tip: Option<String>,
    pub files: Option<Vec<String>>,
    pub ignored: Option<Vec<String>>,
    /// A folder or a branch to compare with.
    pub other: Option<String>,
    pub piece: Option<String>,
    pub check: Option<String>,
    pub name: Option<String>,
    pub command: Option<String>,
    /// Below the root of the repository.
    pub folder: Option<String>,
    /// Rules that only a Mac knows how to follow.
    pub sandbox: Option<String>,
    /// The mark of the content that somebody looked at.
    pub tree: Option<String>,
    pub state: Option<String>,
    pub label: Option<String>,
    /// Scoped undo of a restore: skips requiring every selected path to still exist.
    pub is_undo: Option<bool>,
    /// Seconds since 1970, for what happened between two moments.
    pub since: Option<f64>,
    pub until: Option<f64>,
    pub pid: Option<i32>,
    pub started_at: Option<String>,
    pub force: Option<bool>,
    /// How long it may take at most. What was found until then is the answer.
    pub seconds: Option<f64>,
    /// One change in a file.
    pub file: Option<String>,
    pub part: Option<String>,
    pub part_id: Option<String>,
    /// `null` stands for a file that is gone, which is something else than no answer.
    #[serde(deserialize_with = "said")]
    pub expected_hash: Option<Option<String>>,
}

fn said<'de, D: Deserializer<'de>>(value: D) -> std::result::Result<Option<Option<String>>, D::Error> {
    Option::deserialize(value).map(Some)
}

impl Question {
    /// The folder that was asked about, if it is still there.
    pub fn place(&self) -> Result<&str> {
        match self.path.as_deref() {
            Some(path) if path::is_absolute(path) => existing(path),
            _ => Err(Error::trouble("This question needs a folder.")),
        }
    }
}

pub fn existing(path: &str) -> Result<&str> {
    if Path::new(path).is_dir() { Ok(path) } else { Err(Error::because("The folder is not there any more.", Why::NoFolder)) }
}

pub fn needed<'a>(value: Option<&'a str>, what: &str) -> Result<&'a str> {
    value.filter(|value| !value.is_empty()).ok_or_else(|| Error::trouble(format!("This question needs {what}.")))
}
