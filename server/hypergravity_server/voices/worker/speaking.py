"""From a text to the sound of a voice: the words, the model, how loud it is and how long it pauses."""

from __future__ import annotations

import re
from functools import partial
from pathlib import Path

import mlx.core as mx

from .guessing import Guesser
from .saying import Sayer
from .voice import RATE, Voice

_DATA = Path(__file__).resolve().parent / "data"
_NUMBERS = {sign: number for number, sign in {
    1: ";", 2: ":", 3: ",", 4: ".", 5: "!", 6: "?", 9: "—", 10: "…", 12: "(", 13: ")", 16: " ", 17: "\u0303", 24: "A",
    25: "I", 31: "O", 33: "Q", 36: "T", 39: "W", 41: "Y", 42: "ᵊ", 43: "a", 44: "b", 46: "d", 47: "e", 48: "f",
    50: "h", 51: "i", 52: "j", 53: "k", 54: "l", 55: "m", 56: "n", 57: "o", 58: "p", 60: "r", 61: "s", 62: "t",
    63: "u", 64: "v", 65: "w", 66: "x", 67: "y", 68: "z", 69: "ɑ", 70: "ɐ", 71: "ɒ", 72: "æ", 76: "ɔ", 81: "ð",
    82: "ʤ", 83: "ə", 86: "ɛ", 87: "ɜ", 92: "ɡ", 102: "ɪ", 112: "ŋ", 119: "θ", 123: "ɹ", 131: "ʃ", 133: "ʧ",
    135: "ʊ", 138: "ʌ", 147: "ʒ", 156: "ˈ", 157: "ˌ", 158: "ː", 177: "ᵻ",
}.items()}

# How loud each voice usually is. All of them come out as loud as the others.
_LOUD = {
    "af_heart": 0.066, "af_bella": 0.069, "af_nova": 0.047, "am_michael": 0.062, "am_fenrir": 0.093, "am_puck": 0.107,
    "bf_emma": 0.080, "bm_george": 0.074,
}
_WANTED = 0.1

# A longer part needs more memory, and the voice begins to hurry. A shorter one sounds torn off.
_LONGEST, _SHORTEST = 190, 60
# In seconds: how long it is silent after a part that ends with this. A line break is the end of a paragraph.
_PAUSES = {".": 0.3, "?": 0.3, "!": 0.3, "…": 0.35, ":": 0.25, ";": 0.2, "—": 0.15, ",": 0.12}
_PARAGRAPH = 0.3
_FRAME = RATE // 100
_QUIET = 0.004


class Speaker:
    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._voice = Voice(mx.load(str(folder / "model"), format="safetensors"))
        self._guesser = Guesser(_DATA / "guess")
        self._sayers: dict[bool, Sayer] = {}
        self._styles: dict[str, mx.array] = {}

    def speak(self, text: str, voice: str, speed: float = 1.0) -> mx.array:
        """Samples from -1 to 1, 24,000 for each second. Nothing when there is nothing to say."""
        styles = self._style(voice)
        said = []
        for part in parts_of(self._sayer(voice[0] == "b").say(text)):
            sounds = [_NUMBERS[c] for c in part if c in _NUMBERS]
            samples = self._voice.speak(sounds, styles[len(sounds) - 1, 0], speed)
            said.append(_even(samples, _WANTED / _LOUD.get(voice, 0.07), _PAUSES.get(part[-1], 0.03) / speed))
            mx.eval(said[-1])
        if text.endswith("\n"):
            said.append(mx.zeros(int(_PARAGRAPH * RATE)))
        return mx.concatenate(said) if said else mx.zeros(0)

    def _sayer(self, british: bool) -> Sayer:
        if british not in self._sayers:
            guess = partial(self._guesser.guess, british=british)
            self._sayers[british] = Sayer(_DATA / ("gb.words" if british else "us.words"), british=british, guess=guess)
        return self._sayers[british]

    def _style(self, voice: str) -> mx.array:
        if voice not in self._styles:
            self._styles[voice] = mx.load(str(self._folder / voice), format="safetensors")["voice"]
        return self._styles[voice]


def parts_of(sounds: str) -> list[str]:
    """Cuts a long text where a person would breathe: after a sentence, or else after a part of one."""
    parts = []
    sounds = sounds.strip()
    while len(sounds) > _LONGEST:
        for marks in (r"[.?!…]", r"[;:—]", r",", r""):
            ends = [m.end() for m in re.finditer(marks + r"(?= )", sounds[: _LONGEST + 1])]
            if ends and ends[-1] >= _SHORTEST:
                break
        end = ends[-1] if ends else _LONGEST
        parts.append(sounds[:end].strip())
        sounds = sounds[end:].strip()
    # A mark alone says nothing.
    return [part for part in [*parts, sounds] if re.search(r"\w", part.replace("ˈ", "").replace("ˌ", ""))]


def _even(samples: mx.array, gain: float, pause: float) -> mx.array:
    """As loud as the other voices, without the silence around it, and then a pause of the right length."""
    samples = samples * gain
    frames = samples[: samples.shape[0] // _FRAME * _FRAME].reshape(-1, _FRAME)
    loud = (mx.sqrt((frames * frames).mean(axis=1)) > _QUIET).tolist()
    if True not in loud:
        return samples[:0]
    first = max(0, loud.index(True) - 4) * _FRAME
    last = min(samples.shape[0], (len(loud) - loud[::-1].index(True) + 5) * _FRAME)
    samples = samples[first:last]
    # Loud peaks bend instead of being cut off, and both ends begin and end at nothing.
    samples = mx.where(mx.abs(samples) > 0.8, mx.sign(samples) * (0.8 + 0.2 * mx.tanh((mx.abs(samples) - 0.8) / 0.2)), samples)
    n = samples.shape[0]
    at = mx.arange(n)
    samples = samples * mx.minimum(1, mx.minimum(at, n - 1 - at) / _FRAME)
    return mx.concatenate([samples, mx.zeros(int(pause * RATE))])
