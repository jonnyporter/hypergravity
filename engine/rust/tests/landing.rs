//! Whole histories, and what the program says about the work in them.

mod common;

use common::Talk;
use serde_json::{json, Value};
use std::collections::BTreeSet;

#[test]
fn the_helper_talks_to_the_program() {
    let talk = Talk::new("copy first; (cd ../first; print mine > mine.txt; print it > tool; runnable tool; commit Mine)");
    assert_eq!(talk.sh_in("first", "git ls-tree HEAD tool | cut -c1-6; git log --format=%s"), "100755\nMine\nStart");
    let start = talk.sh("git rev-parse HEAD");
    let answer = talk.ask(json!({"do": "touched", "path": talk.path("first"), "from": start, "since": 0}));
    assert_eq!(answer["ok"]["committed"], json!(["mine.txt", "tool"]), "{answer}");
    assert!(talk.try_sh("repo", "false; true").is_err());
    let unknown = talk.ask(json!({"do": "nonsense"}));
    assert_eq!(unknown["error"], "Nobody here knows “nonsense”.");
    assert!(talk.close());
}

const ROOT: &str = "git rev-list --max-parents=0 HEAD";

fn asked(talk: &Talk, question: Value) -> Value {
    let answer = talk.ask(question);
    assert!(answer["ok"].is_object(), "{answer}");
    answer["ok"].clone()
}

/// What the copy `first` has, since a commit that the script finds.
fn facts(talk: &Talk, start: &str) -> Value {
    asked(talk, json!({"do": "facts", "path": talk.path("first"), "target": "main", "from": talk.sh(start)}))
}

/// The same as a part of the project, with all that was lost.
fn piece(talk: &Talk, start: &str) -> Value {
    let name = format!("worktree:{}", talk.path("first"));
    asked(talk, json!({"do": "piece", "path": talk.path("repo"), "piece": name, "target": "main", "from": talk.sh(start)}))
}

fn items(value: &Value) -> &[Value] {
    value.as_array().map_or(&[], Vec::as_slice)
}

fn all<'a>(value: &'a Value, name: &str) -> Vec<&'a str> {
    items(value).iter().filter_map(|item| item[name].as_str()).collect()
}

fn lost_lines(detail: &Value) -> Vec<&str> {
    items(&detail["lost"]).iter().flat_map(|item| items(&item["lines"])).filter_map(Value::as_str).collect()
}

#[test]
fn a_later_fast_forward_does_not_give_a_copy_the_files_it_took_from_main() {
    let talk = Talk::new(
        r#"
copy first; copy second
print other > other.txt; commit Other
(cd ../first; print mine > mine.txt; commit Mine; git merge -q --no-edit main)
git merge -q --no-ff --no-edit first
(cd ../second; print second > second.txt; commit Second; git merge -q --no-edit main)
git merge -q --ff-only second
"#,
    );
    assert_eq!(all(&facts(&talk, ROOT)["files"], "path"), ["mine.txt"]);
}

#[test]
fn taking_in_edits_to_a_shared_file_preserves_the_count_of_a_new_file() {
    let talk = Talk::new(
        r#"
copy first
print other >> numbers.txt; commit Other
(cd ../first; print mine > mine.txt; sed -i '1s/one/first/' numbers.txt; commit Mine; git merge -q --no-edit main)
git merge -q --no-ff --no-edit first
git revert -m 1 --no-edit HEAD
"#,
    );
    let facts = facts(&talk, ROOT);
    assert_eq!(facts["landed"]["lines"], 2, "{facts}");
    let mine = items(&facts["files"]).iter().find(|file| file["path"] == "mine.txt");
    assert_eq!(mine.map(|file| &file["added"]), Some(&json!(1)), "{facts}");
}

#[test]
fn an_open_permission_change_is_separate_from_a_known_revert() {
    let talk = Talk::new(
        r#"
copy first
(cd ../first; print mine > mine.txt; commit Mine)
git merge -q --squash first; commit All
git revert --no-edit HEAD
print other > mine.txt; runnable mine.txt; commit Other
"#,
    );
    assert_eq!(all(&piece(&talk, ROOT)["lost"], "kind"), ["newFile"]);
}

#[test]
fn a_revert_counts_a_moved_line_only_in_the_range_that_contained_the_move() {
    let talk = Talk::new(
        r#"
print -l hello anchor > hello.txt; commit Anchor
copy first
print other >> hello.txt; commit Other
(cd ../first; sed -i '1s/hello/mine/' hello.txt; print -l one three two four five six seven > numbers.txt; commit Mine; git merge -q --no-edit main)
git merge -q --no-ff --no-edit first
git revert -m 1 --no-edit HEAD
"#,
    );
    let detail = piece(&talk, ROOT);
    let numbers = items(&detail["lost"]).iter().filter(|item| item["path"] == "numbers.txt");
    assert_eq!(numbers.flat_map(|item| items(&item["lines"])).count(), 1, "{detail}");
}

#[test]
fn keeping_a_file_deleted_on_main_counts_the_lines_written_before_the_merge() {
    let talk = Talk::new(
        r#"
copy first
git rm -q hello.txt; commit Delete
(cd ../first; print -l first second third > hello.txt; commit Mine; git merge -q --no-edit main || commit Keep)
git merge -q --no-ff --no-edit first
git revert -m 1 --no-edit HEAD
"#,
    );
    let facts = facts(&talk, ROOT);
    assert_eq!((&facts["landed"]["lines"], &facts["landed"]["missing"]), (&json!(3), &json!(3)), "{facts}");
    assert_eq!(facts["files"][0]["added"], 3, "{facts}");
}

#[test]
fn keeping_a_dedent_over_a_change_of_quotes_does_not_lose_the_line() {
    let talk = Talk::new(
        r#"
print -l 'count = total' 'before' 'if ready:' '    record("the message")' 'finish()' > hello.txt; commit Start
copy first
print -l 'count=total' 'before' 'if ready:' "    record('the message')" 'finish()' > hello.txt; commit Quotes
(cd ../first; print -l 'count = total' 'before' 'prepare()' 'record("the message")' 'finish()' > hello.txt; commit Dedent
 git merge -q --no-edit main || { git checkout --ours hello.txt; sed -i 's/ = /=/' hello.txt; commit Keep; })
git merge -q --ff-only first
"#,
    );
    let facts = facts(&talk, "git rev-parse HEAD^1^");
    assert_eq!((&facts["landed"]["state"], &facts["landed"]["missing"]), (&json!("arrived"), &json!(0)), "{facts}");
    assert_eq!(facts["added"], 2, "{facts}");
}

#[test]
fn reverting_the_name_chosen_from_main_does_not_lose_a_rejected_name() {
    let talk = Talk::new(
        r#"
copy first
git mv numbers.txt theirs; commit Rename
(cd ../first; git mv numbers.txt mine; print eight >> mine; commit Mine
 git merge -q --no-edit main || { mv mine theirs; commit Keep; })
git merge -q --ff-only first
git revert --no-edit HEAD^2
"#,
    );
    let facts = facts(&talk, "git rev-parse HEAD~2^");
    assert_eq!(all(&facts["files"], "path"), ["theirs"]);
    assert_eq!(facts["landed"]["missing"], 0, "{facts}");
}

#[test]
fn a_later_permission_change_cannot_be_the_source_of_an_earlier_replacement() {
    let talk = Talk::new(
        r#"
copy first
(cd ../first; print original >> numbers.txt; commit Original)
git merge -q --ff-only first
sed -i 's/original/replacement/' numbers.txt; commit Replace
copy later
(cd ../later; runnable numbers.txt; commit Executable)
"#,
    );
    let landed = &facts(&talk, "git rev-parse first^")["landed"];
    assert_eq!((&landed["state"], &landed["changed"], &landed["missing"]), (&json!("arrived"), &json!(1), &json!(0)), "{landed}");
}

#[test]
fn moving_additions_while_taking_in_main_keeps_the_separate_deletion() {
    let talk = Talk::new(
        r#"
print -l prefix '    return route(total)' 'return total(cache)' '    return page(route)' '        user.index(page)' suffix > numbers.txt; commit Start
copy first; copy other
print -l prefix '    return route(total)' '        price' '    return total(cache)' '    return page(route)' article suffix > numbers.txt; commit Main
(cd ../first
 print -l prefix '        cache.price(token)' '    return route(total)' else: 'return total(cache)' '    return cache(limit)' '        user.index(page)' suffix > numbers.txt
 commit Mine
 git merge -q --no-edit main || {
   print -l prefix '    return route(total)' '        price' '    return total(cache)' article '        cache.price(token)' else: '    return cache(limit)' suffix > numbers.txt
   commit Combine
 })
git merge -q --ff-only first
(cd ../other; print more >> hello.txt; commit Other)
git merge -q --no-ff --no-commit other
git checkout other -- numbers.txt; commit Merge
"#,
    );
    let facts = facts(&talk, "git rev-parse other^");
    assert_eq!((&facts["added"], &facts["removed"]), (&json!(3), &json!(1)), "{facts}");
}

#[test]
fn a_fast_forward_keeps_the_revert_on_main_when_both_sides_removed_the_same_line() {
    let talk = Talk::new(
        r#"
copy first
(cd ../first; print 'cache.clear(contents)' >> numbers.txt; commit Mine)
git merge -q --no-ff --no-edit first
copy second
git revert -m 1 --no-edit HEAD
(cd ../second; sed -i '$d' numbers.txt; print second > other; commit Other; git merge -q --no-edit main)
git merge -q --ff-only second
"#,
    );
    assert_eq!(lost_lines(&piece(&talk, ROOT)), ["cache.clear(contents)"]);
}

#[test]
fn a_revert_that_a_merge_brought_in_is_found_for_files_without_lines_names_and_permissions_as_well() {
    let talk = Talk::new(
        r#"
seq 1 40 > old; print run > tool; commit Base
copy first
(cd ../first; printf 'a\0b' > picture; git mv old new; runnable tool; commit Mine)
git merge -q --squash first; commit Landed
copy second
git revert --no-edit HEAD
(cd ../second; print second > other; commit Other; git merge -q --no-edit main)
git merge -q --ff-only second
"#,
    );
    let detail = piece(&talk, "git rev-parse first^");
    assert_eq!(BTreeSet::from_iter(all(&detail["lost"], "path")), BTreeSet::from(["picture", "new", "tool"]));
}

#[test]
fn keeping_the_text_of_main_under_the_new_name_of_the_copy_still_drops_the_line_of_the_copy() {
    let talk = Talk::new(
        r##"
for i in {1..40}; do print "original line $i"; done > old; commit Base
copy first
(cd ../first; git mv old new
 awk 'NR==4{print "kept edit"} NR==18{print "another omission"} NR==22{print "# total missing result"} NR!=6' new > tmp
 mv tmp new; commit Mine)
sed -i '22,23c\
page = cache(contents)
25a\
return result(value, limit)
' old; commit Other
git merge --no-ff --no-commit first || true
git show HEAD:old | awk 'NR==4{print "kept edit"} NR!=6' > new; commit Merge
"##,
    );
    let detail = piece(&talk, "git rev-parse first^");
    assert!(lost_lines(&detail).contains(&"# total missing result"), "{detail}");
}

#[test]
fn an_empty_file_that_a_merge_left_out_is_named_although_the_target_has_other_empty_files() {
    let talk = Talk::new(
        r#"
seq 1 40 > old; : > was; commit Base
copy first
(cd ../first; : > empty; git mv was is; print mine > mine; commit Mine)
: > other; commit Other
git merge -q --no-ff --no-commit first; git rm -q -f empty is; : > was; commit Merge
"#,
    );
    let detail = piece(&talk, "git rev-parse first^");
    assert_eq!(detail["state"], "lost", "{detail}");
    assert_eq!(BTreeSet::from_iter(all(&detail["lost"], "path")), BTreeSet::from(["empty", "is", "was"]));
}

#[test]
fn lines_that_were_taken_back_under_a_name_that_the_file_had_only_for_a_while_are_named() {
    let talk = Talk::new(
        r#"
for i in {1..40}; do print "original line $i"; done > old; commit Base
copy first; copy second
(cd ../first; sed -i '20s/$/ and what the copy wrote/' old; commit Mine)
(cd ../second; git mv old middle; commit Rename)
git merge -q --squash first; commit Landed
(cd ../second; git merge -q --no-edit main)
git merge -q --ff-only second
git revert --no-edit HEAD^2
git mv middle new; commit Again
"#,
    );
    assert_eq!(lost_lines(&piece(&talk, "git rev-parse first^")), ["original line 20 and what the copy wrote"]);
}

#[test]
fn lines_that_a_merge_gave_up_for_a_file_without_text_are_not_said_to_be_there() {
    for (size, state, lost) in [(400, "lost", vec!["same"]), (500, "unclear", vec![])] {
        let talk = Talk::new(&format!(
            r#"
print base > old; commit Base
copy first; copy second
(cd ../first; print 'what the first copy wrote' > same; commit Mine)
(cd ../second; head -c 400 /dev/zero > same; commit Theirs)
git merge -q --no-ff --no-edit first
git merge -q --no-ff --no-commit second || true
head -c {size} /dev/zero > same; commit Merge
"#
        ));
        let detail = piece(&talk, "git rev-parse first^");
        assert_eq!(detail["state"], state, "{detail}");
        assert_eq!(all(&detail["lost"], "path"), lost);
    }
}

#[test]
fn lines_that_were_taken_back_are_there_again_when_a_merge_brought_them_under_another_name() {
    let talk = Talk::new(
        r#"
seq 1 30 > code; commit Base
copy first
(cd ../first; sed -i '4s/.*/mine/' code; commit Mine)
git merge -q --no-ff --no-edit first
copy second
(cd ../second; git mv code other; sed -i '20s/.*/theirs/' other; commit Theirs)
git revert --no-edit -m 1 HEAD
git merge -q --no-ff --no-commit second
git checkout -q second -- other; git commit -q -m 'Merge second'
"#,
    );
    let detail = piece(&talk, "git rev-parse first^");
    assert_eq!(detail["state"], "arrived", "{detail}");
    assert_eq!(items(&detail["lost"]).len(), 0);
}

#[test]
fn a_line_is_not_lost_when_the_target_takes_back_the_same_words_that_somebody_else_wrote_elsewhere() {
    let talk = Talk::new(
        r#"
seq 1 30 > code; commit Base
copy first; copy second
(cd ../first; sed -i '4s/.*/import os/' code; commit Mine)
(cd ../second; sed -i '20s/.*/import os/' code; commit Theirs)
git merge -q --no-ff --no-edit second
(cd ../first; git merge -q --no-edit main)
git merge -q --no-ff --no-edit first
git revert --no-edit -m 1 HEAD~1
"#,
    );
    let detail = piece(&talk, "git rev-parse first^1^");
    assert_eq!(detail["state"], "arrived", "{detail}");
    assert_eq!(items(&detail["lost"]).len(), 0);
}

#[test]
fn a_squashed_line_survives_formatting_and_new_neighbours_on_both_sides() {
    let talk = Talk::new(
        r#"
copy first
(cd ../first; sed -i '3a\
    cache = token(currentUser)
' numbers.txt; print -l alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima >> hello.txt; commit Mine)
git merge -q --squash first; commit All
sed -i 's/ = /=/' numbers.txt; commit Format
sed -i '4i\
prepare()
4a\
finish()
' numbers.txt; commit More
"#,
    );
    let facts = asked(&talk, json!({"do": "facts", "path": talk.path("first"), "target": "main"}));
    assert_eq!((&facts["landed"]["state"], &facts["landed"]["missing"]), (&json!("arrived"), &json!(0)), "{facts}");
}

/// Git finds a conflict here without any file in it that is not merged.
fn directory_move() -> Talk {
    Talk::new(
        r#"
mkdir lib; git mv numbers.txt lib/; commit Library
copy first
git mv lib/numbers.txt numbers.txt; commit Back
(cd ../first; git mv hello.txt lib/; commit Hello)
"#,
    )
}

#[test]
fn a_directory_move_can_need_a_choice() {
    let talk = directory_move();
    let detail = asked(&talk, json!({"do": "clash", "path": talk.path("first"), "other": "main"}));
    assert_eq!(detail["whole_files"], json!(["hello.txt", "lib/hello.txt"]), "{detail}");
}

#[test]
fn a_directory_move_that_needs_a_choice_is_in_the_facts() {
    let talk = directory_move();
    let facts = asked(&talk, json!({"do": "facts", "path": talk.path("first"), "target": "main"}));
    assert_eq!(facts["clash"], json!(["hello.txt", "lib/hello.txt"]), "{facts}");
}
