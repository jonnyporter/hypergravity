//! The files of a folder once more, for a check that may do with them what it wants. What is written on one side never
//! shows on the other. Where the disk can clone files, that is everything. Elsewhere it is what a person wrote, with links
//! to the installed packages, as long as that takes no more than a moment.

use crate::checkpoints::snapshot::{joined, slashed, Call, Snapshotter};
use crate::disk;
use crate::error::{Error, Result};
use crate::files;
use crate::git::heaps::folders_of;
use crate::git::{names, Worktree};
use crate::path;
use crate::process;
use crate::runner::git;
use crate::task;
use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};

pub struct FolderCopy {
    pub folder: PathBuf,
    /// A mark for the content, the same as the folder had at that moment.
    pub tree: String,
    /// Where Python finds the code of the project, when its environment leads to the original.
    pub python: Vec<PathBuf>,
}

/// Without clones, more than this takes too long.
const MOST_FILES: usize = 6000;
const MOST_BYTES: u64 = 256 * 1024 * 1024;

/// Folders that a tool fills with what the project needs.
const PACKAGES: [&str; 8] = ["node_modules", ".venv", "venv", "vendor", "Pods", "Carthage", "bower_components", "deps"];
/// What was built. It has the paths of the original in it, or is too large.
const PRODUCTS: [&str; 3] = ["target", ".build", "DerivedData"];

fn is_environment(name: &str) -> bool {
    matches!(name, ".venv" | "venv")
}

/// Tools that build for minutes when they cannot go on from the last time.
fn keeps_products(command: &str) -> bool {
    words(command).any(|word| matches!(word, "cargo" | "gradlew" | "gradle" | "mvnw" | "mvn" | "dotnet" | "swift" | "mix" | "msbuild" | "cmake" | "ctest" | "ninja"))
}

/// Such a command writes into the packages, and must not do that through a link.
fn installs(command: &str) -> bool {
    words(command).any(|word| matches!(word, "install" | "ci" | "add" | "sync" | "uv" | "uvx" | "poetry" | "pipenv" | "pdm" | "hatch" | "tox" | "nox"))
}

fn words(command: &str) -> impl Iterator<Item = &str> {
    command.split(|c: char| !c.is_alphanumeric() && c != '_' && c != '-').filter(|word| !word.is_empty())
}

/// What is in the folder, sorted by how it gets into the copy.
#[derive(Default)]
struct Survey {
    folders: Vec<String>,
    files: Vec<String>,
    links: Vec<String>,
    /// Packages that the original has.
    packages: Vec<String>,
    bytes: u64,
}

struct Surveyor<'a> {
    root: &'a str,
    /// Folders in which Git knows no file.
    unknown: BTreeSet<String>,
    /// Other copies of the repository inside of this one.
    copies: BTreeSet<String>,
    has_clones: bool,
}

impl Surveyor<'_> {
    /// False when it is too much.
    fn survey(&self, folder: &str, is_unknown: bool, found: &mut Survey) -> Result<bool> {
        task::check()?;
        for entry in fs::read_dir(path::join(self.root, folder)).into_iter().flatten().flatten() {
            let own = entry.file_name().to_string_lossy().into_owned();
            let name = if folder.is_empty() { own.clone() } else { format!("{folder}/{own}") };
            let Ok(kind) = entry.file_type() else { continue };
            if own == ".git" || self.copies.contains(&path::key(&name)) {
                continue;
            }
            let is_unknown = is_unknown || self.unknown.contains(&name);
            let own = own.as_str();
            if PACKAGES.contains(&own) && (is_unknown || kind.is_symlink()) && !kind.is_file() && !(self.has_clones && kind.is_dir()) {
                found.packages.push(name);
            } else if is_unknown && PRODUCTS.contains(&own) && !(self.has_clones && own == "target") {
                continue;
            } else if kind.is_symlink() {
                found.links.push(name);
            } else if kind.is_dir() {
                found.folders.push(name.clone());
                if !self.survey(&name, is_unknown, found)? {
                    return Ok(false);
                }
            } else {
                found.bytes += entry.metadata().map_or(0, |info| info.len());
                found.files.push(name);
                if !self.has_clones && (found.files.len() > MOST_FILES || found.bytes > MOST_BYTES) {
                    return Ok(false);
                }
            }
        }
        Ok(true)
    }
}

/// Makes a copy with exactly the files of this moment. It has a repository of its own that reads the real one's objects.
/// Nothing when the check has to run where the files are.
pub fn make(worktree: &Worktree, scratch: &Path, command: &str) -> Result<Option<FolderCopy>> {
    let has_clones = disk::can_clone(worktree.folder(), scratch);
    if !has_clones && keeps_products(command) {
        return Ok(None);
    }
    let root = path::real(&worktree.root);
    let list = |args: &[&str], folder: &str| Ok::<_, Error>(names(&git(Path::new(folder), args).limit(120.0).expected()?.stdout).collect::<Vec<_>>());
    let folders = |args: &[&str], folder: &str| Ok::<_, Error>(list(args, folder)?.iter().filter_map(|name| name.strip_suffix('/').map(str::to_string)).collect::<BTreeSet<_>>());
    let copies: Vec<String> = list(&["worktree", "list", "--porcelain", "-z"], &root)?.iter().filter_map(|line| line.strip_prefix("worktree ")).map(path::real).collect();
    let surveyor = Surveyor {
        root: &root,
        unknown: folders(&["ls-files", "-o", "--directory", "-z"], &root)?,
        copies: copies.iter().filter_map(|copy| path::below(&root, copy)).filter(|name| !name.is_empty()).map(|name| path::key(&name)).collect(),
        has_clones,
    };
    let copy = scratch.join(path::name(&worktree.root));
    let index = copy.join(".git").join("index");
    make_repository(worktree, &copy)?;

    // First the mark, then the files. What was written in between is put right afterwards.
    let snapshot = Snapshotter::with_objects(worktree, &copy.join(".git").join("objects")).snapshot(scratch, false, true, Some(&index))?;
    let mut found = Survey::default();
    if !surveyor.survey("", false, &mut found)? {
        return Ok(None);
    }
    // Some tools do not follow links out of the folder, and others write into the packages.
    if found.packages.iter().any(|name| !is_environment(&path::name(name)) || installs(command)) {
        return Ok(None);
    }
    bring(&root, &copy, &found)?;
    let mut packages: Vec<(String, String)> = found.packages.into_iter().map(|name| (root.clone(), name)).collect();
    // A folder that was made for one piece of work has no packages of its own at first. The main folder has them.
    if let (false, Some(main), false) = (worktree.is_main, copies.first(), installs(command)) {
        let ignored = folders(&["ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z"], main).unwrap_or_default();
        packages.extend(ignored.into_iter().filter(|name| PACKAGES.contains(&path::name(name).as_str()) && has_room(&copy, name)).map(|name| (main.clone(), name)));
    }
    let (mut python, mut linked) = (Vec::new(), Vec::new());
    for (from, name) in &packages {
        linked.extend(link_packages(from, name, &copy)?);
        if is_environment(&path::name(name)) {
            python.extend(sources(from, name, &copy));
        }
    }
    if !linked.is_empty() {
        let lines: String = linked.iter().map(|name| format!("\n/{name}")).collect();
        let exclude = copy.join(".git").join("info").join("exclude");
        let known = fs::read_to_string(&exclude).unwrap_or_default();
        fs::write(exclude, format!("{known}{lines}\n"))?;
    }

    // Git compares by size and time, and a copy has both from its original. Only the number on the disk is another.
    let own = disposable(&copy, worktree);
    let snapshotter = Snapshotter::new(&own);
    let changed = ["-c", "core.checkStat=minimal", "-c", "core.trustctime=false", "diff-files", "--name-only", "--no-renames", "--ignore-submodules=all", "-z"];
    let changed = snapshotter.names(&changed, None)?;
    if !changed.is_empty() {
        snapshotter.git(&["checkout-index", "-f", "-z", "--stdin"], Call { input: Some(joined(changed)), ..Default::default() })?;
    }
    // Repositories inside of this one end in a slash.
    let is_brought = |name: &String| packages.iter().any(|(_, folder)| name == folder || name.strip_prefix(folder.as_str()).is_some_and(|rest| rest.starts_with('/')));
    let mut later = snapshotter.names(&["ls-files", "-o", "--exclude-standard", "-z"], None)?;
    later.retain(|name| !name.ends_with('/') && !snapshot.heaps.contains(name) && !is_brought(name));
    if !later.is_empty() {
        // It can also be ignored by a rule that only the original knows.
        let ignored = git(worktree.folder(), &["check-ignore", "-z", "--stdin"]).input(joined(&later)).go()?;
        let ignored: BTreeSet<String> = names(&ignored.stdout).collect();
        later.retain(|name| !ignored.contains(name));
    }
    for name in later {
        let _ = fs::remove_file(path::join(&own.root, &name));
    }
    // The staging area as in a fresh folder, so that Git shows there what is not committed.
    match &worktree.head {
        Some(head) => {
            snapshotter.git(&["read-tree", "-i", "-m", head], Call::default())?;
        }
        None => {
            let _ = fs::remove_file(&index);
        }
    }
    Ok(Some(FolderCopy { folder: copy, tree: snapshot.tree, python }))
}

/// Many programs ask Git for a version, a branch or a list of files. Here they can, and never write to the real repository.
fn make_repository(worktree: &Worktree, copy: &Path) -> Result<()> {
    fs::create_dir_all(copy)?;
    let format = git(worktree.folder(), &["rev-parse", "--show-object-format"]).go()?.line();
    let format = format!("--object-format={}", if format.is_empty() { "sha1" } else { &format });
    git(copy, &["init", "-q", "--template=", &format]).expected()?;
    let repository = copy.join(".git");
    let real = Path::new(&worktree.common_dir);
    for folder in ["objects/info", "info"] {
        fs::create_dir_all(repository.join(folder))?;
    }
    fs::write(repository.join("objects/info/alternates"), format!("{}/objects\n", slashed(real)))?;
    for name in ["info/exclude", "info/attributes"] {
        let _ = fs::copy(real.join(name), repository.join(name));
    }
    // How this repository writes its files.
    let known = git(worktree.folder(), &["config", "--local", "-z", "--get-regexp", "^core\\.(autocrlf|eol|safecrlf|symlinks|filemode|ignorecase|longpaths)$"]).go()?;
    let mut config = fs::read_to_string(repository.join("config")).unwrap_or_default();
    for item in names(&known.stdout) {
        if let Some((name, value)) = item.split_once('\n') {
            config += &format!("[core]\n\t{} = {value}\n", name.trim_start_matches("core."));
        }
    }
    fs::write(repository.join("config"), config)?;
    let refs = git(worktree.folder(), &["for-each-ref", "--format=%(objectname) %(refname)"]).expected()?;
    fs::write(repository.join("packed-refs"), [b"# pack-refs with: sorted \n".as_slice(), &refs.stdout].concat())?;
    let head = match (&worktree.branch, &worktree.head) {
        (None, Some(head)) => format!("{head}\n"),
        (branch, _) => format!("ref: refs/heads/{}\n", branch.as_deref().unwrap_or("main")),
    };
    fs::write(repository.join("HEAD"), head)?;
    Ok(())
}

fn disposable(copy: &Path, worktree: &Worktree) -> Worktree {
    let root = copy.to_string_lossy().into_owned();
    let repository = copy.join(".git").to_string_lossy().into_owned();
    Worktree { id: root.clone(), root, git_dir: repository.clone(), common_dir: repository, is_main: true, ..worktree.clone() }
}

fn bring(from: &str, to: &Path, found: &Survey) -> Result<()> {
    let to = to.to_string_lossy();
    for name in &found.folders {
        fs::create_dir_all(path::join(&to, name))?;
    }
    let copy = |name: &String| {
        task::check()?;
        let (source, target) = (path::join(from, name), path::join(&to, name));
        if disk::clone_file(&source, &target).is_err() {
            // What nobody may read, or is gone by now, is left out.
            let _ = files::copy_file(&source, &target);
        }
        Ok(())
    };
    task::side_by_side(&found.files, 8, copy).into_iter().collect::<Result<Vec<()>>>()?;
    for name in &found.links {
        let (source, target) = (path::join(from, name), path::join(&to, name));
        if files::copy_all(&source, &target).is_err() {
            let real = path::real(&source.to_string_lossy());
            let inside = path::below(from, &real).map_or_else(|| PathBuf::from(&real), |name| path::join(&to, &name));
            if source.is_dir() {
                let _ = disk::link_folder(&inside, &target);
            } else {
                let _ = files::copy_file(&source, &target);
            }
        }
    }
    Ok(())
}

/// Whether nothing is there yet, but the folder around it.
fn has_room(copy: &Path, name: &str) -> bool {
    let place = path::join(&copy.to_string_lossy(), name);
    !files::exists(&place) && place.parent().is_some_and(files::is_folder)
}

/// Every package gets a link of its own, so that tools can still write next to them. One that leads back to the project
/// leads to the copy. Returns what is a link now.
fn link_packages(from: &str, name: &str, copy: &Path) -> Result<Vec<String>> {
    let source = PathBuf::from(path::real(&path::join(from, name).to_string_lossy()));
    let target = path::join(&copy.to_string_lossy(), name);
    if is_environment(&path::name(name)) {
        disk::link_folder(&source, &target)?;
        return Ok(vec![name.to_string()]);
    }
    fs::create_dir_all(&target)?;
    for entry in fs::read_dir(&source)?.flatten() {
        let own = entry.file_name().to_string_lossy().into_owned();
        let place = target.join(&own);
        if own.starts_with('@') && files::is_folder(&entry.path()) {
            fs::create_dir_all(&place)?;
            for inner in fs::read_dir(entry.path())?.flatten() {
                link_package(&inner.path(), &place.join(inner.file_name()), from, copy)?;
            }
        } else if own == "composer" {
            // It finds the project from where it is itself.
            files::copy_all(&entry.path(), &place)?;
        } else if !matches!(own.as_str(), ".cache" | ".vite" | ".vite-temp" | ".vitest") {
            link_package(&entry.path(), &place, from, copy)?;
        }
    }
    Ok(vec![name.to_string()])
}

fn link_package(source: &Path, target: &Path, from: &str, copy: &Path) -> Result<()> {
    if source.is_file() {
        files::copy_file(source, target)?;
        return Ok(());
    }
    let real = path::real(&source.to_string_lossy());
    let is_own = |name: &String| files::is_link(source) && !name.split('/').any(|part| PACKAGES.contains(&part));
    let place = path::below(from, &real).filter(is_own).map(|name| path::join(&copy.to_string_lossy(), &name)).filter(|place| place.is_dir());
    disk::link_folder(place.as_deref().unwrap_or(Path::new(&real)), target)?;
    Ok(())
}

/// An environment of Python can have it written down where the code of the project is. Without this, a test would load the
/// code of the original.
fn sources(from: &str, environment: &str, copy: &Path) -> Vec<PathBuf> {
    let environment = path::join(from, environment);
    let mut packages = vec![environment.join("Lib").join("site-packages")];
    packages.extend(fs::read_dir(environment.join("lib")).into_iter().flatten().flatten().map(|entry| entry.path().join("site-packages")));
    let mut found: Vec<PathBuf> = Vec::new();
    for file in packages.iter().flat_map(|folder| fs::read_dir(folder).into_iter().flatten().flatten()).map(|entry| entry.path()) {
        let name = path::name(&file.to_string_lossy());
        let is_finder = name.starts_with("__editable__") && name.ends_with(".py");
        if !is_finder && !name.ends_with(".pth") && !name.ends_with(".egg-link") {
            continue;
        }
        let Ok(text) = fs::read_to_string(&file) else { continue };
        // The first ones have a folder in each line. The others are a program with the folder of each package in quotes.
        let places: Vec<String> = if is_finder {
            text.split(['\'', '"']).map(|part| part.replace("\\\\", "\\")).filter(|part| path::is_absolute(part)).map(|part| path::parent(&part)).collect()
        } else {
            text.lines().map(|line| line.trim().to_string()).filter(|line| path::is_absolute(line)).collect()
        };
        for name in places.iter().filter_map(|place| path::below(from, &path::real(place))) {
            let place = path::join(&copy.to_string_lossy(), &name);
            if !found.contains(&place) && !folders_of(&format!("{name}/")).any(|part| PACKAGES.contains(&path::name(part).as_str())) {
                found.push(place);
            }
        }
    }
    found
}

/// A folder for one check. It goes away in the background, since nobody has to wait for that.
pub struct Scratch(PathBuf);

const SCRATCH: &str = "deckel-gate-";

impl Scratch {
    /// Where clones work, if there is such a place on the disk of the project. The number of this program is in the name,
    /// so that somebody can clean up after a crash.
    pub fn new(worktree: &Worktree) -> Result<Scratch> {
        let near = Path::new(&worktree.common_dir).join("deckel-checks");
        remove_leftovers_in(&near);
        let mut parent = path::scratch();
        for place in [cache(), Some(near)].into_iter().flatten() {
            if disk::can_clone(worktree.folder(), &parent) {
                break;
            }
            let is_new = !place.exists();
            if fs::create_dir_all(&place).is_ok() && disk::can_clone(worktree.folder(), &place) {
                parent = PathBuf::from(path::real(&place.to_string_lossy()));
                break;
            }
            if is_new {
                let _ = fs::remove_dir(&place);
            }
        }
        // Short, because some programs on Windows cannot use long paths.
        let folder = parent.join(format!("{SCRATCH}{}-{}", std::process::id(), &uuid::Uuid::new_v4().simple().to_string()[..8]));
        fs::create_dir_all(&folder)?;
        Ok(Scratch(folder))
    }

    pub fn path(&self) -> &Path {
        &self.0
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let folder = self.0.clone();
        std::thread::spawn(move || path::remove_all(&folder));
    }
}

fn cache() -> Option<PathBuf> {
    let home = || std::env::var_os("HOME").map(|home| PathBuf::from(home).join(".cache"));
    let base = if cfg!(windows) { std::env::var_os("LOCALAPPDATA").map(PathBuf::from) } else { std::env::var_os("XDG_CACHE_HOME").map(PathBuf::from).or_else(home) };
    base.map(|base| base.join("hypergravity-checks"))
}

/// Removes what programs left behind that ended in the middle of a check.
pub fn remove_leftovers() {
    [Some(path::scratch()), cache()].into_iter().flatten().for_each(|parent| remove_leftovers_in(&parent));
}

fn remove_leftovers_in(parent: &Path) {
    for entry in fs::read_dir(parent).into_iter().flatten().flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        let owner = name.strip_prefix(SCRATCH).and_then(|rest| rest.split('-').next()?.parse::<u32>().ok());
        if owner.is_some_and(|owner| !process::is_alive(owner)) {
            std::thread::spawn(move || path::remove_all(&entry.path()));
        }
    }
}
