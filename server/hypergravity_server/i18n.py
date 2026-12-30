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

from .platform.names import here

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


def number(value: int | float, spec: str = ",", *, trim: bool = False) -> str:
    text = format(value, spec)
    if trim and "." in text:
        text = text.rstrip("0").rstrip(".")
    return _decimal(text)


def _decimal(text: str) -> str:
    source = text
    lang = CURRENT_LOCALE.get()
    if lang in ("de", "es", "pt-BR", "fr", "pl", "ru", "sv"):
        group = "." if lang in ("de", "es", "pt-BR") else "\u202f" if lang == "fr" else "\u00a0"
        text = text.translate(str.maketrans({",": group, ".": ","}))
    return Phrase(text, "_decimal", {"source": source})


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


class Phrase(str):
    """A rendered label can carry its inputs as far as a storage boundary."""

    key: str
    values: dict[str, Any]
    amount: int | float | None

    def __new__(cls, text: str, key: str, values: dict[str, Any], amount: int | float | None = None) -> Phrase:
        item = super().__new__(cls, text)
        item.key, item.values, item.amount = key, values, amount
        return item

    def __getnewargs__(self) -> tuple[str, str, dict[str, Any], int | float | None]:
        return str(self), self.key, self.values, self.amount


def t(key: str, default: str, /, **values: Any) -> str:
    lang = CURRENT_LOCALE.get()
    text = _render(here(default), catalog(lang).get(key) if lang != "en" else None, values)
    return Phrase(text, key, values)


def tn(key: str, n: int | float, forms: dict[str, str], /, **values: Any) -> str:
    lang = CURRENT_LOCALE.get()
    default = here(forms.get("one" if n == 1 else "other", forms["other"]))
    entries = catalog(lang).get(key) if lang != "en" else None
    translated = entries.get(plural(n)) if isinstance(entries, dict) else None
    values.setdefault("n", number(n))
    return Phrase(_render(default, translated, values), key, values, n)


def count(n: int, one: str, many: str | None = None) -> str:
    return tn("count." + one, n, {"one": "{n} " + one, "other": "{n} " + (many or one + "s")})


class Word(str):
    """Existing callers also pass a constant directly as a string."""
    key: str
    source: str

    def __new__(cls, key: str, source: str, *, resolve: bool = False) -> Word:
        item = super().__new__(cls, t(key, source) if resolve else here(source))
        item.key, item.source = key, source
        return item

    def __deepcopy__(self, memo: object) -> Word:
        return self

    def __getnewargs__(self) -> tuple[str, str]:
        return self.key, self.source

    def __call__(self) -> str:
        return t(self.key, self.source)


def has_key(value: object, key: str) -> bool:
    return isinstance(value, (Word, Phrase)) and value.key == key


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


def punctuate(text: str, sentence: str) -> str:
    if isinstance(text, Phrase) and str(text).rstrip(".") + "." == sentence:
        return Phrase(sentence, "_sentence", {"text": text})
    return sentence


def joined(parts: list[str]) -> str:
    return Phrase(listed(parts), "_list", dict(enumerate(parts)))


def recipe(text: str | None, clean: str | None) -> dict[str, Any] | None:
    """Only retain inputs that survived redaction in their entirety."""
    if text != clean:
        return None
    if isinstance(text, Word):
        return {"key": text.key}
    if not isinstance(text, Phrase):
        return None
    if text.key == "_decimal":
        return {"number": text.values["source"]}
    if text.key == "_sentence":
        inner = text.values["text"]
        data = recipe(inner, inner)
        return {"sentence": data} if data else None
    if text.key == "_list":
        parts = [recipe(value, value) for value in text.values.values()]
        return {"parts": parts} if all(parts) else None
    inputs = {}
    for name, value in text.values.items():
        if name == "n" and text.amount is not None:
            continue
        if str(value) not in text:
            return None
        inputs[name] = recipe(value, value) or str(value)
    return {"key": text.key, "values": inputs, "amount": text.amount}


def render(data: dict[str, Any] | None, fallback: str) -> str:
    """Use only named catalog entries, never a template from storage."""
    if not data:
        return fallback
    try:
        if "number" in data:
            return _decimal(data["number"])
        if "sentence" in data:
            text = render(data["sentence"], fallback)
            return punctuate(text, text.rstrip(".") + ".")
        if "parts" in data:
            return joined([render(part, "") for part in data["parts"]])
        key = data["key"]
        original = catalog("en")[key]
        values = {k: render(v, "") if isinstance(v, dict) else v for k, v in data.get("values", {}).items()}
        if isinstance(original, dict):
            return tn(key, data["amount"], original, **values)
        if fields(original) != values.keys():
            return fallback
        return t(key, original, **values)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError):
        return fallback


@cache
def _old_labels() -> dict[str, str]:
    return {text: key for key, text in catalog("en").items()
            if isinstance(text, str) and "{" not in text and not key.startswith(("hyg.", "day.", "month."))}


def label(text: str, data: dict[str, Any] | None = None) -> str:
    """Only for helper-owned fields. Never use on a message, title or user input."""
    if data:
        return render(data, text)
    if isinstance(text, Word):
        return text()
    if isinstance(text, Phrase):
        return render(recipe(text, text), text)
    if CURRENT_LOCALE.get() != "en" and (key := _old_labels().get(text)):
        return t(key, text)
    return text


def saved_text(raw: str | None, clean: str | None) -> tuple[str | None, str | None]:
    data = recipe(raw, clean)
    if not data or not clean:
        return clean, None
    with locale("en"):
        return render(data, clean), json.dumps(data, ensure_ascii=False)


def read_text(item: dict[str, Any], field: str) -> None:
    raw = item.pop(field + "_json", None)
    if not item.get(field):
        return
    try:
        item[field] = label(item[field], json.loads(raw) if raw else None)
    except (TypeError, ValueError):
        return


def categories(lang: str) -> set[str]:
    return {plural(i, lang) for i in (0, 1, 2, 5, 1_000_000)} | {"other"}


def issues(lang: str, data: dict[str, Any], kinds: dict[str, str]) -> Iterator[str]:
    baseline = data.get("_source", {})
    english_text = catalog("en")
    required = categories(lang)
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
        entries = {
            key: {form: value.get(form, value["other"]) for form in sorted(categories(args.start))}
            if isinstance(value, dict) else value for key, value in source.items()
        }
        print(json.dumps({**entries, "_source": source}, ensure_ascii=False, indent=2))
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
