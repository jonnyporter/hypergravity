"""The program begins here: python -I -S -B start.py. It talks as `docs-helper` does on the Mac, one line for each request."""

import importlib.util
import sys
from pathlib import Path

if __name__ == "__main__":
    # Loaded by its place, so that the files beside it hide no library.
    here = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location("pdf_reader", here / "__init__.py", submodule_search_locations=[str(here)])
    assert spec and spec.loader
    sys.modules["pdf_reader"] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sys.modules["pdf_reader"])
    from pdf_reader.work import main

    main()
