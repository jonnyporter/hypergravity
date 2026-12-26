"""The narrower set of shell effects that even Auto cannot approve."""

from __future__ import annotations

import configparser
import re
import shlex
from pathlib import Path

from .files import Index
from .walk import of_command


def _read(path: Path) -> str:
    try:
        if path.is_file() and not path.is_symlink():
            with path.open(errors="replace") as stream:
                return stream.read(262144)
    except OSError:
        pass
    return ""


def _git(
    args: list[str], folder: Path, root: Path, target: str, depth: int, switched: dict[Path, bool]
) -> bool:
    aliases = {}
    while args and args[0].startswith("-"):
        option = args.pop(0)
        if option.startswith(("-C", "-c")):
            value = option[2:] or (args.pop(0) if args else "")
            if option.startswith("-C"):
                folder /= value
            elif value.startswith("alias."):
                key, _, expansion = value[6:].partition("=")
                aliases[key] = expansion
        elif option in ("--git-dir", "--work-tree", "--namespace") and args:
            folder /= args.pop(0)
    if not args or args[1:2] == ["--help"] or args == ["push", "-h"]:
        return False
    verb, *rest = args
    if verb in ("push", "fetch", "commit") and "--no-dry-run" not in rest:
        if rest[:1] == ["--dry-run"] or verb == "push" and set(rest) & {"-n", "--dry-run"}:
            return False
    if verb in {"push", "send-pack", "update-ref", "receive-pack", "filter-branch"}:
        return True
    if verb == "symbolic-ref":
        return "-d" in rest or len([s for s in rest if not s.startswith("-")]) > 1
    if verb == "branch":
        return any(a in ("--force", "--move", "--delete") or re.fullmatch(r"-[a-zA-Z]*[fCDMmd][a-zA-Z]*", a) for a in rest)
    if verb == "fetch":
        # A short destination after the remote also writes a local branch.
        positional = [arg for arg in rest if not arg.startswith("-")]
        for spec in positional[1:]:
            _, _, dest = spec.partition(":")
            if dest and (dest.startswith("refs/heads/") or not dest.startswith("refs/")):
                return True
        return False
    if verb in ("status", "diff", "log", "show", "add", "ls-files", "rev-parse", "grep"):
        return False
    git = Index(folder).folder()
    if not git and root in folder.parents:
        git = Index(root).folder()
    if verb in ("switch", "checkout"):
        if any(a.startswith(("-B", "-C", "--force-create")) for a in rest):
            return True
        if git and rest and "--" not in rest:
            if rest[0] in ("-b", "-c", "--create"):
                switched[git] = False
            elif not rest[0].startswith("-"):
                switched[git] = True
        return False
    if not git and verb not in aliases:
        return False
    if verb in ("commit", "merge", "pull", "rebase", "reset", "cherry-pick", "revert", "am"):
        if not git:
            return False
        head = _read(git / "HEAD").strip()
        branch = head.removeprefix("ref: refs/heads/")
        shared = branch in {"main", "master", target} or git != Index(root).folder()
        return "--update-refs" in rest or switched.get(git, head.startswith("ref:") and shared)
    config = configparser.RawConfigParser(strict=False, allow_no_value=True)
    try:
        if git:
            common = git / (_read(git / "commondir").strip() or ".")
            config.read_string(_read(common / "config"))
    except configparser.Error:
        pass
    alias = aliases.get(verb) or config.get("alias", verb, fallback="")
    if not alias:
        return False
    expanded = alias[1:] if alias.startswith("!") else "git " + alias.strip('"')
    return depth >= 5 or serious(expanded + " " + shlex.join(rest), str(folder), target, depth + 1)


def serious(command: str, folder: str, target: str = "", depth: int = 0) -> bool:
    effects = of_command(command, folder, folder)
    if any(not fact.is_kept and fact.more != "temp" for fact in effects.of("deletes", "replaces")):
        return True
    if effects.of("publishes", "stops"):
        return True
    switched: dict[Path, bool] = {}
    for words, cwd in zip(effects.commands, effects.folders):
        name, *args = [str(word or "") for word in words]
        name = Path(name).name
        if name == "git" and _git(args, Path(cwd or folder), Path(folder), target, depth, switched):
            return True
        if name == "gh" and "pr" in args and set(args) & {"merge", "close", "reopen", "create", "ready", "edit"}:
            return True
        if name in {"npm", "pnpm", "yarn", "cargo", "poetry", "uv", "bun", "deno"} and "publish" in args:
            if name in {"npm", "cargo"} and args == ["publish", "--dry-run"]:
                continue
            return True
        if name in {"vercel", "netlify", "firebase", "fly", "flyctl", "wrangler", "gcloud", "aws",
                    "npm", "pnpm", "yarn", "make", "npx", "serverless", "sls", "supabase", "railway"}:
            if "deploy" in args or name == "vercel" and (not args or "--prod" in args):
                return True
        if name in {"twine", "python", "python3"} and "upload" in args and (name == "twine" or "twine" in args):
            return True
        if name in ("kubectl", "terraform", "helm") and set(args) & {"apply", "delete", "destroy", "upgrade", "install"}:
            return True
    return False
