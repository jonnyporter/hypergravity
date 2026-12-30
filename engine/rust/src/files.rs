//! Small questions about files, and how they get from one place to another.

use crate::checkpoints::snapshot::hex;
use crate::path::patiently;
use sha2::{Digest, Sha256};
use std::fs;
use std::io::{self, Read};
use std::path::Path;

/// Something is there, also a link that leads nowhere.
pub fn exists(path: &Path) -> bool {
    path.symlink_metadata().is_ok()
}

pub fn is_file(path: &Path) -> bool {
    path.symlink_metadata().is_ok_and(|info| info.is_file())
}

pub fn is_folder(path: &Path) -> bool {
    path.symlink_metadata().is_ok_and(|info| info.is_dir())
}

/// On Windows, a junction counts as well.
pub fn is_link(path: &Path) -> bool {
    path.symlink_metadata().is_ok_and(|info| info.is_symlink())
}

/// Whether no link is on the way to a file, so that it is really where its name says.
pub fn is_in_place(path: &Path) -> bool {
    let path = path.to_string_lossy();
    crate::path::same(&crate::path::real_as_far_as_there(&path), &path)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    File,
    Folder,
    Link,
    /// A pipe, a socket or a device, with the number that the system has for it.
    Special(u32),
}

/// What is at a place, without following a link. Nothing when there is nothing.
pub fn kind(path: &Path) -> io::Result<Option<Kind>> {
    let info = match path.symlink_metadata() {
        Err(error) if matches!(error.kind(), io::ErrorKind::NotFound | io::ErrorKind::NotADirectory) => return Ok(None),
        info => info?,
    };
    Ok(Some(if info.is_symlink() {
        Kind::Link
    } else if info.is_dir() {
        Kind::Folder
    } else if info.is_file() {
        Kind::File
    } else {
        #[cfg(unix)]
        let number = std::os::unix::fs::MetadataExt::mode(&info) & libc::S_IFMT;
        #[cfg(windows)]
        let number = 0;
        Kind::Special(number)
    }))
}

/// Opens a file for reading, but not what a link points to, and without waiting at a pipe.
pub fn open(path: &Path) -> io::Result<fs::File> {
    let mut options = fs::OpenOptions::new();
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::custom_flags(&mut options, libc::O_NONBLOCK | libc::O_NOFOLLOW);
    #[cfg(windows)]
    std::os::windows::fs::OpenOptionsExt::custom_flags(&mut options, windows::Win32::Storage::FileSystem::FILE_FLAG_OPEN_REPARSE_POINT.0);
    let file = patiently(|| options.read(true).open(path))?;
    if file.metadata()?.is_file() { Ok(file) } else { Err(io::ErrorKind::InvalidInput.into()) }
}

/// SHA-256 of the content of a file.
pub fn hash(path: &Path) -> io::Result<String> {
    let mut hasher = Sha256::new();
    io::copy(&mut open(path)?, &mut hasher)?;
    Ok(hex(&hasher.finalize()))
}

#[cfg(unix)]
pub fn is_executable(path: &Path) -> bool {
    path.symlink_metadata().is_ok_and(|info| std::os::unix::fs::MetadataExt::mode(&info) & 0o111 != 0)
}

/// Windows has no such permission.
#[cfg(windows)]
pub fn is_executable(_path: &Path) -> bool {
    false
}

pub fn have_same_content(first: &Path, second: &Path) -> bool {
    let compare = || -> io::Result<bool> {
        let (mut first, mut second) = (fs::File::open(first)?, fs::File::open(second)?);
        if first.metadata()?.len() != second.metadata()?.len() {
            return Ok(false);
        }
        let (mut one, mut two) = (vec![0; 65536], vec![0; 65536]);
        loop {
            let count = first.read(&mut one)?;
            if count == 0 {
                return Ok(second.read(&mut two)? == 0);
            }
            second.read_exact(&mut two[..count])?;
            if one[..count] != two[..count] {
                return Ok(false);
            }
        }
    };
    is_file(first) && is_file(second) && compare().unwrap_or(false)
}

/// A copy with the time of the original. Git uses it to notice files that were edited in the same moment.
pub fn copy_file(from: &Path, to: &Path) -> io::Result<()> {
    patiently(|| fs::copy(from, to))?;
    #[cfg(unix)]
    fs::File::options().write(true).open(to)?.set_modified(from.metadata()?.modified()?)?;
    Ok(())
}

/// A file, a link or a folder with everything in it.
pub fn copy_all(from: &Path, to: &Path) -> io::Result<()> {
    let info = from.symlink_metadata()?;
    if info.is_symlink() {
        return copy_link(from, to);
    }
    if info.is_file() {
        return copy_file(from, to);
    }
    fs::create_dir_all(to)?;
    for entry in fs::read_dir(from)? {
        let entry = entry?;
        copy_all(&entry.path(), &to.join(entry.file_name()))?;
    }
    Ok(())
}

fn copy_link(from: &Path, to: &Path) -> io::Result<()> {
    let target = fs::read_link(from)?;
    #[cfg(unix)]
    return std::os::unix::fs::symlink(target, to);
    #[cfg(windows)]
    if from.is_dir() { std::os::windows::fs::symlink_dir(target, to) } else { std::os::windows::fs::symlink_file(target, to) }
}

/// Every name in a folder and the folders in it, but not behind links.
pub fn any_below(folder: &Path, name: &str, is_wanted: &mut dyn FnMut(&str) -> bool) -> bool {
    fs::read_dir(folder).into_iter().flatten().flatten().any(|entry| {
        let own = entry.file_name().to_string_lossy().into_owned();
        let relative = if name.is_empty() { own } else { format!("{name}/{own}") };
        is_wanted(&relative) || (is_folder(&entry.path()) && any_below(&entry.path(), &relative, is_wanted))
    })
}

pub fn read(path: &Path) -> io::Result<Vec<u8>> {
    let mut content = Vec::new();
    io::Read::read_to_end(&mut open(path)?, &mut content)?;
    Ok(content)
}

/// What Git stores for a text whose lines end the way of Windows. Nothing when they do not, or when it is no text.
pub fn with_plain_ends(content: &[u8]) -> Option<Vec<u8>> {
    let ends_here = |index: usize| content[index] == b'\r' && content.get(index + 1) == Some(&b'\n');
    if content.contains(&0) || !memchr::memchr_iter(b'\r', content).any(ends_here) {
        return None;
    }
    Some((0..content.len()).filter(|index| !ends_here(*index)).map(|index| content[index]).collect())
}

pub fn write(path: &Path, content: &[u8]) -> io::Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    patiently(|| fs::write(path, content))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_whole_line_ends_change() {
        assert_eq!(with_plain_ends(b"one\r\ntwo\rthree\n\r\n\r").as_deref(), Some(b"one\ntwo\rthree\n\n\r".as_slice()));
        assert_eq!(with_plain_ends(b"one\ntwo\r"), None);
        assert_eq!(with_plain_ends(b"\0one\r\n"), None);
    }
}
