"""Makes the lists of words that the voices bring along, out of those of misaki (Apache License 2.0).

python3 lists.py <misaki's folder "data"> <where the lists go>

One line for each word: the word, a tab, and its sounds. A word that sounds different as another part of speech has
them all: `DEFAULT=ɹˈid|VBD=ɹˈɛd`. The program that speaks reads the packed files in 40 milliseconds.
"""

from __future__ import annotations

import json
import sys
import zlib
from pathlib import Path


def rows_of(data: Path, english: str) -> dict[str, str]:
    rows = {}
    # Those of the first list were checked by people, so they win.
    known = {**json.loads((data / f"{english}_silver.json").read_text()), **json.loads((data / f"{english}_gold.json").read_text())}
    for word, said in known.items():
        if not word.isascii() or " " in word:
            continue
        if isinstance(said, dict):
            said = {kind: sounds for kind, sounds in said.items() if sounds}
            is_one = set(said.values()) == {said["DEFAULT"]}
            said = said["DEFAULT"] if is_one else "|".join(f"{kind}={sounds}" for kind, sounds in said.items())
        rows[word] = said
    return rows


if __name__ == "__main__":
    data, out = map(Path, sys.argv[1:3])
    for english in ("us", "gb"):
        rows = rows_of(data, english)
        text = "\n".join(f"{word}\t{rows[word]}" for word in sorted(rows))
        (out / f"{english}.words").write_bytes(zlib.compress(text.encode(), 9))
        print(english, len(rows), "words")
