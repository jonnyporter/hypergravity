//! Saved states: taking one, looking at what would change, and going back to it.

pub mod index;
mod pack;
pub mod snapshot;
pub mod writer;

use crate::date::Date;
use crate::error::{Error, Result};
use crate::files;
use crate::git::heaps::folders_of;
use crate::git::{names, Worktree};
use crate::path::{self, TemporaryFolder};
use crate::runner::git;
use crate::secrets::{has_secret, looks_secret};
use crate::store::{new_id, Checkpoint, IgnoredCopy, Store, Trigger};
use crate::task;
use sha2::{Digest, Sha256};
use snapshot::{hex, inspect, joined, slashed, Call, SidecarState, Snapshot, Snapshotter, Staging, StagingForm, LONG};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};
use writer::Writer;

/// A copy without a clone uses space, so very large ones are left out.
const LARGEST_COPY: u64 = 1024 * 1024 * 1024;

const AUTHOR: [(&str, &str); 4] = [
    ("GIT_AUTHOR_NAME", "Deckel Checkpoint"),
    ("GIT_AUTHOR_EMAIL", "deckel@oovra.local"),
    ("GIT_COMMITTER_NAME", "Deckel Checkpoint"),
    ("GIT_COMMITTER_EMAIL", "deckel@oovra.local"),
];

fn author() -> Vec<(String, String)> {
    AUTHOR.iter().map(|(name, value)| (name.to_string(), value.to_string())).collect()
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ChangeKind {
    Modify,
    Create,
    Quarantine,
}

pub struct Preview {
    pub live_tree: String,
    pub changes: Vec<(String, ChangeKind)>,
    pub is_head_moved: bool,
}

pub struct Restored {
    pub safety: Checkpoint,
    pub restored: Vec<String>,
    pub quarantined: Vec<String>,
    pub quarantine: Option<String>,
    pub is_verified: bool,
    pub is_staging_restored: bool,
}

pub enum RestoreError {
    /// The files are not the ones any more that somebody looked at.
    Changed,
    Other(Error),
}

impl<E: Into<Error>> From<E> for RestoreError {
    fn from(error: E) -> RestoreError {
        RestoreError::Other(error.into())
    }
}

/// What a checkpoint holds, read back from the repository.
struct Target {
    tree: String,
    /// Nothing on checkpoints made before exact bytes and modes were recorded.
    exact_blobs: Option<BTreeMap<String, String>>,
    modes: Option<BTreeMap<String, u16>>,
    staging: Option<StagingForm>,
}

struct Install {
    path: String,
    #[cfg_attr(windows, allow(dead_code))]
    git_mode: String,
    kind: ChangeKind,
    exact_blob: Option<String>,
    permissions: Option<u16>,
}

/// Submodules and nested repositories that differ are left alone, and so are secret files and folders with one in them.
#[derive(Default)]
struct Plan {
    installs: Vec<Install>,
    removals: Vec<String>,
}

impl Plan {
    fn is_empty(&self) -> bool {
        self.installs.is_empty() && self.removals.is_empty()
    }

    fn paths(&self) -> impl Iterator<Item = &String> {
        self.installs.iter().map(|install| &install.path).chain(&self.removals)
    }

    fn overwritten(&self) -> BTreeSet<String> {
        self.installs.iter().filter(|install| install.kind == ChangeKind::Modify).map(|install| install.path.clone()).collect()
    }
}

/// Files or folders chosen for a partial restore.
struct Selection(BTreeSet<String>);

impl Selection {
    fn new(asked: &[String], worktree: &Worktree) -> Result<Selection> {
        let mut paths = BTreeSet::new();
        for item in asked {
            let name = if path::is_absolute(item) { path::below(&worktree.root, item).unwrap_or_default() } else { item.clone() };
            let mut name = name.as_str();
            while let Some(rest) = name.strip_prefix("./") {
                name = rest;
            }
            let name = name.trim_end_matches('/');
            if name.is_empty() || name == "." || name.starts_with('/') || name.split('/').any(|part| part == "..") {
                return Err(Error::InvalidPath(format!("{item} is not a file or folder inside {}", worktree.root)));
            }
            paths.insert(name.to_string());
        }
        Ok(Selection(paths))
    }

    /// True for a selected file and for everything inside a selected folder.
    fn contains(&self, path: &str) -> bool {
        self.0.contains(path) || folders_of(path).any(|folder| self.0.contains(folder))
    }
}

fn is_selected(selection: &Option<Selection>, path: &str) -> bool {
    selection.as_ref().is_none_or(|selection| selection.contains(path))
}

fn short_hash(text: &str) -> String {
    hex(&Sha256::digest(text.as_bytes())[..8])
}

/// The secret file or folder holding a secret that a file would displace, or nothing when it is safe.
fn is_secret_in_the_way(name: &str, root: &str) -> bool {
    let is_behind_one = folders_of(name).any(|parent| {
        let live = path::join(root, parent);
        looks_secret(parent) && files::exists(&live) && !files::is_folder(&live)
    });
    let live = path::join(root, name);
    is_behind_one || (files::is_folder(&live) && has_secret(&live, name))
}

fn make_plan(live: &Snapshot, target: &Target, selection: &Option<Selection>, snapshotter: &Snapshotter) -> Result<Plan> {
    let mut plan = Plan::default();
    let mut planned = BTreeSet::new();
    let root = &snapshotter.worktree.root;
    let install = |path: &str, git_mode: &str, kind: ChangeKind| Install {
        path: path.to_string(),
        git_mode: git_mode.to_string(),
        kind,
        exact_blob: target.exact_blobs.as_ref().and_then(|blobs| blobs.get(path).cloned()),
        permissions: target.modes.as_ref().and_then(|modes| modes.get(path).copied()),
    };
    // Each change is ":<old mode> <new mode> <old oid> <new oid> <status>" followed by the path.
    let fields = snapshotter.names(&["diff-tree", "-r", "--raw", "--no-renames", "-z", &live.tree, &target.tree], None)?;
    for change in fields.chunks_exact(2) {
        let (columns, path) = (change[0].trim_start_matches(':').split(' ').collect::<Vec<_>>(), &change[1]);
        let [old_mode, new_mode, _, _, status] = columns[..] else { continue };
        if looks_secret(path) || !is_selected(selection, path) {
            continue;
        }
        planned.insert(path.clone());
        if old_mode == "160000" || new_mode == "160000" {
            continue;
        }
        if status == "D" {
            plan.removals.push(path.clone());
        } else if !is_secret_in_the_way(path, root) {
            plan.installs.push(install(path, new_mode, if status == "A" { ChangeKind::Create } else { ChangeKind::Modify }));
        }
    }

    // Files Git considers equal can still differ in line endings or permissions.
    let mut subtle: BTreeSet<&String> = BTreeSet::new();
    if let Some(exact) = &target.exact_blobs {
        subtle.extend(exact.keys().chain(live.exact_blobs.keys()).filter(|path| exact.get(*path) != live.exact_blobs.get(*path)));
    }
    if let Some(modes) = &target.modes {
        subtle.extend(modes.keys().chain(live.modes.keys()).filter(|path| modes.get(*path) != live.modes.get(*path)));
    }
    subtle.retain(|path| !planned.contains(*path) && !looks_secret(path) && is_selected(selection, path));
    if !subtle.is_empty() {
        for line in snapshotter.names(&["ls-tree", "-r", "-z", &target.tree], None)? {
            let Some((info, path)) = line.split_once('\t') else { continue };
            if subtle.contains(&path.to_string()) && !is_secret_in_the_way(path, root) {
                plan.installs.push(install(path, info.get(..6).unwrap_or_default(), ChangeKind::Modify));
            }
        }
    }
    Ok(plan)
}

fn load_target(checkpoint: &Checkpoint, snapshotter: &Snapshotter) -> Result<Target> {
    let kind = git(snapshotter.worktree.folder(), &["cat-file", "-t", &checkpoint.tree]).go()?;
    if !kind.succeeded() || kind.line() != "tree" {
        return Err(Error::Verification("The checkpoint's files are no longer in this repository.".into()));
    }
    let mut target = Target { tree: checkpoint.tree.clone(), exact_blobs: None, modes: None, staging: None };
    let Some(sidecar) = &checkpoint.sidecar else { return Ok(target) };
    let state = snapshotter.git(&["cat-file", "blob", &format!("{sidecar}:state.json")], Call::default())?;
    let state: SidecarState = serde_json::from_slice(&state).map_err(|error| Error::Verification(error.to_string()))?;
    let mut exact = BTreeMap::new();
    if !snapshotter.names(&["ls-tree", "-z", sidecar, "exact"], None)?.is_empty() {
        for line in snapshotter.names(&["ls-tree", "-r", "-z", &format!("{sidecar}:exact")], None)? {
            // <mode> blob <oid>\t<path>
            if let Some((info, path)) = line.split_once('\t') {
                exact.insert(path.to_string(), info.rsplit(' ').next().unwrap_or_default().to_string());
            }
        }
    }
    (target.exact_blobs, target.modes, target.staging) = (Some(exact), Some(state.modes), Some(state.staging));
    Ok(target)
}

/// Writes the planned files into a folder exactly as they must appear in the worktree.
fn extract(installs: &[Install], target: &Target, folder: &Path, snapshotter: &Snapshotter) -> Result<()> {
    fs::create_dir_all(folder)?;
    let regular: Vec<&String> = installs.iter().filter(|item| item.exact_blob.is_none()).map(|item| &item.path).collect();
    if !regular.is_empty() {
        let index = folder.join(".deckel-extract.index");
        snapshotter.git(&["read-tree", &target.tree], Call { index: Some(&index), ..Default::default() })?;
        // Converted by the rules stored in the checkpoint, not by today's .gitattributes.
        let vars = vec![("GIT_ATTR_SOURCE".to_string(), target.tree.clone())];
        let args = ["checkout-index".to_string(), "-f".into(), format!("--prefix={}/", slashed(folder)), "-z".into(), "--stdin".into()];
        snapshotter.git(&args, Call { index: Some(&index), vars, input: Some(joined(regular)), ..Default::default() })?;
        let _ = fs::remove_file(&index);
    }
    let place = |item: &Install| path::join(&folder.to_string_lossy(), &item.path);
    let exact: Vec<(&Install, &str)> = installs.iter().filter_map(|item| Some((item, item.exact_blob.as_deref()?))).collect();
    let blobs: Vec<&str> = exact.iter().map(|(_, blob)| *blob).collect();
    snapshotter.blobs(&blobs, |index, content| {
        let (item, _) = exact[index];
        let file = place(item);
        files::write(&file, content)?;
        #[cfg(unix)]
        if item.git_mode == "100755" {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&file, fs::Permissions::from_mode(0o755))?;
        }
        Ok(())
    })?;
    for item in installs {
        if !files::exists(&place(item)) {
            return Err(Error::Verification(format!("Git could not produce {} from the checkpoint.", item.path)));
        }
    }
    Ok(())
}

/// Git does not have ignored files in its tree. Their versions belong to what somebody looked at, too.
fn review_tree(tree: &str, worktree: &Worktree, state: &Checkpoint) -> String {
    let mut paths: Vec<&str> = state.ignored_clones.iter().filter(|copy| !copy.is_displaced()).map(|copy| copy.relative_path.as_str()).collect();
    if paths.is_empty() {
        return tree.to_string();
    }
    paths.sort_unstable();
    let mut hash = Sha256::new();
    hash.update(tree);
    for name in paths {
        let file = path::join(&worktree.root, name);
        let info = file.symlink_metadata().ok();
        let time = info.as_ref().and_then(|info| info.modified().ok());
        hash.update(format!("{name}:{}:{}:{time:?}:{:?}", info.is_some(), info.map_or(0, |info| info.len()), crate::git::touched::changed_at(&file)));
    }
    hex(&hash.finalize())
}

/// A checkpoint of one worktree must never be written over another one.
fn require_same_worktree(worktree: &Worktree, checkpoint: &Checkpoint) -> Result<()> {
    if checkpoint.worktree_id == worktree.id {
        return Ok(());
    }
    Err(Error::InvalidPath(format!("This checkpoint belongs to {}, not {}", checkpoint.worktree_path, worktree.root)))
}

/// Catches typing mistakes: a selected path has to exist now or in the checkpoint.
fn require_known_paths(selection: &Selection, checkpoint: &Checkpoint, live: &Snapshot, snapshotter: &Snapshotter) -> Result<()> {
    let mut unknown: BTreeSet<&str> = selection.0.iter().map(String::as_str).filter(|path| !looks_secret(path)).collect();
    for copy in &checkpoint.ignored_clones {
        unknown.remove(copy.relative_path.as_str());
    }
    for tree in [&checkpoint.tree, &live.tree] {
        if unknown.is_empty() {
            return Ok(());
        }
        for path in snapshotter.names(&["ls-tree", "-r", "-z", "--name-only", tree], None)? {
            unknown.remove(path.as_str());
            folders_of(&path).for_each(|folder| {
                unknown.remove(folder);
            });
        }
    }
    match unknown.first() {
        None => Ok(()),
        Some(path) => Err(Error::InvalidPath(format!("{path} is not in this checkpoint or in the worktree"))),
    }
}

/// Whether nothing happened since that the staging area depends on.
fn can_restore_staging(checkpoint: &Checkpoint, target: &Target, snapshotter: &Snapshotter) -> Result<bool> {
    match (&target.staging, &checkpoint.repository_state) {
        (Some(_), Some(captured)) => Ok(snapshotter.repository_state()? == *captured),
        _ => Ok(false),
    }
}

fn snapshot_now(snapshotter: &Snapshotter) -> Result<Snapshot> {
    let scratch = TemporaryFolder::new("deckel-tree")?;
    snapshotter.snapshot(scratch.path(), true, false, None)
}

pub struct Checkpoints<'a> {
    pub store: &'a Store,
}

impl Checkpoints<'_> {
    pub fn list(&self, worktree_id: &str, most: Option<u32>) -> Result<Vec<Checkpoint>> {
        self.store.checkpoints(worktree_id, most)
    }

    pub fn capture(&self, worktree: &Worktree, trigger: Trigger, label: Option<&str>, ignored: &[String]) -> Result<Checkpoint> {
        self.seal(worktree, trigger, label, ignored, false).map(|(checkpoint, _)| checkpoint)
    }

    fn seal(&self, worktree: &Worktree, trigger: Trigger, label: Option<&str>, ignored: &[String], is_pinned: bool) -> Result<(Checkpoint, Snapshot)> {
        let scratch = TemporaryFolder::new("deckel-tree")?;
        let scratch = scratch.path();
        let snapshotter = Snapshotter::new(worktree);
        let id = new_id();

        // 1. Staging area, files and any operation in progress, all read through private index copies.
        let repository_state = snapshotter.repository_state()?;
        let (staging, snapshot) = task::both(|| Snapshotter::new(worktree).staging(scratch), || snapshotter.snapshot(scratch, true, false, None));
        let (staging, snapshot) = (staging?, snapshot?);

        // 2. A commit that does not move HEAD. The second parent holds what a plain tree cannot, and being reachable from
        //    the ref is what protects the staged content from `git gc`. A label becomes an argument, and those have a limit.
        let head = snapshotter.head()?;
        let label: String = label.unwrap_or("").trim().chars().take(500).collect();
        let label = if label.is_empty() { format!("{} checkpoint ({})", trigger.label(), worktree.shown_branch()) } else { label };
        let sidecar = commit_sidecar(&staging, &snapshot, &snapshotter, scratch)?;
        let message = format!("Deckel checkpoint: {label}");
        let mut args = vec!["commit-tree", &snapshot.tree];
        if let Some(head) = &head {
            args.extend(["-p", head]);
        }
        args.extend(["-p", &sidecar, "-m", &message]);
        let commit = snapshotter.line(&args, Call { vars: author(), ..Default::default() })?;

        // 3. Hidden refs keep its objects.
        let slug = id.to_lowercase();
        let mut checkpoint = Checkpoint {
            worktree_id: worktree.id.clone(),
            worktree_path: worktree.root.clone(),
            branch_name: worktree.shown_branch(),
            ref_name: format!("refs/oovra/cp/{}/{slug}", short_hash(&worktree.id)),
            commit,
            tree: snapshot.tree.clone(),
            head,
            index_tree: staging.tree,
            trigger,
            label,
            created_at: Date::now(),
            is_pinned: is_pinned || trigger == Trigger::PreRestore,
            changed_file_count: 0,
            ignored_clones: Vec::new(),
            is_safety_backup: matches!(trigger, Trigger::PreRestore | Trigger::PreRevert),
            sidecar: Some(sidecar),
            repository_state: Some(repository_state),
            nested_repositories: Some(snapshot.nested.clone()),
            id,
        };
        let refs = [checkpoint.ref_name.clone(), checkpoint.second_ref()];
        let result = self.pin(&mut checkpoint, &refs, worktree, &snapshotter, ignored);
        if let Err(error) = result {
            // A checkpoint nobody can find must not keep objects alive.
            for name in &refs {
                let _ = git(worktree.folder(), &["update-ref", "-d", name]).go();
            }
            return Err(error);
        }
        Ok((checkpoint, snapshot))
    }

    fn pin(&self, checkpoint: &mut Checkpoint, refs: &[String], worktree: &Worktree, snapshotter: &Snapshotter, ignored: &[String]) -> Result<()> {
        for name in refs {
            snapshotter.git(&["update-ref", name, &checkpoint.commit], Call::default())?;
        }
        if snapshotter.line(&["rev-parse", "--verify", &refs[0]], Call::default())? != checkpoint.commit {
            return Err(Error::SafetyCheckpoint(format!("Failed to verify pinned ref {}", refs[0])));
        }
        let changed = match &checkpoint.head {
            Some(head) => snapshotter.names(&["diff-tree", "-r", "--name-only", "-z", head, &checkpoint.tree], None)?,
            None => snapshotter.names(&["ls-tree", "-r", "--name-only", "-z", &checkpoint.tree], None)?,
        };
        checkpoint.changed_file_count = changed.iter().filter(|path| !looks_secret(path)).count();
        checkpoint.ignored_clones = self.copy_ignored(worktree, &checkpoint.id, ignored)?;
        self.store.save_checkpoint(checkpoint)
    }

    fn copy_ignored(&self, worktree: &Worktree, id: &str, names: &[String]) -> Result<Vec<IgnoredCopy>> {
        let vault = self.store.vault.join(id).to_string_lossy().into_owned();
        let mut copies = Vec::new();
        for name in names.iter().map(|name| name.trim()) {
            if name.is_empty() || name.contains("..") || name.starts_with('/') || path::is_absolute(name) || name.starts_with(".git") || looks_secret(name) {
                continue;
            }
            let (source, copy) = (path::join(&worktree.root, name), path::join(&vault, name));
            if !files::is_file(&source) || !files::is_in_place(&source) {
                continue;
            }
            let size = source.symlink_metadata()?.len();
            fs::create_dir_all(copy.parent().unwrap_or(&copy))?;
            let used_clone = crate::disk::clone_file(&source, &copy).is_ok();
            if !used_clone {
                if size > LARGEST_COPY {
                    continue;
                }
                files::copy_file(&source, &copy)?;
            }
            copies.push(IgnoredCopy {
                relative_path: name.to_string(),
                vault_path: copy.to_string_lossy().into_owned(),
                byte_size: size,
                used_clone,
                was_displaced: None,
                was_absent: None,
            });
        }
        Ok(copies)
    }

    /// Removes one checkpoint for good: its record, both hidden refs and its copies of ignored files. Git frees the
    /// objects itself the next time it cleans up.
    pub fn delete(&self, checkpoint: &Checkpoint, worktree: &Worktree) -> Result<()> {
        require_same_worktree(worktree, checkpoint)?;
        let snapshotter = Snapshotter::new(worktree);
        for name in [checkpoint.ref_name.clone(), checkpoint.second_ref()] {
            snapshotter.git(&["update-ref", "-d", &name], Call::default())?;
        }
        self.store.delete_checkpoint(&checkpoint.id)?;
        path::remove_all(&self.store.vault.join(&checkpoint.id));
        Ok(())
    }

    /// What going back would change.
    pub fn preview(&self, worktree: &Worktree, checkpoint: &Checkpoint, paths: Option<&[String]>) -> Result<Preview> {
        require_same_worktree(worktree, checkpoint)?;
        inspect(worktree, |snapshotter, scratch| {
            let selection = paths.map(|paths| Selection::new(paths, worktree)).transpose()?;
            let target = load_target(checkpoint, snapshotter)?;
            let live = snapshotter.snapshot(scratch, true, false, None)?;
            let plan = make_plan(&live, &target, &selection, snapshotter)?;
            if let Some(selection) = &selection {
                require_known_paths(selection, checkpoint, &live, snapshotter)?;
            }
            let mut changes: BTreeMap<String, ChangeKind> = plan.installs.iter().map(|item| (item.path.clone(), item.kind)).collect();
            changes.extend(plan.removals.iter().map(|path| (path.clone(), ChangeKind::Quarantine)));
            for copy in &checkpoint.ignored_clones {
                let name = &copy.relative_path;
                if copy.is_displaced() || !is_selected(&selection, name) || looks_secret(name) || changes.contains_key(name) {
                    continue;
                }
                let local = path::join(&worktree.root, name);
                if copy.was_absent == Some(true) {
                    if files::exists(&local) {
                        changes.insert(name.clone(), ChangeKind::Quarantine);
                    }
                } else if files::is_file(Path::new(&copy.vault_path)) && !files::have_same_content(&local, Path::new(&copy.vault_path)) {
                    changes.insert(name.clone(), if files::exists(&local) { ChangeKind::Modify } else { ChangeKind::Create });
                }
            }
            Ok(Preview {
                live_tree: review_tree(&live.tree, worktree, checkpoint),
                changes: changes.into_iter().collect(),
                is_head_moved: snapshotter.head()? != checkpoint.head,
            })
        })
    }

    /// Puts back some files or everything, also the ignored files that belong to the checkpoint. It always seals and
    /// verifies a safety checkpoint first, and changes nothing if that fails. Going back to everything also puts the
    /// staging area back when HEAD and any merge or rebase are where they were.
    pub fn restore(
        &self,
        worktree: &Worktree,
        checkpoint: &Checkpoint,
        paths: Option<&[String]>,
        is_undo: bool,
        expected: Option<&str>,
    ) -> std::result::Result<Restored, RestoreError> {
        require_same_worktree(worktree, checkpoint)?;
        // Another Git command is writing right now. Wait for it instead of racing it.
        index::require_unlocked(worktree)?;
        let snapshotter = Snapshotter::new(worktree);
        let selection = paths.map(|paths| Selection::new(paths, worktree)).transpose()?;
        let target = load_target(checkpoint, &snapshotter)?;
        let id = new_id();
        // Inside the Git directory, so files move into place on the same disk.
        let prepared = Prepared(Path::new(&worktree.git_dir).join(format!("deckel-restore-{id}")));

        // 1. Seal the live state first, then plan and extract from that sealed state. If an agent writes in the meantime,
        //    start over, so nothing can be overwritten that the backup does not hold.
        let mut attempt = 0;
        let (mut safety, plan) = loop {
            attempt += 1;
            // Whatever ignored file this restore may overwrite has to be in the backup too.
            let ignored: BTreeSet<String> =
                checkpoint.ignored_clones.iter().map(|copy| copy.relative_path.clone()).filter(|name| is_selected(&selection, name) && !looks_secret(name)).collect();
            let ignored: Vec<String> = ignored.into_iter().collect();
            let label = format!("Safety backup before restoring '{}'", checkpoint.label);
            let (safety, sealed) =
                self.seal(worktree, Trigger::PreRestore, Some(&label), &ignored, true).map_err(|error| Error::SafetyCheckpoint(error.to_string()))?;
            match self.prepare(worktree, checkpoint, &target, &selection, &sealed, &snapshotter, &prepared.0, is_undo, expected) {
                Ok(Some(plan)) => break (safety, plan),
                Ok(None) => {
                    let _ = self.delete(&safety, worktree);
                }
                Err(error) => {
                    // Nothing in the worktree was changed yet, so this backup has no purpose.
                    let _ = self.delete(&safety, worktree);
                    return Err(error);
                }
            }
            if attempt >= 4 {
                let words = format!("Files keep changing in {}. Pause the agent working there and try again.", worktree.root);
                return Err(Error::SafetyCheckpoint(words).into());
            }
        };
        self.note_absent(worktree, checkpoint, &selection, &mut safety)?;
        let safety_id = safety.id.clone();
        let note = |state: &str, detail: &str| self.store.note_restore(&id, &worktree.id, &checkpoint.id, &safety_id, state, detail);
        note("started", &paths.map_or("Full workspace restore".to_string(), |paths| format!("Partial restore ({} selected)", paths.len())))?;

        // 2. Apply the plan. Any failure puts the sealed state back before it is reported.
        let mut writer = Writer::new(&worktree.root, prepared.0.clone(), self.store.quarantine.join(&id), plan.overwritten());
        let applied = self.apply(&plan, checkpoint, &target, &selection, &mut writer, &mut safety, &snapshotter);
        let is_staging_restored = match applied {
            Ok(is_staging_restored) => is_staging_restored,
            Err(error) => {
                let is_undone = roll_back(&safety, &writer, worktree, &prepared.0).unwrap_or(false);
                let _ = note(if is_undone { "rolled_back" } else { "failed" }, &error.to_string());
                let outcome = if is_undone {
                    "Your files were put back the way they were.".to_string()
                } else {
                    format!("Some files were already changed. Restore safety checkpoint {} to get everything back.", safety.id.to_lowercase())
                };
                return Err(Error::Verification(format!("{error} {outcome}")).into());
            }
        };

        // 3. Read everything back and compare it with the checkpoint.
        let after = snapshot_now(&snapshotter)?;
        let is_verified = make_plan(&after, &target, &selection, &snapshotter)?
            .paths()
            .all(|path| checkpoint.ignored_clones.iter().any(|copy| copy.relative_path == *path));
        note(if is_verified { "completed" } else { "mismatch" }, &format!("Restored {}, quarantined {}", writer.restored.len(), writer.removed.len()))?;
        Ok(Restored {
            safety,
            quarantine: writer.quarantine.exists().then(|| writer.quarantine.to_string_lossy().into_owned()),
            restored: writer.restored,
            quarantined: writer.removed,
            is_verified,
            is_staging_restored,
        })
    }

    /// Makes the plan and its files. Nothing when somebody wrote into the folder meanwhile.
    #[allow(clippy::too_many_arguments)]
    fn prepare(
        &self,
        worktree: &Worktree,
        checkpoint: &Checkpoint,
        target: &Target,
        selection: &Option<Selection>,
        sealed: &Snapshot,
        snapshotter: &Snapshotter,
        folder: &Path,
        is_undo: bool,
        expected: Option<&str>,
    ) -> std::result::Result<Option<Plan>, RestoreError> {
        let is_expected = |snapshot: &Snapshot| expected.is_none_or(|expected| review_tree(&snapshot.tree, worktree, checkpoint) == expected);
        if !is_expected(sealed) {
            return Err(RestoreError::Changed);
        }
        let plan = make_plan(sealed, target, selection, snapshotter)?;
        if let (Some(selection), false) = (selection, is_undo) {
            require_known_paths(selection, checkpoint, sealed, snapshotter)?;
        }
        path::remove_all(folder);
        extract(&plan.installs, target, folder, snapshotter)?;
        let now = snapshot_now(snapshotter)?;
        if !is_expected(&now) {
            return Err(RestoreError::Changed);
        }
        Ok((now == *sealed).then_some(plan))
    }

    /// Going back to the backup has to take away again what the restore brought.
    fn note_absent(&self, worktree: &Worktree, checkpoint: &Checkpoint, selection: &Option<Selection>, safety: &mut Checkpoint) -> Result<()> {
        let count = safety.ignored_clones.len();
        for copy in checkpoint.ignored_clones.iter().filter(|copy| !copy.is_displaced()) {
            let name = &copy.relative_path;
            if !is_selected(selection, name) || looks_secret(name) || safety.ignored_clones[..count].iter().any(|known| known.relative_path == *name) {
                continue;
            }
            let file = path::join(&worktree.root, name);
            if files::exists(&file) || !files::is_in_place(&file) {
                return Err(Error::SafetyCheckpoint(name.clone()));
            }
            safety.ignored_clones.push(IgnoredCopy {
                relative_path: name.clone(),
                vault_path: String::new(),
                byte_size: 0,
                used_clone: false,
                was_displaced: None,
                was_absent: Some(true),
            });
        }
        if safety.ignored_clones.len() > count { self.store.save_checkpoint(safety) } else { Ok(()) }
    }

    /// Answers whether the staging area was put back as well.
    #[allow(clippy::too_many_arguments)]
    fn apply(
        &self,
        plan: &Plan,
        checkpoint: &Checkpoint,
        target: &Target,
        selection: &Option<Selection>,
        writer: &mut Writer,
        safety: &mut Checkpoint,
        snapshotter: &Snapshotter,
    ) -> Result<bool> {
        for name in &plan.removals {
            writer.remove(name)?;
        }
        for item in &plan.installs {
            writer.install(&item.path, item.permissions, target.modes.is_none())?;
        }
        for copy in &checkpoint.ignored_clones {
            if is_selected(selection, &copy.relative_path) && !looks_secret(&copy.relative_path) {
                writer.put_back(copy)?;
            }
        }
        // Moved files are noted with the backup before anything else can fail, so undo always finds them.
        if !writer.displaced.is_empty() {
            safety.ignored_clones.extend(writer.displaced.iter().cloned());
            self.store.save_checkpoint(safety)?;
        }
        let restores_staging = selection.is_none() && can_restore_staging(checkpoint, target, snapshotter)?;
        if restores_staging {
            publish_staging(checkpoint, target, snapshotter)?;
        }
        Ok(restores_staging)
    }
}

struct Prepared(PathBuf);

impl Drop for Prepared {
    fn drop(&mut self) {
        path::remove_all(&self.0);
    }
}

fn commit_sidecar(staging: &Staging, snapshot: &Snapshot, snapshotter: &Snapshotter, scratch: &Path) -> Result<String> {
    let state = SidecarState { version: 1, staging: staging.form, modes: snapshot.modes.clone() };
    let state = serde_json::to_vec(&state).map_err(|error| Error::Store(error.to_string()))?;
    let state = snapshotter.line(&["hash-object", "-w", "--stdin"], Call { input: Some(state), ..Default::default() })?;
    let mut entries = vec![format!("100644 blob {state}\tstate.json")];
    let trees = [(&staging.tree, "staged"), (&staging.resolved_tree, "staged-resolved"), (&staging.conflict_tree, "staged-conflicts")];
    entries.extend(trees.into_iter().filter_map(|(tree, name)| tree.as_ref().map(|tree| format!("040000 tree {tree}\t{name}"))));
    entries.extend(staging.raw_blob.iter().map(|blob| format!("100644 blob {blob}\tindex")));
    if !snapshot.exact_blobs.is_empty() {
        let lines: Vec<String> = snapshot.exact_blobs.iter().map(|(path, blob)| format!("100644 {blob}\t{path}")).collect();
        entries.push(format!("040000 tree {}\texact", snapshotter.make_tree(&lines, scratch)?));
    }
    let tree = snapshotter.line(&["mktree", "-z"], Call { input: Some(joined(&entries)), ..Default::default() })?;
    snapshotter.line(&["commit-tree", &tree, "-m", "Deckel checkpoint data"], Call { vars: author(), ..Default::default() })
}

/// Entries of the staging area with keys in them, and their marks. Checkpoints leave them out, so they stay as they are.
#[derive(Default)]
struct SecretEntries {
    lines: Vec<String>,
    assumed: BTreeSet<String>,
    skipped: BTreeSet<String>,
    intended: Vec<String>,
}

impl SecretEntries {
    fn read(index: &Path, snapshotter: &Snapshotter) -> Result<SecretEntries> {
        let mut entries = SecretEntries::default();
        if !index.exists() {
            return Ok(entries);
        }
        let lines = snapshotter.names(&["ls-files", "-s", "-z"], Some(index))?;
        entries.lines = lines.into_iter().filter(|line| line.split_once('\t').is_some_and(|(_, path)| looks_secret(path))).collect();
        for (tag, path) in snapshotter.tagged_entries(index)?.into_iter().filter(|(_, path)| looks_secret(path)) {
            if tag.is_lowercase() {
                entries.assumed.insert(path.clone());
            }
            if matches!(tag, 'S' | 's') {
                entries.skipped.insert(path);
            }
        }
        let status = snapshotter.git(&["--no-optional-locks", "status", "--porcelain=v2", "-z", "-uno"], Call { index: Some(index), ..Default::default() })?;
        let mut status = names(&status);
        while let Some(entry) = status.next() {
            if entry.starts_with("2 ") {
                status.next();
            } else if entry.starts_with("1 .A ") {
                entries.intended.extend(entry.splitn(9, ' ').nth(8).filter(|path| looks_secret(path)).map(str::to_string));
            }
        }
        Ok(entries)
    }

    fn write(&self, index: &Path, snapshotter: &Snapshotter) -> Result<()> {
        if !self.lines.is_empty() {
            snapshotter.git(&["update-index", "-z", "--index-info"], Call { index: Some(index), input: Some(joined(&self.lines)), ..Default::default() })?;
        }
        if !self.intended.is_empty() {
            snapshotter.update_index("--force-remove", &self.intended, index)?;
            for path in self.intended.iter().filter(|path| files::exists(&snapshotter.file(path))) {
                snapshotter.git(&["add", "-f", "-N", "--", path], Call { index: Some(index), ..Default::default() })?;
            }
        }
        if !self.assumed.is_empty() {
            snapshotter.update_index("--assume-unchanged", &self.assumed, index)?;
        }
        if !self.skipped.is_empty() {
            snapshotter.update_index("--skip-worktree", &self.skipped, index)?;
        }
        Ok(())
    }
}

fn publish_staging(checkpoint: &Checkpoint, target: &Target, snapshotter: &Snapshotter) -> Result<()> {
    let (Some(sidecar), Some(form)) = (&checkpoint.sidecar, target.staging) else { return Ok(()) };
    index::update(snapshotter.worktree, |index| {
        let secrets = SecretEntries::read(index, snapshotter)?;
        let call = || Call { index: Some(index), ..Default::default() };
        match form {
            StagingForm::Raw => fs::write(index, snapshotter.git(&["cat-file", "blob", &format!("{sidecar}:index")], Call::default())?)?,
            StagingForm::Tree => {
                // Entries with a skip-worktree mark would fail the checks of a reset.
                if !secrets.lines.is_empty() {
                    snapshotter.remove_secrets(index)?;
                }
                // Keeps what Git remembers about unchanged files, so the next status stays fast.
                snapshotter.git(&["read-tree", "--reset", &format!("{sidecar}:staged")], call())?;
            }
            StagingForm::Empty => {
                snapshotter.git(&["read-tree", "--empty"], call())?;
            }
        }
        snapshotter.remove_secrets(index)?;
        secrets.write(index, snapshotter)?;
        // Exits with 1 when files have unstaged edits, which is expected here.
        let refresh = git(snapshotter.worktree.folder(), &["update-index", "-q", "--refresh"]).var("GIT_INDEX_FILE", &index.to_string_lossy());
        refresh.limit(LONG).go().map(|_| ())
    })
}

/// Back to the sealed state after a failed restore, as well as it goes.
fn roll_back(safety: &Checkpoint, failed: &Writer, worktree: &Worktree, scratch: &Path) -> Result<bool> {
    let snapshotter = Snapshotter::new(worktree);
    let target = load_target(safety, &snapshotter)?;
    let plan = make_plan(&snapshot_now(&snapshotter)?, &target, &None, &snapshotter)?;
    let folder = scratch.join("rollback");
    extract(&plan.installs, &target, &folder, &snapshotter)?;
    let mut writer = Writer::new(&worktree.root, folder, failed.quarantine.join("rollback"), plan.overwritten());
    for name in &plan.removals {
        writer.remove(name)?;
    }
    for item in &plan.installs {
        writer.install(&item.path, item.permissions, false)?;
    }
    for copy in &failed.displaced {
        writer.put_back(copy)?;
    }
    for name in &failed.overwritten {
        if let Some(copy) = safety.ignored_clones.iter().find(|copy| copy.relative_path == *name) {
            writer.put_back(copy)?;
        }
    }
    Ok(make_plan(&snapshot_now(&snapshotter)?, &target, &None, &snapshotter)?.is_empty())
}
