//! What the engine says about folders: their facts, what a command changed, who changes the same lines, and when.

mod common;

use common::Talk;
use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

fn ok(talk: &Talk, question: Value) -> Value {
    let answer = talk.ask(question);
    assert!(answer["error"].is_null(), "{answer}");
    answer["ok"].clone()
}

fn texts(list: &Value, name: &str) -> Vec<String> {
    let text = |item: &Value| (if name.is_empty() { item } else { &item[name] }).as_str().unwrap_or("").to_string();
    list.as_array().unwrap_or_else(|| panic!("not a list: {list}")).iter().map(text).collect()
}

fn seconds() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs_f64()
}

fn pause(milliseconds: u64) {
    std::thread::sleep(Duration::from_millis(milliseconds));
}

#[test]
fn the_facts_of_a_copy_have_the_names_from_the_plan() {
    let talk = Talk::new("copy work; cd ../work; print new > \"a 'file' ü.txt\"; commit 'Add a file'; print more >> hello.txt");
    let objects = talk.sh("git count-objects");
    let facts = ok(&talk, json!({"do": "facts", "path": talk.path("work")}));
    assert_eq!((&facts["is_repo"], &facts["is_own_folder"]), (&json!(true), &json!(true)));
    assert_eq!((&facts["root"], &facts["project"]), (&json!(talk.path("work")), &json!(talk.path("repo"))));
    assert_eq!((&facts["branch"], &facts["target"]), (&json!("work"), &json!("main")));
    let (tip, main) = (talk.sh("git rev-parse work"), talk.sh("git rev-parse main"));
    assert_eq!((&facts["tip"], &facts["target_tip"], &facts["base"]), (&json!(tip), &json!(main), &json!(main)));
    assert_eq!(texts(&facts["files"], "path"), ["a 'file' ü.txt", "hello.txt"]);
    assert_eq!(texts(&facts["files"], "kind"), ["added", "changed"]);
    assert_eq!((&facts["files"][0]["committed"], &facts["files"][1]["committed"]), (&json!(true), &json!(false)));
    for (name, count) in [("added", 2), ("removed", 0), ("open_files", 1), ("commits", 1), ("ahead", 1), ("behind", 0), ("unpushed", 0)] {
        assert_eq!(facts[name], count, "{name}: {facts}");
    }
    assert!(facts["remote"].is_null() && facts["left_out"].is_null() && facts["clash"] == json!([]), "{facts}");
    assert_eq!((&facts["landed"]["state"], &facts["landed"]["lines"]), (&json!("open"), &json!(2)));
    assert_eq!(talk.sh("git count-objects"), objects);
}

#[test]
fn what_a_command_changed_and_not_what_was_changed_before_or_after_it() {
    let talk = Talk::new("mkdir -p a/b; for n in 1 2 3; do print $n > a/b/$n.txt; done; print x > x.txt; commit 'More'; print theirs >> hello.txt; rm a/b/1.txt");
    let path = talk.path("repo");
    let before = ok(&talk, json!({"do": "touched", "path": path}));
    assert_eq!((&before["gone"], &before["files"], &before["committed"]), (&json!(["a/b/1.txt"]), &json!([]), &json!([])));
    pause(20);
    let start = seconds();
    talk.sh("print mine >> x.txt; rm -r a; mkdir new; print new > new/n.txt; touch -t 202001010000 new/n.txt; print 8 >> numbers.txt; git commit -qm 'Eight' numbers.txt");
    let end = seconds();
    pause(20);
    talk.sh("print later > later.txt");
    let answer = ok(&talk, json!({"do": "touched", "path": path, "since": start, "until": end, "from": before["tip"]}));
    assert_eq!(answer["files"], json!(["a/b/1.txt", "a/b/2.txt", "a/b/3.txt", "new/n.txt", "x.txt"]));
    assert_eq!((&answer["gone"], &answer["committed"]), (&json!(["a/b/1.txt", "a/b/2.txt", "a/b/3.txt"]), &json!(["numbers.txt"])));
    assert_eq!((&answer["tip"], &answer["root"]), (&json!(talk.sh("git rev-parse HEAD")), &json!(path)));

    // Commits of others that come in with a merge or a switch are not changes that were made here.
    talk.sh("git add -A; git reset -q --hard; git switch -qc other; print o > o.txt; commit 'Theirs'; git switch -q main; print m > m.txt; commit 'Mine'");
    let tip = talk.sh("git rev-parse HEAD");
    talk.sh("git merge -q --no-edit other");
    assert_eq!(ok(&talk, json!({"do": "touched", "path": path, "since": start, "from": tip}))["committed"], json!([]));
    assert_eq!(ok(&talk, json!({"do": "touched", "path": talk.path("store"), "since": start}))["is_repo"], false);
}

#[test]
fn a_folder_without_git_one_that_is_gone_and_lines_that_nobody_understands() {
    let talk = Talk::new("");
    assert_eq!(ok(&talk, json!({"do": "facts", "path": talk.path("store")}))["is_repo"], false);
    let gone = talk.ask(json!({"do": "facts", "path": talk.path("nowhere")}));
    assert_eq!((&gone["error"], &gone["why"]), (&json!("The folder is not there any more."), &json!("no_folder")));
    let empty = talk.ask(json!({"do": "facts"}));
    assert!(empty["error"] == "This question needs a folder." && empty["why"].is_null(), "{empty}");
    assert!(talk.ask(json!({"do": "dance"}))["error"].as_str().unwrap().contains("dance"));
    let before = talk.said().len();
    talk.write("{\"id\": 900, ");
    talk.write("{\"id\": 901}");
    talk.write("   ");
    assert!(!talk.answer(901)["error"].is_null());
    assert!(talk.waits(5.0, || talk.said().len() == before + 2));
    assert!(talk.said()[before..].iter().all(|line| line["error"].is_string()));
    // Whoever writes with the line ends of Windows is understood as well.
    talk.write(&format!("{}\r", json!({"id": 902, "do": "facts", "path": talk.path("repo")})));
    assert_eq!(talk.answer(902)["ok"]["is_repo"], true);
}

#[test]
fn a_folder_is_the_same_in_every_way_to_write_it() {
    let talk = Talk::new("mkdir Sub; print x > Sub/x.txt; commit 'Sub'");
    let path = talk.path("repo");
    let ways = if cfg!(windows) { vec![path.replace('\\', "/"), path.to_uppercase(), format!("{path}\\"), format!("{path}\\Sub")] } else { vec![format!("{path}/"), format!("{path}/Sub")] };
    for way in ways {
        assert_eq!(ok(&talk, json!({"do": "facts", "path": way}))["root"], path, "{way}");
    }
}

#[test]
fn who_changes_the_same_lines_and_both_sides_of_each_place() {
    let talk = Talk::new(
        "print -l a b c d e f g > letters.txt; commit 'Letters'; copy a; copy b; copy c; copy d
        (cd ../a; sed -i 's/^two$/TWO/' numbers.txt; sed -i 's/^a$/A/' letters.txt; commit 'Two')
        (cd ../b; sed -i 's/^two$/zwei/' numbers.txt; sed -i 's/^g$/G/' letters.txt)
        (cd ../c; sed -i 's/^seven$/SEVEN/' numbers.txt)",
    );
    let paths = ["a", "b", "c", "d", "gone", "store"].map(|name| talk.path(name));
    let clashes = |more: Value| {
        let mut question = json!({"do": "clashes", "paths": paths});
        question.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
        ok(&talk, question)["clashes"].as_array().unwrap().clone()
    };
    let sides = |clash: &Value| BTreeSet::from([clash["a"].as_str().unwrap().to_string(), clash["b"].as_str().unwrap().to_string()]);
    let found = clashes(json!({}));
    assert_eq!(found.len(), 3, "{found:?}");
    for clash in &found {
        let is_lines = sides(clash) == BTreeSet::from([talk.path("a"), talk.path("b")]);
        assert_eq!((&clash["kind"], &clash["files"]), (&json!(if is_lines { "lines" } else { "same_file" }), &json!(["numbers.txt"])));
        assert_eq!(clash["same_files"], if is_lines { json!(["letters.txt"]) } else { json!([]) });
    }
    // Only what is put next to a folder that has changed is tried again.
    let again = clashes(json!({"changed": [talk.path("c")]}));
    assert!(again.len() == 2 && again.iter().all(|clash| sides(clash).contains(&talk.path("c"))), "{again:?}");

    let places = ok(&talk, json!({"do": "clash", "path": talk.path("a"), "other": talk.path("b")}))["places"].clone();
    assert_eq!(places.as_array().unwrap().len(), 1);
    let place = &places[0];
    assert_eq!((&place["path"], &place["base"], &place["first"], &place["second"]), (&json!("numbers.txt"), &json!(["two"]), &json!(["TWO"]), &json!(["zwei"])));
    assert_eq!(ok(&talk, json!({"do": "clash", "path": talk.path("a"), "other": "main"}))["places"], json!([]));
    assert!(talk.ask(json!({"do": "clash", "path": talk.path("a"), "other": "--all"}))["error"].is_string());
}

#[test]
fn every_way_to_get_into_each_others_way() {
    let cases = [
        ("same line", "print mine > a.txt", "print theirs > a.txt", "lines"),
        ("rename against delete", "git mv a.txt moved.txt", "git rm -q a.txt", "lines"),
        ("file against folder", "print f > thing", "mkdir thing; print f > thing/f", "lines"),
        ("rename to two names", "git mv a.txt one.txt", "git mv a.txt two.txt", "lines"),
        ("different files", "print mine > a.txt", "print theirs > b.txt", ""),
        ("same edit on both sides", "print same > a.txt", "print same > a.txt", "same_file"),
        ("both ends of a file", "sed -i 's/^one$/ONE/' numbers.txt", "sed -i 's/^seven$/SEVEN/' numbers.txt", "same_file"),
    ];
    let script: String = (0..cases.len()).map(|number| format!("copy mine{number}; copy side{number}; (cd ../mine{number}; {}); (cd ../side{number}; {})\n", cases[number].1, cases[number].2)).collect();
    let talk = Talk::new(&format!("print 'a v1' > a.txt; print 'b v1' > b.txt; commit 'Two files'\n{script}"));
    let index = || std::fs::read(talk.base().join("repo/.git/worktrees/mine0/index")).unwrap();
    let before = index();
    for (number, (name, _, _, expected)) in cases.iter().enumerate() {
        let paths = [talk.path(&format!("mine{number}")), talk.path(&format!("side{number}"))];
        let clashes = ok(&talk, json!({"do": "clashes", "paths": paths}))["clashes"].clone();
        assert_eq!(texts(&clashes, "kind").join(","), *expected, "{name}: {clashes}");
    }
    assert!(index() == before);
}

#[test]
fn a_submodule_and_a_repository_whose_git_folder_is_elsewhere() {
    let talk = Talk::new(
        "mkdir ../lib; (cd ../lib; git init -q -b main .; print l > lib.txt; git add -A; git commit -q -m l)
        git -c protocol.file.allow=always submodule add -q ../lib vendored/lib; commit 'Sub'; print dirty > vendored/lib/lib.txt
        mkdir ../apart; cd ../apart; git init -q -b main --separate-git-dir ../elsewhere.git .; print a > a.txt",
    );
    let below = if cfg!(windows) { "repo\\vendored\\lib" } else { "repo/vendored/lib" };
    let path = talk.path(below);
    assert_eq!(ok(&talk, json!({"do": "facts", "path": path}))["root"], path);
    let state = ok(&talk, json!({"do": "save", "path": path}))["id"].clone();
    talk.sh("print agent > vendored/lib/lib.txt");
    ok(&talk, json!({"do": "go_back", "path": path, "state": state}));
    assert_eq!(talk.sh("cat vendored/lib/lib.txt"), "dirty");
    let apart = ok(&talk, json!({"do": "facts", "path": talk.path("apart")}));
    assert_eq!((&apart["root"], texts(&apart["files"], "path")), (&json!(talk.path("apart")), vec!["a.txt".to_string()]));
}

#[test]
fn line_ends_of_windows_are_no_change_and_no_clash() {
    // The main folder has files with the ends of Linux, and the copies have those of Windows.
    let talk = Talk::new("git config core.autocrlf true; copy a; copy b; copy c");
    assert_eq!(std::fs::read(talk.base().join("a/hello.txt")).unwrap(), b"hello\r\n");
    talk.sh(
        "(cd ../a; print hello > hello.txt; printf 'one\\r\\nTWO\\r\\nthree\\r\\nfour\\r\\nfive\\r\\nsix\\r\\nseven\\r\\n' > numbers.txt)
        (cd ../b; print hello > hello.txt; print -l one two three four five six SEVEN > numbers.txt)
        (cd ../c; print hello > hello.txt); printf 'hello\\r\\n' > hello.txt",
    );
    let changes = |folder: &str| {
        let facts = ok(&talk, json!({"do": "facts", "path": talk.path(folder)}));
        (texts(&facts["files"], "path").join(","), facts["added"].clone(), facts["removed"].clone(), facts["open_files"].clone())
    };
    for folder in ["a", "b"] {
        assert_eq!(changes(folder), ("numbers.txt".into(), json!(1), json!(1), json!(1)), "{folder}");
    }
    for folder in ["c", "repo"] {
        assert_eq!(changes(folder), (String::new(), json!(0), json!(0), json!(0)), "{folder}");
        assert_eq!(ok(&talk, json!({"do": "parts", "path": talk.path(folder)}))["files"], json!([]), "{folder}");
    }
    let paths = ["a", "b", "c"].map(|name| talk.path(name));
    let clashes = ok(&talk, json!({"do": "clashes", "paths": paths}))["clashes"].clone();
    assert_eq!((texts(&clashes, "kind"), &clashes[0]["files"], &clashes[0]["same_files"]), (vec!["same_file".into()], &json!(["numbers.txt"]), &json!([])));

    // Where Git does not convert, other line ends are a change of every line.
    talk.sh("git config core.autocrlf false; printf 'hello\\r\\n' > hello.txt");
    assert_eq!(changes("repo"), ("hello.txt".into(), json!(1), json!(1), json!(1)));
}

/// The same from Git itself, one question after the other: the tree, the files with their lines, the place where the work
/// starts, the commits, what clashes and what both sides changed.
fn told_by_git(talk: &Talk, folder: &str, from: &str) -> Vec<String> {
    let script = format!(
        r#"index=$(git rev-parse --path-format=absolute --git-path index)
        parents="-p HEAD"; [[ -f $(git rev-parse --git-path MERGE_HEAD) ]] && parents="$parents -p MERGE_HEAD"
        cp "$index" "$TALK/alone"; export GIT_INDEX_FILE=$TALK/alone
        git update-index --no-assume-unchanged keep.txt; git add -A -- . ':!.env'
        tree=$(git write-tree); mine=$(git commit-tree $tree $parents -m Mine); base={from}
        print $tree; print $(git rev-parse $base)
        git diff-tree -r --no-renames --numstat $base $tree | tr '\t' ' ' | sort -k3 | tr '\n' ';'; print
        git rev-list --left-right --count main...HEAD | tr '\t' ' '
        {{ git merge-tree --write-tree --name-only --no-messages main $mine || true; }} | tail -n +2 | tr '\n' ';'; print
        comm -12 <(git diff-tree -r --name-only $base main | sort) <(git diff-tree -r --name-only --no-renames $base $tree | sort) | tr '\n' ';'; print end"#
    );
    talk.sh_in(folder, &script).lines().map(str::to_string).collect()
}

/// The answer to `facts` in the same form.
fn told_by_the_engine(facts: &Value) -> Vec<String> {
    let list = |names: &Value| names.as_array().unwrap().iter().map(|name| format!("{};", name.as_str().unwrap())).collect::<String>();
    let files = facts["files"].as_array().unwrap().iter();
    let files: String = files.map(|file| format!("{} {} {};", file["added"], file["removed"], file["path"].as_str().unwrap())).collect();
    let text = |name: &str| facts[name].as_str().unwrap().to_string();
    vec![text("tree"), text("base"), files, format!("{} {}", facts["behind"], facts["ahead"]), list(&facts["clash"]), list(&facts["same_files"]) + "end"]
}

#[test]
fn the_facts_are_what_git_says_to_one_question_after_the_other() {
    let talk = Talk::new(
        "print -l a b c d e f g > letters.txt; print old > old.txt; print keep > keep.txt; print '*.log' > .gitignore; commit More
        copy first; copy second; (cd ../second; print second > second.txt; commit Second)
        sed -i 's/^two$/zwei/' numbers.txt; sed -i 's/^g$/G/' letters.txt; commit 'Main goes on'; git merge -q --no-ff --no-edit second
        cd ../first; sed -i 's/^two$/TWO/' numbers.txt; commit Two; print more > committed.txt; commit More
        sed -i 's/^a$/A/' letters.txt; print new > new.txt; mkdir deep; print -l 1 2 3 > 'deep/a new one.txt'
        print staged > staged.txt; git add staged.txt; rm old.txt; git rm -q hello.txt
        git update-index --assume-unchanged keep.txt; print edited >> keep.txt; print noise > noise.log; print secret > .env",
    );
    let index = talk.base().join("repo/.git/worktrees/first/index");
    let start = talk.sh("git rev-parse main~2");
    let ask = |path: &str| ok(&talk, json!({"do": "facts", "path": talk.path(path), "target": "main", "from": start}));

    let before = std::fs::read(&index).unwrap();
    let facts = ask("first");
    // Many Gits at once on the same folder, and all of them only read.
    let ids: Vec<i64> = (0..4).map(|_| talk.send(json!({"do": "facts", "path": talk.path("first/deep"), "target": "main", "from": start}))).collect();
    ids.into_iter().for_each(|id| assert_eq!(talk.answer(id)["ok"], facts));
    assert_eq!(std::fs::read(&index).unwrap(), before);
    assert!(!index.with_extension("lock").exists());
    let mut told = told_by_git(&talk, "first", "$(git merge-base HEAD main)");
    // A secret is named, and nobody reads it.
    told[2].insert_str(0, "0 0 .env;");
    assert_eq!(told_by_the_engine(&facts), told);
    assert_eq!((&facts["commits"], &facts["clash"], &facts["same_files"]), (&json!(2), &json!(["numbers.txt"]), &json!(["letters.txt", "numbers.txt"])));
    assert_eq!(texts(&facts["files"], "path").len(), 10, "{facts}");

    // In the middle of a merge the work is what comes on top of the target. With a start it would be more than one piece.
    talk.sh_in("first", "git stash -q -u; ! git merge -q main 2> /dev/null; print undecided > open.txt");
    let facts = ok(&talk, json!({"do": "facts", "path": talk.path("first"), "target": "main"}));
    let mut told = told_by_git(&talk, "first", "main");
    // Git does not count the commit that the merge will be, and it alone knows both sides of the undecided file.
    told[3] = "0 2".into();
    told[4] = "numbers.txt;".into();
    assert_eq!(told_by_the_engine(&facts), told);

    // The page of this work names its commits, before and after everything is decided.
    let piece = || ok(&talk, json!({"do": "piece", "path": talk.path("repo"), "piece": format!("worktree:{}", talk.path("first")), "target": "main"}));
    assert_eq!(texts(&piece()["commits"], "title"), ["More", "Two"]);
    talk.sh_in("first", "git add -A");
    assert_eq!(texts(&piece()["commits"], "title"), ["More", "Two"]);
}

#[test]
fn several_questions_side_by_side_and_one_that_is_taken_back() {
    let talk = Talk::new("for n in 1 2 3 4; do copy w$n; print $n > ../w$n/n.txt; done");
    let ids: Vec<i64> = (1..=4).map(|number| talk.send(json!({"do": "facts", "path": talk.path(&format!("w{number}"))}))).collect();
    let cancelled = talk.send(json!({"do": "facts", "path": talk.path("repo")}));
    talk.send(json!({"id": cancelled, "do": "cancel"}));
    for (index, id) in ids.iter().enumerate() {
        assert_eq!(talk.answer(*id)["ok"]["branch"], format!("w{}", index + 1));
        assert_eq!(talk.said_to(*id).len(), 1);
    }
    assert_eq!(talk.answer(cancelled)["error"], "Stopped.");
    assert_eq!(talk.said_to(cancelled).len(), 1);
}

/// The folders that were told since a line of the talk.
fn news(talk: &Talk, since: usize) -> BTreeSet<String> {
    talk.said()[since..].iter().filter(|line| line["event"] == "changed").filter_map(|line| line["path"].as_str().map(str::to_string)).collect()
}

#[test]
fn says_when_files_or_branches_change_and_only_for_the_folders_it_was_asked_about() {
    let talk = Talk::new("copy work; copy other");
    let (main, work) = (talk.path("repo"), talk.path("work"));
    let both = BTreeSet::from([main.clone(), work.clone()]);
    assert_eq!(ok(&talk, json!({"do": "watch", "paths": [main, work, talk.path("gone")]}))["paths"], json!([main, work]));
    let before = talk.said().len();
    talk.sh("print first > first.txt");
    talk.sh_in("work", "print first > first.txt");
    assert!(talk.waits(20.0, || news(&talk, before) == both), "{:?}", news(&talk, before));
    pause(1500);

    let before = talk.said().len();
    talk.sh_in("other", "print x > x.txt");
    talk.sh_in("work", "print x > x.txt");
    talk.waits(20.0, || !news(&talk, before).is_empty());
    pause(700);
    assert_eq!(news(&talk, before), BTreeSet::from([work]));
    let before = talk.said().len();
    talk.sh("git commit -q --allow-empty -m 'Main moves on'");
    assert!(talk.waits(20.0, || news(&talk, before) == both), "{:?}", news(&talk, before));
    pause(1500);

    // What the engine does itself to answer is no change, and neither is something that Git skips.
    let before = talk.said().len();
    talk.ask(json!({"do": "facts", "path": main}));
    talk.ask(json!({"do": "checks", "path": main}));
    talk.sh("mkdir node_modules; print x > node_modules/x.js; print loose | git hash-object -w --stdin");
    pause(1500);
    assert_eq!(news(&talk, before), BTreeSet::new());
}

#[test]
fn a_change_in_the_last_moment_before_a_new_list_is_told_too() {
    let talk = Talk::new("copy work");
    talk.ask(json!({"do": "watch", "paths": [talk.path("repo")]}));
    pause(300);
    let before = talk.said().len();
    talk.sh("git commit -q --allow-empty -m 'Main moves on'");
    talk.ask(json!({"do": "watch", "paths": [talk.path("repo"), talk.path("work")]}));
    assert!(talk.waits(30.0, || news(&talk, before).contains(&talk.path("repo"))));
    // Nobody is left to tell, and the program still ends well.
    talk.ask(json!({"do": "watch", "paths": []}));
    assert!(talk.close());
}

#[test]
fn a_watched_folder_can_be_moved_and_taken_away() {
    let talk = Talk::new("copy work");
    talk.ask(json!({"do": "watch", "paths": [talk.path("work")]}));
    std::fs::rename(talk.path("work"), talk.path("moved")).expect("nobody holds on to a watched folder");
    std::fs::rename(talk.path("moved"), talk.path("work")).unwrap();
    talk.sh("git worktree remove --force ../work");
    assert!(!talk.base().join("work").exists());
    assert_eq!(ok(&talk, json!({"do": "facts", "path": talk.path("repo")}))["is_repo"], true);
}

#[test]
fn a_repository_with_twenty_thousand_files() {
    let talk = Talk::new("");
    let folder = talk.base().join("repo").join("src");
    for number in 0..200 {
        let folder = folder.join(format!("d{number}"));
        std::fs::create_dir_all(&folder).unwrap();
        (0..100).for_each(|file| std::fs::write(folder.join(format!("f{file}.txt")), format!("file {number}\n")).unwrap());
    }
    talk.sh(
        "commit 'Many files'; copy work; cd ../work; print more >> src/d7/f7.txt; commit 'One'; print loose > loose.txt
        cd ../repo; print main >> src/d9/f9.txt; commit 'Main moves on'",
    );
    let question = json!({"do": "facts", "path": talk.path("work")});
    talk.ask(question.clone());
    let start = std::time::Instant::now();
    let facts = ok(&talk, question);
    println!("MEASURED facts with 20,000 files: {:.2} s", start.elapsed().as_secs_f64());
    assert_eq!((facts["files"].as_array().unwrap().len(), &facts["behind"], &facts["landed"]["state"]), (2, &json!(1), &json!("open")));
}
