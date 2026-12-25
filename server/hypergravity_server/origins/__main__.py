"""Reads the whole history of a project beside everything else: `python -m hypergravity_server.origins <file> <folder>`."""

import os
import sys

from .history import Index, Reader
from .journal import Journal

if __name__ == "__main__":
    os.nice(10)
    journal = Journal(sys.argv[1])
    Reader(journal, sys.argv[2], Index(journal), {}).read()
