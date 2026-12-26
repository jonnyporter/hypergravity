"""`hyg proof`: check proof freshness against the session's current tree."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from typing import Any

from . import words as hyg_words
from .commands import DONE, FAILED, Desk
from .mac import HygProblem
from .preview import OLD_HELPER_ERRORS, clean_str, is_fallback_error, name_it, quote_session_id, single_line
from .screen import Screen
from .words import when

_CHANGES_TIMEOUT = 60


def add_parser(add: Callable[..., argparse.ArgumentParser]) -> None:
    add("proof", proof, on_session=True).add_argument("--json", action="store_true")


async def _fetch_proof(desk: Desk, quoted_id: str) -> dict[str, Any]:
    try:
        raw_proof = await desk.mac.get(f"/api/sessions/{quoted_id}/proof")
    except HygProblem as exc:
        if exc.matches("old_helper", *OLD_HELPER_ERRORS):
            raise HygProblem(hyg_words.PREVIEW_UPDATE_MAC) from exc
        raise
    return raw_proof if isinstance(raw_proof, dict) else {}


def _proof_fields(
    info: dict[str, Any],
) -> tuple[str | None, str | None, str | None, str | None, str | None, str | None, bool, bool]:
    before_url = clean_str(info.get("before_url"))
    after_url = clean_str(info.get("after_url"))
    recording_url = clean_str(info.get("recording_url"))
    before_tree = clean_str(info.get("before_tree"))
    after_tree = clean_str(info.get("after_tree"))
    captured_at = clean_str(info.get("captured_at"))
    had_sign_in = info.get("had_sign_in") is True
    has_proof = bool(before_url or after_url or recording_url)
    return before_url, after_url, recording_url, before_tree, after_tree, captured_at, had_sign_in, has_proof


def _render_proof(screen: Screen, payload: dict[str, Any]) -> None:
    status = payload["status"]
    if status == "current":
        screen.tell(f"{screen.good('●')} {hyg_words.PROOF_CURRENT}")
    elif status == "stale":
        screen.tell(f"{screen.bad('×')} {hyg_words.PROOF_STALE}")
    elif status == "unknown":
        screen.tell(f"{screen.dim('?')} {hyg_words.PROOF_UNKNOWN}")
    else:
        screen.tell(f"{screen.dim('○')} {hyg_words.PROOF_MISSING}")
        return

    captures = [
        hyg_words.PROOF_CAPTURES[name]
        for name, key in (("before", "before_url"), ("after", "after_url"), ("recording", "recording_url"))
        if payload[key] is not None
    ]
    if stamp := when(payload["captured_at"]):
        captures.append(stamp)
    if captures:
        screen.tell(f"  {screen.dim(', '.join(captures))}")

    tree_parts: list[str] = []
    if payload["after_tree"]:
        tree_parts.append(f"{hyg_words.PROOF_TREE}: {single_line(payload['after_tree'])}")
    elif payload["before_tree"]:
        tree_parts.append(f"{hyg_words.PROOF_BEFORE_TREE}: {single_line(payload['before_tree'])}")
    if payload["current_tree"]:
        tree_parts.append(f"{hyg_words.PROOF_CURRENT_TREE}: {single_line(payload['current_tree'])}")
    if tree_parts:
        screen.tell(f"  {screen.dim(', '.join(tree_parts))}")

    if payload["had_sign_in"]:
        screen.tell(f"  {screen.dim(hyg_words.PROOF_SIGN_IN_WARN)}")


async def proof(desk: Desk) -> int:
    """Checks proof freshness against `facts.tree`; exits 0 when current, 1 otherwise."""
    session = await desk.session()
    session_id = session.get("id") if isinstance(session.get("id"), str) else ""
    quoted_id = quote_session_id(session_id)
    name_it(desk, session)

    info = await _fetch_proof(desk, quoted_id)
    before_url, after_url, recording_url, before_tree, after_tree, captured_at, had_sign_in, has_proof = _proof_fields(
        info
    )
    # Before-only proofs never go stale, and non-Git proofs are recomputed by /proof itself.
    needs_tree_check = (
        has_proof
        and not (after_tree is None and recording_url is None)
        and not (after_tree is not None and after_tree.startswith("dir:"))
    )

    current_tree: str | None = None
    changes_error: str | None = None
    changes_is_git = False
    if needs_tree_check:
        try:
            raw_changes = await desk.mac.get(f"/api/sessions/{quoted_id}/changes", limit=_CHANGES_TIMEOUT)
        except HygProblem as exc:
            if not is_fallback_error(exc):
                raise
            changes_error = hyg_words.PREVIEW_UPDATE_MAC if exc.matches("old_helper", *OLD_HELPER_ERRORS) else str(exc)
        else:
            if isinstance(raw_changes, dict):
                changes_is_git = raw_changes.get("is_git_repo") is True
                current_tree = clean_str(raw_changes.get("tree"))

    orig_after_tree = after_tree
    refreshed_proof = False
    if (
        needs_tree_check
        and current_tree is not None
        and (info.get("is_stale") is True or (recording_url is not None and after_tree is None))
    ):
        # Re-read /proof after /changes refreshes facts.tree or drains live.unseen (and for recording_tree).
        info = await _fetch_proof(desk, quoted_id)
        before_url, after_url, recording_url, before_tree, after_tree, captured_at, had_sign_in, has_proof = (
            _proof_fields(info)
        )
        refreshed_proof = True

    server_stale = info.get("is_stale") is True
    # Trust the refreshed verdict if a newer capture replaced after_tree during the second fetch.
    tree_mismatch = bool(
        after_tree
        and current_tree
        and after_tree != current_tree
        and (not refreshed_proof or after_tree == orig_after_tree)
    )
    is_stale = has_proof and (server_stale or tree_mismatch)
    unchecked_git = needs_tree_check and not is_stale and (
        changes_error is not None or (changes_is_git and current_tree is None)
    )
    if not has_proof:
        status = "missing"
    elif is_stale:
        status = "stale"
    elif unchecked_git:
        status = "unknown"
    else:
        status = "current"

    payload: dict[str, Any] = {
        "session_id": session_id,
        "status": status,
        "has_proof": has_proof,
        "is_stale": is_stale,
        "before_url": before_url,
        "after_url": after_url,
        "recording_url": recording_url,
        "before_tree": before_tree,
        "after_tree": after_tree,
        "current_tree": current_tree,
        "captured_at": captured_at,
        "had_sign_in": had_sign_in,
    }
    if changes_error is not None:
        payload["changes_error"] = changes_error
    if desk.args.json:
        desk.screen.tell(json.dumps(payload, ensure_ascii=False))
    else:
        if changes_error is not None:
            desk.screen.say(desk.screen.dim(hyg_words.proof_changes_warning(single_line(changes_error))))
        _render_proof(desk.screen, payload)
    return DONE if status == "current" else FAILED
