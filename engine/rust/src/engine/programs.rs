//! What runs in the folders, and ending it.

use super::question::Question;
use super::{answer, Answer, Core};
use crate::date::Date;
use crate::error::{Error, Result, Why};
use crate::path;
use crate::process::deck::Program;
use crate::process::tools::file_name;
use crate::process::Key;
use serde::Serialize;
use serde_json::json;

#[derive(Serialize)]
struct ProgramAnswer {
    pid: u32,
    /// Together with `pid` the name of exactly this program, since numbers are given again.
    started_at: String,
    seconds: u64,
    name: String,
    command: String,
    /// The one of the folders asked about that it belongs to.
    folder: String,
    ports: Vec<u16>,
    /// In percent of one core, and in bytes. Both with everything that it started.
    cpu: f64,
    memory: u64,
    is_agent: bool,
    /// Whatever started it is gone.
    is_left_over: bool,
    runs_away: bool,
}

impl From<&Program> for ProgramAnswer {
    fn from(program: &Program) -> ProgramAnswer {
        ProgramAnswer {
            pid: program.first.key.pid,
            started_at: started_at(program.first.key),
            seconds: program.top.seconds,
            name: program.title().to_string(),
            command: short(&program.top.arguments, &program.folder),
            folder: program.folder.clone(),
            ports: program.ports(),
            cpu: (program.cpu() * 10.0).round() / 10.0,
            memory: program.memory(),
            is_agent: program.top.is_agent,
            is_left_over: program.top.is_left_behind,
            runs_away: program.is_heavy(),
        }
    }
}

fn started_at(key: Key) -> String {
    Date::iso_exact(key.started as i64)
}

/// `/usr/bin/node /work/shop/server.js` in the folder /work/shop is `node server.js`.
fn short(arguments: &[String], folder: &str) -> String {
    let mut words = arguments.to_vec();
    let Some(program) = words.first_mut() else { return String::new() };
    if path::is_absolute(program) {
        *program = file_name(program).to_string();
    }
    // The same folder can have two names, for example /tmp and /private/tmp.
    let folders = [folder.to_string(), path::real(folder)];
    for word in words.iter_mut().skip(1) {
        let start = folders.iter().find(|folder| path::below(folder, word).is_some_and(|rest| !rest.is_empty()));
        if let Some(start) = start {
            *word = word[start.trim_end_matches(['/', path::SEPARATOR]).len() + 1..].to_string();
        }
    }
    // On a Mac these programs give themselves the name that somebody typed.
    let script = words.get(1).filter(|_| words[0] == "node").and_then(|script| match file_name(script) {
        "npm-cli.js" => Some("npm"),
        "npx-cli.js" => Some("npx"),
        "pnpm.cjs" | "pnpm.mjs" => Some("pnpm"),
        "yarn.js" => Some("yarn"),
        _ => None,
    });
    if let Some(script) = script {
        words.splice(..2, [script.to_string()]);
    }
    words.join(" ")
}

pub fn running(core: &Core, question: &Question) -> Result<Answer> {
    let programs = core.deck.programs(question.paths.as_deref().unwrap_or_default())?;
    answer(&json!({"programs": programs.iter().map(ProgramAnswer::from).collect::<Vec<_>>()}))
}

pub fn stop(core: &Core, question: &Question) -> Result<Answer> {
    let (Some(pid), Some(started)) = (question.pid, &question.started_at) else { return Err(Error::trouble("This question needs a program.")) };
    let programs = core.deck.programs(question.paths.as_deref().unwrap_or_default())?;
    let found = programs.iter().find(|program| i64::from(program.first.key.pid) == i64::from(pid) && started_at(program.first.key) == *started);
    let Some(found) = found else { return Err(Error::because("It is not running any more.", Why::NotRunning)) };
    let outcome = core.deck.stop(found, question.force == Some(true))?;
    let ports = outcome.ports.iter().map(|(port, holder)| match holder {
        Some(holder) => json!({"port": port, "is_free": false, "held_by": holder}),
        None => json!({"port": port, "is_free": true}),
    });
    answer(&json!({
        "name": found.title(),
        "has_ended": outcome.left.is_empty(),
        "left": outcome.left.iter().map(|member| json!({"pid": member.key.pid, "name": member.name})).collect::<Vec<_>>(),
        "ports": ports.collect::<Vec<_>>(),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn shown(command: &str, folder: &str) -> String {
        short(&command.split(' ').map(str::to_string).collect::<Vec<_>>(), folder)
    }

    #[cfg(unix)]
    #[test]
    fn a_command_reads_the_way_somebody_would_type_it() {
        assert_eq!(shown("/usr/bin/node /work/shop/node_modules/.bin/vite --port 5173", "/work/shop"), "node node_modules/.bin/vite --port 5173");
        assert_eq!(shown("npm run dev", "/work/shop"), "npm run dev");
        assert_eq!(shown("/bin/x /work/shopping/a", "/work/shop"), "x /work/shopping/a");
    }

    #[cfg(windows)]
    #[test]
    fn a_command_reads_the_way_somebody_would_type_it() {
        assert_eq!(shown(r"C:\nodejs\node.exe C:\work\shop\node_modules\.bin\vite --port 5173", r"C:\work\shop"), r"node node_modules\.bin\vite --port 5173");
        assert_eq!(shown(r"node c:/Work/shop/server.js", r"C:\work\shop"), "node server.js");
        assert_eq!(shown("npm run dev", r"C:\work\shop"), "npm run dev");
        assert_eq!(shown(r"C:\nodejs\node.exe C:\nodejs\node_modules\npm\bin\npm-cli.js run dev", r"C:\work\shop"), "npm run dev");
        assert_eq!(shown(r"C:\bin\x.exe C:\work\shopping\a", r"C:\work\shop"), r"x C:\work\shopping\a");
    }

    #[test]
    fn the_moment_of_the_start_is_exact() {
        assert_eq!(started_at(Key { pid: 1, started: 1_700_000_000_000_042 }), "2023-11-14T22:13:20.000042Z");
    }
}
