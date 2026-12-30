"""Which letters the numbers on a page stand for, and how wide each of them is.

A PDF draws glyphs. Most fonts bring a list that says what each one means. Where that is missing, its name or the usual
order of the letters does.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from .objects import Document, Reader, Stream, is_word

_LETTERS = {
    "space": " ", "exclam": "!", "quotedbl": '"', "numbersign": "#", "dollar": "$", "percent": "%", "ampersand": "&",
    "quotesingle": "'", "parenleft": "(", "parenright": ")", "asterisk": "*", "plus": "+", "comma": ",", "hyphen": "-",
    "period": ".", "slash": "/", "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "colon": ":", "semicolon": ";", "less": "<", "equal": "=", "greater": ">",
    "question": "?", "at": "@", "bracketleft": "[", "backslash": "\\", "bracketright": "]", "asciicircum": "^",
    "underscore": "_", "grave": "`", "braceleft": "{", "bar": "|", "braceright": "}", "asciitilde": "~",
    "exclamdown": "¡", "cent": "¢", "sterling": "£", "fraction": "⁄", "yen": "¥", "florin": "ƒ", "section": "§",
    "currency": "¤", "quotedblleft": "“", "guillemotleft": "«", "guilsinglleft": "‹", "guilsinglright": "›", "fi": "fi",
    "fl": "fl", "ff": "ff", "ffi": "ffi", "ffl": "ffl", "endash": "–", "dagger": "†", "daggerdbl": "‡",
    "periodcentered": "·", "middot": "·", "paragraph": "¶", "bullet": "•", "quotesinglbase": "‚", "quotedblbase": "„",
    "quotedblright": "”", "guillemotright": "»", "ellipsis": "…", "perthousand": "‰", "questiondown": "¿", "acute": "´",
    "circumflex": "ˆ", "tilde": "˜", "macron": "¯", "breve": "˘", "dotaccent": "˙", "dieresis": "¨", "ring": "˚",
    "cedilla": "¸", "hungarumlaut": "˝", "ogonek": "˛", "caron": "ˇ", "emdash": "—", "AE": "Æ", "ordfeminine": "ª",
    "Lslash": "Ł", "Oslash": "Ø", "OE": "Œ", "ordmasculine": "º", "ae": "æ", "dotlessi": "ı", "dotlessj": "ȷ",
    "lslash": "ł", "oslash": "ø", "oe": "œ", "germandbls": "ß", "quoteleft": "‘", "quoteright": "’", "brokenbar": "¦",
    "copyright": "©", "registered": "®", "trademark": "™", "logicalnot": "¬", "degree": "°", "plusminus": "±",
    "onesuperior": "¹", "twosuperior": "²", "threesuperior": "³", "mu": "µ", "onequarter": "¼", "onehalf": "½",
    "threequarters": "¾", "multiply": "×", "divide": "÷", "minus": "−", "Eth": "Ð", "eth": "ð", "Thorn": "Þ",
    "thorn": "þ", "Dcroat": "Đ", "dcroat": "đ", "Euro": "€", "nbspace": " ", "sfthyphen": "\u00ad", "infinity": "∞",
    "notequal": "≠", "lessequal": "≤", "greaterequal": "≥", "approxequal": "≈", "equivalence": "≡", "partialdiff": "∂",
    "summation": "∑", "product": "∏", "integral": "∫", "radical": "√", "lozenge": "◊", "arrowleft": "←", "arrowup": "↑",
    "arrowright": "→", "arrowdown": "↓", "arrowboth": "↔", "arrowdblright": "⇒", "arrowdblleft": "⇐", "element": "∈",
    "universal": "∀", "existential": "∃", "proportional": "∝", "intersection": "∩", "union": "∪", "emptyset": "∅",
    "propersubset": "⊂", "reflexsubset": "⊆", "gradient": "∇", "logicaland": "∧", "logicalor": "∨", "similar": "∼",
    "prime": "′", "minute": "′", "second": "″", "asteriskmath": "∗", "bulletoperator": "∙", "square": "□",
    "filledbox": "■", "circle": "○", "H18533": "■", "checkmark": "✓", "nu": "ν", "sigma1": "ς", "theta1": "ϑ", "phi1": "φ",
}  # fmt: skip
_MARKS = {
    "acute": "ACUTE", "grave": "GRAVE", "circumflex": "CIRCUMFLEX", "dieresis": "DIAERESIS", "tilde": "TILDE", "ring": "RING ABOVE",
    "caron": "CARON", "cedilla": "CEDILLA", "ogonek": "OGONEK", "macron": "MACRON", "breve": "BREVE", "dotaccent": "DOT ABOVE",
    "hungarumlaut": "DOUBLE ACUTE", "commaaccent": "CEDILLA",
}  # fmt: skip
_MARKED = re.compile(rf"([A-Za-z])({'|'.join(_MARKS)})")
_BY_NUMBER = re.compile(r"uni((?:[0-9A-Fa-f]{4})+)|u([0-9A-Fa-f]{4,6})")

# The order of Adobe's own fonts, where it is not the one of ASCII.
_STANDARD = {
    39: "’", 96: "‘", 161: "¡¢£⁄¥ƒ§¤'“«‹›", 174: "fi", 175: "fl", 177: "–†‡·", 182: "¶•‚„”»…‰", 191: "¿", 193: "`´ˆ˜¯˘˙¨",
    202: "˚¸", 205: "˝˛ˇ—", 225: "Æ", 227: "ª", 232: "ŁØŒº", 241: "æ", 245: "ı", 248: "łøœß",
}  # fmt: skip
_SYMBOL = {
    34: "∀", 36: "∃", 39: "∋", 42: "∗", 45: "−", 64: "≅", 65: "ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖ", 92: "∴", 94: "⊥",
    97: "αβχδεφγηιϕκλμνοπθρστυϖωξψζ", 126: "∼", 160: "€ϒ′≤⁄∞ƒ♣♦♥♠↔←↑→↓°±″≥×∝∂•÷≠≡≈…", 191: "↵ℵℑℜ℘⊗⊕∅∩∪⊃⊇⊄⊂⊆∈∉∠∇®©™∏√⋅¬∧∨⇔⇐⇑⇒⇓◊",
    229: "∑", 242: "∫",
}  # fmt: skip
# How East Asian text is written that brings no list of its own.
_WRITTEN_AS = (
    ("UTF16", "utf-16-be"), ("UCS2", "utf-16-be"), ("RKSJ", "cp932"), ("EUC-H", "euc_jp"), ("EUC-V", "euc_jp"),
    ("GB", "gb18030"), ("B5", "cp950"), ("KSC", "cp949"),
)  # fmt: skip


@lru_cache(maxsize=8192)
def letter_of(name: str) -> str:
    """What a glyph with this name shows, or nothing."""
    name = name.split(".")[0]
    if "_" in name:
        return "".join(letter_of(part) for part in name.split("_"))
    if len(name) == 1 or name in _LETTERS:
        return _LETTERS.get(name, name)
    if marked := _MARKED.fullmatch(name):
        case = "CAPITAL" if marked[1].isupper() else "SMALL"
        try:
            return unicodedata.lookup(f"LATIN {case} LETTER {marked[1].upper()} WITH {_MARKS[marked[2]]}")
        except KeyError:
            return marked[1]
    if number := _BY_NUMBER.fullmatch(name):
        digits = number[1] or number[2]
        size = 4 if number[1] else len(digits)
        codes = [int(digits[at : at + size], 16) for at in range(0, len(digits), size)]
        return "".join(chr(code) for code in codes if code < 0x110000 and not 0xD800 <= code < 0xE000)
    try:
        return unicodedata.lookup(f"GREEK {'CAPITAL' if name[:1].isupper() else 'SMALL'} LETTER {name.upper()}")
    except KeyError:
        return ""


def _order(special: dict[int, str]) -> dict[int, str]:
    found = {code: chr(code) for code in range(32, 127)}
    for first, letters in special.items():
        if letters in ("fi", "fl"):
            found[first] = letters
        else:
            found |= {first + number: letter for number, letter in enumerate(letters)}
    return found


@lru_cache(maxsize=8)
def _usual(name: str) -> dict[int, str]:
    if name == "Symbol":
        return _order(_SYMBOL)
    if name == "ZapfDingbats":
        return {32: " "} | {code: chr(0x2701 + code - 33) for code in range(33, 127)}
    codec = {"WinAnsiEncoding": "cp1252", "MacRomanEncoding": "mac_roman"}.get(name)
    if codec is None:
        return _order(_STANDARD)
    found = {code: bytes([code]).decode(codec, "ignore") for code in range(32, 256)}
    return found | ({code: "•" for code in range(127, 256) if not found[code]} | {173: "-"} if codec == "cp1252" else {})


@dataclass
class Font:
    """`read` gives the letters of a text on the page, each with its width in parts of a thousand and whether it is a
    single space, which can be stretched."""

    letters: dict[int, str] = field(default_factory=dict)
    # For fonts with many letters: how many bytes a number has.
    lengths: tuple[int, ...] = (1,)
    codec: str = ""
    widths: dict[int, float] = field(default_factory=dict)
    usual_width: float = 500.0
    meant: dict[tuple[int, int], str] = field(default_factory=dict)
    ranges: list[tuple[int, int, int]] = field(default_factory=list)
    scale: float = 0.001

    def read(self, text: bytes) -> list[tuple[str, float, bool]]:
        found, at = [], 0
        while at < len(text):
            size, letter, code = self._next(text, at)
            found.append((letter, self.widths.get(code, self.usual_width), size == 1 and text[at] == 32))
            at += size
        return found

    def _next(self, text: bytes, at: int) -> tuple[int, str, int]:
        if self.codec:
            return self._written(text, at)
        for size in self.lengths:
            code = int.from_bytes(text[at : at + size], "big")
            if (size, code) in self.meant:
                return size, self.meant[size, code], code
        size = self._size_at(text, at)
        code = int.from_bytes(text[at : at + size], "big")
        return size, self.meant.get((size, code), self.letters.get(code, "")), code

    def _size_at(self, text: bytes, at: int) -> int:
        for size, low, high in self.ranges:
            if low <= int.from_bytes(text[at : at + size], "big") <= high:
                return size
        return self.lengths[-1]

    def _written(self, text: bytes, at: int) -> tuple[int, str, int]:
        sizes = (2, 4) if self.codec == "utf-16-be" else (1, 2, 4)
        for size in sizes:
            try:
                return size, text[at : at + size].decode(self.codec), -1
            except UnicodeDecodeError:
                continue
        return sizes[0], "", -1


def font_of(whole: Document, about: Any) -> Font:
    font = Font()
    if not isinstance(about, dict):
        font.letters = _usual("StandardEncoding")
        return font
    kind = whole.get(about, "Subtype")
    if kind == "Type0":
        _large(whole, about, font)
    else:
        _small(whole, about, font, kind)
    meant = whole.get(about, "ToUnicode")
    if isinstance(meant, Stream):
        _read_meaning(meant.data(), font)
    return font


def _small(whole: Document, about: dict[str, Any], font: Font, kind: Any) -> None:
    """At most 256 letters, one byte each."""
    base = str(whole.get(about, "BaseFont") or "").split("+")[-1]
    described = whole.get(about, "FontDescriptor")
    encoding = whole.get(about, "Encoding")
    named = encoding if isinstance(encoding, str) else whole.get(encoding, "BaseEncoding")
    if named is None and base.startswith(("Symbol", "ZapfDingbats")):
        named = "Symbol" if base.startswith("Symbol") else "ZapfDingbats"
    font.letters = dict(_usual(str(named or ("WinAnsiEncoding" if kind == "TrueType" else "StandardEncoding"))))
    if named is None and isinstance(program := whole.get(described, "FontFile"), Stream):
        font.letters |= _own_order(program.data())
    code = 0
    for one in whole.get(encoding, "Differences") or [] if isinstance(encoding, dict) else []:
        one = whole.look(one)
        if type(one) is int:
            code = one
        elif isinstance(one, str):
            font.letters[code] = letter_of(one)
            code += 1
    first, widths = whole.get(about, "FirstChar"), whole.get(about, "Widths")
    usual = whole.get(described, "MissingWidth")
    if type(first) is int and isinstance(widths, list):
        font.usual_width = float(usual) if isinstance(usual, int | float) else 0.0
        for number, width in enumerate(widths[:256]):
            if isinstance(width := whole.look(width), int | float):
                font.widths[first + number] = float(width)
    else:
        _guess_widths(font, base)
    matrix = whole.get(about, "FontMatrix")
    if kind == "Type3" and isinstance(matrix, list) and matrix and isinstance(matrix[0], int | float) and matrix[0]:
        font.scale = abs(float(matrix[0]))


def _guess_widths(font: Font, base: str) -> None:
    """The fourteen fonts that every reader has bring no widths. About right is enough to find the spaces."""
    if "Courier" in base:
        font.usual_width = 600.0
        return
    for code, letter in font.letters.items():
        narrow, wide = letter in " !'()*,-./:;I[\\]`fijlrt|", letter in "%@MWmw—…"
        font.widths[code] = 280.0 if narrow else 860.0 if wide else 670.0 if letter.isupper() else 530.0


_PUT = re.compile(rb"dup\s+(\d{1,3})\s*/([^\s/]+)\s+put")


def _own_order(program: bytes) -> dict[int, str]:
    """Older fonts say it themselves, in the part that can be read."""
    head = program.split(b"eexec", 1)[0]
    return {int(code): letter_of(name.decode("latin-1")) for code, name in _PUT.findall(head) if int(code) < 256}


def _large(whole: Document, about: dict[str, Any], font: Font) -> None:
    """As many letters as somebody wants, mostly two bytes each."""
    font.lengths, encoding = (2,), whole.get(about, "Encoding")
    if isinstance(encoding, Stream):
        _read_meaning(encoding.data(), font, only_sizes=True)
    elif isinstance(encoding, str) and not encoding.startswith("Identity"):
        font.codec = next((codec for part, codec in _WRITTEN_AS if part in encoding), "")
    below = whole.get(about, "DescendantFonts")
    inner = whole.look(below[0]) if isinstance(below, list) and below else None
    usual = whole.get(inner, "DW")
    font.usual_width = float(usual) if isinstance(usual, int | float) else 1000.0
    widths = whole.get(inner, "W")
    waiting = [whole.look(one) for one in widths] if isinstance(widths, list) else []
    at = 0
    while at + 1 < len(waiting):
        first, second = waiting[at], waiting[at + 1]
        if type(first) is int and isinstance(second, list):
            font.widths |= {first + n: float(w) for n, one in enumerate(second) if isinstance(w := whole.look(one), int | float)}
            at += 2
        elif type(first) is int and type(second) is int and at + 2 < len(waiting):
            if isinstance(waiting[at + 2], int | float):
                font.widths |= dict.fromkeys(range(first, min(second, first + 65_535) + 1), float(waiting[at + 2]))
            at += 3
        else:
            break


def _read_meaning(data: bytes, font: Font, *, only_sizes: bool = False) -> None:
    """The list that says what each number means. Texts in it are numbers and UTF-16."""
    waiting: list[Any] = []
    for one in Reader(data).values():
        if is_word(one, b"begincodespacerange", b"beginbfchar", b"beginbfrange"):
            waiting = []
        elif is_word(one, b"endcodespacerange"):
            for low, high in zip(waiting[::2], waiting[1::2], strict=False):
                if isinstance(low, bytes) and isinstance(high, bytes) and 0 < len(low) <= 4:
                    font.ranges.append((len(low), int.from_bytes(low, "big"), int.from_bytes(high, "big")))
        elif is_word(one, b"endbfchar") and not only_sizes:
            for code, means in zip(waiting[::2], waiting[1::2], strict=False):
                _add(font, code, means, 0)
        elif is_word(one, b"endbfrange") and not only_sizes:
            for low, high, means in zip(waiting[::3], waiting[1::3], waiting[2::3], strict=False):
                if isinstance(low, bytes) and isinstance(high, bytes):
                    first = int.from_bytes(low, "big")
                    for step in range(min(int.from_bytes(high, "big") - first, 65_535) + 1):
                        code = (first + step).to_bytes(max(len(low), 1), "big") if first + step < 256 ** max(len(low), 1) else b""
                        if isinstance(means, list):
                            _add(font, code, means[step] if step < len(means) else None, 0)
                        else:
                            _add(font, code, means, step)
        else:
            waiting.append(one)
    if font.ranges:
        font.ranges.sort()
    if font.meant and not only_sizes and font.lengths != (1,):
        font.lengths = tuple(sorted({size for size, _code in font.meant} | set(font.lengths[-1:])))


def _add(font: Font, code: Any, means: Any, step: int) -> None:
    if not isinstance(code, bytes) or not isinstance(means, bytes) or not code or len(font.meant) > 200_000:
        return
    if step:
        means = means[:-2] + ((int.from_bytes(means[-2:], "big") + step) & 0xFFFF).to_bytes(2, "big")
    text = means.decode("utf-16-be", "ignore") if len(means) > 1 else means.decode("latin-1")
    # Older small fonts name their numbers with two bytes there.
    size = 1 if font.lengths == (1,) and len(code) == 2 and code[0] == 0 else len(code)
    font.meant[size, int.from_bytes(code, "big")] = text.replace("\0", "")
