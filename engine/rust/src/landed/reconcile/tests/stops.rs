//! When there is nothing to look at, and when a look ends before its end.

use super::*;
use crate::error::Error;
use crate::landed::reconcile::{has_ignorant_merge, CheckStop};
use crate::task::{within, Task};

fn dropped_import() -> Past {
    Past::new()
        .commit("Start", &[], vec![put("a.py", "start\nimport os\nend\n")])
        .commit("Work", &["Start"], vec![put("a.py", "start\nend\n")])
        .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
        .commit("Merge", &["Main", "Work"], vec![])
}

#[test]
fn only_a_whole_answer_about_work_that_arrived_is_looked_at() {
    let made = dropped_import().made();
    let facts = || made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![]);
    assert_eq!(made.look(&mut facts()).0, "lost 1 0 by Merge");
    type Edit = fn(&mut FolderFacts);
    let edits: [Edit; 5] = [
        |facts| facts.arrival.state = ArrivalState::Open,
        |facts| facts.arrival.state = ArrivalState::Nothing,
        |facts| facts.arrival.is_complete = false,
        |facts| facts.target_tip = None,
        |facts| facts.stretches.clear(),
    ];
    for edit in edits {
        let mut facts = facts();
        edit(&mut facts);
        let before = made.told(&facts.arrival);
        assert_eq!(made.look(&mut facts), before);
    }
}

#[test]
fn stretches_without_a_way_past_a_merge() {
    let made = dropped_import().commit("Apart", &["Start"], vec![put("b.py", "b\n")]).made();
    let look = |stretch: Stretch, target: &str| made.look(&mut made.facts(vec![stretch], target, vec![])).0;
    // Nothing in it, not in the target, held by itself or by nothing, and nobody else came in between.
    for (stretch, target) in [
        (made.stretch("Work", "Work"), "Merge"),
        (made.stretch("Start", "Apart"), "Merge"),
        (made.held("Start", "Work", "Work"), "Merge"),
        (made.held("Start", "Work", "Start"), "Merge"),
        (made.held("Start", "Work", "Apart"), "Merge"),
        (made.stretch("Start", "Work"), "Work"),
    ] {
        assert_eq!(look(stretch, target), "arrived 0 0 by ");
    }
    // Work that started from nothing.
    let whole = Stretch { base: None, ..made.stretch("Start", "Work") };
    assert_eq!(look(whole, "Merge"), "arrived 0 0 by ");
}

#[test]
fn only_the_asked_files_count() {
    let made = dropped_import().made();
    let look = |paths: &[&str]| made.look_at(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![]), Some(paths)).0;
    assert_eq!(look(&["a.py"]), "lost 1 0 by Merge");
    assert_eq!(look(&["b.py"]), "arrived 0 0 by ");

    // Also by the name that a file had before.
    let text = lines((1..20).map(|n| format!("line_{n}()")));
    let made = Past::new()
        .commit("Start", &[], vec![put("a.py", &text)])
        .commit("Work", &["Start"], vec![Change::Gone("a.py"), put("b.py", &text.replace("line_9()\n", ""))])
        .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
        .commit("Merge", &["Main", "Work"], vec![Change::Moved("a.py", "b.py")])
        .made();
    let look = |paths: &[&str]| made.look_at(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![]), Some(paths)).0;
    assert_eq!((look(&["a.py"]).as_str(), look(&["b.py"]).as_str(), look(&["c.py"]).as_str()), ("lost 1 0 by Merge", "lost 1 0 by Merge", "arrived 0 0 by "));
}

#[test]
fn a_look_without_time_or_with_too_many_files_is_not_whole() {
    let made = dropped_import().made();
    let mut facts = made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![]);
    reconcile_arrival(&mut facts, None, Instant::now()).unwrap();
    assert_eq!(made.told(&facts.arrival).0, "unclear 0 0 by , cut");

    let names: Vec<String> = (0..4001).map(|n| format!("many/{n}")).collect();
    let made = Past::new()
        .commit("Start", &[], vec![put("a.py", "start\nimport os\nend\n")])
        .commit("Work", &["Start"], names.iter().map(|name| put(name, "x\n")).collect())
        .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
        .commit("Merge", &["Main", "Work"], vec![])
        .made();
    let finding = made.dropped(("Start", "Work"), "many/1", &[], "Merge");
    assert_eq!(made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![])).0, "unclear 0 0 by , cut");
    // What is lost already stays lost.
    assert_eq!(made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![finding])).0, "lost 1 0 by Merge, cut");
}

#[test]
fn a_question_that_was_taken_back_ends_with_an_error() {
    let made = dropped_import().made();
    let task = Task::new();
    task.cancel();
    let mut facts = made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![]);
    let result = within(Some(task), || reconcile_arrival(&mut facts, None, soon()));
    assert_eq!(result, Err(Error::Stopped));
    assert_eq!(made.told(&facts.arrival).0, "arrived 0 0 by ");
}

#[test]
fn merges_that_do_not_know_a_commit() {
    let made = dropped_import()
        .commit("Take in", &["Work", "Merge"], vec![])
        .commit("Straight", &["Merge"], vec![put("c.py", "c\n")])
        .commit("Apart", &["Work"], vec![put("b.py", "b\n")])
        .commit("Root", &[], vec![put("root", "root\n")])
        .made();
    let root = made.folder.path().to_string_lossy().into_owned();
    let has = |tip: &str, target: &str| has_ignorant_merge(&root, made.oid(tip), made.oid(target), soon()).unwrap();
    assert!(has("Work", "Merge") && has("Work", "Straight"));
    // From where the two parted.
    assert!(has("Apart", "Merge"));
    assert!(!has("Merge", "Merge") && !has("Merge", "Straight") && !has("Start", "Merge"));
    // A branch on top of the target, and one that has nothing to do with it.
    assert!(!has("Straight", "Merge") && !has("Root", "Merge"));
    assert!(matches!(has_ignorant_merge(&root, made.oid("Work"), made.oid("Merge"), Instant::now()), Err(CheckStop::TimeLimit)));
}
