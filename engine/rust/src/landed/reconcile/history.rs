//! Reads the history that a look needs, each part of it once, and stops when its time is over.

use super::text::Text;
use super::CheckStop;
use crate::date::Date;
use crate::git::diff::{self, DiffFile, DiffHunk};
use crate::landed::model::LandedCommit;
use crate::runner::{batches, git, Git, Output};
use crate::task;
use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::rc::Rc;
use std::time::Instant;

pub type Checked<T> = std::result::Result<T, CheckStop>;

const LARGEST_TEXT: usize = 2 * 1024 * 1024;
const MOST_TEXTS: usize = 256;
/// Paths on one command line.
const PATH_BATCH: usize = 300;

/// One file that is different between two commits.
#[derive(Debug, Clone)]
pub struct RawFile {
    pub path: String,
    pub old_path: Option<String>,
    pub old_mode: String,
    pub new_mode: String,
    pub old_oid: String,
    pub new_oid: String,
}

impl RawFile {
    pub fn is_added(&self) -> bool {
        self.old_mode == "000000"
    }

    pub fn is_deleted(&self) -> bool {
        self.new_mode == "000000"
    }

    pub fn is_submodule(&self) -> bool {
        self.old_mode == "160000" || self.new_mode == "160000"
    }

    pub fn state(&self) -> FileState {
        FileState { path: self.path.clone(), mode: self.new_mode.clone(), oid: self.new_oid.clone() }
    }
}

/// A file as one commit has it.
#[derive(Debug, Clone, PartialEq)]
pub struct FileState {
    pub path: String,
    pub mode: String,
    pub oid: String,
}

/// One commit of a route, with the parent on the route and all its others.
#[derive(Debug, Clone)]
pub struct Step {
    pub oid: String,
    pub from: String,
    pub others: Vec<String>,
}

/// The way from one commit to a later one.
#[derive(Debug, Default)]
pub struct Route {
    /// The oldest first.
    pub steps: Vec<Step>,
    /// Every commit that comes after the start, on any way, and the start itself.
    pub members: HashSet<String>,
    pub parents: HashMap<String, Vec<String>>,
}

impl Route {
    /// The parents of a merge that know nothing of the start.
    pub fn strangers<'a>(&'a self, step: &'a Step) -> impl Iterator<Item = &'a String> {
        step.others.iter().filter(|other| !self.members.contains(*other))
    }

    /// The merges that brought in something that does not know the start.
    pub fn ignorant_merges(&self) -> impl Iterator<Item = Step> + '_ {
        self.parents.iter().filter(|(_, parents)| parents.len() > 1 && parents.iter().any(|parent| !self.members.contains(parent))).filter_map(|(oid, parents)| {
            let index = parents.iter().position(|parent| self.members.contains(parent))?;
            Some(step(oid, parents, index))
        })
    }
}

fn step(oid: &str, parents: &[String], from: usize) -> Step {
    let mut others = parents.to_vec();
    let from = others.remove(from);
    Step { oid: oid.to_string(), from, others }
}

struct Message {
    subject: String,
    body: String,
}

pub struct History<'a> {
    folder: &'a Path,
    deadline: Instant,
    empty_tree: Option<String>,
    routes: HashMap<(String, String), Option<Rc<Route>>>,
    changes: HashMap<String, Rc<Vec<RawFile>>>,
    texts: HashMap<String, Option<Rc<Text>>>,
    files: HashMap<(String, String), Option<FileState>>,
    commits: HashMap<String, Option<LandedCommit>>,
    messages: HashMap<String, Option<Rc<Message>>>,
    branch_tips: Option<Rc<Vec<String>>>,
}

impl<'a> History<'a> {
    pub fn new(folder: &'a Path, deadline: Instant) -> History<'a> {
        History {
            folder,
            deadline,
            empty_tree: None,
            routes: HashMap::new(),
            changes: HashMap::new(),
            texts: HashMap::new(),
            files: HashMap::new(),
            commits: HashMap::new(),
            messages: HashMap::new(),
            branch_tips: None,
        }
    }

    /// Stops when nobody waits any more or the time is over.
    pub fn check(&self) -> Checked<()> {
        task::check()?;
        if Instant::now() >= self.deadline { Err(CheckStop::TimeLimit) } else { Ok(()) }
    }

    fn go(&self, command: Git) -> Checked<Output> {
        self.check()?;
        let output = command.until(self.deadline).stoppable().go()?;
        task::check()?;
        if output.is_timed_out { Err(CheckStop::TimeLimit) } else { Ok(output) }
    }

    /// The output of a command that says all it has to say. Nothing when it failed.
    fn whole(&self, command: Git) -> Checked<Option<Output>> {
        let output = self.go(command)?;
        if output.is_cut {
            return Err(CheckStop::TooLarge);
        }
        Ok(output.succeeded().then_some(output))
    }

    fn line(&self, args: &[&str]) -> Checked<Option<String>> {
        Ok(self.whole(git(self.folder, args))?.map(|output| output.line()).filter(|line| !line.is_empty()))
    }

    fn lines(&self, args: &[&str]) -> Checked<Vec<String>> {
        let text = self.whole(git(self.folder, args))?.map(|output| output.text()).unwrap_or_default();
        Ok(text.split('\n').filter(|line| !line.is_empty()).map(str::to_string).collect())
    }

    pub fn empty_tree(&mut self) -> Checked<String> {
        if let Some(known) = &self.empty_tree {
            return Ok(known.clone());
        }
        let found = self.whole(git(self.folder, &["hash-object", "-t", "tree", "--stdin"]).input(""))?.map(|output| output.line());
        let found = found.filter(|line| !line.is_empty()).unwrap_or_else(|| "4b825dc642cb6eb9a060e54bf8d69288fbee4904".into());
        self.empty_tree = Some(found.clone());
        Ok(found)
    }

    pub fn is_ancestor(&self, first: &str, second: &str) -> Checked<bool> {
        Ok(self.go(git(self.folder, &["merge-base", "--is-ancestor", first, second]))?.succeeded())
    }

    pub fn merge_base(&self, first: &str, second: &str) -> Checked<Option<String>> {
        self.line(&["merge-base", first, second])
    }

    /// The commits up to a tip that came after its base.
    pub fn commits_between(&self, base: Option<&str>, tip: &str) -> Checked<Vec<String>> {
        let since = base.map(|base| format!("^{base}"));
        let args: Vec<&str> = ["rev-list", "--max-count=5000", tip].into_iter().chain(since.as_deref()).chain(["--"]).collect();
        self.lines(&args)
    }

    pub fn route(&mut self, start: &str, end: &str) -> Checked<Option<Rc<Route>>> {
        let key = (start.to_string(), end.to_string());
        if let Some(known) = self.routes.get(&key) {
            return Ok(known.clone());
        }
        let route = self.find_route(start, end)?.map(Rc::new);
        self.routes.insert(key, route.clone());
        Ok(route)
    }

    fn find_route(&self, start: &str, end: &str) -> Checked<Option<Route>> {
        if start == end {
            return Ok(Some(Route { members: [start.to_string()].into(), ..Default::default() }));
        }
        let mut parents: HashMap<String, Vec<String>> = HashMap::new();
        for line in self.lines(&["rev-list", "--ancestry-path", "--parents", &format!("{start}..{end}"), "--"])? {
            let mut fields = line.split(' ').filter(|field| !field.is_empty()).map(str::to_string);
            if let Some(oid) = fields.next() {
                parents.insert(oid, fields.collect());
            }
        }
        let mut members: HashSet<String> = parents.keys().cloned().collect();
        members.insert(start.to_string());
        let mut steps = Vec::new();
        let mut current = end.to_string();
        while current != start {
            self.check()?;
            let Some(all) = parents.get(&current) else { return Ok(None) };
            let Some(index) = all.iter().position(|parent| members.contains(parent)) else { return Ok(None) };
            let step = step(&current, all, index);
            current = step.from.clone();
            steps.push(step);
        }
        steps.reverse();
        Ok(Some(Route { steps, members, parents }))
    }

    pub fn changes(&mut self, old: &str, new: &str) -> Checked<Rc<Vec<RawFile>>> {
        self.changes_with(old, new, "-M")
    }

    fn changes_with(&mut self, old: &str, new: &str, renames: &str) -> Checked<Rc<Vec<RawFile>>> {
        let key = format!("{old} {new} {renames}");
        if let Some(known) = self.changes.get(&key) {
            return Ok(known.clone());
        }
        let args = ["-c", "core.quotePath=false", "-c", "diff.renameLimit=1000", "diff-tree", "-r", renames, "-z", "--raw", old, new];
        let output = self.whole(git(self.folder, &args))?.unwrap_or_default();
        let found = Rc::new(raw_files(&output.stdout));
        self.changes.insert(key, found.clone());
        Ok(found)
    }

    /// The file after each of these steps. Nothing from the step on that deleted it.
    pub fn trace(&mut self, start: &FileState, steps: &[Step]) -> Checked<Vec<Option<FileState>>> {
        let mut current = Some(start.clone());
        let mut states = Vec::with_capacity(steps.len());
        for step in steps {
            self.check()?;
            if let Some(now) = &current {
                let changes = self.changes(&step.from, &step.oid)?;
                let moved = |changes: &[RawFile]| changes.iter().find(|file| file.old_path.as_ref() == Some(&now.path) && !file.is_deleted()).map(RawFile::state);
                let next = if let Some(state) = moved(&changes) {
                    Some(state)
                } else if let Some(file) = changes.iter().find(|file| file.path == now.path && !file.is_deleted() && !file.is_added()) {
                    Some(file.state())
                } else if changes.iter().any(|file| file.path == now.path && file.is_deleted()) {
                    // It can have been moved and rewritten in one go.
                    moved(&self.changes_with(&step.from, &step.oid, "-M25%")?)
                } else {
                    current.clone()
                };
                current = next;
            }
            states.push(current.clone());
        }
        Ok(states)
    }

    pub fn file(&mut self, path: &str, commit: &str) -> Checked<Option<FileState>> {
        let key = (commit.to_string(), path.to_string());
        if let Some(known) = self.files.get(&key) {
            return Ok(known.clone());
        }
        let output = self.go(git(self.folder, &["-c", "core.quotePath=false", "ls-tree", "-z", commit, "--", path]))?;
        let state = if output.succeeded() { listed_file(&output.stdout, path) } else { None };
        self.files.insert(key, state.clone());
        Ok(state)
    }

    /// The file that a merge has under this name, as one of its parents had it, maybe under another name.
    pub fn file_in_parent(&mut self, parent: &str, merge: &str, path: &str) -> Checked<Option<FileState>> {
        let changes = self.changes(parent, merge)?;
        let old_path = changes.iter().find(|file| file.path == path && !file.is_deleted()).and_then(|file| file.old_path.as_deref());
        self.file(old_path.unwrap_or(path), parent)
    }

    /// Nothing for a file that is too large to compare, or no text.
    pub fn text(&mut self, oid: &str) -> Checked<Option<Rc<Text>>> {
        if is_nothing(oid) {
            return Ok(None);
        }
        if let Some(known) = self.texts.get(oid) {
            return Ok(known.clone());
        }
        let output = self.go(git(self.folder, &["cat-file", "blob", oid]).most(LARGEST_TEXT + 1))?;
        let is_text = !output.is_cut && output.stdout.len() <= LARGEST_TEXT && output.succeeded() && !output.stdout.iter().take(8000).any(|byte| *byte == 0);
        let text = is_text.then(|| Rc::new(Text::new(diff::lines(&output.stdout).into_iter().map(diff::text))));
        if self.texts.len() < MOST_TEXTS {
            self.texts.insert(oid.to_string(), text.clone());
        }
        Ok(text)
    }

    /// The changes between two versions of a file, without lines around them.
    pub fn hunks(&mut self, old_oid: &str, new_oid: &str) -> Checked<Vec<DiffHunk>> {
        if old_oid == new_oid {
            return Ok(vec![]);
        }
        let empty = self.empty_tree()?;
        let args = [
            "-c", "core.quotePath=false", "-c", "core.attributesFile=/dev/null", "diff", "-U0", "--no-ext-diff", "--no-textconv", "--no-color", "--full-index",
            "--src-prefix=a/", "--dst-prefix=b/", old_oid, new_oid,
        ];
        let output = self.whole(git(self.folder, &args).var("GIT_ATTR_SOURCE", &empty))?.unwrap_or_default();
        Ok(diff::parse(&output.stdout).into_iter().flat_map(|file| file.hunks).collect())
    }

    /// The changes in these files between two commits, by their path, with this many lines around each change.
    pub fn patches(&mut self, base: &str, tip: &str, paths: &[String], around: usize) -> Checked<HashMap<String, DiffFile>> {
        let empty = self.empty_tree()?;
        let around = format!("-U{around}");
        let mut patches = HashMap::new();
        for batch in batches(paths, PATH_BATCH) {
            let mut args = vec![
                "-c", "core.quotePath=false", "-c", "diff.renameLimit=1000", "-c", "core.attributesFile=/dev/null", "diff-tree", "-r", "-p", "--no-ext-diff",
                "--no-textconv", "--no-color", "--full-index", "--src-prefix=a/", "--dst-prefix=b/", "--inter-hunk-context=0", &around, "-M", base, tip, "--",
            ];
            args.extend(batch.iter().map(String::as_str));
            let output = self.whole(git(self.folder, &args).var("GIT_ATTR_SOURCE", &empty))?.unwrap_or_default();
            for file in diff::parse(&output.stdout) {
                patches.entry(file.path.clone()).or_insert(file);
            }
        }
        Ok(patches)
    }

    pub fn commit(&mut self, oid: &str) -> Checked<Option<LandedCommit>> {
        if let Some(known) = self.commits.get(oid) {
            return Ok(known.clone());
        }
        let output = self.go(git(self.folder, &["log", "-1", "--no-patch", "--format=%H%x00%s%x00%an%x00%ct", oid, "--"]))?;
        let commit = if output.succeeded() { summary(&output.text()) } else { None };
        self.commits.insert(oid.to_string(), commit.clone());
        Ok(commit)
    }

    fn message(&mut self, oid: &str) -> Checked<Option<Rc<Message>>> {
        if let Some(known) = self.messages.get(oid) {
            return Ok(known.clone());
        }
        let output = self.go(git(self.folder, &["log", "-1", "--no-patch", "--format=%s%x00%b", oid, "--"]))?;
        let message = output.succeeded().then(|| {
            let text = output.text();
            let mut fields = text.split('\0').map(str::to_string);
            Rc::new(Message { subject: fields.next().unwrap_or_default(), body: fields.next().unwrap_or_default() })
        });
        self.messages.insert(oid.to_string(), message.clone());
        Ok(message)
    }

    pub fn is_revert(&mut self, oid: &str) -> Checked<bool> {
        let message = self.message(oid)?;
        Ok(message.is_some_and(|message| message.subject.to_lowercase().starts_with("revert") || message.body.contains("This reverts commit")))
    }

    /// Whether the message says that something was taken out.
    pub fn announces_removal(&mut self, oid: &str) -> Checked<bool> {
        const WORDS: [&str; 8] = ["remove ", "delete ", "drop ", "undo ", "roll back", "rollback", "back out", "backout"];
        let subject = self.message(oid)?.map(|message| message.subject.to_lowercase()).unwrap_or_default();
        Ok(WORDS.iter().any(|word| subject.contains(word)))
    }

    /// Whether a commit put the version of a file there that another branch wrote without knowing this work.
    pub fn is_from_stale_branch(&mut self, state: &FileState, step: &Step, stretch_tip: &str) -> Checked<bool> {
        if is_nothing(&state.oid) || state.path.contains('\n') {
            return Ok(false);
        }
        let tips = match &self.branch_tips {
            Some(known) => known.clone(),
            None => Rc::new(self.lines(&["for-each-ref", "--format=%(objectname)", "refs/heads", "refs/remotes"])?),
        };
        self.branch_tips = Some(tips.clone());
        for tip in tips.iter() {
            self.check()?;
            if self.file(&state.path, tip)?.is_none_or(|there| there.oid != state.oid) || self.is_ancestor(stretch_tip, tip)? || self.is_ancestor(&step.oid, tip)? {
                continue;
            }
            if let Some(base) = self.merge_base(tip, &step.from)? {
                if self.file(&state.path, &base)?.is_none_or(|there| there.oid != state.oid) {
                    return Ok(true);
                }
            }
        }
        Ok(false)
    }
}

/// The first letters of the name of a commit, for a sentence.
pub fn short(oid: &str) -> &str {
    oid.get(..8).unwrap_or(oid)
}

/// The name that Git gives to something that is not there.
fn is_nothing(oid: &str) -> bool {
    oid.bytes().all(|byte| byte == b'0')
}

/// Reads what `diff-tree --raw -z` prints.
fn raw_files(output: &[u8]) -> Vec<RawFile> {
    let fields: Vec<String> = crate::git::names(output).collect();
    let mut found = Vec::new();
    let mut at = 0;
    while at + 1 < fields.len() {
        let columns: Vec<&str> = fields[at].strip_prefix(':').unwrap_or_default().split(' ').filter(|column| !column.is_empty()).collect();
        let [old_mode, new_mode, old_oid, new_oid, status] = columns[..] else {
            at += 1;
            continue;
        };
        let is_pair = status.starts_with(['R', 'C']);
        if is_pair && at + 2 >= fields.len() {
            break;
        }
        found.push(RawFile {
            path: fields[at + if is_pair { 2 } else { 1 }].clone(),
            old_path: status.starts_with('R').then(|| fields[at + 1].clone()),
            old_mode: old_mode.into(),
            new_mode: new_mode.into(),
            old_oid: old_oid.into(),
            new_oid: new_oid.into(),
        });
        at += if is_pair { 3 } else { 2 };
    }
    found
}

/// Reads the first line of `ls-tree -z`, unless it is a folder or another repository.
fn listed_file(output: &[u8], path: &str) -> Option<FileState> {
    let line = String::from_utf8_lossy(output.split(|byte| *byte == 0).next()?).into_owned();
    let fields: Vec<&str> = line.split_once('\t')?.0.split(' ').filter(|field| !field.is_empty()).collect();
    match fields[..] {
        [mode, "blob", oid] => Some(FileState { path: path.into(), mode: mode.into(), oid: oid.into() }),
        _ => None,
    }
}

fn summary(text: &str) -> Option<LandedCommit> {
    let fields: Vec<&str> = text.split('\0').map(|field| field.trim_matches(['\n', '\r'])).collect();
    let [oid, subject, author, seconds, ..] = fields[..] else { return None };
    Some(LandedCommit { oid: oid.into(), subject: subject.into(), author: author.into(), date: Date(seconds.parse().ok()?) })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn raw_changes_with_pairs_and_cut_ends() {
        let output = b":100644 100755 aaa bbb M\0run.sh\0:100644 100644 ccc ccc R100\0old name\0new\nname\0:000000 100644 000 ddd A\0added\0\
            :100644 100644 eee eee C075\0one\0two\0:100644 100644 fff fff R090\0alone\0";
        let files = raw_files(output);
        let told: Vec<_> = files.iter().map(|file| (file.path.as_str(), file.old_path.as_deref())).collect();
        assert_eq!(told, [("run.sh", None), ("new\nname", Some("old name")), ("added", None), ("two", None)]);
        assert!(files[2].is_added() && !files[2].is_deleted() && !files[0].is_submodule());
        assert_eq!(files[0].state(), FileState { path: "run.sh".into(), mode: "100755".into(), oid: "bbb".into() });
        assert!(raw_files(b"nonsense\0:1 2 3\0x\0").is_empty());
    }

    #[test]
    fn only_a_file_is_a_file() {
        assert_eq!(listed_file(b"100644 blob abc\ta b\0", "a b").map(|state| state.oid), Some("abc".into()));
        assert_eq!(listed_file(b"040000 tree abc\ta\0", "a"), None);
        assert_eq!(listed_file(b"160000 commit abc\ta\0", "a"), None);
        assert_eq!(listed_file(b"", "a"), None);
    }

    #[test]
    fn the_strangers_of_a_merge() {
        let parents = [("merge", vec!["old", "own"]), ("own", vec!["start"]), ("inner", vec!["own", "start"])];
        let route = Route {
            steps: vec![],
            members: ["start", "own", "merge", "inner"].map(String::from).into(),
            parents: parents.into_iter().map(|(oid, parents)| (oid.to_string(), parents.into_iter().map(String::from).collect())).collect(),
        };
        let merges: Vec<Step> = route.ignorant_merges().collect();
        assert_eq!(merges.iter().map(|step| (step.oid.as_str(), step.from.as_str())).collect::<Vec<_>>(), [("merge", "own")]);
        assert_eq!(route.strangers(&merges[0]).collect::<Vec<_>>(), ["old"]);
    }

    #[test]
    fn a_commit_from_the_log() {
        let commit = summary("abcdef0123\0Add tax\0Test\x001700000000\n").unwrap();
        assert_eq!((short(&commit.oid), commit.subject.as_str(), commit.date), ("abcdef01", "Add tax", Date(1_700_000_000.0)));
        assert!(summary("abc\0only").is_none() && short("abc") == "abc" && is_nothing("0000"));
    }
}
