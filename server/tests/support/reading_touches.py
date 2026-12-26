"""Small changes where the complete set of effects is known."""

from __future__ import annotations

from collections.abc import Callable

from hypergravity_server.reading import Reading


_CASES: list[tuple[str, str, str, list[tuple[str, int, str]]]] = [
    ("package.json", '{}', '{\n"dependencies": {\n"@org/lib": "^1.2"\n}}',
     [("package", 3, "@org/lib from npm")]),
    ("web/package.json", '{"dependencies":{"x":"1"}}', '{"dependencies":{"x":"2"}}', []),
    ("package.json", '{}', '{"devDependencies":{"tools":"git+https://alice:hide@repo.test/tools.git?token=hide"}}',
     [("package", 1, "tools from git+https://repo.test/tools.git")]),
    ("package.json", '{}', '{"scripts":{"dependencies": "echo done"}}', []),
    ("package.json", '{}', '{"dependencies":', []),
    ("package-lock.json", '{}', '{"dependencies":{"x":"1"}}', []),
    ("pyproject.toml", "", '[project]\ndependencies = [\n  "xl[web]>=1.2",\n]',
     [("package", 3, "xl from PyPI")]),
    ("pyproject.toml", "", '[dependency-groups]\ndev = ["pytest"]',
     [("package", 2, "pytest from PyPI")]),
    ("requirements.txt", "", "--index-url https://foo:hide@repo.test/simple\nbar==1.0",
     [("package", 2, "bar from https://repo.test/simple")]),
    ("requirements-dev.in", "", "lib @ https://example.org/lib.whl",
     [("package", 1, "lib from https://example.org/lib.whl")]),
    ("Package.swift", "", '// code\n.package(url: "https://example.test/pkg.git", from: "1.2")',
     [("package", 2, "pkg from https://example.test/pkg.git")]),
    ("Cargo.toml", "", '[dependencies]\nbar = { git = "https://example.test/bar" }',
     [("package", 2, "bar from https://example.test/bar")]),
    ("go.mod", "", 'module m\nrequire (\nexample.org/lib v1.0\n)',
     [("package", 3, "example.org/lib from Go modules")]),
    ("a.sql", "", 'CREATE TABLE IF NOT EXISTS users (\n id INTEGER,\n name TEXT,\n PRIMARY KEY(id)\n);',
     [("database", 1, "CREATE TABLE users (id, name)")]),
    ("a.sql", "", "ALTER TABLE people\nADD COLUMN age INTEGER;",
     [("database", 1, "ALTER TABLE people ADD age")]),
    ("a.sql", "", "ALTER TABLE people DROP COLUMN age;",
     [("database", 1, "ALTER TABLE people DROP age can permanently remove data")]),
    ("a.sql", "", 'DROP TABLE IF EXISTS "stuff";',
     [("database", 1, 'DROP TABLE "stuff" can permanently remove data')]),
    ("a.sql", "", "ALTER TABLE users RENAME COLUMN login TO username;",
     [("database", 1, "ALTER TABLE users RENAME login TO username")]),
    ("a.sql", "", "TRUNCATE TABLE dbo.log;",
     [("database", 1, "TRUNCATE TABLE dbo.log can permanently remove data")]),
    ("a.sql", "", "DELETE FROM audit WHERE expired;",
     [("database", 1, "DELETE FROM audit can permanently remove data")]),
    ("a.sql", "", "-- DROP TABLE x;\nSELECT 'DROP TABLE foo';", []),
    ("a.py", "", 'db.execute("ALTER TABLE users ADD COLUMN role TEXT")',
     [("database", 1, "ALTER TABLE users ADD role")]),
    ("a.py", "", "if not is_admin(user):\n    deny()", [("auth", 1, "Changed admin")]),
    ("a.swift", "", "guard canSignIn else { return }", [("auth", 1, "Changed sign in")]),
    ("a.ts", "", "if (user.hasPermission(scope)) return true", [("auth", 1, "Changed permission")]),
    ("a.rs", "", "let x = billing.charge(cents);", [("money", 1, "Changed billing")]),
    ("a.go", "", "p := invoice.Price", [("money", 1, "Changed invoice")]),
    ("a.py", "", 'secret = os.environ["API_KEY"]', [("key", 1, "Changed secret")]),
    ("a.json", "", '{"apiKey": "hide"}', [("key", 1, "Changed api key")]),
    ("a.py", "", 'print("login with secret to see price")', []),
    ("a.py", "", "max_tokens = 990\nkey = mapping.keys()\nroleplay = 1", []),
    ("a.ts", "", 'fetch("https://example.test:443/data?token=hide")',
     [("address", 1, "https://example.test:443")]),
    ("a.ts", 'fetch("https://example.test/v1")', 'fetch("https://example.test/v2")', []),
    ("a.js", "", 'const s = new WebSocket("wss://example.test/feed")', [("address", 1, "wss://example.test")]),
    ("a.py", "", 'subprocess.run(["curl", "https://example.test/a"])',
     [("command", 1, "Starts curl"), ("address", 1, "https://example.test")]),
    ("a.py", 'os.system("echo hi")', 'os.system("echo bye")', []),
    ("a.go", "", 'exec.Command("git", "add", ".")', [("command", 1, "Starts git")]),
    ("a.rs", "", 'Command::new("cargo").arg("test");', [("command", 1, "Starts cargo")]),
    ("a.ts", "", 'const child = spawn("node", args)', [("command", 1, "Starts node")]),
    ("a.swift", "", 'process.executableURL = URL(fileURLWithPath: "/bin/zsh")',
     [("command", 1, "Starts /bin/zsh")]),
    ("a.sh", "", "#!/bin/sh\nset -eu\nexec ./deploy", [("command", 3, "Starts ./deploy")]),
    ("a.py", "", '# os.system("echo") https://example.test', []),
    ("a.py", "", 'x = 2  # os.system("echo") https://example.test', []),
    ("a.js", "", """const help = 'spawn("node")';""", []),
    ("README.md", "", "An example of admin billing and https://example.org", []),
    ("src/AGENTS.md", "", "Run tests", [("agent", 1, "Agent instructions or hooks changed")]),
    (".githooks/pre-commit", "", "#!/bin/sh\nmake lint", [("agent", 1, "Agent instructions or hooks changed")]),
    (".github/workflows/test.yml", "", "steps:\n  - run: pytest -q",
     [("build", 1, "Build settings or workflow changed"), ("command", 2, "Starts pytest")]),
    ("mac/project.yml", "", "settings:\n  SWIFT_VERSION: 6", [("build", 1, "Build settings or workflow changed")]),
    ("tsconfig.json", "", '{"strict":true}', [("build", 1, "Build settings or workflow changed")]),
    ("package.json", "", '{"scripts":{\n"build": "tsc"}}', [("build", 2, "Build settings or workflow changed")]),
    ("pyproject.toml", "", '[project]\ndependencies = ["tool"]\n[tool.uv.sources]\ntool = {path = "vendor/tool"}',
     [("package", 2, "tool from vendor/tool")]),
    ("requirements.txt", "", "-r core.txt\n--extra-index-url https://repo.test\n# pinned", []),
    ("a.sh", "", "git checkout b \\\n  --force\ncat <<'OUTPUT'\nnot-a-command\nOUTPUT",
     [("command", 1, "Starts git"), ("command", 3, "Starts cat")]),
    ("a.py", "", 'url = f"https://{host}:{port}/v1"', []),
    ("a.py", "", 'schema = """\nCREATE TABLE foo (\n id INTEGER,\n status TEXT DEFAULT \'ok\',\n data TEXT\n);"""',
     [("database", 2, "CREATE TABLE foo (id, status, data)")]),
    ("a.sql", "SELECT id\nFROM cars;", "SELECT id, price\nFROM cars;",
     [("database", 1, "SELECT FROM cars")]),
    ("a.sql", "", "ALTER TABLE cars RENAME TO fleet;", [("database", 1, "ALTER TABLE cars RENAME TO fleet")]),
    ("a.swift", "", "if user.role == .viewer { return }", [("auth", 1, "Changed user.role")]),
    ("a.swift", "", "let role = message.role", []),
]


def test_semantic_touches(
    compare: Callable[[dict[str, str], dict[str, str]], Reading],
) -> None:
    # One pair of trees keeps the test independent of Git startup time.
    before, after, expected = {}, {}, {}
    for number, (name, old, new, facts) in enumerate(_CASES):
        path = f"case-{number}/{name}"
        if old:
            before[path] = old
        after[path] = new
        expected[path] = sorted(facts)
    actual = {path: [] for path in after}
    for touch in compare(before, after).touches:
        actual[touch.path].append((touch.kind, touch.line, touch.detail))
    for path in expected:
        assert sorted(actual[path]) == expected[path], path
