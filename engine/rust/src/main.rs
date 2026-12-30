//! Answers questions from the Python helper: one line of JSON for each question, and one for its answer.

use hypergravity_engine::checks::copy::remove_leftovers;
use hypergravity_engine::engine::{Core, Engine};
use hypergravity_engine::path;
use std::io::{stdin, stdout, BufRead};
use std::path::PathBuf;
use std::process::exit;

fn main() {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    #[cfg(windows)]
    if hypergravity_engine::process::deck::is_pressing_keys(&arguments) {
        return;
    }
    let store = match arguments.as_slice() {
        [store] if path::is_absolute(store) => PathBuf::from(store),
        _ => {
            eprintln!("usage: hypergravity-engine <folder for its own files>");
            exit(64);
        }
    };
    // The same place for every engine of this person, so that they count each other's checks.
    let core = Core::new(store, Some(path::scratch().join("net.oovra.check-room")), Box::new(stdout()));
    let engine = match core {
        Ok(core) => Engine::new(core),
        Err(error) => {
            eprintln!("{error}");
            exit(1);
        }
    };
    remove_leftovers();
    let mut input = stdin().lock();
    let mut line = Vec::new();
    while input.read_until(b'\n', &mut line).is_ok_and(|count| count > 0) {
        engine.take(&String::from_utf8_lossy(&line));
        line.clear();
    }
    engine.close();
}
