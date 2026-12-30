//! Reads a worktree without ever writing to its index, HEAD or files.

use super::pack;
use crate::error::{Error, Result};
use crate::files;
use crate::git::{names, FileHeaps, Worktree};
use crate::path::{self, TemporaryFolder};
use crate::runner::{git, Output};
use crate::secrets::looks_secret;
use crate::task;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use uuid::Uuid;

/// Everything needed to say whether two moments of a worktree are identical.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Snapshot {
    /// Tree of all tracked and untracked files, as Git would commit them.
    pub tree: String,
    /// Files whose bytes on disk differ from what Git would check out (line endings, filters), by exact blob.
    pub exact_blobs: BTreeMap<String, String>,
    /// Permission bits that Git does not record, for example 0600 on a key file.
    pub modes: BTreeMap<String, u16>,
    /// Submodules and nested repositories found in the worktree.
    pub nested: Vec<String>,
    /// What was counted and not read.
    pub heaps: FileHeaps,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum StagingForm {
    /// No index file existed.
    Empty,
    /// Fully described by a tree.
    Tree,
    /// Needs the original index file: conflicts, intent-to-add, assume-unchanged or skip-worktree entries.
    Raw,
}

/// What the staging area looked like when a checkpoint was taken.
pub struct Staging {
    pub form: StagingForm,
    /// Tree of the staged content, nothing while there are unresolved conflicts.
    pub tree: Option<String>,
    /// Exact copy of the index file, for states that a tree cannot describe.
    pub raw_blob: Option<String>,
    /// Tree that keeps the blobs of conflicted entries alive.
    pub conflict_tree: Option<String>,
    /// Tree of the entries without conflicts, when there is no tree of everything.
    pub resolved_tree: Option<String>,
}

impl Staging {
    fn new(form: StagingForm) -> Staging {
        Staging { form, tree: None, raw_blob: None, conflict_tree: None, resolved_tree: None }
    }
}

#[derive(Debug, Serialize, Deserialize)]
pub struct SidecarState {
    pub modes: BTreeMap<String, u16>,
    pub staging: StagingForm,
    pub version: u32,
}

/// As much content as is in memory at once, unless a single file is larger.
const TOGETHER: usize = 128 * 1024 * 1024;

/// Adding a large repository for the first time can take minutes on a cold cache.
pub const LONG: f64 = 900.0;

pub struct Snapshotter<'a> {
    pub worktree: &'a Worktree,
    /// For every Git call, for example to write objects somewhere else.
    pub vars: Vec<(String, String)>,
    /// Nothing that it writes is kept, so it can end at any time.
    is_for_looking: bool,
}

/// One call of Git that has to succeed.
#[derive(Default)]
pub struct Call<'a> {
    pub index: Option<&'a Path>,
    pub vars: Vec<(String, String)>,
    pub input: Option<Vec<u8>>,
    pub has_patterns: bool,
}

pub fn joined<S: AsRef<str>>(items: impl IntoIterator<Item = S>) -> Vec<u8> {
    let mut data = Vec::new();
    for item in items {
        data.extend_from_slice(item.as_ref().as_bytes());
        data.push(0);
    }
    data
}

/// The way Git wants paths in its files and options.
pub fn slashed(path: &Path) -> String {
    let path = path.to_string_lossy();
    if cfg!(windows) { path.replace('\\', "/") } else { path.into_owned() }
}

/// A folder for objects that reads through to those of a repository, so that nothing is written there.
pub fn make_objects(folder: &Path, common_dir: &str) -> Result<PathBuf> {
    let objects = folder.join("objects");
    std::fs::create_dir_all(objects.join("info"))?;
    std::fs::write(objects.join("info").join("alternates"), format!("{}/objects\n", slashed(Path::new(common_dir))))?;
    Ok(objects)
}

impl<'a> Snapshotter<'a> {
    pub fn new(worktree: &'a Worktree) -> Snapshotter<'a> {
        Snapshotter { worktree, vars: Vec::new(), is_for_looking: false }
    }

    /// Writes objects to a folder that is thrown away.
    pub fn with_objects(worktree: &'a Worktree, objects: &Path) -> Snapshotter<'a> {
        Snapshotter { worktree, vars: vec![("GIT_OBJECT_DIRECTORY".into(), objects.to_string_lossy().into_owned())], is_for_looking: true }
    }

    fn live_index(&self) -> PathBuf {
        Path::new(&self.worktree.git_dir).join("index")
    }

    pub fn file(&self, name: &str) -> PathBuf {
        path::join(&self.worktree.root, name)
    }

    pub fn try_git<S: AsRef<str>>(&self, args: &[S], call: Call) -> Result<Output> {
        let all: Vec<&str> = ["-c", "core.safecrlf=false", "-c", "core.splitIndex=false"].into_iter().chain(args.iter().map(AsRef::as_ref)).collect();
        let mut command = git(self.worktree.folder(), &all).with(&self.vars).with(&call.vars).limit(LONG).most(1024 * 1024 * 1024);
        if let Some(index) = call.index {
            command = command.var("GIT_INDEX_FILE", &index.to_string_lossy());
        }
        if let Some(input) = call.input {
            command = command.input(input);
        }
        if call.has_patterns {
            command = command.with_patterns();
        }
        if self.is_for_looking {
            command = command.stoppable();
        }
        let mut output = command.go()?;
        output.program = format!("git {}", args.first().map_or("", AsRef::as_ref));
        Ok(output)
    }

    pub fn git<S: AsRef<str>>(&self, args: &[S], call: Call) -> Result<Vec<u8>> {
        let output = self.try_git(args, call)?;
        if output.is_timed_out {
            return Err(Error::TimedOut { program: output.program, seconds: LONG });
        }
        if !output.succeeded() || output.is_cut {
            return Err(output.failure());
        }
        Ok(output.stdout)
    }

    pub fn line<S: AsRef<str>>(&self, args: &[S], call: Call) -> Result<String> {
        Ok(String::from_utf8_lossy(&self.git(args, call)?).trim().to_string())
    }

    pub fn names<S: AsRef<str>>(&self, args: &[S], index: Option<&Path>) -> Result<Vec<String>> {
        Ok(names(&self.git(args, Call { index, ..Default::default() })?).collect())
    }

    /// Reads many blobs with few calls of Git, never more of them at once than fit well into memory.
    pub fn blobs(&self, blobs: &[&str], mut take: impl FnMut(usize, &[u8]) -> Result<()>) -> Result<()> {
        if blobs.is_empty() {
            return Ok(());
        }
        let missing = || Error::Verification("Git could not read a file from the checkpoint.".into());
        let asked = |blobs: &[&str]| Call { input: Some(blobs.iter().map(|blob| format!("{blob}\n")).collect::<String>().into_bytes()), ..Default::default() };
        let sizes = self.line(&["cat-file", "--batch-check=%(objectsize)"], asked(blobs))?;
        let sizes = sizes.lines().map(|size| size.parse::<usize>().map_err(|_| missing())).collect::<Result<Vec<_>>>()?;
        if sizes.len() != blobs.len() {
            return Err(missing());
        }
        let mut start = 0;
        while start < blobs.len() {
            let mut end = start + 1;
            let mut together = sizes[start];
            while end < blobs.len() && together + sizes[end] <= TOGETHER {
                together += sizes[end];
                end += 1;
            }
            let output = self.git(&["cat-file", "--batch=%(objectsize)"], asked(&blobs[start..end]))?;
            let mut rest = output.as_slice();
            for (index, size) in sizes[start..end].iter().enumerate() {
                let header = memchr::memchr(b'\n', rest).ok_or_else(missing)? + 1;
                let content = rest.get(header..header + size).ok_or_else(missing)?;
                take(start + index, content)?;
                rest = rest.get(header + size + 1..).ok_or_else(missing)?;
            }
            start = end;
        }
        Ok(())
    }

    /// Changes marks or entries of a private index for a list of files.
    pub fn update_index<S: AsRef<str>>(&self, option: &str, files: impl IntoIterator<Item = S>, index: &Path) -> Result<()> {
        self.git(&["update-index", option, "-z", "--stdin"], Call { index: Some(index), input: Some(joined(files)), ..Default::default() }).map(|_| ())
    }

    /// Writes the current files into a private index and returns their tree. With `is_detailed`, also records what a Git
    /// tree cannot hold. The index stays when the caller says where.
    pub fn snapshot(&self, scratch: &Path, is_detailed: bool, without_heaps: bool, kept_index: Option<&Path>) -> Result<Snapshot> {
        let own = scratch.join(format!("worktree-{}.index", Uuid::new_v4()));
        let result = self.snapshot_with(kept_index.unwrap_or(&own), is_detailed, without_heaps);
        let _ = std::fs::remove_file(&own);
        result
    }

    fn snapshot_with(&self, index: &Path, is_detailed: bool, without_heaps: bool) -> Result<Snapshot> {
        let live = self.live_index();
        let has_live_index = live.exists();
        if has_live_index {
            files::copy_file(&live, index)?;
        }
        let look = || {
            task::both(
                || self.names(&["ls-files", "-o", "--exclude-standard", "-z"], Some(index)),
                || self.names(&["diff-files", "--name-only", "--ignore-submodules=dirty", "-z"], Some(index)),
            )
        };
        // Most of the time nothing in the index has to change first, and then all three questions can be asked at once.
        let entries = || if has_live_index { self.tagged_entries(index) } else { Ok(Vec::new()) };
        let (entries, mut seen) = task::both(entries, look);
        if self.prepare(&entries?, index)? {
            seen = look();
        }
        let (untracked, changed) = seen;
        // Git reports a nested repository as one path that ends in a slash. Adding it would store only a pointer to its HEAD
        // (or fail when it has no commits), so it is left out and reported instead.
        let (nested, untracked): (Vec<String>, Vec<String>) = untracked?.into_iter().partition(|path| path.ends_with('/'));
        let visible: Vec<String> = untracked.into_iter().filter(|path| !looks_secret(path)).collect();
        let heaps = if without_heaps { FileHeaps::among(&visible, &self.worktree.root) } else { FileHeaps::default() };
        let changed = changed?;
        let wanted: Vec<&String> = visible.iter().filter(|path| !heaps.contains(path)).collect();
        pack::store_together(self, &changed.iter().chain(wanted.iter().copied()).collect::<Vec<_>>())?;
        // Never everything at once, or a secret made after the list would be read as well.
        if !changed.is_empty() {
            self.add(&["-u"], None, index, is_detailed)?;
        }
        if !wanted.is_empty() {
            self.add(&["--pathspec-from-file=-", "--pathspec-file-nul"], Some(joined(wanted)), index, is_detailed)?;
        }

        let mut result = Snapshot { tree: self.line(&["write-tree"], Call { index: Some(index), ..Default::default() })?, heaps, ..Default::default() };
        if !is_detailed {
            return Ok(result);
        }
        let entries = self.staged_entries(index)?;
        let submodules = entries.iter().filter(|entry| entry.mode == "160000").map(|entry| entry.path.clone());
        result.nested = nested.iter().map(|path| path.trim_end_matches('/').to_string()).chain(submodules).collect();
        result.nested.sort();
        for entry in entries.iter().filter(|entry| entry.is_regular()) {
            let Some(mode) = permissions(&self.file(&entry.path)) else { continue };
            let usual = (if mode & 0o100 != 0 { 0o777 } else { 0o666 }) & !creation_mask();
            if mode != usual {
                result.modes.insert(entry.path.clone(), mode);
            }
        }
        result.exact_blobs = self.store_converted(&entries, index)?;
        Ok(result)
    }

    /// On Windows a program can keep others from reading its file. A saved state must have every file, so it waits a moment
    /// and then says so. For looking only, the others are enough.
    fn add(&self, options: &[&str], input: Option<Vec<u8>>, index: &Path, needs_all: bool) -> Result<()> {
        let args: Vec<&str> = ["add", "--sparse"].into_iter().chain(options.iter().copied()).collect();
        let call = || Call { index: Some(index), input: input.clone(), ..Default::default() };
        let mut result = self.git(&args, call());
        if cfg!(windows) && matches!(result, Err(Error::CommandFailed { .. })) {
            if needs_all {
                std::thread::sleep(std::time::Duration::from_millis(400));
                result = self.git(&args, call());
            } else {
                let lenient: Vec<&str> = args.iter().copied().chain(["--ignore-errors"]).collect();
                return self.try_git(&lenient, call()).map(|_| ());
            }
        }
        result.map(|_| ())
    }

    /// Takes secret entries out of a private index, so that staged secrets never reach a saved state.
    pub fn remove_secrets(&self, index: &Path) -> Result<()> {
        if !index.exists() {
            return Ok(());
        }
        let secrets: BTreeSet<String> = self.names(&["ls-files", "-z"], Some(index))?.into_iter().filter(|path| looks_secret(path)).collect();
        if secrets.is_empty() { Ok(()) } else { self.update_index("--force-remove", secrets, index) }
    }

    /// Makes a private index ready before anything is added, and says whether something had to change. `git add` skips files
    /// marked assume-unchanged or skip-worktree. That would silently leave local edits out, so the marks are dropped. Secrets
    /// go, so that their bytes are never turned into objects.
    fn prepare(&self, entries: &[(char, String)], index: &Path) -> Result<bool> {
        let chosen = |is_chosen: &dyn Fn(char, &str) -> bool| entries.iter().filter(|(tag, path)| is_chosen(*tag, path)).map(|(_, path)| path).collect::<BTreeSet<_>>();
        let changes = [
            ("--no-assume-unchanged", chosen(&|tag, _| tag.is_lowercase())),
            ("--no-skip-worktree", chosen(&|tag, path| matches!(tag, 'S' | 's') && files::exists(&self.file(path)))),
            ("--force-remove", chosen(&|_, path| looks_secret(path))),
        ];
        let mut is_changed = false;
        for (option, files) in changes.into_iter().filter(|(_, files)| !files.is_empty()) {
            self.update_index(option, files, index)?;
            is_changed = true;
        }
        Ok(is_changed)
    }

    /// Entries of `git ls-files -v`: a status letter and a path.
    pub fn tagged_entries(&self, index: &Path) -> Result<Vec<(char, String)>> {
        let lines = self.names(&["ls-files", "-v", "-z"], Some(index))?;
        Ok(lines.iter().filter_map(|line| line.split_once(' ')).filter_map(|(tag, path)| Some((tag.chars().next()?, path.to_string()))).collect())
    }

    fn staged_entries(&self, index: &Path) -> Result<Vec<Entry>> {
        let lines = self.names(&["ls-files", "-s", "-z"], Some(index))?;
        let entries = lines.iter().filter_map(|line| {
            let (info, path) = line.split_once('\t')?;
            let mut info = info.split(' ');
            Some(Entry { mode: info.next()?.to_string(), blob: info.next()?.to_string(), path: path.to_string() })
        });
        Ok(entries.collect())
    }

    /// Stores the exact bytes of files that Git would write back differently from how they are now.
    fn store_converted(&self, entries: &[Entry], index: &Path) -> Result<BTreeMap<String, String>> {
        let conversion = self.conversion()?;
        let has_attributes = conversion.has_attributes || entries.iter().any(|entry| is_attributes(&entry.path));
        if !has_attributes && !conversion.is_auto && !conversion.is_input {
            return Ok(BTreeMap::new());
        }
        let regular = joined(entries.iter().filter(|entry| entry.is_regular()).map(|entry| &entry.path));
        let (attributes, endings) = task::both(
            || {
                if !has_attributes {
                    return Ok::<_, Error>(Vec::new());
                }
                let args = ["check-attr", "--stdin", "-z", "filter", "ident", "working-tree-encoding"];
                Ok(names(&self.git(&args, Call { index: Some(index), input: Some(regular), ..Default::default() })?).collect::<Vec<_>>())
            },
            || self.names(&["ls-files", "--eol", "-z"], Some(index)),
        );

        let endings = endings?;
        let changes = || endings.iter().filter_map(|line| line.split_once('\t')).filter(|(info, _)| conversion.changes(info));
        let mut converted: BTreeSet<String> = changes().map(|(_, path)| path.to_string()).collect();
        // A file whose lines end with LF in both places is already there as it is.
        let mut unchanged: BTreeSet<&str> = changes().filter(|(info, _)| info.split_whitespace().take(2).eq(["i/lf", "w/lf"])).map(|(_, path)| path).collect();
        let attributes = attributes?;
        for attribute in attributes.chunks_exact(3) {
            // Git LFS always reproduces the original bytes, and its files are the ones too big to copy.
            if !matches!(attribute[2].as_str(), "unspecified" | "unset" | "lfs") {
                converted.insert(attribute[0].clone());
                unchanged.remove(attribute[0].as_str());
            }
        }
        let mut result: BTreeMap<String, String> =
            entries.iter().filter(|entry| unchanged.contains(entry.path.as_str())).map(|entry| (entry.path.clone(), entry.blob.clone())).collect();
        converted.retain(|name| !result.contains_key(name));

        // One path per line, so names with a line break go through on their own.
        let (simple, odd): (Vec<String>, Vec<String>) =
            converted.into_iter().filter(|name| files::is_file(&self.file(name))).partition(|name| !name.contains(['\n', '\r']) && !name.starts_with('"'));
        if !simple.is_empty() {
            let input = simple.iter().map(|name| format!("{name}\n")).collect::<String>().into_bytes();
            let output = self.git(&["hash-object", "-w", "--no-filters", "--stdin-paths"], Call { input: Some(input), ..Default::default() })?;
            let blobs: Vec<String> = String::from_utf8_lossy(&output).lines().map(str::to_string).collect();
            if blobs.len() != simple.len() {
                return Err(Error::SafetyCheckpoint("Git returned an unexpected number of file hashes.".into()));
            }
            result.extend(simple.into_iter().zip(blobs));
        }
        for name in odd {
            let blob = self.line(&["hash-object", "-w", "--no-filters", "--", &name], Call::default())?;
            result.insert(name, blob);
        }
        Ok(result)
    }

    pub fn conversion(&self) -> Result<Conversion> {
        let output = git(self.worktree.folder(), &["config", "-z", "--get-regexp", "^core\\.(autocrlf|eol|attributesfile)$"]).go()?;
        let values: BTreeMap<String, String> = names(&output.stdout)
            .map(|item| {
                let (name, value) = item.split_once('\n').unwrap_or((&item, "true"));
                (name.to_lowercase(), value.to_lowercase())
            })
            .collect();
        let auto = values.get("core.autocrlf").map_or("", String::as_str);
        let is_input = auto == "input";
        let home = std::env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).map(PathBuf::from);
        let settings = std::env::var_os("XDG_CONFIG_HOME").map(PathBuf::from).or(home.map(|home| home.join(".config")));
        Ok(Conversion {
            is_auto: matches!(auto, "true" | "yes" | "on" | "1"),
            is_input,
            ends_in_crlf: !is_input && match values.get("core.eol").map(String::as_str) {
                Some("crlf") => true,
                Some("lf") => false,
                _ => cfg!(windows),
            },
            has_attributes: values.contains_key("core.attributesfile")
                || settings.is_some_and(|settings| settings.join("git").join("attributes").exists())
                || Path::new(&self.worktree.common_dir).join("info").join("attributes").exists(),
        })
    }

    pub fn staging(&self, scratch: &Path) -> Result<Staging> {
        let live = self.live_index();
        if !live.exists() {
            return Ok(Staging::new(StagingForm::Empty));
        }
        let index = scratch.join("staged.index");
        files::copy_file(&live, &index)?;
        let index = index.as_path();
        // A split index keeps most entries in a second file that Git deletes later. Fold it back in.
        let is_split = std::fs::read_dir(&self.worktree.git_dir)?.flatten().any(|entry| entry.file_name().to_string_lossy().starts_with("sharedindex."));
        if is_split {
            self.git(&["update-index", "--no-split-index"], Call { index: Some(index), ..Default::default() })?;
        }
        self.remove_secrets(index)?;

        let raw = || self.line(&["hash-object", "-w", "--no-filters", "--", &index.to_string_lossy()], Call::default()).map(Some);
        let conflicts = self.names(&["ls-files", "-u", "-z"], Some(index))?;
        if conflicts.is_empty() {
            let tree = Some(self.line(&["write-tree"], Call { index: Some(index), ..Default::default() })?);
            // Version 2 of the index format cannot hold intent-to-add or skip-worktree marks.
            let is_plain = std::fs::read(index)?.get(4..8) == Some(&[0, 0, 0, 2]);
            if is_plain && self.tagged_entries(index)?.iter().all(|(tag, _)| *tag == 'H') {
                return Ok(Staging { tree, ..Staging::new(StagingForm::Tree) });
            }
            return Ok(Staging { tree, raw_blob: raw()?, ..Staging::new(StagingForm::Raw) });
        }

        // Unresolved conflicts: keep the index file itself, and keep every blob it names alive.
        let raw_blob = raw()?;
        let (mut kept, mut open) = (Vec::new(), BTreeSet::new());
        for (info, path) in conflicts.iter().filter_map(|line| line.split_once('\t')) {
            if let [mode, blob, stage] = info.split(' ').collect::<Vec<_>>()[..] {
                open.insert(path);
                if mode != "160000" {
                    kept.push(format!("{mode} {blob}\t{stage}/{path}"));
                }
            }
        }
        let conflict_tree = Some(self.make_tree(&kept, scratch)?);
        self.update_index("--force-remove", open, index)?;
        let resolved_tree = Some(self.line(&["write-tree"], Call { index: Some(index), ..Default::default() })?);
        Ok(Staging { raw_blob, conflict_tree, resolved_tree, ..Staging::new(StagingForm::Raw) })
    }

    /// Builds a tree from lines of a mode, a blob and a path.
    pub fn make_tree(&self, entries: &[String], scratch: &Path) -> Result<String> {
        let index = scratch.join(format!("tree-{}.index", Uuid::new_v4()));
        self.git(&["update-index", "--add", "-z", "--index-info"], Call { index: Some(&index), input: Some(joined(entries)), ..Default::default() })?;
        self.line(&["write-tree"], Call { index: Some(&index), ..Default::default() })
    }

    /// HEAD plus any operation in progress. While this is unchanged the staging area can be put back safely.
    pub fn repository_state(&self) -> Result<String> {
        let head = git(self.worktree.folder(), &["rev-parse", "--verify", "-q", "HEAD"]).go()?;
        let mut hash = Sha256::new();
        hash.update(if head.succeeded() { head.stdout.as_slice() } else { b"unborn" });
        for name in ["MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge/msgnum", "rebase-merge/onto", "rebase-apply/next"] {
            hash.update(format!("\0{name}\0"));
            if let Ok(content) = std::fs::read(path::join(&self.worktree.git_dir, name)) {
                hash.update(content);
            }
        }
        Ok(hex(&hash.finalize()))
    }

    pub fn head(&self) -> Result<Option<String>> {
        let output = git(self.worktree.folder(), &["rev-parse", "--verify", "HEAD"]).go()?;
        Ok(output.succeeded().then(|| output.line()))
    }
}

pub fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// One line of the staging area.
struct Entry {
    mode: String,
    blob: String,
    path: String,
}

impl Entry {
    fn is_regular(&self) -> bool {
        self.mode.starts_with("100")
    }
}

pub fn is_attributes(name: &str) -> bool {
    name == ".gitattributes" || name.ends_with("/.gitattributes")
}

/// How Git changes files on their way to the disk.
pub struct Conversion {
    pub is_auto: bool,
    pub is_input: bool,
    /// Lines of files that are marked as text end like this when nothing else says so.
    ends_in_crlf: bool,
    pub has_attributes: bool,
}

impl Conversion {
    /// Reads `i/lf w/crlf attr/text=auto eol=lf`: how a file is stored, how it is on the disk, and what is said about it.
    fn changes(&self, info: &str) -> bool {
        let Some((endings, attributes)) = info.split_once("attr/") else { return false };
        let [stored, on_disk] = endings.split_whitespace().collect::<Vec<_>>()[..] else { return false };
        let (stored, on_disk) = (stored.get(2..).unwrap_or(""), on_disk.get(2..).unwrap_or(""));
        if on_disk.is_empty() {
            return false;
        }
        let writes_crlf = attributes.contains("eol=crlf")
            || (!attributes.contains("-text") && !attributes.contains("eol=lf") && (self.is_auto || (self.ends_in_crlf && attributes.contains("text"))));
        on_disk != if stored == "lf" && writes_crlf { "crlf" } else { stored }
    }
}

/// Permission bits of a regular file, nothing for anything else.
#[cfg(unix)]
pub fn permissions(path: &Path) -> Option<u16> {
    use std::os::unix::fs::PermissionsExt;
    let info = path.symlink_metadata().ok()?;
    info.is_file().then(|| (info.permissions().mode() & 0o7777) as u16)
}

/// Windows knows only whether a file may be written.
#[cfg(windows)]
pub fn permissions(path: &Path) -> Option<u16> {
    let info = path.symlink_metadata().ok()?;
    info.is_file().then(|| if info.permissions().readonly() { 0o444 } else { 0o666 })
}

#[cfg(windows)]
fn creation_mask() -> u16 {
    0
}

/// The permission bits a new file does not get, so only unusual ones need recording.
#[cfg(unix)]
fn creation_mask() -> u16 {
    use std::sync::LazyLock;
    static MASK: LazyLock<u16> = LazyLock::new(|| unsafe {
        let mask = libc::umask(0o022);
        libc::umask(mask);
        mask as u16
    });
    *MASK
}

/// For looking only. Every change asks for this, and the repository must not grow by a copy of each unsaved version.
/// Objects are written to a scratch folder that reads through to the repository.
pub fn inspect<T>(worktree: &Worktree, look: impl FnOnce(&Snapshotter, &Path) -> Result<T>) -> Result<T> {
    let scratch = TemporaryFolder::new("deckel-tree")?;
    let objects = make_objects(scratch.path(), &worktree.common_dir)?;
    look(&Snapshotter::with_objects(worktree, &objects), scratch.path())
}

/// The tree of everything in the folder now: tracked, staged and new files that are not ignored. New objects go to `objects`
/// when the caller wants to use them, otherwise they are thrown away.
pub fn current_tree(worktree: &Worktree, objects: Option<&Path>, without_heaps: bool) -> Result<String> {
    inspect(worktree, |own, scratch| {
        let result = match objects {
            Some(objects) => Snapshotter::with_objects(worktree, objects).snapshot(scratch, false, without_heaps, None),
            None => own.snapshot(scratch, false, without_heaps, None),
        };
        result.map(|snapshot| snapshot.tree)
    })
}
