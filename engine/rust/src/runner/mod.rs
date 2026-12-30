//! Runs other programs: with a time limit, without a window, and with everything they start.

pub mod tools;
#[cfg(unix)]
mod unix;
#[cfg(windows)]
mod windows;

#[cfg(unix)]
use unix as system;
#[cfg(windows)]
use windows as system;

use crate::error::{Error, Result};
use crate::task;
use std::collections::BTreeMap;
use std::io::{Read, Write};
use std::path::Path;
use std::sync::mpsc::{sync_channel, RecvTimeoutError, SyncSender};
use std::time::{Duration, Instant};

/// Variables that point Git at one particular repository (the list from `git rev-parse --local-env-vars`). Git sets them
/// for hooks, so an engine started from a hook must not pass them on: they would redirect every command to the hook's
/// repository and index instead of the one that was asked for.
pub const REPOSITORY_VARIABLES: [&str; 24] = [
    "GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_QUARANTINE_PATH", "GIT_PREFIX", "GIT_NAMESPACE", "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE",
    "GIT_REPLACE_REF_BASE", "GIT_NO_REPLACE_OBJECTS", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_LITERAL_PATHSPECS",
    "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS", "GIT_EXTERNAL_DIFF", "GIT_DIFF_OPTS", "GIT_ATTR_SOURCE",
];

/// Where Git looks for hooks when none may run. On Windows `/dev/null` is a folder that anybody may make.
#[cfg(windows)]
const NO_HOOKS: &str = "core.hooksPath=//./NUL";
#[cfg(unix)]
const NO_HOOKS: &str = "core.hooksPath=/dev/null";

/// The variables of a program. On Windows their names are the same in capitals and small letters.
#[derive(Debug, Clone, Default)]
pub struct Env(BTreeMap<String, (String, String)>);

impl Env {
    pub fn own() -> Env {
        let mut env = Env::default();
        for (name, value) in std::env::vars_os() {
            env.set(&name.to_string_lossy(), &value.to_string_lossy());
        }
        env
    }

    fn key(name: &str) -> String {
        if cfg!(windows) { name.to_uppercase() } else { name.to_string() }
    }

    pub fn get(&self, name: &str) -> Option<&str> {
        self.0.get(&Env::key(name)).map(|(_, value)| value.as_str())
    }

    pub fn set(&mut self, name: &str, value: &str) {
        self.0.insert(Env::key(name), (name.to_string(), value.to_string()));
    }

    pub fn remove(&mut self, name: &str) {
        self.0.remove(&Env::key(name));
    }

    pub fn iter(&self) -> impl Iterator<Item = (&str, &str)> {
        self.0.values().map(|(name, value)| (name.as_str(), value.as_str()))
    }

    /// For Git: about the repository that is asked for and no other, without questions, locks or the network.
    pub fn for_git(mut self, extra: &[(&str, &str)]) -> Env {
        for name in REPOSITORY_VARIABLES {
            self.remove(name);
        }
        self.set("PATH", tools::path_for_git());
        self.set("GIT_OPTIONAL_LOCKS", "0");
        self.set("GIT_TERMINAL_PROMPT", "0");
        self.set("GIT_NO_LAZY_FETCH", "1");
        self.set("LC_ALL", "en_US.UTF-8");
        for (name, value) in extra {
            self.set(name, value);
        }
        self
    }
}

#[derive(Debug, Clone, Default)]
pub struct Output {
    pub program: String,
    pub code: i32,
    pub signal: Option<i32>,
    pub stdout: Vec<u8>,
    pub stderr: Vec<u8>,
    pub is_timed_out: bool,
    pub is_cancelled: bool,
    pub seconds: f64,
    /// The command printed more than the caller allowed, and the rest was dropped.
    pub is_cut: bool,
}

impl Output {
    pub fn succeeded(&self) -> bool {
        self.code == 0 && !self.is_timed_out && !self.is_cancelled && self.signal.is_none()
    }

    pub fn text(&self) -> String {
        String::from_utf8_lossy(&self.stdout).into_owned()
    }

    pub fn line(&self) -> String {
        self.text().trim().to_string()
    }

    pub fn complaint(&self) -> String {
        String::from_utf8_lossy(&self.stderr).into_owned()
    }

    pub fn failure(&self) -> Error {
        Error::CommandFailed { program: self.program.clone(), code: self.code, words: self.complaint() }
    }

    /// The output of a command that has to succeed.
    pub fn expected(self) -> Result<Output> {
        if self.succeeded() { Ok(self) } else { Err(self.failure()) }
    }
}

type Listener<'a> = &'a (dyn Fn(&str) + Sync);

pub struct Run<'a> {
    program: String,
    args: Vec<String>,
    folder: Option<&'a Path>,
    env: Env,
    input: Option<Vec<u8>>,
    limit: f64,
    most: usize,
    is_stoppable: bool,
    keeps_end: bool,
    ends_leftovers: bool,
    on_output: Option<Listener<'a>>,
}

impl<'a> Run<'a> {
    pub fn new(program: &str, args: &[&str]) -> Run<'a> {
        let mut env = Env::own();
        env.set("PATH", tools::path());
        Run {
            program: tools::resolve(program),
            args: args.iter().map(|arg| arg.to_string()).collect(),
            folder: None,
            env,
            input: None,
            limit: 60.0,
            most: 16 * 1024 * 1024,
            is_stoppable: false,
            keeps_end: false,
            ends_leftovers: false,
            on_output: None,
        }
    }

    pub fn within(mut self, folder: &'a Path) -> Self {
        self.folder = Some(folder);
        self
    }

    pub fn env(mut self, env: Env) -> Self {
        self.env = env;
        self
    }

    pub fn limit(mut self, seconds: f64) -> Self {
        self.limit = seconds;
        self
    }

    /// Ends when the task is cancelled, with whatever it has started.
    pub fn stoppable(mut self) -> Self {
        self.is_stoppable = true;
        self.ends_leftovers = true;
        self
    }

    /// Keeps the last bytes instead of the first ones. In a long build log the error is at the end.
    pub fn keeping_end(mut self, most: usize) -> Self {
        (self.keeps_end, self.most) = (true, most);
        self
    }

    pub fn telling(mut self, listener: Listener<'a>) -> Self {
        self.on_output = Some(listener);
        self
    }

    pub fn go(mut self) -> Result<Output> {
        let start = Instant::now();
        let input = self.input.take();
        let (mut child, pipes) = system::Child::start(&self.program, &self.args, self.folder, &self.env, input.is_some())?;
        let (sender, receiver) = sync_channel::<(usize, Vec<u8>)>(16);
        if let (Some(mut pipe), Some(input)) = (pipes.input, input) {
            // A command that ends before it has read everything is no fault.
            std::thread::spawn(move || pipe.write_all(&input));
        }
        for (index, pipe) in [pipes.output, pipes.errors].into_iter().enumerate() {
            let sender = sender.clone();
            std::thread::spawn(move || read(pipe, index, sender));
        }
        drop(sender);

        let mut kept = [Kept::new(self.most, self.keeps_end), Kept::new(self.most, self.keeps_end)];
        let mut decoders = [Decoder::default(), Decoder::default()];
        let mut open = 2;
        let mut exit: Option<(Instant, system::Exit)> = None;
        let deadline = start + Duration::from_secs_f64(self.limit.max(0.1));
        let (mut is_timed_out, mut is_cancelled) = (false, false);
        let mut force_at: Option<Instant> = None;
        while exit.is_none() || open > 0 {
            // Once the pipes are closed the exit follows within moments.
            let mut is_idle = false;
            if open > 0 {
                match receiver.recv_timeout(Duration::from_millis(50)) {
                    Ok((index, bytes)) if bytes.is_empty() => {
                        open -= 1;
                        self.tell(&decoders[index].rest());
                    }
                    Ok((index, bytes)) => {
                        kept[index].add(&bytes);
                        self.tell(&decoders[index].decode(&bytes));
                    }
                    Err(RecvTimeoutError::Timeout) => is_idle = true,
                    Err(RecvTimeoutError::Disconnected) => open = 0,
                }
            } else {
                child.wait(Duration::from_millis(20));
            }
            if exit.is_none() {
                exit = child.ended().map(|status| (Instant::now(), status));
            }
            let now = Instant::now();
            match &exit {
                None => {
                    let is_late = now >= deadline && !is_timed_out;
                    let is_unwanted = self.is_stoppable && !is_cancelled && task::is_cancelled();
                    if is_late || is_unwanted {
                        is_timed_out |= is_late;
                        is_cancelled |= is_unwanted;
                        child.ask_all_to_end();
                        force_at.get_or_insert(now + Duration::from_millis(350));
                    } else if force_at.is_some_and(|time| now >= time) {
                        child.end_all();
                        force_at = Some(now + Duration::from_secs(1));
                    }
                }
                // The command is done, and something that it left behind holds on to the pipes.
                Some((time, _)) if open > 0 => {
                    let since = now - *time;
                    if (is_idle && self.ends_leftovers) || since > Duration::from_secs(1) {
                        child.end_leftovers();
                    }
                    if since > Duration::from_secs(2) {
                        break;
                    }
                }
                Some(_) => {}
            }
        }
        for decoder in &mut decoders {
            self.tell(&decoder.rest());
        }
        if self.ends_leftovers {
            child.end_leftovers();
        }
        let status = exit.map(|(_, status)| status).unwrap_or_default();
        let [stdout, stderr] = kept;
        Ok(Output {
            program: self.program,
            code: status.code,
            signal: status.signal,
            is_cut: stdout.is_cut,
            stdout: stdout.finish(),
            stderr: stderr.finish(),
            is_timed_out,
            is_cancelled: is_cancelled || (self.is_stoppable && task::is_cancelled()),
            seconds: start.elapsed().as_secs_f64(),
        })
    }

    fn tell(&self, text: &str) {
        if let (Some(listener), false) = (self.on_output, text.is_empty()) {
            listener(text);
        }
    }
}

/// Windows takes about 32,000 letters on one command line.
const MOST_LETTERS: usize = 24_000;

/// Splits names into lists that fit on a command line.
pub fn batches(names: &[String], most: usize) -> Vec<&[String]> {
    let mut lists = Vec::new();
    let (mut start, mut letters) = (0, 0);
    for (index, name) in names.iter().enumerate() {
        if index > start && (index - start == most || letters + name.len() + 3 > MOST_LETTERS) {
            lists.push(&names[start..index]);
            (start, letters) = (index, 0);
        }
        letters += name.len() + 3;
    }
    if start < names.len() {
        lists.push(&names[start..]);
    }
    lists
}

/// A Git command about one folder.
pub struct Git<'a> {
    folder: &'a Path,
    args: Vec<String>,
    extra: Vec<(String, String)>,
    input: Option<Vec<u8>>,
    limit: f64,
    deadline: Option<Instant>,
    most: usize,
    has_patterns: bool,
    is_stoppable: bool,
}

pub fn git<'a, S: AsRef<str>>(folder: &'a Path, args: &[S]) -> Git<'a> {
    Git {
        folder,
        args: args.iter().map(|arg| arg.as_ref().to_string()).collect(),
        extra: Vec::new(),
        input: None,
        limit: 30.0,
        deadline: None,
        most: 64 * 1024 * 1024,
        has_patterns: false,
        is_stoppable: false,
    }
}

impl Git<'_> {
    pub fn with(mut self, extra: &[(String, String)]) -> Self {
        self.extra.extend_from_slice(extra);
        self
    }

    pub fn var(mut self, name: &str, value: &str) -> Self {
        self.extra.push((name.to_string(), value.to_string()));
        self
    }

    pub fn input(mut self, input: impl Into<Vec<u8>>) -> Self {
        self.input = Some(input.into());
        self
    }

    pub fn limit(mut self, seconds: f64) -> Self {
        self.limit = seconds;
        self
    }

    pub fn most(mut self, bytes: usize) -> Self {
        self.most = bytes;
        self
    }

    /// Paths may have patterns in them.
    pub fn with_patterns(mut self) -> Self {
        self.has_patterns = true;
        self
    }

    /// The end for the whole question, and not only for this call.
    pub fn until(mut self, deadline: Instant) -> Self {
        self.deadline = Some(deadline);
        self
    }

    /// Ends as soon as the question is taken back. Only for a call that changes nothing in a repository.
    pub fn stoppable(mut self) -> Self {
        self.is_stoppable = true;
        self
    }

    pub fn go(self) -> Result<Output> {
        let mut args: Vec<&str> = vec!["-c", "core.fsmonitor=false", "-c", NO_HOOKS];
        if cfg!(windows) {
            args.extend(["-c", "core.longpaths=true"]);
        }
        if !self.has_patterns {
            args.push("--literal-pathspecs");
        }
        args.extend(self.args.iter().map(String::as_str));
        let extra: Vec<(&str, &str)> = self.extra.iter().map(|(name, value)| (name.as_str(), value.as_str())).collect();
        let _seat = task::seat();
        let mut run = Run::new(tools::git(), &args).within(self.folder).env(Env::own().for_git(&extra));
        (run.most, run.input) = (self.most, self.input);
        // Waiting for the others of the question must not use up the time of one call.
        run.limit = self.deadline.map_or(self.limit, |deadline| deadline.saturating_duration_since(Instant::now()).as_secs_f64());
        if !self.is_stoppable {
            return run.go();
        }
        task::check()?;
        let output = run.stoppable().go()?;
        task::check().map(|()| output)
    }

    /// The output of a command that has to succeed.
    pub fn expected(self) -> Result<Output> {
        self.go()?.expected()
    }
}

fn read(mut pipe: impl Read, index: usize, sender: SyncSender<(usize, Vec<u8>)>) {
    let mut buffer = vec![0; 65536];
    loop {
        match pipe.read(&mut buffer) {
            Ok(count) if count > 0 => {
                if sender.send((index, buffer[..count].to_vec())).is_err() {
                    return;
                }
            }
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => {}
            _ => {
                let _ = sender.send((index, Vec::new()));
                return;
            }
        }
    }
}

struct Kept {
    bytes: Vec<u8>,
    most: usize,
    keeps_end: bool,
    is_cut: bool,
}

impl Kept {
    fn new(most: usize, keeps_end: bool) -> Kept {
        Kept { bytes: Vec::new(), most, keeps_end, is_cut: false }
    }

    fn add(&mut self, bytes: &[u8]) {
        if self.keeps_end {
            self.bytes.extend_from_slice(bytes);
            if self.bytes.len() > self.most * 2 {
                self.bytes.drain(..self.bytes.len() - self.most);
                self.is_cut = true;
            }
        } else if !self.is_cut {
            let room = self.most - self.bytes.len();
            self.bytes.extend_from_slice(&bytes[..bytes.len().min(room)]);
            self.is_cut = bytes.len() > room;
        }
    }

    fn finish(mut self) -> Vec<u8> {
        if self.bytes.len() > self.most {
            self.bytes.drain(..self.bytes.len() - self.most);
        }
        self.bytes
    }
}

/// Decodes text that comes in pieces without breaking a character that is split between two of them.
#[derive(Default)]
pub struct Decoder {
    pending: Vec<u8>,
}

impl Decoder {
    pub fn decode(&mut self, bytes: &[u8]) -> String {
        self.pending.extend_from_slice(bytes);
        let end = whole_characters(&self.pending);
        let text = String::from_utf8_lossy(&self.pending[..end]).into_owned();
        self.pending.drain(..end);
        text
    }

    pub fn rest(&mut self) -> String {
        String::from_utf8_lossy(&std::mem::take(&mut self.pending)).into_owned()
    }
}

fn whole_characters(bytes: &[u8]) -> usize {
    for (index, byte) in bytes.iter().enumerate().rev().take(3) {
        let length = match byte {
            0x80..=0xBF => continue,
            0xC2..=0xDF => 2,
            0xE0..=0xEF => 3,
            0xF0..=0xF4 => 4,
            _ => 1,
        };
        return if bytes.len() - index < length { index } else { bytes.len() };
    }
    bytes.len()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn python(script: &str) -> Option<Run<'_>> {
        let program = tools::python()?;
        Some(Run::new(&program, &["-c", script]))
    }

    #[test]
    fn characters_survive_every_way_of_cutting() {
        let sample = "ASCII café € 日本語 😀🚀 tail";
        for size in 1..=5 {
            let mut decoder = Decoder::default();
            let mut text: String = sample.as_bytes().chunks(size).map(|chunk| decoder.decode(chunk)).collect();
            text += &decoder.rest();
            assert_eq!(text, sample, "in pieces of {size}");
        }
        let mut cut = Decoder::default();
        assert_eq!(cut.decode(&[0x61, 0xF0, 0x9F]), "a");
        assert_eq!(cut.rest(), "\u{FFFD}");
    }

    #[test]
    fn git_from_a_hook_is_not_sent_to_the_repository_of_the_hook() {
        let mut env = Env::default();
        for (name, value) in [("GIT_DIR", "/elsewhere/.git"), ("GIT_INDEX_FILE", "/elsewhere/index"), ("GIT_WORK_TREE", "/elsewhere"), ("GIT_PREFIX", "x/"), ("HOME", "/h")] {
            env.set(name, value);
        }
        let env = env.for_git(&[("GIT_INDEX_FILE", "/private/index")]);
        assert!(env.get("GIT_DIR").is_none() && env.get("GIT_WORK_TREE").is_none() && env.get("GIT_PREFIX").is_none());
        assert_eq!((env.get("GIT_INDEX_FILE"), env.get("HOME")), (Some("/private/index"), Some("/h")));
    }

    #[test]
    fn a_lot_on_both_pipes_at_once_is_read() {
        let Some(run) = python("import sys\nfor i in range(300):\n    sys.stdout.write('X' * 1024 + '\\n')\n    sys.stderr.write('X' * 1024 + '\\n')") else { return };
        let output = run.limit(20.0).go().unwrap();
        assert!(output.succeeded() && output.stdout.len() >= 300 * 1024 && output.stderr.len() >= 300 * 1024);
    }

    #[test]
    fn text_that_is_told_is_the_text_that_is_kept() {
        let told = std::sync::Mutex::new(String::new());
        let listener = |text: &str| told.lock().unwrap().push_str(text);
        let Some(run) = python("import sys\nsys.stdout.buffer.write((b'a' * 65534) + '😀é中'.encode('utf-8') + (b'b' * 64))") else { return };
        let output = run.telling(&listener).go().unwrap();
        let told = told.lock().unwrap();
        assert!(output.succeeded() && !told.contains('\u{FFFD}'));
        assert_eq!(*told, output.text());
    }

    #[test]
    fn input_that_nobody_reads_is_harmless() {
        let Some(mut run) = python("pass") else { return };
        run.input = Some(vec![0; 4_000_000]);
        assert!(run.go().unwrap().succeeded());
    }

    #[test]
    fn a_program_left_behind_does_not_hold_up_anything_and_is_ended() {
        let script = "import subprocess, sys\np = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\nprint(p.pid)";
        let Some(run) = python(script) else { return };
        let start = Instant::now();
        let output = run.stoppable().go().unwrap();
        assert!(output.succeeded() && start.elapsed() < Duration::from_secs(8));
        assert!(!crate::process::is_alive(output.line().parse().unwrap()));
    }

    #[test]
    fn the_time_limit_ends_the_whole_family() {
        let script = "import subprocess, sys, time\np = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\nprint(p.pid, flush=True)\ntime.sleep(30)";
        let Some(run) = python(script) else { return };
        let output = run.limit(2.0).go().unwrap();
        assert!(output.is_timed_out && !output.succeeded() && output.seconds < 8.0);
        std::thread::sleep(Duration::from_millis(200));
        assert!(!crate::process::is_alive(output.line().parse().unwrap()));
    }

    #[test]
    fn a_task_that_is_cancelled_ends_its_program() {
        let Some(run) = python("import time\nprint('started', flush=True)\ntime.sleep(30)") else { return };
        let task = task::Task::new();
        let listener = |_: &str| task.cancel();
        let output = task::within(Some(task.clone()), || run.stoppable().telling(&listener).go()).unwrap();
        assert!(output.is_cancelled && !output.succeeded() && output.seconds < 8.0);
        assert_eq!(output.line(), "started");
    }

    #[test]
    fn the_end_of_a_long_output_is_kept() {
        let Some(run) = python("import sys\nsys.stdout.write('x' * 900000 + 'the reason')") else { return };
        let output = run.keeping_end(1000).go().unwrap();
        assert!(output.stdout.len() == 1000 && output.text().ends_with("the reason"));
    }

    #[test]
    fn a_program_that_is_not_there_is_an_error() {
        assert!(matches!(Run::new("no-such-program", &[]).go(), Err(Error::CommandFailed { .. })));
    }
}
