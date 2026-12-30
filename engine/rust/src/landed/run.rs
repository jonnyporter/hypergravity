//! Everything one check knows about the repository.
//!
//! The comparison has two steps. First: is the text in the target now? If it is not: did it ever arrive there, and which
//! commit took it away? Only the second step needs history, so most work is settled by the first.

use super::canonical::CanonicalFile;
use super::elsewhere::Index;
use super::reader::{Found, RawChange, Reader, EXACT};
use super::route::{Edit, LineCount, NewLine, Route};
use super::segment::{Commit, TreeEntry};
use crate::git::diff::{DiffFile, DiffHunk};
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};

/// Text files that are larger than this are not read line by line.
pub const MOST_TEXT: usize = 2 * 1024 * 1024;

pub type Commits = Arc<Vec<Commit>>;

/// Other work that could have replaced something, for example by a file copied from another branch.
#[derive(Debug, Clone)]
pub struct Rival {
    pub name: String,
    pub base: String,
    pub tip: String,
}

/// The lines that a step added, by their key.
pub type NewLines = HashMap<Vec<u8>, Vec<NewLine>>;

#[derive(Default)]
pub struct Cache {
    files: HashMap<String, Arc<CanonicalFile>>,
    raw: HashMap<String, Arc<Vec<RawChange>>>,
    histories: HashMap<String, Commits>,
    lines: HashMap<String, Option<String>>,
    patches: HashMap<String, Arc<Vec<DiffFile>>>,
    hunks: HashMap<String, Arc<Vec<DiffHunk>>>,
    names: HashMap<String, Vec<String>>,

    // What is known about the way of finished work through the history. See route.rs and follow.rs.
    pub previous_target: Option<Arc<HashMap<String, String>>>,
    pub routes: HashMap<String, Option<Arc<Route>>>,
    pub edits: HashMap<String, HashMap<String, Vec<Arc<Edit>>>>,
    pub bases: HashMap<String, Vec<String>>,
    pub new_lines: HashMap<String, Arc<NewLines>>,
    /// Which line of the work has taken which new line, so that two never share one.
    pub claims: HashMap<String, String>,
    /// All files that are looked at, to read them in one go.
    pub followed: BTreeSet<String>,
    /// Lines that were counted for a stretch and are no part of it, by its tip and by file: the work replaced them itself
    /// before it ended, or the target did not have them yet.
    pub uncounted: HashMap<String, BTreeMap<String, LineCount>>,
    /// The files of which the target had something without a merge that names the work.
    pub held_paths: BTreeSet<String>,
    pub branches: Option<Arc<Vec<(String, String)>>>,
    pub branch_blobs: HashMap<String, Arc<HashMap<String, Vec<usize>>>>,
}

pub struct LandedRun {
    pub git: Reader,
    /// The same, for files that others may have made large.
    pub wide: Reader,
    pub target: Commit,
    pub target_name: String,
    pub empty_tree: String,
    pub target_tree: HashMap<String, TreeEntry>,
    pub target_paths: HashMap<String, Vec<String>>,
    pub rivals: Vec<Rival>,
    /// Commits that only reflogs remember, by who wrote them and when.
    pub former: BTreeMap<String, Vec<Commit>>,
    /// Current states of all live worktrees and branches.
    pub live_tips: Vec<String>,
    cache: Mutex<Cache>,
    pub index: Mutex<Index>,
}

impl LandedRun {
    pub fn new(git: &Reader, target: Commit, target_name: &str, empty_tree: &str, tree: HashMap<String, TreeEntry>) -> LandedRun {
        let git = Reader { attribute_source: Some(empty_tree.to_string()), ..git.clone() };
        let mut target_paths: HashMap<String, Vec<String>> = HashMap::new();
        for (path, entry) in &tree {
            target_paths.entry(entry.oid.clone()).or_default().push(path.clone());
        }
        target_paths.values_mut().for_each(|paths| paths.sort());
        LandedRun {
            wide: Reader { largest_text: 16, ..git.clone() },
            git,
            target,
            target_name: target_name.to_string(),
            empty_tree: empty_tree.to_string(),
            target_tree: tree,
            target_paths,
            rivals: Vec::new(),
            former: BTreeMap::new(),
            live_tips: Vec::new(),
            cache: Mutex::default(),
            index: Mutex::default(),
        }
    }

    pub fn set_surroundings(&mut self, rivals: Vec<Rival>, former: &[Commit], live_tips: Vec<String>) {
        (self.rivals, self.live_tips) = (rivals, live_tips);
        for commit in former {
            self.former.entry(commit.identity()).or_default().push(commit.clone());
        }
    }

    // Reading, with what was read before. No Git command runs while the lock is held.

    pub fn cache(&self) -> MutexGuard<'_, Cache> {
        self.cache.lock().unwrap_or_else(PoisonError::into_inner)
    }

    pub fn cached<T: Clone>(&self, of: impl Fn(&mut Cache) -> &mut HashMap<String, T>, key: String, make: impl FnOnce() -> Found<T>) -> Found<T> {
        if let Some(known) = of(&mut self.cache()).get(&key) {
            return Ok(known.clone());
        }
        let made = make()?;
        of(&mut self.cache()).insert(key, made.clone());
        Ok(made)
    }

    /// All empty files are alike, so one that is gone and a new one somewhere else are never the same file under another name.
    pub fn raw_changes(&self, old: &str, new: &str) -> Found<Arc<Vec<RawChange>>> {
        self.cached(|cache| &mut cache.raw, format!("{old} {new}"), || {
            let output = self.git.data(&["diff-tree", "-r", "--raw", "-M", "--no-rename-empty", "-z", old, new])?;
            Ok(Arc::new(RawChange::parse(&output)))
        })
    }

    /// Several files in one go. One that does not exist is left out.
    pub fn files<'a>(&self, oids: impl IntoIterator<Item = &'a str>) -> Found<HashMap<String, Arc<CanonicalFile>>> {
        let wanted: BTreeSet<&str> = oids.into_iter().filter(|oid| oid.bytes().any(|sign| sign != b'0')).collect();
        let unknown: Vec<&str> = {
            let cache = self.cache();
            wanted.iter().copied().filter(|oid| !cache.files.contains_key(*oid)).collect()
        };
        let read: Vec<_> = self.git.contents(unknown)?.into_iter().map(|(oid, data)| (oid, Arc::new(CanonicalFile::read(&data)))).collect();
        let mut cache = self.cache();
        cache.files.extend(read);
        Ok(wanted.into_iter().filter_map(|oid| Some((oid.to_string(), cache.files.get(oid)?.clone()))).collect())
    }

    pub fn text(&self, oid: &str) -> Found<Option<Arc<CanonicalFile>>> {
        Ok(self.files([oid])?.remove(oid))
    }

    /// The name of a file's content in a commit or tree, nothing when it did not exist.
    pub fn blob(&self, path: &str, tree: &str) -> Found<Option<String>> {
        self.cached_line(&["rev-parse", "--verify", "-q", &format!("{tree}:{path}")])
    }

    /// The file as it was in a commit or tree, nothing when it did not exist.
    pub fn file(&self, path: &str, tree: &str) -> Found<Option<Arc<CanonicalFile>>> {
        match self.blob(path, tree)? {
            Some(oid) => self.text(&oid),
            None => Ok(None),
        }
    }

    fn cached_line(&self, args: &[&str]) -> Found<Option<String>> {
        self.cached(|cache| &mut cache.lines, args.join("\0"), || self.git.line(args))
    }

    pub fn merge_base(&self, first: &str, second: &str) -> Found<Option<String>> {
        self.cached_line(&["merge-base", first, second])
    }

    pub fn history<'a>(&self, range: &str, options: &[&str], paths: impl IntoIterator<Item = &'a str>) -> Found<Commits> {
        let paths: Vec<String> = paths.into_iter().collect::<BTreeSet<&str>>().into_iter().map(str::to_string).collect();
        let key = format!("{range}\0{}\0{}", options.join("\0"), paths.join("\0"));
        self.cached(|cache| &mut cache.histories, key, || {
            Ok(Arc::new(self.git.history(&[range], options, Some(&paths), 64 * 1024 * 1024)?.into_iter().map(Arc::new).collect()))
        })
    }

    /// What the commits of a range did themselves, without the merges.
    pub fn own_history<'a>(&self, range: &str, paths: impl IntoIterator<Item = &'a str>) -> Found<Commits> {
        self.history(range, &["--no-merges", "-U0"], paths)
    }

    fn since(&self, fork: Option<&str>) -> String {
        fork.map_or_else(|| self.target.oid.clone(), |fork| format!("{fork}..{}", self.target.oid))
    }

    /// The target's own line of commits. A merge appears as what it changed there, so a merge that threw work away shows
    /// no trace of it.
    pub fn target_history<'a>(&self, fork: Option<&str>, paths: impl IntoIterator<Item = &'a str>) -> Found<Commits> {
        self.history(&self.since(fork), &["--first-parent", "--diff-merges=first-parent", "-U0"], paths)
    }

    /// What the target called a file before it got the name that it has now.
    pub fn former_names(&self, path: &str, fork: Option<&str>) -> Found<Vec<String>> {
        let range = self.since(fork);
        self.cached(|cache| &mut cache.names, format!("{range}\0{path}"), || {
            let output = self.git.data(&[
                "log", "--follow", "--first-parent", "--diff-merges=first-parent", "--format=", "--raw", "-M", "-z", "--diff-filter=R", &range, "--", path,
            ])?;
            Ok(RawChange::parse(&output).into_iter().filter_map(|change| change.old_path).collect())
        })
    }

    /// Everything that one commit changed.
    pub fn whole_patch(&self, old: &str, new: &str) -> Found<Arc<Vec<DiffFile>>> {
        self.cached(|cache| &mut cache.patches, format!("{old} {new}"), || Ok(Arc::new(self.git.diff(old, new, &EXACT, None)?)))
    }

    /// What changed in one file between two commits.
    pub fn hunks(&self, old: &str, new: &str, path: &str) -> Found<Arc<Vec<DiffHunk>>> {
        self.cached(|cache| &mut cache.hunks, format!("{old} {new}\0{path}"), || {
            let files = self.wide.diff(old, new, &EXACT, Some(&[path.to_string()]))?;
            Ok(Arc::new(files.into_iter().next().map(|file| file.hunks).unwrap_or_default()))
        })
    }

    /// The same for two contents, whatever their names are.
    pub fn hunks_of(&self, old: &str, new: &str) -> Found<Arc<Vec<DiffHunk>>> {
        self.cached(|cache| &mut cache.hunks, format!("{old} {new}"), || Ok(Arc::new(blob_hunks(&self.wide, old, new)?)))
    }
}

pub fn blob_hunks(git: &Reader, old: &str, new: &str) -> Found<Vec<DiffHunk>> {
    let args: Vec<&str> = ["diff", "-U0"].into_iter().chain(super::reader::DIFF_FORMAT).chain([old, new]).collect();
    Ok(crate::git::diff::parse(&git.data(&args)?).into_iter().next().map(|file| file.hunks).unwrap_or_default())
}
