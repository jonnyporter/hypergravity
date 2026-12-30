//! Applies a restore plan to the files of a worktree. It never deletes anything: removed files go to quarantine, and
//! anything in the way that the safety checkpoint does not hold is moved aside.

use crate::error::{Error, Result};
use crate::files;
use crate::path::{self, patiently};
use crate::secrets::{has_secret, looks_secret};
use crate::store::IgnoredCopy;
use std::collections::BTreeSet;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

pub struct Writer {
    root: String,
    /// Folder that holds the prepared files under their relative paths.
    prepared: PathBuf,
    pub quarantine: PathBuf,
    /// Paths the safety checkpoint holds. Anything else in the way is ignored by Git and must be kept.
    known: BTreeSet<String>,
    pub restored: Vec<String>,
    pub removed: Vec<String>,
    /// Ignored files and folders that were in the way, with the place they were moved to.
    pub displaced: Vec<IgnoredCopy>,
    /// Ignored files such as .env that were replaced. The safety checkpoint has a copy of each.
    pub overwritten: Vec<String>,
}

impl Writer {
    pub fn new(root: &str, prepared: PathBuf, quarantine: PathBuf, known: BTreeSet<String>) -> Writer {
        Writer { root: root.to_string(), prepared, quarantine, known, restored: vec![], removed: vec![], displaced: vec![], overwritten: vec![] }
    }

    /// Moves a file that the checkpoint does not contain out of the worktree.
    pub fn remove(&mut self, name: &str) -> Result<()> {
        let live = self.destination(name)?;
        // A folder here is a nested repository or was never part of the plan.
        if !files::exists(&live) || files::is_folder(&live) {
            return Ok(());
        }
        move_to(&live, &self.quarantine_path(name))?;
        self.removed.push(name.to_string());
        self.remove_empty_parents(name);
        Ok(())
    }

    /// Puts a prepared file into the worktree in one step, so a reader sees the old or the new file, never half of one.
    pub fn install(&mut self, name: &str, permissions: Option<u16>, keeps_permissions: bool) -> Result<()> {
        let source = path::join(&self.prepared.to_string_lossy(), name);
        self.clear_way(name)?;
        let live = self.destination(name)?;
        if files::is_file(&source) {
            set_permissions(&source, &live, permissions, keeps_permissions)?;
        }
        move_to(&source, &live)?;
        self.restored.push(name.to_string());
        Ok(())
    }

    /// Copies back an ignored file or folder. False when its copy no longer exists.
    pub fn put_back(&mut self, entry: &IgnoredCopy) -> Result<bool> {
        let name = entry.relative_path.as_str();
        if entry.was_absent == Some(true) {
            self.overwritten.push(name.to_string());
            self.remove(name)?;
            return Ok(true);
        }
        let copy = Path::new(&entry.vault_path);
        if !files::exists(copy) {
            return Ok(false);
        }
        if entry.is_displaced() && files::is_folder(copy) {
            self.merge_folder(copy, name)?;
        } else {
            let live = self.destination(name)?;
            if entry.is_displaced() {
                if files::exists(&live) {
                    self.displace(name)?;
                }
            } else if files::have_same_content(copy, &live) {
                return Ok(true);
            } else {
                self.overwritten.push(name.to_string());
            }
            self.clear_way(name)?;
            let temporary = beside(&live);
            files::copy_all(copy, &temporary)?;
            move_to(&temporary, &live)?;
        }
        self.restored.push(name.to_string());
        Ok(true)
    }

    /// Makes sure a file can be created: its parents are real folders and no folder sits at the path itself.
    fn clear_way(&mut self, name: &str) -> Result<()> {
        let parents: Vec<&str> = name.match_indices('/').map(|(slash, _)| &name[..slash]).collect();
        for parent in &parents {
            let live = path::join(&self.root, parent);
            if files::exists(&live) && !files::is_folder(&live) {
                self.displace(parent)?;
            }
        }
        if let Some(parent) = parents.last() {
            fs::create_dir_all(path::join(&self.root, parent))?;
        }
        let live = path::join(&self.root, name);
        if files::is_folder(&live) || (files::exists(&live) && !self.known.contains(name)) {
            self.displace(name)?;
        }
        Ok(())
    }

    /// Moves something the safety checkpoint does not hold into quarantine and remembers where it went.
    fn displace(&mut self, name: &str) -> Result<()> {
        let live = self.destination(name)?;
        let is_folder = files::is_folder(&live);
        if is_folder && files::any_below(&live, "", &mut |inner| inner.rsplit('/').next() == Some(".git")) {
            return Err(Error::InvalidPath(format!("{name} contains a Git repository, so it was not replaced")));
        }
        // Files can appear after the restore plan was checked.
        if looks_secret(name) || (is_folder && has_secret(&live, name)) {
            return Err(Error::InvalidPath(format!("A private file is in the way. Nothing was moved from {name}.")));
        }
        let mut target = self.quarantine_path(name).into_os_string();
        target.push(".ignored");
        let target = PathBuf::from(target);
        let size = if files::is_file(&live) { live.symlink_metadata()?.len() } else { 0 };
        move_to(&live, &target)?;
        self.displaced.push(IgnoredCopy {
            relative_path: name.to_string(),
            vault_path: target.to_string_lossy().into_owned(),
            byte_size: size,
            used_clone: false,
            was_displaced: Some(true),
            was_absent: None,
        });
        Ok(())
    }

    fn merge_folder(&self, source: &Path, name: &str) -> Result<()> {
        for entry in fs::read_dir(source)? {
            let from = entry?.path();
            let relative = format!("{name}/{}", path::name(&from.to_string_lossy()));
            if files::is_folder(&from) {
                self.merge_folder(&from, &relative)?;
                continue;
            }
            let live = self.destination(&relative)?;
            if files::exists(&live) {
                continue;
            }
            fs::create_dir_all(live.parent().unwrap_or(&live))?;
            files::copy_all(&from, &live)?;
        }
        Ok(())
    }

    fn quarantine_path(&self, name: &str) -> PathBuf {
        path::join(&self.quarantine.to_string_lossy(), name)
    }

    /// Where a file is in the worktree. Refuses anything that would land outside of it or in Git's own folder.
    fn destination(&self, name: &str) -> Result<PathBuf> {
        let parts: Vec<&str> = name.split('/').collect();
        if parts.iter().any(|part| matches!(*part, "" | "." | "..") || (cfg!(windows) && part.contains(['\\', ':']))) {
            return Err(Error::InvalidPath(format!("Refusing unsafe restore path: {name}")));
        }
        if parts.iter().any(|part| is_git_folder(part)) {
            return Err(Error::InvalidPath(format!("Refusing restore into .git metadata: {name}")));
        }
        let mut place = PathBuf::from(&self.root);
        for part in &parts[..parts.len() - 1] {
            place.push(part);
            if files::is_link(&place) {
                return Err(Error::InvalidPath(format!("Restore path goes through a symbolic link: {name}")));
            }
        }
        place.push(parts[parts.len() - 1]);
        Ok(place)
    }

    fn remove_empty_parents(&self, name: &str) {
        for parent in crate::git::heaps::folders_of(name) {
            // Only an empty folder can be removed this way.
            if fs::remove_dir(path::join(&self.root, parent)).is_err() {
                return;
            }
        }
    }
}

/// Windows reads `.git ` and the short name `git~1` as the same folder.
pub fn is_git_folder(part: &str) -> bool {
    let part = part.to_lowercase();
    if cfg!(windows) { matches!(part.trim_end_matches(['.', ' ']), ".git" | "git~1") } else { part == ".git" }
}

fn beside(target: &Path) -> PathBuf {
    let mut name = target.as_os_str().to_owned();
    name.push(format!(".deckel-{}", uuid::Uuid::new_v4()));
    PathBuf::from(name)
}

/// Windows does not put a file in the place of one that is read only.
#[cfg(windows)]
fn replace(source: &Path, target: &Path) -> io::Result<()> {
    let set = |is_read_only: bool| {
        let mut rights = target.symlink_metadata()?.permissions();
        rights.set_readonly(is_read_only);
        fs::set_permissions(target, rights)
    };
    let is_read_only = target.symlink_metadata().is_ok_and(|info| info.is_file() && info.permissions().readonly());
    if is_read_only {
        set(false)?;
    }
    let result = patiently(|| fs::rename(source, target));
    if is_read_only && result.is_err() {
        let _ = set(true);
    }
    result
}

#[cfg(unix)]
fn replace(source: &Path, target: &Path) -> io::Result<()> {
    fs::rename(source, target)
}

/// Renames, or copies and renames when the two places are on different disks.
pub fn move_to(source: &Path, target: &Path) -> Result<()> {
    let failed = |error: io::Error| Error::CommandFailed {
        program: format!("Moving {}", source.display()),
        code: error.raw_os_error().unwrap_or(-1),
        words: error.to_string(),
    };
    if let Some(parent) = target.parent() {
        fs::create_dir_all(parent)?;
    }
    match replace(source, target) {
        Err(error) if error.kind() == io::ErrorKind::CrossesDevices => {}
        result => return result.map_err(failed),
    }
    let temporary = beside(target);
    let copied = files::copy_all(source, &temporary).and_then(|()| replace(&temporary, target));
    if let Err(error) = copied {
        remove(&temporary);
        return Err(failed(error));
    }
    remove(source);
    if files::exists(source) { Err(failed(io::Error::other("The original could not be removed."))) } else { Ok(()) }
}

fn remove(path: &Path) {
    if files::is_folder(path) {
        path::remove_all(path);
    } else {
        let _ = patiently(|| fs::remove_file(path));
    }
}

#[cfg(unix)]
fn set_permissions(source: &Path, live: &Path, permissions: Option<u16>, keeps: bool) -> Result<()> {
    use super::snapshot::permissions as current;
    use std::os::unix::fs::PermissionsExt;
    let set = |mode: u16| fs::set_permissions(source, fs::Permissions::from_mode(mode.into()));
    if let Some(permissions) = permissions {
        set(permissions)?;
    } else if let (true, Some(existing)) = (keeps, current(live)) {
        // Checkpoints from before modes were recorded: keep what the file has now, apart from the exec bits.
        set((existing & !0o111) | (current(source).unwrap_or(0) & 0o111))?;
    }
    Ok(())
}

#[cfg(windows)]
fn set_permissions(source: &Path, live: &Path, permissions: Option<u16>, _: bool) -> Result<()> {
    keep_rights(source, live);
    let is_read_only = permissions.is_some_and(|mode| mode & 0o200 == 0);
    if is_read_only {
        let mut rights = source.symlink_metadata()?.permissions();
        rights.set_readonly(true);
        fs::set_permissions(source, rights)?;
    }
    Ok(())
}

/// Keeps who may use the file that is replaced. It counts only when it was set for this file, and not for its folder.
#[cfg(windows)]
fn keep_rights(source: &Path, live: &Path) {
    use windows::core::PCWSTR;
    use windows::Win32::Foundation::{LocalFree, HLOCAL};
    use windows::Win32::Security::Authorization::{GetNamedSecurityInfoW, SetNamedSecurityInfoW, SE_FILE_OBJECT};
    use windows::Win32::Security::{GetAce, ACE_HEADER, ACL, DACL_SECURITY_INFORMATION, INHERITED_ACE, PSECURITY_DESCRIPTOR};
    if !files::is_file(live) {
        return;
    }
    let wide = |path: &Path| path.to_string_lossy().encode_utf16().chain([0]).collect::<Vec<u16>>();
    let (from, to) = (wide(live), wide(source));
    let (mut list, mut descriptor) = (std::ptr::null_mut::<ACL>(), PSECURITY_DESCRIPTOR::default());
    unsafe {
        let found = GetNamedSecurityInfoW(PCWSTR(from.as_ptr()), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION, None, None, Some(&mut list), None, &mut descriptor);
        if found.is_err() || list.is_null() {
            return;
        }
        let is_own = (0..u32::from((*list).AceCount)).any(|index| {
            let mut entry = std::ptr::null_mut();
            GetAce(list, index, &mut entry).is_ok() && u32::from((*entry.cast::<ACE_HEADER>()).AceFlags) & INHERITED_ACE.0 == 0
        });
        if is_own {
            let _ = SetNamedSecurityInfoW(PCWSTR(to.as_ptr()), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION, None, None, Some(list), None);
        }
        LocalFree(Some(HLOCAL(descriptor.0)));
    }
}
