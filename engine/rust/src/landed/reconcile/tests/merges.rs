//! Merges that took one side under another name, and imports that came back.

use super::*;

fn auth(name: &str) -> String {
    let text = lines((1..20).map(|n| format!("auth_line_{n} = {n}")));
    if name.is_empty() { text } else { text.replace("auth_line_10 = 10", name) }
}

/// The work moves a file and changes a line. The target moves it once more, and a merge writes something there.
fn conflict(merged: &str) -> Made {
    let past = Past::new()
        .commit("Start", &[], vec![put("src/auth.py", &auth(""))])
        .commit("Work", &["Start"], vec![Change::Gone("src/auth.py"), put("lib/auth.py", &auth("work = 100"))])
        .commit("Theirs", &["Start"], vec![put("src/auth.py", &auth("theirs = 200"))])
        .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
        .commit("Merge work", &["Main", "Work"], vec![Change::Gone("src/auth.py"), put("lib/auth.py", &auth("work = 100"))])
        .commit("Move", &["Merge work"], vec![Change::Moved("lib/auth.py", "x/auth.py")])
        .commit("Merge theirs", &["Move", "Theirs"], vec![put("x/auth.py", merged)]);
    past.made()
}

const BOTH: &str = "Merge {} wrote both versions into one here.";
const NEITHER: &str = "Merge {} resolved a conflict here with text that neither side had.";

#[test]
fn a_merge_that_only_took_the_other_side_dropped_the_line() {
    let lost = vec!["lib/auth.py Text Missing 1 [work = 100] Merge theirs: Merge Merge theirs dropped these lines.".to_string()];
    for (status, reason) in [(LandedStatus::ChangedLater, BOTH), (LandedStatus::Unclear, NEITHER)] {
        for merged in [auth("theirs = 200"), auth("")] {
            let made = conflict(&merged);
            let finding = made.by(made.finding(("Start", "Work"), "lib/auth.py", &["+work = 100"]), status, "Merge theirs", reason);
            let mut facts = made.facts(vec![made.stretch("Start", "Work")], "Merge theirs", vec![finding.clone()]);
            assert_eq!(facts.arrival.changed, if status == LandedStatus::ChangedLater { 1 } else { 0 });
            assert_eq!(made.look(&mut facts), ("lost 1 0 by Merge theirs".into(), lost.clone()));
        }
    }
}

#[test]
fn a_merge_that_wrote_something_of_its_own_did_not_drop_it() {
    let made = conflict(&auth("work_and_theirs = 300"));
    let finding = made.by(made.finding(("Start", "Work"), "lib/auth.py", &["+work = 100"]), LandedStatus::ChangedLater, "Merge theirs", BOTH);
    let mut facts = made.facts(vec![made.stretch("Start", "Work")], "Merge theirs", vec![finding]);
    assert_eq!(made.look(&mut facts).0, "arrived 0 1 by ");
}

#[test]
fn without_another_name_the_first_look_was_right() {
    let made = Past::new()
        .commit("Start", &[], vec![put("auth.py", &auth(""))])
        .commit("Work", &["Start"], vec![put("auth.py", &auth("work = 100"))])
        .commit("Theirs", &["Start"], vec![put("auth.py", &auth("theirs = 200"))])
        .commit("Merge work", &["Theirs", "Work"], vec![put("auth.py", &auth("theirs = 200"))])
        .made();
    let finding = made.by(made.finding(("Start", "Work"), "auth.py", &["+work = 100"]), LandedStatus::Unclear, "Merge work", NEITHER);
    let mut facts = made.facts(vec![made.stretch("Start", "Work")], "Merge work", vec![finding]);
    let reason = "Merge work: Merge Merge work \"Merge work\" resolved a conflict here with text that neither side had.";
    assert_eq!(made.look(&mut facts).1, [format!("auth.py Text Unclear 1 [work = 100] {reason}")]);
}

#[test]
fn a_file_outside_of_the_asked_ones_is_followed_by_its_name() {
    let made = Past::new()
        .commit("Start", &[], vec![put("src/auth.py", &auth(""))])
        .commit("Work", &["Start"], vec![put("src/auth.py", &auth("work = 100"))])
        .commit("Theirs", &["Start"], vec![Change::Gone("src/auth.py"), put("lib/auth.py", &auth("theirs = 200"))])
        .commit("Merge theirs", &["Work", "Theirs"], vec![Change::Gone("src/auth.py"), put("lib/auth.py", &auth("theirs = 200"))])
        .commit("Old", &["Start"], vec![Change::Moved("src/auth.py", "old.py")])
        .commit("Merge old", &["Merge theirs", "Old"], vec![put("lib/auth.py", &auth("their_second = 300"))])
        .made();
    let finding = made.by(made.finding(("Start", "Work"), "src/auth.py", &["+work = 100"]), LandedStatus::Unclear, "Merge old", NEITHER);
    let mut facts = made.facts(vec![made.stretch("Start", "Work")], "Merge old", vec![finding]);
    assert_eq!(made.look_at(&mut facts, Some(&["else.py"])).0, "unclear 0 0 by ");
}

const AGAIN: &str = "Merge {} added these lines again.";

/// The work takes out an import and another line, and a merge has them again because its other side had them.
fn imports(path: &str, merged: &str) -> Made {
    let old = "start\nimport os\nold_words()\nmiddle\nend\n";
    let past = Past::new()
        .commit("Start", &[], vec![put(path, old), put("other.txt", "one\n")])
        .commit("Work", &["Start"], vec![put(path, "start\nmiddle\nend\n")])
        .commit("Theirs", &["Start"], vec![put(path, &old.replace("end", "their_end"))])
        .commit("Main", &["Start"], vec![put("other.txt", "two\n")])
        .commit("Merge work", &["Main", "Work"], vec![put(path, "start\nmiddle\nend\n")])
        .commit("Merge theirs", &["Merge work", "Theirs"], vec![put(path, merged)]);
    past.made()
}

fn look_at_imports(made: &Made, path: &str, missing: &[&str]) -> (String, Vec<String>) {
    let finding = made.by(made.finding(("Start", "Work"), path, missing), LandedStatus::ChangedLater, "Merge theirs", AGAIN);
    made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge theirs", vec![finding]))
}

const RESTORED: &str = "start\nimport os\nold_words()\nmiddle\ntheir_end\n";

#[test]
fn an_import_that_the_other_side_still_had_is_back_by_accident() {
    let made = imports("a.py", RESTORED);
    let reason = "Merge theirs: Merge Merge theirs brought back lines that this change had removed.";
    let told = look_at_imports(&made, "a.py", &["-import os"]);
    assert_eq!(told.1[0], format!("a.py DeletedLines Missing 1 [import os] {reason}"));
    // Only for the import is it certain.
    let told = look_at_imports(&made, "a.py", &["-import os", "-old_words()"]);
    assert_eq!(told.1[0], format!("a.py DeletedLines Missing 1 [import os] {reason}"));
    let told = look_at_imports(&made, "a.py", &["-old_words()"]);
    assert!(told.1[0].starts_with("a.py DeletedLines ChangedLater 1 [old_words()]") || told.1[0].contains("left this change out"), "{told:?}");
}

#[test]
fn an_import_that_the_merge_wrote_itself_is_no_accident() {
    let made = imports("a.py", "start\nmiddle\nimport os\ntheir_end\n");
    let told = look_at_imports(&made, "a.py", &["-import os"]);
    let reason = "Merge theirs: Merge Merge theirs \"Merge theirs\" added these lines again.";
    assert_eq!(told, ("arrived 0 0 by ".into(), vec![format!("a.py DeletedLines ChangedLater 1 [import os] {reason}")]));
}

#[test]
fn an_import_in_a_lock_file_may_still_be_right() {
    let made = imports("yarn.lock", RESTORED);
    let told = look_at_imports(&made, "yarn.lock", &["-import os", "-old_words()"]);
    let reason = "Merge Merge theirs brought back lines that this change had removed. This is a lock file that tools rewrite, so it may still be right.";
    assert_eq!(told, ("unclear 0 0 by ".into(), vec![format!("yarn.lock DeletedLines Unclear 1 [import os] Merge theirs: {reason}")]));
}

#[test]
fn an_import_comes_back_after_a_squash_and_under_another_name() {
    let old = lines(["start", "import os"].into_iter().map(String::from).chain((1..20).map(|n| format!("line_{n}()"))));
    let new = old.replace("import os\n", "");
    let made = Past::new()
        .commit("Start", &[], vec![put("a.py", &old)])
        .commit("Work", &["Start"], vec![put("a.py", &new)])
        .commit("Theirs", &["Start"], vec![put("theirs.txt", "theirs\n")])
        .commit("Squash", &["Start"], vec![Change::Gone("a.py"), put("b.py", &new)])
        .commit("Merge theirs", &["Squash", "Theirs"], vec![put("b.py", &old), put("theirs.txt", "theirs\n")])
        .made();
    let finding = made.by(made.finding(("Start", "Work"), "a.py", &["-import os"]), LandedStatus::ChangedLater, "Merge theirs", AGAIN);
    let mut facts = made.facts(vec![made.held("Start", "Work", "Squash")], "Merge theirs", vec![finding]);
    let lost = "a.py DeletedLines Missing 1 [import os] Merge theirs: Merge Merge theirs brought back lines that this change had removed.";
    assert_eq!(made.look(&mut facts), ("lost 1 0 by Merge theirs".into(), vec![lost.into()]));
}

#[test]
fn a_file_that_only_moved_lost_only_its_name() {
    let old = lines((1..25).map(|n| format!("orig line {n}")));
    let made = Past::new()
        .commit("Start", &[], vec![put("a.py", &old)])
        .commit("Work", &["Start"], vec![put("b.py", &old), put("a.py", "brand new line 1\nbrand new line 2\n")])
        .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
        .commit("Merge ours", &["Main", "Work"], vec![])
        .made();
    let new_name = made.dropped(("Start", "Work"), "b.py", &[], "Merge ours");
    assert_eq!((new_name.kind, new_name.count), (ChangeKind::NewFile, 24));
    let own = made.dropped(("Start", "Work"), "a.py", &[], "Merge ours");
    let file = |added: usize| ChangedFile {
        path: "b.py".into(), old_path: Some("a.py".into()), kind: FileKind::Renamed, added: Some(added), removed: Some(0), is_committed: true,
    };
    let look = |files: Vec<ChangedFile>, findings: Vec<LandedFinding>| {
        let mut facts = made.facts(vec![made.stretch("Start", "Work")], "Merge ours", findings);
        facts.files = files;
        made.look(&mut facts)
    };
    let (state, findings) = look(vec![file(0)], vec![new_name.clone(), own.clone()]);
    assert_eq!(state, "lost 3 0 by Merge ours");
    let reason = "Merge ours: Merge Merge ours \"Merge ours\" brought this work in but left this part out.";
    assert_eq!(findings[0], format!("b.py Rename Missing 0 [] {reason}"));
    // It is named once, and only when nothing else in it was changed.
    let rename = LandedFinding { kind: ChangeKind::Rename, header: "renamed from a.py".into(), lines: vec![], count: 0, ..new_name.clone() };
    assert_eq!(look(vec![file(0)], vec![rename, new_name.clone(), own.clone()]).1.len(), 2);
    assert_eq!(look(vec![file(3)], vec![new_name.clone(), own.clone()]).0, "lost 26 0 by Merge ours");
    let elsewhere = ChangedFile { old_path: Some("main.txt".into()), ..file(0) };
    assert_eq!(look(vec![elsewhere], vec![new_name, own]).0, "lost 26 0 by Merge ours");
}

#[test]
fn what_another_commit_did_is_left_as_it_is() {
    let made = conflict(&auth("theirs = 200"));
    let finding = |commit: &str| made.by(made.finding(("Start", "Work"), "lib/auth.py", &["+work = 100"]), LandedStatus::Unclear, commit, NEITHER);
    assert_eq!(made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge theirs", vec![finding("Move")])).0, "unclear 0 0 by ");
    // The newest work is looked at first, and nothing is in the stretch of the other finding.
    let stretches = vec![made.stretch("Work", "Work"), made.stretch("Start", "Work")];
    assert_eq!(made.look(&mut made.facts(stretches, "Merge theirs", vec![finding("Merge theirs")])).0, "lost 1 0 by Merge theirs");

    let made = imports("a.py", RESTORED);
    let finding = made.by(made.finding(("Start", "Work"), "a.py", &["-import os"]), LandedStatus::ChangedLater, "Theirs", AGAIN);
    let told = made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge theirs", vec![finding])).1;
    assert!(told[0].starts_with("a.py DeletedLines ChangedLater 1 [import os] Theirs: "), "{told:?}");
}

#[test]
fn an_import_that_came_back_in_a_side_branch() {
    let (old, new) = ("start\nimport os\nmiddle\nend\n", "start\nmiddle\nend\n");
    let made = Past::new()
        .commit("Start", &[], vec![put("a.py", old)])
        .commit("Work", &["Start"], vec![put("a.py", new)])
        .commit("Theirs", &["Start"], vec![put("theirs.txt", "theirs\n")])
        .commit("Side", &["Work", "Theirs"], vec![put("a.py", old), put("theirs.txt", "theirs\n")])
        .commit("Next", &["Work"], vec![put("next.txt", "next\n")])
        .commit("Merge side", &["Next", "Side"], vec![put("a.py", old), put("theirs.txt", "theirs\n")])
        .made();
    let finding = made.by(made.finding(("Start", "Work"), "a.py", &["-import os"]), LandedStatus::ChangedLater, "Side", AGAIN);
    let told = made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge side", vec![finding]));
    let lost = "a.py DeletedLines Missing 1 [import os] Side: Merge Side brought back lines that this change had removed.";
    assert_eq!(told, ("lost 1 0 by Side".into(), vec![lost.into()]));
}
