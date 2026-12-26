"""How hard a model thinks: each family names the steps differently, or has only on and off."""

from __future__ import annotations

import re
from typing import Any

from ..efforts import ORDER, is_effort, nearest, ordered

# From least to most. A template that gets a name it does not know refuses the whole message.
_STEPS = tuple(step for step in ORDER if step != "on")
_THINKING_RE = re.compile(r"\bthinking is (not )?defined")
_STEP_RES = tuple((step, re.compile(rf"""['"]{step}['"]""")) for step in _STEPS)


def _has_enable(template: str) -> bool:
    return "enable_thinking" in template


def _has_thinking(template: str) -> bool:
    return bool(_THINKING_RE.search(template))


def _named_steps(template: str) -> list[str]:
    if "reasoning_effort" not in template:
        return []
    return [step for step, pattern in _STEP_RES if pattern.search(template)]


def steps_of(template: str) -> list[str]:
    """The thinking levels a template takes, from least to most. Empty when there is no choice."""
    named = _named_steps(template)
    has_switch = _has_enable(template) or _has_thinking(template)
    if not named:
        return ["none", "on"] if has_switch else []
    steps = ordered(["none", *named]) if has_switch else named
    return steps if len(steps) >= 2 else []


def settings_for(template: str, effort: str) -> dict[str, Any]:
    """What to give a model's template, so that it thinks as hard as is wished for.

    `effort` is one of the levels, or empty for the model's own way.
    """
    settings: dict[str, Any] = {}
    think = effort != "none"
    # Some families think only when they are asked to.
    if _has_enable(template):
        settings["enable_thinking"] = think
    if _has_thinking(template):
        settings["thinking"] = think
    named = _named_steps(template)
    if not named or not effort or effort == "on":
        return settings
    if effort == "none":
        if "none" in named:
            settings["reasoning_effort"] = "none"
    elif is_effort(effort):
        chosen = nearest(effort, named)
        if chosen is not None:
            settings["reasoning_effort"] = chosen
    return settings
