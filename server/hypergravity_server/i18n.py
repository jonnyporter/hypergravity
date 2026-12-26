"""Per-reader language. Catalogs are data, never format expressions or code.

Copy en.json to <tag>.json and edit the values. Keep a copy of the English
values under "_source" for change detection. Run python -m hypergravity_server.i18n de.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from functools import cache, wraps
from pathlib import Path
from string import Formatter
from typing import Any

LANGUAGES = ("en", "de", "es", "fr", "ja", "ko", "pl", "pt-BR", "ru", "sv", "zh")
CURRENT_LOCALE = ContextVar("locale", default="en")
DIRECTORY = Path(__file__).with_name("locales")
CATEGORIES = {"zero", "one", "two", "few", "many", "other"}


def language(header: str | None) -> str:
    selected, best = "en", 0.0
    for item in (header or "").split(","):
        tag, _, weight = item.strip().lower().partition(";")
        try:
            score = float(weight.strip().removeprefix("q=")) if weight else 1.0
        except ValueError:
            continue
        base = re.split(r"[-_.@]", tag.strip())[0]
        name = "pt-BR" if base == "pt" else base
        if name in LANGUAGES and best < score <= 1:
            selected, best = name, score
    return selected


@contextmanager
def locale(tag: str | None) -> Iterator[None]:
    token = CURRENT_LOCALE.set(language(tag))
    try:
        yield
    finally:
        CURRENT_LOCALE.reset(token)


def english[**P, R](function: Callable[P, R]) -> Callable[P, R]:
    @wraps(function)
    def call(*args: P.args, **kwargs: P.kwargs) -> R:
        with locale("en"):
            return function(*args, **kwargs)
    return call


@cache
def catalog(lang: str) -> dict[str, Any]:
    if lang in LANGUAGES:
        try:
            data = json.loads((DIRECTORY / f"{lang}.json").read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def plural(n: int | float, lang: str | None = None) -> str:
    """CLDR cardinal rules for the eleven languages. None uses zero or two."""
    lang = lang or CURRENT_LOCALE.get()
    if lang in ("ja", "ko", "zh"):
        return "other"
    n = abs(n)
    i = int(n)
    if lang in ("fr", "pt-BR") and i < 2:
        return "one"
    if lang in ("fr", "es", "pt-BR") and i and i == n and i % 1_000_000 == 0:
        return "many"
    if lang == "es":
        return "one" if n == 1 else "other"
    if "." in str(n):
        return "other"
    if lang in ("ru", "pl"):
        if i == 1 or (lang == "ru" and i % 10 == 1 and i % 100 != 11):
            return "one"
        if 2 <= i % 10 <= 4 and not 12 <= i % 100 <= 14:
            return "few"
        return "many"
    return "one" if n == 1 else "other"


def number(value: int | float, spec: str = ",") -> str:
    text = format(value, spec)
    lang = CURRENT_LOCALE.get()
    if lang in ("de", "es", "pt-BR", "fr", "pl", "ru", "sv"):
        group = "." if lang in ("de", "es", "pt-BR") else "\u202f" if lang == "fr" else "\u00a0"
        return text.translate(str.maketrans({",": group, ".": ","}))
    return text


def clock(at: datetime, military: bool = False) -> str:
    if military or CURRENT_LOCALE.get() != "en":
        return f"{at:%H:%M}"
    return f"{at:%I:%M %p}".removeprefix("0")


def date(at: datetime, weekday: bool) -> str:
    if weekday:
        return t(f"day.{at.weekday()}", at.strftime("%A"))
    lang = CURRENT_LOCALE.get()
    if lang in ("zh", "ja"):
        return f"{at.month}月{at.day}日"
    if lang == "ko":
        return f"{at.month}월 {at.day}일"
    month = t(f"month.{at.month}", at.strftime("%b"))
    if lang == "en":
        return f"{month} {at.day}"
    return f"{at.day}. {month}" if lang == "de" else f"{at.day} {month}"


def listed(items: Iterable[str]) -> str:
    return ("、" if CURRENT_LOCALE.get() in ("ja", "zh") else ", ").join(items)


@cache
def fields(template: str) -> set[str]:
    names = set()
    for _, name, spec, conversion in Formatter().parse(template):
        if name is not None:
            if not name.isidentifier() or spec or conversion:
                raise ValueError("Only named placeholders are allowed")
            names.add(name)
    return names


def _render(default: str, translated: object, values: dict[str, Any]) -> str:
    if isinstance(translated, str) and translated.strip() and translated != default:
        try:
            if fields(translated) == fields(default):
                return translated.format_map(values)
        except (ValueError, KeyError):
            pass
    return default.format_map(values) if values else default


def t(key: str, default: str, /, **values: Any) -> str:
    lang = CURRENT_LOCALE.get()
    return _render(default, catalog(lang).get(key) if lang != "en" else None, values)


def tn(key: str, n: int | float, forms: dict[str, str], /, **values: Any) -> str:
    lang = CURRENT_LOCALE.get()
    default = forms.get("one" if n == 1 else "other", forms["other"])
    entries = catalog(lang).get(key) if lang != "en" else None
    translated = entries.get(plural(n)) if isinstance(entries, dict) else None
    values.setdefault("n", number(n))
    return _render(default, translated, values)


def count(n: int, one: str, many: str | None = None) -> str:
    return tn("count." + one, n, {"one": "{n} " + one, "other": "{n} " + (many or one + "s")})


class Word(str):
    """Existing callers also pass a constant directly as a string."""
    key: str
    source: str

    def __new__(cls, key: str, source: str, *, resolve: bool = False) -> Word:
        item = super().__new__(cls, t(key, source) if resolve else source)
        item.key, item.source = key, source
        return item

    def __deepcopy__(self, memo: object) -> Word:
        return self

    def __getnewargs__(self) -> tuple[str, str]:
        return self.key, self.source

    def __call__(self) -> str:
        return t(self.key, self.source)


def constants(namespace: dict[str, Any]) -> Callable[[str], Any]:
    """Module __getattr__ resolves old string and mapping callers at access time."""
    def resolve(item: Any) -> Any:
        if isinstance(item, Word):
            return Word(item.key, item.source, resolve=True) if CURRENT_LOCALE.get() != "en" else item
        if isinstance(item, dict):
            return {key: resolve(value) for key, value in item.items()}
        if isinstance(item, tuple):
            return tuple(map(resolve, item))
        return item

    def localized(item: Any) -> bool:
        if isinstance(item, (tuple, dict)):
            return any(map(localized, item.values() if isinstance(item, dict) else item))
        return isinstance(item, Word)

    saved = {name: namespace.pop(name) for name in list(namespace) if localized(namespace[name])}

    def lookup(name: str) -> Any:
        if name not in saved:
            raise AttributeError(name)
        return resolve(saved[name])

    return lookup


def issues(lang: str, data: dict[str, Any], kinds: dict[str, str]) -> Iterator[str]:
    baseline = data.get("_source", {})
    english_text = catalog("en")
    required = {plural(i, lang) for i in (0, 1, 2, 5, 1_000_000)} | {"other"}
    for key, original in english_text.items():
        if lang != "en":
            if not isinstance(baseline, dict) or key not in baseline:
                yield f"{key} missing English source"
            elif baseline[key] != original:
                yield f"{key} English changed"
        entry = data.get(key)
        if isinstance(original, dict):
            if not isinstance(entry, dict):
                yield f"{key} missing plural forms"
                continue
            for form in sorted(required - entry.keys()):
                yield f"{key} missing {form}"
            for form in sorted(entry.keys() - CATEGORIES):
                yield f"{key} unknown form {form}"
            original = original["other"]
            variants = entry.values()
        else:
            variants = [entry]
        for text in variants:
            if not isinstance(text, str) or not text.strip():
                yield f"{key} missing"
                continue
            try:
                if fields(text) != fields(original):
                    yield f"{key} different placeholders"
            except ValueError:
                yield f"{key} invalid placeholders"
            if lang == "en":
                continue
            if re.search(r"[\u2013\u2014!]|(?i:\b(?:oops|please|successfully|worktree|rebase)\b)", text):
                yield f"{key} check voice"
            kind = kinds.get(key.split(".")[0])
            sample = re.sub(r"\{\w+\}", "1", text)
            if kind == "Button" and (len(sample) > 28 or len(sample.split()) > 4):
                yield f"{key} button too long"
            if kind in ("Line", "Note") and len(sample) > 78:
                yield f"{key} line too long"
            if kind in ("Sentence", "Question") and len(sample) > 160:
                yield f"{key} sentence too long"
    for key in sorted(data.keys() - english_text.keys() - {"_source"}):
        yield f"{key} obsolete"


def main() -> int:
    import argparse
    import sys

    from . import words

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("languages", nargs="*", metavar="LANG")
    parser.add_argument("--start", choices=LANGUAGES, help="Print a new catalog with its English snapshot")
    args = parser.parse_args()
    if args.start:
        source = catalog("en")
        print(json.dumps({**source, "_source": source}, ensure_ascii=False, indent=2))
        return 0
    kinds = dict(words.__annotations__)
    kinds.update({name: value.__annotations__.get("return") for name, value in vars(words).items()
                  if callable(value) and hasattr(value, "__annotations__")})
    errors = 0
    for tag in args.languages or [p.stem for p in sorted(DIRECTORY.glob("*.json"))]:
        if tag not in LANGUAGES:
            parser.error(f"Unknown language {tag}")
        data = catalog(tag)
        if not data:
            print(f"{tag} missing or invalid catalog", file=sys.stderr)
            errors += 1
            continue
        for issue in issues(tag, data, kinds):
            print(tag, issue)
            errors += 1
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
