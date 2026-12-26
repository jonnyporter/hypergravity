"""Turns what is known about a model into the row that a person sees."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from ..lmstudio import is_abliterated
from ..models import ModelHelper, ModelInfo, ModelState
from . import fit, helpers, words
from .find import Found, hub_repo
from .library import Entry
from .process import Helper

_STATES: dict[str, ModelState] = {
    "incomplete": "incomplete", "drive_missing": "drive_missing", "no_access": "no_access",
    # For the screens it is the same: not to be had now, for a reason that stands in the line.
    "drive_silent": "drive_missing",
}


def describe(
    entry: Entry, engine: str, room: fit.Room, *, loaded: bool = False,
    helper: Helper | None = None, helps: bool | None = None,
) -> ModelInfo:
    """`engine` is what runs it, or nothing where nothing can. `helper` is there for it, and `helps`
    says whether it does, where that is known because the model is loaded."""
    found = counted = entry.found
    length = fit.longest(found, room) if engine else 0
    longest = fit.length_with_helper(found, helper.found, 0, room) if helper and engine else 0
    if helper and longest:
        length, counted = longest, fit.together(found, helper.found)
    fits = fit.fits(found, length or fit.LEAST, room) if engine else "yes"
    state: ModelState = _STATES.get(entry.why, "unsupported") if not engine else "ready"
    line = entry.line
    if loaded:
        state, line = "loaded", words.LOADED
    elif state == "ready":
        state = "too_large" if fits == "no" else "ready"
        line = {"no": words.TOO_LARGE, "tight": words.READY_TIGHT, "yes": words.READY}[fits]
    notes = [words.READS_IMAGES] if found.sees_pictures else []
    notes += [] if found.uses_tools or not engine else [words.NO_TOOLS]
    notes += [words.from_app(name) for name in found.owners]
    return ModelInfo(
        id=entry.id,
        display_name=entry.title,
        architecture=found.family or "unknown",
        params_label=found.params,
        quant_format=found.quant,
        size_bytes=found.size,
        loaded=loaded,
        is_abliterated=is_abliterated(entry.id, entry.title),
        is_vision=found.sees_pictures,
        fits_in_memory=fits != "no",
        state=state,
        line=line,
        notes=notes,
        engine=engine or None,
        uses_tools=found.uses_tools,
        thinks=found.thinks,
        context_max=found.context or None,
        context_auto=length or None,
        memory_bytes=fit.needed(counted, length or fit.LEAST),
        fit=fits,
        folder=str(Path(found.path).parent),
        owners=list(found.owners),
        publisher=found.publisher or None,
        repo=_repo_of(found) if state == "incomplete" else None,
        helper=_helper(found, helper, bool(longest) if helps is None else helps)
        if engine in ("llama", "mlx") else None,
    )


def _helper(found: Found, helper: Helper | None, is_used: bool) -> ModelHelper | None:
    if helper is not None:
        line = words.HELPER_USED if is_used else words.HELPER_NO_ROOM
        state: Literal["there", "built_in"] = "there" if helper.path else "built_in"
        return ModelHelper(state=state, used=is_used, size_bytes=helper.size, line=line)
    if known := helpers.known_for(found):
        line = words.helper_missing(known.size)
        return ModelHelper(state="missing", size_bytes=known.size, line=line)
    return None


def _repo_of(found: Found) -> str | None:
    """Its name on huggingface.co, from the folders that LM Studio and Hugging Face make."""
    path = Path(found.path)
    if repo := hub_repo(path):
        return "/".join(repo) if all(repo) else None
    folder = path if found.form == "mlx" else path.parent
    known = found.publisher and folder.parent.name == found.publisher
    return f"{found.publisher}/{folder.name}" if known else None
