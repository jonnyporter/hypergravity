"""Run the terminal and a helper over local sockets with two real worktrees."""

import json
import os
import shlex
import shutil
import sys
from pathlib import Path

import pytest
from support.programs import script_program, shell_program

from test_hyg import Home, git, home  # noqa: F401

from hypergravity_server import tools, words


def confirm(home: Home, folder: Path, prompt: str, *args: str, code: int = 0) -> str:
    terminal = home.terminal(folder, *args)
    try:
        terminal.sees(prompt, seconds=45)
        terminal.press("y")
    finally:
        result = terminal.ends(seconds=70)
    assert result == code, terminal.text
    return terminal.text


def test_commit_check_merge_undo_then_refuse_a_changed_target(home: Home) -> None:
    root = home.root / "two"
    root.mkdir()
    names = ["api", "app"]
    for name in names:
        home.folder(f"two/{name}")
    before = {name: git(root / name, "rev-parse", "HEAD") for name in names}
    listing = home.hyg(root, "project", "--repos", "--json")
    assert listing.returncode == 0, listing.stderr
    assert {r["rel_path"] for r in json.loads(listing.stdout)["discovered_repos"]} == set(names)
    confirm(home, root, "Use these repositories", "project", "--repos", *names)
    session = home.api("POST", "/api/sessions", json={"title": "New week", "workspace_path": str(root)})
    copy = Path(session["workspace_path"])
    for name in names:
        (copy / name / "marker").write_text(name)
    diff = home.hyg(root, "diff", "--names")
    assert diff.returncode == 0 and all(name in diff.stdout for name in names), diff.stdout + diff.stderr
    checks = home.hyg(root, "check", "--list", "--json")
    assert checks.returncode == 0 and len(json.loads(checks.stdout)["repos"]) == 2, checks.stdout + checks.stderr
    chosen = home.hyg(root, "check", "--repo", "api", "--list", "--json")
    assert [r["name"] for r in json.loads(chosen.stdout)["repos"]] == ["api"]
    pending = home.terminal(root, "commit", "-m", "Already stale")
    try:
        pending.sees("Commit these changes")
        (copy / "app" / "marker").write_text("app changed")
        pending.press("y")
    finally:
        result = pending.ends()
    assert result == 1 and words.NOT_OFFERED in pending.text, pending.text
    assert all(git(copy / n, "rev-parse", "HEAD") == before[n] for n in names)
    (copy / "app" / "marker").write_text("app")
    committed = confirm(home, root, "Commit these changes", "commit", "-m", "Keep both markers")
    assert all(name in committed for name in names)
    assert all(git(copy / n, "log", "-1", "--format=%s").strip() == "Keep both markers" for n in names)
    merged = confirm(home, root, "Merge changes in these repositories", "land")
    assert all(f"{n}  {words.all_in_main(1, 'main')}" in merged for n in names), merged
    assert all((root / n / "marker").read_text() == n for n in names)
    undone = confirm(home, root, "Undo this merge", "land", "--undo")
    assert all(name in undone and git(root / name, "rev-parse", "HEAD") == before[name] for name in names)
    confirm(home, root, "Merge changes in these repositories", "land")
    git(root / "app", "commit", "-qm", "New manual work", "--allow-empty")
    later = {name: git(root / name, "rev-parse", "HEAD") for name in names}
    refused = confirm(home, root, "Undo this merge", "land", "--undo", code=1)
    assert words.multi_undo_moved_blocked("app", "main") in refused
    assert all(git(root / name, "rev-parse", "HEAD") == later[name] for name in names), refused

    command = "grep -q api marker"
    (copy / "api" / "sample").write_text("ready")
    can_run = sys.platform != "darwin" or tools._probe_sandbox_exec()
    outcome = confirm(home, root, words.RUN_THIS_BY_ITSELF, "check", "--repo", "api", "--add", command,
                      code=0 if can_run else 1)
    assert (words.check_passed(command) if can_run else words.check_did_not_start(command)) in outcome


def test_queue_in_a_terminal(home: Home) -> None:
    folder = home.folder("independent")
    names = ("first.txt", "second.txt", "third.txt")
    for name in names:
        done = home.hyg(folder, "--copy", "--edits", f"[write {name}]")
        assert done.returncode == 0, done.stdout + done.stderr
    merged = confirm(home, folder, "Merge 3 into main", "land", "--all")
    assert all((folder / name).is_file() for name in names), merged
    assert not git(folder, "status", "--porcelain")


def test_linked_requests_from_the_terminal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import test_hyg

    # Only the hostname report and gh are stand-ins. All transfers go to local bare repositories.
    tools_dir = tmp_path / "bin"
    tools_dir.mkdir()
    executable = shutil.which("git", path=test_hyg.TEST_PATH)
    assert executable
    if sys.platform == "win32":
        # The shell there would read the braces in `HEAD^{tree}` itself. Git is asked very often, so this loads next to nothing.
        script_program(tools_dir / "git", f"""\
import os, sys
name = os.path.basename(os.getcwd())
if sys.argv[1:] and " remote get-url " in f" {{' '.join(sys.argv[1:])}} " and name in ("api", "app"):
    print(f"https://github.com/example/{{name}}.git")
else:
    if any(mark in one for one in sys.argv for mark in '"\\\\'):
        import subprocess
        sys.exit(subprocess.run([{executable!r}, *sys.argv[1:]]).returncode)
    sys.exit(os.spawnv(os.P_WAIT, {executable!r}, ["git", *(f'"{{one}}"' for one in sys.argv[1:])]))
""")
    else:
        shell_program(tools_dir / "git", """\
case " $* " in
    *" remote get-url "*)
        case "${PWD##*/}" in
            api|app) printf 'https://github.com/example/%s.git\\n' "${PWD##*/}"; exit 0 ;;
        esac
        ;;
esac
""" + f'exec {shlex.quote(executable)} "$@"')
    shell_program(tools_dir / "gh", """\
set -eu
test "$1" = pr || exit 1
case "${PWD##*/}" in
    api) number=21 ;;
    app) number=34 ;;
    *) exit 1 ;;
esac
case "$2" in
    create)
        cat > "$HOME/$number.body"
        printf 'https://github.com/example/%s/pull/%s\\n' "${PWD##*/}" "$number"
        ;;
    view) printf '{"body":"Reviewed","headRefOid":"%s"}' "$(git rev-parse HEAD)" ;;
    edit) cat > "$HOME/$number.links" ;;
    *) exit 1 ;;
esac""")
    monkeypatch.setattr(test_hyg, "TEST_PATH", f"{tools_dir}{os.pathsep}{test_hyg.TEST_PATH}")
    local = Home(tmp_path)
    try:
        root = tmp_path / "together"
        root.mkdir()
        names = ("api", "app")
        for name in names:
            repo = local.folder(f"together/{name}")
            remote = tmp_path / f"{name}.git"
            git(tmp_path, "init", "--bare", str(remote))
            git(repo, "remote", "add", "origin", str(remote))
        confirm(local, root, "Use these repositories", "project", "--repos", *names)
        session = local.api("POST", "/api/sessions", json={"title": "A review", "workspace_path": str(root)})
        assert "workspace_path" in session, session
        copy = Path(session["workspace_path"])
        for name in names:
            (copy / name / "marker").write_text(name)
        confirm(local, root, "Commit these changes", "commit", "-m", "For review")
        shown = confirm(local, root, "Push these branches", "pr", "--title", "Review", "--body", "Reviewed")
        linked = local.hyg(root, "pr", "--show", "--json")
        assert linked.returncode == 0, linked.stderr
        assert {r["rel_path"]: r["number"] for r in json.loads(linked.stdout)["requests"]} == {"api": 21, "app": 34}
        for name, number, other in (("api", 21, 34), ("app", 34, 21)):
            folder = copy / name
            assert f"https://github.com/example/{name}/pull/{number}" in shown
            assert (tmp_path / f"{number}.body").read_text() == "Reviewed"
            assert f"#{other} https://github.com/example/" in (tmp_path / f"{number}.links").read_text()
            branch = git(folder, "branch", "--show-current").strip()
            assert git(tmp_path / f"{name}.git", "rev-parse", branch) == git(folder, "rev-parse", "HEAD")
    finally:
        local.close()
