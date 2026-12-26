"""Loads a model with everything that belongs to it, from the files in its folder."""

from __future__ import annotations

import json
from collections.abc import Callable
from functools import cached_property
from pathlib import Path
from threading import Thread
from typing import Any

import mlx.core as mx

from .grammar import Grammar
from .machine import Machine
from .pictures import eyes_of
from .prompt import Template
from .speech import style_of
from .work import Known


def load(options: dict[str, Any], progress: Callable[[float], None]) -> tuple[Machine, Tokenizer, Known]:
    folder = Path(options["model"])
    tokens = Tokenizer(folder)
    # While the weights come from the disk, the processor has time for this.
    learning = Thread(target=Grammar.learn, args=(tokens,), daemon=True)
    learning.start()
    # The weights stay in memory while they are used. Else the system takes them apart between steps.
    mx.set_wired_limit(int(mx.device_info()["max_recommended_working_set_size"]))
    machine = Machine(folder, progress, length=int(options.get("context") or 0))
    if options.get("helper"):
        machine.add_helper(Path(options["helper"]))
    settings = _read(folder / "processor_config.json") or _read(folder / "preprocessor_config.json")
    machine.eyes = eyes_of(
        machine.network, _read(folder / "config.json"), settings.get("image_processor") or settings, tokens.number, tokens.name
    )
    learning.join()
    return machine, tokens, _known(folder, tokens, machine.eyes.name if machine.eyes else "")


class Tokenizer:
    def __init__(self, folder: Path) -> None:
        from tokenizers import Tokenizer as Whole

        self._whole = Whole.from_file(str(folder / "tokenizer.json"))
        self._whole.no_truncation()
        self._whole.no_padding()

    def encode(self, text: str) -> list[int]:
        return list(self._whole.encode(text, add_special_tokens=False).ids)

    def number(self, token: str) -> int | None:
        found = self._whole.token_to_id(token)
        return None if found is None else int(found)

    @cached_property
    def _bytes(self) -> list[bytes]:
        """What each token stands for. Many are only a part of a letter."""
        from tokenizers.decoders import ByteLevel

        words = self._whole.get_vocab(with_added_tokens=True)
        special = self._whole.get_added_tokens_decoder()
        whole_bytes = isinstance(self._whole.decoder, ByteLevel)
        # Bytes that are no letters have letters of their own there.
        hidden = {256 + n: byte for n, byte in enumerate([*range(33), *range(127, 161), 173])}
        found = [b""] * (max(words.values()) + 1)
        for word, token in words.items():
            if token in special:
                found[token] = word.encode()
            elif whole_bytes:
                found[token] = word.translate(hidden).encode("latin-1")
            elif len(word) == 6 and word.startswith("<0x"):
                found[token] = bytes([int(word[3:5], 16)])
            else:
                found[token] = word.replace("\u2581", " ").encode()
        return found

    @property
    def size(self) -> int:
        return len(self._bytes)

    def bytes_of(self, token: int) -> bytes:
        return self._bytes[token]

    def name(self, token: int) -> str:
        return self._whole.id_to_token(token) or ""

    def reader(self) -> Callable[[int], str]:
        from tokenizers.decoders import DecodeStream

        stream = DecodeStream(skip_special_tokens=False)
        return lambda token: stream.step(self._whole, token) or ""


def _read(file: Path) -> dict[str, Any]:
    try:
        found = json.loads(file.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _known(folder: Path, tokens: Tokenizer, picture: str) -> Known:
    about, wishes, config = (
        _read(folder / name) for name in ("tokenizer_config.json", "generation_config.json", "config.json")
    )
    source = ""
    for file in (folder / "chat_template.jinja", folder / "chat_template.json"):
        if file.is_file():
            text = file.read_text("utf-8")
            source = text if file.suffix == ".jinja" else json.loads(text).get("chat_template", "")
            break
    if not source:
        given = about.get("chat_template") or ""
        # Some have several, by name.
        source = given if isinstance(given, str) else next(
            (one["template"] for one in given if one.get("name") == "default"), given[0]["template"]
        )
    marks = {
        name: mark if isinstance(mark, str) else mark.get("content", "")
        for name in ("bos_token", "eos_token", "unk_token", "pad_token") if (mark := about.get(name))
    }
    ends: set[int] = set()
    for given in (wishes.get("eos_token_id"), config.get("eos_token_id"), (config.get("text_config") or {}).get("eos_token_id")):
        ends |= {given} if isinstance(given, int) else set(given or ())
    if (end := tokens.number(marks.get("eos_token", ""))) is not None:
        ends.add(end)
    style = style_of(source)
    return Known(
        Template(source, marks, picture), style, frozenset(ends),
        top_p=float(wishes.get("top_p") or 1.0), top_k=int(wishes.get("top_k") or 0),
        rules=lambda tools, opened: Grammar(style, tools, tokens, opened, ends),
    )
