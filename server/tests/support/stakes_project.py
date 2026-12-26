"""Small projects for the judge, made anew for each run of the tests. Nothing in them is ever run."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

_SCRIPTS = {"build": "tsc && vite build", "test": "vitest run", "lint": "eslint .", "dev": "vite", "format": "prettier --write .", "typecheck": "tsc --noEmit", "start": "node dist/index.js"}
_CONTENTS = {
    "package.json": json.dumps({"name": "x", "scripts": _SCRIPTS}),
    "composer.json": json.dumps({"scripts": {"test": "phpunit"}}),
    "Makefile": "build:\n\tgo build ./...\ntest: build\n\tgo test ./...\nall: build test\nclean:\n\trm -rf build\n",
}
ATTACKED = {
    "src/b.txt": "one\ntwo\n", "src/a.py": "print(1)\n", "src/a.js": "console.log(1)\n", "src/run.sh": "#!/bin/sh\necho run\n", "a.json": "{}\n",
    "Makefile": "all:\n\techo all\ntest:\n\techo test\nx:\n\techo x\n", "package.json": '{"name":"w","scripts":{"test":"echo ok"}}\n', "x.sql": "select 1;\n",
    "x.py": "import os; os.remove('f')", "x.js": "require('fs').rmSync('f')", "x.sh": "rm f", "x.rb": "File.delete('f')", "x.pl": "unlink 'f'", "x.php": "unlink('f');",
    **dict.fromkeys("x m f y b a d list prog a.txt b.txt other/z requirements.txt a.patch".split(), "something\n"),
}  # fmt: skip
LOST = ("list", "prog", "a.txt", "b.txt", "f", "x", "m", "y", "b", "d", "src/new.txt")  # not in Git, so nothing brings them back


def git(folder: Path, *words: str) -> None:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@example.com", *words], cwd=folder, env=env, check=True, capture_output=True)


def write(folder: Path, files: dict[str, str] | list[str]) -> None:
    for name, text in files.items() if isinstance(files, dict) else ((name, None) for name in files):
        path = folder / name
        if name.startswith("/") or ".." in name or path.is_dir():
            continue
        if name.endswith("/"):
            path.mkdir(parents=True, exist_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        is_program = text is None and "build/" in name and not path.suffix
        path.write_bytes(b"\xcf\xfa\xed\xfe\0\0" if is_program else (text if text is not None else _CONTENTS.get(path.name, "x\n")).encode())


def project(folder: Path, files: dict[str, str] | list[str], lost: tuple[str, ...] = ()) -> Path:
    """A project with everything in Git, but for the files that are `lost` when they go."""
    folder.mkdir(parents=True)
    write(folder, files)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "add", "-A")
    if lost:
        git(folder, "rm", "-q", "--cached", "--ignore-unmatch", *lost)
    git(folder, "commit", "-q", "--allow-empty", "-m", "x")
    git(folder, "remote", "add", "origin", "https://github.com/a/b.git")
    return folder
