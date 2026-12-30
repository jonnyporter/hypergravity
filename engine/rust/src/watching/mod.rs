//! Tells which folders changed on disk, so that nobody has to look again and again. Folders that only hold downloaded or
//! built files are skipped, and so is what Git writes for itself.

#[cfg(target_os = "linux")]
mod linux;
#[cfg(windows)]
mod windows;

#[cfg(target_os = "linux")]
use linux::Streams;
#[cfg(windows)]
use windows::Streams;

use crate::path;
use std::collections::{BTreeSet, HashMap};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

const SKIPPED: [&str; 14] = [
    ".git", "node_modules", ".build", "DerivedData", "venv", ".venv", "__pycache__", "target", "dist", "build", ".next", ".turbo", ".cache", "Pods",
];

/// What happens within this time comes as one change.
const LATENCY: Duration = Duration::from_millis(500);

/// A folder, and where Git keeps what it knows about it.
pub struct WatchedFolder {
    pub root: String,
    pub git_dir: String,
    pub common_dir: String,
    /// What the folder is called by whoever asked.
    pub names: Vec<String>,
}

#[derive(Debug, Clone, PartialEq)]
struct Root {
    path: String,
    folder: usize,
    is_git: bool,
}

enum Change {
    Path(String),
    /// Too much happened at once to list it. Everything below or around that folder counts.
    Everything(String),
}

#[derive(Default)]
struct State {
    /// Longest path first, so that a folder inside of another one wins over it.
    roots: Vec<Root>,
    names: Vec<Vec<String>>,
    pending: BTreeSet<String>,
    since: Option<Instant>,
    is_over: bool,
}

struct Shared {
    state: Mutex<State>,
    wake: Condvar,
}

pub struct Watcher {
    shared: Arc<Shared>,
    streams: Mutex<Option<Streams>>,
}

impl Shared {
    fn state(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|broken| broken.into_inner())
    }

    fn take(&self, changes: &[Change]) {
        let mut state = self.state();
        let mut folders = BTreeSet::new();
        for change in changes {
            match change {
                Change::Path(path) => folders.extend(folders_for(path, &state.roots)),
                Change::Everything(path) => {
                    let is_near = |root: &&Root| path::below(path, &root.path).is_some() || path::below(&root.path, path).is_some();
                    folders.extend(state.roots.iter().filter(is_near).map(|root| root.folder));
                }
            }
        }
        if folders.is_empty() {
            return;
        }
        let names: Vec<String> = folders.into_iter().filter_map(|folder| state.names.get(folder)).flatten().cloned().collect();
        state.pending.extend(names);
        state.since.get_or_insert_with(Instant::now);
        self.wake.notify_all();
    }

    fn report(&self, tell: &dyn Fn(&str)) {
        let mut state = self.state();
        while !state.is_over {
            let wait = state.since.map(|since| (since + LATENCY).saturating_duration_since(Instant::now()));
            match wait {
                None => state = self.wake.wait(state).unwrap_or_else(|broken| broken.into_inner()),
                Some(wait) if !wait.is_zero() => state = self.wake.wait_timeout(state, wait).unwrap_or_else(|broken| broken.into_inner()).0,
                Some(_) => {
                    state.since = None;
                    let changed = std::mem::take(&mut state.pending);
                    drop(state);
                    changed.iter().for_each(|name| tell(name));
                    state = self.state();
                }
            }
        }
    }
}

/// The folders that a changed file belongs to.
fn folders_for(path: &str, roots: &[Root]) -> Vec<usize> {
    let Some((root, name)) = roots.iter().find_map(|root| path::below(&root.path, path).map(|name| (root, name))) else { return vec![] };
    if root.is_git {
        let is_branch = (name == "refs/heads" || name.starts_with("refs/heads/")) && !name.ends_with(".lock");
        if !is_branch && !["HEAD", "index", "MERGE_HEAD", "packed-refs"].contains(&name.as_str()) {
            return vec![];
        }
        return roots.iter().filter(|other| other.is_git && path::same(&other.path, &root.path)).map(|other| other.folder).collect();
    }
    if name.split('/').any(|part| SKIPPED.contains(&part)) { vec![] } else { vec![root.folder] }
}

impl Watcher {
    pub fn new(tell: impl Fn(&str) + Send + 'static) -> Watcher {
        let shared = Arc::new(Shared { state: Mutex::default(), wake: Condvar::new() });
        let reporter = shared.clone();
        std::thread::spawn(move || reporter.report(&tell));
        Watcher { shared, streams: Mutex::new(None) }
    }

    /// A new list takes the place of the one before. What nobody was told yet is still told.
    pub fn watch(&self, folders: Vec<WatchedFolder>) {
        let mut roots: Vec<Root> = Vec::new();
        for (folder, place) in folders.iter().enumerate() {
            let [root, git_dir, common_dir] = [&place.root, &place.git_dir, &place.common_dir].map(|path| path::real_as_far_as_there(path));
            roots.push(Root { path: root, folder, is_git: false });
            if !path::same(&common_dir, &git_dir) {
                roots.push(Root { path: common_dir, folder, is_git: true });
            }
            roots.push(Root { path: git_dir, folder, is_git: true });
        }
        roots.sort_by_key(|root| std::cmp::Reverse(root.path.len()));
        let mut unique: HashMap<String, (String, bool)> = HashMap::new();
        for root in &roots {
            unique.entry(path::key(&root.path)).or_insert((root.path.clone(), root.is_git)).1 &= root.is_git;
        }

        let mut streams = self.streams.lock().unwrap_or_else(|broken| broken.into_inner());
        // The new ones listen before the old ones stop, so that nothing falls in between.
        let known: BTreeSet<String> = folders.iter().flat_map(|folder| folder.names.clone()).collect();
        {
            let mut state = self.shared.state();
            state.names = folders.into_iter().map(|folder| folder.names).collect();
            state.roots = roots;
            state.pending.retain(|name| known.contains(name));
        }
        let shared = self.shared.clone();
        let new = (!unique.is_empty()).then(|| Streams::start(unique.into_values().collect(), Arc::new(move |changes: &[Change]| shared.take(changes))));
        let old = std::mem::replace(&mut *streams, new);
        drop(old);
    }
}

impl Drop for Watcher {
    fn drop(&mut self) {
        self.shared.state().is_over = true;
        self.shared.wake.notify_all();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::path::{native, TemporaryFolder};
    use std::fs;
    use std::path::Path;
    use std::sync::mpsc::{channel, Receiver};

    fn roots() -> Vec<Root> {
        let root = |path: &str, folder, is_git| Root { path: native(path), folder, is_git };
        let mut roots =
            vec![root("/work/shop", 0, false), root("/work/shop/.git", 0, true), root("/work/copy", 1, false), root("/work/shop/.git/worktrees/copy", 1, true), root("/work/shop/.git", 1, true)];
        roots.sort_by_key(|root| std::cmp::Reverse(root.path.len()));
        roots
    }

    #[test]
    fn files_count_for_their_folder_and_branches_for_every_folder() {
        let of = |path: &str| {
            let mut folders = folders_for(&native(path), &roots());
            folders.sort_unstable();
            folders
        };
        assert_eq!(of("/work/shop/src/a.txt"), [0]);
        assert_eq!(of("/work/copy/src/a.txt"), [1]);
        assert_eq!(of("/work/shop/.git/refs/heads/feature/x"), [0, 1]);
        assert_eq!(of("/work/shop/.git/worktrees/copy/HEAD"), [1]);
        assert_eq!(of("/work/shop/.git/packed-refs"), [0, 1]);
        for path in [
            "/work/shop/node_modules/x/a.js", "/work/copy/web/dist/a.js", "/work/shop/.git/refs/heads/main.lock", "/work/shop/.git/index.lock",
            "/work/shop/.git/objects/ab/cd", "/work/shop/.git/refs/oovra/cp/x", "/work/shopping/a.txt", "/work/shop/.git/logs/HEAD",
        ] {
            assert_eq!(of(path), Vec::<usize>::new(), "{path}");
        }
    }

    fn folder(path: &str) -> WatchedFolder {
        let git = format!("{path}{}.git", path::SEPARATOR);
        WatchedFolder { root: path.into(), git_dir: git.clone(), common_dir: git, names: vec![path.into()] }
    }

    fn all(receiver: &Receiver<String>, wait: u64) -> Vec<String> {
        let mut found = Vec::new();
        while let Ok(name) = receiver.recv_timeout(Duration::from_millis(wait)) {
            found.push(name);
        }
        found
    }

    #[test]
    fn a_change_is_told_once_and_a_new_list_takes_over() {
        let place = TemporaryFolder::new("engine-watch").unwrap();
        let (one, two) = (place.text("one"), place.text("two"));
        for folder in [&one, &two] {
            fs::create_dir_all(Path::new(folder).join("src")).unwrap();
        }
        let (sender, receiver) = channel();
        let watcher = Watcher::new(move |name| sender.send(name.to_string()).unwrap_or(()));
        watcher.watch(vec![folder(&one), folder(&two)]);
        for number in 0..5 {
            fs::write(Path::new(&one).join("src").join(format!("{number}.txt")), "x").unwrap();
        }
        assert_eq!(all(&receiver, 1200).join(","), one);

        fs::create_dir_all(Path::new(&one).join("node_modules")).unwrap();
        fs::write(Path::new(&one).join("node_modules").join("a.js"), "x").unwrap();
        assert_eq!(all(&receiver, 1000), Vec::<String>::new());

        // Written before the new list, and told by whoever listens then.
        fs::write(Path::new(&two).join("a.txt"), "x").unwrap();
        watcher.watch(vec![folder(&two)]);
        assert_eq!(all(&receiver, 1200).join(","), two);
        fs::write(Path::new(&one).join("a.txt"), "x").unwrap();
        assert_eq!(all(&receiver, 1000), Vec::<String>::new());

        // Somebody starts using Git, in a folder that is new as well.
        fs::create_dir_all(Path::new(&two).join(".git").join("refs").join("heads")).unwrap();
        std::thread::sleep(Duration::from_millis(100));
        fs::write(Path::new(&two).join(".git").join("HEAD"), "ref: refs/heads/main\n").unwrap();
        assert_eq!(all(&receiver, 1200).join(","), two);
        watcher.watch(vec![]);
        fs::write(Path::new(&two).join("b.txt"), "x").unwrap();
        assert_eq!(all(&receiver, 1000), Vec::<String>::new());
    }
}
