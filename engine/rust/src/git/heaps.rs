//! Files that Git does not know, in the thousands or very large: what a build, a download or an installation left in a
//! folder that Git was not told to ignore. Nobody wrote them by hand, and reading them after every change takes seconds.
//! So they are counted, and not read.

use std::collections::{BTreeMap, BTreeSet, HashMap};

/// Up to this many new files, and this much in them, everything is read.
pub const MOST_FILES: usize = 500;
pub const MOST_BYTES: u64 = 100_000_000;

/// Folders that tools fill. Their names only matter once there is too much.
const FILLED_BY_TOOLS: [&str; 26] = [
    ".build", ".cache", ".dart_tool", ".gradle", ".mypy_cache", ".next", ".nuxt", ".pytest_cache", ".ruff_cache", ".svelte-kit", ".terraform", ".tox", ".turbo",
    ".venv", "DerivedData", "Pods", "__pycache__", "bower_components", "build", "coverage", "dist", "node_modules", "out", "target", "vendor", "venv",
];

#[derive(Debug, Clone, Default, PartialEq)]
pub struct FileHeaps {
    /// Below the root of the worktree, each with the number of files in it.
    pub folders: BTreeMap<String, usize>,
    /// Very large files, and the ones beyond the limit that are in no folder.
    pub files: BTreeSet<String>,
}

impl FileHeaps {
    pub fn among<'a>(untracked: impl IntoIterator<Item = &'a String>, root: &str) -> FileHeaps {
        let mut heaps = FileHeaps::default();
        let mut left: Vec<&str> = untracked.into_iter().map(String::as_str).filter(|path| !path.ends_with('/')).collect();
        left.sort_unstable();
        if left.len() > MOST_FILES {
            left.retain(|path| {
                let parts: Vec<&str> = path.split('/').collect();
                let Some(index) = parts[..parts.len() - 1].iter().position(|part| FILLED_BY_TOOLS.contains(part)) else { return true };
                *heaps.folders.entry(parts[..=index].join("/")).or_default() += 1;
                false
            });
            while left.len() > MOST_FILES {
                let Some(folder) = largest(&left) else { break };
                let count = left.len();
                let start = format!("{folder}/");
                left.retain(|path| !path.starts_with(&start));
                heaps.folders.insert(folder, count - left.len());
            }
            heaps.files.extend(left.iter().skip(MOST_FILES).map(|path| path.to_string()));
            left.truncate(MOST_FILES);
        }
        let mut sizes: Vec<(&str, u64)> =
            left.iter().filter_map(|path| Some((*path, crate::path::join(root, path).symlink_metadata().ok()?.len()))).collect();
        let mut total: u64 = sizes.iter().map(|(_, bytes)| bytes).sum();
        if total > MOST_BYTES {
            sizes.sort_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(b.0)));
            for (path, bytes) in sizes {
                if total <= MOST_BYTES {
                    break;
                }
                total -= bytes;
                heaps.files.insert(path.to_string());
            }
        }
        heaps
    }

    pub fn is_empty(&self) -> bool {
        self.folders.is_empty() && self.files.is_empty()
    }

    pub fn count(&self) -> usize {
        self.files.len() + self.folders.values().sum::<usize>()
    }

    pub fn contains(&self, path: &str) -> bool {
        self.files.contains(path) || (!self.folders.is_empty() && folders_of(path).any(|folder| self.folders.contains_key(folder)))
    }
}

/// Every folder that a file is in, from the inside out.
pub fn folders_of(path: &str) -> impl Iterator<Item = &str> {
    path.rmatch_indices('/').map(|(slash, _)| &path[..slash])
}

/// The folder with the most files, as deep down as nearly all of them are still in it.
fn largest(paths: &[&str]) -> Option<String> {
    let mut counts: HashMap<&str, usize> = HashMap::new();
    for folder in paths.iter().flat_map(|path| folders_of(path)) {
        *counts.entry(folder).or_default() += 1;
    }
    let outer = counts.iter().filter(|(folder, _)| !folder.contains('/')).max_by(|a, b| a.1.cmp(b.1).then(b.0.cmp(a.0)))?;
    let (mut folder, mut count) = (*outer.0, *outer.1);
    let start = format!("{folder}/");
    let mut inside: Vec<(&str, usize)> =
        counts.iter().filter(|(inner, files)| inner.starts_with(&start) && **files * 10 >= count * 9).map(|(inner, files)| (*inner, *files)).collect();
    inside.sort_by_key(|(inner, _)| inner.len());
    for (inner, files) in inside {
        if inner.starts_with(&format!("{folder}/")) && files * 10 >= count * 9 {
            (folder, count) = (inner, files);
        }
    }
    Some(folder.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_few_new_files_are_no_heap() {
        let files: Vec<String> = (0..MOST_FILES).map(|n| format!("node_modules/x/{n}.js")).collect();
        assert!(FileHeaps::among(&files, "/nowhere").is_empty());
    }

    #[test]
    fn folders_of_tools_are_counted_first_and_then_the_largest_one() {
        let mut files: Vec<String> = (0..400).map(|n| format!("web/node_modules/a/{n}.js")).collect();
        files.extend((0..450).map(|n| format!("src/{n}.rs")));
        let heaps = FileHeaps::among(&files, "/nowhere");
        assert_eq!(heaps.folders, BTreeMap::from([("web/node_modules".to_string(), 400)]));
        assert!(heaps.contains("web/node_modules/a/1.js") && !heaps.contains("src/1.rs") && !heaps.contains("web/x"));

        let mut files: Vec<String> = (0..900).map(|n| format!("data/raw/2026/{n}.csv")).collect();
        files.extend(["data/readme.md".to_string(), "notes.md".to_string()]);
        let heaps = FileHeaps::among(&files, "/nowhere");
        assert_eq!(heaps.folders, BTreeMap::from([("data/raw/2026".to_string(), 900)]));
        assert_eq!(heaps.count(), 900);
    }

    #[test]
    fn files_beyond_the_limit_in_no_folder_are_named() {
        let files: Vec<String> = (0..700).map(|n| format!("{n:04}.txt")).collect();
        let heaps = FileHeaps::among(&files, "/nowhere");
        assert!(heaps.folders.is_empty() && heaps.files.len() == 200 && heaps.contains("0500.txt") && !heaps.contains("0499.txt"));
    }
}
