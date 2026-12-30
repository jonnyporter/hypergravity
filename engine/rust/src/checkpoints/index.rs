//! The only code that replaces a live Git index. It prepares the new index next to the old one, takes Git's own
//! `index.lock`, checks that nobody changed the index meanwhile, and swaps it in one step.

use crate::error::{Error, Result};
use crate::files;
use crate::git::Worktree;
use crate::path::patiently;
use sha2::{Digest, Sha256};
use std::fs;
use std::path::{Path, PathBuf};

fn lock_of(worktree: &Worktree) -> PathBuf {
    Path::new(&worktree.git_dir).join("index.lock")
}

/// Fails when another program, such as an agent that runs `git commit`, holds the index.
pub fn require_unlocked(worktree: &Worktree) -> Result<()> {
    let lock = lock_of(worktree);
    if files::exists(&lock) { Err(Error::LockPresent(lock.to_string_lossy().into_owned())) } else { Ok(()) }
}

struct Gone(PathBuf);

impl Drop for Gone {
    fn drop(&mut self) {
        let _ = patiently(|| match fs::remove_file(&self.0) {
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
            result => result,
        });
    }
}

pub fn update(worktree: &Worktree, prepare: impl FnOnce(&Path) -> Result<()>) -> Result<()> {
    // The lock of an agent at work is never touched.
    require_unlocked(worktree)?;
    let live = Path::new(&worktree.git_dir).join("index");
    let before = digest(&live);
    let new = Gone(Path::new(&worktree.git_dir).join(format!(".deckel-index-{}", uuid::Uuid::new_v4())));
    if live.exists() {
        files::copy_file(&live, &new.0)?;
    }
    prepare(&new.0)?;

    let lock = lock_of(worktree);
    if fs::OpenOptions::new().write(true).create_new(true).open(&lock).is_err() {
        return Err(Error::LockPresent(lock.to_string_lossy().into_owned()));
    }
    let _lock = Gone(lock);
    if digest(&live) != before {
        return Err(Error::PatchConflict("The staging area changed while Deckel was updating it. Refresh and try again.".into()));
    }
    if new.0.exists() {
        patiently(|| fs::rename(&new.0, &live)).map_err(|error| Error::CommandFailed {
            program: "rename".into(),
            code: error.raw_os_error().unwrap_or(-1),
            words: error.to_string(),
        })?;
    }
    Ok(())
}

fn digest(file: &Path) -> Option<Vec<u8>> {
    patiently(|| fs::read(file)).ok().map(|content| Sha256::digest(content).to_vec())
}
