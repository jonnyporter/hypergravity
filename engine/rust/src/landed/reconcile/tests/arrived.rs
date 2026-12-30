//! Lines that somebody moved by hand while merging.

use super::*;

const BASE: &str = "header\n    existing_line()\nfooter\n";
const WORK: &str = "header\n    branch_work_line()\n    existing_line()\nfooter\n";
const MAIN: &str = "header\n    existing_line()\nmain_top_level_line()\nfooter\n";
const KEPT: &str = "header\n    existing_line()\nmain_top_level_line()\n    branch_work_line()\nfooter\n";
const LINE: &str = "+    branch_work_line()";

/// The line of the work is in the merge, below a line that the target wrote.
fn by_hand(merged: &str) -> Past {
    Past::new()
        .commit("Start", &[], vec![put("cart.py", BASE), put("other.txt", "one\n")])
        .commit("Work", &["Start"], vec![put("cart.py", WORK)])
        .commit("Main", &["Start"], vec![put("cart.py", MAIN)])
        .commit("Merge", &["Main", "Work"], vec![put("cart.py", merged)])
}

fn look(past: Past, target: &str) -> (String, Vec<String>) {
    let made = past.made();
    let finding = made.dropped(("Start", "Work"), "cart.py", &[LINE], "Merge");
    made.look(&mut made.facts(vec![made.stretch("Start", "Work")], target, vec![finding]))
}

fn as_before() -> (String, Vec<String>) {
    let finding = "cart.py Text Missing 1 [branch_work_line()] Merge: Merge Merge \"Merge\" brought this work in but left this part out.";
    ("lost 1 0 by Merge".into(), vec![finding.into()])
}

fn now(state: &str, finding: &str) -> (String, Vec<String>) {
    (state.into(), if finding.is_empty() { vec![] } else { vec![format!("cart.py Text {finding}")] })
}

#[test]
fn a_line_that_was_only_moved_in_the_merge_is_there() {
    assert_eq!(look(by_hand(KEPT), "Merge"), now("arrived 0 0 by ", ""));
}

#[test]
fn other_commas_the_same_line_of_somebody_else_and_a_merge_without_it_are_no_proof() {
    assert_eq!(look(by_hand(&KEPT.replace("line()\nfooter", "line(1)\nfooter")), "Merge"), as_before());
    assert_eq!(look(by_hand(MAIN), "Merge"), as_before());
    let foreign = Past::new()
        .commit("Start", &[], vec![put("cart.py", BASE)])
        .commit("Work", &["Start"], vec![put("cart.py", WORK)])
        .commit("Main", &["Start"], vec![put("cart.py", KEPT)])
        .commit("Merge", &["Main", "Work"], vec![]);
    assert_eq!(look(foreign, "Merge"), as_before());
}

#[test]
fn a_later_commit_with_the_old_version() {
    let old = |name: &str, more: bool| {
        // The version of the target is as old as the first one.
        let mut changes = vec![put("cart.py", if more { MAIN } else { BASE })];
        changes.extend(more.then(|| put("other.txt", "two\n")));
        look(by_hand(KEPT).commit(name, &["Merge"], changes), name)
    };
    // Together with other files that is an old copy, and alone it can be meant.
    assert_eq!(old("Update", true), now("lost 1 0 by Update", "Missing 1 [branch_work_line()] Update: Commit Update put the old version back."));
    assert_eq!(old("Update", false), now("unclear 0 0 by ", "Unclear 1 [branch_work_line()] Update: Commit Update put the exact old version back."));
    assert_eq!(old("Remove cart line", true), now("arrived 0 1 by ", ""));
    assert_eq!(old("Revert Merge", true), now("lost 1 0 by Revert Merge", "Missing back 1 [branch_work_line()] Revert Merge: Commit Revert Merge took it back."));
}

#[test]
fn later_edits_and_formatting_are_no_loss() {
    let later = |changes: Vec<Change>| look(by_hand(KEPT).commit("Edit", &["Merge"], changes), "Edit");
    assert_eq!(later(vec![put("cart.py", "header\nnew_words()\nfooter\n")]), now("arrived 0 1 by ", ""));
    assert_eq!(later(vec![Change::Gone("cart.py")]), now("arrived 0 1 by ", ""));
    assert_eq!(later(vec![put("cart.py", &KEPT.replace("line()\nfooter", "line();\nfooter"))]), now("arrived 0 0 by ", ""));
    assert_eq!(later(vec![Change::Moved("cart.py", "shop.py")]), now("arrived 0 0 by ", ""));
}

#[test]
fn a_file_without_text_leaves_a_doubt() {
    let reason = "Unclear 1 [branch_work_line()] Binary: Commit Binary made this file too large to compare, or no text.";
    let binary = || by_hand(KEPT).commit("Binary", &["Merge"], vec![bytes("cart.py", b"\0\x01payload\0")]);
    assert_eq!(look(binary(), "Binary"), now("unclear 0 0 by ", reason));
    let restored = binary().commit("Again", &["Binary"], vec![put("cart.py", KEPT)]);
    assert_eq!(look(restored, "Again"), now("arrived 0 0 by ", ""));
}

#[test]
fn the_side_of_a_later_merge_that_took_it_away() {
    let revert = by_hand(KEPT)
        .commit("Revert Merge", &["Merge"], vec![put("cart.py", MAIN)])
        .commit("Next", &["Merge"], vec![put("other.txt", "two\n")])
        .commit("Merge side", &["Next", "Revert Merge"], vec![put("cart.py", MAIN)]);
    assert_eq!(look(revert, "Merge side"), now("lost 1 0 by Revert Merge", "Missing back 1 [branch_work_line()] Revert Merge: Commit Revert Merge took it back."));

    let ignorant = by_hand(KEPT)
        .commit("Old", &["Start"], vec![put("old.txt", "old\n")])
        .commit("Side", &["Merge", "Old"], vec![put("old.txt", "old\n"), put("cart.py", MAIN)])
        .commit("Next", &["Merge"], vec![put("other.txt", "two\n")])
        .commit("Merge side", &["Next", "Side"], vec![put("old.txt", "old\n"), put("cart.py", MAIN)]);
    assert_eq!(look(ignorant, "Merge side"), now("lost 1 0 by Side", "Missing 1 [branch_work_line()] Side: Merge Side dropped these lines."));

    let binary = by_hand(KEPT)
        .commit("Binary", &["Merge"], vec![bytes("cart.py", b"\0")])
        .commit("Next", &["Merge"], vec![put("other.txt", "two\n")])
        .commit("Merge side", &["Next", "Binary"], vec![put("cart.py", MAIN)]);
    let reason = "Unclear 1 [branch_work_line()] Binary: Commit Binary made this file too large to compare, or no text.";
    assert_eq!(look(binary, "Merge side"), now("unclear 0 0 by ", reason));
}

#[test]
fn the_work_itself_can_take_its_line_out_again() {
    let own = by_hand(KEPT)
        .commit("More work", &["Work"], vec![put("cart.py", "header\n    other_words()\n    existing_line()\nfooter\n")])
        .commit("Merge again", &["Merge", "More work"], vec![put("cart.py", MAIN)]);
    assert_eq!(look(own, "Merge again"), now("arrived 0 1 by ", ""));
}

#[test]
fn a_branch_that_never_knew_the_work_gives_its_own_version() {
    let stale = by_hand(KEPT)
        .commit("Theirs", &["Start"], vec![put("cart.py", "header\n    their_line()\nfooter\n")])
        .commit("Take file", &["Merge"], vec![put("cart.py", "header\n    their_line()\nfooter\n")])
        .branch("theirs", "Theirs");
    assert_eq!(look(stale, "Take file"), now("lost 1 0 by Take file", "Missing 1 [branch_work_line()] Take file: Commit Take file put the old version back."));
}

#[test]
fn some_lines_are_there_and_others_are_not() {
    let work = "header\n    branch_work_line()\n\n    second_work_line()\n    existing_line()\nfooter\n";
    // The target has a line of its own in the very place, so nothing there is as it was before.
    let main = MAIN.replace("header", "header\nmain_first_line()");
    let kept = KEPT.replace("header", "header\nmain_first_line()");
    let past = |merged: &str| {
        Past::new()
            .commit("Start", &[], vec![put("cart.py", BASE), put("other.txt", "one\n")])
            .commit("Work", &["Start"], vec![put("cart.py", work)])
            .commit("Main", &["Start"], vec![put("cart.py", &main)])
            .commit("Merge", &["Main", "Work"], vec![put("cart.py", merged)])
    };
    let look = |past: Past, target: &str| {
        let made = past.made();
        let finding = made.dropped(("Start", "Work"), "cart.py", &[LINE, "+", "+    second_work_line()"], "Merge");
        made.look(&mut made.facts(vec![made.stretch("Start", "Work")], target, vec![finding]))
    };
    let left_out = "Missing 2 [|second_work_line()] Merge: Merge Merge \"Merge\" brought this work in but left this part out.";
    assert_eq!(look(past(&kept), "Merge"), now("lost 2 0 by Merge", left_out));

    // When the merge left something out already, a later commit is not to blame.
    let later = past(&kept).commit("Update", &["Merge"], vec![put("cart.py", &main), put("other.txt", "two\n")]);
    assert_eq!(look(later, "Update"), now("lost 3 0 by Merge", &left_out.replace("2 [", "3 [branch_work_line()|")));

    // The blank line goes with the lines that say something.
    let both = kept.replace("footer", "    second_work_line()\nfooter");
    assert_eq!(look(past(&both), "Merge"), now("arrived 0 0 by ", ""));

    // One of them stays, and the other one goes together with the old version of the file.
    let back = past(&both).commit("Update", &["Merge"], vec![put("cart.py", &kept), put("other.txt", "two\n")]);
    let back = back.commit("Theirs", &["Start"], vec![put("cart.py", &kept)]);
    let back = look(back.branch("theirs", "Theirs"), "Update");
    assert_eq!(back, now("lost 2 0 by Update", "Missing 2 [|second_work_line()] Update: Commit Update put the old version back."));
}

#[test]
fn a_finding_that_shows_only_a_part_is_not_cleared() {
    let made = by_hand(KEPT).made();
    let mut finding = made.dropped(("Start", "Work"), "cart.py", &[LINE], "Merge");
    (finding.omitted_lines, finding.count) = (4, 5);
    let told = made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![finding]));
    assert_eq!(told.0, "lost 5 0 by Merge");
    assert!(told.1[0].contains("5 [branch_work_line()]"), "{told:?}");
}

#[test]
fn a_merge_of_the_work_itself_is_not_asked() {
    let made = by_hand(KEPT).made();
    let look = |is_within: bool| {
        let finding = made.dropped(("Start", "Work"), "cart.py", &[LINE], "Merge");
        let newer = Stretch { is_within, ..made.stretch("Work", "Merge") };
        made.look(&mut made.facts(vec![newer, made.stretch("Start", "Work")], "Merge", vec![finding]))
    };
    assert_eq!(look(false), as_before());
    // A stretch inside of another one does not say whose merges these are.
    assert_eq!(look(true), now("arrived 0 0 by ", ""));
}

#[test]
fn a_change_of_order_is_left_as_it_is() {
    let made = by_hand(KEPT).made();
    let finding = made.finding(("Start", "Work"), "cart.py", &[LINE]);
    let finding = made.by(finding, LandedStatus::Missing, "Merge", "Merge {} put the lines back in their old order.");
    assert_eq!(made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![finding])).0, "lost 1 0 by Merge");
}

#[test]
fn a_new_file_that_another_one_took_the_name_of() {
    let past = Past::new()
        .commit("Start", &[], vec![put("a.txt", "a\n")])
        .commit("Work", &["Start"], vec![put("new.py", "first_new_line()\nsecond_new_line()\n")])
        .commit("Main", &["Start"], vec![put("new.py", "words_of_main()\n")])
        .commit("Merge", &["Main", "Work"], vec![put("new.py", "words_of_main()\nsecond_new_line()\nfirst_new_line()\n")]);
    let made = past.made();
    let finding = made.dropped(("Start", "Work"), "new.py", &["+first_new_line()", "+second_new_line()"], "Merge");
    assert_eq!(finding.kind, ChangeKind::NewFile);
    assert_eq!(made.look(&mut made.facts(vec![made.stretch("Start", "Work")], "Merge", vec![finding])), ("arrived 0 0 by ".into(), vec![]));
}

#[test]
fn a_merge_without_text_says_nothing_about_a_line() {
    let past = Past::new()
        .commit("Start", &[], vec![put("cart.py", BASE)])
        .commit("Work", &["Start"], vec![put("cart.py", WORK)])
        .commit("Main", &["Start"], vec![put("cart.py", MAIN)])
        .commit("Merge", &["Main", "Work"], vec![bytes("cart.py", b"\0")]);
    assert_eq!(look(past, "Merge"), as_before());
}

#[test]
fn a_branch_that_knew_the_work_is_not_an_old_one() {
    let theirs = "header\n    their_line()\nfooter\n";
    let past = by_hand(KEPT)
        .commit("Theirs", &["Work"], vec![put("cart.py", theirs)])
        .commit("Take file", &["Merge"], vec![put("cart.py", theirs)])
        .branch("theirs", "Theirs")
        .branch("main", "Take file");
    assert_eq!(look(past, "Take file"), now("arrived 0 1 by ", ""));
}

/// Merges in merges, where only the first one, which knew nothing of the work, took everything away.
pub fn deep(count: usize, work: Vec<Change>, arrived: Vec<Change>, old: fn() -> Vec<Change<'static>>) -> Past {
    let mut past = Past::new()
        .commit("Start", &[], old())
        .commit("Work", &["Start"], work)
        .commit("Main", &["Start"], vec![put("main.txt", "main\n")])
        .commit("Merge", &["Main", "Work"], arrived)
        .commit("Next", &["Merge"], vec![put("next.txt", "next\n")])
        .commit("Old", &["Start"], vec![put("old.txt", "old\n")])
        .commit("Side 0", &["Merge", "Old"], old());
    for n in 1..=count {
        past = past.commit(&format!("Side {n}"), &["Next", &format!("Side {}", n - 1)], old());
    }
    past
}

#[test]
fn merges_in_merges_are_followed_twenty_deep() {
    let old = || vec![put("cart.py", BASE)];
    let find = |count: usize| look(deep(count, vec![put("cart.py", WORK)], vec![put("cart.py", KEPT)], old), &format!("Side {count}"));
    assert_eq!(find(19), now("lost 1 0 by Side 0", "Missing 1 [branch_work_line()] Side 0: Merge Side 0 dropped these lines."));
    assert_eq!(find(20), now("unclear 0 0 by ", "Unclear 1 [branch_work_line()] Side 0: History was too deep to verify this line."));
}
