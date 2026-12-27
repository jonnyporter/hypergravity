"""Guesses from its letters how a word sounds that no list has.

A small network of our own: it reads all letters at once and writes one sound after the other. It learned from the
363,000 words of misaki's American and British lists. Of words that it had never seen it got three quarters exactly
right, and one sound in 26 wrong.
"""

from __future__ import annotations

from pathlib import Path

import mlx.core as mx

_LETTERS = "abcdefghijklmnopqrstuvwxyz'"
_SOUNDS = "ˈˌAIOQWYabdfhijklmnpstuvwzæðŋɑɒɔəɛɜɡɪɹɾʃʊʌʒʔʤʧːθᵊᵻ"
_HEADS, _LAYERS = 4, 3
# It learned from words of up to 22 letters.
_LONGEST_WORD, _MOST_SOUNDS = 22, 38
# 0 is empty. For the sounds 1 is the beginning and 2 the end, for the letters they are the kinds of English.
_BEGINNING, _END, _FIRST = 1, 2, 3


class Guesser:
    def __init__(self, file: Path) -> None:
        parts = mx.load(str(file), format="safetensors")
        self._w = {
            name: part * parts[f"{name}.scale"] if part.dtype == mx.int8 else part.astype(mx.float32)
            for name, part in parts.items() if not name.endswith(".scale")
        }

    def guess(self, words: list[str], *, british: bool) -> list[str]:
        words = ["".join(c for c in word if c in _LETTERS)[:_LONGEST_WORD] for word in words]
        longest = max(map(len, words)) + 1
        kind = 2 if british else 1
        rows = [[kind, *(_LETTERS.index(c) + _FIRST for c in word)] for word in words]
        read, there = self._read(mx.array([row + [0] * (longest - len(row)) for row in rows]))
        said = mx.full((len(words), 1), _BEGINNING)
        for _ in range(min(_MOST_SOUNDS, 2 * longest + 6)):
            said = mx.concatenate([said, self._next(said, read, there)[:, None]], axis=1)
            mx.eval(said)
            if (said == _END).any(axis=1).all().item():
                break
        guessed = []
        for row in said[:, 1:].tolist():
            end = row.index(_END) if _END in row else len(row)
            guessed.append("".join(_SOUNDS[i - _FIRST] for i in row[:end] if i >= _FIRST))
        return guessed

    def _read(self, letters: mx.array) -> tuple[mx.array, mx.array]:
        there = (letters > 0)[:, None, None, :]
        x = self._w["letters.weight"][letters] + self._w["places.weight"][: letters.shape[1]]
        for i in range(_LAYERS):
            x = x + self._look(f"reads.{i}.own", x, mask=there)
            x = x + self._think(f"reads.{i}", x)
        return self._norm("norm", x), there

    def _next(self, said: mx.array, read: mx.array, there: mx.array) -> mx.array:
        x = self._w["sounds.weight"][said] + self._w["places.weight"][24 : 24 + said.shape[1]]
        for i in range(_LAYERS):
            x = x + self._look(f"writes.{i}.own", x, mask="causal")
            x = x + self._look(f"writes.{i}.word", x, at=read, mask=there)
            x = x + self._think(f"writes.{i}", x)
        return (self._norm("after", x[:, -1]) @ self._w["sounds.weight"].T).argmax(-1)

    def _norm(self, name: str, x: mx.array) -> mx.array:
        return mx.fast.rms_norm(x, self._w[f"{name}.weight"], 1e-5)

    def _look(self, name: str, x: mx.array, *, at: mx.array | None = None, mask: mx.array | str) -> mx.array:
        x = self._norm(f"{name}.norm", x)
        asked = x @ self._w[f"{name}.ask.weight"].T
        seen = (x if at is None else at) @ self._w[f"{name}.see.weight"].T
        q, k, v = (
            part.reshape(*part.shape[:2], _HEADS, -1).transpose(0, 2, 1, 3)
            for part in (asked, *mx.split(seen, 2, axis=-1))
        )
        found = mx.fast.scaled_dot_product_attention(q, k, v, scale=q.shape[-1] ** -0.5, mask=mask)
        return found.transpose(0, 2, 1, 3).reshape(x.shape) @ self._w[f"{name}.out.weight"].T

    def _think(self, name: str, x: mx.array) -> mx.array:
        w = self._w
        x = self._norm(f"{name}.norm", x) @ w[f"{name}.up.weight"].T + w[f"{name}.up.bias"]
        x = 0.5 * x * (1 + mx.erf(x / 2**0.5))
        return x @ w[f"{name}.down.weight"].T + w[f"{name}.down.bias"]
