//! One folder and one piece of work, without reading the whole repository.

use super::super::model::ArrivalState::{Arrived, Open};
use super::super::model::{FileKind, WorkRange};
use super::super::source::SourceKind;
use super::{only, paths, Setup};
use crate::error::Error;
use crate::git::radar::{overlaps, with_open_files};
use crate::git::{read_folder, FileHeaps, Worktree};
use std::time::Instant;

#[test]
fn commits_and_open_files_of_a_copy_with_what_each_file_gained() {
    let setup = Setup::new(
        r#"
        agent agent-a; print one > one.txt; print two >> docs/guide.md; commit 'First'
        print -l more and more > two.txt; rm scripts/deploy.sh; git mv config.json settings.json; printf '\0\1' > data.bin
        "#,
    );
    let facts = setup.facts("agent-a");
    assert!(facts.branch.as_deref() == Some("agent-a") && facts.target.as_deref() == Some("main"));
    let (main, tip) = (setup.commit("main"), setup.commit("agent-a"));
    assert!(facts.base == Some(main) && facts.tip == Some(tip));
    assert_eq!((facts.ahead, facts.behind, facts.commits, facts.open_files()), (1, 0, 1, 4));
    assert_eq!(paths(&facts), ["data.bin", "docs/guide.md", "one.txt", "scripts/deploy.sh", "settings.json", "two.txt"]);
    let kinds: Vec<FileKind> = facts.files.iter().map(|file| file.kind).collect();
    assert_eq!(kinds, [FileKind::Added, FileKind::Changed, FileKind::Added, FileKind::Deleted, FileKind::Renamed, FileKind::Added]);
    assert_eq!(facts.files.iter().map(|file| file.is_committed).collect::<Vec<_>>(), [false, true, true, false, false, false]);
    assert_eq!(facts.files.iter().map(|file| file.added).collect::<Vec<_>>(), [None, Some(1), Some(1), Some(0), Some(0), Some(3)]);
    assert_eq!(facts.files[4].old_path.as_deref(), Some("config.json"));
    assert!(facts.arrival.state == Open && facts.arrival.lines == 5);
    assert!(facts.clash == Some(vec![]) && facts.remote.is_none() && facts.unpushed == 0);

    // The mark for the content stays while nothing changes, also when the same content is committed.
    assert_eq!(setup.facts("agent-a").tree, facts.tree);
    setup.run("at agent-a; commit 'Second'");
    let after = setup.facts("agent-a");
    assert!(after.tree == facts.tree && after.tip != facts.tip && after.open_files() == 0 && after.files.len() == 6);
    setup.run("at agent-a; print three > three.txt");
    assert_ne!(setup.facts("agent-a").tree, facts.tree);
}

#[test]
fn main_changed_the_same_lines_or_only_the_same_file() {
    let setup = Setup::new(
        r#"
        agent agent-a; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'New tax'
        agent agent-b; change_expiry
        main; sub 's/TAX = 0.06/TAX = 0.05/' src/cart.py; sub 's/weakPassword\n/weakPassword, unknownUser\n/' src/auth.swift; commit 'Other tax'
        "#,
    );
    let first = setup.facts("agent-a");
    assert!(first.clash == Some(vec!["src/cart.py".into()]) && first.also_changed == ["src/cart.py"] && first.arrival.state == Open);
    let second = setup.facts("agent-b");
    assert!(second.clash == Some(vec![]) && second.also_changed == ["src/auth.swift"] && second.arrival.state == Open);
    // In a shared folder only the own files can clash.
    assert_eq!(setup.facts_of("agent-a", &only(None, &["docs/guide.md"])).clash, Some(vec![]));
}

#[test]
fn in_the_middle_of_a_merge_only_the_own_changes_count_with_the_files_that_git_could_not_join() {
    let setup = Setup::new(
        r#"
        agent agent-a; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; print one > one.txt; commit 'New tax'
        agent agent-b; sub 's/TAX = 0.06/TAX = 0.08/' src/cart.py; commit 'A third tax'
        main; sub 's/TAX = 0.06/TAX = 0.05/' src/cart.py; print two > two.txt; sub 's/Usage/How/' docs/guide.md; commit 'Other tax'
        at agent-a; git merge -q --no-ff --no-commit main >/dev/null || true
        "#,
    );
    let facts = setup.facts("agent-a");
    let (main, tip) = (Some(setup.commit("main")), Some(setup.commit("agent-a")));
    assert!(facts.clash == Some(vec!["src/cart.py".into()]) && paths(&facts) == ["one.txt", "src/cart.py"]);
    assert!(facts.base == main && facts.tip == tip);
    assert_eq!((facts.ahead, facts.behind, facts.commits, facts.open_files()), (1, 0, 1, 1));
    assert_eq!(facts.arrival.state, Open);

    // For others it is still what it was before the merge.
    let folders: Vec<Worktree> = ["agent-a", "agent-b"].iter().map(|folder| read_folder(&setup.path(folder)).unwrap().worktree).collect();
    assert_eq!(overlaps(&with_open_files(folders), None).into_iter().map(|overlap| overlap.paths).collect::<Vec<_>>(), [["src/cart.py"]]);

    // Without the marks and told to Git, nothing is in the way. The commit then changes nothing of this.
    setup.run("at agent-a; print 'TAX = 0.065' > src/cart.py; git add src/cart.py");
    let settled = setup.facts("agent-a");
    assert!(settled.clash == Some(vec![]) && paths(&settled) == ["one.txt", "src/cart.py"] && settled.open_files() == 1);
    setup.run("at agent-a; commit 'Take in main'");
    let after = setup.facts("agent-a");
    assert!(after.tree == settled.tree && after.base == main && paths(&after) == paths(&settled) && after.open_files() == 0);
    assert_eq!((after.ahead, after.behind, after.commits), (2, 0, 1));
}

#[test]
fn in_a_folder_that_several_share_only_the_named_files_count() {
    let setup = Setup::new(
        r#"
        git init -q --bare ../server; git remote add origin ../server; git push -q origin main
        add_discount; print -r -- 'by a person' >> docs/guide.md
        "#,
    );
    let own = only(Some(&setup.commit("main")), &["src/cart.py"]);
    let facts = setup.facts_of("demo-repo", &own);
    assert!(paths(&facts) == ["src/cart.py"] && facts.open_files() == 1 && facts.arrival.state == Open);
    assert!(facts.remote.as_deref() == Some("origin") && facts.unpushed == 0);

    setup.run("git add docs; tick; git commit -q -m 'By a person'");
    let facts = setup.facts_of("demo-repo", &own);
    assert!(paths(&facts) == ["src/cart.py"] && facts.commits == 0 && facts.unpushed == 0);

    setup.run("commit 'Add discount'");
    let facts = setup.facts_of("demo-repo", &own);
    assert!(facts.open_files() == 0 && facts.commits == 1 && facts.unpushed == 1);
    assert!(facts.arrival.state == Arrived && facts.arrival.lines == 4);
    setup.run("git push -q origin main");
    assert_eq!(setup.facts_of("demo-repo", &own).unpushed, 0);
}

#[test]
fn before_the_first_commit_on_no_branch_and_with_a_target_that_is_gone() {
    let setup = Setup::new("git worktree add -q --detach ../loose; at loose; add_refund");
    let loose = setup.try_facts("loose", Some("gone"), &WorkRange::default()).unwrap();
    assert!(loose.branch.is_none() && loose.target.as_deref() == Some("main") && paths(&loose) == ["src/refund.py"]);

    setup.run("cd ..; mkdir empty; cd empty; git init -q -b trunk .; print a > a.txt");
    let empty = setup.facts("empty");
    assert!(empty.tip.is_none() && empty.target.is_none() && paths(&empty) == ["a.txt"] && empty.arrival.state == Open);
    // One branch with a name that nobody would guess is still the one everything ends up in.
    setup.run("cd ../empty; git add a.txt; git commit -qm one; print b > b.txt");
    let first = setup.facts("empty");
    assert!(first.tip.is_some() && paths(&first) == ["b.txt"] && first.open_files() == 1);
    // Work that began before the first commit starts with nothing.
    let whole = setup.facts_of("empty", &only(Some(""), &["a.txt"]));
    assert!(paths(&whole) == ["a.txt"] && whole.commits == 1 && whole.arrival.state == Arrived, "{whole:?}");

    assert!(matches!(setup.try_facts("store", None, &WorkRange::default()), Err(Error::NotARepository(_))));
    assert!(setup.try_facts("loose", None, &WorkRange { tip: Some("--all".into()), ..WorkRange::default() }).is_err());
}

#[test]
fn what_a_build_left_behind_is_counted_and_not_read_and_clashes_with_nobody() {
    let setup = Setup::new(
        r#"
        heap() { mkdir -p $1; for d in {1..30}; do mkdir $1/$d; for f in {1..100}; do print "$RANDOM $2" > $1/$d/$f.o; done; done; }
        agent agent-a; heap tests/.build a; add_refund; print -r -- more >> docs/guide.md; print odd > tests/new.txt
        agent agent-b; heap tests/.build b; heap exports b; print other > tests/new.txt
        "#,
    );
    let facts = setup.facts("agent-a");
    let started = Instant::now();
    setup.facts("agent-a");
    println!("MEASURED facts with 3,000 new files of a build: {:.2} s", started.elapsed().as_secs_f64());
    let folders = |heaps: &FileHeaps| heaps.folders.iter().map(|(folder, count)| (folder.clone(), *count)).collect::<Vec<_>>();
    assert!(paths(&facts) == ["docs/guide.md", "src/refund.py", "tests/new.txt"] && facts.open_files() == 3);
    assert!(folders(&facts.heaps) == [("tests/.build".into(), 3000)] && facts.heaps.files.is_empty());
    // Another build is no other content.
    setup.run("at agent-a; print again > tests/.build/1/1.o");
    assert_eq!(setup.facts("agent-a").tree, facts.tree);
    // A folder with a name that says nothing is found by its size.
    assert_eq!(folders(&setup.facts("agent-b").heaps), [("exports".into(), 3000), ("tests/.build".into(), 3000)]);
}

#[test]
fn every_kind_of_place_can_be_asked_for_by_itself() {
    let setup = Setup::new(
        r#"
        agent agent-a; add_discount; commit 'Add discount'; add_refund
        main; change_expiry; git stash -q
        agent agent-b; add_rate_limit; commit 'Add rate limit'; git reset -q --hard HEAD~1; main
        "#,
    );
    let subjects = |id: &str| setup.piece(id).unwrap().commits.into_iter().map(|commit| commit.commit.subject).collect::<Vec<_>>();
    let folder = format!("worktree:{}", setup.path("agent-a"));
    let piece = setup.piece(&folder).unwrap();
    assert!(piece.facts.unwrap().open_files() == 1 && subjects(&folder) == ["Add discount"] && piece.arrival.state == Open);
    let branch = setup.piece("branch:agent-a").unwrap().facts.unwrap();
    assert!(branch.open_files() == 0 && paths(&branch) == ["src/cart.py"]);

    let report = setup.check(Some("main")).unwrap();
    for kind in [SourceKind::Stash, SourceKind::DroppedCommits] {
        let source = report.sources.iter().find(|source| source.kind == kind).unwrap();
        let piece = setup.piece(&source.id).unwrap();
        assert!(piece.source.id == source.id && !piece.arrival.findings.is_empty());
    }
    let commit = setup.piece(&format!("commit:{}", setup.commit("main"))).unwrap();
    assert!(commit.commits.len() == 1 && commit.arrival.state == Arrived && commit.facts.unwrap().base.is_none());
    setup.run("print -r -- more >> docs/guide.md; commit 'Docs'");
    let id = format!("commit:{}", setup.commit("main"));
    assert!(subjects(&id) == ["Docs"] && setup.piece(&id).unwrap().arrival.lines == 1);
    for unknown in ["branch:nobody", "stash:9", "worktree:/nowhere", "word", "range:a", "branch:--all"] {
        assert!(setup.piece(unknown).is_err(), "{unknown}");
    }
}
