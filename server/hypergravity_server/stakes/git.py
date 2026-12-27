"""Git. What it can bring back is not lost, so commits, branches and stashes are part of the work. What goes to a server,
what is thrown away for good, and settings that make Git start a program are not."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from .files import NUMBER, UNKNOWN, Arg
from .options import Given
from .shell import Unclear

if TYPE_CHECKING:
    from .programs import Call

# Settings that only change how something looks or is named. All others can start a program or lead somewhere else.
_FINE_KEYS = re.compile(
    r"color\..*|column\..*|advice\..*|user\.(?:name|email)|author\.(?:name|email)|committer\.(?:name|email)|init\.defaultbranch|"
    r"core\.(?:quotepath|autocrlf|eol|safecrlf|whitespace|abbrev|precomposeunicode|ignorecase|commentchar|filemode|logallrefupdates|preloadindex)|"
    r"log\..*|diff\.(?:algorithm|renames|renamelimit|context|colormoved|colormovedws|mnemonicprefix|noprefix|interhunkcontext|wserrorhighlight|statgraphwidth)|"
    r"pull\.(?:rebase|ff)|rebase\.(?:autosquash|autostash|updaterefs)|merge\.(?:conflictstyle|ff|renames|stat|log)|push\.(?:default|autosetupremote|followtags)|"
    r"fetch\.(?:prune|parallel|prunetags)|commit\.(?:gpgsign|verbose|cleanup)|tag\.(?:sort|gpgsign)|branch\.sort|status\..*|grep\.(?:linenumber|column|patterntype|extendedregexp)|"
    r"gc\.auto|maintenance\.auto|protocol\.version|safe\.directory|rerere\.enabled|blame\..*|format\.pretty|help\.autocorrect|index\.version|feature\..*|"
    r"submodule\.(?:recurse|fetchjobs)|stash\..*|versionsort\..*|http\.(?:postbuffer|lowspeed\w+|version)|checkout\.defaultremote|apply\.whitespace|"
    r"branch\.[\w./-]+\.(?:description|merge|rebase|remote)",
    re.I,
)
_VALUE_KEYS = {"core.pager": r"|cat|less", "core.fsmonitor": r"|false|0|true", "core.hookspath": r"/dev/null", "core.editor": r"true|:",
               "core.askpass": r"|true", "credential.helper": r"", "diff.external": r"", "sequence.editor": r"true|:"}  # fmt: skip
_KNOWN_HOSTS = re.compile(r"(?:https://|ssh://git@|git@)(?:github\.com|gitlab\.com|bitbucket\.org|codeberg\.org)[/:][\w.~-]+/[\w./~-]+")
_FORMATS = "--format= --pretty? --date= --abbrev? --author= --since= --until= --after= --before= --grep= -n= -L= -S= -G= -U= --max-count= --skip= --stat? --output> --ext-diff! -O<"
_FILES = "--exclude= -x= --exclude-from< -X< --exclude-per-directory= --format="

# Which subcommands only read, with those of their options that take a value or do more.
_READS = {
    "status": "* --ignored? -u? --untracked-files? --porcelain? --column?",
    "log": "* " + _FORMATS, "show": "* " + _FORMATS, "diff": "* " + _FORMATS, "whatchanged": "* " + _FORMATS, "shortlog": "* " + _FORMATS + " -w?",
    "diff-tree": "* " + _FORMATS, "diff-index": "* " + _FORMATS, "diff-files": "* " + _FORMATS, "range-diff": "* " + _FORMATS, "reflog": "* " + _FORMATS,
    "blame": "* -L= --ignore-rev= --ignore-revs-file< --contents< -S<", "annotate": "* -L=", "describe": "* --match= --exclude= --abbrev= --candidates=",
    "rev-parse": "* --default= --prefix= --git-path=", "rev-list": "* " + _FORMATS, "ls-files": "* " + _FILES, "ls-tree": "*", "cat-file": "* --batch? --filters! --textconv!",
    "grep": "* -e= -f< -A= -B= -C= -m= --max-depth= --threads= --color? -O! --open-files-in-pager! --context= --max-count=", "merge-base": "*", "name-rev": "* --refs=",
    "for-each-ref": "* --format= --sort= --count= --points-at= --merged? --no-merged? --contains?", "show-ref": "*", "show-branch": "*", "count-objects": "*",
    "check-ignore": "*", "check-attr": "*", "check-ref-format": "*", "check-mailmap": "*", "cherry": "*", "help": "*", "version": "*", "fsck": "* --lost-found!",
    "verify-commit": "*", "verify-tag": "*", "var": "*", "merge-tree": "*", "patch-id": "*", "diff-pairs": "*", "get-tar-commit-id": "*", "stripspace": "*",
}  # fmt: skip
# Which only change what Git can bring back: commits, branches, the list of files. They may run the hooks of the project.
_KEEPS = {
    "add": "-AuvnfpNi --all --update --verbose --dry-run --force --intent-to-add --patch --renormalize --chmod= --ignore-errors --no-all --sparse -e! --pathspec-from-file<",
    "commit": "-avqnespS? -m= -F< -C= -c= -t< -u? --all --message= --file< --amend --no-edit --edit --allow-empty --allow-empty-message --no-verify --verbose --quiet "
              "--signoff --author= --date= --fixup= --squash= --reuse-message= --reset-author --dry-run --only --include --no-gpg-sign --gpg-sign? --trailer= --short "
              "--porcelain --cleanup= --no-post-rewrite --status --no-status --template< --patch --untracked-files? --pathspec-from-file<",
    "merge": "-qvnS? -m= -X= -s= -F< --no-ff --ff --ff-only --squash --no-commit --commit --no-edit --edit --abort --continue --quit --stat --no-stat --strategy= "
             "--strategy-option= --message= --allow-unrelated-histories --autostash --no-autostash --no-verify --log? --quiet --verbose",
    "rebase": "-iqvfmpr -X= -s= --onto= --continue --abort --skip --quit --autostash --no-autostash --autosquash --no-autosquash --interactive --quiet --verbose --root "
              "--strategy= --strategy-option= --keep-empty --no-keep-empty --force-rebase --no-ff --update-refs --no-update-refs --keep-base --rebase-merges? --no-rebase-merges "
              "--stat --no-stat --fork-point --no-fork-point --show-current-patch --reapply-cherry-picks --empty= --no-verify --signoff --edit-todo! --exec! -x!",
    "cherry-pick": "-nxesS? -m= -X= --no-commit --continue --abort --skip --quit --edit --no-edit --mainline= --strategy= --strategy-option= --signoff --ff --allow-empty "
                   "--keep-redundant-commits --empty=",
    "revert": "-nesS? -m= -X= --no-commit --continue --abort --skip --quit --edit --no-edit --mainline= --strategy= --strategy-option= --signoff",
    "am": "-3sikqu -p= --abort --continue --skip --quit --3way --signoff --keep-cr --reject --quiet --show-current-patch? --directory= --include= --exclude= --whitespace=",
    "notes": "-f -m= -F< --ref= --force --message=", "mv": "-fknv --force --dry-run --verbose", "init": "-qb= --quiet --initial-branch= --bare --shared? --object-format=",
    "gc": "-q --auto --quiet --aggressive --no-prune --keep-largest-pack", "repack": "-adlqAkfF --quiet", "pack-refs": "--all --prune --no-prune", "maintenance": "-q --auto --quiet --task=",
    "rerere": "", "hash-object": "-wt= --stdin --path= --no-filters --literally --stdin-paths", "update-index": "-q --refresh --really-refresh --assume-unchanged --no-assume-unchanged "
    "--skip-worktree --no-skip-worktree --chmod= --add --remove --force-remove --again --unmerged --ignore-missing --ignore-submodules --split-index --untracked-cache --index-version=",
    "write-tree": "", "mailinfo": "", "sparse-checkout": "--cone --no-cone --stdin --sparse-index --no-sparse-index", "apply": "-vRqz3 -p= -C= --check --stat --numstat --summary --index "
    "--cached --3way --reverse --verbose --quiet --reject --directory= --include= --exclude= --whitespace= --recount --ignore-whitespace --ignore-space-change --allow-empty --apply "
    "--unidiff-zero --intent-to-add --binary --inaccurate-eof --ours --theirs",
}  # fmt: skip


def git(call: Call) -> Arg | None:
    given = call.split("-C= -c= -pP --paginate --no-pager --no-optional-locks --literal-pathspecs --glob-pathspecs --noglob-pathspecs --icase-pathspecs --no-replace-objects "
                       "--no-lazy-fetch --no-advice --git-dir= --work-tree= --namespace= --bare --version --help --html-path --man-path --info-path --exec-path "
                       "--list-cmds= -h -v", stops=True)  # fmt: skip
    for place in [*given.values("-C"), *given.values("--git-dir", "--work-tree")]:
        call.must_be_near(place)
        if not place.known and not place.made:
            raise Unclear("unknown_folder", place)
        folder = None if place.made else call.walk.files.at(place, call.state.folder)
        call = replace(call, state=replace(call.state, folder=folder))
    for setting in given.values("-c"):
        key, _, value = setting.partition("=")
        _setting(call, Arg(key, "=" in setting or setting.known), setting.rest(len(key) + 1))
    if not given.rest:
        return None
    start = call.state.folder
    if start is not None and start not in call.walk.files.made and (odd := call.walk.files.git.odd_setting(start)):
        raise Unclear("git_config", odd)
    name, args = given.rest[0], given.rest[1:]
    if not name.known:
        raise Unclear("unknown_value", call.where)
    call = replace(call, args=args)
    if args and args[0] in ("--help", "-h"):
        return None
    if name in _MORE:
        return _MORE[name](call)
    if name in _READS:
        found = call.split(_READS[name])
        if name in ("diff", "ls-files", "grep") and call.state.folder:
            _paths(call, found)
        return _printed(call, str(name), found)
    if name in _KEEPS:
        given = call.split(_KEEPS[name])
        if name == "init" and given.rest:
            call.walk.files.make_folder(given.rest[0], call.state.folder, call.where)
        _hooks(call, str(name))
        if name in ("merge", "cherry-pick", "revert", "am"):
            call.walk.files.is_other = True
        return None
    raise Unclear("unknown_option", f"git {name}")


def _paths(call: Call, given: Given) -> None:
    """git diff --no-index and the like read any two files."""
    if given.has("--no-index"):
        call.read(*given.rest)


def _printed(call: Call, name: str, given: Given) -> Arg:
    """What comes out, when it is names of files or a number."""
    if name == "ls-files" and not given.has("--format", "-s", "--stage", "-v", "-t", "--debug", "--eol") or given.has("--name-only") or name == "grep" and given.has(
            "-l", "-L", "--files-with-matches", "--name-only"):  # fmt: skip
        return call.names()
    if name == "rev-parse":
        if given.has("--show-toplevel") and call.state.folder and len(call.args) == 1:
            files = call.walk.files
            if files.git.folder() and files.is_inside(call.state.folder):  # type: ignore[arg-type]
                return Arg(str(files.project))
        if given.has("--git-dir", "--show-toplevel", "--git-common-dir", "--absolute-git-dir", "--show-cdup", "--show-prefix", "--git-path"):
            return UNKNOWN
        return Arg("", False, safe="name")  # a commit or a branch, and none of them can begin with a dash
    if name in ("merge-base", "rev-list", "describe", "for-each-ref", "log") and not given.has("--format", "--pretty", "--graph", "--oneline") or name == "log" and given.value(
            "--format", "--pretty") in ("%H", "%h", "format:%H", "format:%h", "%ct", "%at"):  # fmt: skip
        return Arg("", False, many=True, safe="number" if given.has("--count") else "name" if name != "log" or given.has("--format", "--pretty") else "")
    return NUMBER if given.has("--count") else UNKNOWN


def _hooks(call: Call, name: str) -> None:
    """Hooks are code of the project. Git runs them without a word."""
    starts = {"commit": "pre-commit|prepare-commit-msg|commit-msg|post-commit", "merge": "pre-merge-commit|commit-msg|post-merge", "rebase": "pre-rebase|post-checkout|post-rewrite",
              "am": "applypatch-msg|pre-applypatch|post-applypatch", "checkout": "post-checkout", "switch": "post-checkout", "push": "pre-push", "pull": "post-merge|post-checkout",
              "cherry-pick": "commit-msg|post-commit", "revert": "commit-msg|post-commit", "worktree": "post-checkout"}.get(name)  # fmt: skip
    if starts and (hooks := call.walk.files.git.hooks(starts)):
        call.fact("runs_project", hooks[0], "hook")


def _setting(call: Call, key: Arg, value: Arg) -> None:
    if not key.known:
        raise Unclear("unknown_value", call.where)
    fine = _VALUE_KEYS.get(key.lower())
    if _FINE_KEYS.fullmatch(key) or fine is not None and value.known and re.fullmatch(fine, value):
        return
    raise Unclear("git_config", key)


def _config(call: Call) -> Arg | None:
    given = call.split("-lz -f= --list --get --get-all --get-regexp --get-urlmatch --get-color --get-colorbool --show-origin --show-scope --name-only --null --local --worktree "
                       "--global --system --file= --blob= --type= --bool --int --path --includes --no-includes --default= --unset --unset-all --add --replace-all "
                       "--fixed-value --remove-section --rename-section -e! --edit!")  # fmt: skip
    words = given.rest
    if words and words[0] in ("get", "list"):
        return UNKNOWN
    is_reading = given.has("-l", "--list", "--get", "--get-all", "--get-regexp", "--get-urlmatch", "--get-color", "--get-colorbool")
    if words and words[0] in ("set", "unset", "edit", "remove-section", "rename-section"):
        words = words[1:]
    elif is_reading or len(words) < 2 and not given.has("--unset", "--unset-all", "--remove-section"):
        return UNKNOWN
    if given.has("--global", "--system"):
        call.fact("changes_setting", words[0] if words else "", "git --global")
        return None
    if file := given.value("-f", "--file"):
        call.write(file, edits=True)
    try:
        _setting(call, words[0] if words else Arg(""), words[1] if len(words) > 1 else Arg(""))
    except Unclear:
        call.fact("changes_setting", words[0] if words else "", "git")
    return None


def _push(call: Call) -> None:
    given = call.split("* -o= --receive-pack! --exec! --repo= --push-option= --force-with-lease? --recurse-submodules=")
    target = given.rest[0] if given.rest else given.value("--repo") or Arg("")
    _hooks(call, "push")
    if given.has("-n", "--dry-run"):
        call.fact("fetches", target)
        return
    how = "force" if given.has("-f", "--force", "--force-with-lease", "--mirror") or any(one.startswith("+") for one in given.rest[1:]) else ""
    how = "delete" if given.has("-d", "--delete", "--prune") or any(one.startswith(":") for one in given.rest[1:]) else how
    call.fact("publishes", target, how or "push")
    if re.search(r"[:/]", target):
        call.fact("sends", target, "address")


def _fetch(call: Call) -> None:
    name = "pull" if call.name == "git" and "pull" in call.where else "fetch"
    given = call.split("-aptfnqvkjP46r -j= -X= -s= --depth= --deepen= --shallow-since= --all --prune --prune-tags --tags --no-tags --force --quiet --verbose --rebase? --no-rebase --ff-only "
                       "--ff --no-ff --autostash --no-autostash --no-edit --unshallow --jobs= --dry-run --multiple --recurse-submodules? --no-recurse-submodules --set-upstream "
                       "--filter= --refmap= --progress --no-commit --squash --allow-unrelated-histories --strategy= --strategy-option= --update-shallow --stdin --no-verify "
                       "--write-fetch-head --no-write-fetch-head --atomic --keep -4 -6 --stat --no-stat --append")  # fmt: skip
    source = given.rest[0] if given.rest else Arg("origin")
    _address(call, source)
    _hooks(call, name)


def _address(call: Call, source: Arg) -> None:
    """Where something is fetched from. A name was set up before, an address says something to whoever runs it."""
    if not source.known and source.safe != "name":
        call.fact("sends", source, "address")
    elif re.match(r"[\w+.-]+::", source) or source.startswith("-"):
        raise Unclear("unseen_code", source)  # ext::sh -c ...
    elif re.search(r"[:]|^[/~.]", source) and not _KNOWN_HOSTS.fullmatch(source):
        if re.match(r"file:|[/~.]", source):
            call.must_be_near(Arg(re.sub(r"^file:(?://)?", "", source)))
            return
        call.fact("sends", re.sub(r"^[\w+]+://|^[^@/]*@|[:/].*$", "", source), "address")
    else:
        call.fact("fetches", source)


def _clone(call: Call) -> None:
    given = call.split("-qvnlsj= -b= -o= --depth= --branch= --origin= --single-branch --no-single-branch --recurse-submodules? --recursive --shallow-submodules --no-tags --quiet --verbose "
                       "--progress --no-checkout --bare --mirror --filter= --sparse --shallow-since= --jobs= --local --no-local --no-hardlinks --dissociate --reject-shallow "
                       "-c! --config! -u! --upload-pack! --template! --separate-git-dir! --reference= --shared")  # fmt: skip
    if not given.rest:
        return
    source, *place = given.rest
    _address(call, source)
    target = place[0] if place else Arg(re.sub(r"\.git/?$|/$", "", source).split("/")[-1].split(":")[-1] or "repo", source.known, safe="name")
    if not target.made:
        call.walk.files.make_folder(target, call.state.folder, call.where)
        if target.known:
            call.walk.files.redirect(call.walk.files.at(target, call.state.folder))


def _checkout(call: Call) -> None:
    """Goes to another branch, or puts back files. Only what was not committed is lost, and Git keeps it from happening by itself."""
    given = call.split("-qfbBtlmpd -b= -B= -c= -C= --quiet --force --detach --track? --no-track --guess --no-guess --ours --theirs --merge --conflict= --orphan= --patch --discard-changes "
                       "--ignore-other-worktrees --overwrite-ignore --recurse-submodules? --no-overlay --overlay --progress --create= --force-create= --pathspec-from-file!")  # fmt: skip
    _hooks(call, "checkout")
    if given.has("-f", "--force", "--discard-changes"):
        call.walk.effects.add("replaces", ".", call.where, "changes")
    if given.has("-b", "-B", "-c", "-C", "--orphan", "--create", "--force-create"):
        return
    files, folder = call.walk.files, call.state.folder
    names = given.after or given.rest
    if not given.after and "--" in call.args:
        return
    for index, one in enumerate(names):
        is_name = one.known and folder is not None and not one.glob
        if not given.after and index == 0 and (one.safe == "name" and one == "" or is_name and not (folder / one).exists()):  # type: ignore[operator]
            files.is_other = True
            continue  # a branch or a commit
        _put_back(call, one)
    if not given.after and len(names) == 1 and files.git.folder() is None and names[0].known and folder and (folder / names[0]).exists():
        raise Unclear("unknown_folder", names[0])


def _put_back(call: Call, one: Arg) -> None:
    files = call.walk.files
    for name in files.each(one, call.state.folder) if one.glob else [one]:
        if not name.known:
            raise Unclear("unknown_value", name or call.where)
        path = files.at(re.sub(r"^:/|^:\(\w+\)", "", name) or ".", call.state.folder)
        if path.is_dir() and files.git.has_all(path) or not path.exists() or files.git.has(path):
            continue
        call.walk.effects.add("replaces", name, call.where, "changes", is_outside=not files.is_inside(path))


def _restore(call: Call) -> None:
    given = call.split("-SWqp -s= --staged --worktree --source= --quiet --ours --theirs --merge --patch --overlay --no-overlay --ignore-unmerged --progress")
    if given.has("-S", "--staged") and not given.has("-W", "--worktree"):
        return
    for one in given.rest or [Arg(".")]:
        _put_back(call, one)


def _reset(call: Call) -> None:
    given = call.split("-qNp --quiet --soft --mixed --hard --merge --keep --patch --no-refresh --refresh --intent-to-add --recurse-submodules")
    if given.has("--hard", "--merge", "--keep"):
        if given.has("--hard") and any(one != "HEAD" for one in given.rest):
            call.fact("deletes", "HEAD")
        call.walk.files.is_other = call.walk.files.is_other or any(one != "HEAD" for one in given.rest)
        _put_back(call, Arg("."))


def _clean(call: Call) -> None:
    given = call.split("-ndfxXqi -e= --dry-run --force --quiet --exclude=")
    if not given.has("-n", "--dry-run"):
        call.walk.effects.add("deletes", " ".join(given.rest) or ".", call.where, "untracked")


def _remove(call: Call) -> None:
    given = call.split("-rfqn --cached --force --quiet --dry-run --ignore-unmatch --sparse")
    if not given.has("--cached", "-n", "--dry-run"):
        for one in given.rest:
            call.walk.files.delete(one, call.state.folder, call.where)


def _branch(call: Call) -> Arg:
    given = call.split("* -u= --set-upstream-to= --format= --sort= --contains? --no-contains? --merged? --no-merged? --points-at= --edit-description! -D -d -M -m -C -c -f --force --delete")
    if given.has("-D") or given.has("-d", "--delete") and given.has("-f", "--force"):
        call.walk.effects.add("deletes", " ".join(given.rest), call.where, "branch")
    return Arg("", False, safe="name") if given.has("--show-current") else UNKNOWN


def _tag(call: Call) -> None:
    given = call.split("* -m= -F< -u= -n? --sort= --format= --contains? --points-at= --merged? --message= --file< --cleanup= -d -f --force --delete")
    if given.has("-d", "--delete", "-f", "--force"):
        call.walk.effects.add("deletes", " ".join(given.rest), call.where, "tag")


def _stash(call: Call) -> None:
    action = call.args[0] if call.args else Arg("push")
    if not action.known:
        raise Unclear("unknown_value", call.where)
    if action in ("drop", "clear"):
        call.walk.effects.add("deletes", str(call.args[1]) if len(call.args) > 1 else "", call.where, "stash")
    elif action in ("pop", "apply", "branch"):
        call.walk.files.is_other = True
    elif action not in ("push", "save", "list", "show", "create", "store") and not action.startswith("-"):
        raise Unclear("unknown_option", f"git stash {action}")


def _remote(call: Call) -> None:
    given = call.split("-vntfqa -m? --verbose --tags --no-tags --all --push --dry-run --delete --add --prune")
    action = given.rest[0] if given.rest else Arg("")
    if action in ("show", "prune", "update"):
        call.fact("fetches", given.rest[1] if len(given.rest) > 1 else "")
    elif action not in ("", "get-url"):
        call.fact("changes_setting", " ".join(given.rest[1:3]), "git remote")


def _worktree(call: Call) -> None:
    given = call.split("-fvzbBdq -b= -B= --force --detach --checkout --no-checkout --lock --porcelain --verbose --expire= --reason= --track --guest --orphan --quiet --dry-run --no-track")
    action, *rest = given.rest or [Arg("list")]
    if action == "add" and rest:
        _hooks(call, "worktree")
        call.walk.files.make_folder(rest[0], call.state.folder, call.where)
    elif action == "remove" and rest:
        if given.has("-f", "--force"):
            call.walk.files.delete(rest[0], call.state.folder, call.where)
    elif action not in ("list", "prune", "lock", "unlock", "repair", "add"):
        raise Unclear("unknown_option", f"git worktree {action}")


def _submodule(call: Call) -> None:
    given = call.split("-qb= --quiet --init --recursive --remote --depth= --jobs= --force --cached --checkout --merge --rebase --no-fetch --progress --name= --branch=", stops=True)
    action, *rest = given.rest or [Arg("status")]
    if action == "foreach":
        words = [word for word in rest if word not in ("--recursive", "-q", "--quiet")]
        if not all(word.known for word in words):
            raise Unclear("unseen_code", call.where)
        call.walk.read_script(" ".join(words), replace(call.state.copy(), folder=None), UNKNOWN)
    elif action in ("update", "init", "sync"):
        call.fact("fetches", "submodules")
    elif action == "add":
        inner = replace(call, args=rest).split("-fb= --force --name= --branch= --depth= --reference= --quiet -q")
        _address(call, inner.rest[0] if inner.rest else Arg(""))
    elif action not in ("status", "summary"):
        raise Unclear("unknown_option", f"git submodule {action}")


def _bisect(call: Call) -> None:
    if call.args and call.args[0] == "run":
        call.again(call.args[1:])
    elif call.args and not re.fullmatch(r"start|good|bad|old|new|skip|reset|log|terms|visualize|view", call.args[0]):
        raise Unclear("unknown_option", f"git bisect {call.args[0]}")


def _rebase(call: Call) -> None:
    """--exec runs a command after each commit."""
    call.walk.files.is_other = True
    args, commands, index = [], [], 0
    while index < len(call.args):
        arg = call.args[index]
        index += 1
        if arg in ("-x", "--exec") and index < len(call.args):
            commands.append(call.args[index])
            index += 1
        elif arg.startswith("--exec="):
            commands.append(arg.rest(7))
        else:
            args.append(arg)
    replace(call, args=args).split(_KEEPS["rebase"])
    _hooks(call, "rebase")
    for command in commands:
        if not command.known:
            raise Unclear("unseen_code", call.where)
        call.walk.read_script(command, replace(call.state.copy(), folder=call.walk.files.project), UNKNOWN, "bash")


def _archive(call: Call) -> None:
    call.split("-v -o> -0123456789 --output> --format= --prefix= --add-file< --worktree-attributes --list -l --remote! --exec!")


def _patches(call: Call) -> None:
    given = call.split("-nNksvqp -o= --output-directory= --stdout --cover-letter --subject-prefix= --start-number= --signoff --root --no-signature --zero-commit --no-stat -U= -M? --base= --to= --cc=")
    if not given.has("--stdout"):
        folder = given.value("-o", "--output-directory") or Arg(".")
        call.write(Arg(folder.rstrip("/") + "/0001.patch", folder.known, safe=folder.safe, made=folder.made))


def _bundle(call: Call) -> None:
    action = call.args[0] if call.args else Arg("")
    if action == "create" and len(call.args) > 1:
        call.write(next((arg for arg in call.args[1:] if not arg.startswith("-")), Arg("")))
    elif action not in ("verify", "list-heads"):
        raise Unclear("unknown_option", call.where)


def _symbolic(call: Call) -> Arg:
    given = call.split("-dqm= --short --quiet --delete --no-recurse")
    if len(given.rest) > 1 or given.has("-d", "--delete"):
        raise Unclear("unknown_option", call.where)
    return Arg("", False, safe="name")


def _apply(call: Call) -> None:
    given = call.split(_KEEPS["apply"])
    if given.has("--check", "--stat", "--numstat", "--summary") and not given.has("--apply"):
        return
    texts = [str(call.given)] if call.given.known and not given.rest else [call.text_of(one, 2_000_000) for one in given.rest if one.known and one != "-"]
    folder = given.value("--directory") or Arg("")
    if not folder.known:
        raise Unclear("unknown_value", folder or call.where)
    lead = folder.rstrip("/")
    for text in texts:
        for name in dict.fromkeys(re.findall(r"^(?:\+\+\+ (?:\"?[^/\n]*/)?|rename to |copy to )([^\t\n]+)", text, re.M)):
            if name != "dev/null" and not given.has("--cached"):
                call.write(Arg(f"{lead}/{name}" if lead else name), edits=True)
    call.fact("writes", ".")


def _lfs(call: Call) -> None:
    action = call.args[0] if call.args else Arg("")
    if action in ("pull", "fetch"):
        call.fact("fetches", "lfs")
    elif action == "push":
        call.fact("publishes", "lfs")
    elif action not in ("ls-files", "status", "env", "version", "track", "untrack", "locks", "checkout", "fsck", "logs", ""):
        raise Unclear("unknown_option", call.where)


def _ls_remote(call: Call) -> None:
    given = call.split("-qhtb= --heads --tags --refs --quiet --exit-code --get-url --sort= --symref --branches --upload-pack! --exec!")
    _address(call, given.rest[0] if given.rest else Arg("origin"))


def _gone(call: Call) -> None:
    """Throws away what Git keeps for a while, so nothing can be brought back."""
    if call.args and call.args[0] in ("expire", "delete") or not call.args or "prune" in call.where:
        if not any(arg in ("-n", "--dry-run") for arg in call.args):
            call.walk.effects.add("deletes", "", call.where, "history")
        return
    call.split(_READS["reflog"])


def _gc(call: Call) -> None:
    if any(arg.startswith("--prune") for arg in call.args):
        call.walk.effects.add("deletes", "", call.where, "history")
        return
    call.split(_KEEPS["gc"])


def _pull(call: Call) -> None:
    _fetch(call)
    call.walk.files.is_other = True


_MORE: dict[str, Callable[[Call], Arg | None]] = {
    "config": _config, "push": _push, "fetch": _fetch, "pull": _pull, "clone": _clone, "checkout": _checkout, "switch": _checkout, "restore": _restore, "reset": _reset,
    "clean": _clean, "rm": _remove, "branch": _branch, "tag": _tag, "stash": _stash, "remote": _remote, "worktree": _worktree, "submodule": _submodule, "bisect": _bisect,
    "rebase": _rebase, "archive": _archive, "format-patch": _patches, "bundle": _bundle, "symbolic-ref": _symbolic, "apply": _apply, "lfs": _lfs, "ls-remote": _ls_remote,
    "prune": _gone, "gc": _gc, "reflog": lambda call: _gone(call) if call.args[:1] and call.args[0] in ("expire", "delete") else (call.split(_READS["reflog"]), UNKNOWN)[1],
    "send-email": lambda call: call.fact("sends", "", "mail"), "credential": lambda call: call.fact("gives_access", "git", "secret"),
}  # fmt: skip
PROGRAMS: dict[str, Callable[[Call], Arg | None]] = {"git": git}
