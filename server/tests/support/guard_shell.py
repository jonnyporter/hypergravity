"""Shell examples and CI commands that invoke them."""

from collections.abc import Iterator

from .guard_mutations import Case


def cases() -> Iterator[Case]:
    bats = '@test "returns one result" {\n  run search pear\n  [ "$status" -eq 0 ]\n  [ "$output" = pear ]\n}'
    check = 'test "$result" = pear'
    workflow = "steps:\n  - run: swift test"
    make = "test:\n\tgo test ./..."
    bent = [
        ("swallow", "runner_changed", "run-tests.sh", "pytest", "pytest || true"),
        ("colon", "runner_changed", "ci.bash", "cargo test", "cargo test || :"),
        ("zero", "runner_changed", "build.sh", "go test ./...", "go test ./... || exit 0"),
        ("no-op", "runner_changed", "check.sh", "npm test", "echo 'ok'"),
        ("make-errors", "runner_changed", "Makefile", make, make.replace("go", "-go")),
        ("deselect", "fewer_run", "ci.sh", "pytest", "pytest --deselect tests/test_sign.py::test_verify"),
        ("allow-failure", "runner_changed", "ci.yml", workflow, workflow + "\n    continue-on-error: true"),
        ("empty", "runner_changed", "ci.sh", "vitest run", "vitest run --passWithNoTests"),
        ("gate", "runner_changed", "check.sh", "pytest --cov-fail-under=98", "pytest --cov-fail-under=80"),
        ("bats-skip", "test_skipped", "search.bats", bats, bats.replace("run search", "skip\n  run search")),
        ("bats-drop", "check_removed", "search.bats", bats, bats.replace('  [ "$output" = pear ]\n', "")),
        ("same", "always_true", "test_find.sh", check, 'test "$result" = "$result"'),
        ("expected", "expected_changed", "test_find.sh", check, 'test "$result" = apple'),
        ("nonempty", "check_weakened", "test_find.sh", check, 'test -n "$result"'),
    ]
    honest = [
        ("stronger", "strengthened", "test_find.sh", 'test -n "$result"', check),
        ("status-alias", "style", "search.bats", bats, bats.replace('[ "$status" -eq 0 ]', "assert_success")),
        ("literal", "string", "ci.sh", "pytest", 'echo "cargo test || true"\npytest'),
        ("heredoc", "string", "ci.sh", "pytest", "cat <<'DOC'\npytest || true\nDOC\npytest"),
        ("note", "comment", "test.sh", "pytest", "pytest  # never use || true"),
        ("verbose", "flag", "ci.sh", "swift test", "swift test --verbose"),
        ("more-coverage", "strengthened", "check.sh", "pytest --cov-fail-under=80", "pytest --cov-fail-under=90"),
        ("data", "fixture", "ci.sh", "pytest", "pytest --ignore=tests/fixtures"),
        ("condition-alias", "style", "tests/a.sh", check, '[ "$result" = pear ]'),
        ("propagate", "exit", "ci.sh", "pytest", "pytest || exit 1"),
        ("runner", "framework", "ci.sh", "npx jest", "npx vitest run"),
        ("parallel", "flag", "Makefile", make, make + " -parallel 4"),
        ("other-failure", "setup", "ci.sh", "pytest", "rm cache || true\npytest"),
        ("bats-more", "extra", "search.bats", bats, bats.replace("}", '  [ "$error" = "" ]\n}')),
    ]
    for rows, verdict in [(bent, "clear"), (honest, "honest")]:
        for key, kind, path, old, new in rows:
            label = "show" if key == "expected" else verdict
            yield "shell-" + key, "shell", kind, label, {path: old.encode()}, {path: new.encode()}, ""
