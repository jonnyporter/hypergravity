//! Permissions and changes that a merge left out.

use super::*;

fn left_out(kind: &str, count: usize, lines: &str, merge: &str) -> String {
    format!("a.py {kind} Missing {count} [{lines}] {merge}: Merge {merge} left this change out.")
}

/// The work changes a file, and the merge has the old one.
fn dropped(path: &str, before: &str, after: &str) -> Past {
    Past::new()
        .commit("Start", &[], vec![put(path, before)])
        .commit("Work", &["Start"], vec![put(path, after)])
        .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
        .commit("Merge", &["Main", "Work"], vec![])
}

fn look(past: Past, target: &str) -> (String, Vec<String>) {
    let made = past.made();
    made.look(&mut made.facts(vec![made.stretch("Start", "Work")], target, vec![]))
}

fn arrived() -> (String, Vec<String>) {
    ("arrived 0 0 by ".into(), vec![])
}

#[test]
fn changes_that_are_too_small_to_be_missed() {
    for (before, after, kind, count, words) in [
        ("start\nimport os\nend\n", "start\nend\n", "DeletedLines", 1, "import os"),
        // The blank line that moved is told once, at its new place.
        ("start\n\nonly_line()\nend\n", "start\nonly_line()\n\nend\n", "Text", 1, ""),
        ("start\n\nend\n", "start\n\n\nend\n", "Text", 1, ""),
        ("top\nx = 1\nbottom\n", "top\nx = 2\nbottom\n", "Text", 1, "x = 2"),
    ] {
        let (state, findings) = look(dropped("a.py", before, after), "Merge");
        assert_eq!(state, "lost 1 0 by Merge", "{after}");
        assert_eq!(findings, [left_out(kind, count, words, "Merge")]);
    }
}

#[test]
fn each_place_in_a_file_is_told() {
    let line = |n: usize| format!("line_{n}()");
    let before = lines((1..36).map(line).chain(["".into()]).chain((37..50).map(line)));
    let after = before.replace("line_4()", "added_top_line()\n\nline_4()").replace("\n\nline_37()", "\n\n\nline_37()");
    let made = dropped("a.py", &before, &after).made();
    let mut facts = made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![]);
    let (state, findings) = made.look(&mut facts);
    assert_eq!(state, "lost 3 0 by Merge");
    assert_eq!(findings, [left_out("Text", 2, "added_top_line()|", "Merge"), left_out("Text", 1, "", "Merge")]);
    let told: Vec<_> = facts.arrival.findings.iter().map(|finding| (finding.id.as_str(), finding.header.as_str(), finding.omitted_lines)).collect();
    assert_eq!(told, [("leftout:0:a.py", "@@ -3,0 +4,2 @@ line_3()", 0), ("leftout:1:a.py", "@@ -36,0 +39 @@ line_35()", 0)]);
}

#[test]
fn a_very_long_change_is_shown_in_part() {
    let before = "start\nend\n";
    let after = lines(["start".to_string()].into_iter().chain((0..250).map(|n| format!("new_{n}()"))).chain(["end".into()]));
    let made = dropped("a.py", before, &after).made();
    let mut facts = made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![]);
    assert_eq!(made.look(&mut facts).0, "lost 250 0 by Merge");
    let finding = &facts.arrival.findings[0];
    assert_eq!((finding.lines.len(), finding.omitted_lines, finding.count), (200, 50, 250));
}

#[test]
fn new_files_deleted_files_and_files_without_text_are_left_to_the_first_look() {
    let past = Past::new()
        .commit("Start", &[], vec![put("gone.py", "gone\n"), bytes("picture", b"\0one"), put("text", "text\n")])
        .commit("Work", &["Start"], vec![Change::Gone("gone.py"), bytes("picture", b"\0two"), put("new.py", "new\n"), bytes("text", b"\0text")])
        .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
        .commit("Merge", &["Main", "Work"], vec![]);
    assert_eq!(look(past, "Merge"), arrived());
}

#[test]
fn a_repaired_merge_and_an_edit_after_it_are_no_loss() {
    let past = Past::new()
        .commit("Start", &[], vec![put("a.py", "top\nx = 1\nbottom\n"), put("run.sh", "echo hi\n")])
        .commit("Work", &["Start"], vec![put("a.py", "top\nx = 2\nbottom\n"), runnable("run.sh", "echo hi\n")])
        .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
        .commit("Merge", &["Main", "Work"], vec![])
        .commit("Repair", &["Merge"], vec![put("a.py", "top\nx = 2\nbottom\n"), runnable("run.sh", "echo hi\n")]);
    let made = past.commit("Change", &["Repair"], vec![put("a.py", "top\nx = 1\nbottom\n"), put("run.sh", "echo hi\n")]).made();
    let look = |target: &str| made.look(&mut made.facts(vec![made.stretch("Start", "Work")], target, vec![]));
    assert_eq!(look("Repair"), arrived());
    assert_eq!(look("Change"), arrived());
    let mode = "run.sh Mode Missing 0 [] Merge: Merge Merge put the old permissions back.".to_string();
    assert_eq!(look("Merge"), ("lost 2 0 by Merge".into(), vec![mode, left_out("Text", 1, "x = 2", "Merge")]));
}

#[test]
fn a_file_that_was_deleted_or_rewritten_later_says_nothing() {
    let past = || dropped("a.py", "top\nx = 1\nbottom\n", "top\nx = 2\nbottom\n");
    assert_eq!(look(past().commit("Delete", &["Merge"], vec![Change::Gone("a.py")]), "Delete"), arrived());
    assert_eq!(look(past().commit("Binary", &["Merge"], vec![bytes("a.py", b"\0")]), "Binary"), arrived());
    assert_eq!(look(past().commit("Edit", &["Merge"], vec![put("a.py", "top\nx = 3\nbottom\n")]), "Edit"), arrived());
    let binary = past().commit("Binary", &["Merge"], vec![bytes("a.py", b"\0")]).commit("Text", &["Binary"], vec![put("a.py", "top\nx = 1\nbottom\n")]);
    assert_eq!(look(binary, "Text"), arrived());
}

/// The work goes on after its first part was left out.
fn second_stretch(start: Vec<Change>, first: Vec<Change>, second: Vec<Change>, merged: Vec<Change>) -> (String, Vec<String>) {
    let made = Past::new()
        .commit("Start", &[], start)
        .commit("First", &["Start"], first)
        .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
        .commit("Merge first", &["Main", "First"], vec![])
        .commit("Second", &["First"], second)
        .commit("Merge second", &["Merge first", "Second"], merged)
        .made();
    made.look(&mut made.facts(vec![made.stretch("First", "Second"), made.stretch("Start", "First")], "Merge second", vec![]))
}

#[test]
fn work_that_takes_itself_back_lost_nothing() {
    let (old, new) = ("top\nx = 1\nmid\nbottom\n", "top\nx = 2\nmid\nbottom\n");
    let later = "top\nx = 1\nmid\ny = 3\nbottom\n";
    let told = second_stretch(vec![put("a.py", old)], vec![put("a.py", new)], vec![put("a.py", later)], vec![put("a.py", later)]);
    assert_eq!(told, arrived());
    let told = second_stretch(vec![put("run.sh", "a\n")], vec![runnable("run.sh", "a\n")], vec![put("run.sh", "a\n"), put("b", "b\n")], vec![put("b", "b\n")]);
    assert_eq!(told, arrived());
    // Going on with something else does not make up for it.
    let told = second_stretch(vec![put("a.py", old)], vec![put("a.py", new)], vec![put("b", "b\n")], vec![put("b", "b\n")]);
    assert_eq!(told, ("lost 1 0 by Merge first".into(), vec![left_out("Text", 1, "x = 2", "Merge first")]));
    let told = second_stretch(vec![put("run.sh", "a\n")], vec![runnable("run.sh", "a\n")], vec![put("b", "b\n")], vec![put("b", "b\n")]);
    assert_eq!(told.0, "lost 1 0 by Merge first");
}

/// The work takes the target in after a merge that left something out, and goes on.
fn taken_in(start: Vec<Change>, first: Vec<Change>, main: Vec<Change>, merged: Vec<Change>, taken: Vec<Change>) -> (String, Vec<String>) {
    let made = Past::new()
        .commit("Start", &[], start)
        .commit("First", &["Start"], first)
        .commit("Main", &["Start"], main)
        .commit("Merge first", &["Main", "First"], merged)
        .commit("Take in", &["First", "Merge first"], taken)
        .commit("Extra", &["Take in"], vec![put("extra", "more\n")])
        .commit("Merge extra", &["Merge first", "Extra"], vec![put("extra", "more\n")])
        .made();
    made.look(&mut made.facts(vec![made.stretch("Merge first", "Extra"), made.stretch("Start", "First")], "Merge extra", vec![]))
}

#[test]
fn taking_in_the_target_does_not_hide_a_loss() {
    let old = "start\nimport os\nend\n";
    let main = || vec![put("main.txt", "main\n")];
    let told = taken_in(vec![put("a.py", old)], vec![put("a.py", "start\nend\n")], main(), vec![], vec![put("a.py", old), put("main.txt", "main\n")]);
    assert_eq!(told, ("lost 1 0 by Merge first".into(), vec![left_out("DeletedLines", 1, "import os", "Merge first")]));

    // The permissions of a file that the target had moved meanwhile.
    let (old, new) = (lines((1..15).map(|n| format!("auth line {n}"))), lines((1..16).map(|n| format!("auth line {n}"))));
    let moved = |text: &str| vec![Change::Gone("auth.py"), put("lib/moved.py", text)];
    let told = taken_in(vec![put("auth.py", &old)], vec![runnable("auth.py", &new)], moved(&old), vec![put("lib/moved.py", &new)], moved(&new));
    assert_eq!(told, ("lost 1 0 by Merge first".into(), vec!["auth.py Mode Missing 0 [] Merge first: Merge Merge first put the old permissions back.".into()]));
}

#[test]
fn a_later_stretch_can_take_it_back_in_a_merge_of_its_own() {
    let (old, new) = ("top\nx = 1\nbottom\n", "top\nx = 2\nbottom\n");
    let look = |side_parent: &str| {
        let made = Past::new()
            .commit("Start", &[], vec![put("a.py", old), put("run.sh", "a\n")])
            .commit("First", &["Start"], vec![put("a.py", new), runnable("run.sh", "a\n")])
            .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
            .commit("Merge first", &["Main", "First"], vec![])
            .commit("Undo", &[side_parent], vec![put("a.py", old), put("run.sh", "a\n"), put("undo", "undo\n")])
            .commit("More", &["First"], vec![put("more", "more\n")])
            .commit("Second", &["More", "Undo"], vec![put("a.py", old), put("run.sh", "a\n"), put("undo", "undo\n")])
            .commit("Merge second", &["Merge first", "Second"], vec![put("undo", "undo\n"), put("more", "more\n")])
            .made();
        made.look(&mut made.facts(vec![made.stretch("First", "Second"), made.stretch("Start", "First")], "Merge second", vec![]))
    };
    // A branch of the work undid it, or one that never knew it.
    assert_eq!(look("First"), arrived());
    assert_eq!(look("Start").0, "lost 2 0 by Merge first");
}

#[test]
fn lines_in_another_order_are_there() {
    let before = "def f():\n    a = 1\n    b = 2\n    return a + b\n";
    let past = |merged: &str| {
        Past::new()
            .commit("Start", &[], vec![put("a.py", before)])
            .commit("Work", &["Start"], vec![put("a.py", "def f():\n    a = 1\n    c = 3\n    e = 5\n    b = 2\n    return a + b\n")])
            .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
            .commit("Merge", &["Main", "Work"], vec![put("a.py", merged)])
    };
    assert_eq!(look(past("def f():\n    a = 1\n    b = 2\n    c = 3\n    e = 5\n    return a + b\n"), "Merge"), arrived());
    let one = look(past("def f():\n    a = 1\n    b = 2\n    c = 3\n    return a + b\n"), "Merge");
    assert_eq!(one.1, [left_out("Text", 2, "c = 3|e = 5", "Merge")]);
    // The same line in another place, where the target wrote it.
    let main = "def f():\n    a = 1\n    b = 2\n    return a + b\nc = 3\n";
    let theirs = Past::new()
        .commit("Start", &[], vec![put("a.py", before)])
        .commit("Work", &["Start"], vec![put("a.py", "def f():\n    a = 1\n    c = 3\n    b = 2\n    return a + b\n")])
        .commit("Main", &["Start"], vec![put("a.py", main)])
        .commit("Merge", &["Main", "Work"], vec![put("a.py", main)]);
    assert_eq!(look(theirs, "Merge").1, [left_out("Text", 1, "c = 3", "Merge")]);
}

#[test]
fn a_lock_file_only_leaves_a_doubt() {
    let past = || dropped("package-lock.json", "{\n  \"name\": \"app\"\n}\n", "{\n  \"name\": \"app\",\n  \"version\": 1\n}\n");
    let reason = "Merge Merge left this change out. This is a lock file that tools rewrite, so it may still be right.";
    let told = vec![format!("package-lock.json Text Unclear 2 [\"name\": \"app\",|\"version\": 1] Merge: {reason}")];
    assert_eq!(look(past(), "Merge"), ("unclear 0 0 by ".into(), told));
    let made = past().made();
    let known = made.by(made.finding(("Start", "Work"), "package-lock.json", &[]), LandedStatus::Unclear, "Merge", "Merge {} may have done it.");
    let told = made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![known]));
    assert_eq!((told.0.as_str(), told.1.len()), ("unclear 0 0 by ", 1));
}

#[test]
fn a_loss_takes_the_place_of_a_doubt_about_the_same_lines() {
    let made = dropped("a.py", "top\nx = 1\nbottom\n", "top\nx = 2\nbottom\n").made();
    let look = |status: LandedStatus, missing: &[&str]| {
        let known = made.by(made.finding(("Start", "Work"), "a.py", missing), status, "Merge", "Merge {} may have done it.");
        made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![known]))
    };
    let lost = ("lost 1 0 by Merge".to_string(), vec![left_out("Text", 1, "x = 2", "Merge")]);
    assert_eq!(look(LandedStatus::ChangedLater, &["+x = 2"]), lost);
    assert_eq!(look(LandedStatus::Unclear, &["+x = 2"]), lost);
    // It says something about another line as well, so it stays.
    assert_eq!(look(LandedStatus::Unclear, &["+x = 2", "-x = 1"]).1.len(), 2);
}

/// After a squash that the work took in, a merge with an old branch puts everything back.
fn overrun(squashed: Vec<Change>, merged: Vec<Change>) -> (String, Vec<String>) {
    let made = Past::new()
        .commit("Start", &[], vec![put("a.py", "start\nimport os\nend\n"), put("run.sh", "echo hi\n"), put("blank", "one\ntwo\n")])
        .commit("Work", &["Start"], vec![put("a.py", "start\nend\n"), runnable("run.sh", "echo hi\n"), put("blank", "one\n\ntwo\n")])
        .commit("Side", &["Start"], vec![put("side", "side\n")])
        .commit("Squash", &["Start"], squashed)
        .commit("Merge side", &["Squash", "Side"], merged)
        .made();
    made.look(&mut made.facts(vec![made.held("Start", "Work", "Squash")], "Merge side", vec![]))
}

#[test]
fn what_a_squash_brought_is_followed_from_there() {
    let whole = || vec![put("a.py", "start\nend\n"), runnable("run.sh", "echo hi\n"), put("blank", "one\n\ntwo\n")];
    let old = || vec![put("a.py", "start\nimport os\nend\n"), put("run.sh", "echo hi\n"), put("blank", "one\ntwo\n"), put("side", "side\n")];
    let mode = "run.sh Mode Missing 0 [] Merge side: Merge Merge side put the old permissions back.".to_string();
    // Blank lines alone do not count after a squash.
    let lost = ("lost 2 0 by Merge side".into(), vec![mode, left_out("DeletedLines", 1, "import os", "Merge side")]);
    assert_eq!(overrun(whole(), old()), lost);
    // What the squash had left out already was no loss in this merge.
    assert_eq!(overrun(vec![put("other", "other\n")], old()), arrived());
    // The squash gave the files other names, or left them out.
    let renamed = vec![Change::Gone("run.sh"), runnable("start.sh", "echo hi\n"), Change::Gone("a.py")];
    let told = overrun(renamed, vec![put("start.sh", "echo hi\n"), put("side", "side\n")]);
    assert_eq!(told, ("lost 1 0 by Merge side".into(), vec!["run.sh Mode Missing 0 [] Merge side: Merge Merge side put the old permissions back.".into()]));
}

#[test]
fn a_merge_inside_of_a_side_branch_left_it_out() {
    let (old, new) = ("top\nx = 1\nbottom\n", "top\nx = 2\nbottom\n");
    let past = |side: Vec<Change>, parents: &[&str]| {
        Past::new()
            .commit("Start", &[], vec![put("a.py", old), put("run.sh", "a\n")])
            .commit("Work", &["Start"], vec![put("a.py", new), runnable("run.sh", "a\n")])
            .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
            .commit("Merge", &["Main", "Work"], vec![put("a.py", new), runnable("run.sh", "a\n")])
            .commit("Old", &["Start"], vec![put("old", "old\n")])
            .commit("Side", parents, side)
            .commit("Next", &["Merge"], vec![put("next", "next\n")])
            .commit("Merge side", &["Next", "Side"], vec![put("a.py", old), put("run.sh", "a\n")])
    };
    let back = || vec![put("a.py", old), put("run.sh", "a\n"), put("old", "old\n")];
    let mode = "run.sh Mode Missing 0 [] Side: Merge Side put the old permissions back.".to_string();
    assert_eq!(look(past(back(), &["Merge", "Old"]), "Merge side"), ("lost 2 0 by Side".into(), vec![mode, left_out("Text", 1, "x = 2", "Side")]));
    // An ordinary commit there meant it.
    assert_eq!(look(past(back(), &["Merge"]), "Merge side"), arrived());
}

#[test]
fn a_merge_is_to_blame_only_when_its_other_side_had_the_old_text() {
    let made = Past::new()
        .commit("Start", &[], vec![put("a.py", "top\nx = 1\nbottom\n"), put("run.sh", "a\n")])
        .commit("Work", &["Start"], vec![put("a.py", "top\nx = 2\nbottom\n"), runnable("run.sh", "a\n")])
        .commit("Theirs", &["Start"], vec![Change::Gone("run.sh"), put("a.py", "top\nx = 3\nbottom\n")])
        .commit("Merge", &["Work", "Theirs"], vec![put("a.py", "top\nx = 1\nbottom\n"), put("run.sh", "a\n")])
        .made();
    assert_eq!(made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![])), arrived());
}

#[test]
fn permissions_that_are_named_already_or_changed_to_a_third_kind() {
    let past = || {
        Past::new()
            .commit("Start", &[], vec![put("run.sh", "a\n")])
            .commit("Work", &["Start"], vec![runnable("run.sh", "a\n")])
            .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
            .commit("Merge", &["Main", "Work"], vec![])
    };
    let made = past().made();
    let known = LandedFinding {
        id: "0".into(), status: LandedStatus::Missing, source_id: "work".into(), path: "run.sh".into(), kind: ChangeKind::Mode, header: "permissions 644 to 755".into(),
        lines: vec![], omitted_lines: 0, count: 0, reason: String::new(), last_seen_commit: None, later_commit: None, is_taken_back: false,
    };
    let known = made.by(known, LandedStatus::Missing, "Merge", "Merge {} put the old permissions back.");
    assert_eq!(made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![known])).1.len(), 1);
    let mut facts = made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![]);
    made.look(&mut facts);
    assert_eq!((facts.arrival.findings[0].header.as_str(), facts.arrival.findings[0].id.as_str()), ("permissions 644 to 755", "mode:0:run.sh"));
    let linked = past().commit("Link", &["Merge"], vec![Change::Put("120000", "run.sh", b"main.txt".to_vec())]);
    assert_eq!(look(linked, "Link"), arrived());
}

#[test]
fn merges_in_merges_are_not_followed_too_deep() {
    let old = || vec![put("a.py", "top\nx = 1\nbottom\n"), put("run.sh", "a\n")];
    let new = || vec![put("a.py", "top\nx = 2\nbottom\n"), runnable("run.sh", "a\n")];
    assert_eq!(look(super::arrived::deep(1, new(), new(), old), "Side 1").0, "lost 2 0 by Side 0");
    assert_eq!(look(super::arrived::deep(20, new(), new(), old), "Side 20"), arrived());
}

/// A merge of three branches, where one of the others still has the work.
#[test]
fn only_the_side_that_lost_it_is_asked() {
    let old = || vec![put("a.py", "top\nx = 1\nbottom\n"), put("run.sh", "a\n")];
    let new = || vec![put("a.py", "top\nx = 2\nbottom\n"), runnable("run.sh", "a\n")];
    let past = || {
        Past::new()
            .commit("Start", &[], old())
            .commit("Work", &["Start"], new())
            .commit("Old", &["Start"], vec![put("old", "old\n")])
            .commit("Good", &["Work"], vec![put("good", "good\n")])
            .commit("Without", &["Work"], vec![Change::Gone("a.py"), Change::Gone("run.sh")])
            .commit("Side", &["Work", "Old"], old())
            .commit("Next", &["Work"], vec![put("next", "next\n")])
    };
    assert_eq!(look(past().commit("Merge", &["Next", "Good", "Without", "Side"], old()), "Merge").0, "lost 2 0 by Side");
    // The work itself did that later, in a branch of its own.
    let made = past()
        .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
        .commit("Merge first", &["Main", "Work"], vec![])
        .commit("Undo", &["Work"], old().into_iter().chain([put("undo", "undo\n")]).collect())
        .commit("Second", &["Next", "Good", "Without", "Undo"], old())
        .commit("Merge second", &["Merge first", "Second"], vec![put("next", "next\n")])
        .made();
    let told = made.look(&mut made.facts(vec![made.stretch("Work", "Second"), made.stretch("Start", "Work")], "Merge second", vec![]));
    assert_eq!(told, arrived());
}

#[test]
fn a_file_that_the_work_deleted_meanwhile_was_not_taken_back() {
    let (old, new) = ("top\nx = 1\nbottom\n", "top\nx = 2\nbottom\n");
    let look = |again: Vec<Change>| {
        let made = Past::new()
            .commit("Start", &[], vec![put("a.py", old)])
            .commit("First", &["Start"], vec![put("a.py", new)])
            .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
            .commit("Merge first", &["Main", "First"], vec![])
            .commit("Delete", &["First"], vec![Change::Gone("a.py")])
            .commit("Again", &["Delete"], again)
            .commit("Merge second", &["Merge first", "Again"], vec![put("b", "b\n")])
            .made();
        made.look(&mut made.facts(vec![made.stretch("First", "Again"), made.stretch("Start", "First")], "Merge second", vec![])).0
    };
    assert_eq!(look(vec![put("b", "b\n")]), "lost 1 0 by Merge first");
    assert_eq!(look(vec![put("a.py", old), put("b", "b\n")]), "lost 1 0 by Merge first");
    assert_eq!(look(vec![bytes("a.py", b"\0"), put("b", "b\n")]), "lost 1 0 by Merge first");
}
