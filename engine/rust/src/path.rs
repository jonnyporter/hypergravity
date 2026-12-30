//! Paths as the helper writes them: whole, with the signs of the system between their parts, and without the prefix that
//! only Windows itself needs. Paths of files in a repository keep the slashes that Git gives them.

use std::path::{Path, PathBuf};

pub const SEPARATOR: char = std::path::MAIN_SEPARATOR;

/// Without `\\?\` in front.
pub fn plain(path: &Path) -> String {
    let text = path.to_string_lossy();
    if cfg!(windows) {
        if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
            return format!(r"\\{rest}");
        }
        if let Some(rest) = text.strip_prefix(r"\\?\") {
            return rest.to_string();
        }
    }
    text.into_owned()
}

/// With the signs of the system between its parts.
pub fn native(path: &str) -> String {
    if cfg!(windows) { path.replace('/', "\\") } else { path.to_string() }
}

/// The name that every program outside sees: links are followed, and on Windows capitals are as they are on the disk.
pub fn real(path: &str) -> String {
    match std::fs::canonicalize(path) {
        Ok(found) => plain(&found),
        Err(_) => native(path),
    }
}

/// The same for something that may be gone, as far as it is still there.
pub fn real_as_far_as_there(path: &str) -> String {
    let path = Path::new(path);
    for (count, there) in path.ancestors().enumerate() {
        if let Ok(found) = std::fs::canonicalize(there) {
            let mut found = PathBuf::from(plain(&found));
            let rest: Vec<_> = path.components().rev().take(count).collect();
            found.extend(rest.into_iter().rev());
            return found.to_string_lossy().into_owned();
        }
    }
    native(&path.to_string_lossy())
}

pub fn is_absolute(path: &str) -> bool {
    Path::new(path).is_absolute()
}

/// A file of a repository, by the name that Git gives it.
pub fn join(root: &str, name: &str) -> PathBuf {
    let mut path = PathBuf::from(root);
    path.extend(name.split('/').filter(|part| !part.is_empty()));
    path
}

/// The name of something below a folder, with slashes as Git writes them. Empty for the folder itself.
pub fn below(root: &str, path: &str) -> Option<String> {
    let root = root.trim_end_matches(['/', SEPARATOR]);
    let (start, rest) = (path.get(..root.len())?, &path[root.len()..]);
    if !same(start, root) {
        return None;
    }
    if rest.is_empty() {
        return Some(String::new());
    }
    let rest = rest.strip_prefix(['/', SEPARATOR])?;
    Some(if cfg!(windows) { rest.replace('\\', "/") } else { rest.to_string() })
}

/// Whether two paths mean the same place, as far as their text can tell.
pub fn same(first: &str, second: &str) -> bool {
    if !cfg!(windows) {
        return first == second;
    }
    let sign = |c: char| if c == '/' { '\\' } else { c };
    first.chars().map(sign).flat_map(char::to_lowercase).eq(second.chars().map(sign).flat_map(char::to_lowercase))
}

/// Text that is the same for every way of writing one path, to look it up.
pub fn key(path: &str) -> String {
    if cfg!(windows) { path.replace('/', "\\").trim_end_matches('\\').to_lowercase() } else { path.trim_end_matches('/').to_string() }
}

pub fn name(path: &str) -> String {
    Path::new(path).file_name().map_or_else(|| path.to_string(), |name| name.to_string_lossy().into_owned())
}

pub fn parent(path: &str) -> String {
    Path::new(path).parent().map_or_else(|| path.to_string(), |parent| parent.to_string_lossy().into_owned())
}

/// Where files go that are needed for a moment. The helper gives each engine a private place.
pub fn scratch() -> PathBuf {
    PathBuf::from(real(&std::env::temp_dir().to_string_lossy()))
}

/// A folder that is gone when nobody needs it any more.
pub struct TemporaryFolder(PathBuf);

impl TemporaryFolder {
    pub fn new(name: &str) -> std::io::Result<TemporaryFolder> {
        let folder = scratch().join(format!("{name}-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&folder)?;
        Ok(TemporaryFolder(folder))
    }

    pub fn path(&self) -> &Path {
        &self.0
    }

    pub fn text(&self, below: &str) -> String {
        self.0.join(below).to_string_lossy().into_owned()
    }
}

impl Drop for TemporaryFolder {
    fn drop(&mut self) {
        remove_all(&self.0);
    }
}

/// Takes a folder away with everything in it. Git makes its files read only, and on Windows somebody may still be looking
/// at one of them, for example a virus scanner.
pub fn remove_all(folder: &Path) -> bool {
    for attempt in 0..8 {
        match std::fs::remove_dir_all(folder) {
            Ok(()) => return true,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => return true,
            Err(_) => {
                make_writable(folder);
                std::thread::sleep(std::time::Duration::from_millis(10 << attempt.min(5)));
            }
        }
    }
    !folder.exists()
}

#[cfg_attr(windows, allow(clippy::permissions_set_readonly_false))]
fn make_writable(path: &Path) {
    let Ok(info) = path.symlink_metadata() else { return };
    #[cfg(windows)]
    if info.permissions().readonly() {
        let mut rights = info.permissions();
        rights.set_readonly(false);
        let _ = std::fs::set_permissions(path, rights);
    }
    if info.is_dir() {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(path, std::fs::Permissions::from_mode(info.permissions().mode() | 0o700));
        }
        for entry in std::fs::read_dir(path).into_iter().flatten().flatten() {
            make_writable(&entry.path());
        }
    }
}

/// Tries again for a moment while another program holds on to a file.
pub fn patiently<T>(mut work: impl FnMut() -> std::io::Result<T>) -> std::io::Result<T> {
    let mut pause = 5;
    loop {
        match work() {
            // 5: no access, 32 and 33: used by another program.
            Err(error) if cfg!(windows) && pause < 400 && matches!(error.raw_os_error(), Some(5 | 32 | 33)) => {
                std::thread::sleep(std::time::Duration::from_millis(pause));
                pause *= 2;
            }
            result => return result,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_file_is_below_its_folder_and_not_below_one_that_only_starts_the_same() {
        let root = native("/work/shop");
        assert_eq!(below(&root, &native("/work/shop/a/b.txt")).as_deref(), Some("a/b.txt"));
        assert_eq!(below(&root, &root).as_deref(), Some(""));
        assert_eq!(below(&root, &native("/work/shopping/a")), None);
        assert_eq!(below(&root, &native("/work")), None);
    }

    #[cfg(windows)]
    #[test]
    fn windows_paths_are_plain_and_capitals_do_not_matter() {
        assert_eq!(plain(Path::new(r"\\?\C:\Work")), r"C:\Work");
        assert_eq!(plain(Path::new(r"\\?\UNC\server\share")), r"\\server\share");
        assert_eq!(below(r"C:\Work", r"c:\work\Src\A.txt").as_deref(), Some("Src/A.txt"));
        assert_eq!(key("C:/Work/"), key(r"c:\work"));
        let temp = scratch().to_string_lossy().into_owned();
        assert_eq!(real(&temp.to_uppercase()), temp);
        assert_eq!(real_as_far_as_there(&format!(r"{}\nobody\is\here", temp.to_uppercase())), format!(r"{temp}\nobody\is\here"));
    }
}
