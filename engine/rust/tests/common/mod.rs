//! A real repository, and the real program to ask about it.

// Not every file of tests needs all of this.
#![allow(dead_code)]

use hypergravity_engine::path::TemporaryFolder;
use hypergravity_engine::runner::tools;
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicI64, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

/// The shell knows `commit <title>`, a minute after the last one, `copy <branch>`, which makes a folder next to the
/// repository, and `runnable <file>`, which also works where files have no such permission. `print` is the one of zsh.
const HELPERS: &str = r#"
print() { if [ "$1" = -l ]; then shift; printf '%s\n' "$@"; else printf '%s\n' "$*"; fi; }
tick() {
  local now; read -r now 2>/dev/null < "$TALK/clock" || now=$(($(date +%s) - 7200))
  now=$((now + 60)); echo $now > "$TALK/clock"
  export GIT_AUTHOR_DATE="@$now +0000" GIT_COMMITTER_DATE="@$now +0000"
}
commit() { tick; git add -A; git commit -q -m "$1"; }
copy() { git worktree add -q -b $1 ../$1 main; }
runnable() { chmod +x "$1"; git add -- "$1"; git update-index --chmod=+x -- "$1"; }
"#;

/// Longer than any question may take, so that only a program that hangs gets here.
const PATIENCE: Duration = Duration::from_secs(120);

/// What the program has said so far, and whether it can say more.
#[derive(Default)]
struct Said {
    lines: Mutex<(Vec<Value>, bool)>,
    news: Condvar,
}

impl Said {
    fn lines(&self) -> MutexGuard<'_, (Vec<Value>, bool)> {
        self.lines.lock().unwrap_or_else(|broken| broken.into_inner())
    }
}

// The order matters: the program has to end before its folder can go.
pub struct Talk {
    program: Program,
    said: Arc<Said>,
    count: AtomicI64,
    base: TemporaryFolder,
}

struct Program(Mutex<(Child, Option<ChildStdin>)>);

impl Program {
    fn parts(&self) -> MutexGuard<'_, (Child, Option<ChildStdin>)> {
        self.0.lock().unwrap_or_else(|broken| broken.into_inner())
    }

    /// The end of the questions is the end of the program. One that does not see it is stopped.
    fn close(&self) -> bool {
        let mut parts = self.parts();
        parts.1 = None;
        let end = Instant::now() + Duration::from_secs(20);
        while Instant::now() < end {
            if let Ok(Some(status)) = parts.0.try_wait() {
                return status.success();
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        let _ = parts.0.kill();
        let _ = parts.0.wait();
        false
    }
}

impl Drop for Program {
    fn drop(&mut self) {
        self.close();
    }
}

impl Talk {
    /// A repository `repo` with `numbers.txt` and `hello.txt` in one commit, and then what the script does there.
    pub fn new(script: &str) -> Talk {
        let base = TemporaryFolder::new("engine").expect("a temporary folder");
        for name in ["repo", "temp"] {
            std::fs::create_dir(base.path().join(name)).expect("a folder");
        }
        std::fs::write(base.path().join("gitconfig"), "[core]\n\tautocrlf = false\n").expect("a file");
        let mut command = Command::new(env!("CARGO_BIN_EXE_hypergravity-engine"));
        clean(&mut command, &base);
        // Its own place for what it needs for a moment, as the helper gives it one.
        for name in ["TEMP", "TMP", "TMPDIR"] {
            command.env(name, base.path().join("temp"));
        }
        let mut child = command.arg(base.path().join("store")).stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().expect("the program starts");
        let (input, output) = (child.stdin.take(), child.stdout.take().expect("its output"));
        let said = Arc::new(Said::default());
        let listener = said.clone();
        std::thread::spawn(move || {
            for line in BufReader::new(output).split(b'\n').map_while(Result::ok) {
                let line = serde_json::from_slice(&line).unwrap_or_else(|_| json!({"not_json": String::from_utf8_lossy(&line)}));
                listener.lines().0.push(line);
                listener.news.notify_all();
            }
            listener.lines().1 = true;
            listener.news.notify_all();
        });
        let talk = Talk { program: Program(Mutex::new((child, input))), said, count: AtomicI64::new(0), base };
        talk.sh("git init -q -b main .; print -l one two three four five six seven > numbers.txt; print hello > hello.txt; commit Start");
        if !script.is_empty() {
            talk.sh(script);
        }
        talk
    }

    pub fn base(&self) -> &std::path::Path {
        self.base.path()
    }

    /// A folder next to the repository or the repository itself, written as the engine writes it.
    pub fn path(&self, name: &str) -> String {
        self.base.text(name)
    }

    /// Runs a script with Git Bash in the repository. It ends at the first command that fails.
    pub fn sh(&self, script: &str) -> String {
        self.sh_in("repo", script)
    }

    pub fn sh_in(&self, folder: &str, script: &str) -> String {
        self.try_sh(folder, script).unwrap_or_else(|words| panic!("The script failed: {script}\n{words}"))
    }

    /// What the script prints, or its complaint.
    pub fn try_sh(&self, folder: &str, script: &str) -> Result<String, String> {
        // From a file, because the shell of Git for Windows reads quotes on a command line in its own way.
        let file: PathBuf = self.base().join(format!("script-{}.sh", self.new_number()));
        std::fs::write(&file, format!("{HELPERS}\n{script}\n")).map_err(|error| error.to_string())?;
        let (program, before) = tools::shell();
        let mut command = Command::new(program);
        clean(&mut command, &self.base);
        command.env("TALK", self.path("").replace('\\', "/").trim_end_matches('/'));
        for role in ["AUTHOR", "COMMITTER"] {
            command.env(format!("GIT_{role}_NAME"), "Test").env(format!("GIT_{role}_EMAIL"), "test@example.invalid");
        }
        let output = command.args(before).args(["--noprofile", "--norc", "-e"]).arg(&file).current_dir(self.base().join(folder)).stdin(Stdio::null()).output();
        let output = output.map_err(|error| error.to_string())?;
        let _ = std::fs::remove_file(&file);
        if !output.status.success() {
            return Err(String::from_utf8_lossy(&output.stderr).into_owned());
        }
        Ok(String::from_utf8_lossy(&output.stdout).trim().to_string())
    }

    /// A number that no other question has.
    pub fn new_number(&self) -> i64 {
        self.count.fetch_add(1, Ordering::SeqCst) + 1
    }

    /// Writes one line as it is.
    pub fn write(&self, line: &str) {
        let mut parts = self.program.parts();
        let input = parts.1.as_mut().expect("the program still takes questions");
        input.write_all(format!("{line}\n").as_bytes()).and_then(|()| input.flush()).expect("the program reads");
    }

    /// Asks without waiting, and gives the number of the question. It gets a new one unless it has its own.
    pub fn send(&self, mut question: Value) -> i64 {
        let id = question["id"].as_i64().unwrap_or_else(|| self.new_number());
        question["id"] = id.into();
        self.write(&question.to_string());
        id
    }

    /// Asks one question and waits for its answer, the whole line with `ok` or `error`.
    pub fn ask(&self, question: Value) -> Value {
        let id = self.send(question);
        self.answer(id)
    }

    /// Waits for the answer to a question that was sent before.
    pub fn answer(&self, id: i64) -> Value {
        let is_answer = |line: &Value| line["id"].as_i64() == Some(id) && line["event"].is_null();
        let end = Instant::now() + PATIENCE;
        let mut lines = self.said.lines();
        loop {
            if let Some(answer) = lines.0.iter().rev().find(|line| is_answer(line)) {
                return answer.clone();
            }
            let left = end.saturating_duration_since(Instant::now());
            assert!(!lines.1, "The program ended before it answered question {id}.");
            assert!(!left.is_zero(), "The program does not answer question {id}.");
            lines = self.said.news.wait_timeout(lines, left).unwrap_or_else(|broken| broken.into_inner()).0;
        }
    }

    /// Everything that was said, in its order.
    pub fn said(&self) -> Vec<Value> {
        self.said.lines().0.clone()
    }

    /// Everything that belongs to one question.
    pub fn said_to(&self, id: i64) -> Vec<Value> {
        self.said().into_iter().filter(|line| line["id"].as_i64() == Some(id)).collect()
    }

    pub fn waits(&self, seconds: f64, is_so: impl Fn() -> bool) -> bool {
        let end = Instant::now() + Duration::from_secs_f64(seconds);
        while Instant::now() < end {
            if is_so() {
                return true;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        is_so()
    }

    /// Ends the questions and waits for the program. What it said until then stays in `said`. True when it ended well.
    pub fn close(&self) -> bool {
        let is_good = self.program.close();
        self.waits(10.0, || self.said.lines().1);
        is_good
    }
}

/// Without the settings of this person and of a hook that runs these tests. What a program wants to keep, such as the logs
/// of npm, goes into the folder of the test and not into the home of whoever runs it.
fn clean(command: &mut Command, base: &TemporaryFolder) {
    for (name, _) in std::env::vars_os() {
        if name.to_string_lossy().to_uppercase().starts_with("GIT_") {
            command.env_remove(&name);
        }
    }
    let home = base.path().join("home");
    std::fs::create_dir_all(&home).expect("a home");
    for name in ["HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"] {
        command.env(name, &home);
    }
    command.env_remove("BASH_ENV");
    command.env("GIT_CONFIG_GLOBAL", base.path().join("gitconfig")).env("GIT_CONFIG_NOSYSTEM", "1");
}
