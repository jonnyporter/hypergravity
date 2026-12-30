//! Questions and answers about the work in folders and projects, as the helper writes and reads them.

use super::{Core, Engine};
use crate::path;
use crate::testing::{flush_left, Fixture};
use serde_json::{json, Value};
use std::io::Write;
use std::sync::{Arc, Mutex};

/// The shell knows `commit <title>`, a minute after the last one, and `copy <branch>`, which makes a folder next to the
/// repository.
const WORDS: &str = r#"
TALK=$(dirname "$PWD")
tick() {
  local now=$(( $(cat $TALK/clock 2>/dev/null || print $(( $(date +%s) - 7200 ))) + 60 )); print $now > $TALK/clock
  export GIT_AUTHOR_DATE="@$now +0000" GIT_COMMITTER_DATE="@$now +0000"
}
commit() { tick; git add -A; git commit -q -m "$1"; }
copy() { git worktree add -q -b $1 ../$1 main; }
"#;

#[derive(Clone, Default)]
struct Heard(Arc<Mutex<Vec<u8>>>);

impl Write for Heard {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        self.0.lock().unwrap().write(bytes)
    }

    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

/// A real repository and an engine to ask about it.
struct Talk {
    // Closed before the folder with its database goes.
    engine: Engine,
    heard: Heard,
    fixture: Fixture,
}

impl Talk {
    fn new(script: &str) -> Talk {
        let fixture = Fixture::new("engine", "repo", WORDS);
        let heard = Heard::default();
        let engine = Engine::new(Core::new(fixture.base.path().join("store"), None, Box::new(heard.clone())).unwrap());
        let talk = Talk { engine, heard, fixture };
        let start = "git init -q -b main .; print -l one two three four five six seven > numbers.txt; print hello > hello.txt; commit 'Start'";
        talk.run(&format!("{start}\n{}", flush_left(script)));
        talk
    }

    fn run(&self, script: &str) -> String {
        self.fixture.run("repo", script)
    }

    fn path(&self, folder: &str) -> String {
        self.fixture.path(folder)
    }

    /// Asks one question and waits for its answer.
    fn ask(&self, verb: &str, mut fields: Value) -> Value {
        (fields["id"], fields["do"]) = (json!(1), json!(verb));
        self.heard.0.lock().unwrap().clear();
        self.engine.take(&fields.to_string());
        self.engine.settle();
        serde_json::from_slice(&self.heard.0.lock().unwrap()).unwrap()
    }

    fn ok(&self, verb: &str, fields: Value) -> Value {
        let mut answer = self.ask(verb, fields);
        assert!(answer["error"].is_null(), "{answer}");
        answer["ok"].take()
    }
}

/// One field of every item.
fn all<'a>(list: &'a Value, name: &str) -> Vec<&'a Value> {
    list.as_array().unwrap().iter().map(|item| &item[name]).collect()
}

#[test]
fn the_facts_of_a_copy_with_the_names_from_the_plan() {
    let odd = if cfg!(windows) { "a 'file' ü.txt" } else { "a \"file\" ü.txt" };
    let name = odd.replace('\'', "'\\''");
    let talk = Talk::new(&format!("copy work; cd ../work; print new > '{name}'; commit 'Add a file'; print more >> hello.txt"));
    let objects = talk.run("git count-objects");
    let mut facts = talk.ok("facts", json!({"path": talk.path("work")}));
    let (tip, main) = (talk.run("git rev-parse work"), talk.run("git rev-parse main"));
    assert_eq!(facts["tree"].take().as_str().unwrap().len(), 40);
    assert_eq!(
        facts,
        json!({
            "is_repo": true, "root": path::real(&talk.path("work")), "project": path::real(&talk.path("repo")), "branch": "work", "is_own_folder": true,
            "target": "main", "target_tip": main, "tip": tip, "tree": null, "base": main,
            "files": [
                {"path": odd, "kind": "added", "added": 1, "removed": 0, "committed": true},
                {"path": "hello.txt", "kind": "changed", "added": 1, "removed": 0, "committed": false},
            ],
            "more_files": 0, "added": 2, "removed": 0, "open_files": 1, "commits": 1, "ahead": 1, "behind": 0, "unpushed": 0, "clash": [], "same_files": [],
            "landed": {"state": "open", "lines": 2, "missing": 0, "changed": 0, "tip": tip, "is_complete": true}, "results": [],
        })
    );
    // Nothing was written into the repository.
    assert_eq!(talk.run("git count-objects"), objects);
}

#[test]
fn a_folder_without_git_and_one_that_is_gone() {
    let talk = Talk::new("");
    assert_eq!(talk.ok("facts", json!({"path": talk.path("store")})), json!({"is_repo": false}));
    let gone = talk.ask("facts", json!({"path": talk.path("nowhere")}));
    assert!(gone["error"] == "The folder is not there any more." && gone["why"] == "no_folder");
    let empty = talk.ask("facts", json!({}));
    assert!(empty["error"] == "This question needs a folder." && empty["why"].is_null());
    let unknown = talk.ask("facts", json!({"path": talk.path("repo"), "tip": "0123456789012345678901234567890123456789"}));
    assert!(unknown["error"] == "Git does not have this commit any more." && unknown["why"] == "no_commit", "{unknown}");
    assert_eq!(talk.ok("facts", json!({"path": talk.path("repo")}))["is_repo"], true);
}

#[test]
fn a_repository_with_many_files_is_read_in_a_moment() {
    let talk = Talk::new(
        r#"
        for d in {1..100}; do mkdir -p src/d$d; for f in {1..50}; do print "file $d $f" > src/d$d/f$f.txt; done; done; commit 'Many files'
        copy work; cd ../work; print more >> src/d7/f7.txt; commit 'One'; print loose > loose.txt
        cd ../repo; print main >> src/d9/f9.txt; commit 'Main moves on'
        "#,
    );
    talk.ok("facts", json!({"path": talk.path("work")}));
    let started = std::time::Instant::now();
    let facts = talk.ok("facts", json!({"path": talk.path("work")}));
    println!("MEASURED facts with 5,000 files: {:.2} s", started.elapsed().as_secs_f64());
    assert!(facts["files"].as_array().unwrap().len() == 2 && facts["behind"] == 1 && facts["landed"]["state"] == "open");
}

#[test]
fn every_piece_on_its_way_to_main_the_lost_ones_first() {
    let talk = Talk::new(
        r#"
        copy codex/limits; copy hyg/0cac89; copy done; copy gone; copy other
        (cd ../codex/limits; sed -i 's/^two$/TWO/' numbers.txt; commit 'feat: rate limits'; print more >> hello.txt)
        (cd ../hyg/0cac89; sed -i 's/^two$/zwei/' numbers.txt; print n > new.txt)
        (cd ../done; print d > done.txt; commit 'Done'; tick; git -C ../repo merge -q --no-ff --no-edit done)
        (cd ../gone; print -l keep this line please > gone.txt; commit 'Gone')
        print direct > direct.txt; commit 'fix: straight to main'
        git merge -q --no-ff --no-commit gone; print -l keep line please > gone.txt; commit "Merge branch 'gone'"
        print later >> hello.txt; git stash -q
        "#,
    );
    let state = "git count-objects; git for-each-ref; git status --porcelain";
    let objects = talk.run(state);
    let picture = talk.ok("project", json!({"path": talk.path("codex/limits")}));
    let pieces = &picture["pieces"];
    assert!(picture["root"] == path::real(&talk.path("codex/limits")) && picture["target"] == "main");
    assert_eq!(all(pieces, "stage"), ["lost", "committed", "working", "working", "landed", "landed", "landed"]);
    let titles = [json!("Gone"), json!("Rate limits"), json!(null), json!(null), json!("Straight to main"), json!("Done"), json!("Start")];
    assert_eq!(all(pieces, "title"), titles.iter().collect::<Vec<_>>());
    assert_eq!(all(pieces, "kind"), ["folder", "folder", "folder", "stash", "direct", "folder", "direct"]);
    let (gone, limits, open, stash) = (&pieces[0], &pieces[1], &pieces[2], &pieces[3]);
    assert!(gone["lost_lines"] == 1 && gone["lost_files"] == 1 && gone["folder"] == path::real(&talk.path("gone")));
    assert!(limits["commits"] == 1 && limits["open_files"] == 1 && limits["agent"] == "codex" && limits["branch"] == "codex/limits");
    assert!(limits["clash"]["piece"] == open["id"] && open["clash"] == json!({"piece": limits["id"], "files": ["numbers.txt"]}));
    assert!(open["open_files"] == 2 && open["branch"] == "hyg/0cac89" && open["commits"] == 0);
    assert!(stash["branch"] == "main" && stash["folder"].is_null());
    assert!(picture["last_merge"]["title"] == "Merge branch 'gone'" && picture["is_complete"] == true && picture["more_landed"] == 0);
    assert_eq!(picture["landed_this_week"], 3);
    // It only reads.
    assert_eq!(talk.run(state), objects);

    // Each of them in full.
    let full = |piece: &Value| talk.ok("piece", json!({"path": talk.path("repo"), "piece": piece["id"]}));
    let lost = full(gone);
    assert!(lost["state"] == "lost" && lost["lost"].as_array().unwrap().len() == 1 && lost["landed_by"]["title"] == "Merge branch 'gone'");
    let place = &lost["lost"][0];
    assert!(place["path"] == "gone.txt" && place["lines"] == json!(["this"]) && place["line"] == 2 && place["is_back"] == false);
    assert_eq!(place["lost_in"]["title"], "Merge branch 'gone'");
    let work = full(limits);
    assert!(all(&work["commits"], "title") == ["feat: rate limits"] && work["commits"][0]["added"] == 1 && work["open_files"] == 1);
    assert!(work["clash"] == json!([]) && work["files"] == 2 && work["added"] == 2 && work["removed"] == 1 && work["behind"] == 5);
    for piece in pieces.as_array().unwrap() {
        assert_eq!(full(piece)["id"], piece["id"]);
    }
}

#[test]
fn a_deleted_line_that_is_back_and_what_is_not_there() {
    let talk = Talk::new(
        r#"
        copy a; (cd ../a; sed -i '/^four$/d' numbers.txt; commit 'Without four')
        git merge -q --no-ff --no-commit a; print -l one two three four five six seven > numbers.txt; print x > x.txt; commit "Merge branch 'a'"
        "#,
    );
    let path = talk.path("repo");
    let piece = talk.ok("project", json!({"path": path}))["pieces"][0].take();
    let place = talk.ok("piece", json!({"path": path, "piece": piece["id"]}))["lost"][0].take();
    assert!(piece["stage"] == "lost" && place["is_back"] == true && place["lines"] == json!(["four"]) && place["line"] == 4, "{place}");
    assert!(!talk.ask("piece", json!({"path": path, "piece": "branch:nowhere"}))["error"].is_null());
    assert_eq!(talk.ask("piece", json!({"path": path}))["error"], "This question needs a piece of work.");
    assert!(!talk.ask("project", json!({"path": talk.path("store")}))["error"].is_null());
}

#[test]
fn a_copy_still_names_the_lines_lost_after_a_fast_forward_without_a_start() {
    let talk = Talk::new(
        r#"
        copy piece
        (cd ../piece; print important > new.txt; commit Work)
        git merge -q --ff-only piece
        git revert --no-edit HEAD
        "#,
    );
    let detail = talk.ok("piece", json!({"path": talk.path("repo"), "piece": format!("worktree:{}", talk.path("piece")), "target": "main"}));
    assert_eq!(detail["state"], "lost");
    assert_eq!(all(&detail["lost"], "lines"), [&json!(["important"])]);
}
