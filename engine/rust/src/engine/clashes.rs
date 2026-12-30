//! What changed in a folder, and where two of them change the same.

use super::question::{existing, needed, Question};
use super::{answer, Answer};
use crate::date::Date;
use crate::error::{Error, Result, Why};
use crate::git::clash::{clash_detail, Side};
use crate::git::radar::{overlaps, Severity};
use crate::git::touched::touched_files;
use crate::git::{read_folder, Worktree};
use crate::path;
use crate::task;
use serde::Serialize;
use serde_json::json;
use std::collections::BTreeSet;

pub fn touched(question: &Question) -> Result<Answer> {
    let path = question.place()?;
    let time = question.since.map(|since| (Date(since), question.until.map(|until| Date(until.max(since)))));
    match touched_files(path, time, question.from.as_deref()) {
        Ok(found) => {
            let mut said = json!({
                "is_repo": true, "root": path::real(&found.root), "files": found.files, "committed": found.committed, "gone": found.gone,
            });
            if let Some(tip) = found.tip {
                said["tip"] = tip.into();
            }
            answer(&said)
        }
        Err(Error::NotARepository(_)) => answer(&json!({"is_repo": false})),
        Err(error) => Err(error),
    }
}

#[derive(Serialize)]
struct Clash {
    id: String,
    a: String,
    b: String,
    files: Vec<String>,
    kind: &'static str,
    /// Files that both changed as well, in other lines.
    same_files: Vec<String>,
}

pub fn clashes(question: &Question) -> Result<Answer> {
    let paths: Vec<&String> = question.paths.iter().flatten().collect();
    // One that is gone, or not under Git, cannot clash.
    let readings = task::side_by_side(&paths, 4, |path| read_folder(path).ok());
    let mut asked: Vec<(String, &String)> = Vec::new();
    let mut repositories: Vec<Vec<(Worktree, BTreeSet<String>)>> = Vec::new();
    for (path, reading) in paths.into_iter().zip(readings) {
        let Some(reading) = reading.filter(|reading| !asked.iter().any(|(id, _)| *id == reading.worktree.id)) else { continue };
        asked.push((reading.worktree.id.clone(), path));
        // In the middle of a merge the files belong to nobody yet.
        let open = if reading.merging.is_empty() { reading.open_paths } else { BTreeSet::new() };
        match repositories.iter_mut().find(|folders| folders[0].0.common_dir == reading.worktree.common_dir) {
            Some(folders) => folders.push((reading.worktree, open)),
            None => repositories.push(vec![(reading.worktree, open)]),
        }
    }
    let changed: Option<BTreeSet<String>> =
        question.changed.as_ref().map(|changed| asked.iter().filter(|(_, path)| changed.contains(path)).map(|(id, _)| id.clone()).collect());
    let mut found: Vec<_> = task::side_by_side(&repositories, 2, |folders| overlaps(folders, changed.as_ref())).into_iter().flatten().collect();
    task::check()?;
    found.sort_by_key(|overlap| std::cmp::Reverse((overlap.severity, overlap.paths.len())));
    let name = |id: &str| asked.iter().find(|(known, _)| known == id).map(|(_, path)| path.to_string()).unwrap_or_default();
    let clashes: Vec<Clash> = found
        .into_iter()
        .map(|overlap| {
            let (a, b) = (name(&overlap.first), name(&overlap.second));
            let kind = if overlap.severity == Severity::Conflict { "lines" } else { "same_file" };
            Clash { id: format!("{a}|{b}"), a, b, files: overlap.paths, kind, same_files: overlap.joinable }
        })
        .collect();
    answer(&json!({"clashes": clashes}))
}

pub fn clash(question: &Question) -> Result<Answer> {
    let place = question.place()?;
    let side = || -> Result<Side> {
        let other = needed(question.other.as_deref(), "something to compare with")?;
        Ok(if path::is_absolute(other) { Side::Folder(read_folder(existing(other)?)?.worktree) } else { Side::Commit(other.to_string()) })
    };
    let (folder, side) = task::both(|| read_folder(place), side);
    match clash_detail(&folder?.worktree, &side?)? {
        Some(detail) => answer(&detail),
        None => Err(Error::because("Git could not compare the two.", Why::NotComparable)),
    }
}
