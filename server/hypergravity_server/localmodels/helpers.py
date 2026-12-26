"""Helper models: small ones that guess the next words of a large one, which then only checks them.

Checking eight words at once takes a large model hardly longer than writing one. A guess that it
would not have written itself is dropped, so the answer stays its own.

A helper has to be made for exactly this model. Some models bring one along as a part of their own.
Many makers put one beside the model, as a file that is called `mtp-…` or `dflash-…`. For others
`helpers.json` lists what we have measured.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from .families import AHEAD_RE, HELPER
from .find import Found, goes_by_name, read_json
from .process import Helper

# How it guesses, in the words of llama.cpp.
_BY_BLOCKS, _BY_ITS_LAST_LAYER = "draft-dflash", "draft-mtp"
# Longer guesses by the last layer are seldom right.
_LAST_LAYER_AHEAD = 3
_BLOCK_AHEAD = 7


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
    licence: str = ""

    @property
    def found(self) -> Found:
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
        return Helper("", _BY_ITS_LAST_LAYER, 0, ahead=_LAST_LAYER_AHEAD)
    known = known_for(found, repo)

    def is_measured(helper: Found) -> bool:
        return known is not None and _plain(Path(helper.path).name) == _plain(known.name)

    fitting = [
        h for h in there
        if h.form == found.form and is_for(h, found)
        and ((known and _plain(known.of) in _plain(Path(h.path).name)) or _is_beside(h, found))
    ]
    fitting.sort(key=lambda h: (not is_measured(h), *order(h)))
    if not fitting:
        return None
    best = fitting[0]
    by_blocks = "flash" in best.family or found.form == "mlx"
    usual = min(best.shape.get("ahead") or _BLOCK_AHEAD, _BLOCK_AHEAD) if by_blocks else _LAST_LAYER_AHEAD
    return Helper(
        best.path, _BY_BLOCKS if by_blocks else _BY_ITS_LAST_LAYER, best.size,
        ahead=known.ahead if known and is_measured(best) else usual, found=best,
    )


def is_for(helper: Found, found: Found) -> bool:
    """Whether it was made for a model of this kind and size. What both hand to each other has the
    same width then. With another model it would not start."""
    if helper.form == "mlx":
        return True
    is_kin = "flash" in helper.family or helper.family.split("-")[0] == found.family
    return is_kin and bool(found.shape.get("width")) and helper.shape.get("for_width") == found.shape["width"]


def _is_beside(helper: Found, found: Found) -> bool:
    """Whether it lies where its maker has put it, beside the model or one folder below. In a folder
    with all kinds of models its name has to belong to this one. Only makers of GGUF files do that."""
    here, there = Path(found.path).parent, Path(helper.path).parent
    is_near = found.form == "gguf" and (here == there or here == there.parent)
    is_named = bool(AHEAD_RE.match(Path(helper.path).name)) and goes_by_name(helper, found)
    return is_near and is_named and helper.params == found.params


def order(helper: Found) -> tuple[bool, bool, int]:
    """The best first. Fewer than four bits guess badly, more only make it slower."""
    return 0 < helper.bits < 4, "flash" not in helper.family, helper.size


def is_one(found: Found) -> bool:
    """Whether it guesses for another model. Parts that see are helpers of another kind."""
    return found.job == HELPER and not found.why and not found.missing and found.family != "clip"
