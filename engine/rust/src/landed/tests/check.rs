//! Safety and limits of the look at a whole repository.

use super::super::model::LandedStatus;
use super::super::source::{Report, SourceKind};
use super::super::survey::{Objects, Survey};
use super::super::target;
use super::{source, Setup};
use crate::error::Error;
use crate::git::worktrees::worktrees;
use std::collections::BTreeMap;
use std::path::Path;
use std::time::Instant;

/// A repository with every kind of source: branches, merges, a stash, unsaved files, a detached worktree, a submodule,
/// dropped commits and a checkpoint.
const EVERYTHING: &str = r#"
    mkdir ../lib; (cd ../lib; git init -q -b main .; print one > lib.txt; git add -A; git commit -q -m one)
    git -c protocol.file.allow=always submodule --quiet add ../lib vendor/lib; commit 'Add lib'
    agent agent-a; add_discount; commit 'Add discount'
    agent agent-b; add_rate_limit; commit 'Add rate limit'
    agent agent-c; add_refund; git add -A; print -r -- loose > notes.txt; rm src/api.js; print -r -- '$x' > 'odd (name) ü.txt'
    agent agent-d; change_expiry; git stash -q; print -r -- 'an idea that was dropped' > idea.txt; commit 'Dropped'; git reset -q --hard HEAD~1
    git worktree add -q --detach ../loose main; at loose; print -r -- more >> docs/guide.md; commit 'Loose commit'
    main; merge agent-a; tick; git merge -q -s ours -m "Merge branch 'agent-b'" agent-b; print -r -- edit >> src/cart.py; git add src/cart.py; print -r -- edit2 >> src/cart.py
"#;

fn total(report: &Report, status: LandedStatus) -> usize {
    report.sources.iter().map(|source| source.counts.of(status)).sum()
}

fn outstanding(report: &Report) -> usize {
    report.sources.iter().map(|source| source.counts.outstanding()).sum()
}

fn everything_landed(report: &Report) -> bool {
    report.is_complete && outstanding(report) == 0 && total(report, LandedStatus::Unclear) == 0
}

/// Every file below a folder with its content and time of change, including everything in `.git`. Only the times of existing
/// objects are left out: Git renews them when it hashes an unsaved file whose content it already has. Their content is
/// compared like that of all others.
fn fingerprint(folder: &Path, found: &mut BTreeMap<String, String>) {
    for entry in std::fs::read_dir(folder).unwrap() {
        let path = entry.unwrap().path();
        // The engine's own database is next to the repositories in these tests.
        if path.ends_with("store") {
            continue;
        }
        let (info, name) = (std::fs::symlink_metadata(&path).unwrap(), path.to_string_lossy().replace('\\', "/"));
        let mut text = format!("{:?}", info.permissions());
        if !(info.is_file() && name.contains("/.git/objects/")) {
            text += &format!(" {:?}", info.modified().unwrap());
        }
        if info.is_file() {
            text += &String::from_utf8_lossy(&std::fs::read(&path).unwrap());
        }
        found.insert(name, text);
        if info.is_dir() {
            fingerprint(&path, found);
        }
    }
}

#[test]
fn nothing_in_the_repository_changes() {
    let setup = Setup::new(EVERYTHING);
    setup.keep("agent-c");
    let state = || setup.run("git status --porcelain=v2; git for-each-ref; git config --local --list; git count-objects -v");
    let status = state();
    let print = || {
        let mut found = BTreeMap::new();
        fingerprint(setup.fixture.base.path(), &mut found);
        found
    };
    let before = print();
    let report = setup.check(Some("main")).unwrap();
    setup.check(Some("agent-a")).unwrap();
    setup.facts("agent-c");
    setup.picture("demo-repo");
    let after = print();

    assert!(before.len() > 100);
    assert_eq!(before.keys().collect::<Vec<_>>(), after.keys().collect::<Vec<_>>());
    let changed: Vec<&String> = before.iter().filter(|(name, text)| after[*name] != **text).map(|(name, _)| name).collect();
    assert!(changed.is_empty(), "Changed: {changed:?}");
    assert_eq!(state(), status);
    // The check did look at all of it.
    for kind in [SourceKind::Worktree, SourceKind::Stash, SourceKind::DroppedCommits] {
        assert!(report.sources.iter().any(|source| source.kind == kind), "{kind:?}");
    }
    for status in [LandedStatus::Missing, LandedStatus::Uncommitted, LandedStatus::NeverMerged] {
        assert!(total(&report, status) > 0, "{status:?}");
    }
}

#[test]
fn a_run_that_hits_its_time_limit_never_says_that_everything_landed() {
    let setup = Setup::new(EVERYTHING);
    for seconds in [0.001, 0.05, 0.15, 0.3, 0.6, 1.2] {
        let started = Instant::now();
        match setup.check_within(Some("main"), seconds) {
            Ok(report) => assert!(!everything_landed(&report) && (!report.is_complete || outstanding(&report) > 0)),
            Err(error) => assert!(matches!(error, Error::TimedOut { .. }), "{error}"),
        }
        // Alone it ends soon after that. The other tests run at the same time, so this only catches a hang.
        assert!(started.elapsed().as_secs_f64() < seconds + 40.0);
    }
}

#[test]
fn a_target_that_moves_during_the_check_is_no_complete_answer() {
    let setup = Setup::new("agent agent-a; add_discount; commit 'Add discount'");
    assert!(setup.check(Some("main")).unwrap().is_complete);
    let before = setup.commit("main");
    let folders = worktrees(&setup.path("demo-repo")).unwrap();
    let main = &target::main_folder(&folders).unwrap().worktree;
    let objects = Objects::new(&main.common_dir).unwrap();
    let git = objects.reader(main.folder(), 300.0);
    let target = target::resolve(&git, &folders, Some("main")).unwrap();
    setup.run("print -r -- more >> docs/guide.md; commit 'Docs'");
    let report = Survey::new(git, folders, target).report(&objects.place, &setup.store).unwrap();
    assert_eq!(report.target_commit.oid, before);
    assert!(!report.is_complete);
    assert_eq!(total(&report, LandedStatus::NeverMerged), 1);
}

#[test]
fn missing_history_is_a_partial_result_and_not_a_yes() {
    let setup = Setup::new(
        r#"
        agent agent-a; add_discount; commit 'Add discount'; main; merge agent-a; print -r -- more >> docs/guide.md; commit 'Docs'
        cd ..; mv demo-repo full; git clone -q --depth 1 "file://$(here)/full" demo-repo; cd demo-repo; git fetch -q --depth 1 origin agent-a:agent-a
        "#,
    );
    let report = setup.check(Some("main")).unwrap();
    assert!(!report.is_complete && !everything_landed(&report));
    let paths: Vec<&str> = report.findings.iter().map(|finding| finding.path.as_str()).collect();
    assert_eq!(outstanding(&report), 0, "Without a common commit nothing can be called lost: {paths:?}");
}

#[test]
fn a_damaged_branch_does_not_hide_the_others_or_read_as_landed() {
    let setup = Setup::new(
        r#"
        agent agent-a; add_discount; commit 'Add discount'; blob=$(git rev-parse HEAD:src/cart.py)
        agent agent-b; add_refund; commit 'Add refund'; main; merge agent-b
        rm -f .git/objects/${blob:0:2}/${blob:2}
        "#,
    );
    let report = setup.check(Some("main")).unwrap();
    assert!(!report.is_complete && !everything_landed(&report));
    assert!(!source(&report, "agent-a").is_complete);
    assert_eq!(source(&report, "agent-b").counts.of(LandedStatus::Landed), 1);
}

#[test]
fn names_of_targets_are_checked() {
    let setup = Setup::new(
        r#"
        agent agent-a; add_discount; commit 'Add discount'; agent agent-b; add_refund; commit 'Add refund'
        main; git tag v1 agent-a
        "#,
    );
    for bad in ["nope", "--all", "", "main:src/cart.py"] {
        assert!(setup.check(Some(bad)).is_err(), "{bad}");
    }
    assert_eq!(setup.check(None).unwrap().target, "main");
    let paths: Vec<String> = setup.check(Some("v1")).unwrap().findings.into_iter().map(|finding| finding.path).collect();
    assert_eq!(paths, ["src/refund.py"]);
}

#[test]
fn a_branch_of_a_server_can_be_the_target() {
    let setup = Setup::new(
        r#"
        git clone -q . ../server; git remote add origin ../server; git fetch -q; git branch -q -u origin/main main
        agent agent-a; add_discount; commit 'Add discount'
        cd $B/server; git pull -q ../agent-a agent-a; main; git fetch -q
        "#,
    );
    assert_eq!(total(&setup.check(Some("main")).unwrap(), LandedStatus::NeverMerged), 1);
    assert!(everything_landed(&setup.check(Some("origin/main")).unwrap()));
}

#[test]
fn long_marks_a_folder_that_is_gone_and_a_merge_under_way() {
    let start = super::START.replace("git init -q", "git init -q --object-format=sha256");
    let setup = Setup::with(
        &start,
        r#"
        agent agent-a; add_discount; commit 'Add discount'; main; squash agent-a 'Discount'
        agent agent-b; add_refund; commit 'Add refund'; main; rm -rf ../agent-b
        agent agent-c; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'Seven'; main; sub 's/TAX = 0.06/TAX = 0.08/' src/cart.py; commit 'Eight'
        at agent-c; git merge -q main >/dev/null || true
        "#,
    );
    let report = setup.check(None).unwrap();
    assert_eq!(source(&report, "agent-a").counts.worst(), LandedStatus::Landed);
    let is_there = |path: &str, id: Option<&str>, status: LandedStatus| {
        report.findings.iter().any(|finding| finding.path == path && finding.status == status && id.is_none_or(|id| finding.source_id == id))
    };
    assert!(is_there("src/refund.py", None, LandedStatus::NeverMerged));
    assert!(is_there("src/cart.py", Some(&source(&report, "agent-c").id), LandedStatus::Uncommitted));
}

#[test]
fn a_finding_names_the_file_the_hunk_the_lines_and_the_merge() {
    let setup = Setup::new(
        r#"
        agent agent-a; add_discount; commit 'Add discount'
        main; tick; git merge -q -s ours -m "Merge branch 'agent-a'" agent-a
        "#,
    );
    let report = setup.check(Some("main")).unwrap();
    let finding = &report.findings[0];
    assert!(finding.status == LandedStatus::Missing && finding.path == "src/cart.py" && finding.source_id == source(&report, "agent-a").id);
    let missing: Vec<&str> = finding.lines.iter().filter(|line| line.is_missing).map(|line| line.text.as_str()).collect();
    assert_eq!(missing, ["def discount(items, percent):", "    amount = total(items) * percent / 100", "    return round(amount, 2)", ""]);
    assert!(finding.header.starts_with("@@ "));
    assert_eq!(finding.later_commit.as_ref().unwrap().subject, "Merge branch 'agent-a'");
    assert_eq!(finding.last_seen_commit.as_ref().unwrap().subject, "Add discount");
}
