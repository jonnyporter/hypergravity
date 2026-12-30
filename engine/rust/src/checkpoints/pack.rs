//! Git writes one file for every new version of a file, and Windows has each of them looked at by the virus scanner. For many
//! at once that takes minutes. In one pack they are there in a moment, and `git add` finds them.

use super::snapshot::{is_attributes, joined, Call, Snapshotter};
use crate::error::Result;
use crate::files;
use crate::git::names;
use std::collections::BTreeSet;

/// Below this, starting one more program takes longer.
const MANY: usize = 40;
/// Larger files go the usual way.
const LARGE: u64 = 8 * 1024 * 1024;
/// As much as one pack may have, because all of it is in memory for a moment.
const PACK: usize = 64 * 1024 * 1024;

/// Stores the content of files, as far as it can be known here. It is only a help: whatever is missing, Git adds itself.
pub fn store_together(snapshotter: &Snapshotter, files: &[&String]) -> Result<()> {
    if files.len() < MANY {
        return Ok(());
    }
    let conversion = snapshotter.conversion()?;
    let has_attributes = conversion.has_attributes || snapshotter.file(".gitattributes").exists() || files.iter().any(|name| is_attributes(name));
    let converts = conversion.is_auto || conversion.is_input || has_attributes;
    let filtered = if has_attributes { filtered(snapshotter, files)? } else { BTreeSet::new() };

    let mut stream = Vec::new();
    for name in files.iter().filter(|name| !filtered.contains(name.as_str())) {
        let file = snapshotter.file(name);
        if !file.symlink_metadata().is_ok_and(|info| info.is_file() && info.len() <= LARGE) {
            continue;
        }
        let Ok(content) = files::read(&file) else { continue };
        let content = if converts { files::with_plain_ends(&content).unwrap_or(content) } else { content };
        stream.extend_from_slice(format!("blob\ndata {}\n", content.len()).as_bytes());
        stream.extend_from_slice(&content);
        stream.push(b'\n');
        if stream.len() > PACK {
            store(snapshotter, std::mem::take(&mut stream))?;
        }
    }
    if stream.is_empty() { Ok(()) } else { store(snapshotter, stream) }
}

fn store(snapshotter: &Snapshotter, stream: Vec<u8>) -> Result<()> {
    // Without the limit, a small pack is taken apart into single files again.
    let args = ["-c", "fastimport.unpackLimit=1", "fast-import", "--quiet"];
    snapshotter.try_git(&args, Call { input: Some(stream), ..Default::default() }).map(|_| ())
}

/// Files that a program changes before Git stores them, for example Git LFS.
fn filtered(snapshotter: &Snapshotter, files: &[&String]) -> Result<BTreeSet<String>> {
    let output = snapshotter.git(&["check-attr", "--stdin", "-z", "filter"], Call { input: Some(joined(files)), ..Default::default() })?;
    let answers: Vec<String> = names(&output).collect();
    Ok(answers.chunks_exact(3).filter(|answer| !matches!(answer[2].as_str(), "unspecified" | "unset")).map(|answer| answer[0].clone()).collect())
}
