"""Writes one text with the licenses of everything inside the app.

licenses.py <python folder> <fonts text> <text about Python's parts> [<folder with texts> <folder with packages>]
"""

import re
import sys
from importlib.metadata import distributions
from pathlib import Path

LICENSE_FILE = re.compile(r"(licen[sc]e|copying|notice|authors)", re.IGNORECASE)


def paragraphs(text: str) -> str:
    """Joins hard line breaks, so the text wraps in the About window."""
    blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\x0c", "\n"))
    return "\n\n".join(" ".join(block.split()) for block in blocks if block.strip())


def section(title: str, body: str) -> str:
    return f"{'=' * 12} {title} {'=' * 12}\n\n{body}"


def noted(file: Path) -> str:
    return section(file.stem, paragraphs(file.read_text(encoding="utf-8")))


def of_packages(folder: Path, missing: list[str]) -> list[str]:
    texts = []
    for package in sorted(distributions(path=[str(folder)]), key=lambda item: item.metadata["Name"].lower()):
        name = package.metadata["Name"]
        files = [
            file
            for file in package.files or []
            if LICENSE_FILE.match(file.name) and ".dist-info" in str(file) and file.locate().is_file()
        ]
        body = "\n\n".join(paragraphs(file.locate().read_text(encoding="utf-8", errors="replace")) for file in files)
        # The pinned tokenizers wheel has only an Apache classifier.
        # The complete Apache text is supplied by cryptography in the helper.
        if not body and name == "tokenizers" and package.version == "0.23.3":
            body = "Hugging Face tokenizers. Apache License 2.0, reproduced under cryptography."
        if not body:
            missing.append(name)
            kind = package.metadata.get("License-Expression") or package.metadata.get("License") or "not stated"
            body = f"License: {kind.splitlines()[0]}"
        texts.append(section(f"{name} {package.version}", body))
    return texts


def main() -> None:
    root, fonts, parts = (Path(argument) for argument in sys.argv[1:4])
    library = next((root / "lib").glob("python3.*"))
    texts = [
        section("Fonts", paragraphs(fonts.read_text(encoding="utf-8"))),
        section(
            f"Python {sys.version.split()[0]}",
            paragraphs((library / "LICENSE.txt").read_text(encoding="utf-8")),
        ),
        parts.read_text(encoding="utf-8").strip(),
        # What the helper's own code took over from others.
        *(noted(file) for file in sorted(parts.parent.glob("*.txt")) if file != parts),
    ]
    missing: list[str] = []
    texts += of_packages(library / "site-packages", missing)
    if len(sys.argv) > 4:
        notes, engine = (Path(argument) for argument in sys.argv[4:6])
        texts += [noted(file) for file in sorted(notes.glob("*.txt"))]
        known = set(texts)
        texts += [text for text in of_packages(engine, missing) if text not in known]
    if missing:
        raise SystemExit(f"No license text inside: {', '.join(missing)}")
    print("\n\n".join(texts))


if __name__ == "__main__":
    main()
