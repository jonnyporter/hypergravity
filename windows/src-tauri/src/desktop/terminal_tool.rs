//! `hyg`, which is inside of the app. Installing it puts a way to it where terminals look: on
//! Windows a small command file, elsewhere a link. Nothing on the search path itself changes.

use crate::require_trusted;
use serde::Serialize;
use std::path::{Path, PathBuf};
use tauri::{AppHandle, Manager, WebviewWindow};

#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
enum State {
    Missing,
    Installed,
    /// Something else has the name.
    Taken,
}

#[derive(Debug, PartialEq, Serialize)]
pub struct TerminalTool {
    state: State,
    /// Where it is, where it would go, or what has the name.
    place: Option<String>,
    /// For whoever has no folder of their own on the search path.
    command: Option<String>,
}

#[cfg(windows)]
const NAME: &str = "hyg.cmd";
#[cfg(not(windows))]
const NAME: &str = "hyg";
/// What tells our command file from any other.
#[cfg(windows)]
const MARK: &str = "rem Hypergravity in Terminal";

/// None where the app was built without it, and in an AppImage, which is somewhere else each time.
fn source(app: &AppHandle) -> Option<PathBuf> {
    if std::env::var_os("APPIMAGE").is_some() {
        return None;
    }
    let source = app.path().resource_dir().ok()?.join("bin").join(NAME);
    source.is_file().then(|| crate::desktop::without_prefix(&source))
}

/// Folders that belong to the person and that terminals look into, the best one first.
fn places() -> Vec<PathBuf> {
    let searched: Vec<PathBuf> = std::env::var_os("PATH").map(|all| std::env::split_paths(&all).collect()).unwrap_or_default();
    #[cfg(windows)]
    let own = [
        std::env::var_os("LOCALAPPDATA").map(|folder| PathBuf::from(folder).join("Microsoft").join("WindowsApps")),
        std::env::var_os("USERPROFILE").map(|folder| PathBuf::from(folder).join(".local").join("bin")),
    ];
    #[cfg(not(windows))]
    let own = [
        Some(PathBuf::from("/usr/local/bin")),
        std::env::var_os("HOME").map(|folder| PathBuf::from(folder).join(".local/bin")),
        std::env::var_os("HOME").map(|folder| PathBuf::from(folder).join("bin")),
    ];
    own.into_iter().flatten().filter(|place| searched.iter().any(|one| is_same(one, place))).collect()
}

fn is_same(one: &Path, other: &Path) -> bool {
    let plain = |path: &Path| path.to_string_lossy().trim_end_matches(['/', '\\']).to_string();
    if cfg!(windows) { plain(one).eq_ignore_ascii_case(&plain(other)) } else { plain(one) == plain(other) }
}

/// Where it leads, when it is one of ours.
#[cfg(windows)]
fn target_of(path: &Path) -> Option<PathBuf> {
    let text = std::fs::read_to_string(path).ok().filter(|text| text.contains(MARK))?;
    let line = text.lines().find(|line| line.trim_start().starts_with("@\"") || line.trim_start().starts_with('"'))?;
    Some(PathBuf::from(line.split('"').nth(1)?.replace("%%", "%")))
}

#[cfg(not(windows))]
fn target_of(path: &Path) -> Option<PathBuf> {
    std::fs::read_link(path).ok().filter(|target| target.ends_with("Hypergravity/bin/hyg"))
}

#[cfg(windows)]
fn put(source: &Path, path: &Path) -> std::io::Result<()> {
    let source = source.to_string_lossy().replace('%', "%%");
    std::fs::write(path, format!("@echo off\r\n{MARK}\r\n\"{source}\" %*\r\n"))
}

#[cfg(not(windows))]
fn put(source: &Path, path: &Path) -> std::io::Result<()> {
    std::os::unix::fs::symlink(source, path)
}

/// Every name a terminal would take for `hyg` in this folder.
fn others(place: &Path) -> Vec<PathBuf> {
    let names: &[&str] = if cfg!(windows) { &["hyg.exe", "hyg.com", "hyg.bat", "hyg.ps1"] } else { &[] };
    names.iter().map(|name| place.join(name)).collect()
}

fn look(source: &Path, places: &[PathBuf]) -> TerminalTool {
    let told = |state, path: Option<&Path>| TerminalTool { state, place: path.map(|path| path.to_string_lossy().into_owned()), command: None };
    for place in places {
        let path = place.join(NAME);
        if let Some(target) = target_of(&path) {
            // One for an older or moved copy of the app can go.
            if is_same(&target, source) {
                return told(State::Installed, Some(place));
            }
        } else if std::fs::symlink_metadata(&path).is_ok() {
            return told(State::Taken, Some(&path));
        }
        if let Some(other) = others(place).into_iter().find(|other| other.exists()) {
            return told(State::Taken, Some(&other));
        }
    }
    let free = places.iter().find(|place| can_write(place));
    let mut tool = told(State::Missing, free.map(PathBuf::as_path));
    if free.is_none() && !cfg!(windows) {
        tool.command = Some(format!("sudo ln -sf '{}' /usr/local/bin/hyg", source.display()));
    }
    tool
}

fn can_write(place: &Path) -> bool {
    let probe = place.join(format!(".hypergravity-{}", std::process::id()));
    let made = std::fs::OpenOptions::new().write(true).create_new(true).open(&probe).is_ok();
    made && std::fs::remove_file(&probe).is_ok()
}

/// Takes away what leads to Hypergravity, nothing else.
fn remove(places: &[PathBuf]) -> std::io::Result<()> {
    for path in places.iter().map(|place| place.join(NAME)).filter(|path| target_of(path).is_some()) {
        std::fs::remove_file(path)?;
    }
    Ok(())
}

fn change(source: &Path, places: &[PathBuf], install: bool) -> Result<(), String> {
    let failed = |_| "The command wasn’t changed. Check the rights of that folder.".to_string();
    let now = look(source, places);
    if !install {
        return remove(places).map_err(failed);
    }
    match (now.state, now.place) {
        (State::Missing, Some(place)) => {
            remove(places).map_err(failed)?;
            put(source, &Path::new(&place).join(NAME)).map_err(failed)
        }
        _ => Ok(()),
    }
}

#[tauri::command]
pub async fn get_terminal_tool(window: WebviewWindow, app: AppHandle) -> Result<Option<TerminalTool>, String> {
    require_trusted(&window)?;
    super::away(move || Ok(source(&app).map(|source| look(&source, &places())))).await
}

#[tauri::command]
pub async fn change_terminal_tool(window: WebviewWindow, app: AppHandle, install: bool) -> Result<Option<TerminalTool>, String> {
    require_trusted(&window)?;
    super::away(move || {
        let Some(source) = source(&app) else { return Ok(None) };
        let places = places();
        change(&source, &places, install)?;
        Ok(Some(look(&source, &places)))
    })
    .await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn it_goes_in_and_out_and_leaves_others_alone() {
        let root = std::env::temp_dir().join(format!("hg-terminal-{}", std::process::id()));
        let (first, second, app) = (root.join("first 100%"), root.join("second"), root.join("Hypergravity").join("bin"));
        for folder in [&first, &second, &app] {
            std::fs::create_dir_all(folder).unwrap();
        }
        let source = app.join(NAME);
        std::fs::write(&source, "").unwrap();
        let places = vec![first.clone(), second.clone()];

        assert_eq!(look(&source, &places).state, State::Missing);
        change(&source, &places, true).unwrap();
        let now = look(&source, &places);
        assert_eq!((now.state, now.place.as_deref()), (State::Installed, first.to_str()));

        // The app was moved, so the old one may be replaced.
        let moved = root.join("else").join("Hypergravity").join("bin");
        std::fs::create_dir_all(&moved).unwrap();
        let moved = moved.join(NAME);
        std::fs::write(&moved, "").unwrap();
        assert_eq!(look(&moved, &places).state, State::Missing);
        change(&moved, &places, true).unwrap();
        assert_eq!(look(&moved, &places).state, State::Installed);
        change(&moved, &places, false).unwrap();
        assert!(!first.join(NAME).exists());

        std::fs::write(second.join(NAME), "somebody else's").unwrap();
        assert_eq!(look(&source, &places).state, State::Taken);
        change(&source, &places, true).unwrap();
        change(&source, &places, false).unwrap();
        assert_eq!(std::fs::read_to_string(second.join(NAME)).unwrap(), "somebody else's");
        std::fs::remove_dir_all(root).unwrap();
    }
}
