"""Watch for a run of identical sentences in what the model says."""

from __future__ import annotations

import re

# Split before the space, so a possible copy takes its leading space with it.
_BREAK = re.compile(r'(?<=\S)(?=\n)|(?<=[.!?。”？！"])(?=\s)|(?<=[。？！])(?=\S)')
_DATA = re.compile(r'[|{}\[\]<>;=\t]|\s{3}|,\S')
_FENCE = re.compile(r"`{3,}|~{3,}")
_PERIOD = 12
_SENTENCE = tuple('.?!。？！"”')


class Prose:
    """Hold possible copies until they differ. Ordinary text goes out as it arrives."""

    def __init__(self, kind: str, asked: str = "") -> None:
        # Somebody may want the same sentence fifty times. Then it stands in the question.
        self.kind, self._asked = kind, " ".join(asked.split()).casefold() if kind == "text" else ""
        self._recent: list[str] = []
        self._runs = [0] * _PERIOD
        self._held: list[str] = []
        self._part = ""
        self._sent = 0
        self._fence = ""
        self._skip = False
        self._long = False
        # How many plain sentences came since the last line that looks like data.
        self._plain_run = 0
        self.cut = 0

    def feed(self, text: str) -> str:
        part = self._part + text
        start, out = 0, ""
        for end in _BREAK.finditer(part, max(1, len(self._part))):
            out += self._finish(part[start:end.start()])
            if self.cut:
                self.cut += len(part) - end.start()
                return out
            start = end.start()
        self._part = part[start:]
        if self._sent or not self._recent or not self._possible():
            out += self.flush()
            # Keep a bounded tail even for a whole file without line breaks.
            if len(self._part) > 1024:
                self._skip = self._long = True
                self._part, self._sent = self._part[-1:], 1
        return out

    def _possible(self) -> bool:
        start = self._part.strip()
        return any(s.startswith(start) for s in self._recent)

    def flush(self) -> str:
        text = "".join(self._held) + self._part[self._sent:]
        self._held.clear()
        self._sent = len(self._part)
        return text

    def _plain(self, part: str, sentence: str) -> bool:
        if part.startswith("\n"):
            self._skip = part.lstrip("\n").startswith(("    ", "\t"))
        if mark := _FENCE.match(sentence):
            if not self._fence:
                self._fence = mark.group()
            elif mark.group().startswith(self._fence) and mark.end() == len(sentence):
                self._fence = ""
        if not sentence[0].isalpha() or _DATA.search(sentence) or self.kind == "text" and "`" in sentence:
            self._skip = True
        if self._skip or self._fence or len(sentence) > 512:
            return False
        if self._asked and " ".join(sentence.split()).rstrip(".!?。？！").casefold() in self._asked:
            return False
        return sentence.endswith(_SENTENCE) or self.kind == "thought" and sentence.count(" ") >= 3

    def _finish(self, part: str) -> str:
        self._part = part
        sentence = part.strip()
        plain = bool(sentence) and self._plain(part, sentence)
        self._plain_run = self._plain_run + 1 if plain else 0
        long, self._long = self._long, False
        # Nobody asked for a thought word by word. Names in quotes and lists go in circles there too,
        # only more copies have to show it.
        if not sentence or long or not plain and self.kind != "thought":
            self._recent.clear()
            self._runs = [0] * _PERIOD
            out = self.flush()
        else:
            # For each distance, count consecutive matches at that distance.
            if not self._sent:
                self._held.append(part)
            for i, old in enumerate(reversed(self._recent)):
                count = self._runs[i] = self._runs[i] + 1 if old == sentence else 0
                copies, letters = (2, 120) if self._plain_run > i else (4, 400)
                if count >= copies * (i + 1) and sum(map(len, self._held[-count:])) >= letters:
                    self.cut = sum(map(len, self._held))
                    return ""
            self._recent = [*self._recent[-(_PERIOD - 1):], sentence]
            release = len(self._held) - max(self._runs)
            out = "".join(self._held[:release]) + (part[self._sent:] if self._sent else "")
            del self._held[:release]
        self._sent = 0
        return out
