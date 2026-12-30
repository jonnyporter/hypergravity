//! What can be checked, how a check runs, and that nothing it does reaches the files of a person.

mod common;

use common::Talk;
use serde_json::{json, Value};
use std::time::Duration;

const PROJECT: &str = "print '{\"scripts\":{\"test\":\"node check.js\",\"lint\":\"node lint.js\"}}' > package.json; print '34 passed in 0.12s' > result.txt
    print \"const said = require('fs').readFileSync('result.txt', 'utf8'); console.log(said); process.exit(said.includes('failed') ? 1 : 0)\" > check.js
    mkdir web; print '{\"scripts\":{\"lint\":\"x\"}}' > web/package.json; commit 'With checks'; copy work";

fn ask(talk: &Talk, verb: &str, folder: &str, more: Value) -> Value {
    let mut question = json!({"do": verb, "path": talk.path(folder)});
    question.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
    talk.ask(question)
}

fn ok(talk: &Talk, verb: &str, folder: &str, more: Value) -> Value {
    let answer = ask(talk, verb, folder, more);
    assert!(answer["error"].is_null(), "{verb}: {answer}");
    answer["ok"].clone()
}

fn run(talk: &Talk, folder: &str, command: &str) -> Value {
    ok(talk, "run_check", folder, json!({"command": command}))
}

fn column(list: &Value, name: &str) -> Vec<String> {
    list.as_array().unwrap().iter().map(|item| item[name].as_str().unwrap_or("").to_string()).collect()
}

fn found(talk: &Talk, folder: &str, name: &str) -> Vec<String> {
    column(&ok(talk, "checks", folder, json!({}))["checks"], name)
}

#[test]
fn finds_one_runs_it_for_exactly_these_files_and_says_so_in_the_facts() {
    let talk = Talk::new(PROJECT);
    let checks = ok(&talk, "checks", "work", json!({}))["checks"].clone();
    assert_eq!(column(&checks, "name"), ["npm test", "npm run lint", "npm run lint (web)"]);
    assert_eq!((column(&checks, "command"), column(&checks, "folder")), (vec!["npm test".into(), "npm run lint".into(), "npm run lint".into()], vec!["".into(), "".into(), "web".into()]));
    assert!(checks.as_array().unwrap().iter().all(|check| check["is_ours"] == false && check["last"].is_null() && check["is_current"].is_null()));
    let below = if cfg!(windows) { "work\\web" } else { "work/web" };
    assert_eq!(found(&talk, below, "name")[0], "npm run lint (web)");

    // The real program, which is a script on Windows.
    let check = checks[0]["id"].clone();
    let answer = ask(&talk, "run_check", "work", json!({"check": check}));
    let result = answer["ok"].clone();
    assert_eq!((&result["state"], &result["check"], &result["name"]), (&json!("passed"), &check, &json!("npm test")), "{result}");
    assert_eq!((&result["is_counted"], &result["passed"], &result["failed"], &result["skipped"]), (&json!(true), &json!(34), &json!(0), &json!(0)));
    assert!(result["reason"].is_null() && result["first_failure"].is_null() && result["where"] == "copy", "{result}");
    assert!(result["output"].as_str().unwrap().contains("34 passed in 0.12s\n"));
    assert!(result["started_at"].is_string() && result["ended_at"].is_string() && result["seconds"].is_number());
    let said = talk.said_to(answer["id"].as_i64().unwrap());
    assert_eq!((&said[0]["event"], &said[1]["event"], said.last().unwrap()["event"].is_null()), (&json!("started"), &json!("output"), true));

    let facts = ok(&talk, "facts", "work", json!({}));
    assert_eq!((&facts["tree"], column(&facts["results"], "check")), (&result["tree"], vec![check.as_str().unwrap().to_string()]));
    assert!(facts["results"][0]["state"] == "passed" && facts["results"][0]["output"].is_null());
    assert_eq!(ok(&talk, "checks", "work", json!({}))["checks"][0]["is_current"], true);

    // After a change nobody knows any more, and back at the old content the old result is true again.
    talk.sh_in("work", "print '1 failed, 33 passed in 0.12s' > result.txt");
    assert_eq!(ok(&talk, "facts", "work", json!({}))["results"], json!([]));
    let old = ok(&talk, "checks", "work", json!({}))["checks"][0].clone();
    assert!(old["is_current"] == false && old["last"]["id"] == result["id"] && old["last"]["output"] == result["output"], "{old}");
    let failed = ok(&talk, "run_check", "work", json!({"check": check}));
    assert!(failed["state"] == "failed" && failed["failed"] == 1, "{failed}");
    assert!(failed["first_failure"].as_str().unwrap().contains("1 failed, 33 passed"), "{failed}");
    talk.sh_in("work", "git checkout -q result.txt");
    assert_eq!(column(&ok(&talk, "facts", "work", json!({}))["results"], "id"), [result["id"].as_str().unwrap()]);
    // The main folder has the same content, but nobody ran anything there.
    assert_eq!(ok(&talk, "facts", "repo", json!({}))["results"], json!([]));
}

#[test]
fn one_that_a_person_wrote_and_one_that_is_not_there_any_more() {
    let talk = Talk::new(PROJECT);
    let saved = ok(&talk, "save_check", "work", json!({"name": "Smoke", "command": " echo $((40 + 2)) | sed 's/^/total /' ", "folder": "web"}));
    assert_eq!((&saved["name"], &saved["command"], &saved["folder"]), (&json!("Smoke"), &json!("echo $((40 + 2)) | sed 's/^/total /'"), &json!("web")));
    let id = saved["id"].clone();
    assert_eq!(found(&talk, "repo", "name"), ["Smoke", "npm test", "npm run lint", "npm run lint (web)"]);
    assert_eq!(ok(&talk, "run_check", "work", json!({"check": id}))["output"], "total 42\n");
    // The same as one that is found is that one, and is not kept twice.
    assert_eq!(ok(&talk, "save_check", "work", json!({"command": "npm test"}))["is_ours"], false);
    for folder in ["/etc", "../x", "C:/x", "..\\x"].iter().take(if cfg!(windows) { 4 } else { 2 }) {
        assert!(ask(&talk, "save_check", "work", json!({"command": "ls", "folder": folder}))["error"].is_string(), "{folder}");
    }

    ok(&talk, "forget_check", "work", json!({"check": id}));
    assert!(ask(&talk, "forget_check", "work", json!({"check": id}))["error"].is_string());
    assert!(ask(&talk, "run_check", "work", json!({"check": id}))["error"].is_string());
    let gone = ok(&talk, "run_check", "work", json!({"check": id, "name": "Smoke", "command": "echo still; exit 3", "folder": "web"}));
    assert_eq!((&gone["state"], &gone["check"], &gone["name"], &gone["first_failure"]), (&json!("failed"), &id, &json!("Smoke"), &json!("still")));
    assert_eq!(ok(&talk, "run_check", "work", json!({"command": "true", "folder": "nowhere"}))["reason"], "no_folder");
}

#[test]
fn rules_that_nobody_can_follow_here_are_refused() {
    let talk = Talk::new(PROJECT);
    let answer = ask(&talk, "run_check", "work", json!({"command": "print x > here", "sandbox": "(version 1)(allow default)"}));
    assert!(answer["error"].is_string() && !talk.base().join("work").join("here").exists(), "{answer}");
}

#[test]
fn stopped_by_a_question_and_by_the_end_of_the_helper() {
    let talk = Talk::new(PROJECT);
    let mark = talk.path("mark").replace('\\', "/");
    let start = || {
        let id = talk.send(json!({"do": "run_check", "path": talk.path("work"), "command": format!("echo runs; (sleep 3; echo x >> '{mark}') & sleep 60")}));
        assert!(talk.waits(60.0, || talk.said_to(id).iter().any(|line| line["event"] == "output")));
        id
    };
    let first = start();
    talk.send(json!({"id": first, "do": "cancel"}));
    assert_eq!(talk.answer(first)["ok"]["state"], "stopped");
    ok(&talk, "checks", "work", json!({}));
    let second = start();
    talk.close();
    assert_eq!(talk.said_to(second).last().unwrap()["ok"]["state"], "stopped");
    std::thread::sleep(Duration::from_millis(3500));
    assert!(!talk.base().join("mark").exists());
}

#[test]
fn a_lot_of_output_comes_in_few_parts_and_ends_with_the_end() {
    let talk = Talk::new(PROJECT);
    let answer = ask(&talk, "run_check", "work", json!({"command": "for i in {1..60000}; do echo \"line $i\"; done"}));
    let parts: Vec<String> = talk.said_to(answer["id"].as_i64().unwrap()).iter().filter(|line| line["event"] == "output").map(|line| line["text"].as_str().unwrap().to_string()).collect();
    assert!(parts.iter().all(|part| part.chars().count() <= 8000) && parts.last().unwrap().ends_with("line 60000\n"));
    assert!(parts.len() as f64 <= answer["ok"]["seconds"].as_f64().unwrap() * 6.0 + 5.0, "{} parts: {}", parts.len(), answer["ok"]["seconds"]);
    assert!(answer["ok"]["output"].as_str().unwrap().ends_with("line 60000\n"));
}

#[test]
fn scripts_of_a_package_with_the_program_its_lockfile_belongs_to() {
    let scripts = r#"print '{"scripts":{"dev":"vite","build":"vite build","lint":"eslint .","test":"vitest","typecheck":"tsc"}}' > package.json
        mkdir -p packages/web; print '{"scripts":{"test":"echo \"Error: no test specified\" && exit 1","build":"tsc"}}' > packages/web/package.json"#;
    let talk = Talk::new(scripts);
    for (lock, expected) in [
        ("package-lock.json", ["npm test", "npm run typecheck", "npm run lint", "npm run build"]),
        ("pnpm-lock.yaml", ["pnpm test", "pnpm run typecheck", "pnpm run lint", "pnpm run build"]),
        ("yarn.lock", ["yarn test", "yarn run typecheck", "yarn run lint", "yarn run build"]),
        ("bun.lock", ["bun run test", "bun run typecheck", "bun run lint", "bun run build"]),
    ] {
        talk.sh(&format!("rm -f *lock*; touch {lock}"));
        let last = format!("{} run build (packages/web)", expected[0].split(' ').next().unwrap());
        assert_eq!(found(&talk, "repo", "name"), expected.iter().map(|name| name.to_string()).chain([last]).collect::<Vec<_>>());
    }
}

#[test]
fn types_without_a_script_only_when_the_compiler_is_installed() {
    let talk = Talk::new("print node_modules > .gitignore; print '{}' > package.json; print '{}' > tsconfig.json; commit 'Types'");
    assert_eq!(found(&talk, "repo", "name"), [""; 0]);
    // Installed in the main folder is enough for a folder that was made for one piece of work.
    talk.sh("copy work; mkdir -p node_modules/.bin; touch node_modules/.bin/tsc");
    assert_eq!(found(&talk, "repo", "name"), ["tsc --noEmit"]);
    assert_eq!(found(&talk, "work", "name"), ["tsc --noEmit"]);
}

#[test]
fn python_with_and_without_an_environment() {
    let (bin, ending) = if cfg!(windows) { ("Scripts", ".exe") } else { ("bin", "") };
    let system = if cfg!(windows) { "python" } else { "python3" };
    let own = format!(".venv/{bin}/python");
    let install = |programs: &str| format!("mkdir -p .venv/{bin}; for p in {programs}; do touch .venv/{bin}/$p{ending}; done");
    for (script, expected) in [
        ("touch pyproject.toml; mkdir tests; touch tests/test_a.py".to_string(), vec![format!("{system} -m unittest discover -s tests")]),
        ("print '[tool.pytest.ini_options]' > pyproject.toml; mkdir tests".into(), vec![format!("{system} -m pytest")]),
        ("print pytest > pyproject.toml; mkdir tests; touch uv.lock".into(), vec!["uv run pytest".into()]),
        (format!("touch pyproject.toml; mkdir tests; {}", install("python pytest")), vec![format!("{own} -m pytest")]),
        (
            format!("print -l '[tool.ruff]' '[tool.mypy]' > pyproject.toml; touch test_a.py; {}", install("python ruff mypy")),
            vec![format!("{own} -m unittest"), format!("{own} -m mypy ."), format!("{own} -m ruff check")],
        ),
        ("touch requirements.txt manage.py".into(), vec![format!("{system} manage.py test")]),
        ("touch pyproject.toml".into(), vec![]),
    ] {
        let talk = Talk::new(&format!("print .venv > .gitignore; {script}"));
        assert_eq!(found(&talk, "repo", "command"), expected, "{script}");
    }
}

#[test]
fn other_languages_and_folders_further_down_but_not_in_installed_packages() {
    let wrapper = if cfg!(windows) { "gradlew.bat" } else { "gradlew" };
    let talk = Talk::new(&format!(
        "mkdir -p crates/core/src server app node_modules/x a/b/c/d/e desk; print node_modules > .gitignore
        print '[workspace]' > Cargo.toml; print '[package]' > crates/core/Cargo.toml; print 'module x' > server/go.mod; touch app/gradlew app/{wrapper} desk/Desk.sln
        print '{{\"scripts\":{{\"test\":\"x\"}}}}' > node_modules/x/package.json; cp node_modules/x/package.json a/b/c/d/e/; commit 'Many'"
    ));
    assert_eq!(found(&talk, "repo", "name"), ["cargo test --workspace", "./gradlew test (app)", "dotnet test (desk)", "go test ./... (server)"]);
}

#[test]
fn ignored_files_are_there_and_nothing_that_a_check_does_reaches_the_original() {
    let talk = Talk::new("print -l target/ cache/ '*.env' > .gitignore; mkdir src web; print 'code v1' > src/code.txt; print gone > gone.txt; print '#!/bin/sh' > tool.sh; print 'echo tool' >> tool.sh; runnable tool.sh; commit initial");
    talk.sh("mkdir -p cache/deep; print cached > cache/deep/x; print secret > local.env; print open >> hello.txt; print new > new.txt; rm gone.txt");
    let state = "git status --porcelain; git rev-parse HEAD; git count-objects; git ls-files -s; find . -path ./.git -prune -o -type f -exec stat -c '%n %Y %s' {} + | sort";
    let before = talk.sh(state);
    let command = "cat cache/deep/x local.env hello.txt new.txt && ./tool.sh && test ! -e gone.txt && git status --porcelain | sort
        git log --format=%s -1; git branch --show-current; pwd
        for file in cache/deep/x hello.txt src/code.txt; do echo hacked > $file; done; rm -rf web .git; echo done";
    let result = run(&talk, "repo", command);
    let expected = "cached\nsecret\nhello\nopen\nnew\ntool\n D gone.txt\n M hello.txt\n?? new.txt\ninitial\nmain\n.\ndone\n";
    assert_eq!((&result["output"], &result["state"], &result["where"]), (&json!(expected), &json!("passed"), &json!("copy")), "{result}");
    assert_eq!(talk.sh(state), before);
    assert_eq!(ok(&talk, "facts", "repo", json!({}))["tree"], result["tree"]);
}

#[test]
fn with_packages_of_its_own_it_runs_in_the_folder_and_says_so() {
    let talk = Talk::new("print node_modules > .gitignore; print '{}' > package.json; commit 'A package'; mkdir -p node_modules/tool; print installed > node_modules/tool/index.js");
    let result = run(&talk, "repo", "cat node_modules/tool/index.js");
    let place = if result["where"] == "copy" { "copy" } else { "folder" };
    assert_eq!((&result["state"], &result["output"], &result["where"]), (&json!("passed"), &json!("installed\n"), &json!(place)));
    if place == "folder" {
        // Files that somebody changed in the meantime: this is the result of nothing in particular.
        assert_eq!(run(&talk, "repo", "echo more >> hello.txt")["state"], "old");
        assert_eq!(run(&talk, "repo", "echo x > left-behind.txt")["state"], "passed");
    }
}

#[test]
fn a_folder_without_packages_gets_those_of_the_main_folder() {
    let talk = Talk::new("print -l node_modules .env > .gitignore; mkdir web; print '{}' > web/package.json; commit 'A package'; copy work
        mkdir -p web/node_modules/tool web/node_modules/@team/kit; print installed > web/node_modules/tool/index.js; print kit > web/node_modules/@team/kit/x; print secret > .env");
    let result = run(&talk, "work", "cat web/node_modules/tool/index.js web/node_modules/@team/kit/x; test ! -e .env && git status --porcelain && git branch --show-current");
    assert_eq!((&result["output"], &result["state"], &result["where"]), (&json!("installed\nkit\nwork\n"), &json!("passed"), &json!("copy")), "{result}");
    assert_eq!(talk.sh("ls -A ../work/web; cat web/node_modules/tool/index.js"), "package.json\ninstalled");
}

#[test]
fn files_of_a_submodule_are_there() {
    let talk = Talk::new(
        "mkdir ../lib; (cd ../lib; git init -q -b main .; print lib > lib.txt; git add -A; git commit -q -m l)
        git -c protocol.file.allow=always submodule add -q ../lib vendored/lib; git commit -q -m sub",
    );
    assert_eq!(run(&talk, "repo", "cat vendored/lib/lib.txt")["output"], "lib\n");
}

#[test]
fn thousands_of_new_files_are_there_too_and_in_no_mark() {
    let talk = Talk::new("mkdir out; for i in {1..700}; do print $i > out/$i.txt; done; print open > open.txt");
    let result = run(&talk, "repo", "ls out | wc -l; cat open.txt");
    assert_eq!(result["output"].as_str().unwrap().split_whitespace().collect::<Vec<_>>(), ["700", "open"]);
    let facts = ok(&talk, "facts", "repo", json!({}));
    assert_eq!((&facts["tree"], &facts["left_out"]["files"], &facts["results"][0]["state"]), (&result["tree"], &json!(700), &json!("passed")));
}

#[test]
fn a_repository_without_a_commit_and_one_with_the_line_ends_of_windows() {
    let talk = Talk::new("mkdir ../fresh; cd ../fresh; git init -q -b main .; print first > a.txt");
    assert_eq!(run(&talk, "fresh", "cat a.txt; git branch --show-current")["output"], "first\nmain\n");
    talk.sh("git config core.autocrlf true; copy ends; printf 'hello\\r\\nmore\\r\\n' > ../ends/hello.txt");
    let result = run(&talk, "ends", "git status --porcelain; for file in hello.txt numbers.txt; do echo $(tr -cd '\\r' < $file | wc -c); done");
    assert_eq!(result["output"], " M hello.txt\n2\n7\n");
}

#[test]
fn what_the_tests_said_and_in_a_folder_further_down() {
    let talk = Talk::new("mkdir web; print x > web/x; commit 'Web'");
    let command = "cat x; echo 'FAILED test_a.py::test_b - assert 4 == 3'; echo \"$PWD/x.py:3\"; echo '1 failed, 34 passed in 0.1s'; exit 1";
    let failed = ok(&talk, "run_check", "repo", json!({"command": command, "folder": "web"}));
    assert_eq!((&failed["state"], &failed["passed"], &failed["failed"]), (&json!("failed"), &json!(34), &json!(1)));
    assert_eq!(failed["first_failure"], "test_a.py::test_b\nassert 4 == 3");
    assert!(failed["output"].as_str().unwrap().contains("\nweb/x.py:3\n"), "{failed}");
    let passed = run(&talk, "repo", "echo '35 passed in 0.1s'");
    assert_eq!((&passed["state"], &passed["passed"], &passed["first_failure"]), (&json!("passed"), &json!(35), &Value::Null));
    // The exit code of the tests got lost on the way.
    assert_eq!(run(&talk, "repo", "echo '1 failed, 34 passed in 0.1s'; echo")["state"], "failed");
    // The newest result of each, and only for exactly this content.
    run(&talk, "repo", "echo '35 passed in 0.1s'");
    assert_eq!(ok(&talk, "facts", "repo", json!({}))["results"].as_array().unwrap().len(), 3);
    talk.sh("print more > a.txt");
    run(&talk, "repo", "true");
    assert_eq!(ok(&talk, "facts", "repo", json!({}))["results"].as_array().unwrap().len(), 1);
}

#[test]
fn a_check_ends_when_its_command_ends_and_takes_what_it_started_with_it() {
    let talk = Talk::new("");
    let mark = talk.path("mark").replace('\\', "/");
    let start = std::time::Instant::now();
    let result = run(&talk, "repo", &format!("(sleep 8; echo x > '{mark}') & echo fine"));
    assert_eq!((&result["state"], &result["output"]), (&json!("passed"), &json!("fine\n")));
    assert!(start.elapsed() < Duration::from_secs(7), "{:?}", start.elapsed());
    std::thread::sleep(Duration::from_secs(8));
    assert!(!talk.base().join("mark").exists());
}

#[test]
fn signs_of_every_country_arrive_as_they_are() {
    let talk = Talk::new("print 'grüße 日本語 🚀' > 'ü.txt'; commit 'Signs'");
    assert_eq!(run(&talk, "repo", "cat ü.txt; echo 'ñ — „so“'")["output"], "grüße 日本語 🚀\nñ — „so“\n");
}
