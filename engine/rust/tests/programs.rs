//! What runs in a folder, and ending it. Only programs that these tests start themselves are ever ended.

mod common;

use common::Talk;
use serde_json::{json, Value};
use std::fs;
use std::path::Path;
use std::process::{Command, Stdio};

/// Serves a port, or does not listen when it is asked to end. When the test is cut off, it ends by itself: as soon as the
/// folder is gone, or after two minutes.
const SERVER: &str = r#"
import os, signal, socket, sys, time
def goodbye(*_):
    open(sys.argv[1] + ".end", "w").write("asked")
    sys.exit(0)
for name in ["SIGTERM", "SIGINT", "SIGBREAK"]:
    if hasattr(signal, name):
        signal.signal(getattr(signal, name), signal.SIG_IGN if "stubborn" in sys.argv else goodbye)
s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen()
open(sys.argv[1], "w").write(str(s.getsockname()[1]))
end = time.time() + 120
while time.time() < end and os.path.exists(sys.argv[1]): time.sleep(0.05)
"#;

const STARTER: &str = "import subprocess, sys\nsys.exit(subprocess.run([sys.executable, 'serve.py', 'port']).returncode)\n";

fn talk() -> Talk {
    let talk = Talk::new("copy other");
    fs::write(talk.base().join("repo/serve.py"), SERVER).unwrap();
    fs::write(talk.base().join("repo/dev.py"), STARTER).unwrap();
    talk
}

/// Starts something in the repository that goes on by itself, as an agent's server does, and gives its port.
fn start(talk: &Talk, arguments: &[&str], has_own_console: bool) -> u64 {
    let folder = talk.base().join("repo");
    let mut command = Command::new(if cfg!(windows) { "python" } else { "python3" });
    command.args(arguments).current_dir(&folder).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    #[cfg(windows)]
    if has_own_console {
        std::os::windows::process::CommandExt::creation_flags(&mut command, 0x0800_0000);
    }
    #[cfg(unix)]
    let _ = has_own_console;
    let mut child = command.spawn().expect("Python starts");
    // Somebody has to collect its exit code.
    std::thread::spawn(move || child.wait());
    let port = || fs::read_to_string(folder.join("port")).ok()?.parse::<u64>().ok();
    assert!(talk.waits(20.0, || port().is_some()), "the server starts");
    port().unwrap()
}

fn running(talk: &Talk, folders: &[&str]) -> Vec<Value> {
    let paths: Vec<String> = folders.iter().map(|name| talk.path(name)).collect();
    talk.ask(json!({"do": "running", "paths": paths}))["ok"]["programs"].as_array().expect("programs").clone()
}

fn column(programs: &[Value], name: &str) -> Vec<Value> {
    programs.iter().map(|program| program[name].clone()).collect()
}

fn stop(talk: &Talk, folders: &[&str], program: &Value, force: bool) -> Value {
    let paths: Vec<String> = folders.iter().map(|name| talk.path(name)).collect();
    talk.ask(json!({"do": "stop", "paths": paths, "pid": program["pid"], "started_at": program["started_at"], "force": force}))
}

fn was_asked(folder: &Path) -> bool {
    fs::read_to_string(folder.join("repo/port.end")).is_ok()
}

#[test]
fn one_entry_for_a_program_with_all_it_started_and_all_of_it_ends() {
    let talk = talk();
    let dev = talk.base().join("repo").join("dev.py").to_string_lossy().into_owned();
    let port = start(&talk, &[&dev, "--watch"], true);
    let found = running(&talk, &["repo", "other"]);
    assert_eq!(found.len(), 1, "{found:?}");
    let program = &found[0];
    assert_eq!((&program["ports"], &program["folder"], &program["name"]), (&json!([port]), &json!(talk.path("repo")), &json!("python")));
    let command = program["command"].as_str().unwrap();
    assert!(command.ends_with("dev.py --watch") && !command.contains(['/', '\\']), "{command}");
    assert_eq!([&program["is_left_over"], &program["runs_away"], &program["is_agent"]], [false, false, false]);
    assert!(program["memory"].as_u64().unwrap() > 1_000_000);
    assert!(running(&talk, &["other"]).is_empty());

    // With another start time it is another program, and so nobody is ended.
    let mut wrong = program.clone();
    wrong["started_at"] = "2020-01-01T00:00:00.000000Z".into();
    assert_eq!(stop(&talk, &["repo", "other"], &wrong, false)["why"], "not_running");
    assert_eq!(stop(&talk, &["other"], program, false)["why"], "not_running");
    assert!(!was_asked(talk.base()));

    let answer = stop(&talk, &["repo", "other"], program, false);
    assert_eq!((&answer["ok"]["has_ended"], &answer["ok"]["left"]), (&json!(true), &json!([])), "{answer}");
    assert_eq!(answer["ok"]["ports"], json!([{"port": port, "is_free": true}]));
    assert!(was_asked(talk.base()), "it could end in its own way");
    assert!(running(&talk, &["repo", "other"]).is_empty());
}

#[test]
fn one_that_does_not_want_to_end_is_said_to_be_there_and_ends_with_force() {
    let talk = talk();
    let port = start(&talk, &["serve.py", "port", "stubborn"], true);
    let program = running(&talk, &["repo"])[0].clone();
    let first = stop(&talk, &["repo"], &program, false)["ok"].clone();
    // Where Python only starts another Python, both are there and neither ends.
    let left: Vec<&Value> = first["left"].as_array().unwrap().iter().map(|left| &left["pid"]).collect();
    assert!(first["has_ended"] == false && left.contains(&&program["pid"]), "{first}");
    assert_eq!((&first["ports"][0]["port"], &first["ports"][0]["is_free"]), (&json!(port), &json!(false)));
    assert!(first["ports"][0]["held_by"].as_str().unwrap().to_lowercase().starts_with("python"));
    let second = stop(&talk, &["repo"], &program, true)["ok"].clone();
    assert_eq!((&second["has_ended"], &second["ports"][0]["is_free"]), (&json!(true), &json!(true)), "{second}");
}

/// The helper remembers the number of what it started, and that is a shell.
#[test]
fn a_shell_that_was_started_for_one_command_stands_for_its_program() {
    let talk = talk();
    let folder = talk.base().join("repo");
    let python = if cfg!(windows) { "python" } else { "python3" };
    let (shell, before) = hypergravity_engine::runner::tools::shell();
    // A shell hands over to a single command, but waits for the first of two.
    for more in ["", "; echo over > over.txt"] {
        let _ = fs::remove_file(folder.join("port"));
        let mut command = Command::new(&shell);
        command.args(&before).args(["-c", &format!("{python} serve.py port{more}")]);
        #[cfg(windows)]
        std::os::windows::process::CommandExt::creation_flags(&mut command, 0x0800_0000);
        let mut child = command.current_dir(&folder).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().unwrap();
        let port = || fs::read_to_string(folder.join("port")).ok()?.parse::<u64>().ok();
        assert!(talk.waits(20.0, || port().is_some()));
        let found = running(&talk, &["repo"]);
        assert_eq!((found.len(), &found[0]["pid"], &found[0]["name"], &found[0]["ports"]), (1, &json!(child.id()), &json!("python"), &json!([port()])), "{found:?}");
        assert!(found[0]["command"].as_str().unwrap().ends_with("serve.py port"), "{found:?}");
        let answer = stop(&talk, &["repo"], &found[0], false)["ok"].clone();
        assert_eq!((&answer["has_ended"], &answer["left"]), (&json!(true), &json!([])), "{answer}");
        child.wait().unwrap();
        assert!(running(&talk, &["repo"]).is_empty());
    }
}

#[test]
fn what_else_a_script_has_started_goes_on() {
    let talk = talk();
    let folder = talk.base().join("repo");
    let python = if cfg!(windows) { "python" } else { "python3" };
    let (shell, before) = hypergravity_engine::runner::tools::shell();
    fs::write(folder.join("all.sh"), format!("{python} serve.py other &\n{python} serve.py port\n")).unwrap();
    let mut command = Command::new(shell);
    #[cfg(windows)]
    std::os::windows::process::CommandExt::creation_flags(&mut command, 0x0800_0000);
    let command = command.args(before).arg("all.sh").current_dir(&folder).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    let mut child = command.spawn().unwrap();
    let port = |name: &str| fs::read_to_string(folder.join(name)).ok()?.parse::<u64>().ok();
    assert!(talk.waits(20.0, || port("port").is_some() && port("other").is_some()));
    let found = running(&talk, &["repo"]);
    let with = |name: &str| found.iter().find(|program| program["ports"] == json!([port(name)])).unwrap_or_else(|| panic!("{found:?}"));
    assert_eq!(stop(&talk, &["repo"], with("port"), false)["ok"]["has_ended"], true);
    assert_eq!(column(&running(&talk, &["repo"]), "ports"), [json!([port("other")])]);
    assert_eq!(stop(&talk, &["repo"], with("other"), false)["ok"]["has_ended"], true);
    child.wait().unwrap();
}

/// The console is the one of this test, and whoever runs the test must not notice.
#[cfg(windows)]
#[test]
fn a_program_in_the_console_of_somebody_else_ends_without_a_word() {
    let talk = talk();
    let port = start(&talk, &["dev.py"], false);
    let program = running(&talk, &["repo"])[0].clone();
    let answer = stop(&talk, &["repo"], &program, false)["ok"].clone();
    assert_eq!((&answer["has_ended"], &answer["ports"]), (&json!(true), &json!([{"port": port, "is_free": true}])), "{answer}");
    assert!(!was_asked(talk.base()));
}

#[test]
fn what_an_agent_has_started_is_an_entry_of_its_own() {
    let talk = talk();
    fs::write(talk.base().join("repo/claude"), STARTER).unwrap();
    // This one is gone right away, like a window that was closed.
    let launch = "import subprocess, sys\nsubprocess.Popen([sys.executable, 'claude'], creationflags=0x08000000 if sys.platform == 'win32' else 0)\n";
    fs::write(talk.base().join("repo/launch.py"), launch).unwrap();
    start(&talk, &["launch.py"], true);
    let found = running(&talk, &["repo"]);
    let of = |is_agent: bool| found.iter().find(|program| program["is_agent"] == is_agent).unwrap_or_else(|| panic!("{found:?}"));
    assert_eq!((found.len(), &of(true)["name"], &of(false)["name"]), (2, &json!("claude"), &json!("python")));
    assert_eq!(stop(&talk, &["repo"], of(true), false)["ok"]["has_ended"], true);
    assert!(running(&talk, &["repo"]).is_empty());
}

#[test]
fn an_agent_of_the_helper_is_shown_elsewhere_and_its_server_is_not() {
    let talk = talk();
    fs::write(talk.base().join("repo/claude"), STARTER).unwrap();
    // To the program, whatever started it is the helper, and here that is this test.
    start(&talk, &["claude"], true);
    let found = running(&talk, &["repo"]);
    assert_eq!((found.len(), &found[0]["is_agent"], &found[0]["name"]), (1, &json!(false), &json!("python")), "{found:?}");
    assert_eq!(stop(&talk, &["repo"], &found[0], false)["ok"]["has_ended"], true);
}

#[test]
fn a_question_without_a_program_or_folders() {
    let talk = Talk::new("");
    assert_eq!(talk.ask(json!({"do": "running", "paths": []}))["ok"], json!({"programs": []}));
    assert_eq!(talk.ask(json!({"do": "stop", "paths": [talk.path("repo")]}))["error"], "This question needs a program.");
}
