"""Thinking effort levels, their order, and matching between models."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Annotated

from pydantic import AfterValidator, Field

# Known levels from least to most. New words from an agent are passed on after these.
ORDER: tuple[str, ...] = (
    "none",
    "on",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
    "ultra",
    "persistent",
)
_RANK = {level: index for index, level in enumerate(ORDER)}

PATTERN = r"^[a-z][a-z0-9_-]{0,23}$"
_WORD = re.compile(r"[a-z][a-z0-9_-]{0,23}", re.ASCII)


def is_effort(word: str) -> bool:
    """Whether `word` is a valid effort name."""
    return bool(_WORD.fullmatch(word))


def _check_effort(word: str) -> str:
    if not is_effort(word):
        raise ValueError("Invalid reasoning effort.")
    return word


ReasoningEffort = Annotated[str, Field(pattern=PATTERN), AfterValidator(_check_effort)]


def ordered(levels: Iterable[str]) -> list[str]:
    """Deduplicates levels and orders known ones from least to most, unknown ones after."""
    unique = [level for level in dict.fromkeys(levels) if level]
    return sorted(unique, key=lambda level: _RANK.get(level, len(ORDER)))


def nearest(wished: str, known: Sequence[str]) -> str | None:
    """The level a model takes for `wished`: the same, else the next one up, else the highest.

    `None` when `known` is empty. Where a model has only `none` and `on`, `on` is nearest to
    every level except `none`.
    """
    choices = ordered(known)
    if not choices:
        return None
    if wished in choices:
        return wished
    if (rank := _RANK.get(wished)) is not None:
        for level in choices:
            if (known_rank := _RANK.get(level)) is not None and known_rank >= rank:
                return level
    return choices[-1]
