"""Reads the history of a project beside everything else: `python -m hypergravity_server.origins <file> <folder>`."""

from contextlib import suppress
import os
import signal
import sys

from .history import Index, Reader
from .journal import Journal

# Seconds of work for one commit. Thousands of changed files take one or two.
_LONGEST = 20


def _stop(*_: object) -> None:
    raise TimeoutError


if __name__ == "__main__":
    # Some sandboxes disallow even lowering our own priority.
    with suppress(PermissionError):
        os.nice(10)
    signal.signal(signal.SIGPROF, _stop)
    journal = Journal(sys.argv[1])
    Reader(journal, sys.argv[2], Index(journal), {}).read(_LONGEST)
