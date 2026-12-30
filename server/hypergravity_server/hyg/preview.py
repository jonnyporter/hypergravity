"""`hyg preview`: running project URL, allowed origins, and booted simulators."""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from .. import words as texts
from ..platform.names import here
from . import words as hyg_words
from .commands import DONE, Desk, place_of
from .mac import HygProblem, NeedsYes
from .screen import Screen
from .words import one_line, plain

OLD_HELPER_ERRORS = frozenset({
    here("Update Hypergravity on your Mac to use this command."),
    "Method Not Allowed",
    "Hypergravity returned error 405.",
})
_HTTP_5XX_ERROR_RE = re.compile(r"Hypergravity returned error 5(?:00|02|03|04)\.")
_SIMULATOR_FALLBACK_PREFIXES = (
    "Couldn’t list iOS simulators.",
    "Couldn’t read the simulator list.",
    "xcrun timed out after ",
)


def add_parser(add: Callable[..., argparse.ArgumentParser]) -> None:
    add("preview", preview, on_session=True).add_argument("--json", action="store_true")


def single_line(value: str) -> str:
    # Escape controls and breaks so untrusted names, paths, or URLs stay on one line.
    return plain(value, strict=True).replace("\n", "\\u000a").replace("\t", "\\u0009").strip(" ")


def clean_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def quote_session_id(session_id: str) -> str:
    """Reject empty, whitespace-padded, or dot-segment session IDs before building request paths."""
    cleaned = session_id.strip()
    if not cleaned or cleaned in (".", "..") or cleaned != session_id:
        raise HygProblem(hyg_words.LINK_BAD_SESSION_ID)
    return quote(session_id, safe="")


def is_fallback_error(exc: HygProblem, *, allow_simulator: bool = False) -> bool:
    """Whether an error from an auxiliary read route may degrade instead of aborting."""
    if isinstance(exc, NeedsYes):
        return False
    message = str(exc)
    if exc.matches("old_helper", *OLD_HELPER_ERRORS):
        return True
    if (exc.code == "http_error" and exc.status in (500, 502, 503, 504)) or (
        exc.status is None and _HTTP_5XX_ERROR_RE.fullmatch(message)
    ):
        return True
    if allow_simulator and (
        message == texts.NO_SIMULATOR or message.startswith(_SIMULATOR_FALLBACK_PREFIXES)
    ):
        return True
    return False


def name_it(desk: Desk, session: dict[str, Any]) -> None:
    if desk.args.json:
        return
    raw_title = clean_str(session.get("title")) or clean_str(session.get("id")) or ""
    title = one_line(single_line(raw_title), 60)
    place = single_line(place_of(session)) if session.get("workspace_path") else ""
    parts = [part for part in (title, place) if part]
    if parts:
        desk.screen.say(desk.screen.dim(", ".join(parts)))


def _valid_port(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535:
        return value
    return None


def _normalize_simulators(raw: Any) -> list[dict[str, Any]]:
    entries = raw.get("simulators") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return []
    booted: list[dict[str, Any]] = []
    for item in entries:
        if not isinstance(item, dict) or item.get("state") != "Booted":
            continue
        owner = clean_str(item.get("in_use_by_session"))
        raw_free = item.get("is_free")
        is_free = (raw_free if isinstance(raw_free, bool) else True) and owner is None
        booted.append({
            "udid": clean_str(item.get("udid")) or "",
            "name": clean_str(item.get("name")) or "",
            "runtime": clean_str(item.get("runtime")) or "",
            "state": "Booted",
            "in_use_by_session": owner,
            "is_free": is_free,
        })
    return booted


def _render_preview(screen: Screen, payload: dict[str, Any]) -> None:
    url = payload["url"]
    port: int | None = payload["port"]
    project_ports: list[int] = payload["project_ports"]
    shown_url = (
        url
        or (f"http://127.0.0.1:{project_ports[0]}" if project_ports else None)
        or (f"http://127.0.0.1:{port}" if port is not None else None)
    )
    if shown_url is not None:
        line = f"{screen.bold(hyg_words.PREVIEW_URL)}  {single_line(shown_url)}"
        normalized_url = shown_url.rstrip("/")
        matches_first_port = bool(project_ports) and normalized_url in (
            f"http://127.0.0.1:{project_ports[0]}",
            f"http://localhost:{project_ports[0]}",
        )
        if len(project_ports) > 1 or (project_ports and not matches_first_port):
            line += f"  {screen.dim(hyg_words.preview_ports(project_ports))}"
        screen.tell(line)
    else:
        screen.tell(screen.dim(hyg_words.PREVIEW_EMPTY))

    screen.tell(f"\n{screen.bold(hyg_words.PREVIEW_ORIGINS)}")
    allowed_origins: list[str] = payload["allowed_origins"]
    if allowed_origins:
        for origin in allowed_origins:
            screen.tell(f"  {single_line(origin)}")
    else:
        screen.tell(f"  {screen.dim(hyg_words.PREVIEW_NONE)}")

    screen.tell(f"\n{screen.bold(hyg_words.PREVIEW_SIMULATORS)}")
    sim_error: str | None = payload.get("simulator_error")
    booted: list[dict[str, Any]] = payload["booted_simulators"]
    if sim_error is not None:
        screen.tell(f"  {screen.dim(single_line(sim_error))}")
    elif booted:
        selected_udid = payload["simulator_udid"]
        for sim in booted:
            label = single_line(sim["name"] or sim["udid"] or "Simulator")
            details = [part for part in (single_line(sim["runtime"]),) if part]
            if selected_udid and sim["udid"] == selected_udid:
                details.append(hyg_words.PREVIEW_SIM_SELECTED)
            details.append(hyg_words.PREVIEW_SIM_FREE if sim["is_free"] else hyg_words.PREVIEW_SIM_IN_USE)
            if sim["udid"] and sim["name"]:
                details.append(single_line(sim["udid"]))
            screen.tell(f"  {label}  {screen.dim(', '.join(details))}")
    else:
        screen.tell(f"  {screen.dim(hyg_words.PREVIEW_NONE)}")


async def preview(desk: Desk) -> int:
    """Shows the session's preview URL, allowed origins, and booted simulators."""
    session = await desk.session()
    session_id = session.get("id") if isinstance(session.get("id"), str) else ""
    quoted_id = quote_session_id(session_id)
    name_it(desk, session)

    try:
        raw_preview = await desk.mac.get(f"/api/sessions/{quoted_id}/preview")
    except HygProblem as exc:
        if exc.matches("old_helper", *OLD_HELPER_ERRORS):
            raise HygProblem(hyg_words.PREVIEW_UPDATE_MAC) from exc
        raise
    info = raw_preview if isinstance(raw_preview, dict) else {}

    # Simulators may be unavailable when Xcode is missing; still report preview URL and origins.
    sim_error: str | None = None
    booted: list[dict[str, Any]] = []
    try:
        raw_sims = await desk.mac.get("/api/simulators")
    except HygProblem as exc:
        if not is_fallback_error(exc, allow_simulator=True):
            raise
        sim_error = hyg_words.PREVIEW_UPDATE_MAC if exc.matches("old_helper", *OLD_HELPER_ERRORS) else str(exc)
    else:
        booted = _normalize_simulators(raw_sims)

    raw_ports = info.get("project_ports")
    project_ports = [
        port for entry in (raw_ports if isinstance(raw_ports, list) else []) if (port := _valid_port(entry)) is not None
    ]
    raw_origins = info.get("allowed_origins")
    allowed_origins = [
        origin for entry in (raw_origins if isinstance(raw_origins, list) else []) if (origin := clean_str(entry)) is not None
    ]
    payload: dict[str, Any] = {
        "session_id": session_id,
        "port": _valid_port(info.get("port")),
        "url": clean_str(info.get("url")),
        "project_ports": project_ports,
        "allowed_origins": allowed_origins,
        "simulator_udid": clean_str(info.get("simulator_udid")),
        "has_mac_view": info.get("has_mac_view") is True,
        "booted_simulators": booted,
    }
    if sim_error is not None:
        payload["simulator_error"] = sim_error

    if desk.args.json:
        desk.screen.tell(json.dumps(payload, ensure_ascii=False))
        return DONE
    _render_preview(desk.screen, payload)
    return DONE
