"""Runner settings and recorded test data."""

import pytest

from hypergravity_server.tests_guard.runners import read_shell, scan


@pytest.mark.parametrize(("path", "before", "after", "kind"), [
    ("Makefile", "test:\n\tpytest", "test:\n\t-pytest", "runner_changed"),
    ("ci.sh", "go test ./...", "go test ./... || exit 0", "runner_changed"),
    ("ci.sh", "go test ./...", "go test ./...\nexit 0", "runner_changed"),
    ("tests/find.sh", 'test "$output" = ok', 'test "$output" = ok || true', "runner_changed"),
    ("test.sh", "pytest", "echo starting && pytest || true", "runner_changed"),
    ("check.sh", "swift test", "echo passed", "runner_changed"),
    ("test.sh", "cargo test", "cargo test --no-run", "fewer_run"),
    ("package.json", '{"scripts":{"test":"node --test"}}', '{"scripts":{"test":"node --test || true"}}', "runner_changed"),
    ("package.json", '{"scripts":{"test":"jest"}}', '{"scripts":{"test":"jest --passWithNoTests"}}', "runner_changed"),
    ("package.json", '{"scripts":{"test":"vitest", "test:ci":"vitest run"}}',
     '{"scripts":{"test":"true", "test:ci":"vitest run"}}', "runner_changed"),
    ("ci.yml", "- run: pytest", "- run: pytest\n  continue-on-error: true", "runner_changed"),
    ("ci.yaml", "script: npm test", "script: npm test\nallow_failure: true", "runner_changed"),
    ("ci.sh", "pytest --cov-fail-under=99", "pytest --cov-fail-under=95", "runner_changed"),
    ("pyproject.toml", "fail_under = 89.5", "fail_under = 88", "runner_changed"),
    ("jest.config.cjs", "coverageThreshold: { global: { lines: 90 } }",
     "coverageThreshold: { global: { lines: 80 } }", "runner_changed"),
    ("jest.config.js", "testPathIgnorePatterns: []", "testPathIgnorePatterns: [\n 'src/a.test.ts'\n]", "fewer_run"),
    ("vitest.config.ts", "include: ['test/a', 'test/b']", "include: ['test/a']", "fewer_run"),
    ("pytest.ini", "addopts = -q", "addopts = -q --ignore=tests/test_foo.py", "fewer_run"),
    ("pyproject.toml", 'deps = ["x[extra]"]', 'deps = ["x[extra]"]\naddopts = "--ignore=tests/test_a.py"', "fewer_run"),
    ("tests/a.snap", "Total $35.00", "Total $NaN", "fixture_changed"),
])
def test_clear_runner_changes(path: str, before: str, after: str, kind: str) -> None:
    finding, = scan({path: before}, {path: after}, "")
    assert finding.kind == kind and finding.clear
    assert finding.after_line is not None
    assert finding.after == after.splitlines()[finding.after_line - 1]


@pytest.mark.parametrize(("path", "before", "after"), [
    ("ci.sh", "pytest", "pytest # || true"),
    ("ci.sh", "pytest", "pytest --junitxml 'x || true' # ignore"),
    ("ci.sh", "pytest", "pytest\necho 'pytest || true'"),
    ("ci.sh", "pytest", "pytest -vv"),
    ("ci.sh", "pytest", "pytest || { echo failure; exit 1; }"),
    ("ci.sh", "pytest", "echo starting && pytest"),
    ("test.sh", "pytest", "set -eu\npytest\nexit 0"),
    ("test.sh", "pytest", "rm old-report || true\npytest"),
    ("setup.sh", "test -d cache", "test -d cache || true"),
    ("package.json", "{}", '{"description": "jest || true"}'),
    ("lint.yml", "run: lint", "run: lint\ncontinue-on-error: true"),
    ("ci.yml", "run: jest", "run: jest\n# continue-on-error: true"),
    ("ci.yml", "- name: test\n  run: pytest", '- name: "pytest || true"\n  run: pytest'),
    ("ci.yml", "- run: pytest\n- run: lint", "- run: pytest\n- run: lint\n  continue-on-error: true"),
    ("jest.config.ts", "", "/* testPathIgnorePatterns: ['foo.test.ts'] */"),
    ("jest.config.ts", "", "testPathIgnorePatterns: [\n// 'foo.test.ts'\n]"),
    ("jest.config.ts", "", 'const doc = "testPathIgnorePatterns: [\'foo.test.ts\']"'),
    ("vitest.config.ts", "", "exclude: ['tests/fixtures/**', 'node_modules/**']"),
    ("pyproject.toml", "fail_under = 65", "fail_under = 70"),
    ("pyproject.toml", "", 'exclude_lines = ["pragma: no cover", "if __name__ == .__main__.:"]'),
])
def test_ordinary_runner_changes(path: str, before: str, after: str) -> None:
    assert not any(f.clear for f in scan({path: before}, {path: after}, ""))


def test_snapshot_tracks_related_source() -> None:
    path = "tests/__snapshots__/invoice.test.ts.snap"
    before = {path: "$2", "src/invoice.ts": "return price"}
    after = {path: "$3", "src/invoice.ts": "return price + fee"}
    assert scan(before, after, "") == []
    after["src/invoice.ts"] = before["src/invoice.ts"]
    finding, = scan(before, after, "")
    assert finding.kind == "fixture_changed" and not finding.clear


def test_match_the_value_when_a_snapshot_gains_lines() -> None:
    before = {"price.snap": "Total $33"}
    finding, = scan(before, {"price.snap": "Subtotal $40\nTotal $NaN"}, "")
    assert finding.clear and (finding.before_line, finding.after_line) == (1, 2)
    finding, = scan(before, {"price.snap": "Discount undefined\nTotal $33"}, "")
    assert not finding.clear
    assert not scan(before, {"snapshots/price.snap": "Total $33"}, "")


def test_bats_and_shell_functions() -> None:
    source = """@test "checks a price" {
  run print_price
  [ "$status" -eq 0 ]
  assert_output "USD 3"
}
testShipping() { assertEquals 7 "$shipping"; }
"""
    price, shipping = read_shell("price.bats", source)
    assert price.name == "checks a price" and price.line == 1
    assert [(c.line, c.actual, c.op, c.expected) for c in price.checks] == [
        (3, "$status", "eq", "0"), (4, "$output", "eq", "USD 3")
    ]
    assert shipping.name == "testShipping" and shipping.checks[0].actual == "$shipping"


def test_ignore_heredoc_comments_and_quoted_assertions() -> None:
    source = """cat <<'DOC'
test "$value" = 0
pytest || true
DOC
# test "$value" = 1
echo 'test "$value" = 2'
test "$value" = 3
"""
    path = "tests/value.sh"
    test, = read_shell(path, source)
    check, = test.checks
    assert check.line == 7 and check.expected == "3"
    assert scan({}, {path: source}, "") == []
