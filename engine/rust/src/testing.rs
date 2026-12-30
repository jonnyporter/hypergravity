//! Real repositories for tests, made by shell scripts and kept apart from the settings of whoever runs them.

use crate::path::TemporaryFolder;
use crate::runner::Env;
use std::path::PathBuf;
use std::process::{Command, Stdio};

/// The scripts are the ones of the Mac, which are for zsh. `print` is the only word of it that bash does not know. Windows
/// has no mark for programs and seldom allows links, so there Git is told about both.
const WORDS: &str = r#"
print() {
    local by=' '
    while [[ $1 == -* ]]; do
        [[ $1 == *l* ]] && by=$'\n'
        if [[ $1 == -- ]]; then shift; break; fi
        shift
    done
    local IFS="$by"; printf '%s\n' "$*"
}
if [[ $OSTYPE == msys ]]; then
    chmod() { local sign=-x; [[ $1 == 755 ]] && sign=+x; git update-index --add --chmod=$sign "$2"; }
    ln() { git update-index --add --cacheinfo "120000,$(printf %s "$2" | git hash-object -w --stdin),$3"; git checkout -q -- "$3"; }
    here() { pwd -W; }
else
    here() { pwd; }
fi
"#;

/// Several folders next to each other, one of them with a repository.
pub struct Fixture {
    pub base: TemporaryFolder,
    /// The words that the scripts know, apart from the shell's own.
    words: &'static str,
}

fn shell() -> PathBuf {
    if !cfg!(windows) {
        return "bash".into();
    }
    // Git for Windows brings one along, and `bash` alone can be the one of a Linux below Windows.
    let told = Command::new("git").arg("--exec-path").output().expect("Git is there");
    let place = PathBuf::from(String::from_utf8_lossy(&told.stdout).trim());
    place.ancestors().nth(3).expect("Git has a folder").join("bin").join("bash.exe")
}

/// Without the spaces that every line has because of the code around it.
pub fn flush_left(script: &str) -> String {
    let first = script.lines().find(|line| !line.trim().is_empty()).unwrap_or_default();
    let indent = &first[..first.len() - first.trim_start().len()];
    script.lines().map(|line| line.strip_prefix(indent).unwrap_or(line)).collect::<Vec<_>>().join("\n")
}

impl Fixture {
    pub fn new(name: &str, repository: &str, words: &'static str) -> Fixture {
        let base = TemporaryFolder::new(name).expect("there is a folder for tests");
        for folder in [repository, "store", "store/template"] {
            std::fs::create_dir_all(base.path().join(folder)).expect("there is a folder for tests");
        }
        // Every repository starts with this. The engine reads the settings of the computer, and there line ends can be converted.
        std::fs::write(base.path().join("store/template/config"), "[core]\n\tautocrlf = false\n").expect("a file can be written");
        Fixture { base, words }
    }

    pub fn path(&self, folder: &str) -> String {
        folder.split('/').fold(self.base.path().to_path_buf(), |path, part| path.join(part)).to_string_lossy().into_owned()
    }

    /// What the script says. It ends at the first command that fails, and so does the test.
    pub fn run(&self, folder: &str, script: &str) -> String {
        // Not on the command line, where Windows has its own mind about quotes. It is no part of any repository here.
        let file = self.base.path().join("store").join(format!("{}.sh", uuid::Uuid::new_v4()));
        // It goes there by itself: Windows does not move a folder in which a program was started.
        let script = format!("cd '{folder}'\n{WORDS}\n{}\n{}", self.words, flush_left(script));
        std::fs::write(&file, &script).expect("a file can be written");
        let mut command = Command::new(shell());
        for (name, _) in Env::own().iter().filter(|(name, _)| name.to_uppercase().starts_with("GIT_")) {
            command.env_remove(name);
        }
        for role in ["AUTHOR", "COMMITTER"] {
            command.env(format!("GIT_{role}_NAME"), "Test").env(format!("GIT_{role}_EMAIL"), "test@example.invalid");
        }
        command.env("GIT_CONFIG_GLOBAL", "/dev/null").env("GIT_CONFIG_NOSYSTEM", "1").env("GIT_OPTIONAL_LOCKS", "0").env("LC_ALL", "C.UTF-8");
        command.env("GIT_TEMPLATE_DIR", self.base.path().join("store").join("template")).env("BASH_ENV", "");
        let output = command.args(["--noprofile", "--norc", "-e"]).arg(&file).current_dir(self.base.path()).stdin(Stdio::null()).output();
        let output = output.expect("there is a shell");
        std::fs::remove_file(&file).expect("the script can go");
        assert!(output.status.success(), "The script failed: {script}\n{}", String::from_utf8_lossy(&output.stderr));
        String::from_utf8_lossy(&output.stdout).trim().to_string()
    }
}
