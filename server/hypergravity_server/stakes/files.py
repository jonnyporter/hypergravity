"""What it means to read, write or delete a file: where it lies, whether it is a rule or a secret, and what is lost for good."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import stat
import struct
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

from .facts import Effects, Own
from .places import fold, is_secret, rule_of
from .shell import Unclear

# What tools make and make again. The first ones have no other meaning, the others only count when Git ignores them.
_MADE = re.compile(
    r"node_modules|\.build|__pycache__|\.pytest_cache|\.mypy_cache|\.ruff_cache|\.next|\.nuxt|\.output|\.turbo|\.parcel-cache|"
    r"\.nyc_output|htmlcov|\.tox|\.nox|\.venv|\.eggs|.*\.egg-info|\.svelte-kit|\.angular|\.gradle|deriveddata|\.dart_tool|"
    r"\.swc|\.vite|\.vitest|\.nx|\.docusaurus|\.ds_store|.*\.py[co]|.*\.o|.*\.log|.*\.tsbuildinfo|\.coverage|\.eslintcache|"
    r"\.stylelintcache|cmakefiles|cmakecache\.txt|\.cache|\.hypothesis|\.ipynb_checkpoints|.*\.dsym|npm-debug.*|playwright-report"
)
_MAYBE_MADE = re.compile(
    r"dist|build|out|target|bin|obj|coverage|public|site|_site|vendor|tmp|temp|\.tmp|venv|env|debug|release|generated|gen|lib|"
    r"storybook-static|test-results|reports?|logs|artifacts|\.artifacts|pods|carthage|results?|output|export"
)
_DEVICES = re.compile(r"/dev/(?:null|zero|tty|stdin|stdout|stderr|random|urandom|fd/\d+)")
_USUAL = re.compile(
    r"core\.(?:repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|precomposeunicode|symlinks|autocrlf|quotepath|sparsecheckout\w*)|remote\.(?:url|fetch|pushurl|tagopt|prune|gh-resolved)|"
    r"branch\..*|user\.(?:name|email)|submodule\.(?:url|active|branch|fetchrecursesubmodules)|extensions\..*|lfs\..*|pull\..*|push\..*|init\..*|gc\..*|commit\.gpgsign|advice\..*"
)
_MOST = 600  # files that are looked at before one more counts as lost


class Arg(str):
    """A word as a program gets it. When it isn't `known`, the text is only how it begins.

    many  it may be no word at all, or several
    safe  "name": the rest is the name of a file of the project, or of a branch. "number": it is a number.
          Neither can be an option or hold something that a shell would run.
    glob  the pattern, when it stands for all files that match
    made  a path in a folder for things that are thrown away, which this command itself made"""

    known: bool
    many: bool
    safe: str
    glob: str
    made: bool

    def __new__(cls, text: str = "", known: bool = True, *, many: bool = False, safe: str = "", glob: str = "", made: bool = False) -> Arg:
        self = super().__new__(cls, text)
        self.known, self.many, self.safe, self.glob, self.made = known, many, safe, glob, made
        return self

    def __bool__(self) -> bool:
        """An unknown text counts as something. Whoever means a text that is empty has to compare it with ""."""
        return not self.known or str.__len__(self) > 0

    def rest(self, start: int) -> Arg:
        """The same without its beginning, such as the value in --name=value."""
        return Arg(self[start:], self.known, safe=self.safe, glob=self.glob[start:] if self.glob else "", made=self.made)

    @property
    def may_be_option(self) -> bool:
        return self.startswith("-") or self == "" and not self.known and not self.safe


UNKNOWN = Arg("", False, many=True)
NUMBER = Arg("", False, safe="number")
NAMES = Arg("", False, many=True, safe="name")


def is_whole(name: str) -> bool:
    """Whether a name says by itself where it lies. On Windows it can begin with a drive or another computer as well."""
    return name.startswith("/") or os.name == "nt" and re.match(r"[A-Za-z]:[\\/]|\\\\", name) is not None


def on_disk(name: str) -> str:
    """Git Bash on Windows writes C: as /c, and has its own name for the folder for things that are thrown away."""
    if os.name != "nt":
        return name
    if drive := re.match(r"/([A-Za-z])(?=/|$)", name):
        return f"{drive[1]}:/{name[3:]}"
    return tempfile.gettempdir() + name[4:] if re.match(r"/tmp(?=/|$)", name) else name


class Places:
    """Files and folders, however their names are written: most disks take Notes and notes for the same."""

    def __init__(self) -> None:
        self.names: set[str] = set()

    def add(self, path: Path) -> None:
        self.names.add(fold(path.as_posix()))

    def __contains__(self, path: object) -> bool:
        return fold(Path(str(path)).as_posix()) in self.names

    def covers(self, path: Path) -> bool:
        """Whether it is one of these, or lies in one."""
        text = fold(path.as_posix()) if self.names else ""
        while text:
            if text in self.names:
                return True
            text = text.rpartition("/")[0]
        return False


class Files:
    """The files of one command. It remembers what the command itself has made or changed so far."""

    def __init__(self, project: Path, effects: Effects, own: Own | None = None) -> None:
        self.project, self.effects, self.own = Path(os.path.realpath(project)), effects, own or {}
        self.home = Path(os.path.realpath(Path.home()))
        temps = (tempfile.gettempdir(),) if os.name == "nt" else ("/tmp", "/var/tmp", tempfile.gettempdir())
        self.temps = [Path(p) for p in dict.fromkeys(map(os.path.realpath, temps))]
        self.made: set[Path] = set()  # did not exist before
        self.changed = Places()  # is not any more what is on the disk now
        self.built: set[Path] = set()  # what a compiler has made
        self.unsure = Places()  # a folder with contents that are not known
        self.links: dict[str, tuple[Path, str]] = {}  # links that are new, and where they lead
        self.is_other = False  # Git has put the files of another commit here
        self.git = Index(self.project)

    # Where

    def at(self, name: str, folder: Path | None) -> Path:
        """The real place, with all links followed, as a program finds it."""
        if folder is None and not is_whole(name):
            raise Unclear("unknown_folder", name)
        if len(name) > 1024 or "\0" in name:
            raise Unclear("not_understood", name)
        name = on_disk(name)
        path = Path(os.path.realpath(os.path.join(folder or "/", name)))
        if self.unsure.covers(path.parent) or self.unsure.covers(Path(os.path.abspath(os.path.join(folder or "/", name))).parent):
            raise Unclear("changed_before", name)
        return self._behind(path, name) if self.links else path

    def _behind(self, path: Path, name: str) -> Path:
        """The place behind the links that this command itself makes."""
        if re.search(r"[^/.][^/]*/+\.\.(?:/|$)", name):  # Above such a link is another folder than the name says.
            raise Unclear("changed_before", name)
        for _ in range(8):
            text, link = fold(path.as_posix()), None
            while text and link is None:
                link, text = self.links.get(text), text.rpartition("/")[0]
            if link is None:
                return path
            path = Path(os.path.realpath(os.path.join(link[0].parent, link[1], *path.parts[len(link[0].parts) :])))
        raise Unclear("changed_before", name)

    def is_inside(self, path: Path, root: Path | None = None) -> bool:
        root = root or self.project
        if path == root or root in path.parents:
            return True
        above = path.parts[: len(root.parts)]
        if len(above) < len(root.parts) or fold("/".join(above)) != fold("/".join(root.parts)):
            return False
        try:  # The same words in another case are the same folder on most disks, but not on all.
            return os.path.samefile(Path(*above), root)
        except OSError:
            return False

    def is_temp(self, path: Path) -> bool:
        # A temporary folder holding a home or a checkout is real work, including its neighbours.
        # TMPDIR itself can sit below /tmp. Its separate children are separate areas.
        for temp in sorted(self.temps, key=lambda p: len(p.parts), reverse=True):
            if temp in path.parents:
                area = temp / path.relative_to(temp).parts[0]
                return not (self.is_inside(self.project, area) or self.is_inside(self.home, area) or self.is_inside(path))
        return False

    def matches(self, arg: Arg, folder: Path | None) -> list[Arg] | None:
        """The files that a pattern stands for right now. None when there are too many, or not all of it is known."""
        if not arg.known:
            return None
        lead, pattern_text = "/" if arg.startswith("/") else "./" if arg.startswith("./") else "", arg.glob
        if os.name == "nt" and is_whole(arg.glob):
            pattern_text = on_disk(arg.glob).replace("\\", "/")
            lead = Path(pattern_text).anchor.replace("\\", "/")
            pattern_text = pattern_text[len(lead) :]
        base = Path(lead) if lead not in ("", "./") else folder
        if base is None:
            return None
        found, budget = [""], [4000]
        for part in [p for p in pattern_text.split("/") if p]:
            following: list[str] = []
            for start in found:
                here = os.path.join(base, start) if start else str(base)
                if not re.search(r"[*?\[]", part):
                    plain = re.sub(r"\[(.)\]", r"\1", part)
                    if os.path.lexists(os.path.join(here, plain)):
                        following.append(os.path.join(start, plain))
                elif part == "**":
                    following.append(start)
                    following.extend(os.path.join(start, below) for below in _folders(here, budget))
                else:
                    pattern = re.compile(fnmatch.translate(re.sub(r"\[\^", "[!", part)))
                    following.extend(os.path.join(start, n) for n in _names(here, budget)
                                     if pattern.match(n) and (part.startswith(".") or not n.startswith(".")))  # fmt: skip
            found = following
            if budget[0] <= 0 or len(found) > _MOST:
                return None
        return [Arg(lead + name) for name in found if name]

    def each(self, arg: Arg, folder: Path | None) -> list[Arg]:
        """The single files that an argument names."""
        if not arg.glob:
            return [arg]
        found = self.matches(arg, folder)
        if found is None:
            raise Unclear("unknown_value", arg.glob)
        return found

    def redirect(self, path: Path) -> None:
        """A link or a whole folder was put here, so names below it may lead anywhere from now on."""
        self.changed.add(path)
        self.unsure.add(path)

    # What is done to them

    def read(self, arg: Arg, folder: Path | None, where: str = "") -> None:
        """Reading is harmless, except for keys and what else is private."""
        if arg.known and arg == "-":
            return
        if folder is None and not is_whole(arg):
            return self.effects.add("reads", arg, where)
        path = self.at(arg, folder)
        away = not self.is_inside(path)
        self.effects.add("reads", arg or ".", where, is_outside=away)
        if (is_secret(arg) or is_secret(path.as_posix() if away else path.relative_to(self.project).as_posix())) and not self.git.has(path):
            self.effects.add("gives_access", arg, where, "secret")
        return None

    def write(self, arg: Arg, folder: Path | None, where: str = "", *, adds: bool = False, edits: bool = False) -> None:
        """Making a file, or changing one. `adds`: the old contents stay. `edits`: a tool changes a part of them."""
        for one in self.each(arg, folder):
            path = self._target(one, folder, where)
            if path is None:
                continue
            if not os.path.lexists(path):
                self.made.add(path)
                self.effects.made.add(str(path))
            elif self._is_own(path):
                self.effects.made.add(str(path))
            elif not (adds or edits or path in self.made or path in self.changed) and self.is_lost(path):
                self.effects.add("replaces", one, where, is_outside=not self.is_inside(path))
            self.changed.add(path)

    def make_folder(self, arg: Arg, folder: Path | None, where: str = "") -> None:
        path = self._target(arg, folder, where)
        if path is not None and path in self.changed and self._is_made(path) and path.is_dir():
            self.made.add(path)
        while path is not None and not os.path.lexists(path):
            self.made.add(path)
            path = path.parent

    def delete(self, arg: Arg, folder: Path | None, where: str = "", *, moves: bool = False) -> None:
        """Taking a file or a folder away. A link goes, not what it leads to, unless the name ends with a slash."""
        for one in self.each(arg, folder):
            if not one.known and not one.made:
                raise Unclear("unknown_value", one or where)
            if one.made:
                continue
            path = self._entry_of(one, folder)
            away, temp = not self.is_inside(path), self.is_temp(path)
            is_above = path == self.project or path in self.project.parents
            is_kept = path in self.made or (temp and self._is_own(path)) or (
                not is_above and not away and not is_secret(one) and not self.is_lost(path)
            )
            if (rule := self._rule(one, path)) and not temp and os.path.lexists(path):
                self.effects.add("changes_setting", one, where, rule)
            self.effects.add("moves" if moves else "deletes", one, where, "temp" if temp else "", is_outside=away, is_kept=is_kept)
            if moves and away and not temp:
                self.effects.add("writes", one, where, is_outside=True)
            self.changed.add(path)

    def _entry_of(self, name: str, folder: Path | None) -> Path:
        """What a delete takes away. Only a slash at the end, or a dot, makes it go through a link."""
        head, tail = os.path.split(name)
        return self.at(head or ".", folder) / tail if tail not in ("", ".", "..") else self.at(name or "/", folder)

    def _rule(self, name: str, path: Path) -> str:
        inside = self.is_inside(path)
        return rule_of(name) or rule_of("/".join(path.parts[len(self.project.parts) :]) if inside else path.as_posix())

    def _target(self, arg: Arg, folder: Path | None, where: str) -> Path | None:
        """Says where something is written. None for places where it is gone at once."""
        if arg.known and _DEVICES.fullmatch(arg):
            return None
        if arg.startswith(("/dev/tcp/", "/dev/udp/")):
            self.effects.add("sends", arg.split("/")[3] if arg.count("/") > 3 else "", where, "data")
            return None
        if arg.made:
            self.effects.add("writes", arg, where, "temp", is_outside=True)
            return None
        if not arg.known and not (arg.safe == "name" and not is_whole(arg) and not arg.startswith(("~", "..")) and "/../" not in arg):
            raise Unclear("unknown_value", arg or where)
        if arg.known and not arg:
            return None  # An error, nothing is written.
        path = self.at(arg, folder)
        away, temp = not self.is_inside(path), self.is_temp(path)
        self.effects.add("writes", arg, where, "temp" if temp else "", is_outside=away)
        if (rule := self._rule(arg, path)) and not temp:
            self.effects.add("changes_setting", arg, where, rule)
        if self.is_other and path.parent != self.project:  # In another commit a folder can be a link.
            self.effects.add("runs_project", arg, where, "other commit")
        try:
            info = path.stat()
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1 and not temp and not self._is_made(path):
                raise Unclear("unknown_value", arg)  # The same file has another name somewhere.
        except OSError:
            pass
        return path if arg.known else None

    # What is lost

    def _is_made(self, path: Path) -> bool:
        """Something that a build or a tool makes again."""
        if not self.is_inside(path) or path == self.project:
            return False
        parts = path.parts[len(self.project.parts) :]
        for index, part in enumerate(parts):
            name = fold(part)
            if _MADE.fullmatch(name) or _MAYBE_MADE.fullmatch(name) and self.git.ignores(parts[: index + 1]):
                return True
        return False

    def is_lost(self, path: Path) -> bool:
        """Whether something goes away that neither Git nor a build can bring back."""
        if path in self.made or self._is_made(path):
            return False
        try:
            info = path.lstat()
        except OSError:
            return False
        if stat.S_ISLNK(info.st_mode):
            return not self.git.has(path) and not self._is_own(path)
        if not stat.S_ISDIR(info.st_mode):
            return bool(info.st_size) and not self._is_own(path) and not self.git.has(path)
        seen = 0
        for folder, folders, names in os.walk(path):
            here = Path(folder)
            folders[:] = [n for n in folders if not self._is_made(here / n)]
            for name in names:
                seen += 1
                if seen > _MOST or (here / name) not in self.made and not self._is_made(here / name) and not self._is_own(here / name) and not self.git.has(here / name):
                    return True
        return False

    def _is_own(self, path: Path) -> bool:
        """The agent made this file in this session, and nobody has changed it since."""
        if (before := self.own.get(str(path))) is None:
            return False
        try:
            info = path.lstat()
        except OSError:
            return False
        return before == (info.st_mtime_ns, info.st_size)


def _names(folder: str, budget: list[int]) -> Iterator[str]:
    try:
        names = os.listdir(folder)
    except OSError:
        return iter(())
    budget[0] -= len(names)
    return iter(names)


def _folders(folder: str, budget: list[int]) -> Iterator[str]:
    """All folders below, as ** means them."""
    for here, folders, names in os.walk(folder):
        budget[0] -= len(folders) + len(names)
        if budget[0] <= 0:
            return
        folders[:] = [name for name in folders if not name.startswith(".")]
        yield from (os.path.relpath(os.path.join(here, name), folder).replace(os.sep, "/") for name in folders)


class Index:
    """The files that Git has, read from its own list. Git is not started, because that could run something."""

    def __init__(self, project: Path) -> None:
        self.project = project
        self._data: bytes | None = None
        self._lines: list[str] | None = None
        self._odd: bool | None = None

    def folder(self) -> Path | None:
        """The folder of Git for this copy. In a copy of its own `.git` is a file that names it."""
        git = self.project / ".git"
        try:
            if git.is_dir():
                return git
            text = git.read_text(encoding="utf-8")[:4096]
        except (OSError, UnicodeDecodeError):
            return None
        return Path(os.path.realpath(self.project / text[7:].strip())) if text.startswith("gitdir:") else None

    def _list(self) -> bytes:
        if self._data is None:
            folder = self.folder()
            try:
                data = (folder / "index").read_bytes() if folder else b""
            except OSError:
                data = b""
            is_known = data[:4] == b"DIRC" and struct.unpack(">I", data[4:8])[0] in (2, 3) and len(data) < 60_000_000
            self._data = data if is_known else b""
        return self._data

    def has(self, path: Path) -> bool:
        """Whether Git has exactly what is in this file now."""
        try:
            name = os.fsencode(path.relative_to(self.project).as_posix())
            info = path.lstat()
        except (OSError, ValueError):
            return False
        data = self._list()
        at = self._entry(data, name)
        if at < 0:
            return False
        head = at - 62  # What stands before the name: times, numbers of the file, its size, the sum over its contents.
        sec, nano, *_, size = struct.unpack(">2I6I", data[head + 8 : head + 40])
        if size == info.st_size and sec == int(info.st_mtime) and nano in (0, info.st_mtime_ns % 1_000_000_000):
            return True
        if not stat.S_ISREG(info.st_mode) or info.st_size > 4_000_000:
            return False
        try:
            body = path.read_bytes()
        except OSError:
            return False
        # Git for Windows writes each line end into the folder as two characters and keeps it as one.
        same = [body, body.replace(b"\r\n", b"\n")] if sys.platform == "win32" else [body]
        return any(hashlib.sha1(b"blob %d\0" % len(text) + text, usedforsecurity=False).digest() == data[head + 40 : head + 60] for text in same)

    def has_all(self, folder: Path) -> bool:
        """Whether nothing that Git knows in this folder was changed since."""
        data, at, seen = self._list(), 12, 0
        count = struct.unpack(">I", data[8:12])[0] if data else 0
        is_wide = data[4:8] == b"\0\0\0\3"
        for _ in range(count):
            flags = struct.unpack(">H", data[at + 60 : at + 62])[0]
            start = at + (64 if is_wide and flags & 0x4000 else 62)
            end = data.find(b"\0", start)
            path = self.project / os.fsdecode(data[start:end])
            at += (end - at + 8) // 8 * 8
            if folder == self.project or folder in path.parents:
                seen += 1
                if seen > 3000 or not self.has(path):
                    return False
        return bool(data)

    def has_odd_names(self) -> bool:
        """Whether a file or a folder that Git knows begins with a dash, so that a program could take it for an option."""
        if self._odd is None:
            self._odd = bool(re.search(rb"\0-|\n", self._names()))
        return self._odd

    def _names(self) -> bytes:
        data, at, names = self._list(), 12, []
        for _ in range(struct.unpack(">I", data[8:12])[0] if data else 0):
            end = data.find(b"\0", at + 62)
            names.append(data[at + 62 : end])
            at += (end - at + 8) // 8 * 8
            if len(names) > 20_000:
                return b"\0-"
        return b"\0" + b"\0".join(names)

    def odd_setting(self, start: Path) -> str:
        """A setting of the copy that Git would find from here, when that is another one than the project's own, and the
        setting is none of those that Git writes by itself. Any folder with the right files in it is such a copy."""
        for here in (start, *start.parents):
            place = here / ".git"
            if here == self.project and place.exists():
                return ""
            if place.is_file():
                try:
                    place = Path(os.path.realpath(here / place.read_text(encoding="utf-8").removeprefix("gitdir:").strip()))
                except (OSError, UnicodeDecodeError):
                    return str(place)
                if place.parent.name in ("modules", "worktrees") and self.folder() and place.is_relative_to((self.folder() or place).parent):
                    return ""
            elif not place.is_dir():
                place = here
                if not ((here / "HEAD").exists() and (here / "objects").is_dir() and (here / "refs").is_dir()):
                    continue
            try:
                text = (place / "config").read_text(encoding="utf-8")
            except FileNotFoundError:
                return ""
            except (OSError, UnicodeDecodeError):
                return str(place)
            section = ""
            for line in text.splitlines():
                line = line.strip()
                if match := re.match(r"\[\s*([\w.-]+)", line):
                    section, line = match[1].lower(), line[line.find("]") + 1 :].strip()
                if line and line[0] not in "#;" and not _USUAL.fullmatch(f"{section}.{line.split('=')[0].strip().lower()}"):
                    return f"{section}.{line.split('=')[0].strip()}"
            return ""
        return ""

    def hooks(self, names: str) -> list[str]:
        """The hooks that would run, out of these. They can lie in a folder that the settings of this copy name."""
        git = self.folder()
        if git is None:
            return []
        common = git
        try:
            common = Path(os.path.realpath(git / (git / "commondir").read_text(encoding="utf-8").strip()))
        except (OSError, UnicodeDecodeError):
            pass
        folders = [common / "hooks"]
        try:
            if found := re.search(r"^\s*hookspath\s*=\s*\"?([^\"\n#;]+)", (common / "config").read_text(encoding="utf-8"), re.I | re.M):
                folders = [self.project / found[1].strip()]
        except (OSError, UnicodeDecodeError):
            pass
        return [str(folder / name) for folder in folders for name in names.split("|") if os.access(folder / name, os.X_OK)]

    @staticmethod
    def _entry(data: bytes, name: bytes) -> int:
        """Where the name of an entry begins. Its length stands right before it."""
        length = struct.pack(">H", min(len(name), 0xFFF))
        start = 12
        while (at := data.find(name + b"\0", start)) >= 0:
            if at >= 74 and (data[at - 2] & 0x0F, data[at - 1]) == (length[0], length[1]):
                return at
            start = at + 1
        return -1

    def ignores(self, parts: tuple[str, ...]) -> bool:
        """Whether .gitignore names this folder. Only the plain ways to write it."""
        if self._lines is None:
            try:
                text = (self.project / ".gitignore").read_text(encoding="utf-8")[:65_536]
            except (OSError, UnicodeDecodeError):
                text = ""
            lines = [line.strip() for line in text.splitlines()]
            self._lines = [] if any(line.startswith("!") for line in lines) else [line for line in lines if line[:1] not in ("", "#")]
        name, path = parts[-1], "/".join(parts)
        return any(
            (pattern := line.rstrip("/*").removeprefix("**/")) in (name, path, "/" + path) or pattern.startswith("*.") and fnmatch.fnmatch(name, pattern)
            for line in self._lines
        )
