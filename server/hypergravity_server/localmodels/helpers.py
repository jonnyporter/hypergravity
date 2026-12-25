"""Helper models: small ones that guess the next words of a large one, which then only checks them.

Checking eight words at once takes a large model hardly longer than writing one. A guess that it
would not have written itself is dropped, so the answer stays its own.

A helper has to be made for exactly this model. `helpers.json` lists those that we have measured.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from .families import HELPER
from .find import Found, read_json
from .process import Helper

# How it guesses, in the words of llama.cpp.
_BY_BLOCKS, _BY_ITS_LAST_LAYER = "draft-dflash", "draft-mtp"
# Longer guesses by the last layer are seldom right.
_BUILT_IN_AHEAD = 3


@dataclass(frozen=True)
class Known:
    """A helper on huggingface.co."""

    # The model it was made for, as it is written in the names of its files.
    of: str
    form: str
    repo: str
    # The state of the repository that we have measured. Only that one is fetched.
    revision: str
    # The file without its ending, or the folder for MLX.
    name: str
    size: int
    # The most words it guesses at once, where that was fastest.
    ahead: int
    # What its memory depends on, as in `Found`.
    shape: dict[str, Any] = field(default_factory=dict)

    def as_found(self) -> Found:
        return Found(path=self.name, form=self.form, job=HELPER, size=self.size, shape=self.shape)


@lru_cache(maxsize=1)
def _known() -> tuple[Known, ...]:
    listed = read_json(Path(__file__).with_name("helpers.json")).get("helpers") or []
    return tuple(Known(**item) for item in listed)


def _plain(name: str) -> str:
    return "-" + re.sub(r"[^a-z0-9.]+", "-", name.lower().removesuffix(".gguf")).strip("-") + "-"


def known_for(found: Found, repo: str = "") -> Known | None:
    """The helper that was made for a model, also when somebody has trained that model further."""
    if found.shape.get("guesses"):
        return None
    path = Path(found.path)
    names = [_plain(name) for name in (path.name, path.parent.name, found.name, found.made_from, repo)]
    return next(
        (k for k in _known() if k.form == found.form and any(_plain(k.of) in name for name in names)), None
    )


def for_model(found: Found, there: Iterable[Found], repo: str = "") -> Helper | None:
    """What guesses ahead for a model: a part of its own, or a helper that is on this Mac."""
    if found.form == "gguf" and found.shape.get("guesses"):
        return Helper("", _BY_ITS_LAST_LAYER, 0, ahead=_BUILT_IN_AHEAD)
    if (known := known_for(found, repo)) is None:
        return None
    fitting = [
        h for h in there
        if h.form == found.form and _plain(known.of) in _plain(Path(h.path).name)
        # One that was made for a larger or smaller sister has another width.
        and abs(h.size - known.size) < known.size * 1.5
    ]
    # First the one that we have measured.
    fitting.sort(key=lambda h: (_plain(Path(h.path).name) != _plain(known.name), h.size))
    if not fitting:
        return None
    best = fitting[0]
    kind = _BY_BLOCKS if "flash" in best.family or found.form == "mlx" else _BY_ITS_LAST_LAYER
    return Helper(best.path, kind, best.size, ahead=known.ahead, found=best)


def is_one(found: Found) -> bool:
    """Whether it guesses for another model. Parts that see are helpers of another kind."""
    return found.job == HELPER and not found.why and not found.missing and found.family != "clip"
