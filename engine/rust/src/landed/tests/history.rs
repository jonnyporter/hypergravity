//! The commits behind the report about a whole repository.

use super::super::history::Origin;
use super::{source, Setup};

fn told(origin: &Origin) -> (usize, &str, &str, Option<&str>) {
    let (first, last) = (origin.first.as_ref().unwrap(), origin.last.as_ref().unwrap());
    (origin.count, &first.subject, &last.subject, origin.landed_by.as_ref().map(|commit| commit.subject.as_str()))
}

#[test]
fn an_open_branch_names_its_commits_and_has_no_landing() {
    let setup = Setup::new(
        r#"
        agent agent-a; add_discount; commit 'Add discount'; add_refund; commit 'Add refund'
        main; print -r -- more >> docs/guide.md; commit 'Docs'
        "#,
    );
    let report = setup.check(Some("main")).unwrap();
    let history = setup.history(&report);
    assert_eq!(told(&history.origins[&source(&report, "agent-a").id]), (2, "Add discount", "Add refund", None));
    let direct: Vec<&str> = history.direct.iter().map(|commit| commit.subject.as_str()).collect();
    assert!(direct == ["Docs", "Start the project"] && history.last_merge.is_none());
}

#[test]
fn a_merged_branch_names_its_merge_also_when_it_is_deleted() {
    let setup = Setup::new(
        r#"
        agent agent-a; add_discount; commit 'Add discount'
        agent agent-b; add_refund; commit 'Add refund'
        main; merge agent-a; merge agent-b; git worktree remove --force ../agent-b; git branch -q -D agent-b
        "#,
    );
    let report = setup.check(Some("main")).unwrap();
    let history = setup.history(&report);
    for (name, subject) in [("agent-a", "Add discount"), ("agent-b", "Add refund")] {
        let merge = format!("Merge branch '{name}'");
        assert_eq!(told(&history.origins[&source(&report, name).id]), (1, subject, subject, Some(merge.as_str())));
    }
    assert_eq!(history.last_merge.unwrap().subject, "Merge branch 'agent-b'");
    assert_eq!(history.direct.iter().map(|commit| commit.subject.as_str()).collect::<Vec<_>>(), ["Start the project"]);
}

#[test]
fn a_squashed_branch_is_matched_with_its_squash_commit_which_is_not_listed_twice() {
    let setup = Setup::new(
        r#"
        agent agent-a; add_discount; commit 'Add discount'; add_refund; commit 'Add refund'
        main; print -r -- more >> docs/guide.md; commit 'Docs'; squash agent-a 'Discounts and refunds (#4)'
        "#,
    );
    let report = setup.check(Some("main")).unwrap();
    let history = setup.history(&report);
    assert_eq!(source(&report, "agent-a").counts.outstanding(), 0);
    let origin = &history.origins[&source(&report, "agent-a").id];
    assert!(origin.count == 2 && origin.landed_by.as_ref().unwrap().subject == "Discounts and refunds (#4)");
    assert_eq!(history.direct.iter().map(|commit| commit.subject.as_str()).collect::<Vec<_>>(), ["Docs", "Start the project"]);
}

#[test]
fn a_branch_without_commits_of_its_own_has_no_origin() {
    let setup = Setup::new("git branch idle; print -r -- more >> docs/guide.md; commit 'Docs'");
    let report = setup.check(Some("main")).unwrap();
    assert!(!setup.history(&report).origins.contains_key(&source(&report, "idle").id));
}
