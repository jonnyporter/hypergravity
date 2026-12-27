"""The program begins here: python -I -B start.py '{"packages": [...], "voices": "/the/folder"}'"""

import ctypes
import importlib.util
import json
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    options = json.loads(sys.argv[1])
    # What macOS builds for the graphics chip stays in a folder of this name, so that it is there the next time. In a
    # signed app macOS ignores the variable, and the program has to say it itself.
    if name := os.environ.get("DIRHELPER_USER_DIR_SUFFIX"):
        ctypes.CDLL(None)._set_user_dir_suffix(name.encode())
    sys.path[:0] = options["packages"]
    # Loaded by its place, so that the files beside it hide no library.
    here = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location("voice_worker", here / "__init__.py", submodule_search_locations=[str(here)])
    assert spec and spec.loader
    sys.modules["voice_worker"] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sys.modules["voice_worker"])
    from voice_worker.work import main

    main(options)
