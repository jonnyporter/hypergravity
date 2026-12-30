//! Whether the work of a folder is in the target.

use super::super::model::ArrivalState::{Arrived, Lost, Nothing, Open};
use super::super::model::LandedFinding;
use super::super::pieces::{Piece, Stage};
use super::{paths, since, Setup};

fn found<'a>(pieces: &'a [Piece], id: &str) -> &'a Piece {
    pieces.iter().find(|piece| piece.id == id).unwrap_or_else(|| panic!("{id} is not in {pieces:?}"))
}

fn missing(finding: &LandedFinding) -> Vec<&str> {
    finding.lines.iter().filter(|line| line.is_missing).map(|line| line.text.as_str()).collect()
}

#[test]
fn every_line_arrives_with_a_merge_and_what_is_changed_there_later_is_no_loss() {
    let setup = Setup::new(
        r#"
        agent agent-a; add_discount; commit 'Add discount'; add_refund; commit 'Add refund'
        main; print -r -- more >> docs/guide.md; commit 'Docs'; merge agent-a
        "#,
    );
    let facts = setup.facts("agent-a");
    assert!(facts.arrival.state == Arrived && facts.arrival.missing == 0 && facts.arrival.lines == 10);
    assert_eq!(facts.arrival.arrived_with.as_ref().map(|commit| commit.oid.clone()), Some(setup.commit("main")));
    assert!(paths(&facts) == ["src/cart.py", "src/refund.py"] && facts.commits == 2 && facts.clash == Some(vec![]));

    setup.run("sub 's/refunded/returned/' src/refund.py; commit 'Better word'");
    let later = setup.facts("agent-a").arrival;
    assert!(later.state == Arrived && later.lines == 10 && later.changed == 1, "{later:?}");
}

const MERGED: &str = r#"
    agent agent-a; add_discount; commit 'Add discount'; add_refund; commit 'Add refund'
    main; merge agent-a; git branch before
"#;

#[test]
fn whoever_changes_it_in_main_has_seen_it_also_with_a_message_that_says_nothing() {
    let setup = Setup::new(MERGED);
    let another = r"sub 's/def discount.*?\n\n/def lower(price):\n    return price - 1\n\n/s' src/cart.py; print y > y.txt";
    for (change, changed) in [("rm src/refund.py", 6), ("print -r -- 'x = 1' > src/refund.py", 6), (another, 4)] {
        for message in ["wip", "Prepare the release of next week"] {
            setup.run(&format!("git reset -q --hard before; {change}; commit '{message}'"));
            let arrival = setup.facts("agent-a").arrival;
            assert!(arrival.state == Arrived && arrival.missing == 0 && arrival.changed == changed, "{change}, {message}: {arrival:?}");
        }
    }
}

#[test]
fn once_in_main_it_stays_there_unless_somebody_takes_it_back() {
    let setup = Setup::new(MERGED);
    let id = format!("worktree:{}", setup.path("agent-a"));
    // A file that is written back as it was before the work is an old copy, and nobody says so.
    setup.run("git show before~1:src/cart.py > src/cart.py; rm src/refund.py; print y > y.txt; commit 'Prepare the release of next week'");
    let old = setup.facts("agent-a").arrival;
    assert!(old.state == Lost && old.missing == 4 && old.changed == 6, "{old:?}");
    setup.run("git reset -q --hard before; git revert --no-edit -m 1 HEAD >/dev/null");
    let reverted = setup.facts("agent-a").arrival;
    assert!(reverted.state == Lost && reverted.missing == 10 && reverted.changed == 0, "{reverted:?}");
    assert!(reverted.lost_in.unwrap().subject.starts_with("Revert"));
    let findings = setup.piece(&id).unwrap().arrival.findings;
    let gone: Vec<&LandedFinding> = findings.iter().filter(|finding| finding.is_gone()).collect();
    assert_eq!(gone.iter().map(|finding| (finding.path.as_str(), finding.count)).collect::<Vec<_>>(), [("src/cart.py", 4), ("src/refund.py", 6)]);
    let picture = setup.picture("agent-a");
    let whole = found(&picture.pieces, &id);
    assert!(whole.stage == Stage::Lost && whole.lost_lines == 10 && whole.lost_files == 2, "{whole:?}");
    // Taken back, and then wanted after all.
    setup.run("git revert --no-edit HEAD >/dev/null");
    assert_eq!(setup.facts("agent-a").arrival.state, Arrived);
    assert_eq!(found(&setup.picture("agent-a").pieces, &id).stage, Stage::Landed);
}

#[test]
fn two_losses_next_to_each_other_are_both_named_each_with_its_commit() {
    let setup = Setup::new(
        r#"
        print -rl -- one two three four five > near.txt; commit 'Before'
        agent agent-a; print -rl -- one 'dropped by the merge' two three four 'taken back' five 'changed later' > near.txt; commit 'Three lines'
        main; tick; git merge -q --no-ff --no-commit agent-a; print -rl -- one two three four 'taken back' five 'changed later' > near.txt; git commit -qam 'Merge agent-a'
        sub 's/changed later/changed by somebody who knew it/' near.txt; commit 'Better words'
        "#,
    );
    let merged = setup.facts("agent-a").arrival;
    assert!(merged.state == Lost && merged.missing == 1 && merged.changed == 1, "{merged:?}");
    // The revert cannot take back what was changed since, so that goes by hand.
    setup.run("print -rl -- one two three four five 'changed by somebody who knew it' > near.txt; commit 'Revert \"Merge agent-a\"'");
    let both = setup.facts("agent-a").arrival;
    assert!(both.state == Lost && both.missing == 2 && both.changed == 1, "{both:?}");
    let gone: Vec<&LandedFinding> = both.findings.iter().filter(|finding| finding.is_gone()).collect();
    assert_eq!(gone.iter().map(|finding| missing(finding)).collect::<Vec<_>>(), [["dropped by the merge"], ["taken back"]]);
    let blamed: Vec<&str> = gone.iter().map(|finding| finding.later_commit.as_ref().unwrap().subject.as_str()).collect();
    assert_eq!(blamed, ["Merge agent-a", "Revert \"Merge agent-a\""]);
}

#[test]
fn without_a_merge_only_the_start_tells_what_the_work_was() {
    let setup = Setup::new("agent agent-a; add_refund; commit 'Add refund'; main; git merge -q --ff-only agent-a");
    assert_eq!(setup.facts("agent-a").arrival.state, Nothing);
    let facts = setup.facts_of("agent-a", &since(&setup.commit("main~1")));
    assert!(facts.arrival.state == Arrived && facts.arrival.lines == 6 && facts.commits == 1, "{facts:?}");
}

/// What the branch had taken in from main before that is the work of others, and so is what happens to it later.
fn only_the_own_work_counts(name: &str, way: &str) {
    let setup = Setup::new("");
    let start = setup.commit("main");
    setup.run(&format!(
        r#"
        agent {name}; print -r -- '{name} one' > {name}.txt; commit 'One'; main; print -r -- 'not by {name}' >> docs/guide.md; commit 'Of others'
        at {name}; {way}; print -r -- '{name} two' >> {name}.txt; commit 'Two'; main; git merge -q --ff-only {name}
        "#
    ));
    let own = setup.facts_of(name, &since(&start));
    let is_own = paths(&own) == [format!("{name}.txt")];
    assert!(own.arrival.state == Arrived && own.arrival.lines == 2 && own.commits == 2 && is_own, "{own:?}");
    // Put there once more, without anything of others in between: all of it since the start.
    setup.run(&format!("at {name}; print -r -- '{name} three' >> {name}.txt; commit 'Three'; main; git merge -q --ff-only {name}"));
    assert_eq!(setup.facts_of(name, &since(&start)).arrival.lines, 3);
    setup.run(&format!("git checkout -q {start} -- docs/guide.md; commit 'Revert \"Of others\"'"));
    let later = setup.facts_of(name, &since(&start)).arrival;
    assert!(later.state == Arrived && later.changed == 0, "{later:?}");
}

#[test]
fn what_a_rebase_took_in_is_not_the_own_work() {
    only_the_own_work_counts("rebased", "git rebase -q main");
}

#[test]
fn what_a_merge_of_main_took_in_is_not_the_own_work() {
    only_the_own_work_counts("joined", "git merge -q --no-edit main");
}

#[test]
fn work_that_went_in_as_one_commit_was_taken_back_and_came_again() {
    let setup = Setup::new("agent agent-b; add_discount; commit 'Add discount'; main; squash agent-b 'Discount (#7)'");
    let squashed = setup.facts("agent-b");
    assert!(squashed.arrival.state == Arrived && squashed.ahead == 1 && squashed.behind == 1);

    // Then the files of main are as if nothing had ever been there, and only its history knows better.
    setup.run("git revert --no-edit HEAD >/dev/null");
    let back = setup.facts("agent-b");
    assert!(back.arrival.state == Lost && back.arrival.missing == 4 && back.also_changed.is_empty(), "{:?}", back.arrival);
    assert!(back.arrival.lost_in.unwrap().subject.starts_with("Revert"));
    let id = format!("worktree:{}", setup.path("agent-b"));
    assert_eq!(found(&setup.picture("agent-b").pieces, &id).stage, Stage::Lost);
    setup.run("git revert --no-edit HEAD >/dev/null");
    assert_eq!(setup.facts("agent-b").arrival.state, Arrived);
    // When others do that with something of their own in the same file, it says nothing about this work.
    setup.run("agent agent-c; print -r -- more >> docs/guide.md; commit 'More'; main; print -r -- x > docs/guide.md; commit 'x'; git revert --no-edit HEAD >/dev/null");
    assert_eq!(setup.facts("agent-c").arrival.state, Open);
}

#[test]
fn lines_that_a_merge_dropped_are_lost_and_the_commit_is_named() {
    let setup = Setup::new(
        r#"
        agent agent-a; add_discount; commit 'Add discount'
        main; print -r -- more >> docs/guide.md; commit 'Docs'
        tick; git merge -q -s ours -m "Merge branch 'agent-a'" agent-a
        "#,
    );
    let facts = setup.facts("agent-a");
    assert!(facts.arrival.state == Lost && facts.arrival.missing == 4 && facts.arrival.lines == 4);
    assert_eq!(facts.arrival.lost_in.unwrap().oid, setup.commit("main"));
    assert_eq!(facts.arrival.findings[0].path, "src/cart.py");

    // The branch can be gone. The merge still knows it.
    let side = setup.commit("agent-a");
    setup.run("git worktree remove --force ../agent-a; git branch -q -D agent-a");
    let piece = setup.piece(&format!("range:{}..{side}", setup.commit("main~2"))).unwrap();
    let subjects: Vec<&str> = piece.commits.iter().map(|commit| commit.commit.subject.as_str()).collect();
    assert!(piece.arrival.state == Lost && subjects == ["Add discount"]);
}

#[test]
fn what_was_made_right_on_main_has_to_come_out_of_the_merges_of_others_again() {
    for is_dropped in [true, false] {
        let drop = if is_dropped { "git show older:src/cart.py > src/cart.py;" } else { "" };
        let setup = Setup::new(&format!(
            r#"
            git branch start; git branch older; add_discount; commit 'Add discount'
            git checkout -q older; print -r -- 'of others' > docs/others.md; commit 'Docs'; git checkout -q main
            git merge -q --no-ff --no-commit older; {drop} git add -A; git commit -q -m 'Merge older'
            "#
        ));
        let start = setup.commit("start");
        let facts = setup.facts_of("demo-repo", &since(&start));
        assert_eq!(facts.arrival.state, if is_dropped { Lost } else { Arrived }, "{:?}", facts.arrival);
        assert_eq!(facts.arrival.lost_in.as_ref().map(|commit| commit.subject.as_str()), is_dropped.then_some("Merge older"));
        // What came with the merge is not the work of this folder.
        assert!(paths(&facts) == ["src/cart.py"] && facts.commits == 1 && facts.base == Some(start));
    }
}

/// The name of a file that Git would take for a pattern, as far as the system allows one.
const PATTERN: &str = if cfg!(windows) { "x/[glob]" } else { "x/:(glob)*" };

/// Each of these changes only spelling, blank lines, a bracket or permissions.
fn spelling() -> String {
    format!(
        r#"
main; mkdir -p x; print -r -- 'return x' > x/indent.py; print -rl -- a b > x/blank; print -rl -- a b > x/bracket; print -r -- 'x = (1)' > x/comma
print -r -- 'x()' > x/semicolon; print -r -- "'hello'" > x/quote; print -rl -- a '' b > x/shorter; print -r -- x > x/plain; commit 'Before'
agent agent-a; print -r -- '    return x' > x/indent.py; print -rl -- a '' b > x/blank; print -rl -- a '}}' b > x/bracket; print -r -- 'x = (1,)' > x/comma
print -r -- 'x();' > x/semicolon; print -r -- '"hello"' > x/quote; print -rl -- a b > x/shorter; chmod 755 x/plain
print -r -- execute > x/run; chmod 755 x/run; print -r -- glob > '{PATTERN}'; commit 'Only the spelling'; main
"#
    )
}

#[test]
fn what_a_merge_left_out_counts_to_the_letter() {
    let setup = Setup::new(&format!(
        r#"{}
git merge -q -s ours --no-commit agent-a; print -r -- execute > x/run; print -r -- glob > '{PATTERN}'
git add x; git commit -q -m 'Merge agent-a'
"#,
        spelling()
    ));
    let arrival = setup.facts("agent-a").arrival;
    let names = ["x/blank", "x/bracket", "x/comma", "x/indent.py", "x/plain", "x/quote", "x/run", "x/semicolon", "x/shorter"];
    assert!(arrival.state == Lost && arrival.missing == names.len(), "{arrival:?}");
    let mut paths: Vec<&str> = arrival.findings.iter().map(|finding| finding.path.as_str()).collect();
    paths.sort();
    assert_eq!(paths, names);
    assert_eq!(arrival.lost_in.unwrap().subject, "Merge agent-a");
    // A change somewhere else in such a file does not hide it, and a later commit can put things right.
    setup.run("print -r -- c >> x/blank; commit 'More'");
    assert_eq!(setup.facts("agent-a").arrival.missing, names.len());
    setup.run("git checkout -q agent-a -- x; commit 'As it should be'");
    let repaired = setup.facts("agent-a").arrival;
    assert!(repaired.state == Arrived && repaired.missing == 0, "{repaired:?}");
}

#[test]
fn what_a_formatter_does_in_a_merge_or_after_it_is_no_loss() {
    for way in ["--no-commit", "--no-ff"] {
        let setup = Setup::new(&format!(
            r#"{}
git merge -q --no-ff {way} -m 'Merge agent-a' agent-a
print -r -- '  return x;' > x/indent.py; print -rl -- a '' '' b > x/blank; print -rl -- a '  }}' b > x/bracket; print -r -- 'x = (1, )' > x/comma
print -r -- 'x() ;' > x/semicolon; print -r -- '`hello`' > x/quote; git add x; git commit -q -m 'Merge agent-a'
"#,
            spelling()
        ));
        let arrival = setup.facts("agent-a").arrival;
        // Other spacing is the same line. A semicolon and other quotes are a change, although no loss.
        assert!(arrival.state == Arrived && arrival.missing == 0 && arrival.changed == 2, "{arrival:?}");
    }
}
