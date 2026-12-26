"""Copies from an installation of MLX only what our program for MLX models uses.

pick-mlx.py pick <installed packages> <mlx_worker> <new folder>
pick-mlx.py check <the new folder> <mlx_worker>

It opens the program with every family of models that it can run, as it does itself later, and
copies the files that were opened. Then the check does the same with nothing but the copy.
"""

import importlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Opened only in the middle of the work: pictures in the formats that people send, and guessing ahead.
LATER = [
    "jinja2.debug", "jinja2.ext", "jinja2.sandbox", "tokenizers.decoders", "mlx_vlm.utils",
    "PIL.ImageOps", "PIL.BmpImagePlugin", "PIL.GifImagePlugin", "PIL.JpegImagePlugin", "PIL.MpoImagePlugin",
    "PIL.PngImagePlugin", "PIL.TiffImagePlugin", "PIL.WebPImagePlugin", "PIL.ExifTags", "PIL.ImageCms",
    "numpy.fft", "numpy.linalg", "numpy.ma", "numpy.random",
]
# These read or make something that a conversation has no use for.
WITHOUT = ("PIL/_avif", "PIL/_imagingft", "PIL/_imagingtk", "PIL/_tkinter_finder")
FAMILIES = "mlx_vlm.models"
GUESSING = "mlx_vlm.speculative"


def open_worker(packages: Path, worker: Path) -> dict[str, str]:
    """Opens all that may be needed. Answers with the families that did not open, and why."""
    sys.path[:0] = [str(packages)]
    spec = importlib.util.spec_from_file_location(
        "mlx_worker", worker / "__init__.py", submodule_search_locations=[str(worker)]
    )
    sys.modules["mlx_worker"] = module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    importlib.import_module("mlx_worker.networks").open_networks()
    for file in sorted(worker.rglob("*.py")):
        name = ".".join(("mlx_worker", *file.relative_to(worker).with_suffix("").parts))
        if file.name != "start.py":
            importlib.import_module(name.removesuffix(".__init__"))
    for name in LATER:
        importlib.import_module(name)
    failed = {}
    for package in (FAMILIES, GUESSING):
        folder = packages / package.replace(".", "/")
        for file in sorted(folder.rglob("*.py")):
            name = ".".join((package, *file.relative_to(folder).with_suffix("").parts))
            try:
                importlib.import_module(name.removesuffix(".__init__"))
            except Exception as problem:  # noqa: BLE001
                failed[name.removesuffix(".__init__")] = f"{type(problem).__name__}: {problem}"
    return failed


def libraries_of(file: Path, packages: Path) -> set[Path]:
    """The other libraries inside the packages that a compiled file needs."""
    told = subprocess.run(["otool", "-l", str(file)], capture_output=True, text=True, check=True).stdout
    places = [file.parent] + [
        Path(os.path.normpath(p.replace("@loader_path", str(file.parent))))
        for p in re.findall(r"cmd LC_RPATH\n.*\n\s+path (\S+)", told)
    ]
    found = set()
    for name in re.findall(r"cmd LC_LOAD_(?:WEAK_)?DYLIB\n.*\n\s+name (@\S+)", told):
        end = name.replace("@loader_path/", "").replace("@rpath/", "")
        there = [q for place in places if (q := Path(os.path.normpath(place / end))).is_file()]
        if not there:
            raise SystemExit(f"{file} needs {name}, which is not there")
        found.add(there[0])
    return {f for f in found if f.is_relative_to(packages)}


def pick(packages: Path, worker: Path, new: Path) -> None:
    failed = open_worker(packages, worker)
    files = {
        Path(file) for module in list(sys.modules.values())
        if (file := getattr(module, "__file__", None)) and Path(file).is_relative_to(packages)
    }
    # Families of which only a part opens are left out where that is the part with the words.
    families = sorted({p.name for p in (packages / FAMILIES.replace(".", "/")).iterdir() if p.is_dir()} - {"__pycache__"})
    broken = [f for f in families if f"{FAMILIES}.{f}" in failed or f"{FAMILIES}.{f}.language" in failed]
    files = {
        f for f in files
        if not any(f.is_relative_to(packages / FAMILIES.replace(".", "/") / b) for b in broken)
        and not str(f.relative_to(packages)).startswith(WITHOUT)
    }
    todo = [f for f in files if f.suffix == ".so"]
    while todo:
        more = libraries_of(todo.pop(), packages) - files
        files |= more
        todo += more
    metal = packages / "mlx/lib/mlx.metallib"
    files.add(metal)
    for file in sorted(files):
        to = new / file.relative_to(packages)
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file, to)
    # What their makers want said, for the packages that something is from.
    for info in packages.glob("*.dist-info"):
        shutil.copytree(info, new / info.name, ignore=shutil.ignore_patterns("INSTALLER", "REQUESTED", "WHEEL", "entry_points.txt", "top_level.txt"))
    built = subprocess.run(
        ["vtool", "-show-build", str(packages / "mlx/lib/libmlx.dylib")], capture_output=True, text=True, check=True
    ).stdout
    oldest = re.search(r"minos (\S+)", built).group(1)
    (new / "about.json").write_text(json.dumps({"needs_macos": oldest, "without": broken}, indent=1) + "\n")
    size = sum(f.stat().st_size for f in new.rglob("*") if f.is_file())
    print(f"    {len(files)} files, {size / 1e6:.0f} MB, {len(families) - len(broken)} families, macOS {oldest} or newer")
    print(f"    Left out: {', '.join(broken) or 'none'}")


def check(packages: Path, worker: Path) -> None:
    failed = open_worker(packages, worker)
    outside = sorted(
        name for name, module in sys.modules.items()
        if "site-packages" in (file := getattr(module, "__file__", None) or "") and not Path(file).is_relative_to(packages)
    )
    if failed or outside:
        raise SystemExit(f"The copy is not whole.\nDid not open: {failed}\nFrom elsewhere: {outside}")
    # Once more the way the app does it, with a model that has a word and no weights.
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel

    with tempfile.TemporaryDirectory() as model:
        Tokenizer(WordLevel({"a": 0}, unk_token="a")).save(f"{model}/tokenizer.json")
        options = {"packages": [str(packages)], "model": model, "context": 4096, "helper": "", "marks": 2}
        # It ends by itself when nobody holds its input open.
        with subprocess.Popen(
            [sys.executable, "-I", "-B", str(worker / "start.py"), json.dumps(options)],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        ) as program:
            told = program.stderr.read()
    if "in load_model" not in told or "ModuleNotFoundError" in told:
        raise SystemExit(f"The program does not come as far as the weights:\n{told[-1500:]}")


if __name__ == "__main__":
    what, *folders = sys.argv[1:]
    {"pick": pick, "check": check}[what](*(Path(os.path.realpath(f)) for f in folders))
