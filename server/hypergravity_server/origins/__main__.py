"""Reads the history of a project beside everything else: `python -m hypergravity_server.origins <file> <folder>`."""

from contextlib import suppress
import os
import sys

from .history import Index, Reader
from .journal import Journal
from .patience import expect_to_be_stopped

# Seconds of work for one commit. Thousands of changed files take one or two.
_LONGEST = 20


if __name__ == "__main__":
    # Some sandboxes disallow even lowering our own priority.
    with suppress(PermissionError):
        if hasattr(os, "nice"):  # On Windows whoever starts us says it.
            os.nice(10)
    expect_to_be_stopped()
    journal = Journal(sys.argv[1])
    Reader(journal, sys.argv[2], Index(journal), {}).read(_LONGEST)
