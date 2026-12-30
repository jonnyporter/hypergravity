//! Saved states of a folder, and the way back to them.

use super::question::{needed, Question};
use super::{answer, Answer, Core};
use crate::checkpoints::{ChangeKind, Checkpoints, RestoreError};
use crate::date::Date;
use crate::error::{Error, Result, Why};
use crate::git::{read_folder, Worktree};
use crate::store::{Checkpoint, IgnoredCopy, Trigger};
use serde::Serialize;
use serde_json::json;
use std::path::Path;

#[derive(Serialize)]
struct SavedState {
    id: String,
    title: String,
    kind: &'static str,
    at: Date,
    branch: String,
    /// The mark for its content, the same as in `facts`.
    tree: String,
    files: usize,
    ignored: Vec<String>,
}

impl From<&Checkpoint> for SavedState {
    fn from(state: &Checkpoint) -> SavedState {
        SavedState {
            id: state.id.clone(),
            title: state.label.clone(),
            kind: match state.trigger {
                Trigger::Manual => "by_hand",
                // Made before something was put back, so that this can be undone.
                Trigger::PreRestore | Trigger::PreRevert | Trigger::PreGate => "before",
                Trigger::Hook | Trigger::Quiet => "by_itself",
            },
            at: state.created_at,
            branch: state.branch_name.clone(),
            tree: state.tree.clone(),
            files: state.changed_file_count,
            ignored: chosen(state).map(|copy| copy.relative_path.clone()).collect(),
        }
    }
}

/// The ignored files that somebody wanted to keep, without those that were only in the way.
fn chosen(state: &Checkpoint) -> impl Iterator<Item = &IgnoredCopy> {
    state.ignored_clones.iter().filter(|copy| !copy.is_displaced())
}

pub fn saved(core: &Core, question: &Question) -> Result<Answer> {
    let folder = read_folder(question.place()?)?.worktree;
    let states = Checkpoints { store: &core.store }.list(&folder.id, Some(200))?;
    answer(&json!({"states": states.iter().map(SavedState::from).collect::<Vec<_>>()}))
}

pub fn save(core: &Core, question: &Question) -> Result<Answer> {
    let folder = read_folder(question.place()?)?.worktree;
    let ignored = question.ignored.clone().unwrap_or_default();
    let state = Checkpoints { store: &core.store }.capture(&folder, Trigger::Manual, question.label.as_deref(), &ignored)?;
    answer(&SavedState::from(&state))
}

pub fn look_back(core: &Core, question: &Question) -> Result<Answer> {
    let (folder, state) = saved_state(core, question)?;
    let preview = Checkpoints { store: &core.store }.preview(&folder, &state, question.files.as_deref())?;
    let (available, missing): (Vec<&IgnoredCopy>, Vec<&IgnoredCopy>) =
        chosen(&state).partition(|copy| copy.was_absent == Some(true) || Path::new(&copy.vault_path).exists());
    let names = |copies: Vec<&IgnoredCopy>| copies.into_iter().map(|copy| copy.relative_path.clone()).collect::<Vec<_>>();
    let changes: Vec<_> = preview
        .changes
        .iter()
        .map(|(path, kind)| {
            let kind = match kind {
                ChangeKind::Modify => "changed",
                ChangeKind::Create => "created",
                ChangeKind::Quarantine => "removed",
            };
            json!({"path": path, "kind": kind})
        })
        .collect();
    // There may be other commits now. They stay, only the files change.
    answer(&json!({
        "ignored": names(available), "missing": names(missing), "changes": changes, "branch_moved": preview.is_head_moved, "tree": preview.live_tree,
    }))
}

pub fn go_back(core: &Core, question: &Question) -> Result<Answer> {
    let (folder, state) = saved_state(core, question)?;
    let checkpoints = Checkpoints { store: &core.store };
    let result = checkpoints.restore(&folder, &state, question.files.as_deref(), question.is_undo == Some(true), question.tree.as_deref());
    let result = result.map_err(|error| match error {
        RestoreError::Changed => Error::because("Files changed after review.", Why::TreeChanged),
        RestoreError::Other(error) => error,
    })?;
    let mut said = json!({"files": result.restored, "moved_aside": result.quarantined, "before": SavedState::from(&result.safety)});
    if let Some(folder) = result.quarantine {
        said["moved_to"] = folder.into();
    }
    answer(&said)
}

fn saved_state(core: &Core, question: &Question) -> Result<(Worktree, Checkpoint)> {
    let folder = read_folder(question.place()?)?.worktree;
    let id = needed(question.state.as_deref(), "a saved state")?;
    let states = Checkpoints { store: &core.store }.list(&folder.id, None)?;
    match states.into_iter().find(|state| state.id == id) {
        Some(state) => Ok((folder, state)),
        None => Err(Error::because("There is no such saved state.", Why::NoState)),
    }
}
