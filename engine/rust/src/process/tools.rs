//! What a program is, by the names of its file and of the script it runs, and which ones are not for anybody to end here.

use std::collections::HashSet;

const DEVELOPER_TOOLS: [&str; 43] = [
    "node", "vite", "next", "bun", "deno", "npm", "pnpm", "yarn", "tsx", "ts-node", "esbuild", "webpack", "turbopack", "parcel", "python", "python3", "uvicorn",
    "gunicorn", "flask", "django", "pytest", "ruby", "rails", "puma", "bundle", "swift", "swift-frontend", "swiftc", "xcodebuild", "sourcekit-lsp", "cargo",
    "rustc", "go", "java", "gradle", "mvn", "php", "elixir", "beam.smp", "claude", "codex", "aider", "cursor",
];

const AGENTS: [&str; 14] =
    ["claude", "codex", "aider", "cursor", "antigravity", "agy", "gemini", "opencode", "kiro-cli", "copilot", "pi", "muse", "fx", "grok"];

/// Programs that run a script. What matters is the script, not the interpreter.
const INTERPRETERS: [&str; 13] = ["node", "bun", "deno", "python", "ruby", "php", "sh", "bash", "zsh", "env", "tsx", "npx", "uv"];

/// Servers that others count on, and what somebody sees and works with.
const PROTECTED: [&str; 26] = [
    "sshd", "postgres", "mysqld", "mongod", "redis-server", "mariadbd", "dockerd", "com.docker.backend", "docker desktop", "tmux", "screen", "code", "cursor",
    "antigravity", "antigravity helper", "alacritty", "wezterm-gui", "ghostty", "warp", "firefox", "chrome", "chromium", "msedge", "brave", "hypergravity", "idea64",
];

#[cfg(windows)]
const PROTECTED_HERE: [&str; 27] = [
    "system", "registry", "smss", "csrss", "wininit", "winlogon", "services", "lsass", "svchost", "explorer", "dwm", "sihost", "taskhostw", "ctfmon", "runtimebroker",
    "searchhost", "startmenuexperiencehost", "shellexperiencehost", "fontdrvhost", "audiodg", "spoolsv", "msmpeng", "conhost", "openconsole", "windowsterminal",
    "devenv", "rider64",
];
#[cfg(unix)]
const PROTECTED_HERE: [&str; 14] = [
    "systemd", "dbus-daemon", "dbus-broker", "xorg", "xwayland", "gnome-shell", "kwin_wayland", "kwin_x11", "plasmashell", "pipewire", "wireplumber",
    "networkmanager", "gnome-terminal-server", "konsole",
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Tool {
    pub label: String,
    pub is_developer_tool: bool,
    pub is_agent: bool,
}

/// The last part of a path, without what Windows adds to the name of a program.
pub fn file_name(path: &str) -> &str {
    let name = path.rsplit(['/', std::path::MAIN_SEPARATOR]).next().unwrap_or(path);
    let start = name.len().saturating_sub(4);
    let has_end = cfg!(windows) && start > 0 && name.is_char_boundary(start) && [".exe", ".cmd", ".bat", ".com"].contains(&&*name[start..].to_lowercase());
    if has_end { &name[..start] } else { name }
}

/// `/usr/bin/python3.12` and `vite.js` become `python` and `vite`.
fn program_name(path: &str) -> String {
    let mut name = file_name(path).to_lowercase();
    for end in [".js", ".mjs", ".cjs", ".ts", ".py", ".rb"] {
        if let Some(rest) = name.strip_suffix(end) {
            name = rest.to_string();
        }
    }
    let is_python = name.strip_prefix("python").is_some_and(|rest| rest.chars().all(|sign| sign.is_numeric() || sign == '.'));
    match name.as_str() {
        "py" | "pyw" | "pythonw" if cfg!(windows) => "python".into(),
        "javaw" if cfg!(windows) => "java".into(),
        _ if is_python => "python".into(),
        _ => name,
    }
}

/// Goes by the names of the program and of the script it runs. Folder names and other arguments do not count, or
/// `tail /tmp/claude/log.txt` would show up as an agent.
pub fn classify(path: &str, arguments: &[String]) -> Tool {
    let mut names = vec![program_name(path)];
    // Claude Code runs from a file named after its version, and next renames itself, so both names count.
    names.extend(arguments.first().map(|first| program_name(first)));

    if names.iter().any(|name| INTERPRETERS.contains(&name.as_str())) {
        let mut rest = arguments.iter().skip(1);
        while let Some(argument) = rest.next() {
            if argument == "-m" {
                if let Some(module) = rest.next() {
                    names.push(program_name(module));
                    break;
                }
            }
            // Code given on the command line is not a script name.
            if ["-c", "-e", "--eval", "-p"].contains(&argument.as_str()) {
                break;
            }
            let name = program_name(argument);
            if argument.starts_with('-') || argument.contains('=') || INTERPRETERS.contains(&name.as_str()) || name == "run" {
                continue;
            }
            names.push(name);
            // node_modules/vite/bin/vite.js, node_modules/next/dist/bin/next, node_modules/@scope/name/cli.js
            let parts: Vec<&str> = argument.split(['/', std::path::MAIN_SEPARATOR]).filter(|part| !part.is_empty()).collect();
            if let Some(modules) = parts.iter().rposition(|part| *part == "node_modules") {
                names.extend(parts[modules + 1..].iter().take(2).map(|part| program_name(part)));
            }
            break;
        }
    }

    let agent = |name: &String| AGENTS.iter().find(|agent| name.strip_prefix(**agent).is_some_and(|rest| rest.is_empty() || rest.starts_with('-')));
    if let Some(agent) = names.iter().find_map(agent) {
        return Tool { label: agent.to_string(), is_developer_tool: true, is_agent: true };
    }
    if names.iter().any(|name| name == "next" || name.starts_with("next-")) {
        return Tool { label: "next".into(), is_developer_tool: true, is_agent: false };
    }
    // The script says more than its interpreter.
    if let Some(known) = names.iter().rev().find(|name| DEVELOPER_TOOLS.contains(&name.as_str())) {
        return Tool { label: known.clone(), is_developer_tool: true, is_agent: false };
    }
    Tool { label: file_name(path).to_string(), is_developer_tool: false, is_agent: false }
}

/// A shell that was started for one command or script, and ends with it. One in which somebody types is not.
pub fn runs_one_command(path: &str, arguments: &[String]) -> bool {
    let options = || arguments.iter().skip(1).map(|argument| argument.to_lowercase());
    match file_name(path).to_lowercase().as_str() {
        "sh" | "bash" | "zsh" | "dash" => {
            let is_command = |option: &String| option.starts_with('-') && !option.starts_with("--") && option.contains('c');
            options().any(|option| is_command(&option) || !option.starts_with('-'))
        }
        "cmd" => options().any(|option| option.starts_with("/c")) && !options().any(|option| option.starts_with("/k")),
        "powershell" | "pwsh" => {
            let is_command = |option: &String| ["-c", "-command", "-f", "-file", "-e", "-ec", "-encodedcommand"].contains(&option.as_str());
            options().any(|option| is_command(&option)) && !options().any(|option| option == "-noexit")
        }
        _ => false,
    }
}

/// Why a process is left alone, whoever asks. Nothing when it can be ended.
pub fn protection(pid: u32, is_own: bool, path: &str, ancestors: &HashSet<u32>) -> Option<String> {
    if pid <= 1 || (cfg!(windows) && pid == 4) {
        return Some("The system itself".into());
    }
    if pid == std::process::id() {
        return Some("Deckel application process".into());
    }
    if ancestors.contains(&pid) {
        return Some("Ancestor process of Deckel".into());
    }
    if !is_own {
        return Some("Owned by another user".into());
    }
    let name = file_name(path);
    if is_installed_app(path) {
        return Some(format!("Installed app ({name}). Quit it from the app itself"));
    }
    let known = name.to_lowercase();
    // A coding agent can have the same name as the app that it belongs to.
    if PROTECTED_HERE.contains(&known.as_str()) || (PROTECTED.contains(&known.as_str()) && !AGENTS.contains(&known.as_str())) {
        return Some(format!("Protected system or infrastructure service ({name})"));
    }
    is_of_system(path).then(|| format!("{} system service", if cfg!(windows) { "Windows" } else { "Linux" }))
}

/// Shells and launchers are in the same folders on Windows, and what somebody started with them is theirs.
#[cfg(windows)]
fn is_of_system(path: &str) -> bool {
    let windows = std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
    let is_tool = ["cmd", "powershell", "py", "pyw", "bash", "wsl", "ssh", "curl", "timeout", "ping"].contains(&&*file_name(path).to_lowercase());
    crate::path::below(&windows, path).is_some() && !is_tool
}

#[cfg(unix)]
fn is_of_system(path: &str) -> bool {
    ["/usr/libexec/", "/usr/sbin/", "/sbin/", "/usr/lib/systemd/", "/lib/systemd/", "/usr/lib/polkit-1/"].iter().any(|start| path.starts_with(start))
}

/// An app with windows of its own. The tools without windows that an installation brings along, such as Node and Python, are
/// in the same folders and stay available.
#[cfg(windows)]
fn is_installed_app(path: &str) -> bool {
    let folder = |name: &str, more: &str| std::env::var(name).ok().filter(|folder| !folder.is_empty()).map(|folder| folder + more);
    let places = [folder("ProgramFiles", ""), folder("ProgramFiles(x86)", ""), folder("ProgramW6432", ""), folder("LOCALAPPDATA", r"\Programs")];
    let is_below = |place: Option<String>| place.and_then(|place| crate::path::below(&place, path));
    // Some apps have a folder for each version of themselves, for example %LOCALAPPDATA%\Discord\app-1.0.9\Discord.exe.
    let has_versions = |name: &str| is_below(folder(name, "")).is_some_and(|inside| inside.split('/').nth(1).is_some_and(|part| part.starts_with("app-")));
    let is_installed = places.into_iter().any(|place| is_below(place).is_some()) || ["LOCALAPPDATA", "APPDATA"].into_iter().any(has_versions);
    is_installed && !classify(path, &[]).is_runtime() && super::has_windows(path)
}

#[cfg(unix)]
fn is_installed_app(path: &str) -> bool {
    ["/opt/", "/usr/share/", "/snap/", "/var/lib/flatpak/", "/app/"].iter().any(|start| path.starts_with(start)) && !path.contains("/bin/")
}

#[cfg(windows)]
impl Tool {
    /// Python and Java also come as a program without a window of text.
    fn is_runtime(&self) -> bool {
        ["python", "java"].contains(&self.label.as_str())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn label(path: &str, arguments: &[&str]) -> (String, bool) {
        let tool = classify(path, &arguments.iter().map(|one| one.to_string()).collect::<Vec<_>>());
        (if tool.is_developer_tool { tool.label } else { format!("({})", tool.label) }, tool.is_agent)
    }

    #[test]
    fn the_script_says_more_than_what_runs_it() {
        for (arguments, expected) in [
            (&["node", "/work/app/node_modules/.bin/vite", "--port", "5173"][..], ("vite", false)),
            (&["node", "/work/app/node_modules/next/dist/bin/next", "dev"], ("next", false)),
            (&["node", "/usr/lib/node_modules/npm/bin/npm-cli.js", "run", "dev"], ("npm", false)),
            (&["node", "/usr/lib/node_modules/@openai/codex/bin/codex.js"], ("codex", true)),
            (&["node", "server.js"], ("node", false)),
            (&["node", "-e", "claude"], ("node", false)),
        ] {
            assert_eq!(label("/usr/bin/node", arguments), (expected.0.to_string(), expected.1), "{arguments:?}");
        }
        assert_eq!(label("/usr/bin/python3.12", &["python3", "-m", "uvicorn", "app:app"]).0, "uvicorn");
        assert_eq!(label("/usr/bin/python3.12", &["python3", "/work/aider"]), ("aider".into(), true));
        assert_eq!(label("/home/me/.local/share/claude/versions/2.1.5", &["claude"]), ("claude".into(), true));
        assert_eq!(label("/work/app/target/debug/server", &["./server"]).0, "(server)");
        assert_eq!(label("/bin/cat", &["cat", "/tmp/claude-notes/raider-invite.txt"]).0, "(cat)");
    }

    #[test]
    fn a_shell_for_one_command_is_not_one_in_which_somebody_types() {
        let is_one = |line: &str| {
            let arguments: Vec<String> = line.split(' ').map(str::to_string).collect();
            runs_one_command(&arguments[0], &arguments)
        };
        for line in ["/bin/bash -c npm", "/bin/bash -lc npm", "/bin/sh run.sh", "cmd /d /s /c vite", "cmd /C vite", "pwsh -NoProfile -Command vite", "powershell -File dev.ps1"] {
            assert!(is_one(line), "{line}");
        }
        for line in ["/bin/bash", "/bin/bash --login -i", "cmd", "cmd /k vars.bat", "pwsh -NoLogo", "powershell -NoExit -Command x", "node -c x"] {
            assert!(!is_one(line), "{line}");
        }
    }

    #[cfg(windows)]
    #[test]
    fn programs_of_windows_have_the_same_names() {
        assert_eq!(label(r"C:\Program Files\nodejs\node.exe", &[r"C:\Program Files\nodejs\node.exe", r"C:\work\app\node_modules\.bin\..\vite\bin\vite.js"]).0, "vite");
        assert_eq!(label(r"C:\Program Files\nodejs\node.exe", &["node", r"C:\Program Files\nodejs\node_modules\npm\bin\npm-cli.js", "run", "dev"]).0, "npm");
        assert_eq!(label(r"C:\Windows\py.exe", &["py", "-3", "manage.py"]).0, "python");
        assert_eq!(label(r"C:\Users\me\.local\bin\claude.exe", &["claude"]), ("claude".into(), true));
        assert_eq!(label(r"C:\work\app\bin\Shop.Web.exe", &["Shop.Web.exe"]).0, "(Shop.Web)");
    }

    #[cfg(windows)]
    #[test]
    fn what_belongs_to_windows_or_is_an_app_is_protected() {
        let is_protected = |path: &str| protection(99_999, true, path, &HashSet::new()).is_some();
        let windows = std::env::var("SystemRoot").unwrap();
        for name in ["explorer.exe", r"System32\svchost.exe", r"System32\notepad.exe"] {
            assert!(is_protected(&format!(r"{windows}\{name}")), "{name}");
        }
        for path in [r"C:\Program Files\nodejs\node.exe", r"C:\Users\me\.local\bin\claude.exe", r"C:\work\app\node_modules\electron\dist\electron.exe"] {
            assert!(!is_protected(path), "{path}");
        }
        for name in ["cmd.exe", r"WindowsPowerShell\v1.0\powershell.exe"] {
            assert!(!is_protected(&format!(r"{windows}\System32\{name}")), "{name}");
        }
        assert!(is_protected(r"D:\tools\postgres.exe"));
        assert!(protection(99_999, false, r"C:\work\app\server.exe", &HashSet::new()).is_some());
        assert!(protection(99_999, true, r"C:\work\app\server.exe", &HashSet::from([99_999])).is_some());
        assert!(super::super::has_windows(&format!(r"{windows}\explorer.exe")) && !super::super::has_windows(&format!(r"{windows}\System32\cmd.exe")));
    }

    #[cfg(unix)]
    #[test]
    fn what_belongs_to_linux_or_is_an_app_is_protected() {
        let is_protected = |path: &str| protection(99_999, true, path, &HashSet::new()).is_some();
        for path in ["/usr/lib/systemd/systemd", "/usr/sbin/cupsd", "/opt/google/chrome/chrome", "/usr/share/code/code", "/usr/bin/gnome-shell"] {
            assert!(is_protected(path), "{path}");
        }
        for path in ["/usr/bin/node", "/bin/sleep", "/opt/node/bin/node", "/home/me/.local/bin/claude", "/work/app/node_modules/electron/dist/electron"] {
            assert!(!is_protected(path), "{path}");
        }
    }
}
