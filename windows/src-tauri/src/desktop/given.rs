//! Files that a person let go over a window or picked. The page can read these and no others.

use super::{away, system};
use crate::require_trusted;
use serde::Serialize;
use std::collections::HashSet;
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use tauri::ipc::Response;
use tauri::{Manager, State, Window, WebviewWindow};

/// What the page asks for at once at most.
const LARGEST_PART: u64 = 4 << 20;

#[derive(Clone, Default)]
pub struct Given(Arc<Mutex<HashSet<PathBuf>>>);

#[derive(Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GivenPath {
    path: String,
    name: String,
    size: u64,
    is_folder: bool,
    /// Where it lies in the folder of the session, for its name in the text.
    inside: Option<String>,
}

pub fn dropped(window: &Window, paths: &[PathBuf]) {
    window.state::<Given>().allow(paths);
}

#[tauri::command]
pub async fn take_dropped(window: WebviewWindow, given: State<'_, Given>, paths: Vec<PathBuf>, folder: Option<PathBuf>, copy_of: Option<PathBuf>) -> Result<Vec<GivenPath>, String> {
    require_trusted(&window)?;
    let given = given.inner().clone();
    away(move || Ok(given.take(paths, folder.as_deref(), copy_of.as_deref()))).await
}

/// The same as dropping them.
#[tauri::command]
pub async fn pick_files(window: WebviewWindow, given: State<'_, Given>, folder: Option<PathBuf>, copy_of: Option<PathBuf>) -> Result<Vec<GivenPath>, String> {
    require_trusted(&window)?;
    let given = given.inner().clone();
    let paths = system::pick_files(&window, folder.clone()).await?;
    given.allow(&paths);
    away(move || Ok(given.take(paths, folder.as_deref(), copy_of.as_deref()))).await
}

#[tauri::command]
pub async fn read_given(window: WebviewWindow, given: State<'_, Given>, path: PathBuf, from: u64, most: u64) -> Result<Response, String> {
    require_trusted(&window)?;
    let given = given.inner().clone();
    away(move || given.read(&path, from, most)).await.map(Response::new)
}

impl Given {
    fn allow(&self, paths: &[PathBuf]) {
        self.0.lock().unwrap().extend(paths.iter().cloned());
    }

    fn take(&self, paths: Vec<PathBuf>, folder: Option<&Path>, copy_of: Option<&Path>) -> Vec<GivenPath> {
        let known: Vec<PathBuf> = {
            let allowed = self.0.lock().unwrap();
            paths.into_iter().filter(|path| allowed.contains(path)).collect()
        };
        known
            .into_iter()
            .filter_map(|path| {
                let path = match same(&path, folder, copy_of) {
                    Some(there) => {
                        self.allow(std::slice::from_ref(&there));
                        there
                    }
                    None => path,
                };
                let about = std::fs::metadata(&path).ok()?;
                let inside = folder.and_then(|root| within(&path, root)).map(|rest| {
                    if rest.as_os_str().is_empty() { ".".to_string() } else { rest.to_string_lossy().into_owned() }
                });
                Some(GivenPath {
                    name: path.file_name().unwrap_or(path.as_os_str()).to_string_lossy().into_owned(),
                    size: if about.is_dir() { 0 } else { about.len() },
                    is_folder: about.is_dir(),
                    path: path.to_string_lossy().into_owned(),
                    inside,
                })
            })
            .collect()
    }

    fn read(&self, path: &Path, from: u64, most: u64) -> Result<Vec<u8>, String> {
        if !self.0.lock().unwrap().contains(path) {
            return Err("Choose this file again.".into());
        }
        let missing = |_| "Couldn’t open this file. Choose it again.".to_string();
        let mut file = File::open(path).map_err(missing)?;
        file.seek(SeekFrom::Start(from)).map_err(missing)?;
        let mut part = Vec::new();
        file.take(most.min(LARGEST_PART)).read_to_end(&mut part).map_err(missing)?;
        Ok(part)
    }
}

/// The rest of a path below a folder. Windows does not tell capital letters from small ones.
fn within(path: &Path, folder: &Path) -> Option<PathBuf> {
    let mut parts = path.components();
    for want in folder.components() {
        let has = parts.next()?;
        let is_same = if cfg!(windows) {
            has.as_os_str().to_string_lossy().to_lowercase() == want.as_os_str().to_string_lossy().to_lowercase()
        } else {
            has == want
        };
        if !is_same {
            return None;
        }
    }
    Some(parts.as_path().to_path_buf())
}

/// Whoever picks a file in the project means the same one in the copy where the agent works, as long as both say the same.
fn same(path: &Path, folder: Option<&Path>, copy_of: Option<&Path>) -> Option<PathBuf> {
    let rest = within(path, copy_of?).filter(|rest| !rest.as_os_str().is_empty())?;
    let there = folder?.join(rest);
    let is_same = if path.is_dir() { there.is_dir() } else { says_the_same(path, &there).unwrap_or(false) };
    is_same.then_some(there)
}

fn says_the_same(one: &Path, other: &Path) -> std::io::Result<bool> {
    let (mut one, mut other) = (File::open(one)?, File::open(other)?);
    if one.metadata()?.len() != other.metadata()?.len() {
        return Ok(false);
    }
    let (mut a, mut b) = (Vec::new(), Vec::new());
    loop {
        a.clear();
        b.clear();
        one.by_ref().take(1 << 20).read_to_end(&mut a)?;
        other.by_ref().take(1 << 20).read_to_end(&mut b)?;
        if a != b {
            return Ok(false);
        }
        if a.is_empty() {
            return Ok(true);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_what_was_given_can_be_read() {
        let root = std::env::temp_dir().join(format!("hg-given-{}", std::process::id()));
        let (project, copy) = (root.join("Plums"), root.join("copy"));
        for folder in [&project, &copy] {
            std::fs::create_dir_all(folder.join("src")).unwrap();
            std::fs::write(folder.join("src").join("a.ts"), "same").unwrap();
        }
        std::fs::write(project.join("b.ts"), "before").unwrap();
        std::fs::write(copy.join("b.ts"), "after!").unwrap();
        let outside = root.join("notes.txt");
        std::fs::write(&outside, "0123456789").unwrap();

        let given = Given::default();
        assert!(given.take(vec![outside.clone()], None, None).is_empty());
        assert!(given.read(&outside, 0, 10).is_err());
        given.allow(&[outside.clone(), project.join("src").join("a.ts"), project.join("b.ts"), copy.clone()]);
        assert_eq!(given.read(&outside, 4, 3).unwrap(), b"456");
        assert_eq!(given.read(&outside, 10, 3).unwrap(), b"");

        let taken = given.take(vec![outside.clone(), project.join("src").join("a.ts"), project.join("b.ts"), copy.clone()], Some(&copy), Some(&project));
        let inside: Vec<_> = taken.iter().map(|one| one.inside.as_deref()).collect();
        let nested = Path::new("src").join("a.ts");
        assert_eq!(inside, [None, nested.to_str(), None, Some(".")]);
        assert_eq!(taken[1].path, copy.join(&nested).to_string_lossy());
        assert_eq!((taken[0].size, taken[0].is_folder, taken[3].is_folder), (10, false, true));
        assert!(given.read(&copy.join(&nested), 0, 9).is_ok());
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_folder_with_the_same_beginning_is_another_one() {
        let root = std::env::temp_dir();
        assert_eq!(within(&root.join("ab").join("c"), &root.join("a")), None);
        assert_eq!(within(&root.join("a").join("c"), &root.join("a")), Some("c".into()));
        #[cfg(windows)]
        assert_eq!(within(Path::new(r"c:\DEV\Plums\x"), Path::new(r"C:\Dev\plums\")), Some("x".into()));
    }
}
