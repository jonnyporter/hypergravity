"""Turns what is known about a model into the row that a person sees."""

from __future__ import annotations

from pathlib import Path

from ..lmstudio import is_abliterated
from ..models import ModelInfo, ModelState
from . import fit, words
from .find import Found
from .library import Entry

_STATES: dict[str, ModelState] = {
    "incomplete": "incomplete", "drive_missing": "drive_missing", "no_access": "no_access",
}


def describe(entry: Entry, engine: str, room: fit.Room, *, loaded: bool = False) -> ModelInfo:
    """`engine` is what runs it, or nothing where nothing can."""
    found = entry.found
    length = fit.longest(found, room) if engine else 0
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
        memory_bytes=fit.needed(found, length or fit.LEAST),
        fit=fits,
        folder=str(Path(found.path).parent),
        owners=list(found.owners),
        publisher=found.publisher or None,
        repo=_repo_of(found) if state == "incomplete" else None,
    )


def _repo_of(found: Found) -> str | None:
    """Its name on huggingface.co, from the folders that LM Studio and Hugging Face make."""
    path = Path(found.path)
    for part in path.parts:
        if part.startswith("models--") and part.count("--") >= 2:
            return part.removeprefix("models--").replace("--", "/", 1)
    folder = path if found.form == "mlx" else path.parent
    known = found.publisher and folder.parent.name == found.publisher
    return f"{found.publisher}/{folder.name}" if known else None
