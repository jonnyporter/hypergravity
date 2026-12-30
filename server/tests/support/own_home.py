"""A home folder for the tests alone.

On Windows a program asks `USERPROFILE` and not `HOME` where the home folder is. A test that set only `HOME` once wrote its
settings for Claude Code over those of the person whose computer it ran on. So all of them get another one from the start, also
the programs that they start, and nothing runs when that did not work.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

REAL = Path.home()


def move_in() -> None:
    home = Path(tempfile.mkdtemp(prefix="hg-home-")).resolve()
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    os.environ["HOME"] = str(home)
    # Some tests commit under the name that the person has set.
    (home / ".gitconfig").write_text("[user]\n\tname = Test\n\temail = test@example.com\n[init]\n\tdefaultBranch = main\n", encoding="utf-8")
    if os.name == "nt":
        os.environ["USERPROFILE"] = str(home)
        os.environ["HOMEDRIVE"], os.environ["HOMEPATH"] = home.drive, str(home)[len(home.drive) :]
        for name, place in (("APPDATA", "AppData/Roaming"), ("LOCALAPPDATA", "AppData/Local")):
            (home / place).mkdir(parents=True)
            os.environ[name] = str(home / place)
    check()


def check() -> None:
    """Also before each test, since another one may have put the old values back."""
    for told in (Path.home(), Path(os.path.expanduser("~"))):
        if told == REAL or told.resolve() == REAL.resolve():
            raise SystemExit(f"The tests would write into the real home folder: {told}")
