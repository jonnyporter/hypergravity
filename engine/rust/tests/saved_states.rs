//! Saved states: they hold everything but keys, going back loses nothing, and it can be undone. Every text that must not
//! get out has MARKER_ in it.

mod common;

use common::Talk;
use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

struct Folder(Talk);

impl Folder {
    fn new(script: &str) -> Folder {
        let talk = Talk::new("");
        fs::create_dir(talk.base().join("shop")).unwrap();
        let folder = Folder(talk);
        folder.sh("git init -q -b main .; git config user.name Test; git config user.email test@example.invalid");
        if !script.is_empty() {
            folder.sh(script);
        }
        folder
    }

    fn sh(&self, script: &str) -> String {
        self.0.sh_in("shop", script)
    }

    fn file(&self, name: &str) -> PathBuf {
        self.0.base().join("shop").join(name)
    }

    fn write(&self, name: &str, content: &str) {
        let file = self.file(name);
        fs::create_dir_all(file.parent().unwrap()).unwrap();
        fs::write(file, content).unwrap();
    }

    fn read(&self, name: &str) -> String {
        fs::read_to_string(self.file(name)).unwrap_or_else(|error| panic!("{name}: {error}"))
    }

    fn exists(&self, name: &str) -> bool {
        self.file(name).symlink_metadata().is_ok()
    }

    fn question(&self, verb: &str, more: Value) -> Value {
        let mut question = json!({"do": verb, "path": self.0.path("shop")});
        question.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
        question
    }

    fn ask(&self, verb: &str, more: Value) -> Value {
        let answer = self.0.ask(self.question(verb, more));
        assert!(answer["error"].is_null(), "{verb}: {answer}");
        answer["ok"].clone()
    }

    fn refuses(&self, verb: &str, more: Value) -> String {
        let answer = self.0.ask(self.question(verb, more));
        answer["error"].as_str().unwrap_or_else(|| panic!("{verb} should be refused: {answer}")).to_string()
    }

    fn save(&self) -> Value {
        self.ask("save", json!({"label": "Before"}))["id"].clone()
    }

    fn store(&self, name: &str) -> Vec<String> {
        below(&self.0.base().join("store").join(name))
    }

    /// Nothing secret is in the store or in what the hidden marks hold. Commits of the person may have it.
    fn is_clean(&self, without_head: bool) {
        assert_eq!(self.store("Vault"), [""; 0]);
        let store = self.0.base().join("store");
        for name in below(&store) {
            let content = fs::read(store.join(&name)).unwrap_or_default();
            assert!(!content.windows(7).any(|part| part == b"MARKER_"), "a key is in {name}");
        }
        let marks = self.sh("git for-each-ref --format='%(refname)' refs/deckel/checkpoints refs/oovra/cp");
        assert!(marks.contains("refs/deckel/checkpoints/") && marks.contains("refs/oovra/cp/"), "{marks}");
        let found = self.sh(&format!(
            "git rev-list --objects $(git for-each-ref --format='%(objectname)' refs/deckel/checkpoints refs/oovra/cp) {} | cut -d' ' -f1 | git cat-file --batch > ../all
            wc -c < ../all; grep -a -c MARKER_ ../all || true",
            if without_head { "^HEAD" } else { "" }
        ));
        let (size, count) = found.split_once('\n').unwrap();
        assert!(size.trim().parse::<u64>().unwrap() > 100 && count.trim() == "0", "a key is in the repository: {found}");
    }
}

fn below(folder: &Path) -> Vec<String> {
    let mut found = vec![];
    for entry in fs::read_dir(folder).into_iter().flatten().flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        if entry.path().is_dir() {
            found.extend(below(&entry.path()).into_iter().map(|inner| format!("{name}/{inner}")));
        } else {
            found.push(name);
        }
    }
    found.sort();
    found
}

fn names(list: &Value) -> BTreeSet<String> {
    list.as_array().unwrap().iter().map(|item| item.as_str().or(item["path"].as_str()).unwrap().to_string()).collect()
}

fn set<const COUNT: usize>(names: [&str; COUNT]) -> BTreeSet<String> {
    names.map(str::to_string).into()
}

#[test]
fn new_files_with_keys_stay_where_they_are_and_nowhere_else() {
    let folder = Folder::new("print v1 > app.txt; print API_KEY=placeholder > .env.example; commit initial");
    let keys = [
        ".env", ".env.local", "prod.env", "sub/.env.local", ".envrc", "id_ed25519", "certs/server.key", "credentials.json", "secrets.yaml", ".npmrc",
    ];
    keys.iter().for_each(|name| folder.write(name, &format!("TOKEN=MARKER_FIRST {name}\n")));
    folder.write("app.txt", "v2\n");
    folder.write(".env.example", "API_KEY=updated-example\n");
    let saved = folder.ask("save", json!({"label": "First"}));
    assert_eq!(saved["files"], 2);
    folder.is_clean(false);

    keys.iter().for_each(|name| folder.write(name, &format!("TOKEN=MARKER_AFTER {name}\n")));
    folder.write("app.txt", "v3\n");
    folder.write(".env.example", "API_KEY=later-example\n");
    folder.write("drift.txt", "new\n");
    let look = folder.ask("look_back", json!({"state": saved["id"]}));
    assert_eq!(names(&look["changes"]), set(["app.txt", ".env.example", "drift.txt"]));
    let look = folder.ask("look_back", json!({"state": saved["id"], "files": [".env", "prod.env"]}));
    assert_eq!(look["changes"], json!([]));

    let back = folder.ask("go_back", json!({"state": saved["id"]}));
    assert_eq!(names(&back["files"]), set(["app.txt", ".env.example"]));
    assert_eq!(back["moved_aside"], json!(["drift.txt"]));
    assert_eq!(below(Path::new(back["moved_to"].as_str().unwrap())), ["drift.txt"]);
    assert_eq!((folder.read("app.txt").as_str(), folder.read(".env.example").as_str()), ("v2\n", "API_KEY=updated-example\n"));
    keys.iter().for_each(|name| assert_eq!(folder.read(name), format!("TOKEN=MARKER_AFTER {name}\n")));
    folder.is_clean(false);
}

#[test]
fn staged_and_known_files_with_keys_are_in_no_saved_state() {
    let folder = Folder::new("print base > app.txt; print committed-placeholder > id_rsa; commit initial");
    folder.write(".env", "SECRET=MARKER_STAGED\n");
    folder.write("prod.env", "SECRET=MARKER_STAGED_TOO\n");
    folder.sh("git add .env prod.env");
    folder.write("id_rsa", "MARKER_KNOWN\n");
    folder.write("app.txt", "dirty\n");
    let saved = folder.ask("save", json!({"label": "Staged secrets"}));
    assert_eq!(saved["files"], 1);
    folder.is_clean(true);
    let mark = folder.sh("git for-each-ref --format='%(refname)' refs/deckel/checkpoints | head -n 1");
    assert_eq!(folder.sh(&format!("git ls-tree -r --name-only {mark}; git ls-tree -r --name-only {mark}^2:staged")), "app.txt\napp.txt");

    let later = [(".env", "SECRET=MARKER_LATER\n"), ("prod.env", "SECRET=MARKER_LATER_TOO\n"), ("id_rsa", "MARKER_KNOWN_LATER\n")];
    later.iter().for_each(|(name, content)| folder.write(name, content));
    folder.write("app.txt", "later\n");
    let staged = || folder.sh("git ls-files -s .env prod.env id_rsa");
    let before = staged();
    assert_eq!(before.lines().count(), 3);
    folder.ask("go_back", json!({"state": saved["id"]}));
    assert_eq!(folder.read("app.txt"), "dirty\n");
    later.iter().for_each(|(name, content)| assert_eq!(folder.read(name), *content));
    assert_eq!(staged(), before);
    assert_eq!(folder.sh("git show :app.txt"), "base");
    folder.is_clean(true);
}

#[test]
fn ignored_files_with_keys_are_neither_kept_nor_touched() {
    let folder = Folder::new("print -l .env .env.local '*.env' > .gitignore; print v1 > app.txt; commit initial");
    let keys = [".env", ".env.local", "prod.env"];
    keys.iter().for_each(|name| folder.write(name, "SECRET=MARKER_FIRST\n"));
    folder.write("app.txt", "v2\n");
    let saved = folder.ask("save", json!({"label": "With ignored env"}));
    assert_eq!(saved["files"], 1);
    folder.is_clean(false);

    keys.iter().for_each(|name| folder.write(name, &format!("SECRET=MARKER_LATER {name}\n")));
    folder.write("app.txt", "v3\n");
    folder.write("extra.txt", "temp\n");
    let back = folder.ask("go_back", json!({"state": saved["id"]}));
    assert_eq!((&back["files"], &back["moved_aside"]), (&json!(["app.txt"]), &json!(["extra.txt"])));
    assert_eq!(below(Path::new(back["moved_to"].as_str().unwrap())), ["extra.txt"]);
    assert_eq!(folder.read("app.txt"), "v2\n");
    keys.iter().for_each(|name| assert_eq!(folder.read(name), format!("SECRET=MARKER_LATER {name}\n")));
    folder.is_clean(false);
}

#[test]
fn what_was_looked_at_must_still_be_there() {
    let folder = Folder::new("printf initial > a.txt; commit initial");
    let state = folder.save();
    folder.write("a.txt", "first");
    let look = folder.ask("look_back", json!({"state": state}));
    folder.write("a.txt", "other");
    folder.refuses("go_back", json!({"state": state, "tree": look["tree"]}));
    assert_eq!(folder.read("a.txt"), "other");
}

#[test]
fn chosen_ignored_files_come_back_and_undo_takes_them_away_again() {
    let folder = Folder::new("print -l cache/ .env > .gitignore; commit base");
    folder.write("cache/file", "one");
    folder.write(".env", "MARKER_DO_NOT_COPY");
    let saved = folder.ask("save", json!({"ignored": ["cache/file", ".env"]}));
    assert_eq!(saved["ignored"], json!(["cache/file"]));
    folder.write("cache/file", "two");
    let look = folder.ask("look_back", json!({"state": saved["id"]}));
    folder.write("cache/file", "new");
    folder.refuses("go_back", json!({"state": saved["id"], "tree": look["tree"]}));
    assert_eq!(folder.read("cache/file"), "new");
    fs::remove_file(folder.file("cache/file")).unwrap();
    let back = folder.ask("go_back", json!({"state": saved["id"]}));
    assert_eq!(folder.read("cache/file"), "one");
    folder.ask("go_back", json!({"state": back["before"]["id"], "is_undo": true}));
    assert!(!folder.exists("cache/file"));
}

#[test]
fn undo_touches_only_the_files_of_that_step() {
    let folder = Folder::new("print one > a.txt; print one > b.txt; commit initial");
    folder.write("a.txt", "two\n");
    let state = folder.save();
    folder.write("a.txt", "three\n");
    folder.write("b.txt", "three\n");
    folder.write("temp.txt", "draft\n");
    let back = folder.ask("go_back", json!({"state": state}));
    assert_eq!(names(&back["files"]), set(["a.txt", "b.txt"]));
    assert_eq!(back["moved_aside"], json!(["temp.txt"]));
    assert!(!folder.exists("temp.txt"));

    folder.write("keep.txt", "newer edit\n");
    let before = &back["before"]["id"];
    folder.ask("go_back", json!({"state": before, "files": ["a.txt", "b.txt", "temp.txt"], "is_undo": true}));
    let all = || ["a.txt", "b.txt", "temp.txt", "keep.txt"].map(|name| folder.read(name));
    assert_eq!(all(), ["three\n", "three\n", "draft\n", "newer edit\n"]);

    // A name that is in neither is a mistake, except when a step is undone.
    folder.write("a.txt", "four\n");
    folder.refuses("go_back", json!({"state": before, "files": ["a.txt", "vanished.txt"], "is_undo": false}));
    folder.refuses("go_back", json!({"state": before, "files": ["a.txt", "vanished.txt"]}));
    assert_eq!(all(), ["four\n", "three\n", "draft\n", "newer edit\n"]);
    folder.ask("go_back", json!({"state": before, "files": ["a.txt", "vanished.txt"], "is_undo": true}));
    assert_eq!(all(), ["three\n", "three\n", "draft\n", "newer edit\n"]);
}

#[test]
fn asking_for_a_file_with_a_key_does_nothing_to_it() {
    let folder = Folder::new("print v1 > a.txt; print v1 > b.txt; commit initial");
    let state = folder.save();
    folder.write("a.txt", "v2\n");
    folder.write("b.txt", "v2\n");
    folder.write(".env", "KEY=MARKER_ONE\n");
    folder.write("prod.env", "KEY=MARKER_TWO\n");
    let back = folder.ask("go_back", json!({"state": state, "files": ["a.txt", ".env", "prod.env"]}));
    assert_eq!(back["files"], json!(["a.txt"]));
    assert_eq!(["a.txt", "b.txt", ".env", "prod.env"].map(|name| folder.read(name)), ["v1\n", "v2\n", "KEY=MARKER_ONE\n", "KEY=MARKER_TWO\n"]);
    folder.is_clean(false);
}

#[test]
fn the_kept_index_has_the_marks_of_files_and_no_keys() {
    let folder = Folder::new("print base > app.txt; print keep > flagged.txt; commit initial; git update-index --skip-worktree -- flagged.txt");
    folder.write(".env", "SECRET=MARKER_ONE\n");
    folder.write("prod.env", "SECRET=MARKER_TWO\n");
    folder.sh("git add .env prod.env");
    folder.write("app.txt", "dirty\n");
    folder.save();
    let entries = folder.sh(
        "mark=$(git for-each-ref --format='%(refname)' refs/deckel/checkpoints | head -n 1)
        git cat-file blob $mark^2:index > ../kept.index; GIT_INDEX_FILE=\"$TALK/kept.index\" git ls-files -v",
    );
    assert_eq!(entries, "H app.txt\nS flagged.txt");
    folder.is_clean(false);
}

#[test]
fn marks_of_files_with_keys_in_the_index_stay() {
    let folder = Folder::new("print v1 > app.txt; print placeholder > credentials.json; print KEY=placeholder > prod.env; commit initial");
    folder.write(".env", "SECRET=MARKER_TO_ADD\n");
    folder.sh("git add -f -N -- .env");
    folder.write("credentials.json", "{\"key\":\"MARKER_SKIPPED\"}\n");
    folder.sh("git update-index --skip-worktree -- credentials.json");
    folder.write("prod.env", "KEY=MARKER_ASSUMED\n");
    folder.sh("git update-index --assume-unchanged -- prod.env");
    folder.write("app.txt", "v2\n");
    let state = folder.save();
    folder.is_clean(true);

    folder.write("app.txt", "v3\n");
    folder.ask("go_back", json!({"state": state}));
    assert_eq!(
        ["app.txt", ".env", "credentials.json", "prod.env"].map(|name| folder.read(name)),
        ["v2\n", "SECRET=MARKER_TO_ADD\n", "{\"key\":\"MARKER_SKIPPED\"}\n", "KEY=MARKER_ASSUMED\n"]
    );
    let status = folder.sh("git status --porcelain=v2 -uno");
    assert!(status.lines().any(|line| line.starts_with("1 .A ") && line.ends_with(" .env")), "{status}");
    assert_eq!(folder.sh("git diff --cached --name-only"), "");
    let marks = folder.sh("git ls-files -v");
    assert!(marks.contains("S credentials.json") && marks.contains("h prod.env"), "{marks}");
    folder.is_clean(true);
}

#[test]
fn a_file_with_a_key_in_the_way_stays() {
    // A file where the state has a folder.
    let folder = Folder::new("print v1 > app.txt; mkdir .env; print 'folder readme' > .env/README.md; git add -f .env; commit initial");
    let state = folder.save();
    fs::remove_dir_all(folder.file(".env")).unwrap();
    folder.write(".env", "SECRET=MARKER_FILE\n");
    folder.write("app.txt", "v2\n");
    let is_left_alone = |folder: &Folder, state: &Value, name: &str, content: &str| {
        assert_eq!(names(&folder.ask("look_back", json!({"state": state}))["changes"]), set(["app.txt"]));
        let back = folder.ask("go_back", json!({"state": state}));
        assert_eq!((&back["files"], &back["moved_aside"]), (&json!(["app.txt"]), &json!([])));
        assert_eq!((folder.read("app.txt").as_str(), folder.read(name).as_str()), ("v1\n", content));
        assert_eq!(folder.store("Quarantine"), [""; 0]);
        folder.is_clean(false);
    };
    is_left_alone(&folder, &state, ".env", "SECRET=MARKER_FILE\n");

    // A folder with one in it where the state has a file.
    let folder = Folder::new("print v1 > app.txt; print 'plain file' > config; commit initial");
    let state = folder.save();
    fs::remove_file(folder.file("config")).unwrap();
    folder.write("config/.env", "SECRET=MARKER_FOLDER\n");
    folder.write("app.txt", "v2\n");
    is_left_alone(&folder, &state, "config/.env", "SECRET=MARKER_FOLDER\n");
}

const START: &str = "print 'a v1' > a.txt; print 'b v1' > b.txt; mkdir src; print 'code v1' > src/code.swift; commit initial\n";

fn started(more: &str) -> Folder {
    Folder::new(&format!("{START}{more}"))
}

#[test]
fn a_saved_state_changes_nothing_and_can_be_seen_in_the_facts() {
    let folder = started("print staged > staged.txt; git add staged.txt; print dirty > a.txt; print draft > new.txt");
    let look = || (fs::read(folder.file(".git/index")).unwrap(), folder.sh("git rev-parse HEAD"));
    let before = look();
    let saved = folder.ask("save", json!({"label": "Baseline before refactor"}));
    assert!(look() == before);
    assert_eq!((&saved["title"], &saved["kind"], &saved["files"]), (&json!("Baseline before refactor"), &json!("by_hand"), &json!(3)));
    assert_eq!(folder.ask("facts", json!({}))["tree"], saved["tree"]);
}

#[test]
fn staged_work_survives_a_cleaning_of_the_repository() {
    let folder = started("print 'only staged' > a.txt; git add a.txt; print 'later edit' > a.txt");
    let state = folder.save();
    folder.sh("git reset -q --hard; git reflog expire --expire=now --all; git gc -q --prune=now");
    folder.ask("go_back", json!({"state": state}));
    assert_eq!((folder.sh("git show :a.txt").as_str(), folder.read("a.txt").as_str()), ("only staged", "later edit\n"));
}

#[test]
fn looking_adds_nothing_to_the_repository() {
    let folder = started("");
    let state = folder.save();
    let objects = || below(&folder.file(".git/objects"));
    let before = objects();
    for version in 1..=3 {
        folder.write("a.txt", &format!("unsaved {version}\n"));
        folder.write("new.txt", &format!("new {version}\n"));
        assert_eq!(names(&folder.ask("look_back", json!({"state": state}))["changes"]), set(["a.txt", "new.txt"]));
        assert_eq!(folder.ask("parts", json!({"file": "a.txt"}))["files"][0]["parts"].as_array().unwrap().len(), 1);
    }
    assert_eq!(objects(), before);
}

#[test]
fn a_state_of_one_folder_is_refused_in_another() {
    let folder = started("git worktree add -q -b side ../side; print 'side work' > ../side/a.txt");
    let state = folder.save();
    let answer = folder.0.ask(json!({"do": "go_back", "path": folder.0.path("side"), "state": state}));
    assert!(answer["error"].is_string(), "{answer}");
    assert_eq!(fs::read_to_string(folder.0.base().join("side/a.txt")).unwrap(), "side work\n");
}

#[test]
fn a_running_git_command_is_not_disturbed() {
    let folder = started("");
    let state = folder.save();
    folder.write("a.txt", "agent\n");
    folder.write(".git/index.lock", "");
    let words = folder.refuses("go_back", json!({"state": state}));
    assert!(words.contains("index.lock"), "{words}");
    assert!(folder.read("a.txt") == "agent\n" && folder.exists(".git/index.lock"));
}

/// Windows does not replace a file that another program keeps for itself, and Linux nothing in a folder that is read only.
#[test]
fn a_failure_halfway_puts_every_file_back() {
    let folder = started("mkdir locked; print l1 > locked/l.txt; print z1 > z.txt; print keep > zz.txt");
    let state = folder.save();
    folder.sh("print 'a agent' > a.txt; print l2 > locked/l.txt; print z2 > z.txt; rm b.txt; print n > new.txt");
    #[cfg(windows)]
    let held = {
        use std::os::windows::fs::OpenOptionsExt;
        const READING_IS_FINE: u32 = 1;
        fs::OpenOptions::new().read(true).share_mode(READING_IS_FINE).open(folder.file("locked/l.txt")).unwrap()
    };
    #[cfg(unix)]
    folder.sh("chmod 555 locked");
    let look = || (["a.txt", "locked/l.txt", "z.txt", "new.txt", "zz.txt"].map(|name| folder.read(name)), folder.exists("b.txt"), folder.sh("git ls-files -s"));
    let before = look();
    let words = folder.refuses("go_back", json!({"state": state}));
    assert!(words.contains("Your files were put back the way they were."), "{words}");
    assert_eq!(look(), before);
    #[cfg(windows)]
    drop(held);
    #[cfg(unix)]
    folder.sh("chmod 755 locked");
    folder.ask("go_back", json!({"state": state}));
    assert_eq!(["a.txt", "locked/l.txt", "z.txt", "b.txt"].map(|name| folder.read(name)), ["a v1\n", "l1\n", "z1\n", "b v1\n"]);
}

#[test]
fn an_agent_that_goes_on_writing_loses_nothing() {
    let folder = started("for i in $(seq 150); do print $i > f$i.txt; done; commit many");
    let state = folder.save();
    folder.sh("for i in $(seq 150); do print agent $i > f$i.txt; done");
    let file = folder.file("f150.txt");
    let writer = std::thread::spawn(move || {
        let mut last = String::new();
        for round in 0..60 {
            let next = format!("live edit {round}\n");
            if fs::write(&file, &next).is_ok() {
                last = next;
            }
            std::thread::sleep(Duration::from_millis(15));
        }
        last
    });
    let answer = folder.0.ask(folder.question("go_back", json!({"state": state})));
    let last = writer.join().unwrap();
    // The writer ended after the step, so its last version is on the disk, or in the backup when it was written before.
    if folder.read("f150.txt") == "150\n" {
        let before = answer["ok"]["before"]["id"].clone();
        folder.ask("go_back", json!({"state": before}));
    }
    assert_eq!(folder.read("f150.txt"), last, "{answer}");
}

#[test]
fn a_folder_on_its_own_and_a_name_with_a_mistake() {
    let folder = started("mkdir -p src/deep; print d1 > src/deep/d.txt");
    let state = folder.save();
    folder.sh("print agent > src/deep/d.txt; print agent > src/code.swift; print x > src/extra.txt; print agent > a.txt");
    folder.ask("go_back", json!({"state": state, "files": ["./src/"]}));
    assert_eq!(["src/deep/d.txt", "src/code.swift", "a.txt"].map(|name| folder.read(name)), ["d1\n", "code v1\n", "agent\n"]);
    assert!(!folder.exists("src/extra.txt"));
    for wrong in ["src/cod.swift", "", "../outside", "."] {
        folder.refuses("go_back", json!({"state": state, "files": [wrong]}));
    }
    assert_eq!(folder.read("a.txt"), "agent\n");
}

#[test]
fn thousands_of_chosen_files() {
    let folder = started("mkdir many; for i in $(seq 3000); do print $i > many/file-with-a-rather-long-name-$i.txt; done");
    let state = folder.save();
    let names: Vec<String> = (1..=3000).map(|number| format!("many/file-with-a-rather-long-name-{number}.txt")).collect();
    names.iter().for_each(|name| folder.write(name, "x\n"));
    let back = folder.ask("go_back", json!({"state": state, "files": names}));
    assert_eq!(back["files"].as_array().unwrap().len(), 3000);
    assert_eq!(folder.read(&names[2999]), "3000\n");
}

#[test]
fn make_list_look_and_go_back_and_back_again() {
    let talk = Talk::new("print first >> hello.txt");
    let ask = |verb: &str, more: Value| {
        let mut question = json!({"do": verb, "path": talk.path("repo")});
        question.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
        talk.ask(question)
    };
    let state = ask("save", json!({"label": "Before the rewrite"}))["ok"].clone();
    assert_eq!((&state["title"], &state["kind"], &state["files"], &state["branch"]), (&json!("Before the rewrite"), &json!("by_hand"), &json!(1), &json!("main")));
    assert_eq!(ask("facts", json!({}))["ok"]["tree"], state["tree"]);
    talk.sh("print second >> hello.txt; rm numbers.txt; print new > new.txt; commit 'Another one'");
    let look = ask("look_back", json!({"state": state["id"]}))["ok"].clone();
    let changes: Vec<_> = look["changes"].as_array().unwrap().iter().map(|change| (change["path"].as_str().unwrap(), change["kind"].as_str().unwrap())).collect();
    assert_eq!(changes, [("hello.txt", "changed"), ("new.txt", "removed"), ("numbers.txt", "created")]);
    assert_eq!(look["branch_moved"], true);
    let one = ask("go_back", json!({"state": state["id"], "files": ["hello.txt"]}))["ok"].clone();
    assert_eq!((&one["files"], &one["before"]["kind"]), (&json!(["hello.txt"]), &json!("before")));
    assert_eq!(talk.sh("cat hello.txt; ls"), "hello\nfirst\nhello.txt\nnew.txt");
    assert_eq!(ask("go_back", json!({"state": state["id"]}))["ok"]["moved_aside"], json!(["new.txt"]));
    assert_eq!(talk.sh("ls"), "hello.txt\nnumbers.txt");
    ask("go_back", json!({"state": one["before"]["id"]}));
    assert_eq!(talk.sh("cat hello.txt; ls"), "hello\nfirst\nsecond\nhello.txt\nnew.txt");
    let states = ask("saved", json!({}))["ok"]["states"].as_array().unwrap().clone();
    assert!(states.len() == 4 && states.last().unwrap()["id"] == state["id"], "{states:?}");
    assert_eq!(ask("look_back", json!({"state": "nothing"}))["why"], "no_state");
}
