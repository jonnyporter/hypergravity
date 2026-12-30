//! Going back brings every kind of folder back exactly as it was when it was saved, and going back once more brings back
//! exactly what was there before.

mod common;

use common::Talk;
use hypergravity_engine::git::diff::sha256;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::Path;

/// One row of the matrix. `setup` builds what is to be protected, `mutate` is what an agent does afterwards.
struct Case {
    setup: String,
    mutate: String,
    /// The folder under test, next to the store.
    folder: &'static str,
    /// False when Git state outside the files moved, so that the staged area cannot be put back safely.
    expects_index: bool,
    /// A folder that belongs to another repository. Going back must not touch it at all.
    foreign: Option<&'static str>,
}

const PRELUDE: &str = "git init -q -b main .; say 'a v1' > a.txt; say 'b v1' > b.txt; mkdir -p src; say 'code v1' > src/code.swift\n";
const AGENT: &str = "say 'agent rewrote a' > a.txt; rm -f b.txt; say 'agent file' > new.txt; mkdir -p agent/deep; say x > agent/deep/x.txt\n";
const HELPERS: &str = "say() { printf '%s\\n' \"$*\"; }\n";
const CONFLICT: &str = "git checkout -q -b other; say theirs > a.txt; git commit -qam theirs; git checkout -q main; say ours > a.txt; git commit -qam ours\n";

fn committed(more: &str) -> String {
    format!("{PRELUDE}git add -A; git commit -q -m initial\n{more}")
}

impl Case {
    fn new(setup: String, mutate: &str) -> Case {
        Case { setup, mutate: mutate.to_string(), folder: "demo", expects_index: true, foreign: None }
    }

    fn moved(self) -> Case {
        Case { expects_index: false, ..self }
    }
}

/// Every file on the disk, ignored ones included, and every entry of the index.
#[derive(Clone, PartialEq)]
struct Picture {
    files: BTreeMap<String, String>,
    index: BTreeSet<String>,
}

impl Picture {
    fn take(talk: &Talk, folder: &str) -> Picture {
        let mut files = BTreeMap::new();
        walk(&talk.base().join(folder), "", &mut files);
        let index = talk.sh_in(folder, "git ls-files -s -z | tr '\\0' '\\n'").lines().map(str::to_string).collect();
        Picture { files, index }
    }

    fn differences(&self, expected: &Picture, with_index: bool) -> Vec<String> {
        let names: BTreeSet<&String> = self.files.keys().chain(expected.files.keys()).collect();
        let mut found: Vec<String> = names
            .into_iter()
            .filter(|name| self.files.get(*name) != expected.files.get(*name))
            .map(|name| format!("{name}: expected {:?}, found {:?}", expected.files.get(name), self.files.get(name)))
            .collect();
        if with_index && self.index != expected.index {
            found.push(format!("index: expected {:?}, found {:?}", expected.index, self.index));
        }
        found
    }
}

fn walk(folder: &Path, prefix: &str, files: &mut BTreeMap<String, String>) {
    for entry in fs::read_dir(folder).unwrap().flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        if name == ".git" {
            continue;
        }
        let (place, full) = (entry.path(), format!("{prefix}{name}"));
        let info = place.symlink_metadata().unwrap();
        #[cfg(unix)]
        let mode = std::os::unix::fs::MetadataExt::mode(&info) & 0o7777;
        #[cfg(windows)]
        let mode = if info.permissions().readonly() { "read only" } else { "" };
        if info.is_symlink() {
            files.insert(full, format!("link {}", fs::read_link(&place).unwrap().display()));
        } else if info.is_dir() {
            let before = files.len();
            walk(&place, &format!("{full}/"), files);
            if files.len() == before {
                files.insert(format!("{full}/"), "empty folder".into());
            }
        } else {
            files.insert(full, format!("file {mode} {} {}", info.len(), &sha256(&fs::read(&place).unwrap())[..12]));
        }
    }
}

fn ask(talk: &Talk, verb: &str, folder: &str, more: Value) -> Value {
    let mut question = json!({"do": verb, "path": talk.path(folder)});
    question.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
    let answer = talk.ask(question);
    assert!(answer["error"].is_null(), "{verb}: {answer}");
    answer["ok"].clone()
}

fn goes_there_and_back(case: Case) {
    let talk = Talk::new("");
    fs::create_dir(talk.base().join("demo")).unwrap();
    talk.sh_in("demo", &format!("{HELPERS}{}", case.setup));

    let protected = Picture::take(&talk, case.folder);
    let state = ask(&talk, "save", case.folder, json!({"label": "matrix"}));
    assert_eq!(Picture::take(&talk, case.folder).differences(&protected, true), [""; 0], "saving changed the folder");

    talk.sh_in("demo", &format!("{HELPERS}{}", case.mutate));
    let mutated = Picture::take(&talk, case.folder);
    let answer = ask(&talk, "go_back", case.folder, json!({"state": state["id"]}));
    let mut expected = protected;
    if let Some(foreign) = case.foreign {
        expected.files.extend(mutated.files.iter().filter(|(name, _)| name.starts_with(foreign)).map(|(name, what)| (name.clone(), what.clone())));
    }
    assert_eq!(Picture::take(&talk, case.folder).differences(&expected, case.expects_index), [""; 0], "going back");

    ask(&talk, "go_back", case.folder, json!({"state": answer["before"]["id"]}));
    assert_eq!(Picture::take(&talk, case.folder).differences(&mutated, true), [""; 0], "going back once more");
}

macro_rules! cases {
    ($($name:ident: $case:expr;)*) => { $( #[test] fn $name() { goes_there_and_back($case); } )* };
}

cases! {
    changed_files: Case::new(committed("say 'a dirty' > a.txt; say notes > notes.txt"), AGENT);
    staged_and_other_changes_in_one_file: Case::new(
        committed("say 'a staged' > a.txt; git add a.txt; say 'a unstaged' >> a.txt"), "git add -A; say agent > a.txt; git add a.txt");
    new_and_ignored_files: Case::new(
        committed("say '*.log' > .gitignore; say keep > run.log; say draft > draft.md"), "rm draft.md; say agent > other.md");
    deletions_staged_or_not: Case::new(committed("git rm -q a.txt; rm b.txt"), "say back > a.txt; say back > b.txt; git add -A");
    a_staged_rename: Case::new(committed("git mv a.txt renamed.txt"), "git mv renamed.txt again.txt; say more >> again.txt");
    permission_to_run: Case::new(
        committed("say '#!/bin/sh' > run.sh; chmod 755 run.sh a.txt; git add run.sh; git update-index --chmod=+x run.sh a.txt"),
        "chmod 644 run.sh a.txt; git update-index --chmod=-x run.sh; say '# edited' >> run.sh; chmod 755 b.txt; git update-index --chmod=+x b.txt");
    a_submodule_with_its_own_edits: Case::new(
        format!("mkdir ../lib; (cd ../lib; git init -q -b main .; say lib > lib.txt; git add -A; git commit -q -m lib; say lib2 > lib.txt; git commit -qam lib2)
            {PRELUDE}git -c protocol.file.allow=always submodule add -q ../lib vendor/lib; git add -A; git commit -q -m initial
            say 'my submodule work' > vendor/lib/work.txt"),
        "say agent > a.txt; (cd vendor/lib; git add -A; git commit -q -m 'agent commit in submodule')");
    a_repository_inside: Case::new(
        committed("mkdir tool; (cd tool; git init -q .; say t > t.txt; git add -A; git commit -q -m t; say wip > wip.txt)"),
        "say agent > a.txt; (cd tool; git add -A; git commit -q -m more)");
    a_repository_inside_without_commits: Case::new(
        committed("mkdir scratch; (cd scratch; git init -q .; say s > s.txt); say 'a dirty' > a.txt"), "say agent > a.txt");
    a_copy_made_later_inside: Case {
        foreign: Some(".claude/"),
        ..Case::new(
            committed("say 'a dirty' > a.txt"),
            "git worktree add -q -b side .claude/worktrees/side; say 'side work' > .claude/worktrees/side/side.txt; say agent > a.txt",
        )
    };
    a_copy: Case {
        folder: "feature",
        ..Case::new(
            committed("git worktree add -q -b feature ../feature; cd ../feature; say 'a staged' > a.txt; git add a.txt; say wip > wip.txt"),
            &format!("cd ../feature; {AGENT}"),
        )
    };
    before_the_first_commit: Case::new(format!("{PRELUDE}git add a.txt; say 'a more' >> a.txt"), &format!("git add -A; {AGENT}"));
    on_no_branch: Case::new(committed("git checkout -q --detach; say 'a staged' > a.txt; git add a.txt"), AGENT);
    windows_lines_with_autocrlf_input: Case::new(
        "git init -q -b main .; git config core.autocrlf input; printf 'one\\r\\ntwo\\r\\n' > win.txt; printf 'one\\ntwo\\r\\nthree\\n' > mixed.txt; say a > a.txt
            git add -A; git commit -q -m i; printf 'three\\r\\n' >> win.txt".into(),
        "say agent > win.txt; rm mixed.txt");
    windows_lines_as_git_for_windows_has_them: Case::new(
        "git init -q -b main .; git config core.autocrlf true; printf 'one\\r\\ntwo\\r\\n' > win.txt; printf 'one\\ntwo\\r\\nthree\\n' > mixed.txt; say a > a.txt
            say b > b.txt; git add -A; git commit -q -m i; printf 'three\\r\\n' >> win.txt; printf 'loose\\r\\n' > new-win.txt; printf 'loose\\n' > new.txt".into(),
        "say agent > win.txt; rm mixed.txt b.txt; say agent > a.txt; rm new-win.txt; printf 'agent\\r\\n' > new.txt");
    many_files_with_all_kinds_of_line_ends: Case::new(
        "git init -q -b main .; git config core.autocrlf true; say '*.raw -text' > .gitattributes; say '*.up filter=up' >> .gitattributes
            git config filter.up.clean 'tr a-z A-Z'; git config filter.up.smudge cat; mkdir many
            for n in $(seq 20); do printf \"one $n\\r\\ntwo\\r\\n\" | tee many/$n.txt > many/$n.raw; printf \"one $n\\ntwo\\n\" > many/$n.md; done
            git add -A; git commit -q -m i; for n in $(seq 20); do printf \"new $n\\r\\ntwo\\n\" | tee many/$n.txt > many/$n.raw; printf 'more\\n' >> many/$n.md; done
            for n in $(seq 45); do printf \"fresh $n\\r\\n\" | tee many/fresh$n.txt > many/fresh$n.raw; done; printf 'lower\\n' > f.up; printf '\\0\\r\\n' > zero.bin".into(),
        "for n in $(seq 20); do say agent > many/$n.txt; rm many/$n.md; printf 'agent\\r\\n' > many/$n.raw; done; rm many/fresh1*; say agent > f.up; rm zero.bin");
    windows_lines_with_attributes: Case::new(
        "git init -q -b main .; say '* text=auto' > .gitattributes; printf 'one\\r\\ntwo\\r\\n' > win.txt; say a > a.txt; git add -A; git commit -q -m i".into(),
        "say agent > win.txt; say agent > a.txt");
    windows_lines_without_conversion: Case::new(
        "git init -q -b main .; printf 'one\\r\\ntwo\\r\\n' > win.txt; git add -A; git commit -q -m i; printf 'three\\r\\n' >> win.txt".into(),
        "printf 'one\\ntwo\\n' > win.txt");
    a_filter_that_loses_something: Case::new(
        "git init -q -b main .; git config filter.up.clean 'tr a-z A-Z'; git config filter.up.smudge cat; say '*.up filter=up' > .gitattributes
            say 'lower case' > f.up; git add -A; git commit -q -m i".into(),
        "say agent > f.up");
    a_large_file: Case::new(
        committed("head -c 30000000 /dev/urandom > big.bin; head -c 3000000 /dev/urandom > ok.bin; git add ok.bin"),
        "head -c 1000 /dev/urandom > big.bin; rm ok.bin");
    in_the_middle_of_a_merge: Case::new(
        committed("git checkout -q -b other; say theirs > a.txt; say clean > merged.txt; git add -A; git commit -q -m theirs; git checkout -q main
            say ours > a.txt; git commit -qam ours; git merge other >/dev/null 2>&1 || true; say 'half resolved' >> a.txt"),
        "say 'agent resolved' > a.txt; git add -A");
    a_merge_given_up_afterwards: Case::new(
        committed(&format!("{CONFLICT}git merge other >/dev/null 2>&1 || true; say 'half resolved' >> a.txt")), "git merge --abort").moved();
    a_merge_started_afterwards: Case::new(committed(&format!("{CONFLICT}say wip > wip.txt")), "git merge other >/dev/null 2>&1 || true").moved();
    in_the_middle_of_a_rebase: Case::new(
        committed("git checkout -q -b topic; say topic > a.txt; git commit -qam topic; git checkout -q main; say base > a.txt; git commit -qam base
            git checkout -q topic; git rebase main >/dev/null 2>&1 || true; say 'half resolved' >> a.txt"),
        "say 'agent resolved' > a.txt; git add -A");
    a_folder_in_the_place_of_a_file: Case::new(
        committed("say 'a dirty' > a.txt"), "rm a.txt; mkdir a.txt; say inner > a.txt/inner.txt; say agent > b.txt");
    a_file_in_the_place_of_a_folder: Case::new(committed("say more > src/more.swift"), "rm -r src; say flat > src");
    a_rename_that_only_changes_capitals: Case::new(
        committed("say readme > Readme.md; git add Readme.md; git commit -q -m readme"), "git mv Readme.md README.md; say agent >> README.md");
    a_file_that_is_to_be_added: Case::new(committed("say planned > planned.txt; git add -N planned.txt"), "git add -A; say agent > planned.txt");
    a_split_index: Case::new(
        committed("git update-index --split-index; say 'a staged' > a.txt; git add a.txt; say more >> a.txt"),
        "git add -A; git update-index --no-split-index; rm -f .git/sharedindex.*; say agent > a.txt");
    an_index_in_the_fourth_format: Case::new(
        committed("git update-index --index-version 4; say 'a staged' > a.txt; git add a.txt; say more >> a.txt"), "git add -A; say agent > a.txt");
    a_file_that_git_is_told_to_skip: Case::new(committed("git update-index --skip-worktree a.txt; say 'local tweak' > a.txt"), "say agent > a.txt");
    a_file_that_git_takes_as_unchanged: Case::new(committed("git update-index --assume-unchanged a.txt; say 'local tweak' > a.txt"), "say agent > a.txt");
    ignored_files_in_a_folder_that_was_a_file: Case::new(
        committed("say '*.log' > .gitignore; git add -A; git commit -q -m ignore; say plain > data"),
        "rm data; mkdir data; say tracked > data/t.txt; say 'only copy' > data/run.log");
    an_agent_that_commits: Case::new(
        committed("say 'a staged' > a.txt; git add a.txt; say wip > wip.txt"), &format!("{AGENT}git add -A; git commit -q -m 'agent commit'")).moved();
    private_and_read_only_files: Case::new(
        committed("say key > id_key; chmod 600 id_key; say fixed > fixed.txt; chmod 444 fixed.txt"), "rm -f id_key fixed.txt");
    a_read_only_file_that_was_changed: Case::new(
        committed("chmod 444 a.txt; say fixed > fixed.txt; chmod 444 fixed.txt"),
        "chmod 644 a.txt fixed.txt; say agent > a.txt; say agent > fixed.txt; chmod 444 a.txt fixed.txt; say agent > new.txt; chmod 444 new.txt");
    a_sparse_checkout: Case::new(
        format!("{PRELUDE}mkdir docs; say d > docs/d.md; git add -A; git commit -q -m i; git sparse-checkout set src 2>/dev/null; say 'code dirty' > src/code.swift"),
        "say agent > src/code.swift; say n > src/new.swift");
    an_ignored_file_where_a_known_one_was: Case::new(
        committed("say 'config v1' > local.cfg"), "say 'local.cfg' > .gitignore; say 'secret written while ignored' > local.cfg");
    names_with_other_letters: Case::new(
        committed("for n in 'café.txt' 'cafe\u{301}-nfd.txt' '日本語.md' '🚀 launch.txt' 'with space.txt' '-dash.txt' \"it's [one].txt\" '#hash.txt' '%TEMP%.txt'; do say \"$n\" > \"./$n\"; done"),
        "rm -f ./*.txt ./*.md; say agent > '新しい.txt'");
    a_path_longer_than_windows_likes: Case::new(
        committed("d=$(printf 'folder-with-a-long-name-%.0s' 1 2 3 4); mkdir -p $d/$d/$d; say deep > $d/$d/$d/file.txt"),
        "d=$(printf 'folder-with-a-long-name-%.0s' 1 2 3 4); say agent > $d/$d/$d/file.txt; say more > $d/$d/$d/new.txt");
}

#[cfg(unix)]
cases! {
    links: Case::new(
        committed("ln -s a.txt link; ln -s src dirlink; ln -s missing dangling; ln -s b.txt swap"),
        "rm link dirlink dangling swap; say plain > link; mkdir dirlink; say f > dirlink/f; ln -s a.txt swap; ln -s nowhere fresh; rm b.txt; ln -s a.txt b.txt");
    names_that_only_linux_allows: Case::new(
        committed("for n in 'quote\"d.txt' $'tab\\tname.txt' $'new\\nline.txt' 'back\\slash.txt' '*glob?.txt' ':(top)magic.txt'; do say \"$n\" > \"./$n\"; done"),
        "rm -f ./*.txt; say agent > fresh.txt");
}
