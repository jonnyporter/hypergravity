//! Lines that the work moved, and findings that do not show all of their lines.

use super::*;

/// The work changes a file, and the merge puts all of it back.
fn restored(before: &[&str], after: &[&str]) -> Made {
    restored_text(&lines(before), &lines(after))
}

fn restored_text(before: &str, after: &str) -> Made {
    let past = Past::new()
        .commit("Start", &[], vec![put("f.py", before)])
        .commit("Work", &["Start"], vec![put("f.py", after)])
        .commit("Main", &["Start"], vec![put("m.txt", "main\n")])
        .commit("Merge", &["Main", "Work"], vec![]);
    past.made()
}

fn look(made: &Made, findings: Vec<LandedFinding>) -> (String, Vec<String>) {
    made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge", findings))
}

/// Without the reasons.
fn short_told(told: (String, Vec<String>)) -> (String, Vec<String>) {
    let findings = told.1.iter().map(|finding| finding.split_once("] ").map_or(finding.clone(), |(start, _)| format!("{start}]").replace("f.py ", "")));
    (told.0, findings.collect())
}

fn names(range: std::ops::Range<usize>, name: &str) -> Vec<String> {
    range.map(|n| format!("{name}_{n}()")).collect()
}

#[test]
fn a_moved_line_counts_once() {
    let made = restored(&["start", "a_line()", "", "mid1", "mid2", "mid3", "", "end"], &["start", "mid1", "mid2", "a_line()", "", "mid3", "end"]);
    let expected = ("lost 3 0 by Merge".to_string(), ["Text Missing 1 [a_line()]", "Text Missing 1 [mid3]", "DeletedLines Missing 1 []"].map(String::from).to_vec());
    assert_eq!(short_told(look(&made, vec![])), expected);
    // The first look has the old and the new place in one change, or knows only a part of it.
    let known = |missing: &[&str]| short_told(look(&made, vec![made.dropped(("Start", "Work"), "f.py", missing, "Merge")]));
    assert_eq!(known(&[]), (expected.0.clone(), vec!["Text Missing 3 [|a_line()|mid3]".into()]));
    assert_eq!(known(&["+a_line()"]), expected);
}

#[test]
fn one_new_place_stands_for_one_old_place() {
    let made = restored(&["start", "a_line()", "mid1", "mid2", "a_line()", "mid3", "end"], &["start", "mid1", "mid2", "mid3", "a_line()", "end"]);
    let expected = ("lost 2 0 by Merge".to_string(), ["Text Missing 1 [a_line()]", "DeletedLines Missing 1 [a_line()]"].map(String::from).to_vec());
    assert_eq!(short_told(look(&made, vec![])), expected);
}

#[test]
fn an_edit_in_place_is_no_move() {
    let before = ["def first():", "    pair = (1)", "    a = 1", "    b = 2", "    c = 3", "def second():", "    pair = (1)", "    return 0"];
    let after = ["def first():", "    pair = (1,)", "    a = 1", "    b = 2", "    c = 3", "def second():", "    return 0"];
    let made = restored(&before, &after);
    let expected = ("lost 2 0 by Merge".to_string(), vec!["Text Missing 1 [pair = (1,)]".to_string(), "DeletedLines Missing 1 [pair = (1)]".to_string()]);
    assert_eq!(short_told(look(&made, vec![])), expected);
}

#[test]
fn different_lines_that_were_added_and_removed_both_count() {
    let before = ["def first():", "    keep_1()", "    bar()", "    keep_2()", "    keep_3()", "def second():", "    keep_4()"];
    let after = ["def first():", "    keep_1()", "    keep_2()", "    keep_3()", "def second():", "    foo()", "    keep_4()"];
    let expected = ("lost 2 0 by Merge".to_string(), vec!["Text Missing 1 [foo()]".to_string(), "DeletedLines Missing 1 [bar()]".to_string()]);
    assert_eq!(short_told(look(&restored(&before, &after), vec![])), expected);
}

#[test]
fn a_blank_line_goes_with_the_removed_lines_next_to_it() {
    let made = restored(&["start", "a_line()", "other()", "", "mid1", "mid2", "end"], &["start", "mid1", "a_line()", "mid2", "end"]);
    let expected = ("lost 3 0 by Merge".to_string(), vec!["Text Missing 1 [a_line()]".to_string(), "DeletedLines Missing 2 [other()|]".to_string()]);
    assert_eq!(short_told(look(&made, vec![])), expected);

    // Two of them went away and one came, so one of the two was only moved.
    let made = restored(
        &["start", "a_line()", "other()", "", "mid1", "mid2", "mid3", "mid4", "mid5", "mid6", "mid7", "", "mid8", "end"],
        &["start", "mid1", "mid2", "a_line()", "", "mid3", "mid4", "mid5", "mid6", "mid7", "mid8", "end"],
    );
    let mut blank = made.dropped(("Start", "Work"), "f.py", &["-"], "Merge");
    (blank.header, blank.kind) = ("@@ -12 +11,0 @@".into(), ChangeKind::DeletedLines);
    blank.lines.retain(|line| line.is_missing);
    let told = short_told(look(&made, vec![made.dropped(("Start", "Work"), "f.py", &["+a_line()", "+"], "Merge"), blank]));
    let expected = ["Text Missing 2 [a_line()|]", "DeletedLines Missing 1 []", "DeletedLines Missing 1 [other()]"].map(String::from).to_vec();
    assert_eq!(told, ("lost 4 0 by Merge".into(), expected));
}

#[test]
fn a_known_line_is_not_told_again() {
    let made = restored(&["start", "end"], &["start", "one()", "two()", "end"]);
    let known = |line: &str| made.dropped(("Start", "Work"), "f.py", &[line], "Merge");
    let told = short_told(look(&made, vec![known("+one()")]));
    assert_eq!(told, ("lost 2 0 by Merge".into(), vec!["Text Missing 1 [one()]".into(), "Text Missing 1 [two()]".into()]));
    assert_eq!(short_told(look(&made, vec![known("+one()"), known("+two()")])).1.len(), 2);
    // Also when the finding does not say where it is.
    let unplaced = LandedFinding { header: "somewhere".into(), ..made.dropped(("Start", "Work"), "f.py", &[], "Merge") };
    assert_eq!(look(&made, vec![unplaced]).1.len(), 1);

    let made = restored(&["start", "one()", "two()", "end"], &["start", "end"]);
    let whole = made.dropped(("Start", "Work"), "f.py", &[], "Merge");
    assert_eq!(look(&made, vec![whole.clone()]).1.len(), 1);
    assert_eq!(look(&made, vec![LandedFinding { header: "somewhere".into(), ..whole }]).1.len(), 1);
}

#[test]
fn a_move_is_known_behind_the_lines_that_are_not_shown() {
    let before = [names(1..205, "line"), vec!["moved_target()".into(), "footer()".into()]].concat();
    let after = [names(0..200, "new"), vec!["moved_target()".into()], names(1..205, "line"), vec!["footer()".into()]].concat();
    let made = restored_text(&lines(before), &lines(after));
    let long = made.dropped(("Start", "Work"), "f.py", &[], "Merge");
    assert_eq!((long.count, long.omitted_lines), (201, 4));
    let told = look(&made, vec![long.clone()]);
    assert_eq!((told.0.as_str(), told.1.len()), ("lost 201 0 by Merge", 1));
    // The old place of the line can also be a finding of its own.
    let old_place = made.dropped(("Start", "Work"), "f.py", &["-moved_target()"], "Merge");
    let stretches = vec![made.stretch("Work", "Work"), made.stretch("Start", "Work")];
    let told = made.look(&mut made.facts(stretches, "Merge", vec![long.clone(), old_place.clone()]));
    assert_eq!((told.0.as_str(), told.1.len()), ("lost 201 0 by Merge", 1));

    // With numbers that do not fit the change, nobody knows what the lines are that are not shown.
    let odd = LandedFinding { count: 150, ..long };
    let told = look(&made, vec![odd, old_place]);
    assert_eq!((told.0.as_str(), told.1.len()), ("lost 151 0 by Merge", 2));
}

#[test]
fn a_long_finding_covers_every_place_in_it() {
    let before = [vec!["a_1()".into()], names(1..203, "old"), vec!["ctx1()".into(), "b()".into()]].concat();
    let made = restored_text(&lines(before), "a_1()\nctx1()\nc()\n");
    let long = made.dropped(("Start", "Work"), "f.py", &[], "Merge");
    assert_eq!((long.count, long.omitted_lines), (203, 6));
    for finding in [long.clone(), LandedFinding { count: 150, ..long.clone() }] {
        let count = finding.count;
        let told = look(&made, vec![finding]);
        assert_eq!((told.0, told.1.len()), (format!("lost {count} 0 by Merge"), 1));
    }
    // One that another commit is to blame for covers only the lines that it shows.
    let other = LandedFinding { count: 150, ..made.by(long, LandedStatus::Missing, "Main", "Commit {} did it.") };
    let told = short_told(look(&made, vec![other])).1;
    assert_eq!(told[1..], ["Text Missing 1 [c()]", "DeletedLines Missing 3 [old_200()|old_201()|old_202()]"]);
}

/// A block is deleted in one stretch, and some of it is written again elsewhere in the next one. Both merges keep the old file.
fn deleted_and_written_again(count: usize, with_first: bool) -> (String, Vec<String>) {
    let start = ["pre_0", "pre_1", "pre_2"].map(String::from).to_vec();
    let sep = ["sep_0", "sep_1", "sep_2"].map(String::from).to_vec();
    let end = vec!["end".to_string()];
    let made = Past::new()
        .commit("Start", &[], vec![put("f.py", &lines([start.clone(), names(0..205, "a"), sep.clone(), end.clone()].concat()))])
        .commit("First", &["Start"], vec![put("f.py", &lines([start.clone(), sep.clone(), end.clone()].concat()))])
        .commit("Main 1", &["Start"], vec![put("m1.txt", "main\n")])
        .commit("Merge 1", &["Main 1", "First"], vec![])
        .commit("Second", &["First"], vec![put("f.py", &lines([start, sep, names(0..count, "a"), end].concat()))])
        .commit("Main 2", &["Merge 1"], vec![put("m2.txt", "main\n")])
        .commit("Merge 2", &["Main 2", "Second"], vec![])
        .made();
    let mut findings = vec![made.dropped(("First", "Second"), "f.py", &[], "Merge 2")];
    if with_first {
        findings.push(made.dropped(("Start", "First"), "f.py", &[], "Merge 1"));
    }
    let mut facts = made.facts(vec![made.stretch("First", "Second"), made.stretch("Start", "First")], "Merge 2", findings);
    made.look(&mut facts)
}

#[test]
fn a_block_that_was_deleted_and_written_again_counts_once() {
    for with_first in [true, false] {
        let told = deleted_and_written_again(205, with_first);
        assert_eq!((told.0.as_str(), told.1.len()), ("lost 205 0 by Merge 2", 1));
        let told = deleted_and_written_again(201, with_first);
        assert_eq!((told.0.as_str(), told.1.len()), ("lost 205 0 by Merge 2", 2));
        assert!(told.1[1].starts_with("f.py DeletedLines Missing 4 ["), "{told:?}");
    }
    let told = deleted_and_written_again(201, false);
    assert_eq!(told.1[1], "f.py DeletedLines Missing 4 [a_201()|a_202()|a_203()|a_204()] Merge 1: Merge Merge 1 left this change out.");
}

#[test]
fn two_short_findings_about_one_line() {
    let made = restored(
        &["start", "a_line()", "b_line()", "mid1", "mid2", "mid3", "mid4", "mid5", "mid6", "mid7", "end"],
        &["start", "mid1", "mid2", "mid3", "mid4", "mid5", "mid6", "mid7", "a_line()", "end"],
    );
    let new = made.dropped(("Start", "Work"), "f.py", &["+a_line()"], "Merge");
    let old = made.dropped(("Start", "Work"), "f.py", &["-a_line()", "-b_line()"], "Merge");
    let told = short_told(look(&made, vec![new.clone(), old]));
    assert_eq!(told, ("lost 2 0 by Merge".into(), vec!["Text Missing 1 [a_line()]".into(), "DeletedLines Missing 1 [b_line()]".into()]));
    // One that hides some lines keeps a count of at least one.
    let hidden = LandedFinding { omitted_lines: 3, count: 1, ..made.dropped(("Start", "Work"), "f.py", &["-a_line()"], "Merge") };
    let told = short_told(look(&made, vec![new, hidden]));
    assert_eq!(told, ("lost 2 0 by Merge".into(), vec!["Text Missing 1 [a_line()]".into(), "DeletedLines Missing 1 []".into()]));
}
