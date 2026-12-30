//! The parts of a change and taking one of them back, asked for as the helper does it.

mod common;

use common::Talk;
use hypergravity_engine::git::diff::sha256;
use serde_json::{json, Value};
use std::fs;

const CHANGED: &str = "This section changed on disk. Reload changes before discarding it.";

struct Folder(Talk);

impl Folder {
    fn new(script: &str) -> Folder {
        // The scripts are those of the Mac, and seq does what {1..25} does there.
        Folder(Talk::new(&format!("lines() {{ seq -f \"$1 %.0f\" 1 $2; }}\nedit() {{ awk \"$2 {{print}}\" \"$1\" > tmp && mv tmp \"$1\"; }}\n{script}")))
    }

    fn sh(&self, script: &str) -> String {
        self.0.sh(&format!("lines() {{ seq -f \"$1 %.0f\" 1 $2; }}\nedit() {{ awk \"$2 {{print}}\" \"$1\" > tmp && mv tmp \"$1\"; }}\n{script}"))
    }

    fn ask(&self, verb: &str, more: Value) -> Value {
        let mut question = json!({"do": verb, "path": self.0.path("repo")});
        question.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
        self.0.ask(question)
    }

    fn files(&self) -> Vec<Value> {
        self.ask("parts", json!({}))["ok"]["files"].as_array().expect("files").clone()
    }

    fn file(&self, name: &str) -> Value {
        self.ask("parts", json!({"file": name}))["ok"]["files"][0].clone()
    }

    fn undo(&self, file: &str, part: &Value, hash: &Value) -> Value {
        self.ask("undo_part", json!({"file": file, "part_id": part["id"], "expected_hash": hash}))
    }

    fn bytes(&self, name: &str) -> Vec<u8> {
        fs::read(self.0.base().join("repo").join(name)).unwrap()
    }

    fn line(&self, name: &str, number: usize) -> String {
        String::from_utf8(self.bytes(name)).unwrap().lines().nth(number - 1).unwrap().to_string()
    }
}

fn count(value: &Value) -> usize {
    value.as_array().expect("a list").len()
}

fn ids(parts: &Value) -> Vec<&str> {
    parts.as_array().expect("parts").iter().map(|part| part["id"].as_str().unwrap()).collect()
}

fn paths(files: &[Value]) -> Vec<&str> {
    files.iter().map(|file| file["path"].as_str().unwrap()).collect()
}

#[test]
fn taking_one_part_back_leaves_the_others() {
    let folder = Folder::new(
        r#"lines line 25 > notes.txt; echo 'alpha  beta' > space.txt; commit 'Add notes and space'
        edit notes.txt 'NR==2{$0="line 2 edited"} NR==20{$0="line 20 edited"}'; echo 'alpha beta' > space.txt"#,
    );
    let files = folder.files();
    assert_eq!(paths(&files), ["notes.txt", "space.txt"]);
    let (notes, space) = (&files[0], &files[1]);
    assert_eq!((notes["status"].as_str(), count(&notes["parts"]), count(&space["parts"])), (Some("M"), 2, 1));
    let (first, second) = (&notes["parts"][0], &notes["parts"][1]);
    assert_eq!(first["id"].as_str().unwrap().len(), 64);
    assert_eq!([&first["old_start"], &first["new_start"], &second["old_start"], &second["new_start"]], [1, 1, 17, 17]);
    // Whether spaces count changes only what is shown.
    assert_eq!(folder.ask("parts", json!({"ignore_space": true}))["ok"]["files"], json!(files));

    let undone = folder.undo("notes.txt", first, &notes["content_hash"]);
    assert_eq!((&undone["ok"]["path"], &undone["ok"]["part_id"]), (&json!("notes.txt"), &first["id"]), "{undone}");
    assert_eq!(undone["ok"]["content_hash"], sha256(&folder.bytes("notes.txt")));
    assert_eq!(ids(&undone["ok"]["parts"]), [second["id"].as_str().unwrap()]);
    assert_eq!((folder.line("notes.txt", 2), folder.line("notes.txt", 20)), ("line 2".into(), "line 20 edited".into()));
}

#[test]
fn lines_above_a_part_do_not_give_it_another_name() {
    let folder = Folder::new(r#"lines line 25 > notes.txt; commit 'Add notes'; edit notes.txt 'NR==20{$0="line 20 edited"}'"#);
    let first = folder.file("notes.txt")["parts"][0].clone();
    assert_eq!((&first["old_start"], &first["new_start"]), (&json!(17), &json!(17)));
    folder.sh("{ lines top 4; cat notes.txt; } > tmp && mv tmp notes.txt");
    let open = folder.file("notes.txt")["parts"].clone();
    assert_eq!((count(&open), &open[1]["old_start"], &open[1]["new_start"], &open[1]["id"]), (2, &json!(17), &json!(21), &first["id"]));
    folder.sh(r#"{ lines top 4; lines line 25; } > notes.txt; commit 'Insert header lines'; edit notes.txt 'NR==24{$0="line 20 edited"}'"#);
    let committed = folder.file("notes.txt")["parts"].clone();
    assert_eq!((count(&committed), &committed[0]["old_start"], &committed[0]["id"]), (1, &json!(21), &first["id"]));
}

#[test]
fn nothing_is_taken_back_from_a_file_that_is_not_what_somebody_saw() {
    let folder = Folder::new(
        r#"lines line 10 > notes.txt; mkdir -p sub; echo 'sub line' > sub/item.txt; echo .env > .gitignore; commit 'Add notes and gitignore'
        edit notes.txt 'NR==5{$0="line 5 edited"}'; echo 'sub edited' > sub/item.txt; echo SECRET=value > .env"#,
    );
    let file = folder.file("notes.txt");
    let (part, stale) = (&file["parts"][0], &file["content_hash"]);
    folder.sh("echo 'extra line' >> notes.txt");
    let after = folder.bytes("notes.txt");
    // The new line is so near that both are one part now, with another name.
    let gone = "This part is not in the file any more.";
    assert_eq!(folder.undo("notes.txt", part, stale)["error"], gone);
    assert_eq!(folder.undo("sub/item.txt", &folder.file("sub/item.txt")["parts"][0], stale)["error"], CHANGED);
    let without = folder.ask("undo_part", json!({"file": "notes.txt", "part_id": part["id"]}));
    assert_eq!(without["error"], "This question needs an expected hash.");
    assert_eq!(folder.bytes("notes.txt"), after);

    let hash = &folder.file("notes.txt")["content_hash"];
    assert_eq!(folder.undo("notes.txt", &json!({"id": "0".repeat(64)}), hash)["error"], gone);
    assert_eq!(folder.undo("../outside.txt", part, hash)["why"], "outside");
    // A private file never tells whether a guess about it was right.
    assert_eq!(folder.undo(".env", part, &json!("wrong"))["error"], gone);
    assert_eq!(folder.undo(".env", part, &json!(sha256(&folder.bytes(".env"))))["error"], gone);
    for name in [".git/config", ".GIT/config", "sub/.git/config"] {
        assert_eq!(folder.undo(name, part, &json!("wrong"))["why"], "outside", "{name}");
    }
    if cfg!(windows) {
        for name in ["git~1/config", ".git /config", "..\\outside.txt", "C:/outside.txt", "sub\\item.txt"] {
            assert_eq!(folder.ask("parts", json!({"file": name}))["why"], "outside", "{name}");
        }
    }
    let empty = folder.ask("parts", json!({"file": ""}));
    assert!(empty["error"].is_string() && empty["why"].is_null());
    for name in ["sub/./item.txt", "sub//item.txt", "sub/item.txt/"] {
        assert_eq!(folder.file(name)["path"], "sub/item.txt");
    }
}

#[test]
fn of_two_at_the_same_time_only_one_wins() {
    let folder = Folder::new(
        r#"lines line 25 > notes.txt; commit 'Add notes'; edit notes.txt 'NR==2{$0="line 2 edited"} NR==20{$0="line 20 edited"}'"#,
    );
    let notes = folder.file("notes.txt");
    let send = |part: &Value| {
        let question = json!({"do": "undo_part", "path": folder.0.path("repo"), "file": "notes.txt", "part_id": part["id"], "expected_hash": notes["content_hash"]});
        folder.0.send(question)
    };
    let numbers = [send(&notes["parts"][0]), send(&notes["parts"][1])];
    let (winners, losers): (Vec<Value>, Vec<Value>) = numbers.into_iter().map(|id| folder.0.answer(id)).partition(|answer| answer["error"].is_null());
    assert_eq!((winners.len(), losers.len()), (1, 1));
    assert_eq!(losers[0]["error"], CHANGED);
    assert_eq!(winners[0]["ok"]["content_hash"], sha256(&folder.bytes("notes.txt")));
    assert_eq!(count(&winners[0]["ok"]["parts"]), 1);
    let lines = (folder.line("notes.txt", 2), folder.line("notes.txt", 20));
    assert!(lines == ("line 2".into(), "line 20 edited".into()) || lines == ("line 2 edited".into(), "line 20".into()), "{lines:?}");
}

#[test]
fn five_lines_between_two_edits_do_not_split_them() {
    let folder =
        Folder::new(r#"lines line 15 > code.txt; commit 'Add code'; edit code.txt 'NR==2{$0="line 2 edited"} NR==8{$0="line 8 edited"}'"#);
    let file = folder.file("code.txt");
    assert_eq!((count(&file["parts"]), &file["parts"][0]["old_start"], &file["parts"][0]["old_count"]), (1, &json!(1), &json!(11)));
    assert_eq!(folder.undo("code.txt", &file["parts"][0], &file["content_hash"])["ok"]["parts"], json!([]));
    assert_eq!((folder.line("code.txt", 2), folder.line("code.txt", 8)), ("line 2".into(), "line 8".into()));
}

const TWICE: &str = r#"{ echo dup; lines pad 14; echo dup; echo end; } > dup.txt; commit 'Add dup'; edit dup.txt 'NR==1{$0="DUP"} NR==16{$0="DUP"}'"#;

#[test]
fn parts_that_say_the_same_new_files_and_deleted_ones() {
    let folder = Folder::new(&format!("{TWICE}\nprintf 'first line\\nsecond line' > fresh.txt; rm hello.txt; mkdir -p ../plain"));
    let twice = folder.file("dup.txt");
    let (first, second) = (&twice["parts"][0], &twice["parts"][1]);
    assert_ne!(first["id"], second["id"]);
    assert_eq!(ids(&folder.undo("dup.txt", second, &twice["content_hash"])["ok"]["parts"]), [first["id"].as_str().unwrap()]);
    assert_eq!((folder.line("dup.txt", 1), folder.line("dup.txt", 16)), ("DUP".into(), "dup".into()));

    let fresh = folder.file("fresh.txt");
    assert_eq!((&fresh["status"], count(&fresh["parts"])), (&json!("?"), 1));
    let undone = folder.undo("fresh.txt", &fresh["parts"][0], &fresh["content_hash"]);
    assert!(undone["error"].is_null() && undone["ok"]["content_hash"].is_null() && undone["ok"]["parts"] == json!([]), "{undone}");
    assert!(!folder.0.base().join("repo/fresh.txt").exists());

    let deleted = folder.file("hello.txt");
    assert_eq!((&deleted["status"], &deleted["content_hash"], count(&deleted["parts"])), (&json!("D"), &Value::Null, 1));
    assert_eq!(folder.undo("hello.txt", &deleted["parts"][0], &json!("abc"))["error"], CHANGED);
    let without = folder.ask("undo_part", json!({"file": "hello.txt", "part_id": deleted["parts"][0]["id"]}));
    assert_eq!(without["error"], "This question needs an expected hash.");
    assert_eq!(folder.undo("hello.txt", &deleted["parts"][0], &Value::Null)["ok"]["parts"], json!([]));
    assert_eq!(folder.bytes("hello.txt"), b"hello\n");

    let plain = folder.0.ask(json!({"do": "parts", "path": folder.0.path("plain")}));
    assert_eq!(plain["ok"], json!({"is_repo": false, "files": []}));
}

#[test]
fn the_second_of_two_equal_parts_becomes_the_first() {
    let folder = Folder::new(TWICE);
    let twice = folder.file("dup.txt");
    let undone = folder.undo("dup.txt", &twice["parts"][0], &twice["content_hash"]);
    assert_eq!(ids(&undone["ok"]["parts"]), [twice["parts"][0]["id"].as_str().unwrap()]);
    assert_eq!((folder.line("dup.txt", 1), folder.line("dup.txt", 16)), ("dup".into(), "DUP".into()));
}

#[test]
fn files_taken_out_of_the_index_and_files_staged_as_deleted() {
    let folder = Folder::new(
        "lines item 5 > orig.txt; commit 'Add orig'; git rm --cached -q hello.txt; git mv orig.txt moved.txt; echo 'new orig content' > orig.txt",
    );
    let listed = folder.files();
    assert!(!paths(&listed).contains(&"hello.txt"));
    assert!(listed.iter().any(|file| file["path"] == "orig.txt" && file["status"] == "?"), "{listed:?}");
    assert!(folder.undo("hello.txt", &json!({"id": "0".repeat(64)}), &json!(sha256(b"hello\n")))["error"].is_string());
    assert_eq!(folder.bytes("hello.txt"), b"hello\n");

    folder.sh("git add hello.txt && git rm -q hello.txt");
    let deleted = folder.file("hello.txt");
    assert_eq!((&deleted["status"], &deleted["content_hash"], count(&deleted["parts"])), (&json!("D"), &Value::Null, 1));
    assert_eq!(folder.undo("hello.txt", &deleted["parts"][0], &Value::Null)["ok"]["parts"], json!([]));
    assert_eq!((folder.sh("cat hello.txt"), folder.sh("git show :hello.txt")), ("hello".into(), "hello".into()));
    assert!(!paths(&folder.files()).contains(&"hello.txt"));
}

#[test]
fn staged_and_renamed_files_stay_the_same_on_disk_and_in_the_index() {
    let folder = Folder::new(
        r#"lines item 20 > orig.txt; lines line 25 > multi.txt; commit 'Add orig and multi'
        edit numbers.txt 'NR==2{$0="TWO"}'; git add numbers.txt
        edit multi.txt 'NR==2{$0="line 2 staged"} NR==20{$0="line 20 staged"}'; git add multi.txt
        echo 'brand new' > added.txt; git add added.txt
        git mv orig.txt moved.txt; edit moved.txt 'NR==18{$0="item 18 edited"}'"#,
    );
    let undo_first = |name: &str| {
        let file = folder.file(name);
        let answer = folder.undo(name, &file["parts"][0], &file["content_hash"]);
        assert!(answer["error"].is_null(), "{name}: {answer}");
        (file, answer["ok"].clone())
    };
    let both = |name: &str, line: usize| (folder.sh(&format!("sed -n {line}p {name}")), folder.sh(&format!("git show :{name} | sed -n {line}p")));
    let same = |text: &str| (text.to_string(), text.to_string());

    let (file, undone) = undo_first("numbers.txt");
    assert_eq!((&file["status"], count(&file["parts"]), count(&undone["parts"])), (&json!("M"), 1, 0));
    assert_eq!(both("numbers.txt", 2), same("two"));
    let (file, undone) = undo_first("multi.txt");
    assert_eq!((count(&file["parts"]), count(&undone["parts"])), (2, 1));
    assert_eq!((both("multi.txt", 2), both("multi.txt", 20)), (same("line 2"), same("line 20 staged")));
    let (file, undone) = undo_first("added.txt");
    assert_eq!((&file["status"], &undone["content_hash"], count(&undone["parts"])), (&json!("A"), &Value::Null, 0));
    assert_eq!(folder.sh("test ! -e added.txt && git ls-files added.txt"), "");
    let (file, undone) = undo_first("moved.txt");
    assert_eq!((&file["status"], &file["old_path"], count(&file["parts"]), count(&undone["parts"])), (&json!("R"), &json!("orig.txt"), 1, 0));
    assert_eq!(folder.sh("test ! -e orig.txt && sed -n 18p moved.txt"), "item 18");
    assert_eq!(folder.sh("git diff --cached --name-status | grep moved.txt | cut -f1"), "R100");

    folder.sh(r#"edit numbers.txt 'NR==2{$0="TWO"}'; git add numbers.txt; edit numbers.txt 'NR==2{$0="TWO_FINAL"}'"#);
    let file = folder.file("numbers.txt");
    let refused = folder.undo("numbers.txt", &file["parts"][0], &file["content_hash"]);
    assert_eq!(refused["error"], "This part has different staged and unstaged changes. Unstage the file before taking it back.");
    assert_eq!(both("numbers.txt", 2), ("TWO_FINAL".into(), "TWO".into()));
    assert_eq!(folder.sh("ls -A .git | grep -c deckel-index || true"), "0");
}

#[test]
fn something_else_in_the_place_of_a_file_is_not_taken_apart() {
    let folder = Folder::new("rm hello.txt");
    let deleted = folder.file("hello.txt");
    assert!(deleted["content_hash"].is_null());
    folder.sh("mkdir hello.txt");
    assert_eq!(folder.file("hello.txt")["content_hash"], "dir");
    assert_eq!(folder.undo("hello.txt", &deleted["parts"][0], &Value::Null)["error"], CHANGED);
    if cfg!(unix) {
        folder.sh("rmdir hello.txt && mkfifo hello.txt");
        assert!(folder.file("hello.txt")["content_hash"].as_str().unwrap().starts_with("special:"));
        assert_eq!(folder.undo("hello.txt", &deleted["parts"][0], &Value::Null)["error"], CHANGED);
    }
}

#[cfg(unix)]
#[test]
fn a_file_that_became_a_link_is_one_entry() {
    let folder = Folder::new("echo hello > foo; echo before > same.txt; commit 'Add foo and same'; rm foo; ln -s target foo");
    let files = folder.files();
    assert_eq!(paths(&files), ["foo"]);
    let hash = format!("symlink:{}", sha256(b"target"));
    assert_eq!((&files[0]["status"], count(&files[0]["parts"]), &files[0]["content_hash"]), (&json!("T"), 2, &json!(hash)));
    for part in files[0]["parts"].as_array().unwrap() {
        let answer = folder.undo("foo", part, &json!(hash));
        assert_eq!(answer["error"], "This file changed type. Restore the file as a whole instead of taking back one part.");
    }
    assert_eq!(folder.undo("foo", &files[0]["parts"][0], &json!(sha256(b"target")))["error"], CHANGED);
    assert_eq!(folder.sh("readlink foo"), "target");
    folder.sh("printf target > same.txt");
    assert_eq!(folder.file("same.txt")["content_hash"], sha256(b"target"));
}

#[test]
fn line_ends_of_windows_stay_as_they_are() {
    // As Git for Windows is set up: LF in the repository, and CRLF or LF on the disk.
    let folder = Folder::new("git config core.autocrlf true; lines line 25 > notes.txt; lines line 25 > plain.txt; commit 'Add notes'; git add --renormalize .");
    let write = |name: &str, end: &str| {
        let text: String = (1..=25).map(|n| if n == 2 || n == 20 { format!("line {n} edited{end}") } else { format!("line {n}{end}") }).collect();
        fs::write(folder.0.base().join("repo").join(name), text).unwrap();
    };
    for (name, end) in [("notes.txt", "\r\n"), ("plain.txt", "\n"), ("fresh.txt", "\r\n")] {
        write(name, end);
    }
    for (name, end) in [("notes.txt", "\r\n"), ("plain.txt", "\n")] {
        let file = folder.file(name);
        assert_eq!(count(&file["parts"]), 2, "{name}");
        let undone = folder.undo(name, &file["parts"][0], &file["content_hash"]);
        assert_eq!(count(&undone["ok"]["parts"]), 1, "{undone}");
        let expected: String = (1..=25).map(|n| if n == 20 { format!("line {n} edited{end}") } else { format!("line {n}{end}") }).collect();
        assert_eq!(folder.bytes(name), expected.as_bytes(), "{name}");
    }
    let fresh = folder.file("fresh.txt");
    assert!(folder.undo("fresh.txt", &fresh["parts"][0], &fresh["content_hash"])["error"].is_null());
    assert!(!folder.0.base().join("repo/fresh.txt").exists());
}

#[cfg(windows)]
#[test]
fn a_file_that_another_program_has_open_is_not_said_to_be_gone() {
    use std::os::windows::fs::OpenOptionsExt;
    let folder = Folder::new("printf 'first\\nsecond' > fresh.txt");
    let fresh = folder.file("fresh.txt");
    // Others may read it, but not remove it.
    let open = fs::OpenOptions::new().read(true).share_mode(1).open(folder.0.base().join("repo/fresh.txt")).unwrap();
    let refused = folder.undo("fresh.txt", &fresh["parts"][0], &fresh["content_hash"]);
    assert!(refused["error"].as_str().unwrap().starts_with("This part could not be taken back cleanly"), "{refused}");
    drop(open);
    assert_eq!(folder.bytes("fresh.txt"), b"first\nsecond");
}
