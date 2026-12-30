//! The parts of the changes in a folder, and taking back one of them.

use super::question::{needed, Question};
use super::{answer, Answer, Core};
use crate::checkpoints::{index, snapshot::slashed, writer::is_git_folder};
use crate::error::{Error, Result, Why};
use crate::files::{self, Kind};
use crate::git::diff::{self, quoted, sha256, DiffFile, DiffHunk, FileStatus, LineKind};
use crate::git::{names, read_folder, FolderReading, Worktree};
use crate::path;
use crate::runner::{batches, git, Output};
use crate::task;
use serde::Serialize;
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::io::Read;
use std::path::PathBuf;
use std::sync::{Condvar, Mutex};
use std::time::Duration;

const NOTHING: &str = "0000000000000000000000000000000000000000";
const LONG: f64 = 60.0;
/// Of a file that Git does not know yet, or that something else took the place of.
const MOST_BYTES: usize = 512 * 1024;
const CHANGED: &str = "This section changed on disk. Reload changes before discarding it.";
const NOT_CLEAN: &str = "This part could not be taken back cleanly";

#[derive(Clone, Serialize)]
struct Part {
    id: String,
    header: String,
    old_start: usize,
    old_count: usize,
    new_start: usize,
    new_count: usize,
}

#[derive(Serialize)]
struct File {
    path: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    old_path: Option<String>,
    status: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    content_hash: Option<String>,
    parts: Vec<Part>,
}

/// One at a time in each folder, because the second one has to see what the first one did.
#[derive(Default)]
pub struct Turns {
    taken: Mutex<HashSet<String>>,
    free: Condvar,
}

struct Turn<'a>(&'a Turns, String);

impl Turns {
    fn take(&self, folder: &str) -> Result<Turn<'_>> {
        let key = path::key(folder);
        let mut taken = super::locked(&self.taken);
        while taken.contains(&key) {
            task::check()?;
            taken = self.free.wait_timeout(taken, Duration::from_millis(50)).unwrap_or_else(|broken| broken.into_inner()).0;
        }
        taken.insert(key.clone());
        Ok(Turn(self, key))
    }
}

impl Drop for Turn<'_> {
    fn drop(&mut self) {
        super::locked(&self.0.taken).remove(&self.1);
        self.0.free.notify_all();
    }
}

pub fn parts(question: &Question) -> Result<Answer> {
    let folder = match read_folder(question.place()?) {
        Err(Error::NotARepository(_)) => return answer(&json!({"is_repo": false, "files": []})),
        folder => folder?,
    };
    let own = Changes::new(&folder.worktree)?;
    let groups = grouped(own.files(&folder, asked_files(question)?.as_ref())?);
    let files = groups.into_iter().map(|group| {
        Ok(File {
            content_hash: own.content_hash(&group.path)?,
            parts: group.parts().into_iter().map(|(part, _, _)| part).collect(),
            old_path: group.files.iter().find_map(|file| file.old_path.clone()),
            status: match &group.files[..] {
                [only] => only.status.letter(),
                _ => "T",
            },
            path: group.path,
        })
    });
    answer(&json!({"is_repo": true, "files": files.collect::<Result<Vec<_>>>()?}))
}

pub fn undo_part(core: &Core, question: &Question) -> Result<Answer> {
    let place = question.place()?;
    let file = clean(needed(question.file.as_deref(), "a file")?)?;
    let id = needed(question.part_id.as_deref().or(question.part.as_deref()), "a part")?;
    let Some(expected) = &question.expected_hash else { return Err(Error::trouble("This question needs an expected hash.")) };
    let folder = read_folder(place)?;
    let _turn = core.turns.take(&folder.worktree.root)?;

    let own = Changes::new(&folder.worktree)?;
    let only = BTreeSet::from([file.clone()]);
    let group = grouped(own.files(&folder, Some(&only))?).into_iter().find(|group| group.path == file);
    let found = group.as_ref().and_then(|group| group.parts().into_iter().find(|(part, _, _)| part.id == id));
    let (Some(group), Some((_, changed, hunk))) = (&group, found) else { return Err(Error::trouble("This part is not in the file any more.")) };
    let hash = own.content_hash(&file)?;
    if hash != *expected {
        return Err(Error::trouble(CHANGED));
    }
    if group.files.len() != 1 || hash.is_some_and(|hash| hash == "dir" || hash.starts_with("special:")) {
        return Err(Error::trouble("This file changed type. Restore the file as a whole instead of taking back one part."));
    }
    own.take_back(&diff::single_hunk_patch(changed, hunk), changed, expected.as_deref())?;

    let rest = grouped(own.files(&folder, Some(&only))?).into_iter().find(|group| group.path == file);
    let rest: Vec<Part> = rest.iter().flat_map(|group| group.parts()).map(|(part, _, _)| part).collect();
    let mut said = json!({"path": file, "part_id": id, "parts": rest});
    if let Some(hash) = own.content_hash(&file)? {
        said["content_hash"] = hash.into();
    }
    answer(&said)
}

fn asked_files(question: &Question) -> Result<Option<BTreeSet<String>>> {
    let asked: Vec<&String> = match (&question.file, &question.files) {
        (Some(file), _) => vec![file],
        (None, Some(files)) => files.iter().collect(),
        (None, None) => return Ok(None),
    };
    asked.into_iter().map(|file| clean(needed(Some(file), "a file")?)).collect::<Result<_>>().map(Some)
}

/// The name that Git has for a file, and never one that leads out of the project or into what Git keeps there.
fn clean(raw: &str) -> Result<String> {
    let parts: Vec<&str> = raw.split('/').filter(|part| !matches!(*part, "" | ".")).collect();
    let is_outside = |part: &&str| *part == ".." || is_git_folder(part) || (cfg!(windows) && part.contains(['\\', ':']));
    if raw.starts_with('/') || raw.contains('\0') || parts.is_empty() || parts.iter().any(is_outside) {
        return Err(outside());
    }
    Ok(parts.join("/"))
}

fn outside() -> Error {
    Error::because("This file is outside of the project.", Why::Outside)
}

fn unreadable(name: &str) -> Error {
    Error::trouble(format!("Could not read {name}."))
}

/// All changes of one file. A file that became a link is deleted and added again.
struct Group {
    path: String,
    files: Vec<DiffFile>,
}

fn grouped(files: Vec<DiffFile>) -> Vec<Group> {
    let mut groups: BTreeMap<String, Vec<DiffFile>> = BTreeMap::new();
    for file in files {
        groups.entry(file.path.clone()).or_default().push(file);
    }
    groups.into_iter().map(|(path, files)| Group { path, files }).collect()
}

impl Group {
    fn parts(&self) -> Vec<(Part, &DiffFile, &DiffHunk)> {
        let mut seen: HashMap<Vec<u8>, u64> = HashMap::new();
        let hunks = self.files.iter().flat_map(|file| file.hunks.iter().map(move |hunk| (file, hunk)));
        let named = hunks.map(|(file, hunk)| {
            let mut key = self.key(hunk);
            let count = seen.entry(key.clone()).or_default();
            key.push(b'#');
            key.extend_from_slice(&count.to_be_bytes());
            *count += 1;
            let part = Part {
                id: sha256(&key),
                header: hunk.header.clone(),
                old_start: hunk.old_start,
                old_count: hunk.old_count,
                new_start: hunk.new_start,
                new_count: hunk.new_count,
            };
            (part, file, hunk)
        });
        named.collect()
    }

    /// What a part is known by, wherever it is in the file. Each text has its length in front, so that no two parts read the
    /// same.
    fn key(&self, hunk: &DiffHunk) -> Vec<u8> {
        let mut key = Vec::new();
        let mut add = |tag: u8, text: &str| {
            key.push(tag);
            key.extend_from_slice(&(text.len() as u64).to_be_bytes());
            key.extend_from_slice(text.as_bytes());
        };
        add(b'P', &self.path);
        for (kind, tag) in [(LineKind::Deletion, b'-'), (LineKind::Addition, b'+')] {
            for line in hunk.lines.iter().filter(|line| line.kind == kind) {
                add(tag, line.text.strip_suffix('\r').unwrap_or(&line.text));
            }
        }
        key
    }
}

/// The changes of one folder since its last commit, always cut into the same parts.
struct Changes<'a> {
    folder: &'a Worktree,
    /// Before the first commit, everything is compared with the empty tree, so that files that were added and then edited
    /// match the disk.
    base: String,
}

impl Changes<'_> {
    fn new(folder: &Worktree) -> Result<Changes<'_>> {
        let base = match folder.head {
            Some(_) => "HEAD".to_string(),
            None => git(folder.folder(), &["hash-object", "-t", "tree", "--stdin"]).input("").expected()?.line(),
        };
        Ok(Changes { folder, base })
    }

    fn file(&self, name: &str) -> PathBuf {
        path::join(&self.folder.root, name)
    }

    fn git<S: AsRef<str>>(&self, args: &[S]) -> Result<Output> {
        whole(git(self.folder.folder(), args).limit(LONG).go()?)
    }

    fn files(&self, folder: &FolderReading, only: Option<&BTreeSet<String>>) -> Result<Vec<DiffFile>> {
        let is_asked = |path: &String| only.is_none_or(|only| only.contains(path));
        // Without the names, so that a renamed file is found in the same way when only one file is asked for.
        let mut files = match self.diff(&[]) {
            Err(Error::CommandFailed { words, .. }) if words.contains("unsupported file type") => {
                let special = self.special_files()?;
                let without: Vec<String> = special.iter().map(|path| format!(":(top,exclude,literal){path}")).collect();
                let mut files = self.diff(&without)?;
                for path in special.iter().filter(|path| is_asked(path)) {
                    files.push(self.deleted(path)?);
                }
                files
            }
            files => files?,
        };
        files.retain(|file| is_asked(&file.path));
        // `git rm --cached` leaves the file where it was, and `git diff HEAD` says that it is deleted.
        let count = |path: &str| files.iter().filter(|file| file.path == path).count();
        let deleted: Vec<String> = files.iter().filter(|file| file.status == FileStatus::Deleted).map(|file| file.path.clone()).collect();
        let deleted: Vec<String> = deleted.into_iter().filter(|path| count(path) == 1).collect();
        let different: HashSet<String> = self.different_from_head(deleted.clone())?.into_iter().collect();
        let still_there: HashSet<String> = deleted.into_iter().filter(|path| !different.contains(path)).collect();
        files.retain(|file| !still_there.contains(&file.path));
        let mut known: HashSet<String> = files.iter().map(|file| file.path.clone()).chain(still_there).collect();
        for path in self.untracked(folder, only)? {
            if known.insert(path.clone()) {
                files.extend(self.new_file(&path)?);
            }
        }
        Ok(files)
    }

    fn diff(&self, without: &[String]) -> Result<Vec<DiffFile>> {
        let mut args = vec![
            "-c", "core.quotePath=false", "-c", "core.safecrlf=false", "diff", &self.base, "--no-ext-diff", "--no-textconv", "--no-color", "--full-index", "-U3",
            "--inter-hunk-context=0", "-M", "--src-prefix=a/", "--dst-prefix=b/", "--submodule=short", "--no-relative",
        ];
        if !without.is_empty() {
            args.extend(["--", "."]);
            args.extend(without.iter().map(String::as_str));
        }
        let mut command = git(self.folder.folder(), &args).limit(LONG).most(256 * 1024 * 1024);
        if !without.is_empty() {
            command = command.with_patterns();
        }
        Ok(diff::parse(&whole(command.go()?)?.stdout))
    }

    /// Files of Git in whose place there is now something that is no file, such as a pipe.
    fn special_files(&self) -> Result<Vec<String>> {
        let known: BTreeSet<String> = names(&self.git(&["ls-files", "-z"])?.stdout).collect();
        Ok(known.into_iter().filter(|name| matches!(files::kind(&self.file(name)), Ok(Some(Kind::Special(_))))).collect())
    }

    /// Git says nothing about a file with something special in its place, so this is what it would say when it was gone.
    fn deleted(&self, path: &str) -> Result<DiffFile> {
        let without_text = || DiffFile {
            path: path.to_string(),
            old_path: None,
            status: FileStatus::Deleted,
            old_blob: NOTHING.into(),
            new_blob: NOTHING.into(),
            is_binary: false,
            header_lines: vec![],
            hunks: vec![],
        };
        let entry = match self.folder.head {
            Some(_) => self.entries(&[path.to_string()])?.remove(path),
            None => None,
        };
        let Some((mode, oid)) = entry else { return Ok(without_text()) };
        let content = git(self.folder.folder(), &["cat-file", "blob", &oid]).limit(LONG).most(MOST_BYTES).go()?;
        if !content.succeeded() || content.is_cut || content.stdout.is_empty() || is_binary(&content.stdout) {
            return Ok(without_text());
        }
        let (old, new) = (quoted("a", path), quoted("b", path));
        let lines = diff::lines(&content.stdout).len();
        let range = if lines == 1 { "-1".to_string() } else { format!("-1,{lines}") };
        let head = format!("diff --git {old} {new}\ndeleted file mode {mode}\nindex {oid}..{NOTHING}\n--- {old}\t\n+++ /dev/null\n@@ {range} +0,0 @@\n");
        Ok(diff::parse(&whole_text(head, b'-', &content.stdout)).pop().unwrap_or_else(without_text))
    }

    /// Mode and content of files in the last commit.
    fn entries(&self, paths: &[String]) -> Result<HashMap<String, (String, String)>> {
        let mut entries = HashMap::new();
        for batch in batches(paths, 500) {
            let args: Vec<&str> = ["ls-tree", "-r", "-z", "HEAD", "--"].into_iter().chain(batch.iter().map(String::as_str)).collect();
            for record in names(&self.git(&args)?.stdout) {
                let Some((info, path)) = record.split_once('\t') else { continue };
                if let [mode, "blob", oid] = info.split(' ').filter(|part| !part.is_empty()).collect::<Vec<_>>()[..] {
                    entries.insert(path.to_string(), (mode.to_string(), oid.to_string()));
                }
            }
        }
        Ok(entries)
    }

    fn untracked(&self, folder: &FolderReading, only: Option<&BTreeSet<String>>) -> Result<Vec<String>> {
        let list = |paths: &[String]| {
            let args: Vec<&str> = ["ls-files", "--others", "--exclude-standard", "-z"].into_iter().chain(["--"]).chain(paths.iter().map(String::as_str)).collect();
            Ok::<_, Error>(names(&self.git(&args)?.stdout).collect::<Vec<_>>())
        };
        let mut found: BTreeSet<String> = BTreeSet::new();
        match only {
            Some(only) => {
                for batch in batches(&only.iter().cloned().collect::<Vec<_>>(), 500) {
                    found.extend(list(batch)?.into_iter().filter(|path| only.contains(path)));
                }
            }
            None => found.extend(list(&[])?.into_iter().filter(|path| !folder.heaps.contains(path))),
        }
        self.different_from_head(found.into_iter().collect())
    }

    /// Files that were taken out of the index with `git rm --cached` are untracked now, although nothing changed in them.
    fn different_from_head(&self, paths: Vec<String>) -> Result<Vec<String>> {
        if self.folder.head.is_none() || paths.is_empty() {
            return Ok(paths);
        }
        let paths: Vec<String> = paths.into_iter().filter(|path| !path.ends_with('/')).collect();
        let entries = self.entries(&paths)?;
        let (mut same, mut to_hash) = (HashSet::new(), Vec::new());
        for path in paths.iter().filter(|path| entries.contains_key(*path)) {
            let (mode, oid) = &entries[path];
            let Some(kind) = files::kind(&self.file(path)).map_err(|_| unreadable(path))? else { continue };
            self.require_inside(path)?;
            match kind {
                // Without the right to make links, Git writes a file with the name of the target.
                Kind::File if cfg!(windows) && mode == "120000" => {
                    if self.oid_of(&read_file(&self.file(path), path)?)? == *oid {
                        same.insert(path.clone());
                    }
                }
                Kind::File if mode == self.mode_of(path) || cfg!(windows) => to_hash.push(path.clone()),
                Kind::Link if mode == "120000" => {
                    if self.oid_of(&self.link_target(path)?)? == *oid {
                        same.insert(path.clone());
                    }
                }
                _ => {}
            }
        }
        for (path, oid) in self.oids_of_files(&to_hash)? {
            if entries[&path].1 == oid {
                same.insert(path);
            }
        }
        Ok(paths.into_iter().filter(|path| !same.contains(path)).collect())
    }

    fn mode_of(&self, path: &str) -> &'static str {
        if files::is_executable(&self.file(path)) { "100755" } else { "100644" }
    }

    fn oid_of(&self, content: &[u8]) -> Result<String> {
        Ok(git(self.folder.folder(), &["hash-object", "--no-filters", "--stdin"]).input(content).limit(LONG).go()?.line())
    }

    fn oids_of_files(&self, paths: &[String]) -> Result<Vec<(String, String)>> {
        // Git reads these letters in its own way when it reads names line by line.
        let (odd, simple): (Vec<String>, Vec<String>) = paths.iter().cloned().partition(|path| path.contains(['\n', '\r']) || path.starts_with('"'));
        let mut alone = odd;
        let mut found = Vec::new();
        if !simple.is_empty() {
            let output = git(self.folder.folder(), &["hash-object", "--stdin-paths"]).input(simple.join("\n") + "\n").limit(LONG).go()?;
            let oids: Vec<String> = output.text().lines().map(str::to_string).collect();
            if output.succeeded() && !output.is_cut && oids.len() == simple.len() {
                found.extend(simple.into_iter().zip(oids));
            } else {
                alone.extend(simple);
            }
        }
        for path in alone {
            let output = git(self.folder.folder(), &["hash-object", "--", &path]).limit(LONG).go()?;
            if output.succeeded() {
                found.push((path, output.line()));
            }
        }
        Ok(found)
    }

    /// The change that a new file is, with exactly its line endings, so that Git finds the same on the disk.
    fn new_file(&self, path: &str) -> Result<Option<DiffFile>> {
        let place = self.file(path);
        let Some(kind) = files::kind(&place).map_err(|_| unreadable(path))? else { return Ok(None) };
        self.require_inside(path)?;
        if kind != Kind::File {
            return Ok(None);
        }
        let size = place.metadata().map_err(|_| unreadable(path))?.len();
        let mut file = DiffFile {
            path: path.to_string(),
            old_path: None,
            status: FileStatus::Untracked,
            old_blob: NOTHING.into(),
            new_blob: format!("large-{size}"),
            is_binary: false,
            header_lines: vec![],
            hunks: vec![],
        };
        if size > MOST_BYTES as u64 {
            return Ok(Some(file));
        }
        let content = read_file(&place, path)?;
        if content.len() > MOST_BYTES {
            file.new_blob = "large".into();
            return Ok(Some(file));
        }
        file.new_blob = sha256(&content);
        if is_binary(&content) {
            (file.is_binary, file.status) = (true, FileStatus::Binary);
        }
        if file.is_binary || content.is_empty() {
            return Ok(Some(file));
        }
        let (old, new) = (quoted("a", path), quoted("b", path));
        let count = diff::lines(&content).len();
        let head = format!("diff --git {old} {new}\nnew file mode {}\n--- /dev/null\n+++ {new}\t\n@@ -0,0 +1,{count} @@\n", self.mode_of(path));
        let read = diff::parse(&whole_text(head, b'+', &content)).pop();
        Ok(read.map(|read| DiffFile { status: FileStatus::Untracked, new_blob: file.new_blob, ..read }))
    }

    /// A mark for what is on the disk now. A link and a folder never look like a file with the same bytes.
    fn content_hash(&self, path: &str) -> Result<Option<String>> {
        let place = self.file(path);
        let Some(kind) = files::kind(&place).map_err(|_| unreadable(path))? else { return Ok(None) };
        self.require_inside(path)?;
        Ok(Some(match kind {
            Kind::Link => format!("symlink:{}", sha256(&self.link_target(path)?)),
            Kind::Folder => "dir".to_string(),
            Kind::Special(number) => format!("special:{number}"),
            Kind::File => match files::hash(&place) {
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
                hash => hash.map_err(|_| unreadable(path))?,
            },
        }))
    }

    fn link_target(&self, path: &str) -> Result<Vec<u8>> {
        std::fs::read_link(self.file(path)).map(|target| slashed(&target).into_bytes()).map_err(|_| unreadable(path))
    }

    /// Whether no link on the way leads out of the project.
    fn require_inside(&self, path: &str) -> Result<()> {
        let parent = path::parent(&self.file(path).to_string_lossy());
        if path::below(&path::real(&self.folder.root), &path::real(&parent)).is_some() { Ok(()) } else { Err(outside()) }
    }

    fn take_back(&self, patch: &[u8], file: &DiffFile, expected: Option<&str>) -> Result<()> {
        let is_staged = file.status != FileStatus::Untracked && self.is_staged(&file.path)?;
        if !is_staged {
            return self.take_back_on_disk(patch, &file.path, expected);
        }
        let mut is_only_on_disk = false;
        let result = index::update(self.folder, |index| {
            let apply = |options: &[&str]| {
                let args: Vec<&str> = ["apply", "--cached"].iter().chain(options).copied().chain(["--whitespace=nowarn", "-"]).collect();
                git(self.folder.folder(), &args).var("GIT_INDEX_FILE", &index.to_string_lossy()).input(patch).go()
            };
            if apply(&["-R"])?.succeeded() {
                return self.take_back_on_disk(patch, &file.path, expected);
            }
            if !apply(&["--check"])?.succeeded() {
                return Err(Error::trouble("This part has different staged and unstaged changes. Unstage the file before taking it back."));
            }
            self.take_back_on_disk(patch, &file.path, expected)?;
            is_only_on_disk = true;
            // The index has nothing of this part, so it stays as it is.
            Err(Error::Cancelled)
        });
        if is_only_on_disk { Ok(()) } else { result }
    }

    fn is_staged(&self, path: &str) -> Result<bool> {
        let output = git(self.folder.folder(), &["diff", "--cached", "--quiet", &self.base, "--", path]).limit(LONG).go()?;
        match output.code {
            1 if !output.is_timed_out && !output.is_cancelled && output.signal.is_none() => Ok(true),
            _ => whole(output).map(|_| false),
        }
    }

    fn take_back_on_disk(&self, patch: &[u8], path: &str, expected: Option<&str>) -> Result<()> {
        task::check()?;
        let is_as_expected = || Ok::<_, Error>(self.content_hash(path)?.as_deref() == expected);
        if !is_as_expected()? {
            return Err(Error::trouble(CHANGED));
        }
        let mut args = vec!["apply", "-R", "--whitespace=nowarn", "-"];
        if self.has_plain_line_ends(path) {
            // Git would write the whole file with the line ends of Windows, although nobody asked for that.
            args.splice(0..0, ["-c", "core.autocrlf=input"]);
        }
        let output = git(self.folder.folder(), &args).input(patch).go()?;
        let words = output.complaint();
        if !output.succeeded() {
            return Err(Error::trouble(match words.trim() {
                "" => format!("{NOT_CLEAN}."),
                words => format!("{NOT_CLEAN}: {words}"),
            }));
        }
        // Git only warns when it cannot remove a file that another program has open.
        if is_as_expected()? {
            return Err(Error::trouble(format!("{NOT_CLEAN}: Another program has {path} open.")));
        }
        Ok(())
    }

    fn has_plain_line_ends(&self, path: &str) -> bool {
        cfg!(windows) && std::fs::read(self.file(path)).is_ok_and(|content| !content.windows(2).any(|pair| pair == b"\r\n"))
    }
}

/// The output of a command that has to succeed, and all of it.
fn whole(mut output: Output) -> Result<Output> {
    if output.is_timed_out {
        return Err(Error::TimedOut { program: std::mem::take(&mut output.program), seconds: LONG });
    }
    if !output.succeeded() || output.is_cut { Err(output.failure()) } else { Ok(output) }
}

/// Null bytes near the start, as Git decides it.
fn is_binary(content: &[u8]) -> bool {
    content[..content.len().min(8192)].contains(&0)
}

/// A patch in which every line of a file is new, or none is left.
fn whole_text(head: String, sign: u8, content: &[u8]) -> Vec<u8> {
    let mut patch = head.into_bytes();
    for line in diff::lines(content) {
        patch.push(sign);
        patch.extend_from_slice(line);
        patch.push(b'\n');
    }
    if !content.ends_with(b"\n") {
        patch.extend_from_slice(b"\\ No newline at end of file\n");
    }
    patch
}

fn read_file(place: &std::path::Path, name: &str) -> Result<Vec<u8>> {
    let mut content = Vec::new();
    let file = files::open(place).map_err(|_| unreadable(name))?;
    file.take(MOST_BYTES as u64 + 1).read_to_end(&mut content).map_err(|_| unreadable(name))?;
    Ok(content)
}
