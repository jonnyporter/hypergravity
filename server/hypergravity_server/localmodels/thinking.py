"""How hard a model thinks: each family names the steps differently, or has only on and off."""

from __future__ import annotations

import re
from typing import Any

# From least to most. A template that gets a name it does not know refuses the whole message.
_STEPS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def settings_for(template: str, effort: str) -> dict[str, Any]:
    """What to give a model's template, so that it thinks as hard as is wished for.

    `effort` is one of the steps, or empty for the model's own way.
    """
    settings: dict[str, Any] = {}
    # Some families think only when they are asked to.
    if "enable_thinking" in template:
        settings["enable_thinking"] = True
    if re.search(r"\bthinking is (not )?defined", template):
        settings["thinking"] = True
    if effort in _STEPS and "reasoning_effort" in template:
        known = [step for step in _STEPS if re.search(rf"""['"]{step}['"]""", template)]
        if known:
            settings["reasoning_effort"] = _nearest(effort, known)
    return settings


def _nearest(effort: str, known: list[str]) -> str:
    """The same step, else the next one up, else the highest there is."""
    wished = _STEPS.index(effort)
    return next((step for step in known if _STEPS.index(step) >= wished), known[-1])
