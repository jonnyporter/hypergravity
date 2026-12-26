"""Tests for `t3.json`, trust hashes, `.worktreeinclude`, and read-only action suggestions."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from hypergravity_server import words
from hypergravity_server.project_config import (
    MAX_ACTIONS,
    ConfigConflict,
    WorktreeLayout,
    action_trust_hash,
    layout_trust_hash,
    load_actions,
    parse_worktreeinclude,
    read_t3_config,
    suggest_actions,
    validate_preview_url,
    write_t3_script,
)


def git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=folder, check=True, capture_output=True, text=True
    ).stdout.strip()


def write(file: Path, content: str | bytes) -> Path:
    file.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        file.write_bytes(content)
    else:
        file.write_text(content, encoding="utf-8")
    return file


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests independent from user git and Hypergravity files."""
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text(
        "[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n"
        "[commit]\ngpgsign = false\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "hypergravity.db"))


def make_repo(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q")
    return folder


def test_read_t3_json_exact_fields_and_unknown_keys(tmp_path: Path) -> None:
    repo = tmp_path / "app"
    payload = {
        "$schema": "https://t3.codes/schema/t3.json",
        "defaultThreadEnvMode": "worktree",
        "worktreeSubmodules": "top-level",
        "worktreeSparsePatternsPath": "config/sparse-patterns",
        "worktreeLayout": {"create": "script/create", "remove": "script/remove", "extraLayout": 1},
        "ignoreRepositories": ["vendor/sub", "vendor/sub", "old"],
        "futureTopFlag": True,
        "scripts": [
            {
                "name": "Dev",
                "command": "pnpm dev",
                "icon": "terminal",
                "runOnWorktreeCreate": False,
                "async": True,
                "stopOnSettle": True,
                "runOnSettle": False,
                "previewUrl": "http://localhost:5173",
                "autoOpenPreview": True,
                "futureScriptFlag": "kept",
            },
            {
                "name": "Dev",
                "command": "pnpm dev --alt",
                "previewUrl": "javascript:alert(1)",
            },
            {
                "name": "Broken",
                "command": "",
            },
        ],
    }
    write(repo / "t3.json", json.dumps(payload))

    cfg = read_t3_config(str(repo))
    assert cfg.exists is True
    assert cfg.malformed is False
    assert cfg.schema_url == "https://t3.codes/schema/t3.json"
    assert cfg.default_env_mode == "copy"
    assert cfg.worktree_submodules == "top-level"
    assert cfg.worktree_sparse_patterns_path == "config/sparse-patterns"
    assert cfg.worktree_layout == WorktreeLayout(create="script/create", remove="script/remove")
    assert cfg.ignore_repositories == ["vendor/sub", "old"]
    assert len(cfg.scripts) == 2

    dev, dev2 = cfg.scripts
    assert dev.id == "dev"
    assert dev.icon == "terminal"
    assert dev.is_async is True
    assert dev.stop_on_settle is True
    assert dev.run_on_create is False
    assert dev.run_on_settle is False
    assert dev.preview_url == "http://localhost:5173"
    assert dev.auto_open_preview is True
    assert dev.model_dump(by_alias=True)["async"] is True
    assert dev2.id == "dev-2"
    assert dev2.preview_url is None

    joined = " ".join(cfg.warnings)
    assert "futureTopFlag" in joined
    assert "extraLayout" in joined
    assert "futureScriptFlag" in joined
    assert "previewUrl" in joined

    # "local" maps to "folder" and defaults worktreeSubmodules to "recursive".
    write(repo / "t3.json", json.dumps({"defaultThreadEnvMode": "local", "worktreeSparsePatternsPath": "../escape"}))
    local_cfg = read_t3_config(str(repo))
    assert local_cfg.default_env_mode == "folder"
    assert local_cfg.worktree_submodules == "recursive"
    assert local_cfg.worktree_sparse_patterns_path is None
    assert any("worktreeSparsePatternsPath" in w for w in local_cfg.warnings)


def test_read_missing_and_malformed_t3_json(tmp_path: Path) -> None:
    repo = tmp_path / "empty"
    repo.mkdir()
    missing = read_t3_config(str(repo))
    assert missing.exists is False and missing.malformed is False and missing.warnings == []

    write(repo / "t3.json", "{not valid json")
    broken = read_t3_config(str(repo))
    assert broken.exists is True and broken.malformed is True
    assert broken.warnings == [words.BAD_T3_JSON]

    loaded = load_actions(str(repo))
    assert loaded.source == "t3.json"
    assert loaded.actions == []
    assert loaded.warnings == [words.BAD_T3_JSON]


def test_write_t3_script_creates_preserves_and_refuses_bad_json(tmp_path: Path) -> None:
    repo = tmp_path / "writer"
    repo.mkdir()

    # Creating from scratch.
    added = write_t3_script(
        str(repo),
        name="Dev",
        command="pnpm dev",
        preview_url="http://localhost:5173",
        is_async=True,
        stop_on_settle=True,
    )
    assert added.id == "dev"
    assert added.is_async is True
    assert added.preview_url == "http://localhost:5173"
    saved = json.loads((repo / "t3.json").read_text(encoding="utf-8"))
    assert saved["scripts"] == [
        {
            "name": "Dev",
            "command": "pnpm dev",
            "previewUrl": "http://localhost:5173",
            "async": True,
            "stopOnSettle": True,
        }
    ]

    # Preserves unknown top-level and script keys when appending.
    saved["defaultThreadEnvMode"] = "worktree"
    saved["worktreeLayout"] = {"create": "setup.sh"}
    saved["futureKey"] = {"nested": True}
    saved["scripts"][0]["icon"] = "bolt"
    saved["scripts"][0]["custom"] = 42
    write(repo / "t3.json", json.dumps(saved, indent=2) + "\n")

    second = write_t3_script(str(repo), name="Test", command="pytest", run_on_create=True, run_on_settle=True)
    assert second.id == "test"
    assert second.trust_hash == action_trust_hash("pytest", str(repo), layout={"create": "setup.sh"})
    after = json.loads((repo / "t3.json").read_text(encoding="utf-8"))
    assert after["futureKey"] == {"nested": True}
    assert after["scripts"][0]["icon"] == "bolt"
    assert after["scripts"][0]["custom"] == 42
    assert after["scripts"][1] == {
        "name": "Test",
        "command": "pytest",
        "runOnWorktreeCreate": True,
        "runOnSettle": True,
    }

    # Refuses malformed JSON, non-object JSON, non-list scripts, and NaN with 409 without clobbering.
    for bad in ("{broken", '["not", "object"]', '{"scripts": "nope"}', '{"scripts": [NaN]}'):
        write(repo / "t3.json", bad)
        with pytest.raises(ConfigConflict) as exc:
            write_t3_script(str(repo), name="Build", command="npm run build")
        assert exc.value.status == 409
        assert exc.value.detail == words.BAD_T3_JSON
        assert (repo / "t3.json").read_text(encoding="utf-8") == bad

    # Refuses invalid preview URL.
    write(repo / "t3.json", "{}")
    with pytest.raises(ConfigConflict) as exc:
        write_t3_script(str(repo), name="Bad", command="echo hi", preview_url="file:///etc/passwd")
    assert exc.value.status == 400

    # Refuses appending past 50 scripts.
    full = {"scripts": [{"name": f"S{i}", "command": f"echo {i}"} for i in range(MAX_ACTIONS)]}
    write(repo / "t3.json", json.dumps(full))
    with pytest.raises(ConfigConflict) as exc:
        write_t3_script(str(repo), name="Overflow", command="echo no")
    assert exc.value.status == 409
    assert exc.value.detail == words.TOO_MANY_ACTIONS


def test_write_t3_script_refuses_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "outside.json"
    write(outside, '{"scripts": []}')
    repo = tmp_path / "linked"
    repo.mkdir()
    (repo / "t3.json").symlink_to(outside)

    with pytest.raises(ConfigConflict) as exc:
        write_t3_script(str(repo), name="Dev", command="npm run dev")
    assert exc.value.status == 403
    assert outside.read_text(encoding="utf-8") == '{"scripts": []}'


def test_trust_hashes_and_preview_url_validation(tmp_path: Path) -> None:
    repo = tmp_path / "proj"
    repo.mkdir()
    base = action_trust_hash("pnpm dev", str(repo), layout={"create": "a"}, preview_url="http://localhost:5173")
    assert len(base) == 64
    assert base == action_trust_hash(
        "pnpm dev",
        str(repo),
        layout=WorktreeLayout(create="a", remove=None),
        preview_url="http://localhost:5173",
    )
    assert base != action_trust_hash("pnpm build", str(repo), layout={"create": "a"}, preview_url="http://localhost:5173")
    assert base != action_trust_hash("pnpm dev", str(tmp_path), layout={"create": "a"}, preview_url="http://localhost:5173")
    assert base != action_trust_hash("pnpm dev", str(repo), layout={"create": "b"}, preview_url="http://localhost:5173")
    assert base != action_trust_hash("pnpm dev", str(repo), layout={"create": "a"}, preview_url="http://localhost:3000")

    create_hash = layout_trust_hash("create", "sh setup.sh", str(repo))
    remove_hash = layout_trust_hash("remove", "sh setup.sh", str(repo))
    assert len(create_hash) == 64 and create_hash != remove_hash

    assert validate_preview_url("http://localhost:5173") == "http://localhost:5173"
    assert validate_preview_url("https://app.example.test/dev") == "https://app.example.test/dev"
    assert validate_preview_url("http://[::1]:3000/") == "http://[::1]:3000/"
    for bad in (
        "javascript:alert(1)",
        "file:///etc/passwd",
        "http://user:pw@localhost:3000",
        "http://localhost:99999",
        "http://localhost\\evil.com",
        "https://example.com\\@evil.com",
        "http://[::1]\\evil",
        "not-a-url",
    ):
        assert validate_preview_url(bad) is None


def test_lone_surrogates_in_t3_json_and_inputs(tmp_path: Path) -> None:
    repo = tmp_path / "surrogates"
    repo.mkdir()

    write(repo / "t3.json", '{"scripts": [{"name": "A", "command": "echo \\uD800"}]}')
    cfg = read_t3_config(str(repo))
    assert cfg.exists is True and cfg.malformed is True and cfg.warnings == [words.BAD_T3_JSON]

    write(repo / "t3.json", '{"\\uD800": "bad"}')
    key_cfg = read_t3_config(str(repo))
    assert key_cfg.exists is True and key_cfg.malformed is True and key_cfg.warnings == [words.BAD_T3_JSON]

    bad_extra = '{"extra": "\\uD800"}'
    write(repo / "t3.json", bad_extra)
    with pytest.raises(ConfigConflict) as exc:
        write_t3_script(str(repo), name="Ok", command="echo ok")
    assert exc.value.status == 409 and exc.value.detail == words.BAD_T3_JSON
    assert (repo / "t3.json").read_text(encoding="utf-8") == bad_extra

    write(repo / "t3.json", "{}")
    with pytest.raises(ConfigConflict) as exc:
        write_t3_script(str(repo), name="Bad\ud800", command="echo ok")
    assert exc.value.status == 400 and exc.value.detail == words.BAD_ACTION_FIELDS
    with pytest.raises(ConfigConflict) as exc:
        write_t3_script(str(repo), name="Ok", command="echo \ud800")
    assert exc.value.status == 400 and exc.value.detail == words.BAD_ACTION_FIELDS
    with pytest.raises(ConfigConflict) as exc:
        write_t3_script(str(repo), name="Ok", command="echo ok", preview_url="http://localhost:3000/\ud800")
    assert exc.value.status == 400 and exc.value.detail == words.BAD_PREVIEW_URL

    with pytest.raises(ValueError) as hash_exc:
        action_trust_hash("echo \ud800", str(repo))
    assert not isinstance(hash_exc.value, UnicodeEncodeError)
    with pytest.raises(ValueError) as layout_exc:
        layout_trust_hash("create", "sh \ud800", str(repo))
    assert not isinstance(layout_exc.value, UnicodeEncodeError)


async def test_parse_worktreeinclude_filters_ignored_escapes_and_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside"
    write(outside / "secret.txt", "OUTSIDE\n")

    repo = make_repo(tmp_path / "repo")
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(repo / ".hypergravity" / "config.json"))
    write(
        repo / ".gitignore",
        "\n".join(
            [
                ".env",
                ".env.local",
                "config/local.json",
                "cache/",
                "logs/*.log",
                "!logs/keep-unignored.log",
                "tracked.local",
                "escape.txt",
                "extdir/",
                "server.key",
                "credentials.json",
                "secrets/",
                "nested/.env",
                "alias-to-secret.txt",
                "alias-to-env.txt",
                "alias-to-git.txt",
                "alias-to-hg-config.txt",
                "alias-ok.txt",
                "local-data.txt",
                ".hypergravity/",
            ]
        )
        + "\n",
    )
    write(
        repo / ".worktreeinclude",
        "\r\n".join(
            [
                "# comment",
                ".env",
                ".env.local",
                "config/local.json",
                "cache/**",
                "!cache/drop.txt",
                "logs/**",
                "tracked.local",
                "unignored.txt",
                "escape.txt",
                "extdir/**",
                "server.key",
                "credentials.json",
                "secrets/**",
                "nested/.env",
                "alias-to-secret.txt",
                "alias-to-env.txt",
                "alias-to-git.txt",
                "alias-to-hg-config.txt",
                "alias-ok.txt",
                "local-data.txt",
                ".hypergravity/**",
            ]
        ),
    )

    write(repo / "tracked.local", "tracked\n")
    git(repo, "add", ".gitignore", ".worktreeinclude")
    git(repo, "add", "-f", "tracked.local")
    git(repo, "commit", "-qm", "init")

    write(repo / ".env", "KEY=val\n")
    write(repo / ".env.local", "LOCAL=val\n")
    write(repo / "config/local.json", "{}\n")
    write(repo / "cache/keep.txt", "ok\n")
    write(repo / "cache/drop.txt", "no\n")
    write(repo / "logs/ignored.log", "ignored\n")
    write(repo / "logs/keep-unignored.log", "open\n")
    write(repo / "unignored.txt", "no\n")
    write(repo / "server.key", "PRIVATE\n")
    write(repo / "credentials.json", "{}\n")
    write(repo / "secrets/prod.txt", "SECRET\n")
    write(repo / "secrets/.env", "SECRET_ENV=1\n")
    write(repo / "secrets/.env.example", "EXAMPLE=1\n")
    write(repo / "local-data.txt", "data\n")
    write(repo / ".hypergravity/config.json", '{"token": "secret"}\n')
    write(repo / ".hypergravity/other.txt", "ok\n")
    (repo / "nested").mkdir()
    (repo / "nested/.env").symlink_to("../secrets/.env")
    (repo / "escape.txt").symlink_to(outside / "secret.txt")
    (repo / "extdir").symlink_to(outside)
    (repo / "alias-to-secret.txt").symlink_to("server.key")
    (repo / "alias-to-env.txt").symlink_to(".env")
    (repo / "alias-to-git.txt").symlink_to(".git/config")
    (repo / "alias-to-hg-config.txt").symlink_to(".hypergravity/config.json")
    (repo / "alias-ok.txt").symlink_to("local-data.txt")

    found = await parse_worktreeinclude(str(repo))
    assert found == [
        ".env",
        ".env.local",
        "alias-ok.txt",
        "local-data.txt",
        ".hypergravity/other.txt",
        "cache/keep.txt",
        "config/local.json",
        "logs/ignored.log",
    ]

    # Escaping symlink for .worktreeinclude itself yields nothing.
    other = make_repo(tmp_path / "other")
    write(outside / "wti", ".env\n")
    write(other / ".gitignore", ".env\n")
    write(other / ".env", "A=1\n")
    (other / ".worktreeinclude").symlink_to(outside / "wti")
    assert await parse_worktreeinclude(str(other)) == []


async def test_parse_worktreeinclude_over_2000_ignored_dir_and_unignored_matches(tmp_path: Path) -> None:
    repo_a = make_repo(tmp_path / "many_ignored")
    write(repo_a / ".gitignore", "node_modules/\nsrc/local.json\nweb/.env.local\n")
    write(repo_a / ".worktreeinclude", "node_modules/\nsrc/local.json\nweb/.env.local\n")
    git(repo_a, "add", ".gitignore", ".worktreeinclude")
    git(repo_a, "commit", "-qm", "init")
    pkg = repo_a / "node_modules" / "pkg"
    pkg.mkdir(parents=True)
    for index in range(2_050):
        (pkg / f"f{index:04d}.txt").write_bytes(b"")
    write(repo_a / "src/local.json", "{}\n")
    write(repo_a / "web/.env.local", "A=1\n")

    found_a = await parse_worktreeinclude(str(repo_a))
    assert len(found_a) == 2_000
    assert found_a[:2] == ["src/local.json", "web/.env.local"]

    repo_b = make_repo(tmp_path / "many_unignored")
    write(repo_b / ".gitignore", "local.json\n")
    write(repo_b / ".worktreeinclude", "assets/**\nlocal.json\n")
    git(repo_b, "add", ".gitignore", ".worktreeinclude")
    git(repo_b, "commit", "-qm", "init")
    assets = repo_b / "assets"
    assets.mkdir()
    for index in range(2_050):
        (assets / f"f{index:04d}.bin").write_bytes(b"")
    write(repo_b / "local.json", "{}\n")

    assert await parse_worktreeinclude(str(repo_b)) == ["local.json"]


def test_suggest_actions_from_project_files(tmp_path: Path) -> None:
    repo = tmp_path / "poly"
    write(repo / "pnpm-lock.yaml", "lockfileVersion: 9.0\n")
    write(
        repo / "package.json",
        json.dumps({"scripts": {"dev": "vite", "build": "vite build", "//": "comment", "empty": ""}}),
    )
    write(
        repo / "Makefile",
        "CC := clang\n"
        "FOO :::= bar\n"
        "undefine OLD\n"
        ".PHONY: lint\n\n"
        "define USAGE\n"
        "Note: run make test\n"
        "endef\n\n"
        "override define OUTER\n"
        "Inner: val\n"
        "  define INNER\n"
        "Nested: val\n"
        "  endef\n"
        "endef\n\n"
        "lint: ## run linter\n\truff check .\n\n"
        "fmt:\n\truff format .\n\n"
        "clean::\n\trm -rf dist\n\n"
        "define_helper:\n\techo ok\n",
    )
    write(
        repo / "pyproject.toml",
        '[project]\nname = "demo"\n[project.scripts]\ndemo-cli = "demo:main"\n'
        '[dependency-groups]\ndev = ["pytest>=8.3.0"]\n',
    )
    write(repo / "Package.swift", "// swift-tools-version: 5.9\n")

    suggested = suggest_actions(str(repo))
    summary = [(a.source, a.name, a.command) for a in suggested]
    assert summary == [
        ("package.json", "dev", "pnpm run dev"),
        ("package.json", "build", "pnpm run build"),
        ("Makefile", "lint", "make lint"),
        ("Makefile", "fmt", "make fmt"),
        ("Makefile", "clean", "make clean"),
        ("Makefile", "define_helper", "make define_helper"),
        ("pyproject.toml", "demo-cli", "demo-cli"),
        ("pyproject.toml", "Test", "pytest"),
        ("Package.swift", "Build", "swift build"),
        ("Package.swift", "Test", "swift test"),
        ("Package.swift", "Run", "swift run"),
    ]
    assert len({a.id for a in suggested}) == len(suggested)
    assert all(len(a.trust_hash) == 64 for a in suggested)

    loaded = load_actions(str(repo))
    assert loaded.source == "suggested"
    assert loaded.actions == suggested

    # npm uses shorthand for test and start when no pnpm/bun/yarn lockfile is present.
    npm_repo = tmp_path / "npm-app"
    write(npm_repo / "package.json", json.dumps({"scripts": {"test": "vitest", "start": "node .", "lint": "eslint ."}}))
    assert [a.command for a in suggest_actions(str(npm_repo))] == ["npm test", "npm start", "npm run lint"]
