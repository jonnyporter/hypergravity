//! Histories that went wrong once. `tests/landing.rs` asks the whole program about them.

use super::*;

fn numbered(name: &str, count: usize) -> Vec<String> {
    (1..=count).map(|n| format!("{name}{n}")).collect()
}

/// With some lines in other words.
fn with(lines: &[String], changes: &[(usize, &str)]) -> String {
    let mut lines = lines.to_vec();
    changes.iter().for_each(|(number, text)| lines[number - 1] = text.to_string());
    super::lines(lines)
}

#[test]
fn the_text_of_main_under_the_new_name_of_the_work() {
    let old = numbered("original line ", 40);
    let build = |old: &[String], added: &[(usize, &str)], gone: usize| {
        let mut text = Vec::new();
        for (index, line) in old.iter().enumerate() {
            text.extend(added.iter().filter(|(number, _)| *number == index + 1).map(|(_, text)| text.to_string()));
            text.extend((index + 1 != gone).then(|| line.clone()));
        }
        text
    };
    let work = build(&old, &[(4, "kept edit"), (18, "another omission"), (22, "# total missing result")], 6);
    let mut main = old.clone();
    main.splice(21..25, ["page = cache(contents)", &old[23], &old[24], "return result(value, limit)"].map(String::from));
    let merged = build(&main, &[(4, "kept edit")], 6);
    let made = Past::new()
        .commit("Base", &[], vec![put("old", &lines(&old))])
        .commit("Mine", &["Base"], vec![Change::Gone("old"), put("new", &lines(&work))])
        .commit("Other", &["Base"], vec![put("old", &lines(&main))])
        .commit("Merge", &["Other", "Mine"], vec![Change::Gone("old"), put("new", &lines(&merged))])
        .made();
    let finding = made.dropped(("Base", "Mine"), "new", &["+another omission", "+# total missing result"], "Merge");
    let told = made.look(&mut made.facts(vec![made.stretch("Base", "Mine")], "Merge", vec![finding]));
    let reason = "Merge: Merge Merge \"Merge\" brought this work in but left this part out.";
    assert_eq!(told, ("lost 2 0 by Merge".into(), vec![format!("new Text Missing 2 [another omission|# total missing result] {reason}")]));
}

#[test]
fn additions_that_moved_while_main_was_taken_in() {
    let start = "prefix\n    return route(total)\nreturn total(cache)\n    return page(route)\n        user.index(page)\nsuffix\n";
    let main = "prefix\n    return route(total)\n        price\n    return total(cache)\n    return page(route)\narticle\nsuffix\n";
    let mine = "prefix\n        cache.price(token)\n    return route(total)\nelse:\nreturn total(cache)\n    return cache(limit)\n        user.index(page)\nsuffix\n";
    let both = "prefix\n    return route(total)\n        price\n    return total(cache)\narticle\n        cache.price(token)\nelse:\n    return cache(limit)\nsuffix\n";
    let made = Past::new()
        .commit("Start", &[], vec![put("numbers.txt", start)])
        .commit("Main", &["Start"], vec![put("numbers.txt", main)])
        .commit("Mine", &["Start"], vec![put("numbers.txt", mine)])
        .commit("Combine", &["Mine", "Main"], vec![put("numbers.txt", both)])
        .commit("Other", &["Start"], vec![put("hello.txt", "more\n")])
        .commit("Merge", &["Combine", "Other"], vec![put("numbers.txt", start), put("hello.txt", "more\n")])
        .made();
    let words = "return page(route)|cache.price(token)|else:|return cache(limit)";
    // Whether the first look found it or not, it is told once.
    let known = made.finding(("Main", "Combine"), "numbers.txt", &[]);
    let known = made.by(known, LandedStatus::Missing, "Merge", "Merge {} dropped these lines. The merged branch never had them.");
    let told = made.look(&mut made.facts(vec![made.stretch("Main", "Combine")], "Merge", vec![known]));
    let reason = "Merge: Merge Merge \"Merge\" dropped these lines. The merged branch never had them.";
    assert_eq!(told, ("lost 4 0 by Merge".into(), vec![format!("numbers.txt Text Missing 4 [{words}] {reason}")]));
}

#[test]
fn lines_that_a_merge_gave_up_for_a_file_without_text() {
    let past = |merged: usize| {
        Past::new()
            .commit("Base", &[], vec![put("old", "base\n")])
            .commit("Mine", &["Base"], vec![put("same", "what the first copy wrote\n")])
            .commit("Theirs", &["Base"], vec![bytes("same", &[0; 400])])
            .commit("Merge first", &["Base", "Mine"], vec![put("same", "what the first copy wrote\n")])
            .commit("Merge", &["Merge first", "Theirs"], vec![bytes("same", &vec![0; merged])])
            .made()
    };
    for (size, status, state) in [(400, LandedStatus::Missing, "lost 1 0 by Merge"), (500, LandedStatus::Unclear, "unclear 0 0 by ")] {
        let made = past(size);
        let finding = made.by(made.finding(("Base", "Mine"), "same", &[]), status, "Merge", "Merge {} did it.");
        let told = made.look(&mut made.facts(vec![made.stretch("Base", "Mine")], "Merge", vec![finding]));
        assert_eq!((told.0.as_str(), told.1.len()), (state, 1));
    }
}

#[test]
fn lines_that_are_there_again_under_another_name() {
    let base = numbered("", 30);
    let mine = with(&base, &[(4, "mine")]);
    let theirs = with(&base, &[(4, "mine"), (20, "theirs")]);
    let made = Past::new()
        .commit("Base", &[], vec![put("code", &lines(&base))])
        .commit("Mine", &["Base"], vec![put("code", &mine)])
        .commit("Merge first", &["Base", "Mine"], vec![put("code", &mine)])
        .commit("Theirs", &["Merge first"], vec![Change::Gone("code"), put("other", &theirs)])
        .commit("Revert first", &["Merge first"], vec![put("code", &lines(&base))])
        .commit("Merge second", &["Revert first", "Theirs"], vec![Change::Gone("code"), put("other", &theirs)])
        .made();
    let told = made.look(&mut made.facts(vec![made.stretch("Base", "Mine")], "Merge second", vec![]));
    assert_eq!(told, ("arrived 0 0 by ".into(), vec![]));
}

#[test]
fn the_same_words_that_somebody_else_wrote_elsewhere() {
    let base = numbered("", 30);
    let (mine, theirs) = (with(&base, &[(4, "import os")]), with(&base, &[(20, "import os")]));
    let both = with(&base, &[(4, "import os"), (20, "import os")]);
    let made = Past::new()
        .commit("Base", &[], vec![put("code", &lines(&base))])
        .commit("Mine", &["Base"], vec![put("code", &mine)])
        .commit("Theirs", &["Base"], vec![put("code", &theirs)])
        .commit("Merge second", &["Base", "Theirs"], vec![put("code", &theirs)])
        .commit("Take in", &["Mine", "Merge second"], vec![put("code", &both)])
        .commit("Merge first", &["Merge second", "Take in"], vec![put("code", &both)])
        .commit("Revert second", &["Merge first"], vec![put("code", &mine)])
        .made();
    for stretch in [made.stretch("Merge second", "Take in"), made.stretch("Base", "Mine")] {
        assert_eq!(made.look(&mut made.facts(vec![stretch], "Revert second", vec![])), ("arrived 0 0 by ".into(), vec![]));
    }
}
