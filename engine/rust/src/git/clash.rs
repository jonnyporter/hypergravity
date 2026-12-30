//! The places in which Git cannot decide between two sides.

use super::radar::RadarScratch;
use super::Worktree;
use crate::error::{Error, Result};
use crate::runner::git;
use crate::task;
use serde::Serialize;
use std::collections::BTreeSet;
use std::path::Path;

/// Lines around a place that both sides have.
const AROUND: usize = 3;

#[derive(Debug, Default, Clone, Serialize)]
pub struct ClashDetail {
    pub places: Vec<Place>,
    /// Files that clash as a whole, for example because one side deleted them.
    pub whole_files: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Place {
    pub id: usize,
    pub path: String,
    /// Up to three lines that both sides have, just before the clash.
    pub before: Vec<String>,
    /// What both sides started from.
    pub base: Vec<String>,
    pub first: Vec<String>,
    pub second: Vec<String>,
    pub after: Vec<String>,
    /// Line number of the first line in `before`, in the file of each side. Nothing when it cannot be told.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub first_start: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub second_start: Option<usize>,
}

/// What a folder is held against.
pub enum Side {
    Folder(Worktree),
    Commit(String),
}

/// A clash of whole folders can leave no file with two sides behind. Git still names the paths in its messages, which come
/// after an empty field.
pub fn conflict_paths(output: &[u8]) -> Vec<String> {
    let fields: Vec<String> = output.split(|byte| *byte == 0).skip(1).map(|field| String::from_utf8_lossy(field).into_owned()).collect();
    let end = fields.iter().position(String::is_empty).unwrap_or(fields.len());
    let mut paths: BTreeSet<&String> = fields[..end].iter().collect();
    let mut messages = fields.get(end + 1..).unwrap_or_default();
    while let Some(count) = messages.first().and_then(|field| field.parse::<usize>().ok()).filter(|count| count + 3 <= messages.len()) {
        if messages[count + 1].starts_with("CONFLICT") {
            paths.extend(&messages[1..=count]);
        }
        messages = &messages[count + 3..];
    }
    paths.into_iter().cloned().collect()
}

/// Joins two sides in a scratch folder. Files that are not saved or not committed count. Nothing when Git could not try it.
pub fn clash_detail(worktree: &Worktree, other: &Side) -> Result<Option<ClashDetail>> {
    let Ok(scratch) = RadarScratch::new(&worktree.common_dir) else { return Ok(None) };
    let second = || match other {
        Side::Folder(other) if other.common_dir != worktree.common_dir => Err(Error::InvalidPath(format!("{} belongs to another repository", other.root))),
        Side::Folder(other) => Ok(scratch.commit(other)),
        Side::Commit(name) => {
            let unknown = || Error::InvalidPath(format!("{name} is not a branch or commit"));
            if name.is_empty() || name.starts_with('-') {
                return Err(unknown());
            }
            let found = git(worktree.folder(), &["rev-parse", "--verify", "-q", &format!("{name}^{{commit}}")]).limit(8.0).stoppable().go()?;
            if found.succeeded() { Ok(Some(found.line())) } else { Err(unknown()) }
        }
    };
    let (first, second) = task::both(|| scratch.commit(worktree), second);
    let Some(first) = first else { return Ok(None) };
    let Some(second) = second? else { return Ok(None) };
    Ok(between(&first, &second, worktree.folder(), &scratch.vars()))
}

/// The same for two commits, which may be snapshots that only the scratch folder has.
pub fn between(first: &str, second: &str, folder: &Path, vars: &[(String, String)]) -> Option<ClashDetail> {
    let args = [
        "-c", "merge.conflictStyle=zdiff3", "merge-tree", "--write-tree", "--name-only", "-z", "--messages", "--allow-unrelated-histories", first, second,
    ];
    let merge = git(folder, &args).with(vars).stoppable().go().ok()?;
    if merge.succeeded() {
        return Some(ClashDetail::default());
    }
    if merge.code != 1 || merge.is_timed_out {
        return None;
    }
    let tree = String::from_utf8_lossy(merge.stdout.split(|byte| *byte == 0).next().unwrap_or_default()).into_owned();
    let mut detail = ClashDetail::default();
    let paths = conflict_paths(&merge.stdout);
    let names: Vec<String> = paths.iter().flat_map(|path| [&tree, first, second].map(|commit| format!("{commit}:{path}"))).collect();
    let texts = task::side_by_side(&names, 6, |name| match git(folder, &["cat-file", "blob", name]).with(vars).stoppable().go() {
        Ok(output) if output.succeeded() => lines(&output.stdout),
        _ => vec![String::new()],
    });
    for (path, texts) in paths.into_iter().zip(texts.chunks_exact(3)) {
        let found = clashes(&texts[0], &path, detail.places.len(), (first, second), (&texts[1], &texts[2]));
        if found.is_empty() {
            detail.whole_files.push(path);
        } else {
            detail.places.extend(found);
        }
    }
    Some(detail)
}

pub fn lines(text: &[u8]) -> Vec<String> {
    text.split(|byte| *byte == b'\n').map(|line| String::from_utf8_lossy(line.strip_suffix(b"\r").unwrap_or(line)).into_owned()).collect()
}

/// Reads the places between the marks of Git. They have the names of the commits in them, so text that only looks like a
/// mark is left alone.
fn clashes(lines: &[String], path: &str, first_id: usize, commits: (&str, &str), files: (&[String], &[String])) -> Vec<Place> {
    let (open, close) = (format!("<<<<<<< {}", commits.0), format!(">>>>>>> {}", commits.1));
    let mut places = Vec::new();
    let mut shared: Vec<&String> = Vec::new();
    let mut index = 0;
    while index < lines.len() {
        let ends = lines[index].starts_with(&open).then(|| {
            let middle = index + lines[index..].iter().position(|line| line == "=======")?;
            let end = middle + lines[middle..].iter().position(|line| line.starts_with(&close))?;
            Some((middle, end))
        });
        let Some((middle, end)) = ends.flatten() else {
            shared.push(&lines[index]);
            index += 1;
            continue;
        };
        let before: Vec<String> = shared[shared.len().saturating_sub(AROUND)..].iter().map(|line| line.to_string()).collect();
        // What both started from stands between the first side and the middle.
        let start = lines[index..middle].iter().rposition(|line| line.starts_with("||||||| ")).map(|place| index + place);
        let first = lines[index + 1..start.unwrap_or(middle)].to_vec();
        let base = start.map_or(vec![], |start| lines[start + 1..middle].to_vec());
        let second = lines[middle + 1..end].to_vec();
        let mut after: Vec<String> = lines[end + 1..].iter().take(AROUND).take_while(|line| !line.starts_with(&open)).cloned().collect();
        // The empty piece behind the last line break is not a line.
        if end + 1 + after.len() == lines.len() && after.last().is_some_and(String::is_empty) {
            after.pop();
        }
        let (before, after, starts) = surroundings(before, after, (&first, &second), files, index);
        places.push(Place {
            id: first_id + places.len(),
            path: path.to_string(),
            before,
            base,
            first,
            second,
            after,
            first_start: starts.map(|starts| starts.0),
            second_start: starts.map(|starts| starts.1),
        });
        shared.clear();
        index = end + 1;
    }
    places
}

type Surroundings = (Vec<String>, Vec<String>, Option<(usize, usize)>);

/// The joined file also has lines that only one side added, and its line numbers fit neither side. So only those neighbors
/// stay that both files really have, and the numbers come from each side's own file.
fn surroundings(before: Vec<String>, after: Vec<String>, sides: (&[String], &[String]), files: (&[String], &[String]), guess: usize) -> Surroundings {
    let start = |wanted: Vec<String>, file: &[String]| {
        let places = file.windows(wanted.len().max(1)).enumerate().filter(|(_, part)| !wanted.is_empty() && *part == wanted.as_slice());
        places.min_by_key(|(place, _)| place.abs_diff(guess)).map(|(place, _)| place + 1)
    };
    let mut choices: Vec<(usize, usize)> = (0..=before.len()).flat_map(|above| (0..=after.len()).map(move |below| (above, below))).collect();
    choices.sort_by_key(|(above, below)| std::cmp::Reverse(above + below));
    for (above, below) in choices {
        let (head, tail) = (&before[before.len() - above..], &after[..below]);
        if let (Some(first), Some(second)) = (start([head, sides.0, tail].concat(), files.0), start([head, sides.1, tail].concat(), files.1)) {
            return (head.to_vec(), tail.to_vec(), Some((first, second)));
        }
    }
    (before, after, None)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_clash_of_folders_is_named_in_the_messages() {
        let output = b"tree\0a.txt\0\x001\0a.txt\0CONFLICT (contents)\0words\n\x002\0lib\0lib~x\0CONFLICT (file/directory)\0words\n\x001\0b.txt\0Auto-merging\0words\n\0";
        assert_eq!(conflict_paths(output), ["a.txt", "lib", "lib~x"]);
        assert_eq!(conflict_paths(b"tree\0a.txt\0"), ["a.txt"]);
    }
}
