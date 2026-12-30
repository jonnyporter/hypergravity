//! The files that a stretch of work changed, and two stretches as one.

use super::model::{ChangedFile, FileKind};
use super::reader::{Found, RawChange, Reader};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet, VecDeque};

fn file(path: &str, old_path: Option<&str>, kind: FileKind, counts: (Option<usize>, Option<usize>), is_committed: bool) -> ChangedFile {
    ChangedFile { path: path.to_string(), old_path: old_path.map(str::to_string), kind, added: counts.0, removed: counts.1, is_committed }
}

/// Lines added and removed, by path. Nothing for files that are not text.
fn counts(output: &[u8]) -> HashMap<String, (Option<usize>, Option<usize>)> {
    let fields: Vec<String> = output.split(|byte| *byte == 0).map(|field| String::from_utf8_lossy(field).into_owned()).collect();
    let mut result = HashMap::new();
    let mut index = 0;
    while index < fields.len() {
        // <added>\t<removed>\t<path>, and for a renamed file the path is empty and both names follow.
        let [added, removed, path] = fields[index].splitn(3, '\t').collect::<Vec<_>>()[..] else {
            index += 1;
            continue;
        };
        let is_pair = path.is_empty() && index + 2 < fields.len();
        let path = if is_pair { &fields[index + 2] } else { path };
        result.insert(path.to_string(), (added.parse().ok(), removed.parse().ok()));
        index += if is_pair { 3 } else { 1 };
    }
    result
}

pub fn changed_files(git: &Reader, base: &str, tree: &str, open_paths: &BTreeSet<String>, is_merging: bool) -> Found<Vec<ChangedFile>> {
    let told = git.data(&["diff-tree", "-r", "-B", "-M", "-z", "--raw", "--numstat", base, tree])?;
    let (raw, stat) = told.split_at(RawChange::end_of_list(&told));
    let (parsed, counts) = (RawChange::parse(raw), counts(stat));
    let is_open = |path: &str| open_paths.contains(path);
    let files = parsed.iter().map(|change| {
        let kind = if change.is_added() {
            FileKind::Added
        } else if change.is_deleted() {
            FileKind::Deleted
        } else if change.is_renamed() {
            FileKind::Renamed
        } else {
            FileKind::Changed
        };
        let is_open = is_open(&change.path) || change.old_path.as_deref().is_some_and(is_open);
        file(&change.path, change.old_path.as_deref(), kind, counts.get(&change.path).copied().unwrap_or_default(), !is_open)
    });
    let mut result = with_small_renames(&parsed, files.collect(), is_open);
    // A file can be back at the text it started from, and still be open because a commit in between says otherwise. In a
    // merge it is one that came from the other side.
    if !is_merging {
        let known: HashSet<&String> = result.iter().flat_map(|file| std::iter::once(&file.path).chain(&file.old_path)).collect();
        let others: Vec<ChangedFile> =
            open_paths.iter().filter(|path| !known.contains(path)).map(|path| file(path, None, FileKind::Changed, (Some(0), Some(0)), false)).collect();
        result.extend(others);
    }
    result.sort_by(|one, other| one.path.cmp(&other.path));
    Ok(result)
}

/// Git's -B skips files under 400 bytes, so moving a small file and placing another file at its path stays M + A (or
/// D + M + A).
fn with_small_renames(parsed: &[RawChange], mut result: Vec<ChangedFile>, is_open: impl Fn(&str) -> bool) -> Vec<ChangedFile> {
    let mut added: HashMap<&str, VecDeque<(usize, usize)>> = HashMap::new();
    let mut deleted: HashMap<&str, VecDeque<usize>> = HashMap::new();
    let mut modified: Vec<usize> = Vec::new();
    for (index, change) in parsed.iter().enumerate().filter(|(_, change)| !change.is_submodule()) {
        if change.is_added() {
            if let Some(lines) = result[index].added.filter(|lines| *lines > 0) {
                added.entry(&change.new_oid).or_default().push_back((index, lines));
            }
        } else if change.is_deleted() {
            deleted.entry(&change.old_oid).or_default().push_back(index);
        } else if !change.is_renamed() && change.old_oid != change.new_oid {
            modified.push(index);
        }
    }
    let renamed = |path: &str, old: &str| file(path, Some(old), FileKind::Renamed, (Some(0), Some(0)), !(is_open(path) || is_open(old)));
    let mut replaced: Vec<usize> = Vec::new();
    loop {
        let before = modified.len();
        modified.retain(|index| {
            let change = &parsed[*index];
            let (Some(removed), Some(candidates)) = (result[*index].removed, added.get_mut(change.old_oid.as_str())) else { return true };
            let Some((there, _)) = candidates.front().copied().filter(|(_, lines)| removed * 2 >= *lines) else { return true };
            candidates.pop_front();
            result[there] = renamed(&result[there].path, &change.path);
            let lines = result[*index].added;
            result[*index] = file(&change.path, None, FileKind::Added, (lines, Some(0)), !is_open(&change.path));
            if let Some(lines) = lines.filter(|lines| *lines > 0) {
                added.entry(&change.new_oid).or_default().push_back((*index, lines));
            }
            replaced.push(*index);
            false
        });
        if modified.len() == before {
            break;
        }
    }
    let mut dropped: HashSet<usize> = HashSet::new();
    for index in replaced {
        if result[index].kind != FileKind::Added {
            continue;
        }
        let Some(there) = deleted.get_mut(parsed[index].new_oid.as_str()).and_then(VecDeque::pop_front) else { continue };
        result[index] = renamed(&result[index].path, &parsed[there].path);
        dropped.insert(there);
    }
    result.into_iter().enumerate().filter(|(index, _)| !dropped.contains(index)).map(|(_, file)| file).collect()
}

/// All names that a file had in the course of the work.
pub type Chains = HashMap<String, BTreeSet<String>>;

pub fn chain_of(file: &ChangedFile) -> BTreeSet<String> {
    std::iter::once(&file.path).chain(&file.old_path).cloned().collect()
}

fn sum(first: Option<usize>, second: Option<usize>) -> Option<usize> {
    if first.is_none() && second.is_none() { None } else { Some(first.unwrap_or(0) + second.unwrap_or(0)) }
}

#[derive(Default)]
struct Joined {
    files: BTreeMap<String, ChangedFile>,
    chains: Chains,
}

impl Joined {
    fn put(&mut self, entry: ChangedFile, chain: BTreeSet<String>, is_newer: bool, is_held: bool) {
        self.chains.entry(entry.path.clone()).or_default().extend(chain);
        let Some(existing) = self.files.get(&entry.path) else {
            self.files.insert(entry.path.clone(), entry);
            return;
        };
        let (added, removed) = (sum(existing.added, entry.added), sum(existing.removed, entry.removed));
        let is_committed = existing.is_committed && entry.is_committed;
        let combined = match (existing.kind, entry.kind) {
            (FileKind::Deleted, FileKind::Added) | (FileKind::Added, FileKind::Deleted) => {
                ChangedFile { path: entry.path.clone(), kind: FileKind::Changed, old_path: None, added, removed, is_committed }
            }
            (FileKind::Deleted, FileKind::Renamed) => ChangedFile { added, removed, is_committed, ..entry },
            (FileKind::Renamed, FileKind::Deleted) => ChangedFile { added, removed, is_committed, ..existing.clone() },
            // Count the earlier range before subtracting what the target lacked. A file edited before take-in can be an
            // addition after a deletion.
            _ if is_held && !is_newer => ChangedFile { added, removed, ..existing.clone() },
            _ if is_newer => entry,
            _ => return,
        };
        self.files.insert(combined.path.clone(), combined);
    }
}

/// Two stretches of the same work as one, by file.
pub fn joined(newer: Vec<ChangedFile>, older: Vec<ChangedFile>, is_held: bool, known: &mut HashSet<String>, chains: &mut Chains) -> Vec<ChangedFile> {
    // Keep older entries separate from joined output so chained renames in newer cannot overwrite or consume each other.
    let mut before: BTreeMap<String, ChangedFile> = older.into_iter().map(|file| (file.path.clone(), file)).collect();
    let mut result = Joined::default();
    // Process non-added entries first so a rename or delete out of a path consumes older's entry before a new file takes its
    // place.
    let (added, others): (Vec<_>, Vec<_>) = newer.into_iter().partition(|file| file.kind == FileKind::Added);
    for file in others.into_iter().chain(added) {
        let mut chain = chains.get(&file.path).cloned().unwrap_or_else(|| chain_of(&file));
        let key = file.old_path.as_ref().unwrap_or(&file.path);
        let is_same = before.get(key).is_some_and(|candidate| file.kind != FileKind::Added || candidate.kind == FileKind::Deleted);
        let Some(earlier) = (if is_same { before.remove(key) } else { None }) else {
            result.put(file, chain, true, is_held);
            continue;
        };
        chain.extend(chain_of(&earlier));
        let mut both = ChangedFile { added: sum(earlier.added, file.added), removed: sum(earlier.removed, file.removed), ..file.clone() };
        match (earlier.kind, file.kind, earlier.old_path) {
            // What came and went within the work is nothing.
            (FileKind::Added, FileKind::Deleted, _) => continue,
            (FileKind::Added, ..) => (both.kind, both.old_path) = (FileKind::Added, None),
            (FileKind::Renamed, FileKind::Deleted, Some(old)) => {
                if known.contains(&file.path) {
                    known.insert(old.clone());
                }
                (both.path, both.old_path) = (old, None);
            }
            (FileKind::Renamed, _, Some(old)) if file.path == old => (both.kind, both.old_path) = (FileKind::Changed, None),
            (FileKind::Renamed, _, Some(old)) => (both.kind, both.old_path) = (FileKind::Renamed, Some(old)),
            (FileKind::Deleted, FileKind::Added, _) => (both.kind, both.old_path) = (FileKind::Changed, None),
            _ => {}
        }
        result.put(both, chain, true, is_held);
    }
    for leftover in before.into_values() {
        let chain = chain_of(&leftover);
        result.put(leftover, chain, false, is_held);
    }
    *chains = result.chains;
    result.files.into_values().collect()
}
