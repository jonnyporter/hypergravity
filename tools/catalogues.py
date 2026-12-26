"""Check a language or make expanded test catalogues in a separate directory.

    python3 tools/catalogues.py de --since <last-reviewed-commit>
    python3 tools/catalogues.py de --expand /path/to/empty/directory

Keep each numbered slot once, in any order. Translate only the forms reported
for that language. Use the source comment for placement and character limits.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANGUAGES = "en de es fr ja ko pl pt-BR ru sv zh".split()
SLOT = re.compile(r"\{[1-9]\d*\}|\$\{applicationName\}|%\d*\$?@")


def forms(tag: str) -> set[str]:
    if tag in {"ja", "ko", "zh"}:
        return {"other"}
    if tag in {"pl", "ru"}:
        return {"one", "few", "many"}
    return {"one", "other"}


def unit(entry: dict, language: str) -> dict:
    return entry.get("localizations", {}).get(language, {}).get("stringUnit", {})


def check(strings: dict, tag: str, previous: dict | None = None) -> list[str]:
    problems = []
    for key, entry in strings.items():
        base, _, form = key.rpartition(".")
        if base + ".few" in strings and form in {"one", "few", "many", "other"}:
            if form not in forms(tag):
                continue
        source = unit(entry, "en").get("value", key)
        target = unit(entry, tag)
        text = target.get("value", "")
        if not text.strip():
            problems.append(f"{key} missing {tag} for {source!r}")
            continue
        if target.get("state") != "translated" or (
            previous is not None and key in previous
            and unit(previous[key], "en").get("value", key) != source
            and unit(previous[key], tag).get("value") == text
        ):
            problems.append(f"{key} review changed English {source!r}")
        if sorted(SLOT.findall(source)) != sorted(SLOT.findall(text)) or re.search("[{}]", SLOT.sub("", text)):
            problems.append(f"{key} keep the placeholders from {source!r}")
        if key == "DecisionError.questionAnswersMustGoToApi" and "/api/questions/{1}" not in text:
            problems.append(f"{key} preserve the example path")
        if key != source and text == key:
            problems.append(f"{key} shows a key")
        if re.search(r"[\u2014!]|(?i:\b(please|oops|successfully)\b)", text):
            problems.append(f"{key} check voice in docs/voice.md")
        context = entry.get("comment", "")
        button = "button" in context.lower() or key.endswith("Button")
        limit = re.search(r"Longest(?: each)?: (\d+)", context)
        length = len(SLOT.sub("", text))
        if tag == "de" and button and (len(text) > 28 or len(text.split()) > 4):
            problems.append(f"{key} German button exceeds 28 characters or four words")
        if limit and length > int(limit[1]) * (1 if tag == "en" else 1.3):
            problems.append(f"{key} exceeds space for {limit[1]} English characters")
        elif key.lower().endswith("line") and length > (60 if tag == "en" else 78):
            problems.append(f"{key} line too long")
    return problems


def catalogues() -> list[Path]:
    return [path for folder in ("shared/Resources", "mac/Hypergravity", "ios/Hypergravity")
            for path in sorted((ROOT / folder).glob("*.xcstrings"))]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag", choices=LANGUAGES)
    parser.add_argument("--since", help="compare English against this Git revision")
    parser.add_argument("--expand", type=Path, help="write bracketed test copies")
    args = parser.parse_args()
    total = 0
    for path in catalogues():
        data = json.loads(path.read_text())
        relative = path.relative_to(ROOT)
        strings = data["strings"]
        if args.expand:
            out = args.expand / relative
            out.parent.mkdir(parents=True, exist_ok=True)
            for key, entry in strings.items():
                en = unit(entry, "en").get("value", key)
                expanded = "[" + en + "~" * ((len(en) + 2) // 3) + "]"
                entry.setdefault("localizations", {})[args.tag] = {
                    "stringUnit": {"state": "translated", "value": expanded}
                }
            with out.open("x") as file:
                json.dump(data, file, ensure_ascii=False, indent=2)
            continue
        previous = None
        if args.since:
            raw = subprocess.check_output(["git", "show", f"{args.since}:{relative}"], cwd=ROOT)
            previous = json.loads(raw)["strings"]
        problems = check(strings, args.tag, previous)
        for issue in problems:
            print(relative, issue)
        total += len(problems)
    return int(total > 0)


if __name__ == "__main__":
    raise SystemExit(main())
