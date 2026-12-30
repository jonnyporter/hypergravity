//! Checks: tests, types, lint and builds, whether somebody wrote them down or the project brings them along.

pub mod copy;
pub mod finder;
pub mod first_failure;
pub mod results;
pub mod room;

use crate::checkpoints::snapshot::{current_tree, make_objects, Snapshotter};
use crate::date::Date;
use crate::error::Result;
use crate::git::{names, Worktree};
use crate::path;
use crate::runner::{git, tools, Env, Output, Run, REPOSITORY_VARIABLES};
use crate::store::{new_id, GateObstacle, GateRun, GateSpec, GateStatus, Store, SHELL};
use copy::Scratch;
use finder::CheckFinder;
use results::{plain, TestResults};
use room::CheckRoom;
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

const MOST_OUTPUT: usize = 4 * 1024 * 1024;
const MOST_KEPT: usize = 8000;

/// The id comes from what the check is, so that results can be matched to it later.
fn spec(workspace: &str, name: String, program: String, args: Vec<String>, folder: &str, timeout: u32, preset: &str) -> GateSpec {
    let place = if folder.is_empty() { "." } else { folder };
    let what = [workspace, place, &program].into_iter().chain(args.iter().map(String::as_str)).collect::<Vec<_>>().join("\0");
    let mut id = [0; 16];
    id.copy_from_slice(&Sha256::digest(what)[..16]);
    GateSpec {
        id: uuid::Uuid::from_bytes(id).hyphenated().to_string().to_uppercase(),
        workspace_path: workspace.to_string(),
        name,
        executable: program,
        arguments: args,
        folder: place.to_string(),
        timeout_seconds: timeout,
        preset: preset.to_string(),
        is_trusted: true,
    }
}

/// A command as somebody would type it. The same command in the same folder is always the same check.
pub fn written(command: &str, name: Option<&str>, folder: &str, worktree: &Worktree) -> GateSpec {
    let words = command.trim();
    let first = words.lines().next().unwrap_or("");
    let short = || if first.chars().count() > 60 { first.chars().take(59).chain(['…']).collect() } else { first.to_string() };
    let folder = if folder == "." { "" } else { folder };
    spec(&worktree.common_dir, name.map_or_else(short, str::to_string), SHELL.into(), vec!["-c".into(), words.into()], folder, 900, "custom")
}

/// Calls for what happens on the way.
pub struct Conditions<'a> {
    /// There is no room for it yet.
    pub on_wait: &'a dyn Fn(),
    /// It has its place.
    pub on_start: &'a dyn Fn(),
    pub on_output: &'a (dyn Fn(&str) + Sync),
}

pub struct Checks<'a> {
    pub store: &'a Store,
    pub room: &'a CheckRoom,
}

impl Checks<'_> {
    /// The checks somebody wrote, then the ones the project brings along, those of `folder` first.
    pub fn suggested(&self, worktree: &Worktree, folder: &str) -> Vec<GateSpec> {
        let mut saved = self.store.specs(&worktree.common_dir).unwrap_or_default();
        // A folder that was made for one piece of work has no packages of its own at first, and gets them from the main folder.
        let main_root = (!worktree.is_main && path::name(&worktree.common_dir) == ".git").then(|| path::parent(&worktree.common_dir));
        let mut found = CheckFinder { root: &worktree.root, main_root, workspace: &worktree.common_dir }.find();

        let places: BTreeSet<&str> = found.iter().map(|spec| spec.folder.as_str()).filter(|place| *place != ".").collect();
        if !places.is_empty() {
            let input = places.into_iter().collect::<Vec<_>>().join("\0");
            let ignored = git(worktree.folder(), &["check-ignore", "-z", "--stdin"]).input(input).go().map(|output| output.stdout).unwrap_or_default();
            let ignored: BTreeSet<String> = names(&ignored).collect();
            found.retain(|spec| !ignored.contains(&spec.folder));
        }
        if !folder.is_empty() {
            let is_near = |spec: &GateSpec| spec.folder == folder || spec.folder.strip_prefix(folder).is_some_and(|rest| rest.starts_with('/'));
            found.sort_by_key(|spec| !is_near(spec));
        }
        // The user's own come first and do not hide the ones found in the project.
        found.retain(|spec| !saved.iter().any(|own| own.summary() == spec.summary() && own.folder == spec.folder));
        found.truncate(finder::MOST);
        saved.extend(found);
        saved
    }

    pub fn saved_ids(&self, worktree: &Worktree) -> BTreeSet<String> {
        self.store.specs(&worktree.common_dir).unwrap_or_default().into_iter().map(|spec| spec.id).collect()
    }

    /// What the checks said about exactly this content, with the newest result of each. The mark is the one of `run`.
    pub fn results(&self, worktree: &Worktree, tree: &str) -> Result<Vec<GateRun>> {
        let mut seen = BTreeSet::new();
        let mut runs = self.store.runs_for(&worktree.id, tree)?;
        runs.retain(|run| {
            matches!(run.status, GateStatus::Passed | GateStatus::Failed | GateStatus::TimedOut | GateStatus::Blocked) && seen.insert(run.gate_id.clone())
        });
        Ok(runs)
    }

    /// Runs a check for the files as they are, without a trace in the repository. Files that Git was not told about, in the
    /// thousands, are there as well, but not in the mark of the result.
    pub fn run(&self, spec: &GateSpec, worktree: &Worktree, conditions: &Conditions) -> Result<GateRun> {
        let id = new_id();
        let mut run = GateRun {
            gate_id: spec.id.clone(),
            gate_name: spec.name.clone(),
            worktree_id: worktree.id.clone(),
            checkpoint_id: None,
            tree: String::new(),
            status: GateStatus::Cancelled,
            exit_code: None,
            signal_code: None,
            started_at: Date::now(),
            finished_at: None,
            duration_seconds: 0.0,
            log_path: self.store.logs.join(format!("gate-{id}.log")).to_string_lossy().into_owned(),
            log_excerpt: String::new(),
            command_summary: spec.summary(),
            results: None,
            ran_in_folder: None,
            obstacle: None,
            id,
        };
        match self.run_in_room(spec, worktree, conditions, &mut run) {
            Err(error) if error.is_stop() => {
                (run.status, run.finished_at) = (GateStatus::Cancelled, Some(Date::now()));
                self.store.save_run(&run)?;
            }
            result => result?,
        }
        Ok(run)
    }

    fn run_in_room(&self, spec: &GateSpec, worktree: &Worktree, conditions: &Conditions, run: &mut GateRun) -> Result<()> {
        let _place = self.room.enter(conditions.on_wait)?;
        (conditions.on_start)();
        let scratch = Scratch::new(worktree)?;
        let temporary = scratch.path().join("tmp");
        fs::create_dir_all(&temporary)?;

        let objects = make_objects(scratch.path(), &worktree.common_dir)?;
        // The files, once more. Where that is not possible, the check has to run where they are.
        let copy = copy::make(worktree, scratch.path(), &spec.summary())?;
        let is_copy = copy.is_some();
        let (folder, python) = match copy {
            Some(copy) => {
                run.tree = copy.tree;
                (copy.folder, copy.python)
            }
            None => {
                run.tree = current_tree(worktree, Some(&objects), true)?;
                (PathBuf::from(&worktree.root), vec![])
            }
        };
        (run.status, run.started_at) = (GateStatus::Running, Date::now());
        run.ran_in_folder = (!is_copy).then_some(true);
        self.store.save_run(run)?;

        let (status, log) = match self.start(spec, &folder, &temporary, &python, !is_copy, conditions, run) {
            Ok(Some(output)) => {
                let tree = run.tree.clone();
                self.judge(output, &folder, run, || is_copy || is_unchanged(worktree, &tree, &objects).unwrap_or(false))
            }
            Ok(None) => (GateStatus::Blocked, run.log_excerpt.clone()),
            Err(error) => {
                run.duration_seconds = Date::now().seconds_since(run.started_at);
                (GateStatus::Failed, error.to_string())
            }
        };
        (run.status, run.finished_at) = (status, Some(Date::now()));
        run.log_excerpt = end_of(&log, MOST_KEPT).to_string();
        let _ = fs::write(&run.log_path, &log);
        self.store.save_run(run)?;
        for old in self.store.delete_old_runs(run, 20)? {
            let _ = fs::remove_file(old.log_path);
        }
        Ok(())
    }

    /// Nothing when it could not start. The run then has the reason.
    #[allow(clippy::too_many_arguments)]
    fn start(&self, spec: &GateSpec, folder: &Path, temporary: &Path, python: &[PathBuf], is_live: bool, conditions: &Conditions, run: &mut GateRun) -> Result<Option<Output>> {
        let place = if spec.folder == "." { "" } else { &spec.folder };
        let directory = path::join(&folder.to_string_lossy(), place);
        if !directory.is_dir() {
            (run.obstacle, run.log_excerpt) = (Some(GateObstacle::NoFolder), format!("The folder {place} is not there."));
            return Ok(None);
        }
        let (program, args) = match (spec.executable.as_str(), spec.arguments.as_slice()) {
            // From a file, so that every sign in it arrives as it was written.
            ("/bin/sh" | "/bin/zsh", [option, words]) if option == "-c" => {
                let (shell, before) = tools::shell();
                let ending = if shell.to_lowercase().ends_with("cmd.exe") { "cmd" } else if before.contains(&"-File") { "ps1" } else { "sh" };
                let script = temporary.with_file_name(format!("check.{ending}"));
                fs::write(&script, if ending == "cmd" { format!("@echo off\r\n{}\r\n", words.replace('\n', "\r\n")) } else { format!("{words}\n") })?;
                (Some(shell), before.iter().map(|word| word.to_string()).chain([script.to_string_lossy().into_owned()]).collect())
            }
            // A program of the project itself, or one that is installed.
            (name, args) if name.contains('/') && !path::is_absolute(name) => (tools::program_at(&directory.join(path::native(name.trim_start_matches("./")))), args.to_vec()),
            (name, args) => (tools::find(name), args.to_vec()),
        };
        let Some(program) = program else {
            (run.obstacle, run.log_excerpt) = (Some(GateObstacle::NoProgram), format!("{} is not installed.", spec.executable));
            return Ok(None);
        };
        // People know the folder they work in, not the one that is gone when they read this.
        let names = PathNames::new(folder);
        let lines = WholeLines::new(|text: &str| (conditions.on_output)(&names.shortened(&plain(text))));
        let take = |text: &str| lines.take(text);
        let environment = environment(spec, &directory, temporary, python, is_live);
        let args: Vec<&str> = args.iter().map(String::as_str).collect();
        let command = Run::new(&program, &args).within(&directory).env(environment).limit(f64::from(spec.timeout_seconds.max(1)));
        let output = command.stoppable().keeping_end(MOST_OUTPUT).telling(&take).go()?;
        lines.finish();
        Ok(Some(output))
    }

    fn judge(&self, output: Output, folder: &Path, run: &mut GateRun, is_unchanged: impl FnOnce() -> bool) -> (GateStatus, String) {
        let names = PathNames::new(folder);
        let read = |bytes: &[u8]| names.shortened(&plain(&String::from_utf8_lossy(bytes)));
        let (out, errors) = (read(&output.stdout), read(&output.stderr));
        let log = if out.is_empty() || errors.is_empty() { out + &errors } else { format!("{out}\n--- stderr ---\n{errors}") };
        (run.duration_seconds, run.exit_code, run.signal_code) = (output.seconds, Some(output.code), output.signal);
        let mut results = TestResults::read(&log);
        // A script can lose the exit code of its tests on the way.
        let has_passed = output.succeeded() && results.failed == 0;
        if !has_passed {
            (results.first_failure, results.failures) = (first_failure::first_failure(&log), first_failure::failures(&log));
        }
        run.results = Some(results);
        let status = if output.is_cancelled {
            GateStatus::Cancelled
        } else if output.is_timed_out {
            GateStatus::TimedOut
        } else if !is_unchanged() {
            GateStatus::Stale
        } else if has_passed {
            GateStatus::Passed
        } else {
            GateStatus::Failed
        };
        (status, log)
    }
}

/// Whether every file is as it was. New ones are fine, since many tools leave something behind.
fn is_unchanged(worktree: &Worktree, tree: &str, objects: &Path) -> Result<bool> {
    let now = current_tree(worktree, Some(objects), true)?;
    let changes = ["diff-tree", "-r", "--name-only", "--no-renames", "--diff-filter=a", "-z", tree, &now];
    Ok(now == tree || Snapshotter::with_objects(worktree, objects).names(&changes, None)?.is_empty())
}

fn environment(spec: &GateSpec, directory: &Path, temporary: &Path, python: &[PathBuf], is_live: bool) -> Env {
    let mut env = Env::own();
    let command = spec.summary();
    for name in REPOSITORY_VARIABLES.into_iter().chain(["FORCE_COLOR", "CLICOLOR_FORCE", "VIRTUAL_ENV"]) {
        env.remove(name);
    }
    env.set("PATH", tools::path());
    let place = temporary.to_string_lossy();
    if cfg!(windows) {
        env.set("TEMP", &place);
        env.set("TMP", &place);
        // Without a console, Python would write in the signs of one country only, and fail on all others.
        if env.get("PYTHONIOENCODING").is_none() {
            env.set("PYTHONIOENCODING", "utf-8");
        }
    }
    env.set("TMPDIR", &format!("{place}{}", path::SEPARATOR));
    env.set("GIT_TERMINAL_PROMPT", "0");
    env.set("NO_COLOR", "1");
    env.set("TERM", "dumb");
    // Without it some test tools wait for changes and never end. Some builds take every warning for an error with it.
    if !command.contains("build") && env.get("CI").is_none() {
        env.set("CI", "true");
    }
    if is_live && env.get("PYTHONPYCACHEPREFIX").is_none() {
        env.set("PYTHONPYCACHEPREFIX", &temporary.join("pycache").to_string_lossy());
    }
    // A package can be installed for everyone from the original folder. Its code has to come from this one.
    let mut sources: Vec<PathBuf> = python.to_vec();
    if (command.contains("pytest") || command.contains("unittest")) && directory.join("src").exists() {
        sources.insert(0, directory.join("src"));
    }
    if !sources.is_empty() {
        sources.extend(env.get("PYTHONPATH").map(|known| std::env::split_paths(known).collect::<Vec<_>>()).unwrap_or_default());
        if let Ok(joined) = std::env::join_paths(sources) {
            env.set("PYTHONPATH", &joined.to_string_lossy());
        }
    }
    env
}

/// The last letters of a text.
pub fn end_of(text: &str, most: usize) -> &str {
    match text.char_indices().rev().nth(most.saturating_sub(1)) {
        Some((start, _)) => &text[start..],
        None => text,
    }
}

/// The ways in which programs write the path of a folder.
struct PathNames(Vec<String>);

impl PathNames {
    fn new(folder: &Path) -> PathNames {
        let native = folder.to_string_lossy().into_owned();
        let mut names = vec![native.clone()];
        if cfg!(windows) {
            let slashed = native.replace('\\', "/");
            // Git Bash writes /c/work, and /tmp for the folder of temporary files.
            let shell = slashed.split_once(":/").map(|(disk, rest)| format!("/{}/{rest}", disk.to_lowercase()));
            let is_temporary = |place: &&Path| path::name(&place.to_string_lossy()).eq_ignore_ascii_case("temp") || **place == std::env::temp_dir();
            let short = folder.ancestors().skip(1).filter(is_temporary).filter_map(|place| path::below(&place.to_string_lossy(), &native)).map(|rest| format!("/tmp/{rest}"));
            let short: Vec<String> = short.collect();
            names = [native.replace('\\', "\\\\"), native, slashed].into_iter().chain(shell).chain(short.into_iter().rev()).collect();
        }
        PathNames(names)
    }

    fn shortened(&self, text: &str) -> String {
        let mut text = text.to_string();
        for name in self.0.iter().filter(|name| !name.is_empty()) {
            if text.contains(name.as_str()) {
                for sign in ["\\\\", "\\", "/"] {
                    text = text.replace(&format!("{name}{sign}"), "");
                }
                text = text.replace(name.as_str(), ".");
            }
        }
        text
    }
}

/// Passes output on in whole lines, so that no path and no letter is cut in the middle.
struct WholeLines<F: Fn(&str)> {
    rest: Mutex<String>,
    on_lines: F,
}

impl<F: Fn(&str)> WholeLines<F> {
    fn new(on_lines: F) -> WholeLines<F> {
        WholeLines { rest: Mutex::default(), on_lines }
    }

    fn take(&self, text: &str) {
        let mut rest = self.rest.lock().unwrap_or_else(|broken| broken.into_inner());
        rest.push_str(text);
        // At the very end, the other half of a line end may still come.
        let known = rest.strip_suffix('\r').unwrap_or(&rest);
        if let Some(end) = known.rfind(['\n', '\r']) {
            (self.on_lines)(&rest[..=end]);
            rest.drain(..=end);
        }
    }

    fn finish(&self) {
        let mut rest = self.rest.lock().unwrap_or_else(|broken| broken.into_inner());
        if !rest.is_empty() {
            (self.on_lines)(&rest);
        }
        rest.clear();
    }
}
