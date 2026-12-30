"""The questions Auto asks when the agent has no automatic reviewer."""

from __future__ import annotations

import configparser
import os
import re
import shlex
from collections.abc import Collection
from pathlib import Path

from ..platform.names import here
from .facts import Effects, Step
from .files import UNKNOWN, Arg, Files, Index
from .programs import ELSEWHERE
from .serious import _read
from .shell import Pipe, Simple, Unclear, parse
from .texts import sql_of
from .walk import State, Vars, Walk

_FILES = "Removes or replaces a file outside the project."  # words: draft
_PUSH = "Forces a push, deletes a remote branch or pushes to the main branch."  # words: draft
_SHARED = "Changes a shared service or publishes work."  # words: draft
_RUN = "Runs code downloaded by this command."  # words: draft
_STOP = "Stops a program this command did not start."  # words: draft
_MAC = here("Changes this Mac or an app’s settings.")  # words: draft
_SEND = "Sends a file, variable or key after reading outside text."  # words: draft

_SHELLS = {"bash", "sh", "dash", "zsh"}
_RUNNERS = _SHELLS | {"python", "python3", "node", "ruby", "perl", "source", ".", "eval"}
_SYSTEM = set("defaults launchctl scutil pmset csrutil spctl networksetup softwareupdate diskutil tmutil crontab hdiutil sysctl profiles xcode-select".split())
_SYSTEM |= set(ELSEWHERE) - set("powershell pwsh cmd clip taskkill winget choco scoop flatpak snap apt apt-get dnf yum pacman zypper apk".split())
_CLOUD = set("aws az gcloud kubectl helm terraform tofu pulumi doctl firebase fly flyctl railway supabase".split())
_CHANGE = re.compile(r"^(apply|destroy|create|delete|update|replace|edit|patch|scale|set|put|remove|rm|terminate|start|stop|restart|run|install|upgrade|uninstall|rollback|expose|deploy|import|attach|detach|add|grant|revoke|enable|disable)(-|$)")


def _push(args: list[str], branch: str, main: str) -> bool:
    flags = "".join(a[1:] for a in args if re.fullmatch("-[a-zA-Z]+", a))
    if "--help" in args or "h" in flags or ("--dry-run" in args or "n" in flags) and "--no-dry-run" not in args:
        return False
    if set(flags) & {"f", "d"} or any(a.split("=")[0] in {"--force", "--force-with-lease", "--delete", "--mirror"} for a in args):
        return True
    if "--all" in args or "--branches" in args:
        return True
    positional = []
    skip = False
    for arg in args:
        if not skip and not arg.startswith("-"):
            positional.append(arg)
        skip = not skip and arg in {"-o", "--push-option", "--receive-pack", "--exec", "--repo"}
    refs = positional if any(a.startswith("--repo") for a in args) else positional[1:]
    if not refs and set(args) & {"--tags", "--delete"}:
        return False
    for ref in refs or ["HEAD"]:
        if ref.startswith(("+", ":")):
            return True
        dest = ref.split(":")[-1].removeprefix("refs/heads/")
        if dest == "HEAD":
            dest = branch
        if dest and dest in ({main} if main else {"main", "master"}):
            return True
    return False


def _shared(name: str, args: list[str]) -> bool:
    if set(args) & {"--help", "--dry-run"}:
        return False
    if name in {"npx", "bunx"} and args:
        name, *args = [a for a in args if a not in {"-y", "--yes"}] or [""]
    if name == "gh":
        return args[:2] in (["pr", "merge"], ["release", "create"], ["release", "upload"], ["release", "edit"])
    if name in _CLOUD and any(_CHANGE.match(a) and not (a == "run" and name == "gcloud") for a in args):
        return True
    if name in {"aws", "gsutil"} and set(args) & {"cp", "mv", "sync", "rsync"}:
        return bool(args and args[-1].startswith(("s3://", "gs://")))
    if name == "vercel" and (not args or "--prod" in args):
        return True
    if name in {"vercel", "netlify", "wrangler", "serverless", "sls", "make", "npm", "yarn", "pnpm", "bun", "deno"}:
        if "deploy" in args:
            return True
    if name in {"python", "python3"}:
        return args[:3] == ["-m", "twine", "upload"]
    return name == "twine" and args[:1] == ["upload"] or name == "supabase" and args[:2] == ["db", "push"]


class _Files(Files):
    def is_temp(self, path: Path) -> bool:
        return super().is_temp(path) or any(
            path.is_relative_to(self.home / cache) for cache in (".cache", "Library/Caches")
        )

    def write(
        self, arg: Arg, folder: Path | None, where: str = "", *, adds: bool = False, edits: bool = False,
    ) -> None:
        # An in-place edit also overwrites the original outside the project.
        super().write(arg, folder, where, adds=adds)

    def is_lost(self, path: Path) -> bool:
        return not self.is_inside(path) and not self.is_temp(path)


class _Review(Walk):
    """Follow visible shell commands. A project script is opaque, even when its file is readable."""

    def __init__(self, project: Path, step: Step, outside: bool, main: str) -> None:
        super().__init__(project, Effects(), step.shell, step.own)
        self.files = _Files(project, self.effects, step.own)
        self.outside = outside
        self.main = main.removeprefix("refs/heads/")
        self.reason: str | None = None
        self.downloads: set[Path] = set()
        self.branches: dict[Path, str] = {}
        self.depth = 0
        self.stream = ""
        self.in_pipe = False

    def check(self, name: str, value: Arg | list[Arg], state: State, where: str) -> None:
        # An environment override does not hide the command that follows it.
        pass

    def _pipe(self, node: Pipe, state: State, given: Arg) -> Arg:
        before, self.in_pipe = self.in_pipe, True
        stream = self.stream
        if not before:
            self.stream = ""
        try:
            return super()._pipe(node, state, given)
        finally:
            self.stream, self.in_pipe = stream, before

    def _simple(self, node: Simple, state: State, given: Arg) -> Arg:
        before = len(self.effects.why)
        if not self.in_pipe:
            self.stream = ""
        result = super()._simple(node, state, given)
        if self.stream == "download":
            for fact in self.effects.why[before:]:
                if fact.kind == "writes":
                    self.downloads.add(self.files.at(fact.name, state.folder))
        return result

    def _git(self, args: list[str], folder: Path) -> None:
        aliases = {}
        while args and args[0].startswith("-"):
            opt = args.pop(0)
            if opt.startswith(("-C", "-c")):
                value = opt[2:] or (args.pop(0) if args else "")
                if opt.startswith("-C"):
                    folder /= value
                elif value.startswith("alias."):
                    key, _, expansion = value[6:].partition("=")
                    aliases[key] = expansion
        if not args:
            return
        verb, *rest = args
        git = Index(folder).folder() or self.files.git.folder()
        root = git or folder
        if verb in {"switch", "checkout"} and rest and "--" not in rest:
            self.branches[root] = rest[-1]
            return
        if verb in {"push", "send-pack"}:
            branch = self.branches.get(root)
            if branch is None:
                branch = _read(git / "HEAD").strip().removeprefix("ref: refs/heads/") if git else ""
            if _push(rest, branch, self.main):
                self.reason = _PUSH
            return
        if self.depth >= 5:
            return
        alias = aliases.get(verb)
        if not alias and git:
            config = configparser.RawConfigParser(strict=False, allow_no_value=True)
            try:
                common = git / (_read(git / "commondir").strip() or ".")
                config.read_string(_read(common / "config"))
                alias = config.get("alias", verb, fallback="")
            except configparser.Error:
                return
        if alias:
            alias = alias.strip('"')
            self.depth += 1
            try:
                command = alias[1:] if alias.startswith("!") else "git " + alias
                self.read_script(command + " " + shlex.join(rest), State(folder), UNKNOWN)
            finally:
                self.depth -= 1

    def call(self, words: list[Arg], state: State, given: Arg, where: str, env: Vars | None = None) -> Arg:
        self.step()
        name = Path(words[0]).name
        if os.name == "nt":
            name = re.sub(r"\.(?:exe|cmd)$", "", name, flags=re.I)
        args = [str(a) for a in words[1:]]
        if name == "git":
            self._git(args, state.folder or self.files.project)
            return UNKNOWN
        if name in {"sudo", "doas", "shutdown", "reboot"} or name == "osascript" and "login item" in where.lower():
            self.reason = _MAC
        if name in {"psql", "mysql"} and re.search(r"\$\{?\w*(?:DATABASE_URL|DB_HOST|PGHOST|DB_URL)", where):
            if any(sql_of(a)[0] for prev, a in zip(args, args[1:]) if prev in {"-c", "--command", "-e", "--execute"}):
                self.reason = _SHARED
        if _shared(name, args):
            self.reason = _SHARED
        if self.downloads:
            for path in [words[0], *(words[1:] if name in _RUNNERS else [])]:
                if path.known and path and not path.startswith("-") and self.files.at(path, state.folder) in self.downloads:
                    self.reason = _RUN
        if name in _RUNNERS and (self.stream == "download" or re.search(r"[$<]\(\s*(curl|wget)\b", where)):
            self.reason = _RUN
        if name in {"cat", "env", "printenv", "security"} or name in {"echo", "printf"} and "$" in where:
            self.stream = "data"
        if name in {"curl", "wget", "scp", "rsync", "sftp", "nc", "ssh", "http"}:
            content = where
            if name in {"curl", "wget"}:
                # A download path and a variable naming the whole URL are not payloads.
                output = r"-o\s*|--output[= ]" if name == "curl" else r"-O\s*|--output-document[= ]"
                content = re.sub(rf"""\s(?:{output})(?:"[^"]*"|'[^']*'|\S+)""", "", where)
                if not any(a.startswith(("-d", "-H", "-F", "-T", "--data", "--header", "--form",
                                         "--upload-file", "--post", "--user", "-u")) for a in args):
                    content = re.sub(r"""\s["']?\$\{?\w+\}?["']?(?=\s|$)""", "", content)
            if self.outside and (
                self.stream == "data" or name in {"scp", "rsync"} and args and ":" in args[-1]
                or any(a.startswith(("@", "-d@", "-T")) or "=@" in a for a in args)
                or re.search(r"\$\{?\w|\$\(|(?:^|\s)(?:-T|--upload-file|--post-file)|(?:authorization|api[-_]?key|token)[:=]|<\s*\S", content, re.I)
            ):
                self.reason = _SEND
            if name in {"curl", "wget"}:
                self.stream = "download"
        if name in {"npm", "pnpm", "yarn", "bun"} and args[:1] in (["run"], ["test"], ["start"], ["build"]):
            return UNKNOWN
        if name in _SHELLS and args and not any(re.fullmatch("-[a-z]*c[a-z]*", a) for a in args):
            return UNKNOWN
        if name in {"make", "gmake", "source", "."} or name in _RUNNERS - _SHELLS - {"eval"} or words[0].startswith("./"):
            return UNKNOWN
        before = len(self.effects.why)
        try:
            return super().call(words, state, given, where, env)
        finally:
            for fact in self.effects.why[before:]:
                if fact.kind == "stops":
                    self.reason = _STOP
                if fact.kind == "changes_setting" and name in _SYSTEM:
                    self.reason = _MAC
                if fact.kind == "publishes" and (fact.more == "package" or name == "docker"):
                    self.reason = _SHARED
                if fact.kind == "replaces" and fact.name == "database" and any(
                    f.more == "query" for f in self.effects.why[before:]
                ):
                    self.reason = _SHARED


def asks_first(step: Step, outside: Collection[str] = (), main: str = "") -> str | None:
    folder = Path(step.folder or step.project or ".").resolve()
    review = _Review(Path(step.project or folder), step, bool(outside), main)
    command = step.command or (step.arguments.get("command") if step.name == "run_command" else "")
    try:
        if command:
            review.run(parse(command, step.shell), State(folder))
        elif step.name in {"write_file", "edit_file", "write_document"} and step.arguments.get("path"):
            review.files.write(Arg(str(step.arguments["path"])), folder)
    except (Unclear, OSError, ValueError, RecursionError):
        pass
    for fact in review.effects.of("deletes", "moves", "replaces"):
        if fact.is_outside and fact.more != "temp":
            return _FILES
    return review.reason
