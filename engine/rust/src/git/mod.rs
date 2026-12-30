//! What Git knows about a folder.

pub mod clash;
pub mod diff;
pub mod folder;
pub mod heaps;
pub mod radar;
pub mod status;
pub mod touched;
pub mod worktrees;

pub use folder::{places, read_folder, FolderReading, Places, Worktree};
pub use heaps::FileHeaps;

/// The names in a list that Git ends with zeros.
pub fn names(output: &[u8]) -> impl Iterator<Item = String> + '_ {
    output.split(|byte| *byte == 0).filter(|name| !name.is_empty()).map(|name| String::from_utf8_lossy(name).into_owned())
}
