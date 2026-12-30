//! Where the programs are.

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{LazyLock, Mutex};

fn home() -> Option<PathBuf> {
    std::env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).filter(|home| !home.is_empty()).map(PathBuf::from)
}

fn more_folders() -> Vec<PathBuf> {
    let mut folders = Vec::new();
    #[cfg(windows)]
    {
        let below = |name: &str, rest: &str| std::env::var_os(name).map(|base| PathBuf::from(base).join(rest));
        folders.extend(below("ProgramFiles", "Git\\cmd"));
        folders.extend(below("LOCALAPPDATA", "Programs\\Git\\cmd"));
        folders.extend(below("ProgramFiles", "nodejs"));
        folders.extend(below("APPDATA", "npm"));
        folders.extend(home().into_iter().flat_map(|home| [home.join(".cargo\\bin"), home.join(".local\\bin")]));
    }
    #[cfg(unix)]
    {
        folders.extend(["/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"].map(PathBuf::from));
        folders.extend(home().into_iter().flat_map(|home| [home.join(".nvm/current/bin"), home.join(".cargo/bin"), home.join(".local/bin"), home.join("bin")]));
    }
    folders
}

fn joined(folders: &[PathBuf]) -> String {
    std::env::join_paths(folders).map(|path| path.to_string_lossy().into_owned()).unwrap_or_default()
}

static FOLDERS: LazyLock<Vec<PathBuf>> = LazyLock::new(|| {
    let mut folders: Vec<PathBuf> = Vec::new();
    let own = std::env::var_os("PATH").unwrap_or_default();
    // A relative place would depend on the folder that a program is started in.
    for folder in std::env::split_paths(&own).chain(more_folders()).filter(|folder| folder.is_absolute()) {
        if !folders.contains(&folder) {
            folders.push(folder);
        }
    }
    folders
});

static PATH: LazyLock<String> = LazyLock::new(|| joined(&FOLDERS));

/// The usual places, and those where tools are when nothing says so.
pub fn path() -> &'static str {
    &PATH
}

struct GitProgram {
    program: String,
    path: String,
    #[cfg_attr(unix, allow(dead_code))]
    root: Option<PathBuf>,
}

/// Git for Windows has a small program in front that only starts the real one, and would do so thousands of times.
static GIT: LazyLock<GitProgram> = LazyLock::new(|| {
    let found = resolve("git");
    let plain = GitProgram { program: found.clone(), path: path().to_string(), root: None };
    if cfg!(unix) {
        return plain;
    }
    let real = std::fs::canonicalize(&found).map(|path| crate::path::plain(&path)).unwrap_or(found);
    for root in Path::new(&real).ancestors().skip(1).take(4) {
        for system in ["mingw64", "clangarm64", "ucrt64", "mingw32"] {
            let program = root.join(system).join("bin").join("git.exe");
            if program.is_file() {
                let mut folders = vec![root.join(system).join("bin"), root.join("usr").join("bin")];
                folders.extend(FOLDERS.iter().filter(|folder| **folder != folders[0] && **folder != folders[1]).cloned().collect::<Vec<_>>());
                return GitProgram { program: program.to_string_lossy().into_owned(), path: joined(&folders), root: Some(root.to_path_buf()) };
            }
        }
    }
    plain
});

pub fn git() -> &'static str {
    &GIT.program
}

pub fn path_for_git() -> &'static str {
    &GIT.path
}

/// The program that runs a command as somebody wrote it, with what comes before the command.
pub fn shell() -> (String, Vec<&'static str>) {
    #[cfg(windows)]
    {
        let bash = GIT.root.as_ref().map(|root| root.join("bin").join("bash.exe")).filter(|bash| bash.is_file());
        if let Some(bash) = bash {
            return (bash.to_string_lossy().into_owned(), vec![]);
        }
        for name in ["pwsh", "powershell"] {
            if let Some(found) = find(name) {
                return (found, vec!["-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]);
            }
        }
        (std::env::var("ComSpec").unwrap_or_else(|_| "C:\\Windows\\System32\\cmd.exe".into()), vec!["/d", "/c"])
    }
    #[cfg(unix)]
    {
        let shell = if Path::new("/bin/bash").is_file() { "/bin/bash" } else { "/bin/sh" };
        (shell.to_string(), vec![])
    }
}

/// The Python of the system. On Windows a name may lead to a page of the store instead of a program.
pub fn python() -> Option<String> {
    let names: &[&str] = if cfg!(windows) { &["python", "python3", "py"] } else { &["python3", "python"] };
    names.iter().find_map(|name| find(name))
}

static FOUND: LazyLock<Mutex<HashMap<String, String>>> = LazyLock::new(Default::default);

/// The full path of a program, or nothing when it is not installed.
pub fn find(name: &str) -> Option<String> {
    if Path::new(name).is_absolute() {
        return is_program(Path::new(name)).then(|| name.to_string());
    }
    let mut known = FOUND.lock().unwrap_or_else(|broken| broken.into_inner());
    if let Some(found) = known.get(name) {
        return Some(found.clone());
    }
    let found = FOLDERS.iter().find_map(|folder| program_at(&folder.join(name)))?;
    known.insert(name.to_string(), found.clone());
    Some(found)
}

/// The full path of a program, or its name when nobody knows where it is.
pub fn resolve(name: &str) -> String {
    find(name).unwrap_or_else(|| name.to_string())
}

/// The program with this path, where Windows leaves out `.exe` or `.cmd`.
pub fn program_at(path: &Path) -> Option<String> {
    if cfg!(windows) {
        let name = path.file_name()?.to_string_lossy().into_owned();
        let known = std::env::var("PATHEXT").unwrap_or_else(|_| ".COM;.EXE;.BAT;.CMD".into());
        let known: Vec<&str> = known.split(';').filter(|ending| [".com", ".exe", ".bat", ".cmd"].contains(&ending.to_lowercase().as_str())).collect();
        if known.iter().any(|ending| name.to_lowercase().ends_with(&ending.to_lowercase())) {
            return is_program(path).then(|| path.to_string_lossy().into_owned());
        }
        return known.iter().map(|ending| path.with_file_name(format!("{name}{}", ending.to_lowercase()))).find(|path| is_program(path)).map(|path| path.to_string_lossy().into_owned());
    }
    is_program(path).then(|| path.to_string_lossy().into_owned())
}

#[cfg(windows)]
fn is_program(path: &Path) -> bool {
    match std::fs::symlink_metadata(path) {
        Ok(info) if info.is_dir() => false,
        // What stands in for a program of the store cannot be opened like a file.
        Ok(info) if info.len() == 0 => super::windows::is_store_program(path),
        Ok(_) => path.is_file(),
        Err(_) => false,
    }
}

#[cfg(unix)]
fn is_program(path: &Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    path.metadata().is_ok_and(|info| info.is_file() && info.permissions().mode() & 0o111 != 0)
}
