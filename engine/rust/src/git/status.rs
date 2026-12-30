//! Reads what `git status --porcelain=v2 -z` says.

use crate::path;
use crate::runner::git;
use crate::{files, task};
use sha1::Sha1;
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;
use std::path::Path;

/// Larger files are taken as Git reports them.
const LARGE: u64 = 8 * 1024 * 1024;

#[derive(Debug, Default, PartialEq)]
pub struct Status {
    pub head: Option<String>,
    pub branch: Option<String>,
    pub staged: BTreeSet<String>,
    pub unstaged: BTreeSet<String>,
    pub untracked: BTreeSet<String>,
    /// Former names of renamed files. They count as changed, but not as extra files.
    pub renamed_from: BTreeSet<String>,
    /// A merge is under way, and Git could not decide in these.
    pub unmerged: BTreeSet<String>,
    /// Files with another size or time than the staged ones, and the blobs of those.
    compared: Vec<(String, String)>,
}

impl Status {
    /// What is said about this folder, without the files that are the same as before.
    pub fn of(folder: &Path, output: &[u8]) -> Status {
        let mut status = Status::read(output);
        let compared = std::mem::take(&mut status.compared);
        for name in unchanged(folder, &compared) {
            status.unstaged.remove(name);
        }
        status
    }

    fn read(output: &[u8]) -> Status {
        let mut status = Status::default();
        let mut entries = super::names(output);
        while let Some(entry) = entries.next() {
            match entry.split_once(' ') {
                Some(("#", words)) => match words.split_once(' ') {
                    Some(("branch.oid", oid)) if oid != "(initial)" => status.head = Some(oid.to_string()),
                    Some(("branch.head", name)) if name != "(detached)" => status.branch = Some(name.to_string()),
                    _ => {}
                },
                Some(("?", path)) => {
                    status.untracked.insert(path.to_string());
                }
                // 1 XY sub mH mI mW hH hI path
                Some(("1", _)) => status.add_changed(entry.splitn(9, ' ').collect(), 9),
                // 2 XY sub mH mI mW hH hI Xscore path, and then the former path
                Some(("2", _)) => {
                    status.add_changed(entry.splitn(10, ' ').collect(), 10);
                    status.renamed_from.extend(entries.next());
                }
                Some(("u", _)) => {
                    if let Some(path) = entry.splitn(11, ' ').nth(10) {
                        for list in [&mut status.staged, &mut status.unstaged, &mut status.unmerged] {
                            list.insert(path.to_string());
                        }
                    }
                }
                _ => {}
            }
        }
        status
    }

    fn add_changed(&mut self, fields: Vec<&str>, count: usize) {
        if let (true, [x, y]) = (fields.len() == count, fields.get(1).map_or(&[][..], |marks| marks.as_bytes())) {
            let path = fields[count - 1];
            if *x != b'.' {
                self.staged.insert(path.to_string());
            }
            if *y != b'.' {
                self.unstaged.insert(path.to_string());
            }
            if *y == b'M' && fields[4] == fields[5] && fields[4].starts_with("100") {
                self.compared.push((path.to_string(), fields[7].to_string()));
            }
        }
    }

    pub fn all_open(&self) -> BTreeSet<String> {
        [&self.staged, &self.unstaged, &self.untracked, &self.renamed_from].into_iter().flatten().cloned().collect()
    }
}

/// Git takes a file as changed when it has another size than before. When only the ends of its lines are others, and Git
/// stores both ways the same, that is no change.
fn unchanged<'a>(folder: &Path, compared: &'a [(String, String)]) -> Vec<&'a str> {
    enum Look {
        Same,
        /// The same with the ends of lines that Git stores, if it converts them here.
        MaybeSame,
        Changed,
    }
    let root = folder.to_string_lossy();
    let look = |(name, blob): &(String, String)| {
        let file = path::join(&root, name);
        if !file.symlink_metadata().is_ok_and(|info| info.is_file() && info.len() <= LARGE) {
            return Look::Changed;
        }
        let Ok(content) = files::read(&file) else { return Look::Changed };
        if is_blob(blob, &content) {
            return Look::Same;
        }
        match files::with_plain_ends(&content) {
            Some(plain) if is_blob(blob, &plain) => Look::MaybeSame,
            _ => Look::Changed,
        }
    };
    let looks = task::side_by_side(compared, 8, look);
    let (mut same, mut maybe) = (Vec::new(), Vec::new());
    for ((name, blob), look) in compared.iter().zip(looks) {
        match look {
            Look::Same => same.push(name.as_str()),
            Look::MaybeSame if !name.contains(['\n', '\r']) && !name.starts_with('"') => maybe.push((name.as_str(), blob)),
            _ => {}
        }
    }
    if !maybe.is_empty() {
        let input: String = maybe.iter().map(|(name, _)| format!("{name}\n")).collect();
        let output = git(folder, &["-c", "core.safecrlf=false", "hash-object", "--stdin-paths"]).input(input).limit(20.0).go();
        let hashes = output.ok().filter(|output| output.succeeded()).map(|output| output.text()).unwrap_or_default();
        same.extend(maybe.iter().zip(hashes.lines()).filter(|((_, blob), hash)| blob == hash).map(|((name, _), _)| *name));
    }
    same
}

fn is_blob(blob: &str, content: &[u8]) -> bool {
    fn hash<D: Digest>(content: &[u8]) -> Vec<u8> {
        D::new().chain_update(format!("blob {}\0", content.len())).chain_update(content).finalize().to_vec()
    }
    let hash = if blob.len() == 40 { hash::<Sha1>(content) } else { hash::<Sha256>(content) };
    hash.iter().map(|byte| format!("{byte:02x}")).collect::<String>() == blob
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_kind_of_entry_is_read() {
        let output = [
            "# branch.oid 1111", "# branch.head main", "1 .M N... 100644 100644 100644 aa bb a file.txt", "1 A. N... 000000 100644 100644 00 bb new.txt",
            "2 R. N... 100644 100644 100644 aa aa R100 to.txt", "from.txt", "u UU N... 100644 100644 100644 100644 aa bb cc both.txt", "? loose.txt", "",
        ]
        .join("\0");
        let status = Status::read(output.as_bytes());
        assert_eq!((status.head.as_deref(), status.branch.as_deref()), (Some("1111"), Some("main")));
        let list = |names: &BTreeSet<String>| names.iter().cloned().collect::<Vec<_>>().join(",");
        assert_eq!(list(&status.staged), "both.txt,new.txt,to.txt");
        assert_eq!(list(&status.unstaged), "a file.txt,both.txt");
        assert_eq!((list(&status.untracked), list(&status.renamed_from), list(&status.unmerged)), ("loose.txt".into(), "from.txt".into(), "both.txt".into()));
        assert_eq!(status.all_open().len(), 6);
        assert_eq!(status.compared, [("a file.txt".to_string(), "bb".to_string())]);
        let empty = Status::read(b"# branch.oid (initial)\0# branch.head (detached)\0");
        assert_eq!(empty, Status::default());
    }
}
