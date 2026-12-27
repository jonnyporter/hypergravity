"""How a text sounds: from letters to the signs that the voice was taught with.

Nearly every word is in a list. For the others there are rules for endings, for words made of two, for abbreviations
and for the names that people who build software use all day. What is left over goes to a small network (`guessing.py`).
The lists, the signs and many of the rules come from misaki by hexgrad (Apache License 2.0).
"""

from __future__ import annotations

import re
import unicodedata
import zlib
from collections.abc import Callable
from pathlib import Path

from .figures import written_out

Guess = Callable[[list[str]], list[str]]

_VOWELS = frozenset("AIOQWYaiuæɑɒɔəɛɜɪʊʌᵻ")
_FULL, _HALF = "ˈ", "ˌ"
# After these an American t between two vowels is nearly a d.
_SOFTENS = frozenset("AIOWYiuæɑəɛɪɹʊʌ")
_ENDS = frozenset(".?!;:,—…")

# How a word is said that is written for eyes. Other words stand for it: a space keeps them apart, a plus joins them,
# and single capital letters are spelled. Between slashes are the sounds themselves, American and then British.
_OWN = {
    # Languages, tools and services.
    "json": "/ʤˈAsᵊn/", "jsonl": "/ʤˈAsᵊn/ L", "yaml": "/jˈæmᵊl/", "yml": "/jˈæmᵊl/", "toml": "/tˈɑmᵊl/tˈɒmᵊl/",
    "sqlite": "S Q light", "mysql": "my S Q L", "postgres": "/pˈOstɡɹɛs/pˈQstɡɹɛs/",
    "postgresql": "/pˈOstɡɹɛs/pˈQstɡɹɛs/ Q L", "mongodb": "/mˈɑŋɡO/mˈɒŋɡQ/ D B", "dynamodb": "dynamo D B",
    "mariadb": "/məɹˈiə/məɹˈiːə/ D B", "duckdb": "duck D B", "redis": "/ɹˈɛdɪs/", "rabbitmq": "rabbit M Q",
    "graphql": "graph Q L", "kafka": "/kˈɑfkə/kˈafkə/", "nginx": "engine X", "traefik": "traffic",
    "haproxy": "H A proxy", "kubernetes": "/kˌubəɹnˈɛTiz/kˌuːbənˈɛtɪz/", "kubectl": "cube control",
    "kubelet": "/kjˈublət/kjˈuːblət/", "vite": "/vˈit/vˈiːt/", "vitest": "/vˈitɛst/vˈiːtɛst/", "eslint": "E S lint",
    "esbuild": "E S build", "vercel": "/vəɹsˈɛl/vəsˈɛl/", "supabase": "/sˈupəbˌAs/sˈuːpəbˌAs/",
    "heroku": "/həɹˈOku/həɹˈQkuː/", "asana": "/əsˈɑnə/əsˈɑːnə/", "twilio": "/twˈɪliO/twˈɪlɪQ/", "tauri": "/tˈWɹi/",
    "zustand": "/zˈuʃtænd/zˈuːʃtand/", "circleci": "circle C I", "gitea": "/ɡɪtˈi/ɡɪtˈiː/",
    "forgejo": "/fɔɹʤˈAO/fɔːʤˈAQ/", "golang": "/ɡˈOlˌæŋ/ɡˈQlˌaŋ/", "scala": "/skˈɑlə/skˈɑːlə/",
    "clojure": "/klˈOʒəɹ/klˈQʒə/", "sinatra": "/sɪnˈɑtɹə/sɪnˈɑːtɹə/", "numpy": "/nˈʌmpˌI/", "scipy": "/sˈIpˌI/",
    "pytest": "/pˈItˌɛst/", "mypy": "/mˈIpˌI/", "pylint": "/pˈIlˌɪnt/", "pypi": "pie P I", "uv": "U V", "deno": "/dˈinO/dˈiːnQ/",
    "npx": "N P X", "nodejs": "node J S", "zsh": "Z shell", "sudo": "/sˈudu/sˈuːduː/", "cron": "/kɹˈɑn/kɹˈɒn/",
    "chmod": "change+mod", "chown": "change+own", "wget": "W get", "rsync": "/ˌɑɹsˈɪŋk/ˌɑːsˈɪŋk/", "systemd": "system D",
    "launchd": "launch D", "ffmpeg": "/ˌɛfˌɛfˈɛmpɛɡ/", "github": "/ɡˈɪthˌʌb/", "ollama": "/Olˈɑmə/Qlˈɑːmə/",
    "openai": "open A I", "chatgpt": "chat G P T", "deepseek": "deep+seek", "qwen": "/kwˈɛn/",
    "mixtral": "/mɪkstɹˈɑl/mɪkstɹˈɑːl/", "gguf": "G G U F", "xcode": "X+code", "xcodegen": "/ˈɛkskOdʤˌɛn/ˈɛkskQdʤˌɛn/",
    "xcframework": "X C framework", "swiftui": "swift U I", "uikit": "U I kit", "webrtc": "web R T C",
    "openid": "open I D", "oovra": "/ˈuvɹə/ˈuːvɹə/", "kache": "cache",
    # What stands on a desk or in a pocket.
    "macos": "mac O S", "ios": "I O S", "ipados": "I+pad O S", "watchos": "watch O S", "tvos": "T V O S",
    "visionos": "vision O S", "iphone": "I+phone", "ipad": "I+pad", "imac": "I+mac", "macbook": "mac+book",
    "xbox": "X+box", "wifi": "/wˈIfˌI/", "wi-fi": "/wˈIfˌI/", "nvme": "N V M E", "hdmi": "H D M I", "usb": "U S B",
    "gpu": "G P U", "cpu": "C P U", "ram": "/ɹˈæm/",
    # Words out of programs.
    "enum": "/ˈinʌm/ˈiːnʌm/", "struct": "/stɹˈʌkt/", "tuple": "/tˈʌpᵊl/", "mutex": "/mjˈutɛks/mjˈuːtɛks/",
    "regex": "/ɹˈɛʤɛks/", "config": "/kˈɑnfɪɡ/kˈɒnfɪɡ/", "tsconfig": "T S /kˈɑnfɪɡ/kˈɒnfɪɡ/", "cfg": "/kˈɑnfɪɡ/kˈɒnfɪɡ/",
    "arg": "/ˈɑɹɡ/ˈɑːɡ/", "param": "/pəɹˈæm/", "int": "/ˈɪnt/", "varchar": "/vˈɑɹʧˌɑɹ/vˈɑːʧˌɑː/", "eval": "/ɪvˈæl/",
    "async": "/ˈAsˌɪŋk/", "asyncio": "/ˈAsˌɪŋk/ I O", "goroutine": "/ɡˈOɹutˌin/ɡˈQɹuːtˌiːn/",
    "memoize": "/mˈɛmOˌIz/mˈɛmQˌIz/", "stdin": "standard in", "stdout": "standard out", "stderr": "standard error",
    "env": "/ˈɛnv/", "src": "source", "tmp": "temp", "lib": "/lˈɪb/", "dir": "directory", "str": "string",
    "cmd": "command", "msg": "message", "btn": "button", "img": "image", "pkg": "package", "ctx": "context",
    "ctrl": "control", "impl": "implementation", "attr": "attribute", "auth": "/ˈɔθ/ˈɔːθ/", "oauth": "/ˈOˌɔθ/ˈQˌɔːθ/",
    "authn": "/ˈɔθ/ˈɔːθ/ N", "authz": "/ˈɔθ/ˈɔːθ/ Z", "gitignore": "git ignore", "readme": "read+me", "todo": "to-do",
    "signin": "sign+in", "signup": "sign+up", "inline": "/ˈɪnlˌIn/", "iframe": "I+frame", "navbar": "/nˈævbˌɑɹ/nˈavbˌɑː/",
    "symlink": "/sˈɪmlˌɪŋk/", "py": "pie", "ascii": "/ˈæski/ˈæskɪ/", "jpeg": "/ʤˈApˌɛɡ/", "webp": "web P", "docx": "doc X",
    "plist": "/pˈilˌɪst/pˈiːlˌɪst/", "saas": "/sˈæs/", "paas": "/pˈæs/", "gui": "gooey",
    # Letters.
    "id": "I D", "os": "O S", "ai": "A I", "pr": "P R", "cli": "C L I", "ui": "U I", "ux": "U X", "api": "A P I",
    "url": "U R L", "uri": "U R I", "ide": "I D E", "ci": "C I", "qa": "Q A", "uuid": "U U I D", "utf": "U T F",
    "iso": "I S O", "io": "I O", "udp": "U D P", "orm": "O R M", "iot": "I O T", "ocr": "O C R", "aws": "A W S",
    "acp": "A C P", "utc": "U T C", "usd": "U S D",
    # From elsewhere.
    "vs": "versus", "et": "/ɛt/", "miz": "/mˈɪz/",
}
# In capitals these are never the word that they look like.
_LETTERS = frozenset("US IT AM PM IS CD PS AC DC EU UN AD ED ER OR".split()) - {"IS", "OR"}

_BEFORE_DOING = frozenset(
    "to will would can could should must may might shall do does did don't doesn't didn't won't can't cannot couldn't "
    "wouldn't shouldn't i you we they let's let please not never i'll you'll we'll they'll it'll and'll who'll also "
    "then always just only often usually simply directly automatically i'd you'd we'd they'd help helps gonna".split()
)
_BEFORE_THINGS = frozenset(
    "the a an this these those my your his her its our their no any each every some one two three four five six seven "
    "eight nine ten hundred of in on for with without by from as per another other new old first last next more many "
    "few both all several such what which whose same only main full current whole at into under over between".split()
)
_AFTER_DOING = frozenset(
    "the a an this that these those it them your my our their its his her all any each every both me us you everything "
    "something anything nothing".split()
)
_IT_DOES = frozenset("it he she which that who this what also now then never always".split())
_OPENS = frozenset("the a an this that my your our its his her each every then when if and once until after before".split())
_WHERE = frozenset("in at on of to for from by with within under inside and or but than as here there".split())
_HAVE_DONE = frozenset("i we he she it they already just and only".split())
# After "the" they are mostly still not things: "the invalid key", "a close call".
_KINDS_OF = frozenset("invalid close upset overhead elaborate deliberate compact content".split())
_IS = frozenset(
    "is are was were be been being am isn't aren't wasn't weren't it's that's he's she's they're we're i'm you're get "
    "gets got getting".split()
)
_HAS = frozenset("has have had having i've you've we've they've hasn't haven't hadn't i'd he'd she'd".split()) | _IS

_PIECES = re.compile(r"[A-Za-zÀ-ɏ]+(?:['.&_-]*[A-Za-zÀ-ɏ]+)*'?|\.\.\.|[.?!;:,—…()]|--?|–")
_HUMPS = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+")
_SOUNDS = re.compile(r"/([^/]+)/(?:([^/]+)/)?")


# --- Stress ------------------------------------------------------------------------------------


def _at_vowel(sounds: str, mark: str) -> str:
    """The mark goes right before the first vowel."""
    for i, c in enumerate(sounds):
        if c in _VOWELS:
            return sounds[:i] + mark + sounds[i:]
    return sounds


def _lighter(sounds: str) -> str:
    if _FULL in sounds:
        return sounds.replace(_HALF, "").replace(_FULL, _HALF)
    return sounds if _HALF in sounds else _at_vowel(sounds, _HALF)


def _heavier(sounds: str, *, by: float) -> str:
    """0.5 is a word that begins with a capital letter, 2 one that has only those."""
    if _FULL in sounds:
        return sounds
    if by >= 1 and _HALF in sounds:
        return sounds.replace(_HALF, _FULL)
    if _HALF in sounds:
        return sounds
    return _at_vowel(sounds, _FULL if by > 1 else _HALF)


def _joined(parts: list[str]) -> str:
    """Parts of one word: only the heavier ones keep their full weight."""
    parts = [part for part in parts if part]
    if len(parts) < 2 or sum(_FULL in part for part in parts) < 2:
        return "".join(parts)
    weights = sorted((_FULL in p, sum(2 if c in "AIOQWYʤʧ" else 1 for c in p), i) for i, p in enumerate(parts))
    for _, _, i in weights[: len(parts) // 2]:
        parts[i] = _lighter(parts[i])
    return "".join(parts)


# --- Words -------------------------------------------------------------------------------------


class Sayer:
    def __init__(self, list_file: Path, *, british: bool, guess: Guess | None = None) -> None:
        self.british = british
        self._guess = guess
        self._guessed: dict[str, str] = {}
        self._list: dict[str, str] = {}
        for line in zlib.decompress(list_file.read_bytes()).decode().split("\n"):
            word, _, sounds = line.partition("\t")
            self._list[word] = sounds

    def say(self, text: str) -> str:
        """The sounds of a text, with its marks."""
        pieces = _PIECES.findall(_unaccented(written_out(text, british=self.british)))
        if sum(len(piece) > 1 for piece in pieces if piece.isupper()) > 2 and all(not p.isalpha() or p.isupper() for p in pieces):
            pieces = [piece.lower() for piece in pieces]
        unknown = [word for piece in pieces if piece[0].isalpha() for word in self._unknown(piece)]
        if unknown and self._guess:
            self._guessed.update(zip(unknown, self._guess(unknown), strict=True))
        said: list[str] = []
        # From the end, because "the" and "to" depend on what comes next.
        following, next_word = None, ""
        for i in range(len(pieces) - 1, -1, -1):
            piece = pieces[i]
            if not piece[0].isalpha():
                mark = {"...": "…", "-": "", "--": "—", "–": "—"}.get(piece, piece)
                said.append(mark)
                if mark in _ENDS or not mark:
                    following, next_word = None if mark else following, "" if mark else next_word
                continue
            sounds = self._piece(piece, pieces, i, following, next_word)
            said.append(sounds)
            first = next((c for c in sounds if c not in "ˈˌ"), "")
            following, next_word = first in _VOWELS if first else following, piece.lower()
        text = ""
        for sounds in reversed(said):
            if sounds and text and sounds not in _ENDS and sounds != ")" and text[-1] != "(":
                text += " "
            text += sounds
        return text.replace("ɾ", "T").replace("ʔ", "t")

    def _unknown(self, piece: str) -> list[str]:
        if self._whole(piece) is not None:
            return []
        piece = piece[:-2] if piece.lower().endswith("'s") else piece
        parts = _HUMPS.findall(piece)
        return [part.lower() for part in parts if self._known(part) is None and part.lower() not in self._guessed]

    def _piece(self, piece: str, pieces: list[str], i: int, following: bool | None, next_word: str) -> str:
        lower = piece.lower()
        before = next((p.lower() for p in reversed(pieces[max(0, i - 1) : i]) if p[0].isalpha()), "")
        if (special := self._small(piece, lower, before, following, next_word)) is not None:
            return special
        kind = _kind(lower, pieces, i)
        if (whole := self._whole(piece, kind, following)) is not None:
            return whole
        if lower.endswith("'s"):
            return self._s(self._piece(piece[:-2], pieces, i, False, next_word))
        parts = []
        for part in _HUMPS.findall(piece):
            known = self._known(part)
            parts.append(known if known is not None else self._guessed.get(part.lower(), ""))
        # GitHub and MacBook are one word, getUserName and user_name are several.
        is_name = re.fullmatch(r"[A-Z][a-z]{2,5}[A-Z][a-z]{2,5}", piece) is not None
        if is_name and all(parts):
            return parts[0] + _lighter(parts[1])
        return " ".join(p for p in parts if p) if re.search(r"[._&]|[a-z][A-Z]", piece) else _joined(parts)

    def _small(self, piece: str, lower: str, before: str, following: bool | None, next_word: str) -> str | None:
        """The little words sound as what is around them wants it."""
        if lower == "the":
            return "ði" if following else "ðə"
        if lower == "a" and (piece == "a" or not before and following is not None and len(next_word) > 1):
            return "ɐ"
        if lower == "an":
            return "ɐn"
        if lower == "to":
            return {None: "tˈuː" if self.british else "tˈu", False: "tə", True: "tʊ"}[following]
        if piece == "I" and (not next_word or len(next_word) > 1):
            return "ˌI"
        if lower == "in":
            return "ˈɪn" if following is None else "ɪn"
        if piece == "am" and following is not None:
            return "ɐm"
        if lower == "that" and (not before or next_word in _IS or next_word in ("means", "makes", "will", "would")):
            return _part(self._list["that"], "DT")
        if lower == "used" and next_word == "to" and before not in _IS:
            return _part(self._list["used"], "VBD")
        return None

    def _whole(self, piece: str, kind: str = "", following: bool | None = False) -> str | None:
        """A word as it stands in the list, or with an ending, or one of our own."""
        lower = piece.lower()
        if (own := _OWN.get(lower)) is not None and not (piece.isupper() and lower in ("dir", "ram")):
            return self._own(own)
        if piece in _LETTERS:
            return self._spelled(piece)
        if (sounds := self._listed(piece, "None" if following is None else kind, kind)) is not None:
            return _heavier(sounds, by=0 if piece == lower else 2 if piece.isupper() and len(piece) > 1 else 0.5) \
                if piece != lower else sounds
        return self._known(piece, kind) if piece.replace("'", "").isalpha() and not _is_humped(piece) else None

    def _listed(self, word: str, *kinds: str) -> str | None:
        for form in dict.fromkeys((word, word.lower(), word.capitalize())):
            if entry := self._list.get(form):
                return _part(entry, *kinds)
        return None

    def _known(self, word: str, kind: str = "") -> str | None:
        """Without the network: from the list, by its ending, as letters or as two words in one."""
        lower, plain = word.lower(), word.replace("'", "")
        if (own := _OWN.get(lower)) is not None:
            return self._own(own)
        if (listed := self._listed(word, kind)) is not None:
            return listed
        if word.isupper() and 1 < len(plain) < 4:
            return self._spelled(plain)
        if (ending := self._ending(lower, kind)) is not None:
            return ending
        if len(plain) > 1 and (word.isupper() and len(plain) < 6 or not re.search("[aeiouy]", lower) and len(plain) < 7):
            return self._spelled(plain)
        if len(plain) > 2 and plain[:-1].isupper() and plain[-1] == "s" and len(plain) < 7:
            return self._s(self._spelled(plain[:-1]))
        return self._two_in_one(lower)

    def _own(self, own: str) -> str:
        said = []
        for word in re.findall(r"/\S+/|(?:[A-Z]s? ?)+(?![\w+])|\S+", own):
            if m := _SOUNDS.fullmatch(word):
                said.append(m[2] if self.british and m[2] else m[1])
            elif re.fullmatch(r"(?:[A-Z]s? ?)+", word):
                letters = self._spelled(re.sub("[ s]", "", word))
                said.append(self._s(letters) if word.endswith("s") else letters)
            else:
                first, *others = (self._listed(part) or "" for part in word.split("+"))
                said.append(first + "".join(map(_lighter, others)))
        return " ".join(said)

    def _spelled(self, word: str) -> str:
        letters = [self._list[c] for c in word.upper() if "A" <= c <= "Z"]
        return "".join([_lighter(letter) for letter in letters[:-1]] + letters[-1:])

    # --- Endings and words in words ---

    def _ending(self, word: str, kind: str) -> str | None:
        def stem(*forms: str, kind: str = kind) -> str | None:
            return next((s for f in forms if len(f) > 1 and (s := self._stem(f, kind)) is not None), None)

        if word.endswith("'s") and (found := stem(word[:-2])):
            return self._s(found)
        if word.endswith("'") and (found := stem(word[:-1])):
            return found
        if word.endswith("s") and not word.endswith("ss"):
            forms = [word[:-1]] + ([word[:-2]] if word.endswith("es") else []) + \
                ([word[:-3] + "y"] if word.endswith("ies") else [])
            if found := stem(*forms):
                return self._s(found)
        if word.endswith("ed") and not word.endswith("eed"):
            forms = [word[:-1], word[:-2]] + ([word[:-3]] if len(word) > 5 and word[-3] == word[-4] else []) + \
                ([word[:-3] + "y"] if word.endswith("ied") else [])
            if found := stem(*forms, kind="VERB"):
                return self._ed(found)
        if word.endswith("ing") and len(word) > 5:
            forms = [word[:-3], word[:-3] + "e"] + ([word[:-4]] if word[-4] == word[-5] else [])
            if found := stem(*forms, kind="VERB"):
                return self._soft(found) + "ɪŋ"
        for ending, sounds in _MORE:
            if word.endswith(ending) and len(word) > len(ending) + 2:
                short = word[: -len(ending)]
                forms = [short] + ([short + "e"] if ending[0] in "aei" else []) + \
                    ([short[:-1]] if ending[0] in "aei" and len(short) > 3 and short[-1] == short[-2] else []) + \
                    ([short[:-1] + "y"] if short.endswith("i") else [])
                if found := stem(*forms):
                    return (self._soft(found) if ending[0] in "aei" else found) + sounds[self.british]
        return None

    def _stem(self, word: str, kind: str) -> str | None:
        if (own := _OWN.get(word)) is not None:
            return self._own(own)
        return self._listed(word, kind)

    def _s(self, stem: str) -> str:
        if stem[-1] in "ptkfθ":
            return stem + "s"
        if stem[-1] in "szʃʒʧʤ":
            return stem + ("ɪz" if self.british else "ᵻz")
        return stem + "z"

    def _ed(self, stem: str) -> str:
        if stem[-1] in "pkfθʃsʧ":
            return stem + "t"
        if stem[-1] in "td":
            return (stem if stem[-1] == "d" else self._soft(stem)) + ("ɪd" if self.british else "ᵻd")
        return stem + "d"

    def _soft(self, stem: str) -> str:
        if not self.british and len(stem) > 1 and stem[-1] == "t" and stem[-2] in _SOFTENS:
            return stem[:-1] + "ɾ"
        return stem

    def _two_in_one(self, word: str) -> str | None:
        """`webhook` is web and hook, `refetch` is re and fetch."""
        for beginning, sounds in _BEGINNINGS:
            rest = word[len(beginning):]
            if word.startswith(beginning) and len(rest) > 2 and self._is_common(rest):
                if (found := self._stem(rest, "") or self._ending(rest, "")) is not None:
                    return sounds[self.british] + found
        best = None
        for i in range(3, len(word) - 2):
            first, second = word[:i], word[i:]
            if self._is_common(first) and self._is_common(second):
                parts = self._stem(first, ""), self._stem(second, "") or self._ending(second, "")
                if parts[0] and parts[1]:
                    evenness = min(len(first), len(second))
                    if best is None or evenness > best[0]:
                        best = evenness, _heavier(parts[0], by=2) + _lighter(parts[1])
        return best[1] if best else None

    def _is_common(self, word: str) -> bool:
        """The list also has many rare names, and every second word could be made of two of those."""
        if word in self._list:
            return len(word) > 3 or word in _LITTLE
        return word in _OWN or len(word) > 4 and self._ending(word, "") is not None


_MORE = (
    ("able", ("əbᵊl", "əbᵊl")), ("ability", ("əbˈɪləɾi", "əbˈɪlɪti")), ("ers", ("əɹz", "əz")), ("er", ("əɹ", "ə")),
    ("est", ("əst", "ɪst")), ("ly", ("li", "li")), ("ness", ("nəs", "nəs")), ("less", ("ləs", "ləs")),
    ("ful", ("fᵊl", "fᵊl")), ("ment", ("mᵊnt", "mᵊnt")), ("ments", ("mᵊnts", "mᵊnts")), ("ish", ("ɪʃ", "ɪʃ")),
    ("like", ("lˌIk", "lˌIk")), ("wise", ("wˌIz", "wˌIz")),
)
_BEGINNINGS = tuple(
    (beginning, (sounds, british or sounds)) for beginning, sounds, british in (
        ("un", "ʌn", ""), ("re", "ɹi", "ɹiː"), ("pre", "pɹi", "pɹiː"), ("de", "di", "diː"), ("non", "nˌɑn", "nˌɒn"),
        ("sub", "sˌʌb", ""), ("super", "sˌupəɹ", "sˌuːpə"), ("over", "ˌOvəɹ", "ˌQvə"), ("under", "ˌʌndəɹ", "ˌʌndə"),
        ("multi", "mˌʌlti", ""), ("auto", "ˌɔɾO", "ˌɔːtQ"), ("inter", "ˌɪntəɹ", "ˌɪntə"), ("anti", "ˌænti", ""),
        ("hyper", "hˌIpəɹ", "hˌIpə"), ("micro", "mˌIkɹO", "mˌIkɹQ"), ("mini", "mˌɪni", ""), ("mis", "mˌɪs", ""),
        ("co", "kˌO", "kˌQ"), ("up", "ʌp", ""), ("out", "Wt", ""),
    )
)
_LITTLE = frozenset(
    "web git app end out set pad map key box bar tab tag log run bug fix hub lab net top bot pop low off any one two way "
    "day day man men pre pro sub sum max min mid mix new non old own bit byt cut dev ops doc doc job kit let lid lit pin "
    "pip put red rod row sea see sky sun tip toe try use van war win yes air arm art bad bag bed big boy buy car cat cup "
    "dog dry ear eat egg eye far fat fee few fit fly for fun gap gas get got gun guy hat hit hot how ice its jet joy lay "
    "leg lie lip lot mad met mud nut oil pay pet pie pig pot raw sad say she shy sit six ski son spy sum tax tea ten tie "
    "tin toy tub two via wet who why zoo add age ago aid aim all and ant ape arc ash ask bay bee bet bid bow bus cab cap "
    "cop cow cry cue dad dam den did die dig dim dip dot due dye elf era eve fan fur gem gum guy ham hen her him hip his "
    "hop hug ink ion ivy jam jar jaw jog jug kid kin lab lap law led lug mob mom mop mug nap nod nor not now oak odd our "
    "owl pal pan par pat paw pea peg pen per pit pub pup rag ram ran rap rat ray rib rid rig rim rip rob rot rub rug rum "
    "rye sat saw sew sin sip sir sob tan tap tar the too tow tug vet wag was wax web wed wig won you zip".split()
)


def _part(entry: str, *kinds: str) -> str:
    """An entry is only the sounds, or several with the role of the word before each."""
    if "|" not in entry:
        return entry
    parts = dict(part.split("=") for part in entry.split("|"))
    return next((parts[kind] for kind in kinds if kind in parts), parts["DEFAULT"])


def _is_humped(word: str) -> bool:
    return re.search(r"[a-z][A-Z]", word) is not None


_OTHER_LETTERS = str.maketrans({"ß": "ss", "æ": "ae", "Æ": "Ae", "œ": "oe", "ø": "o", "Ø": "O", "đ": "d", "ł": "l", "Ł": "L"})


def _unaccented(text: str) -> str:
    text = unicodedata.normalize("NFD", text.translate(_OTHER_LETTERS))
    return "".join(c for c in text if not unicodedata.combining(c))


def _kind(word: str, pieces: list[str], i: int) -> str:
    """What a word does in its sentence, as far as its neighbours tell. "Record" is a thing after "a", and something to
    do after "to"."""
    before, earlier = _word_at(pieces, i - 1), _word_at(pieces, i - 2) if _word_at(pieces, i - 1) else ""
    after = _word_at(pieces, i + 1)
    if word in ("read", "reread"):
        if before in _HAS or earlier in _HAS:
            return "VBN"
        # Somebody who writes "I read the file" has read it.
        return "VBD" if before in _HAVE_DONE and not _BEFORE_DOING & {earlier} else ""
    if word in ("minute", "inside", "learned", "nearby", "bass"):
        return ""
    if word == "overall":
        return "ADV" if not before or not after else ""
    if before in _BEFORE_DOING or before in ("that", "which", "who") and earlier.endswith("s"):
        return "VERB"
    if word == "live":
        return "VERB" if after in _WHERE and before not in _IS else ""
    if word in _KINDS_OF and before in _BEFORE_THINGS and after and after not in _IS and after not in _WHERE:
        return "ADJ"
    if before in _BEFORE_THINGS:
        return "NOUN"
    if before in _IS:
        return "ADJ"
    if after in _AFTER_DOING:
        return "VERB"
    if not before:
        return "VERB" if word == "close" and after not in ("", "to", "by") else ""
    if word.endswith("s"):
        # "The server restarts." and "it restarts", but "after two restarts".
        does = before in _IT_DOES or not after and not before.endswith("s") and (not earlier or earlier in _OPENS)
        return "VERB" if does else "NOUN"
    return "VERB" if before.endswith("s") and before not in _BEFORE_THINGS else "NOUN"


def _word_at(pieces: list[str], i: int) -> str:
    return pieces[i].lower() if 0 <= i < len(pieces) and pieces[i][0].isalpha() else ""
