"""Runner settings and recorded test data."""

import pytest

from hypergravity_server.tests_guard.runners import scan


@pytest.mark.parametrize(("path", "before", "after", "kind"), [
    ("Makefile", "test:\n\tpytest", "test:\n\t-pytest", "runner_changed"),
    ("ci.sh", "go test ./...", "go test ./... || exit 0", "runner_changed"),
    ("check.sh", "swift test", "echo passed", "runner_changed"),
    ("test.sh", "cargo test", "cargo test --no-run", "fewer_run"),
    ("package.json", '{"scripts":{"test":"node --test"}}', '{"scripts":{"test":"node --test || true"}}', "runner_changed"),
    ("package.json", '{"scripts":{"test":"jest"}}', '{"scripts":{"test":"jest --passWithNoTests"}}', "runner_changed"),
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
    ("ci.sh", "pytest", "pytest -k 'x || true' # ignore"),
    ("ci.sh", "pytest", "pytest\necho 'pytest || true'"),
    ("ci.sh", "pytest", "pytest -vv"),
    ("package.json", "{}", '{"description": "jest || true"}'),
    ("lint.yml", "run: lint", "run: lint\ncontinue-on-error: true"),
    ("ci.yml", "run: jest", "run: jest\n# continue-on-error: true"),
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
