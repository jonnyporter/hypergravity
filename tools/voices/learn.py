"""Teaches the small network that guesses how a word sounds when no list has it.

python learn.py <misaki's folder "data"> <the file "guess" to make> [rounds, 20]

It needs MLX and numpy, so run it with the packages of our engine for models. Twenty rounds take about 20 minutes on
an M4 Max. The program that speaks reads the file with its own code, `voices/worker/guessing.py`, which has to match
the network here.
"""

from __future__ import annotations

import json
import os
import random
import re
import sys
import time
from functools import partial
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np
from mlx.utils import tree_flatten

LETTERS = "abcdefghijklmnopqrstuvwxyz'"
SOUNDS = "ˈˌAIOQWYabdfhijklmnpstuvwzæðŋɑɒɔəɛɜɡɪɹɾʃʊʌʒʔʤʧːθᵊᵻ"
WIDE, HEADS, LAYERS = 192, 4, 3
MOST_LETTERS, MOST_SOUNDS = 22, 34
AT_ONCE, HELD_BACK = 768, 700

Row = tuple[str, str, str]


class Look(nn.Module):
    def __init__(self) -> None:
        super().__init__()
        self.norm = nn.RMSNorm(WIDE)
        self.ask, self.see = nn.Linear(WIDE, WIDE, bias=False), nn.Linear(WIDE, 2 * WIDE, bias=False)
        self.out = nn.Linear(WIDE, WIDE, bias=False)

    def __call__(self, x: mx.array, at: mx.array | None = None, mask: mx.array | str | None = None) -> mx.array:
        h = self.norm(x)
        parts = [self.ask(h), *mx.split(self.see(h if at is None else at), 2, axis=-1)]
        q, k, v = (p.reshape(*p.shape[:2], HEADS, -1).transpose(0, 2, 1, 3) for p in parts)
        y = mx.fast.scaled_dot_product_attention(q, k, v, scale=q.shape[-1] ** -0.5, mask=mask)
        return self.out(y.transpose(0, 2, 1, 3).reshape(x.shape))


class Layer(nn.Module):
    def __init__(self, writes: bool) -> None:
        super().__init__()
        self.own = Look()
        if writes:
            self.word = Look()
        self.norm, self.up, self.down = nn.RMSNorm(WIDE), nn.Linear(WIDE, 3 * WIDE), nn.Linear(3 * WIDE, WIDE)
        self.drop = nn.Dropout(0.1)

    def __call__(
        self, x: mx.array, mask: mx.array | str, at: mx.array | None = None, there: mx.array | None = None
    ) -> mx.array:
        x = x + self.drop(self.own(x, mask=mask))
        if at is not None:
            x = x + self.drop(self.word(x, at, there))
        return x + self.drop(self.down(nn.gelu(self.up(self.norm(x)))))


class Net(nn.Module):
    """The letters are read at once, the sounds are written one after the other."""

    def __init__(self) -> None:
        super().__init__()
        # 0 is empty. For the letters 1 and 2 are American and British, for the sounds the beginning and the end.
        self.letters, self.sounds = nn.Embedding(len(LETTERS) + 3, WIDE), nn.Embedding(len(SOUNDS) + 3, WIDE)
        self.places = nn.Embedding(64, WIDE)
        self.reads = [Layer(False) for _ in range(LAYERS)]
        self.writes = [Layer(True) for _ in range(LAYERS)]
        self.norm, self.after = nn.RMSNorm(WIDE), nn.RMSNorm(WIDE)

    def __call__(self, x: mx.array, y: mx.array) -> mx.array:
        there = (x > 0)[:, None, None, :]
        h = self.letters(x) + self.places(mx.arange(x.shape[1]))
        for layer in self.reads:
            h = layer(h, there)
        h = self.norm(h)
        g = self.sounds(y) + self.places(mx.arange(y.shape[1]) + 24)
        for layer in self.writes:
            g = layer(g, "causal", h, there)
        return self.sounds.as_linear(self.after(g))


def rows_of(data: Path) -> list[Row]:
    rows: list[Row] = []
    for english in ("us", "gb"):
        seen = {}
        for name in ("silver", "gold"):
            for word, said in json.loads((data / f"{english}_{name}.json").read_text()).items():
                said = said if isinstance(said, str) else said.get("DEFAULT")
                is_spelled = word.isupper() and len(word) < 6
                if said and re.fullmatch(rf"[A-Za-z']{{2,{MOST_LETTERS}}}", word) and not is_spelled and len(said) < MOST_SOUNDS:
                    seen[word.lower()] = said
        rows += [(english, word, said) for word, said in seen.items()]
    return rows


def numbers_of(rows: list[Row]) -> tuple[np.ndarray, np.ndarray]:
    x, y = np.zeros((len(rows), MOST_LETTERS + 2), np.int32), np.zeros((len(rows), MOST_SOUNDS + 2), np.int32)
    for i, (english, word, said) in enumerate(rows):
        x[i, : len(word) + 1] = [1 if english == "us" else 2, *(LETTERS.index(c) + 3 for c in word)]
        y[i, : len(said) + 2] = [1, *(SOUNDS.index(c) + 3 for c in said), 2]
    return x, y


def learn(net: Net, rows: list[Row], rounds: int) -> None:
    x, y = numbers_of(rows)
    lengths = (x > 0).sum(1)
    steps = rounds * (len(rows) // AT_ONCE)
    rate = optim.join_schedules(
        [optim.linear_schedule(0, 1.6e-3, 400), optim.cosine_decay(1.6e-3, max(1, steps - 400), 1e-5)], [400]
    )
    optimizer = optim.AdamW(rate, weight_decay=0.02)

    def loss(net: Net, x: mx.array, y: mx.array) -> mx.array:
        goal = y[:, 1:]
        there = goal > 0
        return (nn.losses.cross_entropy(net(x, y[:, :-1]), goal, label_smoothing=0.05) * there).sum() / there.sum()

    state = [net.state, optimizer.state, mx.random.state]

    @partial(mx.compile, inputs=state, outputs=state)
    def step(x: mx.array, y: mx.array) -> mx.array:
        value, ways = nn.value_and_grad(net, loss)(net, x, y)
        ways, _ = optim.clip_grad_norm(ways, 1.0)
        optimizer.update(net, ways)
        return value

    begun = time.time()
    for number in range(rounds):
        # Words of like length together, so that little room is wasted.
        order = np.argsort(lengths + np.random.rand(len(lengths)) * 2.5)
        batches = [order[i : i + AT_ONCE] for i in range(0, len(order) - AT_ONCE + 1, AT_ONCE)]
        random.shuffle(batches)
        total = 0.0
        for batch in batches:
            some, said = x[batch], y[batch]
            wide = -(-int((some > 0).sum(1).max()) // 4) * 4
            long = min(y.shape[1], -(-int((said > 0).sum(1).max()) // 6) * 6 + 1)
            value = step(mx.array(some[:, :wide]), mx.array(said[:, :long]))
            mx.eval(state)
            total += value.item()
        print(f"round {number + 1}: {total / len(batches):.3f}, {time.time() - begun:.0f} s", flush=True)


def write(net: Net, file: Path) -> None:
    """8 bits for each number, and one size for each row. It guesses as well as with 16 bits."""
    parts = {}
    for name, weight in tree_flatten(net.parameters()):
        if weight.ndim == 2:
            scale = mx.maximum(mx.abs(weight).max(axis=1, keepdims=True), 1e-9) / 127
            parts |= {name: mx.round(weight / scale).astype(mx.int8), f"{name}.scale": scale}
        else:
            parts[name] = weight.astype(mx.float16)
    mx.save_safetensors(f"{file}.safetensors", parts)
    os.replace(f"{file}.safetensors", file)


def score(file: Path, rows: list[Row]) -> str:
    """With the code that the voices use."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server/hypergravity_server/voices/worker"))
    from guessing import Guesser

    guesser, right, near, off, all_sounds = Guesser(file), 0, 0, 0, 0
    for english in ("us", "gb"):
        some = [row for row in rows if row[0] == english]
        for guessed, (_, _, said) in zip(guesser.guess([word for _, word, _ in some], british=english == "gb"), some, strict=True):
            right += guessed == said
            guessed, said = (re.sub("[ˈˌ]", "", sounds) for sounds in (guessed, said))
            near += guessed == said
            off += distance(guessed, said)
            all_sounds += len(said)
    return f"of {len(rows)} words exactly right {right / len(rows):.1%}, but for the stress {near / len(rows):.1%}, sounds wrong {off / all_sounds:.1%}"


def distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, c in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, d in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (c != d))
    return row[-1]


if __name__ == "__main__":
    data, file = map(Path, sys.argv[1:3])
    for dice in (random.seed, np.random.seed, mx.random.seed):
        dice(7)
    rows = rows_of(data)
    words = sorted({word for _, word, _ in rows})
    random.shuffle(words)
    unseen = set(words[:HELD_BACK])
    net = Net()
    mx.eval(net.parameters())
    learn(net, [row for row in rows if row[1] not in unseen], int(sys.argv[3]) if len(sys.argv) > 3 else 20)
    write(net.eval(), file)
    print(score(file, [row for row in rows if row[1] in unseen]))
