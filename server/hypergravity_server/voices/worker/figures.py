"""Writes out what a person says differently from how it is written: numbers, money, times, sizes and signs.

"Took 2.5s, 58/61 passed" becomes "Took two point five seconds, fifty eight of sixty one passed". What comes out has
only letters and marks that belong between sentences and their parts.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

_SMALL = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen"
).split()
_TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()
_LARGE = ((10**12, "trillion"), (10**9, "billion"), (10**6, "million"), (1000, "thousand"))
_NTH = {
    "one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth",
    "twelve": "twelfth",
}
_MONTHS = "January February March April May June July August September October November December".split()

# How one is called, and several. A letter alone means a unit only right behind a number.
_UNITS = {
    "ns": "nanosecond", "µs": "microsecond", "us": "microsecond", "ms": "millisecond", "s": "second", "sec": "second",
    "secs": "second", "min": "minute", "mins": "minute", "h": "hour", "hr": "hour", "hrs": "hour",
    "B": "byte", "kB": "kilobyte", "KB": "kilobyte", "MB": "megabyte", "GB": "gigabyte", "TB": "terabyte",
    "PB": "petabyte", "KiB": "kilobyte", "MiB": "megabyte", "GiB": "gigabyte", "TiB": "terabyte",
    "kbps": "kilobit per second", "Mbps": "megabit per second", "Gbps": "gigabit per second",
    "Hz": "hertz", "kHz": "kilohertz", "MHz": "megahertz", "GHz": "gigahertz", "dB": "decibel",
    "px": "pixel", "pt": "point", "fps": "frame per second", "tok": "token", "req": "request",
    "mm": "millimeter", "cm": "centimeter", "m": "meter", "km": "kilometer", "ft": "foot", "mi": "mile",
    "mph": "mile per hour", "g": "gram", "kg": "kilogram", "lb": "pound", "lbs": "pound", "oz": "ounce",
    "W": "watt", "kW": "kilowatt", "kWh": "kilowatt hour", "V": "volt", "mAh": "milliamp hour",
    "°C": "degree celsius", "°F": "degree fahrenheit", "°": "degree", "%": "percent",
}
_SAME = {"hertz", "kilohertz", "megahertz", "gigahertz", "percent"}
_EACH = {
    "s": "second", "sec": "second", "second": "second", "min": "minute", "minute": "minute", "h": "hour",
    "hr": "hour", "hour": "hour", "d": "day", "day": "day", "week": "week", "mo": "month", "month": "month",
    "yr": "year", "year": "year", "user": "user", "token": "token", "file": "file", "request": "request",
}
_MONEY = {"$": ("dollar", "cent"), "€": ("euro", "cent"), "£": ("pound", "penny"), "¥": ("yen", "")}
_TIMES = {"k": "thousand", "K": "thousand", "M": "million", "m": "million", "B": "billion", "bn": "billion"}
_SHORT = {
    "e.g.": "for example", "i.e.": "that is", "etc.": "etc", "vs.": "versus", "vs": "versus",
    "approx.": "approximately", "a.m.": "AM", "p.m.": "PM", "mr.": "mister", "mrs.": "missus", "ms.": "miz",
    "dr.": "doctor", "fig.": "figure", "w/": "with", "w/o": "without",
}
_PARTS = {"1/2": "one half", "1/3": "one third", "2/3": "two thirds", "1/4": "one quarter", "3/4": "three quarters"}
_SIGNS = {
    "&": " and ", "@": " at ", "+": " plus ", "=": " equals ", "×": " times ", "÷": " divided by ", "%": " percent ",
    "&&": " and ", "||": " or ", "!=": " is not ", "==": " equals ", "→": " to ", "≈": " about ", "≥": " at least ", "≤": " at most ", "±": " plus or minus ", "°": " degrees",
    "€": " euros", "£": " pounds", "$": " ", "#": " ", "•": ", ", "·": ", ", "|": ", ", "~": " ",
}
_PLAIN = str.maketrans({
    "’": "'", "‘": "'", "“": '"', "”": '"', "«": '"', "»": '"', "\u00a0": " ", "\u202f": " ", "\u2009": " ",
    "−": "-", "‐": "-", "‑": "-", "⁄": "/", "✓": " ", "✔": " ", "✗": " ", "…": "...",
})

_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_HEAD = r"(?<![\w.])"


# --- Numbers -----------------------------------------------------------------------------------


def cardinal(n: int, *, british: bool = False) -> str:
    if n < 20:
        return _SMALL[n]
    if n < 100:
        return _TENS[n // 10] + (f" {_SMALL[n % 10]}" if n % 10 else "")
    if n < 1000:
        rest = f"{' and' if british else ''} {cardinal(n % 100)}" if n % 100 else ""
        return f"{_SMALL[n // 100]} hundred{rest}"
    for size, name in _LARGE:
        if n >= size:
            if n >= 1000 * 10**12:
                break
            rest = n % size
            between = " and " if british and 0 < rest < 100 else " "
            return f"{cardinal(n // size, british=british)} {name}" + (
                f"{between}{cardinal(rest, british=british)}" if rest else ""
            )
    return digits(str(n))


def digits(text: str) -> str:
    return " ".join(_SMALL[int(c)] for c in text)


def ordinal(n: int, *, british: bool = False) -> str:
    before, _, last = cardinal(n, british=british).rpartition(" ")
    last = _NTH.get(last) or (last[:-1] + "ieth" if last.endswith("y") else last + "th")
    return f"{before} {last}".strip()


def year(n: int, *, british: bool = False) -> str:
    if n % 1000 < 10 or not 1000 < n < 10000:
        return cardinal(n, british=british)
    first, last = divmod(n, 100)
    return f"{cardinal(first)} {_two(last)}"


def _two(n: int) -> str:
    """The end of a year, of a time or of a number in a name."""
    return "hundred" if n == 0 else f"oh {_SMALL[n]}" if n < 10 else cardinal(n)


def short(text: str) -> str:
    """A number that is a name: 256 is "two fifty six", 404 is "four oh four"."""
    n = int(text)
    if text[0] == "0" and len(text) > 1 or len(text) > 4:
        return digits(text)
    if len(text) == 3 and n % 100:
        return f"{_SMALL[n // 100]} {_two(n % 100)}"
    if len(text) == 4 and n % 1000:
        return f"{cardinal(n // 100)} {_two(n % 100)}"
    return cardinal(n)


# --- Everything around them --------------------------------------------------------------------


class _Writer:
    def __init__(self, british: bool) -> None:
        self.british = british
        self._steps: list[tuple[re.Pattern[str], Callable[[re.Match[str]], str]]] = [
            (re.compile(pattern), write) for pattern, write in (
                (rf"{_HEAD}(\d{{4}})-(\d\d)-(\d\d)(?!\d)(?:T(?=\d))?", self._date),
                (rf"{_HEAD}(\d{{1,2}})/(\d{{1,2}})/(\d{{4}})(?!\d)", self._slashed),
                (r"\b([A-Z][a-z]{2,8})\.? (\d{1,2})(?:st|nd|rd|th)?\b(?!:)(?:(,?) (\d{4})\b)?", self._month_first),
                (r"\b(\d{1,2})(?:st|nd|rd|th)?\.? ([A-Z][a-z]{2,8})\b\.?(?: (\d{4})\b)?", self._day_first),
                (r"(?<=:[0-5]\d)\s?[-–]\s?(?=\d{1,2}:[0-5]\d)", lambda m: " to "),
                (rf"{_HEAD}([01]?\d|2[0-4]):([0-5]\d)(?::([0-5]\d))?(?![\d:])(?:\s?([AaPp])\.?[Mm]\b\.?)?", self._time),
                (rf"{_HEAD}(\d{{1,2}})\s?([AaPp])\.?[Mm]\b", self._hour),
                (rf"([$€£])({_NUMBER})[-–][$€£]?({_NUMBER})(?![\w.])", lambda m: f"{m[2]} to {m[1]}{m[3]}"),
                (rf"(?:US)?([$€£¥])\s?({_NUMBER})(?:\s?(k|K|M|m|B|bn|thousand|million|billion|trillion)\b)?", self._money),
                (r"(?<![\w.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?::(\d+))?(?!\w|\.\d)", self._address),
                (r"\b([Vv]|[Vv]ersion )(\d+(?:\.\d+)*)\b",
                 lambda m: f"{m[1] if len(m[1]) > 1 else 'version '}{self._dotted(m[2])}"),
                (r"(?<![\w.])\d+(?:\.\d+){2,}\b", lambda m: self._dotted(m[0])),
                (r"(?<![\w/.])24/7\b", lambda m: "twenty four seven"),
                (r"(?<![\w/.])[123]/[234](?![\w/])", lambda m: _PARTS.get(m[0], m[0])),
                (rf"(?<![\w/.])({_NUMBER})\s?/\s?({_NUMBER})(?![\w/])", lambda m: f"{m[1]} of {m[2]}"),
                (rf"(?<![\w.-])({_NUMBER})(?:-| ?– ?)({_NUMBER})(?![\w-]*\d)", lambda m: f"{m[1]} to {m[2]}"),
                (r"(?<![\w.)])\+(?=\d)", lambda m: "plus "),
                (r"(?<![\w.)\"'])-(?=[\d.])", lambda m: "minus "),
                (r"(?i)(?:(?<=\bthe )|(?<=\bmid.)|(?<=\bearly )|(?<=\blate ))(\d0)'?s\b", self._decade),
                (r"(?<![\w.])(1[5-9]\d0|20\d0)'?s\b", self._decade),
                (r"(?<!\w)(\d{2,5})\s?[x×]\s?(\d{2,5})(?!\w)", lambda m: f"{short(m[1])} by {short(m[2])}"),
                (rf"(?<![\w.])({_NUMBER})\s?[x×](?!\w)", lambda m: f"{m[1]} time{'' if m[1] == '1' else 's'}"),
                (rf"(?<![\w.])([-+]?)({_NUMBER})h ?(\d+)m\b", self._long),
                (rf"(?<![\w.])([-+]?)({_NUMBER})m ?(\d+)s\b", self._long_seconds),
                (rf"(?<![\w.])({_NUMBER})m\b(?![/²])", lambda m: f"{m[1]} minute{'' if m[1] == '1' else 's'}"),
                (rf"(?<![\w.])({_NUMBER})(\s?)({'|'.join(sorted(map(re.escape, _UNITS), key=len, reverse=True))})"
                 r"(?![\w°])(?:\s?/\s?([a-z]+)\b)?", self._unit),
                (rf"(?<![\w.])({_NUMBER})(k|M|bn)\b", lambda m: f"{m[1]} {_TIMES[m[2]]}"),
                (r"(?<=[a-z\d)])\s?/\s?(s|sec|second|min|minute|h|hr|hour|d|day|week|mo|month|yr|year|user|token)\b",
                 lambda m: f" per {_EACH[m[1]]}"),
                (r"(?i)\b(http|status|error|code|port) (\d{3,5})\b", lambda m: f"{m[1]} {short(m[2])}"),
                (r"(?<![\w.,])404(?![\w%]|[.,]\d)", lambda m: "four oh four"),
                (r"\b([1-5]\d\d)(?= (?:errors?|responses?|status|pages?|redirects?)\b)", lambda m: short(m[1])),
                (r"(?<![\w.])#(?=\d)", lambda m: "number "),
                (r"(?<!\w)~\s?(?=[\d$])", lambda m: "about "),
                (r"(?<!\w)>\s?=\s?(?=[\d$])", lambda m: "at least "),
                (r"(?<!\w)<\s?=\s?(?=[\d$])", lambda m: "at most "),
                (r"(?<!\w)>\s?(?=[\d$])", lambda m: "more than "),
                (r"(?<!\w)<\s?(?=[\d$])", lambda m: "less than "),
                (r"(?<![\w.])(\d+)(st|nd|rd|th)\b", lambda m: ordinal(int(m[1]), british=british)),
                (r"(?<![\w.,])(1[5-9]\d\d|20\d\d)(?![\w,]\d|\.\d|\w)", self._maybe_year),
                (rf"(?<![A-Za-z\d.])({_NUMBER})(?![\d])", self._number),
                (r"\d+", lambda m: f" {short(m[0])} "),
            )
        ]

    def write(self, text: str) -> str:
        for pattern, write in self._steps:
            text = pattern.sub(write, text)
        return text

    def _cardinal(self, n: int) -> str:
        return cardinal(n, british=self.british)

    def _number(self, m: re.Match[str]) -> str:
        return self._amount(m[1]) + (" " if m.end() < len(m.string) and m.string[m.end()].isalpha() else "")

    def _amount(self, text: str) -> str:
        whole, _, part = text.replace(",", "").partition(".")
        said = digits(whole) if len(whole) > 1 and whole[0] == "0" else self._cardinal(int(whole))
        return f"{said} point {digits(part)}" if part else said

    def _dotted(self, text: str) -> str:
        return " point ".join(self._cardinal(int(part)) if len(part) < 4 else digits(part) for part in text.split("."))

    # --- Days and times ---

    def _day(self, month: int, day: int, year_there: str | None) -> str | None:
        if not (1 <= month <= 12 and 1 <= day <= 31):
            return None
        nth, name = ordinal(day), _MONTHS[month - 1]
        said = f"the {nth} of {name}" if self.british else f"{name} {nth}"
        return f"{said}, {year(int(year_there), british=self.british)}" if year_there else said

    def _date(self, m: re.Match[str]) -> str:
        return self._day(int(m[2]), int(m[3]), m[1]) or m[0]

    def _slashed(self, m: re.Match[str]) -> str:
        first, second = int(m[1]), int(m[2])
        month, day = (second, first) if self.british and second <= 12 or first > 12 else (first, second)
        return self._day(month, day, m[3]) or m[0]

    def _month_first(self, m: re.Match[str]) -> str:
        return self._named(m[1], m[2], m[4], m[0])

    def _day_first(self, m: re.Match[str]) -> str:
        return self._named(m[2], m[1], m[3], m[0])

    def _named(self, name: str, day: str, year_there: str | None, whole: str) -> str:
        found = [i for i, month in enumerate(_MONTHS, 1) if month == name or name in (month[:3], month[:4])]
        return (self._day(found[0], int(day), year_there) if found else None) or whole

    def _time(self, m: re.Match[str]) -> str:
        hour, minute, second, half = int(m[1]), int(m[2]), m[3], m[4]
        if second and m[1] == "0":
            return self._long_seconds(re.match(r"()(\d+):(\d+)", f"{minute}:{int(second)}"))  # type: ignore[arg-type]
        if minute:
            said = f"{cardinal(hour)} {_two(minute)}"
        elif half:
            said = cardinal(hour)
        else:
            said = f"{cardinal(hour)} o'clock" if 0 < hour < 13 else f"{cardinal(hour)} hundred" if hour else "midnight"
        said += f" and {cardinal(int(second))} seconds" if second and int(second) else ""
        return f"{said} {half.upper()}M" if half else said

    def _hour(self, m: re.Match[str]) -> str:
        return f"{cardinal(int(m[1]))} {m[2].upper()}M"

    def _maybe_year(self, m: re.Match[str]) -> str:
        """1939 files are not a year. Before a word for several things it is counted."""
        after = re.match(r"\s+([a-z]+)", m.string[m.end():])
        is_counted = after is not None and (after[1].endswith("s") and after[1] not in ("is", "was", "has", "as") or
                                            after[1] in ("passed", "failed", "skipped", "people"))
        return self._cardinal(int(m[1])) if is_counted else year(int(m[1]), british=self.british)

    def _decade(self, m: re.Match[str]) -> str:
        n = int(m[1])
        said = year(n) if n > 99 else cardinal(n)
        return said[:-1] + "ies" if said.endswith("y") else said + "s"

    # --- Amounts ---

    def _money(self, m: re.Match[str]) -> str:
        one, small = _MONEY[m[1]]
        amount, size = m[2].replace(",", ""), m[3]
        if size:
            return f"{self._amount(amount)} {_TIMES.get(size, size)} {_several(one)}"
        whole, _, part = amount.partition(".")
        if part and (len(part) != 2 or not small):
            return f"{self._amount(amount)} {_several(one)}"
        said = [f"{self._cardinal(int(whole))} {one if int(whole) == 1 else _several(one)}"] if int(whole) or not int(part or 0) else []
        if int(part or 0):
            said.append(f"{cardinal(int(part))} {small if int(part) == 1 else _several(small)}")
        return " and ".join(said)

    def _unit(self, m: re.Match[str]) -> str:
        amount, unit, each = m[1], m[3], m[4]
        if each and each not in _EACH:
            return m[0]
        # "5 B" and "3 h" are rare, and mostly something else than "5B" and "3h".
        if unit == "B" or unit == "W" and m[2]:
            return m[0]
        name = _UNITS[unit]
        name = name if amount == "1" else _several(name)
        return f"{self._amount(amount)} {name}" + (f" per {_EACH[each]}" if each else "")

    def _long(self, m: re.Match[str]) -> str:
        return f"{m[1]}{m[2]} hour{'' if m[2] == '1' else 's'} {m[3]} minute{'' if m[3] == '1' else 's'}"

    def _long_seconds(self, m: re.Match[str]) -> str:
        return f"{m[1]}{m[2]} minute{'' if m[2] == '1' else 's'} {m[3]} second{'' if m[3] == '1' else 's'}"

    def _address(self, m: re.Match[str]) -> str:
        said = " dot ".join(short(part) for part in m.groups()[:4])
        return f"{said}, port {short(m[5])}" if m[5] else said


def _several(name: str) -> str:
    first, space, rest = name.partition(" ")
    if first in ("mile", "frame", "kilobit", "megabit", "gigabit", "degree"):
        return f"{first}s{space}{rest}"
    if name in _SAME or name == "yen":
        return name
    return {"foot": "feet", "penny": "pence"}.get(name, name + "s")


_WRITERS = {british: _Writer(british) for british in (False, True)}
_SHORT_RE = re.compile(
    r"(?<![\w.])(" + "|".join(sorted(map(re.escape, _SHORT), key=len, reverse=True)) + r")(?!\w)", re.IGNORECASE
)
_SIGNS_RE = re.compile("|".join(sorted(map(re.escape, _SIGNS), key=len, reverse=True)))


def written_out(text: str, *, british: bool = False) -> str:
    text = unicodedata.normalize("NFC", text.translate(_PLAIN))

    def shortened(m: re.Match[str]) -> str:
        said = _SHORT[m[0].lower()]
        rest = text[m.end():].lstrip()
        # The point at the end of a sentence belongs to both.
        return said + ("." if m[0].endswith(".") and (not rest or rest[0].isupper()) and not said.startswith("m") else "")

    text = _SHORT_RE.sub(shortened, text)
    text = re.sub(r"-+>|=+>", " to ", text)
    text = re.sub(r"\b([CF])#", r"\1 sharp", text)
    text = re.sub(r"(?<=\d) ?\* ?(?=\d)", " times ", text)
    text = _WRITERS[british].write(text)
    text = re.sub(r"(?<=\w)\s?/\s?(?=\w)", " ", text)
    text = _SIGNS_RE.sub(lambda m: _SIGNS[m[0]], text)
    text = re.sub(r"\s+([,.;:!?)])", r"\1", re.sub(r"\(\s+", "(", text))
    return re.sub(r"[ \t]+", " ", text).strip()
