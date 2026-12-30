"""Turns what is known about a model into the row that a person sees."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from ..lmstudio import is_abliterated
from ..models import ContextMemory, ModelHelper, ModelInfo, ModelState
from . import fit, helpers, perigee_hip, words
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
    helper_enabled: bool = True, default_context_length: int = 0,
) -> ModelInfo:
    """`engine` is what runs it, or nothing where nothing can. `helper` is there for it, and `helps`
    says whether it does, where that is known because the model is loaded."""
    found = entry.found
    can_help = helper if engine in ("llama", "mlx", "perigee_hip") else None
    active_helper = can_help if helper_enabled else None
    perigee = engine == "perigee_hip"
    if perigee:
        length = perigee_hip.automatic_length(found, None, room, preferred=default_context_length)
        longest = 0
        if active_helper and active_helper.found:
            if default_context_length:
                draft = active_helper.found
                if (fit.fits(perigee_hip.with_helper_at(found, draft, length), length, room) == "yes"
                        or perigee_hip.use_host_fallback(found, draft, length, room)):
                    longest = length
            else:
                longest = perigee_hip.automatic_length(found, active_helper.found, room)
    else:
        length = fit.longest(found, room, preferred=default_context_length) if engine else 0
        requested = length if default_context_length else 0
        longest = fit.length_with_helper(found, active_helper.found, requested, room) if active_helper else 0
    uses_helper = bool(can_help) and (
        helps if helps is not None else (bool(longest) if helper_enabled else False)
    )
    draft = can_help.found if can_help and uses_helper else None
    context_auto = longest or length
    capacity = context_auto or fit.LEAST
    host = perigee and perigee_hip.use_host_fallback(found, draft, capacity, room)
    target = perigee_hip.planning_model(found, capacity, host_embeddings=host) if perigee else found
    counted = target
    if uses_helper:
        planned = perigee_hip.planning_helper(draft, capacity, host_embeddings=host) if perigee else draft
        counted = fit.together(target, planned)
    fits = fit.fits(target, capacity, room) if engine else "yes"
    state: ModelState = _STATES.get(entry.why, "unsupported") if not engine else "ready"
    line = entry.line
    if loaded:
        state, line = "loaded", words.LOADED
    elif state == "ready":
        state = "too_large" if fits == "no" else "ready"
        line = {"no": words.TOO_LARGE, "tight": words.READY_TIGHT, "yes": words.READY}[fits]
    possible = 0
    if engine and fits != "no":
        possible = (perigee_hip.possible_context(found, draft, room, host_embeddings=host) if perigee
                    else fit.most_possible(counted, room))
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
        efforts=list(found.efforts),
        context_max=perigee_hip.context_limit(found) if perigee else found.context or None,
        context_auto=context_auto or None,
        context_possible=possible or None,
        context_memory=(
            _context_memory(counted, perigee=found if perigee else None, draft=draft, host_embeddings=host)
            if engine else []
        ),
        memory_bytes=fit.needed(counted, context_auto or fit.LEAST),
        fit=fits,
        folder=str(Path(found.path).parent),
        owners=list(found.owners),
        publisher=found.publisher or None,
        repo=_repo_of(found) if state == "incomplete" else None,
        helper=_helper(found, can_help, uses_helper, helper_enabled)
        if engine in ("llama", "mlx", "perigee_hip") else None,
    )


def _context_memory(
    found: Found, *, perigee: Found | None = None, draft: Found | None = None, host_embeddings: bool = False,
) -> list[ContextMemory]:
    limit = perigee_hip.context_limit(perigee) if perigee else found.context or fit.MOST
    tokens, points = fit.LEAST, []
    while tokens < limit:
        points.append(tokens)
        tokens *= 2
    points.append(limit)
    if perigee:
        # A slider interpolates between rows. Bound both sides of a change
        # in cache precision or embedding placement with adjacent points.
        points = sorted(set(points) | {t + 1 for t in (perigee_hip.KV_Q8_AFTER, 262144, 524288) if t < limit})
        if host_embeddings:
            points = sorted(set(points) | {t for t in (perigee_hip.MAX_CONTEXT, perigee_hip.MAX_CONTEXT+1) if t <= limit})
        return [
            ContextMemory(tokens=t, bytes=fit.needed(perigee_hip.with_helper_at(
                perigee, draft, t, host_embeddings=host_embeddings and t <= perigee_hip.MAX_CONTEXT,
            ), t))
            for t in points
        ]
    return [ContextMemory(tokens=t, bytes=fit.needed(found, t)) for t in points]


def _helper(
    found: Found, helper: Helper | None, is_used: bool, helper_enabled: bool = True
) -> ModelHelper | None:
    if helper is not None:
        if is_used:
            line = words.HELPER_USED
        elif not helper_enabled:
            line = words.HELPER_OFF
        else:
            line = words.HELPER_NO_ROOM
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
