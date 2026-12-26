"""Which names the code reads, and which of them it cannot do without. In doubt one is not needed."""

from __future__ import annotations

from pathlib import Path

import pytest
from office import git, make_repo, own_surroundings

from hypergravity_server.files import reads
from hypergravity_server.files.reads import is_given, reads_in, reads_of

__all__ = ["own_surroundings"]

# By file: what stands in it, and whether K is needed there, only asked for, set, or not read at all.
WAYS: dict[str, dict[str, tuple[str, ...]]] = {
    "a.ts": {
        "needed": (
            "new Stripe(process.env.K!)", "if (!process.env.K) throw new Error('no')", "process.env['K']",
            "const k = process.env.K;\nif (!k) { throw new Error('K') }", "const { K } = process.env",
            "const { K: k } = process.env;", "process.env?.K", "url('http://x') + process.env.K",
            "Deno.env.get('K')!", "apiKey: process.env.K,", "process.env.K as string", "`${process.env.K}`",
            "assert(process.env.K, 'x')",
        ),
        "optional": (
            "const k = process.env.K ?? 'x'", "const k = process.env.K || 'x'", "if (process.env.K) run()",
            "if (!process.env.K) return", "const dsn = process.env.K\nif (dsn) init(dsn)", "process.env.K === 'x'",
            "Number(process.env.K) || 3000", "parseInt(process.env.K, 10) || 3", "const { K = 'x' } = process.env",
            "process.env.K ? a : b", "x = a || process.env.K", "process.env.K?.split(',')",
            "(process.env.K as string) || 'x'", "delete process.env.K", "const k = process.env.K; const x = k ?? 'a'",
        ),
        "set": ("process.env.K = 'x'",),
        "not": ("// process.env.K", " * process.env.K"),
    },
    "a.py": {
        "needed": (
            "k = os.environ['K']", "k = os.getenv('K')", "k = os.getenv('K')\nif not k:\n    raise ValueError('K')",
            "if not os.getenv('K'):\n    sys.exit('no')", "from os import environ\nenviron['K']",
            "import environ\nenv = environ.Env()\nX = env('K')",
        ),
        "optional": (
            "k = os.getenv('K', 'x')", "k = os.environ.get('K') or 'x'", "k = os.getenv('K')\nif k:\n    go()",
            "if os.getenv('K'):", "import environ\nX = env('K', default='x')", "int(os.getenv('K') or 3)",
            "k = os.getenv('K') if x else 1", "x = 1 if os.getenv('K') == 'a' else 2",
        ),
        "set": ("os.environ['K'] = 'x'",),
        "not": ("# os.environ['K']", "env('K')"),
    },
    "a.go": {
        "needed": ('k := os.Getenv("K")', 'k := os.Getenv("K")\nif k == "" {\n log.Fatal("K")'),
        "optional": (
            'if v := os.Getenv("K"); v != "" {', 'k, ok := os.LookupEnv("K")', 'if os.Getenv("K") == "" {',
            'k := os.Getenv("K")\nif k == "" {\n k = "x"',
        ),
    },
    "a.rs": {
        "needed": ('let k = env::var("K").expect("K");', 'std::env::var("K")?', 'env!("K")', 'env::var("K").unwrap()'),
        "optional": (
            'env::var("K")\n    .unwrap_or("x".into())', 'if let Ok(k) = env::var("K") {', 'option_env!("K")',
            'env::var("K").ok()',
        ),
    },
    "a.rb": {
        "needed": ('ENV["K"]', 'ENV.fetch("K")'),
        "optional": (
            'ENV["K"] || "x"', 'ENV.fetch("K", "x")', 'ENV.fetch("K") { "x" }', 'ENV["K"].present?',
            'raise "x" unless ENV["K"]', 'k = ENV["K"] if x', 'ENV["K"] ||= "x"',
        ),
    },
    "a.php": {
        "needed": ("$_ENV['K']", "getenv('K')"),
        "optional": ("$_ENV['K'] ?? 'x'", "getenv('K') ?: 'x'", "env('K', 'x')", "isset($_ENV['K'])"),
    },
    # There an empty one is usual, and says so later.
    "config/app.php": {"optional": ("'key' => env('K'),",)},
    "a.swift": {
        "needed": (
            'ProcessInfo.processInfo.environment["K"]!',
            'guard let k = ProcessInfo.processInfo.environment["K"] else {',
        ),
        "optional": (
            'ProcessInfo.processInfo.environment["K"] ?? ""', 'if let k = ProcessInfo.processInfo.environment["K"] {',
        ),
    },
    "docker-compose.yml": {
        "needed": ("    image: a:${K}", "${K:?no}", "$K"), "optional": ("${K:-x}", "${K-x}"),
        "not": ("$$K", "# ${K}"),
    },
    "config/database.yml": {"needed": ('password: <%= ENV["K"] %>',)},
}  # fmt: skip


@pytest.mark.parametrize("path", WAYS)
def test_what_is_needed(path: str) -> None:
    for wanted, texts in WAYS[path].items():
        for text in texts:
            found = {name: how for name, _, how in reads_in(path, text)}
            assert found.get("K", "not") == wanted, text


def test_a_build_only_lets_some_names_through() -> None:
    found = {name: how for name, _, how in reads_in("a.ts", "import.meta.env.VITE_K; import.meta.env.K")}
    assert found == {"VITE_K": "needed", "K": "optional"}


def test_what_comes_by_itself_is_never_missing() -> None:
    for name in ("NODE_ENV", "PORT", "HOME", "CI", "VERCEL_URL", "GITHUB_SHA", "GITHUB_RUN_ID", "NODE_OPTIONS"):
        assert is_given(name), name
    for name in (
        "STRIPE_KEY", "DATABASE_URL", "PORTAL_KEY", "HOMEPAGE_URL", "GITHUB_ID", "GITHUB_SECRET", "GITHUB_TOKEN",
        "CF_API_TOKEN", "CF_ACCOUNT_ID", "NPM_TOKEN", "GITHUB_APP_ID",
    ):  # fmt: skip
        assert not is_given(name), name


@pytest.mark.parametrize("has_git", [True, False])
async def test_a_name_that_is_set_elsewhere_is_not_missing(tmp_path: Path, has_git: bool) -> None:
    root = tmp_path / "project"
    if has_git:
        make_repo(root)
    asked = ["IN_DOCKER", "IN_COMPOSE", "IN_SCRIPT", "IN_ACTIONS", "NOWHERE", "WITH_DEFAULT"]
    files = {
        "src/a.ts": "\n".join(f"use(process.env.{name})" for name in asked),
        "src/b.ts": "process.env.WITH_DEFAULT ?? 'x'",
        "Dockerfile": "FROM x\nARG IN_DOCKER\n", "docker-compose.yml": "    environment:\n      IN_COMPOSE: 1\n",
        "run.sh": "export IN_SCRIPT=1\n", ".github/workflows/a.yml": "env:\n  IN_ACTIONS: ${{ secrets.X }}\n",
        "node_modules/x/index.js": "process.env.OF_A_PACKAGE", "src/a.test.ts": "process.env.OF_A_TEST",
        "src/new.go": 'os.Getenv("NEW_ONE")',
    }  # fmt: skip
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    if has_git:
        (root / ".gitignore").write_text("node_modules/\n")
        git(root, "add", "-A", ":!src/new.go")
    found = await reads_of(str(root))
    assert {name: (read.path, read.line) for name, read in found.needed.items()} == {
        "NOWHERE": ("src/a.ts", 5), "NEW_ONE": ("src/new.go", 1),
    }  # fmt: skip
    assert found.anywhere["IN_DOCKER"].line == 1 and "OF_A_PACKAGE" not in found.anywhere


async def test_a_search_that_takes_too_long_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_repo(tmp_path / "project")
    (root / "a.ts").write_text("process.env.K")
    monkeypatch.setattr(reads, "_SECONDS", 0.0)
    assert (await reads_of(str(root))).needed == {}
