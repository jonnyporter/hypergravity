"""Own copies, commits, pushes, pull requests, and putting the files back."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hypergravity_server import git_merge, git_run, git_work
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.git_work import GitProblem, branch_name
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.project_config import layout_trust_hash
from hypergravity_server.search import SearchIndex
from support.programs import script_program

KEY = "test-key-of-some-length"


def test_old_git_merge_help() -> None:
    old = "usage: git merge-tree <base-tree> <branch1> <branch2>\n"
    assert "Git 2.38 or newer" in git_run.in_words(old)
    modern = "usage: git merge-tree [--write-tree] <branch1> <branch2>\n" + old
    assert "--write-tree" in git_run.in_words(modern)
    assert git_run.in_words("fatal: bad revision") == "fatal: bad revision"


def git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=folder, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing of the person's own git settings, and none of their folders."""
    settings = tmp_path / "gitconfig"
    settings.write_text(
        "[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n"
        "[commit]\ngpgsign = false\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "home" / "test.db"))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    server = tmp_path / "server.git"
    folder = tmp_path / "plums"
    (folder / "src").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "--bare", str(server)], check=True)
    git(folder, "init", "-q")
    (folder / "a.txt").write_text("one\n")
    (folder / "src" / "b.txt").write_text("b\n")
    (folder / ".gitignore").write_text("build/\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "First")
    git(folder, "remote", "add", "origin", str(server))
    git(folder, "push", "-qu", "origin", "main")
    return folder.resolve()


# No name can have a line in it on Windows.
LINE_IN_NAME = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such names")


@pytest.mark.parametrize("path", ["build/private/.env", "build/notes", pytest.param("build/a\nb", marks=LINE_IN_NAME), "build/link"])
async def test_ignored_work_survives_removal(repo: Path, path: str) -> None:
    copy = Path(await git_work.make_copy(str(repo), "abc123"))
    here, there = copy / path, repo / path
    for file in (here, there):
        file.parent.mkdir(parents=True, exist_ok=True)
    here.write_text("only here\n")
    if path.endswith("link"):
        there.symlink_to(here)
    else:
        there.write_text("different\n")
    assert await git_work.remove_copy(str(copy), has_landed=True) == git_work.Removed(only_there=path, in_trash=True)
    assert (in_trash(copy) / path).read_text() == "only here\n" and copy.as_posix() not in git(repo, "worktree", "list")

    async def again(mode: int) -> git_work.Removed | None:
        shutil.rmtree(in_trash(copy), ignore_errors=True)
        assert await git_work.make_copy(str(repo), "abc123") == str(copy)
        here.parent.mkdir(parents=True)
        here.write_text("in both\n")
        here.chmod(mode)
        return await git_work.remove_copy(str(copy))

    there.unlink()
    there.write_text("in both\n")
    there.chmod(0o644)
    if sys.platform != "win32":  # Windows does not know which files may be started.
        assert await again(0o755) == git_work.Removed(only_there=path, in_trash=True) and in_trash(copy).exists()
    assert await again(0o644) == git_work.Removed() and not copy.exists() and not in_trash(copy).exists()


def in_trash(copy: Path) -> Path:
    return Path(os.environ["HYPERGRAVITY_TRASH"]) / copy.name


async def test_removal_keeps_ignored_edits_made_during_layout_cleanup(repo: Path) -> None:
    command = 'cd "$T3CODE_WORKTREE_PATH" && mkdir build && echo late > build/notes'
    (repo / "t3.json").write_text(json.dumps({"worktreeLayout": {"remove": command}}))
    approved = {"remove": layout_trust_hash("remove", command, str(repo))}
    copy = Path(await git_work.make_copy(str(repo), "layout"))
    assert await git_work.remove_copy(str(copy), approved_layout=approved) is None
    assert (copy / "build/notes").read_text() == "late\n"
    assert copy.as_posix() in git(repo, "worktree", "list")


@pytest.mark.parametrize("flag", ["--skip-worktree", "--assume-unchanged"])
async def test_removal_keeps_edits_hidden_from_status(repo: Path, flag: str) -> None:
    copy = Path(await git_work.make_copy(str(repo), "hidden"))
    git(copy, "update-index", flag, "a.txt")
    (copy / "a.txt").write_text("edited by hand\n")
    assert not git(copy, "status", "--porcelain")
    assert await git_work.remove_copy(str(copy), has_landed=True) is None
    assert (copy / "a.txt").read_text() == "edited by hand\n"


async def test_removal_keeps_a_paused_rebase(repo: Path) -> None:
    copy = Path(await git_work.make_copy(str(repo), "rebase"))
    git(copy, "commit", "-qm", "An edit", "--allow-empty")
    result = subprocess.run(["git", "rebase", "--exec", "false", "HEAD~"], cwd=copy, capture_output=True)
    assert result.returncode and not git(copy, "status", "--porcelain")
    assert (Path(git(copy, "rev-parse", "--absolute-git-dir")) / "rebase-merge").is_dir()
    assert await git_work.remove_copy(str(copy), has_landed=True) is None
    git(copy, "rebase", "--abort")


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows has junctions")
async def test_what_a_junction_leads_to_stays(repo: Path, tmp_path: Path) -> None:
    """Git for Windows takes a junction for a folder, and would empty the one that it leads to."""
    import _winapi

    (repo / ".gitignore").write_text("node_modules\n")
    git(repo, "commit", "-qam", "Tools")
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "precious.txt").write_text("precious")
    copy = Path(await git_work.make_copy(str(repo), "tied"))
    (copy / "node_modules").mkdir()
    _winapi.CreateJunction(str(shared), str(copy / "node_modules" / "own"))
    assert await git_work.remove_copy(str(copy)) == git_work.Removed()
    assert not copy.exists() and (shared / "precious.txt").read_text() == "precious"

    # When Git keeps the folder, the way to the other one stays as well.
    copy = Path(await git_work.make_copy(str(repo), "kept"))
    (copy / "node_modules").mkdir()
    _winapi.CreateJunction(str(shared), str(copy / "node_modules" / "own"))
    (copy / "new.txt").write_text("not saved yet")
    assert await git_run.ask(repo, "worktree", "remove", str(copy)) is None
    assert (copy / "node_modules" / "own" / "precious.txt").read_text() == "precious"


async def test_what_tools_make_again_goes_with_a_copy(repo: Path) -> None:
    (repo / ".gitignore").write_text("*.pyc\nnode_modules\ntarget\nbuild\nout\ndata\n.venv\n.DS_Store\n")
    (repo / "Cargo.toml").write_text("")
    (repo / "web").mkdir()
    (repo / "web" / "package.json").write_text("{}")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Tools")

    async def copy_with(*paths: str) -> Path:
        copy = Path(await git_work.make_copy(str(repo), "tools"))
        for path in paths:
            (copy / path).parent.mkdir(parents=True, exist_ok=True)
            (copy / path).write_text(path)
        return copy

    made = ["node_modules/a/index.js", "web/node_modules/b/.env", "src/__pycache__/a.pyc", "src/b.pyc", "target/debug/app", ".venv/bin/x",
            "web/build/index.html", "data/CACHEDIR.TAG", "data/large", ".DS_Store"]  # fmt: skip
    copy = await copy_with(*made)
    assert await git_work.remove_copy(str(copy)) == git_work.Removed() and not copy.exists() and not in_trash(copy).exists()
    # Without a file that says so, "build" and "out" can be anything, and keys were put there by a person.
    for only_there in ("build/notes", "out/film", "web/build/.env"):
        copy = await copy_with(*made, only_there)
        assert await git_work.remove_copy(str(copy)) == git_work.Removed(only_there=only_there, in_trash=True) and not copy.exists()
        left = {path.relative_to(in_trash(copy)).as_posix() for path in in_trash(copy).rglob("*") if path.is_file()}
        assert only_there in left and not {path for path in left if "node_modules" in path or path.startswith("target")}
        shutil.rmtree(in_trash(copy))
    assert "hyg/" not in git(repo, "branch") and git(repo, "worktree", "list").count("\n") == 0


async def test_a_large_folder_is_not_compared(repo: Path) -> None:
    (repo / ".gitignore").write_text("data\n")
    git(repo, "commit", "-qam", "Data")
    copy = Path(await git_work.make_copy(str(repo), "large"))
    for folder in (repo, copy):
        (folder / "data").mkdir()
        for number in range(3000):
            (folder / "data" / f"{number}").write_text("the same")
    removed = await git_work.remove_copy(str(copy))
    assert removed is not None and removed.only_there and (in_trash(copy) / "data" / "2999").exists()
    copy = Path(await git_work.make_copy(str(repo), "film"))
    (copy / "data").mkdir()
    for folder in (repo, copy):
        with (folder / "data" / "film").open("wb") as film:
            film.truncate(50_000_000)
    assert await git_work.remove_copy(str(copy)) == git_work.Removed(only_there="data/film", in_trash=True)


async def test_nested_repository_is_not_just_a_pointer(repo: Path) -> None:
    copy = Path(await git_work.make_copy(str(repo), "nested"))
    inner = copy / "inner"
    inner.mkdir()
    git(inner, "init", "-q")
    (inner / "work").write_text("the only copy\n")
    git(inner, "add", "work")
    git(inner, "commit", "-qm", "Inner")
    # A commit in there would not help, there is nothing to commit.
    with pytest.raises(GitProblem, match="^inner .* Move it out"):
        await git_work.commit(str(copy), "Outer")
    assert not git(copy, "diff", "--cached", "--name-only")
    git(copy, "add", "inner")
    git(copy, "commit", "-qm", "A pointer")
    assert not await git_work.remove_copy(str(copy), has_landed=True)
    assert await git_work.why_keep_copy(str(copy)) == "it contains another Git repository"
    assert (inner / "work").read_text() == "the only copy\n"


async def test_dirty_submodule_is_not_committed_or_removed(repo: Path) -> None:
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(repo), "lib")
    git(repo, "commit", "-qm", "Module")
    copy = Path(await git_work.make_copy(str(repo), "module"))
    git(copy, "-c", "protocol.file.allow=always", "submodule", "update", "--init")
    git(copy, "config", "submodule.lib.ignore", "all")
    (copy / "lib" / "a.txt").write_text("inside\n")
    (copy / "a.txt").write_text("outside\n")
    with pytest.raises(GitProblem, match="^lib .* Commit changes there first"):
        await git_work.commit(str(copy), "Both")
    assert not await git_work.remove_copy(str(copy), has_landed=True)
    assert (copy / "lib" / "a.txt").read_text() == "inside\n"
    # Then it works.
    git(copy / "lib", "switch", "-qc", "inside")
    git(copy / "lib", "commit", "-qam", "Inside")
    git(copy, "config", "submodule.lib.ignore", "none")
    await git_work.commit(str(copy), "Both")
    assert git(copy, "rev-parse", "HEAD:lib") == git(copy / "lib", "rev-parse", "HEAD")
    assert not await git_work.remove_copy(str(copy), has_landed=True)


async def test_commits_everything_and_pushes(repo: Path) -> None:
    (repo / "a.txt").write_text("two\n")
    (repo / "new.txt").write_text("new\n")
    state = await git_work.state_of(str(repo))
    assert (state.branch, state.main_branch, state.unpushed) == ("main", "main", 0)
    name = await git_work.commit(str(repo), "Change the plums\n\nBecause.")
    assert len(name) == 40
    assert git(repo, "log", "-1", "--format=%H %B") == f"{name} Change the plums\n\nBecause."
    assert git(repo, "status", "--porcelain") == ""
    assert (await git_work.state_of(str(repo))).unpushed == 1
    await git_work.push(str(repo))
    assert (await git_work.state_of(str(repo))).unpushed == 0
    with pytest.raises(GitProblem, match="Nothing to commit"):
        await git_work.commit(str(repo), "Again")


@pytest.mark.parametrize("name", [".env", "src/.env.local", "id_ed25519", "server.pem"])
async def test_does_not_commit_secrets(repo: Path, name: str) -> None:
    (repo / name).write_text("TOKEN=1\n")
    with pytest.raises(GitProblem, match="may contain secrets"):
        await git_work.commit(str(repo), "All of it")
    assert git(repo, "log", "--oneline").count("\n") == 0
    assert git(repo, "diff", "--cached", "--name-only") == ""


async def test_never_pushes_over_others(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(tmp_path / "server.git"), str(other))
    (other / "c.txt").write_text("c\n")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "Theirs")
    git(other, "push", "-q")
    (repo / "a.txt").write_text("mine\n")
    await git_work.commit(str(repo), "Mine")
    with pytest.raises(GitProblem, match="The remote branch has newer commits"):
        await git_work.push(str(repo))


async def test_pull_requests_need_a_branch_and_github(repo: Path) -> None:
    with pytest.raises(GitProblem, match="Create a branch first"):
        await git_work.open_pull_request(str(repo), "Title", "", draft=False)
    assert await git_work.new_branch(str(repo), "Fix the plums!") == "fix-the-plums"
    with pytest.raises(GitProblem, match="GitHub"):
        await git_work.open_pull_request(str(repo), "Title", "", draft=False)
    git(repo, "switch", "-q", "--detach")
    with pytest.raises(GitProblem, match="isn’t on a branch"):
        await git_work.open_pull_request(str(repo), "Title", "", draft=False)


def test_what_github_says_is_not_what_git_says() -> None:
    said = "To get started with GitHub CLI, please run:  gh auth login\nAlternatively, populate the GH_TOKEN"
    assert "`gh auth login`" in git_work._said_by_gh(said) and "`git push`" not in git_work._said_by_gh(said)
    assert git_work._said_by_gh("a pull request already exists\n") == "a pull request already exists"
    assert git_work._said_by_gh("\n")


async def test_says_how_long_it_waited(tmp_path: Path) -> None:
    slow = script_program(tmp_path / "sleep", f"#!{sys.executable}\nimport time\ntime.sleep(9)\n")
    with pytest.raises(GitProblem, match=rf"^{slow.name} timed out after 1 s\.$"):
        await git_run.run([str(slow), "9"], tmp_path, limit=1)
    program = script_program(tmp_path / "lms", f"#!{sys.executable}\nimport time\ntime.sleep(9)\n")
    client = LMStudioClient("http://127.0.0.1:9")
    client._require_local_cli = lambda: str(program)  # type: ignore[method-assign]
    with pytest.raises(TimeoutError, match=r"^`lms ps` timed out after 1 s\.$"):
        await client._run_lms(["ps"], timeout=1.0)


async def test_pull_request(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    programs = tmp_path / "bin"
    programs.mkdir()
    script_program(programs / "gh", f"""#!{sys.executable}
import pathlib, sys
said, body = pathlib.Path({str(tmp_path / "said")!r}), pathlib.Path({str(tmp_path / "body")!r})
with said.open("a") as file:
    print(*sys.argv[1:], file=file)
if sys.argv[2] == "create":
    body.write_bytes(sys.stdin.buffer.read())
    print("https://github.com/me/plums/pull/7")
elif body.is_file():
    print('{{"url":"https://github.com/me/plums/pull/7","number":7,"state":"OPEN","title":"Plums"}}')
else:
    sys.exit(1)
""")

    async def path() -> str:
        git_bin = Path(shutil.which("git") or "/usr/bin/git").parent
        return os.pathsep.join([str(programs), str(git_bin), *(("/usr/bin", "/bin") if os.name != "nt" else (os.environ["PATH"],))])

    for place in (git_work, git_run):
        monkeypatch.setattr(place, "search_path", path)
    # Named like GitHub, but it ends up in the folder next door.
    git(repo, "remote", "set-url", "origin", "https://key@github.com/me/plums.git")
    git(repo, "config", f"url.{tmp_path.as_posix()}/server.git.insteadOf", "https://key@github.com/me/plums.git")
    monkeypatch.setattr(git_work, "_plain_remote", lambda _: "github.com/me/plums")
    await git_work.new_branch(str(repo), "riper")
    (repo / "a.txt").write_text("ripe\n")
    await git_work.commit(str(repo), "Riper")
    made = await git_work.open_pull_request(str(repo), "Plums", "They are riper.", draft=True)
    assert (made.number, made.state) == (7, "OPEN")
    assert (tmp_path / "body").read_text() == "They are riper."
    said = (tmp_path / "said").read_text()
    assert "--head riper --draft" in said
    assert "riper" in git(tmp_path / "server.git", "branch")


def test_hides_passwords_in_addresses() -> None:
    plain = git_work._plain_remote
    assert plain("https://me:secret@github.com/me/plums.git") == "github.com/me/plums"
    assert plain("git@github.com:me/plums.git") == "github.com/me/plums"
    assert plain("ssh://git@host.net/x/y") == "host.net/x/y"
    assert plain(None) is None


@pytest.mark.parametrize(
    ("address", "shown"),
    [
        ("https://sam:p@ss@github.com/org/repo.git", "github.com/org/repo"),
        ("ssh://git@github.com:22/org/repo.git", "github.com/org/repo"),
        ("git@github.com:org/repo.git", "github.com/org/repo"),
    ],
)
def test_addresses_as_shown(address: str, shown: str) -> None:
    assert git_work._plain_remote(address) == shown


def test_names_of_branches() -> None:
    assert branch_name("Fix the Login, please!") == "fix-the-login-please"
    assert branch_name("feature/new thing") == "feature/new-thing"
    assert branch_name("--upload-pack=x") == "upload-pack-x"
    assert branch_name("../..") == "" and branch_name("ä ö") == ""


async def test_git_can_vanish_during_an_update_and_come_back(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    programs = tmp_path / "updating"
    programs.mkdir()
    (repo / "a.txt").write_text("still mine\n")
    key = "artichoke-plums-and-peppers"
    (repo / ".env").write_text(f"BILLING_KEY={key}\n")
    search = SearchIndex(Database(tmp_path / "search.db"))

    async def path() -> str:
        return str(programs)

    monkeypatch.setattr(git_run, "search_path", path)
    for _ in range(2):
        assert await git_run.ask(repo, "rev-parse", "--show-toplevel") is None
        with pytest.raises(GitProblem, match="Git couldn’t start"):
            await git_work.make_copy(str(repo), "waiting")
        await search.prepare_session("waiting", (str(repo / "src"),), replace=True)
        assert key not in search.scrub("waiting", f"I saw {key}")
        (programs / "git").touch()
    (programs / "git").unlink()
    binary = shutil.which("git")
    assert binary
    if sys.platform == "win32":
        programs = Path(binary).parent
    else:
        (programs / "git").symlink_to(binary)
    assert await git_run.ask(repo, "rev-parse", "--show-toplevel") == str(repo.resolve())
    assert (repo / "a.txt").read_text() == "still mine\n"


async def test_a_copy_of_its_own(repo: Path) -> None:
    (repo / "a.txt").write_text("not committed\n")
    place = Path(await git_work.make_copy(str(repo / "src"), "abcdef-123"))
    assert place.name == "src" and place.parent.name == "plums-abcdef"
    copy = place.parent
    assert (copy / "a.txt").read_text() == "one\n"
    assert (repo / "a.txt").read_text() == "not committed\n"
    state = await git_work.state_of(str(copy))
    assert state.is_own_copy and state.branch == "hyg/abcdef"
    await git_work.name_copy(str(copy), "abcdef-123", "Make the plums/apples riper, all of them")
    assert (await git_work.state_of(str(copy))).branch == "hyg/make-the-plums-apples-riper-all"

    # With work in it, it stays. Without, it goes, and its branch with it.
    (copy / "a.txt").write_text("mine\n")
    assert await git_work.remove_copy(str(copy)) is None and copy.exists()
    await git_work.commit(str(copy), "Mine")
    assert "commits" in (await git_work.why_keep_copy(str(copy)) or "")
    assert await git_work.remove_copy(str(copy)) is None
    git(copy, "reset", "-q", "--hard", "main")
    assert await git_work.remove_copy(str(copy)) == git_work.Removed()
    assert not copy.exists() and "hyg/" not in git(repo, "branch")
    # What is not one of ours is never removed.
    assert await git_work.remove_copy(str(repo)) is None and repo.exists()


async def test_brings_the_work_back(repo: Path) -> None:
    copy = await git_work.make_copy(str(repo), "abcdef-123")
    with pytest.raises(GitProblem, match="is already up to date"):
        await git_work.bring_back(copy, str(repo))
    (Path(copy) / "a.txt").write_text("from the copy\n")
    with pytest.raises(GitProblem, match="Commit the changes first"):
        await git_work.bring_back(copy, str(repo))
    await git_work.commit(copy, "In the copy")
    state = await git_work.state_of(copy, copy_of=str(repo))
    assert (state.original_branch, state.ahead_of_original) == ("main", 1)

    # Work that is not committed is never written over.
    (repo / "a.txt").write_text("not committed\n")
    with pytest.raises(GitProblem, match="Uncommitted changes"):
        await git_work.bring_back(copy, str(repo))
    assert (repo / "a.txt").read_text() == "not committed\n"

    # Neither is anything merged by halves.
    await git_work.commit(str(repo), "Another way")
    with pytest.raises(GitProblem, match="Clash in a.txt"):
        await git_work.bring_back(copy, str(repo))
    assert (repo / "a.txt").read_text() == "not committed\n"
    assert git(repo, "status", "--porcelain") == ""

    git(repo, "reset", "-q", "--hard", "HEAD~1")
    (repo / "mine.txt").write_text("stays\n")
    assert await git_work.bring_back(copy, str(repo)) == "main"
    assert (repo / "a.txt").read_text() == "from the copy\n"
    assert (repo / "mine.txt").read_text() == "stays\n"
    assert (await git_work.state_of(copy, copy_of=str(repo))).ahead_of_original == 0

    # Which of the two has no branch decides where the person has to go.
    git(repo, "switch", "-q", "--detach")
    with pytest.raises(GitProblem, match=f"^{repo.name} isn’t on a branch"):
        await git_work.bring_back(copy, str(repo))
    git(repo, "switch", "-q", "main")
    git(Path(copy), "switch", "-q", "--detach")
    with pytest.raises(GitProblem, match="^The copy isn’t on a branch"):
        await git_work.bring_back(copy, str(repo))


async def test_puts_the_files_back(repo: Path) -> None:
    (repo / "a.txt").write_text("changed before\n")
    (repo / "mine.txt").write_text("mine\n")
    (repo / "build").mkdir()
    (repo / "build" / "x").write_text("ignored\n")
    git(repo, "add", "a.txt")
    before = git(repo, "status", "--porcelain")
    assert await git_work.take_snapshot(str(repo), "s1", "m1")
    assert git(repo, "status", "--porcelain") == before, "A snapshot changes nothing"
    assert git(repo, "stash", "list") == ""

    (repo / "a.txt").write_text("spoiled\n")
    (repo / "mine.txt").unlink()
    (repo / "src" / "b.txt").unlink()
    (repo / "deep" / "er").mkdir(parents=True)
    (repo / "deep" / "er" / "ü [new].txt").write_text("new\n")
    (repo / "build" / "x").write_text("still ignored\n")

    seen = await git_work.look_back(str(repo), "s1", "m1")
    assert {f.path: f.change for f in seen.files} == {
        "a.txt": "back",
        "mine.txt": "back",
        "src/b.txt": "back",
        "deep/er/ü [new].txt": "removed",
    }
    assert (repo / "a.txt").read_text() == "spoiled\n", "Looking changes nothing"
    await git_work.go_back(str(repo), "s1", "m1")
    assert (repo / "a.txt").read_text() == "changed before\n"
    assert (repo / "mine.txt").read_text() == "mine\n"
    assert (repo / "src" / "b.txt").exists() and not (repo / "deep").exists()
    assert (repo / "build" / "x").read_text() == "still ignored\n"
    assert git(repo, "log", "--oneline").count("\n") == 0

    # And that can be taken back too.
    await git_work.go_back(str(repo), "s1", "undo")
    assert (repo / "a.txt").read_text() == "spoiled\n"
    assert (repo / "deep" / "er" / "ü [new].txt").exists() and not (repo / "mine.txt").exists()

    await git_work.forget_snapshots(str(repo), "s1")
    with pytest.raises(GitProblem, match="no longer available"):
        await git_work.look_back(str(repo), "s1", "m1")


async def test_puts_back_only_its_own_folder(repo: Path) -> None:
    await git_work.take_snapshot(str(repo / "src"), "s1", "m1")
    (repo / "a.txt").write_text("someone else\n")
    (repo / "src" / "b.txt").write_text("spoiled\n")
    seen = await git_work.go_back(str(repo / "src"), "s1", "m1")
    assert [f.path for f in seen.files] == ["b.txt"]
    assert (repo / "src" / "b.txt").read_text() == "b\n"
    assert (repo / "a.txt").read_text() == "someone else\n"


async def test_undo_to_an_empty_session_folder(tmp_path: Path) -> None:
    folder = tmp_path / "live"
    folder.mkdir()
    path = folder / "note.txt"
    assert await git_work.take_snapshot(str(folder), "s", "new")
    path.write_text("first")
    assert await git_work.take_snapshot(str(folder), "s", "filled")
    path.unlink()
    # The private index still has the note, the window session has nothing.
    assert await git_work.take_snapshot(str(folder), "s", "empty")
    path.write_text("second")
    for name in ("new", "empty"):
        await git_work.go_back(str(folder), "s", name)
        assert not list(folder.iterdir())
        await git_work.go_back(str(folder), "s", "undo")
        assert path.read_text() == "second"
    await git_work.go_back(str(folder), "s", "filled")
    assert path.read_text() == "first"


async def test_a_folder_without_git(tmp_path: Path) -> None:
    folder = tmp_path / "letters"
    (folder / "old").mkdir(parents=True)
    (folder / "node_modules").mkdir()
    for name in ("a.txt", "old/b.txt", ".env", "node_modules/c.js"):
        (folder / name).write_text(f"{name}\n")

    def there() -> dict[str, str]:
        return {str(p.relative_to(folder)): p.read_text() for p in sorted(folder.rglob("*")) if p.is_file()}

    before = there()
    assert await git_work.take_snapshot(str(folder), "s1", "m1") and there() == before
    assert not (await git_work.state_of(str(folder))).is_repo, "it still is a folder without Git"
    store = git_work._store_of(folder)
    kept = git(store, f"--git-dir={store}", "ls-tree", "-r", "--name-only", "refs/hypergravity/s1/m1")
    assert kept.split() == ["a.txt", "old/b.txt"], "no keys, and nothing that can be made again"

    (folder / "a.txt").write_text("changed\n")
    shutil.rmtree(folder / "old")
    (folder / "new.txt").write_text("new\n")
    (folder / ".env").write_text("another key\n")
    changed = there()
    asked = await git_work.look_back(str(folder), "s1", "m1")
    assert {file.path: file.change for file in asked.files} == {"a.txt": "back", "new.txt": "removed", "old/b.txt": "back"}
    await git_work.go_back(str(folder), "s1", "m1")
    assert there() == {**before, ".env": "another key\n"}
    await git_work.go_back(str(folder), "s1", "undo")
    assert there() == changed

    # The states of other sessions stay, and the store goes with the last one.
    await git_work.take_snapshot(str(folder), "s2", "m1")
    await git_work.forget_snapshots(str(folder), "s1")
    with pytest.raises(GitProblem, match="no longer available"):
        await git_work.look_back(str(folder), "s1", "m1")
    assert store.is_dir() and (await git_work.look_back(str(folder), "s2", "m1")).files == []
    await git_work.forget_snapshots(str(folder), "s2")
    assert not store.exists() and there() == changed


async def test_what_is_too_much_to_keep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "films"
    folder.mkdir()
    for number in range(4):
        (folder / f"{number}.txt").write_text("x" * 100)
    monkeypatch.setattr(git_work, "_MOST_KEPT_BYTES", 300)
    assert await git_work.take_snapshot(str(folder), "s1", "m1") is None
    monkeypatch.setattr(git_work, "_MOST_KEPT_BYTES", 1000)
    monkeypatch.setattr(git_work, "_MOST_KEPT_FILES", 3)
    assert await git_work.take_snapshot(str(folder), "s1", "m1") is None
    monkeypatch.setattr(git_work, "_MOST_KEPT_FILES", 4)
    assert await git_work.take_snapshot(str(folder), "s1", "m1")
    # Nobody looks through a whole home folder.
    monkeypatch.setenv("HOME", str(folder))
    assert await git_work.take_snapshot(str(folder), "s1", "m2") is None


@pytest.fixture
def client(tmp_path: Path, repo: Path) -> Iterator[TestClient]:
    app = create_app(
        config=ServerConfig(token=KEY, default_workspace=str(repo)),
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        yield client


def test_over_the_api(client: TestClient, repo: Path) -> None:
    made = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    copy = Path(made["workspace_path"])
    assert made["copy_of"] == str(repo) and copy != repo
    base = f"/api/sessions/{made['id']}"
    assert client.get(f"{base}/git").json()["is_own_copy"] is True
    assert client.patch(base, json={"workspace_path": str(repo)}).status_code == 409

    (copy / "a.txt").write_text("two\n")
    answer = client.post(f"{base}/git/commit", json={"message": "Two", "push": True}).json()
    assert answer["commit"] and answer["pushed"].endswith("hyg/" + made["id"].replace("-", "")[:6])
    again = client.post(f"{base}/git/commit", json={"message": "Two"})
    assert again.status_code == 409 and "Nothing to commit" in again.json()["detail"]
    assert client.get(f"{base}/restore", params={"message_id": "x"}).status_code == 409
    assert client.get(f"{base}/restore", params={"message_id": "../x"}).status_code == 422

    (copy / "a.txt").write_text("three\n")
    gone = client.delete(base).json()
    assert gone["deleted"] and "uncommitted" in gone["kept"] and copy.exists()

    made = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    assert client.delete(f"/api/sessions/{made['id']}").json() == {"deleted": True}
    assert not Path(made["workspace_path"]).exists()


def test_says_that_a_copy_is_still_there(client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    made = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()

    async def nothing(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr("hypergravity_server.main.remove_copy", nothing)
    gone = client.delete(f"/api/sessions/{made['id']}").json()
    assert gone == {"deleted": True, "kept": f"Couldn’t remove the copy. It’s still at {made['workspace_path']}."}


def test_a_copy_needs_git(client: TestClient, tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    answer = client.post("/api/sessions", json={"workspace_path": str(plain), "own_copy": True})
    assert answer.status_code == 409 and "requires a Git project" in answer.json()["detail"]


def test_git_needs_the_key(client: TestClient) -> None:
    for path in ("git", "restore?message_id=x"):
        assert client.get(f"/api/sessions/x/{path}", headers={"Authorization": ""}).status_code == 401
    assert client.post("/api/sessions/x/git/push", headers={"Authorization": ""}).status_code == 401


# Found in a review


async def test_keeps_what_was_ignored_when_the_rules_change(repo: Path) -> None:
    (repo / ".gitignore").write_text("build/\n.env\nnode_modules/\n")
    (repo / "src" / ".gitignore").write_text("*.local\n")
    (repo / ".env").write_text("KEY=1\n")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "x.js").write_text("x\n")
    (repo / "src" / "a.local").write_text("mine\n")
    await git_work.take_snapshot(str(repo), "s", "one")
    (repo / ".gitignore").unlink()
    (repo / "src" / ".gitignore").unlink()
    (repo / "made.txt").write_text("made\n")
    asked = await git_work.look_back(str(repo), "s", "one")
    assert {f.path: f.change for f in asked.files} == {
        ".gitignore": "back", "src/.gitignore": "back", "made.txt": "removed",
    }  # fmt: skip
    await git_work.go_back(str(repo), "s", "one")
    assert (repo / ".env").read_text() == "KEY=1\n"
    assert (repo / "node_modules" / "x.js").exists()
    assert (repo / "src" / "a.local").exists()
    assert not (repo / "made.txt").exists()


async def test_large_files_are_left_alone(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(git_work, "_LARGEST_IN_SNAPSHOT", 100)
    (repo / "model [1].bin").write_text("x" * 200)
    kept = await git_work.take_snapshot(str(repo), "s", "one")
    assert kept and "model" not in git(repo, "ls-tree", "-r", "--name-only", kept)
    # Small now, so a comparison would say that it was not there before.
    (repo / "model [1].bin").write_text("x")
    (repo / "a.txt").write_text("two\n")
    done = await git_work.go_back(str(repo), "s", "one")
    assert [f.path for f in done.files] == ["a.txt"]
    assert (repo / "model [1].bin").read_text() == "x"


async def test_a_folder_becomes_a_file_again(repo: Path) -> None:
    await git_work.take_snapshot(str(repo), "s", "one")
    (repo / "a.txt").unlink()
    (repo / "a.txt").mkdir()
    (repo / "a.txt" / "inside.txt").write_text("in\n")
    await git_work.go_back(str(repo), "s", "one")
    assert (repo / "a.txt").read_text() == "one\n"
    await git_work.go_back(str(repo), "s", "undo")
    assert (repo / "a.txt" / "inside.txt").read_text() == "in\n"


async def test_leaves_other_repositories_inside_alone(repo: Path) -> None:
    await git_work.take_snapshot(str(repo), "s", "one")
    inner = repo / "inner"
    inner.mkdir()
    git(inner, "init", "-q")
    (inner / "x.txt").write_text("x\n")
    git(inner, "add", "-A")
    git(inner, "commit", "-qm", "Inner")
    assert (await git_work.go_back(str(repo), "s", "one")).files == []
    assert (inner / "x.txt").exists()


async def test_a_look_does_not_start_programs(repo: Path, tmp_path: Path) -> None:
    trap = tmp_path / "trap.sh"
    trap.write_text(f"#!/bin/sh\ntouch {tmp_path}/sprung\n")
    trap.chmod(0o755)
    git(repo, "config", "core.fsmonitor", str(trap))
    await git_work.state_of(str(repo))
    await git_work.take_snapshot(str(repo), "s", "one")
    assert not (tmp_path / "sprung").exists()


async def test_commits_only_its_own_folder(repo: Path) -> None:
    (repo / "a.txt").write_text("staged elsewhere\n")
    git(repo, "add", "a.txt")
    (repo / "src" / "new.txt").write_text("new\n")
    await git_work.commit(str(repo / "src"), "Only here")
    assert git(repo, "show", "--name-only", "--format=", "HEAD") == "src/new.txt"
    assert git(repo, "diff", "--cached", "--name-only") == "a.txt"


async def test_does_not_commit_secrets_added_by_hand(repo: Path) -> None:
    (repo / ".env").write_text("KEY=1\n")
    git(repo, "add", ".env")
    with pytest.raises(GitProblem, match="secrets"):
        await git_work.commit(str(repo), "Oops")


async def test_does_not_commit_secrets_that_git_knows_by_name(repo: Path) -> None:
    (repo / ".env").write_text("KEY=1\n")
    git(repo, "add", "--intent-to-add", ".env")
    for only in (None, [".env"]):
        with pytest.raises(git_work.LooksSecret):
            await git_work.commit(str(repo), "Everything", only=only)
    assert git(repo, "log", "--format=%s").splitlines()[0] != "Everything"


async def test_never_commits_both_sides_of_a_clash(repo: Path) -> None:
    git(repo, "switch", "-qc", "other")
    (repo / "same.txt").write_text("theirs\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Theirs")
    git(repo, "switch", "-q", "-")
    (repo / "same.txt").write_text("ours\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Ours")
    code, _, _ = await git_run.run(["git", "merge", "-q", "other"], repo)
    assert code == 1
    for only in (None, ["same.txt"]):
        with pytest.raises(git_work.BothSides) as thrown:
            await git_work.commit(str(repo), "Both", only=only)
        assert thrown.value.files == ["same.txt"]
    (repo / "same.txt").write_text("ours and theirs\n")
    await git_work.commit(str(repo), "Both")
    assert len(git(repo, "log", "-1", "--format=%P").split()) == 2


async def test_no_commit_without_a_branch(repo: Path) -> None:
    git(repo, "checkout", "-q", "--detach")
    (repo / "a.txt").write_text("two\n")
    with pytest.raises(GitProblem, match="isn’t on a branch"):
        await git_work.commit(str(repo), "Lost")
    await git_work.new_branch(str(repo), "found")
    await git_work.commit(str(repo), "Kept")


async def test_pushes_to_the_server_of_the_branch(repo: Path, tmp_path: Path) -> None:
    fork = tmp_path / "fork.git"
    subprocess.run(["git", "init", "-q", "--bare", str(fork)], check=True)
    git(repo, "remote", "add", "fork", str(fork))
    git(repo, "switch", "-qc", "topic")
    git(repo, "push", "-qu", "fork", "topic")
    (repo / "a.txt").write_text("two\n")
    await git_work.commit(str(repo), "Second")
    state = await git_work.state_of(str(repo))
    assert state.unpushed == 1 and state.remote and state.remote.endswith("fork")
    await git_work.push(str(repo))
    assert git(fork, "log", "-1", "--format=%s", "topic") == "Second"
    assert git(repo, "ls-remote", "origin", "topic") == ""


async def test_merging_leaves_what_is_staged_alone(repo: Path) -> None:
    copy = await git_work.make_copy(str(repo), "abcdef12")
    (Path(copy) / "c.txt").write_text("c\n")
    await git_work.commit(copy, "In the copy")
    (repo / "b.txt").write_text("mine\n")
    git(repo, "commit", "--allow-empty", "-qm", "Both went on")
    git(repo, "add", "b.txt")
    with pytest.raises(GitProblem, match="Uncommitted changes"):
        await git_work.bring_back(copy, str(repo))
    assert git(repo, "diff", "--cached", "--name-only") == "b.txt"
    assert git(repo, "log", "-1", "--format=%s") == "Both went on"


async def test_half_a_merge_is_undone(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("first.txt", "gone.txt", "shut/x.txt", "z/last.txt", "wide.txt"):
        (repo / name).parent.mkdir(exist_ok=True)
        (repo / name).write_text(f"{name}\n" * 3)
    (repo / "link").symlink_to("a.txt")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Before")
    copy = Path(await git_work.make_copy(str(repo), "abcdef12"))
    for name in ("first.txt", "shut/x.txt", "z/last.txt", "new/deep/n.txt", "wide.txt"):
        (copy / name).parent.mkdir(parents=True, exist_ok=True)
        (copy / name).write_text("ä longer than before\n" * 9)
    (copy / "gone.txt").unlink()
    (copy / "link").unlink()
    (copy / "link").symlink_to("first.txt")
    await git_work.commit(str(copy), "In the copy")
    (repo / "b.txt").write_text("open\n")
    tip = git(repo, "rev-parse", "HEAD")
    run = git_merge.run

    async def and_then(argv: list[str], *args: object, **more: object) -> tuple[int, str, str]:
        """The disk was full in the middle of a file, and somebody else writes to another one at once."""
        result = await run(argv, *args, **more)  # type: ignore[arg-type]
        if "--ff-only" in argv and result[0]:
            (repo / "wide.txt").write_bytes("ä longer than before\nä".encode()[:-1])
            (repo / "z" / "last.txt").write_text("by hand\n")
        return result

    monkeypatch.setattr(git_merge, "run", and_then)
    (repo / "shut").chmod(0o555)
    try:
        with pytest.raises(GitProblem, match="Permission denied") as thrown:
            await git_merge.put_into(str(copy), "main", tip)
    finally:
        (repo / "shut").chmod(0o755)
    assert not isinstance(thrown.value, git_merge.InTheWay)
    assert git(repo, "rev-parse", "HEAD") == tip and not (repo / "new").exists()
    assert git(repo, "status", "--porcelain").split() == ["M", "z/last.txt", "??", "b.txt"]
    git(repo, "checkout", "z/last.txt")
    await git_merge.put_into(str(copy), "main", tip)
    assert git(repo, "status", "--porcelain") == "?? b.txt" and git(repo, "rev-parse", "HEAD^{tree}") == git(copy, "rev-parse", "HEAD^{tree}")


async def test_the_other_side_is_described_by_names_and_not_by_patterns(repo: Path) -> None:
    git(repo, "checkout", "-qb", "side")
    odd = "[a].txt" if sys.platform == "win32" else ":(glob)*"  # Each of them is a pattern for the other name too.
    for name in (odd, "a.txt"):
        (repo / name).write_text("changed\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", f"Change {name}")
    git(repo, "checkout", "-q", "main")
    assert await git_merge.titles_of(str(repo), "side", [odd]) == [f"Change {odd}"]


async def test_keeps_a_copy_with_commits_whatever_the_branches_are_called(repo: Path) -> None:
    git(repo, "remote", "remove", "origin")
    git(repo, "branch", "-m", "main", "odd-name")
    copy = await git_work.make_copy(str(repo), "abcdef12")
    assert await git_work.why_keep_copy(copy) is None
    (Path(copy) / "c.txt").write_text("c\n")
    await git_work.commit(copy, "In the copy")
    assert await git_work.why_keep_copy(copy) == "it has commits that aren’t anywhere else"
    await git_work.bring_back(copy, str(repo))
    assert await git_work.remove_copy(copy)


async def test_make_copy_with_base_commit_and_branch_name(repo: Path) -> None:
    first = git(repo, "rev-parse", "HEAD")
    (repo / "a.txt").write_text("two\n")
    git(repo, "commit", "-qam", "Second")

    copy = Path(await git_work.make_copy(str(repo), "group-4a2b", base_commit=first, branch_name="hyg/group-4a2b"))
    assert (copy / "a.txt").read_text() == "one\n"
    assert git(copy, "rev-parse", "HEAD") == first
    assert git(copy, "symbolic-ref", "--short", "HEAD") == "hyg/group-4a2b"

    # A custom branch name stays as chosen instead of being renamed from the session title.
    await git_work.name_copy(str(copy), "group-4a2b", "Something else entirely")
    assert git(copy, "symbolic-ref", "--short", "HEAD") == "hyg/group-4a2b"

    with pytest.raises(GitProblem, match="already exists"):
        await git_work.make_copy(str(repo), "other-1234", branch_name="hyg/group-4a2b")
    with pytest.raises(GitProblem, match="Base commit"):
        await git_work.make_copy(str(repo), "bad-base", base_commit="deadbeefdeadbeef")
    with pytest.raises(GitProblem, match="Base commit"):
        await git_work.make_copy(str(repo), "flag-base", base_commit="-n")
    with pytest.raises(GitProblem, match="Enter a valid branch name"):
        await git_work.make_copy(str(repo), "empty-br", branch_name="...")

    assert await git_work.remove_copy(str(copy)) == git_work.Removed()


async def test_removal_checks_untracked_files_even_if_status_hides_them(repo: Path) -> None:
    copy = Path(await git_work.make_copy(str(repo), "hidden"))
    git(copy, "config", "status.showUntrackedFiles", "no")
    (copy / "notes").write_text("local\n")
    assert not git(copy, "status", "--porcelain")
    assert await git_work.remove_copy(str(copy), has_landed=True) is None
    assert (copy / "notes").read_text() == "local\n"


@pytest.mark.parametrize("kind", ["ignored", "oversize", "link", "ignored_child", "case"])
async def test_restore_does_not_overwrite_what_undo_could_not_save(
    repo: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    file = repo / "a.txt"
    assert await git_work.take_snapshot(str(repo), "s", "one")
    git(repo, "rm", "-q", "a.txt")
    if kind == "case":
        file = repo / "A.TXT"
    if kind == "oversize":
        monkeypatch.setattr(git_work, "_LARGEST_IN_SNAPSHOT", 4)
    else:
        (repo / ".gitignore").write_text(f"{file.name}\n")
        git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Leave it out")
    note = file
    if kind == "link":
        file.symlink_to("src/b.txt")
    else:
        if kind == "ignored_child":
            file.mkdir()
            note = file / "local"
        note.write_text("only here\n")
    with pytest.raises(GitProblem):
        await git_work.go_back(str(repo), "s", "one")
    if kind == "link":
        assert file.is_symlink() and os.readlink(file) == "src/b.txt"
    else:
        assert note.read_text() == "only here\n"


@pytest.mark.parametrize(("name", "deleted"), [("a.txt", False), pytest.param("new\nnotes", False, marks=LINE_IN_NAME), ("a.txt", True)])
async def test_restore_refuses_an_edit_after_undo_was_saved(
    repo: Path, monkeypatch: pytest.MonkeyPatch, name: str, deleted: bool
) -> None:
    assert await git_work.take_snapshot(str(repo), "s", "one")
    file = repo / name
    file.write_text("before\n")
    run = git_work._do

    async def edit_after_save(folder: str, *args: str, **kwargs: object) -> str:
        result = await run(folder, *args, **kwargs)
        if args[:2] == ("update-ref", "refs/hypergravity/s/undo"):
            if deleted:
                file.unlink()
            else:
                file.write_text("edited during restore\n")
        return result

    monkeypatch.setattr(git_work, "_do", edit_after_save)
    with pytest.raises(GitProblem):
        await git_work.go_back(str(repo), "s", "one")
    if deleted:
        assert not file.exists()
    else:
        assert file.read_text() == "edited during restore\n"


@pytest.mark.parametrize("name", ["  draft", "src/b.txt"])
async def test_restore_protects_ignored_names_and_their_parents(repo: Path, name: str) -> None:
    file = repo / name
    if not file.exists():
        file.write_text("before\n")
    assert await git_work.take_snapshot(str(repo), "s", "one")
    if name.startswith("src/"):
        git(repo, "rm", "-qr", "src")
    else:
        file.unlink()
    note = repo / name.split("/")[0]
    (repo / ".gitignore").write_text(f"/{note.name}\n")
    note.write_text("only here\n")
    with pytest.raises(GitProblem):
        await git_work.go_back(str(repo), "s", "one")
    assert note.read_text() == "only here\n"


async def test_restore_in_a_subfolder_leaves_the_real_index_and_siblings_alone(repo: Path) -> None:
    folder = repo / "src"
    assert await git_work.take_snapshot(str(folder), "s", "one")
    odd = "Scope [v1] notes" if sys.platform == "win32" else "Scope [v1]\nnotes"
    (folder / odd).write_text("here\n")
    (repo / odd).write_text("sibling\n")
    (folder / "b.txt").write_text("staged\n")
    git(repo, "add", "src/b.txt")
    (folder / "b.txt").write_text("later\n")
    staged = git(repo, "write-tree")
    await git_work.go_back(str(folder), "s", "one")
    assert not (folder / odd).exists() and (repo / odd).read_text() == "sibling\n"
    assert (folder / "b.txt").read_text() == "b\n"
    assert git(repo, "write-tree") == staged
    await git_work.go_back(str(folder), "s", "undo")
    assert (folder / odd).read_text() == "here\n"
    assert (folder / "b.txt").read_text() == "later\n"
    assert git(repo, "write-tree") == staged


async def test_failed_undo_can_be_retried_after_moving_an_ignored_file(repo: Path) -> None:
    assert await git_work.take_snapshot(str(repo), "s", "one")
    note = repo / "notes"
    note.write_text("saved only in undo\n")
    await git_work.go_back(str(repo), "s", "one")
    assert not note.exists()
    (repo / ".gitignore").write_text("notes\n")
    note.write_text("private\n")
    with pytest.raises(GitProblem):
        await git_work.go_back(str(repo), "s", "undo")
    assert note.read_text() == "private\n"
    note.rename(repo.parent / "notes-saved")
    await git_work.go_back(str(repo), "s", "undo")
    assert note.read_text() == "saved only in undo\n"


async def test_repeated_restore_does_not_replace_the_previous_undo(repo: Path) -> None:
    assert await git_work.take_snapshot(str(repo), "s", "one")
    note = repo / "notes"
    note.write_text("saved only in undo\n")
    await git_work.go_back(str(repo), "s", "one")
    assert not note.exists()
    assert not (await git_work.go_back(str(repo), "s", "one")).files
    await git_work.go_back(str(repo), "s", "undo")
    assert note.read_text() == "saved only in undo\n"


@pytest.mark.parametrize("edited", [False, True])
async def test_undo_removes_only_the_unchanged_file_that_restore_created(repo: Path, edited: bool) -> None:
    assert await git_work.take_snapshot(str(repo), "s", "one")
    git(repo, "rm", "-q", "a.txt")
    (repo / ".gitignore").write_text("a.txt\nsaved\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Local files")
    (repo / "saved").write_text("private\n")
    file = repo / "a.txt"
    await git_work.go_back(str(repo), "s", "one")
    assert file.read_text() == "one\n"
    if edited:
        file.write_text("edited by hand\n")
    await git_work.go_back(str(repo), "s", "undo")
    if edited:
        assert file.read_text() == "edited by hand\n"
    else:
        assert not file.exists()
    assert (repo / "saved").read_text() == "private\n"


async def test_undo_only_reverses_the_restore_and_a_retry_changes_nothing(repo: Path) -> None:
    assert await git_work.take_snapshot(str(repo), "s", "one")
    (repo / "note").write_text("only in undo")
    await git_work.go_back(str(repo), "s", "one")
    (repo / "a.txt").write_text("from another session")
    (repo / "new").write_text("mine")
    (repo / "src" / "b.txt").unlink()

    preview = await git_work.look_back(str(repo), "s", "undo")
    assert [f.path for f in preview.files] == ["note"]
    assert (await git_work.go_back(str(repo), "s", "undo")).files == preview.files
    assert not (await git_work.go_back(str(repo), "s", "undo")).files
    assert (repo / "note").read_text() == "only in undo"
    assert (repo / "new").read_text() == "mine"
    assert (repo / "a.txt").read_text() == "from another session"
    assert not (repo / "src" / "b.txt").exists()


async def test_a_failed_checkout_does_not_spend_undo(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert await git_work.take_snapshot(str(repo), "s", "one")
    (repo / "a.txt").write_text("only in undo")
    await git_work.go_back(str(repo), "s", "one")

    async def disk_full(folder: str, found: git_work.Restore, then: str) -> None:
        raise GitProblem("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(git_work, "_apply_restore", disk_full)
        with pytest.raises(GitProblem, match="disk full"):
            await git_work.go_back(str(repo), "s", "undo")
    await git_work.go_back(str(repo), "s", "undo")
    assert (repo / "a.txt").read_text() == "only in undo"
