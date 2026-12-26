"""Browser and simulator agent tools, policy checks, taint/sign-in gates, and Mac-only RPC."""

from __future__ import annotations

import asyncio
import json
import math
import re
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from .. import tools_web, words
from .store import normalize_origin

if TYPE_CHECKING:
    from .simulators import SimulatorService

MAX_BROWSER_OUTPUT_CHARS = 8000
MAX_BUFFER_ENTRIES = 200
MAX_SIMULATOR_TYPE_CHARS = 4000
RPC_TIMEOUT_SECONDS = 15.0

BROWSER_LOOK_TOOL_NAME = "browser_look"
BROWSER_CONSOLE_TOOL_NAME = "browser_console"
BROWSER_NETWORK_TOOL_NAME = "browser_network"
BROWSER_CLICK_TOOL_NAME = "browser_click"
BROWSER_TYPE_TOOL_NAME = "browser_type"
BROWSER_SCREENSHOT_TOOL_NAME = "browser_screenshot"

SIMULATOR_LOOK_TOOL_NAME = "simulator_look"
SIMULATOR_TAP_TOOL_NAME = "simulator_tap"
SIMULATOR_TYPE_TOOL_NAME = "simulator_type"
SIMULATOR_SCREENSHOT_TOOL_NAME = "simulator_screenshot"

BROWSER_TOOL_NAMES: tuple[str, ...] = (
    BROWSER_LOOK_TOOL_NAME,
    BROWSER_CONSOLE_TOOL_NAME,
    BROWSER_NETWORK_TOOL_NAME,
    BROWSER_CLICK_TOOL_NAME,
    BROWSER_TYPE_TOOL_NAME,
    BROWSER_SCREENSHOT_TOOL_NAME,
)
SIMULATOR_TOOL_NAMES: tuple[str, ...] = (
    SIMULATOR_LOOK_TOOL_NAME,
    SIMULATOR_TAP_TOOL_NAME,
    SIMULATOR_TYPE_TOOL_NAME,
    SIMULATOR_SCREENSHOT_TOOL_NAME,
)
PREVIEW_TOOL_NAMES: tuple[str, ...] = BROWSER_TOOL_NAMES + SIMULATOR_TOOL_NAMES

BROWSER_LOOK_TOOL_NAMES = frozenset(
    {
        BROWSER_LOOK_TOOL_NAME,
        BROWSER_CONSOLE_TOOL_NAME,
        BROWSER_NETWORK_TOOL_NAME,
        BROWSER_SCREENSHOT_TOOL_NAME,
    }
)
BROWSER_INPUT_TOOL_NAMES = frozenset({BROWSER_CLICK_TOOL_NAME, BROWSER_TYPE_TOOL_NAME})
SIMULATOR_LOOK_TOOL_NAMES = frozenset({SIMULATOR_LOOK_TOOL_NAME, SIMULATOR_SCREENSHOT_TOOL_NAME})
SIMULATOR_INPUT_TOOL_NAMES = frozenset({SIMULATOR_TAP_TOOL_NAME, SIMULATOR_TYPE_TOOL_NAME})
PREVIEW_LOOK_TOOL_NAMES = BROWSER_LOOK_TOOL_NAMES | SIMULATOR_LOOK_TOOL_NAMES
PREVIEW_INPUT_TOOL_NAMES = BROWSER_INPUT_TOOL_NAMES | SIMULATOR_INPUT_TOOL_NAMES
SIGN_IN_GATED_TOOL_NAMES = frozenset({BROWSER_LOOK_TOOL_NAME, BROWSER_SCREENSHOT_TOOL_NAME})

_PROJECT_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
_ALLOWED_VIEWPORTS = frozenset({"window", "tablet", "phone", "fit", "desktop"})
_SENSITIVE_HEADERS = frozenset({"cookie", "set-cookie", "authorization", "proxy-authorization"})
_SENSITIVE_HEADER_CONTAINER_KEYS = frozenset(
    {"headers", "request_headers", "response_headers", "requestheaders", "responseheaders"}
)
_SENSITIVE_DROP_KEYS = frozenset(
    {"cookie", "cookies", "set-cookie", "set_cookie", "authorization", "proxy-authorization"}
)
_HEADER_LINE_RE = re.compile(r"^\s*(?:cookie|set-cookie|authorization|proxy-authorization)\s*:", re.I)

_RISKY_AUTOCOMPLETE_EXACT = frozenset({"one-time-code", "current-password", "new-password"})
_RISKY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:delete|close|remove)\s+account\b", re.I), "delete account"),
    (re.compile(r"\bdelete\s+(?:all\s+)?data\b", re.I), "delete data"),
    (re.compile(r"\b(?:checkout|check\s+out)\b", re.I), "check out"),
    (re.compile(r"\bpay(?:\s+now|\s+order)?\b", re.I), "pay"),
    (re.compile(r"\bbuy(?:\s+now)?\b", re.I), "buy"),
    (re.compile(r"\bpurchase\b", re.I), "purchase"),
    (re.compile(r"\b(?:place\s+)?order\b", re.I), "place order"),
    (re.compile(r"\bsend\b", re.I), "send"),
    (re.compile(r"\bpost\b", re.I), "post"),
    (re.compile(r"\bpublish\b", re.I), "publish"),
    (re.compile(r"\bsign\s*in\b", re.I), "sign in"),
    (re.compile(r"\blog\s*in\b", re.I), "log in"),
    (re.compile(r"\bdelete\b", re.I), "delete"),
)
_SEPARATOR_RE = re.compile(r"[-_]+")

_PREVIEW_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": BROWSER_LOOK_TOOL_NAME,
        "description": (
            "Inspect the open Preview page text, interactive elements, and layout. "
            "External origins require approval; blocked on external origins in ask/plan mode."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Optional http or https URL to open in Preview before reading.",
                },
                "size": {
                    "type": "string",
                    "description": "Optional viewport preset: window, tablet, phone, fit, or desktop.",
                    "enum": ["window", "tablet", "phone", "fit", "desktop"],
                },
                "scroll_to": {
                    "type": "string",
                    "description": "Optional element ref, selector, or vertical pixel offset to scroll to.",
                },
            },
            "required": [],
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    },
    {
        "name": BROWSER_CONSOLE_TOOL_NAME,
        "description": "Read the newest 200 console log entries from Preview.",
        "parameters": {"type": "object", "properties": {}, "required": []},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": BROWSER_NETWORK_TOOL_NAME,
        "description": "Read the newest 200 network requests from Preview with auth and cookie headers removed.",
        "parameters": {"type": "object", "properties": {}, "required": []},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": BROWSER_CLICK_TOOL_NAME,
        "description": "Click an element in Preview by ref or selector. Blocked in ask/plan mode.",
        "parameters": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "Element reference or selector to click.",
                }
            },
            "required": ["target"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True},
    },
    {
        "name": BROWSER_TYPE_TOOL_NAME,
        "description": "Type text into an element in Preview, optionally submitting. Blocked in ask/plan mode.",
        "parameters": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "Element reference or selector to focus and type into.",
                },
                "text": {
                    "type": "string",
                    "description": "Text to enter into the target field.",
                },
                "submit": {
                    "type": "boolean",
                    "description": "Whether to submit the field or form after typing (default false).",
                    "default": False,
                },
            },
            "required": ["target", "text"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True},
    },
    {
        "name": BROWSER_SCREENSHOT_TOOL_NAME,
        "description": "Capture a description of the current Preview viewport. Requires approval while signed in.",
        "parameters": {
            "type": "object",
            "properties": {
                "label": {
                    "type": "string",
                    "description": "Optional short label for this screenshot.",
                }
            },
            "required": [],
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": SIMULATOR_LOOK_TOOL_NAME,
        "description": "Inspect the active iOS simulator screen in Preview.",
        "parameters": {"type": "object", "properties": {}, "required": []},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": SIMULATOR_TAP_TOOL_NAME,
        "description": "Tap normalized coordinates (0 to 1) in the active iOS simulator. Blocked in ask/plan mode.",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {
                    "type": "number",
                    "description": "Normalized horizontal coordinate from 0 to 1.",
                },
                "y": {
                    "type": "number",
                    "description": "Normalized vertical coordinate from 0 to 1.",
                },
            },
            "required": ["x", "y"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": SIMULATOR_TYPE_TOOL_NAME,
        "description": "Type text into the active iOS simulator. Blocked in ask/plan mode.",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Text to type into the focused simulator field.",
                }
            },
            "required": ["text"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": SIMULATOR_SCREENSHOT_TOOL_NAME,
        "description": "Capture a description of the active iOS simulator screen.",
        "parameters": {
            "type": "object",
            "properties": {
                "label": {
                    "type": "string",
                    "description": "Optional short label for this screenshot.",
                }
            },
            "required": [],
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
)

PREVIEW_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": spec["name"],
            "description": spec["description"],
            "parameters": spec["parameters"],
        },
    }
    for spec in _PREVIEW_SPECS
]


def bridge_preview_tool_definitions() -> list[dict[str, Any]]:
    """MCP tool definitions for the 10 preview tools proxied via PermissionBridge."""
    return [
        {
            "name": spec["name"],
            "description": spec["description"],
            "inputSchema": spec["parameters"],
            "annotations": spec["annotations"],
        }
        for spec in _PREVIEW_SPECS
    ]


class BrowserCommandError(RuntimeError):
    """Base error for browser/simulator RPC dispatch failures."""


class BrowserUnavailableError(BrowserCommandError):
    """Raised when no Mac Preview view is attached for the session."""


class BrowserTimeoutError(BrowserCommandError):
    """Raised when the Mac Preview view does not reply within the RPC timeout."""


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def origin_of_url(raw_url: str | None) -> str | None:
    """Return canonical `scheme://host[:port]` for an http or https URL, or None."""
    if not isinstance(raw_url, str):
        return None
    text = raw_url.strip()
    if not text or "\\" in text or _has_control_chars(text):
        return None
    try:
        parsed = urlsplit(text)
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.netloc:
        return None
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return None
    return normalize_origin(f"{scheme}://{parsed.netloc}")


def is_project_origin(origin: str | None, project_ports: Collection[int]) -> bool:
    """True only for `http://127.0.0.1:<port>` or `http://localhost:<port>` owned by this project."""
    normalized = origin_of_url(origin)
    if normalized is None:
        return False
    parsed = urlsplit(normalized)
    if parsed.scheme != "http":
        return False
    host = (parsed.hostname or "").lower()
    if host not in _PROJECT_LOOPBACK_HOSTS:
        return False
    try:
        port = parsed.port if parsed.port is not None else 80
    except ValueError:
        return False
    valid_ports = {
        p for p in project_ports if isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= 65535
    }
    return port in valid_ports


def is_origin_allowed(
    origin: str | None,
    *,
    project_ports: Collection[int],
    allowed_origins: Collection[str],
) -> bool:
    """True for a project loopback origin or an exact approved `scheme://host[:port]` origin."""
    normalized = origin_of_url(origin)
    if normalized is None:
        return False
    if is_project_origin(normalized, project_ports):
        return True
    allowed = {norm for item in allowed_origins if (norm := normalize_origin(item)) is not None}
    return normalized in allowed


def host_of_origin(origin: str | None) -> str | None:
    """Return normalized hostname for an origin, or None when unavailable."""
    normalized = origin_of_url(origin)
    if normalized is None:
        return None
    host = (urlsplit(normalized).hostname or "").strip().rstrip(".").lower()
    return host or None


def external_taint_source(origin: str | None, project_ports: Collection[int]) -> str | None:
    """Return `browser:<host>` when `origin` lies outside the project's dev server ports."""
    normalized = origin_of_url(origin)
    if normalized is None or is_project_origin(normalized, project_ports):
        return None
    host = host_of_origin(normalized)
    return f"browser:{host}" if host else None


def requires_taint_approval(
    tool_name: str,
    *,
    origin: str | None = None,
    project_ports: Collection[int] = (),
) -> bool:
    """Whether non-empty taint forces approval for this preview tool call."""
    if tool_name in PREVIEW_INPUT_TOOL_NAMES:
        return True
    if tool_name == BROWSER_LOOK_TOOL_NAME:
        # Fail closed when the active Preview origin is unknown or outside project ports.
        return origin is None or not is_project_origin(origin, project_ports)
    return False


def _validate_unit_coord(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"simulator_tap '{name}' must be a number between 0 and 1")
    coord = float(value)
    if not math.isfinite(coord) or not (0.0 <= coord <= 1.0):
        raise ValueError(f"simulator_tap '{name}' must be between 0 and 1")
    return coord


def validate_preview_tool_arguments(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate arguments for one of the 10 preview tools."""
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object")

    if tool_name == BROWSER_LOOK_TOOL_NAME:
        out: dict[str, Any] = {}
        raw_url = arguments.get("url")
        if raw_url is not None:
            if not isinstance(raw_url, str):
                raise ValueError("browser_look 'url' must be a string")
            url = raw_url.strip()
            if url:
                if origin_of_url(url) is None:
                    raise ValueError("browser_look 'url' must be a valid http or https URL")
                out["url"] = url
        raw_size = arguments.get("size")
        if raw_size is not None:
            if not isinstance(raw_size, str):
                raise ValueError("browser_look 'size' must be a string")
            size = raw_size.strip().lower()
            if size:
                if size not in _ALLOWED_VIEWPORTS:
                    raise ValueError(
                        "browser_look 'size' must be one of window, tablet, phone, fit, or desktop"
                    )
                out["size"] = size
        raw_scroll = arguments.get("scroll_to")
        if raw_scroll is not None:
            if isinstance(raw_scroll, bool):
                raise ValueError("browser_look 'scroll_to' must be a string or integer")
            if isinstance(raw_scroll, int):
                out["scroll_to"] = str(raw_scroll)
            elif isinstance(raw_scroll, str):
                scroll = raw_scroll.strip()
                if scroll:
                    out["scroll_to"] = scroll
            else:
                raise ValueError("browser_look 'scroll_to' must be a string or integer")
        return out

    if tool_name in (BROWSER_CONSOLE_TOOL_NAME, BROWSER_NETWORK_TOOL_NAME, SIMULATOR_LOOK_TOOL_NAME):
        return {}

    if tool_name == BROWSER_CLICK_TOOL_NAME:
        target = arguments.get("target")
        if not isinstance(target, str) or not target.strip():
            raise ValueError("browser_click requires a non-empty string 'target'")
        return {"target": target.strip()}

    if tool_name == BROWSER_TYPE_TOOL_NAME:
        target = arguments.get("target")
        text = arguments.get("text")
        submit = arguments.get("submit", False)
        if not isinstance(target, str) or not target.strip():
            raise ValueError("browser_type requires a non-empty string 'target'")
        if not isinstance(text, str):
            raise ValueError("browser_type requires a string 'text' field")
        if "\x00" in text:
            raise ValueError("browser_type 'text' can’t contain null bytes")
        if not isinstance(submit, bool):
            raise ValueError("browser_type 'submit' must be a boolean")
        return {"target": target.strip(), "text": text, "submit": submit}

    if tool_name in (BROWSER_SCREENSHOT_TOOL_NAME, SIMULATOR_SCREENSHOT_TOOL_NAME):
        raw_label = arguments.get("label")
        if raw_label is None:
            return {}
        if not isinstance(raw_label, str):
            raise ValueError(f"{tool_name} 'label' must be a string")
        label = raw_label.strip()
        return {"label": label} if label else {}

    if tool_name == SIMULATOR_TAP_TOOL_NAME:
        return {
            "x": _validate_unit_coord(arguments.get("x"), "x"),
            "y": _validate_unit_coord(arguments.get("y"), "y"),
        }

    if tool_name == SIMULATOR_TYPE_TOOL_NAME:
        text = arguments.get("text")
        if not isinstance(text, str) or not text:
            raise ValueError("simulator_type requires a non-empty string 'text'")
        if "\x00" in text:
            raise ValueError("simulator_type 'text' can’t contain null bytes")
        if len(text) > MAX_SIMULATOR_TYPE_CHARS:
            raise ValueError(f"simulator_type 'text' can’t exceed {MAX_SIMULATOR_TYPE_CHARS} characters")
        return {"text": text}

    raise ValueError(f"Unknown preview tool: {tool_name}")


def _invisible_to_space(text: str) -> str:
    return "".join(ch if tools_web.strip_invisible_unicode(ch) else " " for ch in text)


def _match_risky_text(text: str) -> str | None:
    if not text:
        return None
    # Check both stripped and space-separated forms so intra-word and word-boundary obfuscation both match.
    candidates = (
        _SEPARATOR_RE.sub(" ", tools_web.strip_invisible_unicode(text)),
        _SEPARATOR_RE.sub(" ", _invisible_to_space(text)),
    )
    for normalized in candidates:
        for pattern, label in _RISKY_PATTERNS:
            if pattern.search(normalized):
                return label
    return None


def _is_risky_autocomplete(raw: str) -> str | None:
    for candidate in (tools_web.strip_invisible_unicode(raw), _invisible_to_space(raw)):
        for token in candidate.lower().split():
            if token.startswith("cc-"):
                return "enter payment details"
            if token in _RISKY_AUTOCOMPLETE_EXACT:
                return "enter a one-time code" if token == "one-time-code" else "enter a password"
    return None


def detect_risky_action(
    tool_name: str,
    arguments: Mapping[str, Any],
    *,
    target_info: Mapping[str, Any] | None = None,
) -> str | None:
    """Return an action label when a preview interaction requires explicit single-action approval."""
    if tool_name not in PREVIEW_INPUT_TOOL_NAMES:
        return None
    info = target_info if isinstance(target_info, Mapping) else {}

    raw_hint = info.get("risky_action")
    if isinstance(raw_hint, str):
        cleaned_hint = tools_web.strip_invisible_unicode(raw_hint).strip().lower()
        if cleaned_hint:
            return cleaned_hint

    if info.get("is_password") is True:
        return "enter a password"
    input_type = tools_web.strip_invisible_unicode(
        str(info.get("type") or info.get("input_type") or "")
    ).strip().lower()
    if input_type == "password":
        return "enter a password"

    autocomplete = str(info.get("autocomplete") or "").strip()
    if autocomplete and (ac_action := _is_risky_autocomplete(autocomplete)):
        return ac_action

    # Check element metadata and submit button hints from the Preview view.
    for key in ("label", "text", "aria_label", "ariaLabel", "name", "value", "submit_label", "submitLabel"):
        raw_val = info.get(key)
        if isinstance(raw_val, str) and (matched := _match_risky_text(raw_val)):
            return matched

    if tool_name == BROWSER_TYPE_TOOL_NAME and arguments.get("submit") is True:
        for key in ("form_action", "formAction", "form_label", "formLabel"):
            raw_val = info.get(key)
            if isinstance(raw_val, str) and (matched := _match_risky_text(raw_val)):
                return matched

    raw_target = arguments.get("target")
    if isinstance(raw_target, str) and (matched := _match_risky_text(raw_target)):
        return matched

    return None


def preview_tool_summary(
    tool_name: str,
    arguments: Mapping[str, Any],
    *,
    origin: str | None = None,
) -> str:
    """Short plain summary for a preview tool call preview or approval."""
    target_origin = origin
    if target_origin is None and tool_name == BROWSER_LOOK_TOOL_NAME:
        raw_url = arguments.get("url")
        if isinstance(raw_url, str) and raw_url.strip():
            target_origin = origin_of_url(raw_url)
    match tool_name:
        case "browser_look":
            return words.wants_to_open_site(target_origin) if target_origin else "Look at preview"
        case "browser_console":
            return "Read browser console"
        case "browser_network":
            return "Read browser network"
        case "browser_click":
            return words.wants_to_submit("click", target_origin)
        case "browser_type":
            return words.wants_to_submit("type", target_origin)
        case "browser_screenshot":
            return "Capture preview screenshot"
        case "simulator_look":
            return "Look at simulator"
        case "simulator_tap":
            return words.wants_to_submit("tap in simulator")
        case "simulator_type":
            return words.wants_to_submit("type in simulator")
        case "simulator_screenshot":
            return "Capture simulator screenshot"
    return f"Use {tool_name.replace('_', ' ')}"


@dataclass(frozen=True)
class PreviewToolPolicy:
    allowed: bool
    needs_approval: bool = False
    approval_kind: Literal["none", "allow_site", "risky", "signed_in_look", "tainted"] = "none"
    summary: str = ""
    may_allow_site: bool = False
    may_always: bool = False
    at_stake: bool = False
    block_reason: str | None = None
    origin: str | None = None
    taint_source: str | None = None


def evaluate_preview_tool_policy(
    tool_name: str,
    arguments: Mapping[str, Any],
    *,
    agent_mode: str,
    project_ports: Collection[int],
    allowed_origins: Collection[str],
    current_origin: str | None = None,
    tainted_by: Sequence[str] = (),
    sign_in_active: bool = False,
    target_info: Mapping[str, Any] | None = None,
) -> PreviewToolPolicy:
    """Apply mode, risky-UI, sign-in, exact-origin, and taint rules to a preview tool call."""
    effective_origin: str | None = None
    if tool_name in BROWSER_TOOL_NAMES:
        raw_url = arguments.get("url") if tool_name == BROWSER_LOOK_TOOL_NAME else None
        if isinstance(raw_url, str) and raw_url.strip():
            effective_origin = origin_of_url(raw_url)
            if effective_origin is None:
                return PreviewToolPolicy(allowed=False, block_reason=words.PORT_REFUSED)
        elif current_origin:
            effective_origin = origin_of_url(current_origin)

    is_local = is_project_origin(effective_origin, project_ports)
    is_preapproved = is_local or (
        effective_origin is not None
        and is_origin_allowed(
            effective_origin,
            project_ports=project_ports,
            allowed_origins=allowed_origins,
        )
    )
    taint_source = (
        external_taint_source(effective_origin, project_ports)
        if tool_name in BROWSER_TOOL_NAMES
        else None
    )
    first_taint = next((item.strip() for item in tainted_by if item and item.strip()), "")

    # Ask and Plan block browser clicks/types, simulator input, and external browser_look.
    if agent_mode in ("ask", "plan"):
        if tool_name in PREVIEW_INPUT_TOOL_NAMES:
            return PreviewToolPolicy(
                allowed=False,
                block_reason=words.PREVIEW_READ_ONLY,
                origin=effective_origin,
                taint_source=taint_source,
            )
        if tool_name == BROWSER_LOOK_TOOL_NAME and (effective_origin is None or not is_local):
            return PreviewToolPolicy(
                allowed=False,
                block_reason=words.EXTERNAL_PREVIEW_READ_ONLY,
                origin=effective_origin,
                taint_source=taint_source,
            )

    # Risky UI interactions always pause for single-action Allow once, even in Auto or locally.
    risky = detect_risky_action(tool_name, arguments, target_info=target_info)
    if risky is not None:
        summary = words.wants_to_submit(risky, effective_origin)
        if first_taint:
            summary = words.after_reading(first_taint, summary)
        return PreviewToolPolicy(
            allowed=True,
            needs_approval=True,
            approval_kind="risky",
            summary=summary,
            may_allow_site=False,
            may_always=False,
            at_stake=True,
            origin=effective_origin,
            taint_source=taint_source,
        )

    # Active persisted sign-ins gate browser_look and browser_screenshot with Allow once.
    if sign_in_active and tool_name in SIGN_IN_GATED_TOOL_NAMES:
        summary = words.signed_in_look(effective_origin)
        if first_taint:
            summary = words.after_reading(first_taint, summary)
        return PreviewToolPolicy(
            allowed=True,
            needs_approval=True,
            approval_kind="signed_in_look",
            summary=summary,
            may_allow_site=False,
            may_always=False,
            at_stake=True,
            origin=effective_origin,
            taint_source=taint_source,
        )

    # Non-project or unknown origins need approval; only known untainted non-readonly origins offer allow_site.
    if tool_name in BROWSER_TOOL_NAMES and (effective_origin is None or not is_preapproved):
        if effective_origin is None:
            summary = (
                words.wants_to_open_site("")
                if tool_name == BROWSER_LOOK_TOOL_NAME
                else preview_tool_summary(tool_name, arguments, origin=None)
            )
        else:
            summary = words.wants_to_open_site(effective_origin)
        if first_taint:
            summary = words.after_reading(first_taint, summary)
        may_allow_site = (
            effective_origin is not None
            and not bool(first_taint)
            and agent_mode not in ("ask", "plan")
        )
        return PreviewToolPolicy(
            allowed=True,
            needs_approval=True,
            approval_kind="allow_site",
            summary=summary,
            may_allow_site=may_allow_site,
            may_always=False,
            at_stake=not may_allow_site,
            origin=effective_origin,
            taint_source=taint_source,
        )

    # Outside-content taint forces fresh approval across inputs and non-project browser_look.
    if first_taint and requires_taint_approval(
        tool_name, origin=effective_origin, project_ports=project_ports
    ):
        base = preview_tool_summary(tool_name, arguments, origin=effective_origin)
        summary = words.after_reading(first_taint, base)
        return PreviewToolPolicy(
            allowed=True,
            needs_approval=True,
            approval_kind="tainted",
            summary=summary,
            may_allow_site=False,
            may_always=False,
            at_stake=True,
            origin=effective_origin,
            taint_source=taint_source,
        )

    return PreviewToolPolicy(
        allowed=True,
        needs_approval=False,
        origin=effective_origin,
        taint_source=taint_source,
    )


def strip_sensitive_headers(value: Any) -> Any:
    """Remove Cookie, Set-Cookie, Authorization, and Proxy-Authorization headers recursively."""
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for raw_key, raw_val in value.items():
            key = tools_web.strip_invisible_unicode(str(raw_key))
            low = key.strip().lower()
            if low in _SENSITIVE_DROP_KEYS:
                continue
            if low in _SENSITIVE_HEADER_CONTAINER_KEYS:
                cleaned[key] = _strip_header_container(raw_val)
            else:
                cleaned[key] = strip_sensitive_headers(raw_val)
        return cleaned
    if isinstance(value, list):
        return [strip_sensitive_headers(item) for item in value]
    return value


_HEADER_NAME_KEYS = ("name", "key", "header", "headername")


def _is_sensitive_header_entry(mapping: Mapping[Any, Any]) -> bool:
    for raw_key, raw_val in mapping.items():
        key = tools_web.strip_invisible_unicode(str(raw_key)).strip().lower()
        if key in _HEADER_NAME_KEYS and isinstance(raw_val, str):
            clean_val = tools_web.strip_invisible_unicode(raw_val).strip().lower()
            if clean_val in _SENSITIVE_HEADERS:
                return True
    return False


def _strip_header_container(value: Any) -> Any:
    if isinstance(value, Mapping):
        if _is_sensitive_header_entry(value):
            return {}
        out_map: dict[str, Any] = {}
        for k, v in value.items():
            clean_k = tools_web.strip_invisible_unicode(str(k))
            if clean_k.strip().lower() in _SENSITIVE_HEADERS:
                continue
            out_map[clean_k] = strip_sensitive_headers(v)
        return out_map
    if isinstance(value, (list, tuple)):
        out: list[Any] = []
        for item in value:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                head = tools_web.strip_invisible_unicode(str(item[0]))
                if head.strip().lower() in _SENSITIVE_HEADERS:
                    continue
                out.append([head, *(strip_sensitive_headers(part) for part in item[1:])])
            elif isinstance(item, Mapping):
                normalized = {tools_web.strip_invisible_unicode(str(k)): v for k, v in item.items()}
                if _is_sensitive_header_entry(normalized):
                    continue
                cleaned_item = strip_sensitive_headers(normalized)
                if normalized and not cleaned_item:
                    continue
                out.append(cleaned_item)
            elif isinstance(item, str):
                clean_item = tools_web.strip_invisible_unicode(item)
                if _HEADER_LINE_RE.match(clean_item):
                    continue
                out.append(clean_item)
            else:
                out.append(strip_sensitive_headers(item))
        return out
    if isinstance(value, str):
        clean_str = tools_web.strip_invisible_unicode(value)
        lines = [line for line in clean_str.splitlines() if not _HEADER_LINE_RE.match(line)]
        return "\n".join(lines)
    return value


def _strip_header_lines_in_strings(value: Any) -> Any:
    """Drop raw header lines inside nested strings before JSON serialization escapes newlines."""
    if isinstance(value, str):
        return "\n".join(line for line in value.splitlines() if not _HEADER_LINE_RE.match(line))
    if isinstance(value, Mapping):
        return {str(k): _strip_header_lines_in_strings(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_strip_header_lines_in_strings(item) for item in value]
    return value


def _strip_invisible(value: Any) -> Any:
    if isinstance(value, str):
        return tools_web.strip_invisible_unicode(value)
    if isinstance(value, Mapping):
        return {
            tools_web.strip_invisible_unicode(str(k)): _strip_invisible(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_strip_invisible(item) for item in value]
    return value


def sanitize_console_entries(
    entries: Sequence[Any], *, limit: int = MAX_BUFFER_ENTRIES
) -> list[Any]:
    """Keep the newest `limit` console entries with invisible/bidi Unicode removed."""
    if limit <= 0:
        return []
    return [_strip_invisible(item) for item in list(entries)[-limit:]]


def sanitize_network_entries(
    entries: Sequence[Any], *, limit: int = MAX_BUFFER_ENTRIES
) -> list[Any]:
    """Keep the newest `limit` network entries with sensitive headers removed."""
    if limit <= 0:
        return []
    return [
        _strip_header_lines_in_strings(strip_sensitive_headers(_strip_invisible(item)))
        for item in list(entries)[-limit:]
    ]


def sanitize_browser_payload(tool_name: str, payload: Any) -> Any:
    """Apply header stripping and 200-entry capping to a Mac Preview RPC payload."""
    if tool_name == BROWSER_NETWORK_TOOL_NAME:
        if isinstance(payload, list):
            return sanitize_network_entries(payload)
        if isinstance(payload, Mapping):
            # Strip invisible Unicode first so obfuscated header and container names match.
            invisible_cleaned = _strip_invisible(dict(payload))
            if isinstance(invisible_cleaned.get("entries"), list):
                invisible_cleaned["entries"] = invisible_cleaned["entries"][-MAX_BUFFER_ENTRIES:]
            return _strip_header_lines_in_strings(strip_sensitive_headers(invisible_cleaned))
        if isinstance(payload, str):
            clean_str = tools_web.strip_invisible_unicode(payload)
            lines = [line for line in clean_str.splitlines() if not _HEADER_LINE_RE.match(line)]
            return "\n".join(lines[-MAX_BUFFER_ENTRIES:])
    if tool_name == BROWSER_CONSOLE_TOOL_NAME:
        if isinstance(payload, list):
            return sanitize_console_entries(payload)
        if isinstance(payload, Mapping):
            cleaned = dict(payload)
            if isinstance(cleaned.get("entries"), list):
                cleaned["entries"] = sanitize_console_entries(cleaned["entries"])
            return _strip_invisible(cleaned)
        if isinstance(payload, str):
            lines = payload.splitlines()[-MAX_BUFFER_ENTRIES:]
            return tools_web.strip_invisible_unicode("\n".join(lines))
    return _strip_invisible(payload)


def cap_text(text: str, limit: int = MAX_BROWSER_OUTPUT_CHARS) -> str:
    """Cap output strictly to `limit` characters."""
    if len(text) <= limit:
        return text
    suffix = "\n... [truncated]"
    if limit <= len(suffix):
        return text[:limit]
    return text[: limit - len(suffix)].rstrip() + suffix


def _payload_origin(payload: Any, fallback: str | None) -> str | None:
    if isinstance(payload, Mapping):
        for key in ("url", "origin"):
            val = payload.get(key)
            if isinstance(val, str) and (found := origin_of_url(val)):
                return found
    return origin_of_url(fallback)


def format_browser_result(
    tool_name: str,
    payload: Any,
    *,
    origin: str | None,
    project_ports: Collection[int],
    scrub: Callable[[str], str] | None = None,
    limit: int = MAX_BROWSER_OUTPUT_CHARS,
) -> tuple[str, str | None]:
    """Return `(formatted_text, taint_source)` capped at `limit` chars."""
    sanitized = sanitize_browser_payload(tool_name, payload)
    if isinstance(sanitized, str):
        text = sanitized
    elif sanitized is None:
        text = ""
    else:
        text = json.dumps(sanitized, ensure_ascii=False)
    if scrub is not None and text:
        text = scrub(text)
    if tool_name == BROWSER_NETWORK_TOOL_NAME:
        text = "\n".join(line for line in text.splitlines() if not _HEADER_LINE_RE.match(line))
    text = tools_web.strip_invisible_unicode(text)

    payload_origin = _payload_origin(sanitized, None)
    fallback_origin = origin_of_url(origin)
    payload_taint = (
        external_taint_source(payload_origin, project_ports)
        if tool_name in BROWSER_TOOL_NAMES
        else None
    )
    fallback_taint = (
        external_taint_source(fallback_origin, project_ports)
        if tool_name in BROWSER_TOOL_NAMES
        else None
    )
    if payload_taint is not None:
        effective_origin, taint_source = payload_origin, payload_taint
    elif fallback_taint is not None:
        effective_origin, taint_source = fallback_origin, fallback_taint
    elif tool_name in BROWSER_TOOL_NAMES and payload_origin is None and fallback_origin is None:
        effective_origin, taint_source = None, "browser:unknown"
    else:
        effective_origin, taint_source = payload_origin or fallback_origin, None
    if taint_source is not None:
        host = host_of_origin(effective_origin) or "unknown"
        return tools_web.wrap_external_content(text, host, limit=limit), taint_source
    return cap_text(text, limit), None


@dataclass
class _PendingCommand:
    future: asyncio.Future[tuple[bool, Any]]
    tool: str
    origin: str | None
    socket: Any


def _is_mac_socket(ws: Any) -> bool:
    scope = getattr(ws, "scope", None)
    if not isinstance(scope, Mapping):
        return False
    return "phone" not in scope and "guest" not in scope


async def _default_send(ws: Any, event: dict[str, Any]) -> None:
    await ws.send_json(event)


class BrowserCommandHub:
    """In-memory per-session Mac-only RPC router for `browser_command` WebSocket events."""

    def __init__(self, *, timeout_seconds: float = RPC_TIMEOUT_SECONDS) -> None:
        self.timeout_seconds = timeout_seconds
        self._mac_sockets: dict[str, list[Any]] = {}
        self._pending: dict[str, dict[str, _PendingCommand]] = {}
        self._cancel_epoch: dict[str, int] = {}
        self._drivers: dict[str, Any] = {}

    def driver(self, session_id: str) -> Any:
        return self._drivers.get(session_id)

    async def verify(self, session_id: str, ws: Any) -> None:
        # Only the app with the in-memory launch secret can answer via /browser/result.
        try:
            ok, data = await self.send(session_id, "preview_context", {}, socket=ws)
        except BrowserCommandError:
            return
        if (ok and isinstance(data, dict) and data.get("mode") in ("app", "simulator")
                and ws in self._mac_sockets.get(session_id, ())):
            self._drivers[session_id] = ws

    def attach(self, session_id: str, ws: Any) -> bool:
        """Register an attached Mac Preview socket. Phone and guest sockets are rejected."""
        if not _is_mac_socket(ws):
            return False
        sockets = self._mac_sockets.setdefault(session_id, [])
        if ws not in sockets:
            sockets.append(ws)
        return True

    def detach(self, session_id: str, ws: Any | None = None) -> int:
        """Detach a Mac Preview socket (or all sockets for `session_id`) and cancel its pending RPCs."""
        if ws is None or self.driver(session_id) is ws:
            self._drivers.pop(session_id, None)
        if ws is None:
            self._mac_sockets.pop(session_id, None)
            return self.cancel_session(session_id)
        sockets = self._mac_sockets.get(session_id)
        if sockets is not None:
            self._mac_sockets[session_id] = [item for item in sockets if item is not ws]
            if not self._mac_sockets[session_id]:
                self._mac_sockets.pop(session_id, None)
        pending = self._pending.get(session_id)
        if not pending:
            return 0
        no_views_left = not self.has_mac_view(session_id)
        cancelled = 0
        for request_id, entry in list(pending.items()):
            if entry.socket is ws or no_views_left:
                pending.pop(request_id, None)
                if not entry.future.done():
                    entry.future.set_exception(BrowserUnavailableError(words.OPEN_MAC_VIEW))
                    cancelled += 1
        if not pending:
            self._pending.pop(session_id, None)
        return cancelled

    def disconnect(self, session_id: str, ws: Any) -> int:
        """Alias for `detach` when a WebSocket disconnects."""
        return self.detach(session_id, ws)

    def cancel_session(self, session_id: str, reason: str = words.OPEN_MAC_VIEW) -> int:
        """Cancel all pending RPC futures for `session_id` (run stop, detach, or delete)."""
        self._cancel_epoch[session_id] = self._cancel_epoch.get(session_id, 0) + 1
        pending = self._pending.pop(session_id, None)
        if not pending:
            return 0
        cancelled = 0
        for entry in pending.values():
            if not entry.future.done():
                entry.future.set_exception(BrowserUnavailableError(reason))
                cancelled += 1
        return cancelled

    def close(self) -> int:
        """Cancel all pending RPC futures and clear all attached sockets."""
        total = 0
        for session_id in list(self._pending):
            total += self.cancel_session(session_id)
        self._drivers.clear()
        self._mac_sockets.clear()
        return total

    def has_mac_view(self, session_id: str) -> bool:
        """Whether at least one non-phone, non-guest Mac Preview socket is attached."""
        sockets = self._mac_sockets.get(session_id)
        return bool(sockets and any(_is_mac_socket(ws) for ws in sockets))

    def has_pending(self, session_id: str, request_id: str | None = None) -> bool:
        pending = self._pending.get(session_id)
        if not pending:
            return False
        if request_id is None:
            return True
        return request_id in pending

    def resolve(self, session_id: str, request_id: str, *, ok: bool, payload: Any) -> bool:
        """Resolve a pending RPC strictly belonging to `session_id`."""
        pending = self._pending.get(session_id)
        if not pending:
            return False
        entry = pending.pop(request_id, None)
        if not pending:
            self._pending.pop(session_id, None)
        if entry is None or entry.future.done():
            return False
        entry.future.set_result((bool(ok), payload))
        return True

    async def send(
        self,
        session_id: str,
        tool: str,
        args: Mapping[str, Any],
        *,
        origin: str | None = None,
        timeout: float | None = None,
        socket: Any = None,
        send_fn: Callable[[Any, dict[str, Any]], Awaitable[None]] | None = None,
    ) -> tuple[bool, Any]:
        """Send `browser_command` to one attached Mac Preview socket and await its result."""
        candidates = [ws for ws in self._mac_sockets.get(session_id, ()) if _is_mac_socket(ws) and (socket is None or socket is ws)]
        if not candidates:
            raise BrowserUnavailableError(words.OPEN_MAC_VIEW)
        sender = send_fn or _default_send
        request_id = f"br_{uuid.uuid4().hex[:12]}"
        event: dict[str, Any] = {
            "type": "browser_command",
            "request_id": request_id,
            "tool": tool,
            "args": dict(args),
            "origin": origin,
        }
        wait_seconds = self.timeout_seconds if timeout is None else timeout
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_seconds
        start_epoch = self._cancel_epoch.get(session_id, 0)
        future: asyncio.Future[tuple[bool, Any]] | None = None
        target_ws: Any = None
        timed_out_send = False
        for ws in reversed(candidates):
            if self._cancel_epoch.get(session_id, 0) != start_epoch:
                break
            if ws not in self._mac_sockets.get(session_id, ()):
                continue
            remaining = deadline - loop.time()
            if remaining <= 0:
                timed_out_send = True
                break
            attempt_future: asyncio.Future[tuple[bool, Any]] = loop.create_future()
            # Register before awaiting send so an immediate reply resolves cleanly.
            self._pending.setdefault(session_id, {})[request_id] = _PendingCommand(
                future=attempt_future,
                tool=tool,
                origin=origin,
                socket=ws,
            )
            send_ok = False
            try:
                await asyncio.wait_for(sender(ws, event), timeout=remaining)
                send_ok = True
                target_ws = ws
                future = attempt_future
                break
            except TimeoutError:
                timed_out_send = True
                self.detach(session_id, ws)
                if deadline - loop.time() <= 0:
                    break
            except Exception:
                self.detach(session_id, ws)
            finally:
                if not send_ok:
                    pending = self._pending.get(session_id)
                    if (
                        pending is not None
                        and pending.get(request_id) is not None
                        and pending[request_id].future is attempt_future
                    ):
                        pending.pop(request_id, None)
                        if not pending:
                            self._pending.pop(session_id, None)
                    if attempt_future.done() and not attempt_future.cancelled():
                        # Retrieve any concurrent detach exception so asyncio does not log it.
                        attempt_future.exception()
        if target_ws is None or future is None:
            if timed_out_send:
                raise BrowserTimeoutError(words.BROWSER_TIMED_OUT)
            raise BrowserUnavailableError(words.OPEN_MAC_VIEW)

        try:
            if future.done():
                return future.result()
            return await asyncio.wait_for(future, timeout=max(0.0, deadline - loop.time()))
        except TimeoutError as exc:
            raise BrowserTimeoutError(words.BROWSER_TIMED_OUT) from exc
        finally:
            pending = self._pending.get(session_id)
            if pending is not None:
                pending.pop(request_id, None)
                if not pending:
                    self._pending.pop(session_id, None)


browser_commands = BrowserCommandHub()
simulator_commands = browser_commands


def resolve_command(session_id: str, request_id: str, *, ok: bool, payload: Any) -> bool:
    """Resolve a pending request on the shared preview RPC hub."""
    return browser_commands.resolve(session_id, request_id, ok=ok, payload=payload)


class PreviewToolRunner:
    """Executes browser and simulator tools with mode, taint, sign-in, and origin enforcement."""

    def __init__(
        self,
        *,
        commands: BrowserCommandHub,
        project_ports: Callable[[str], Awaitable[list[int]]],
        allowed_origins: Callable[[str], list[str]],
        tainted_by: Callable[[str], list[str]],
        add_taint: Callable[[str, str], Awaitable[Any]],
        is_sign_in_active: Callable[[str], Awaitable[bool]],
        agent_mode: Callable[[str], Awaitable[str]],
        current_origin: Callable[[str], str | None] | None = None,
        simulator_service: SimulatorService | None = None,
        simulator_udid: Callable[[str], str | None] | None = None,
        request_approval: Callable[[str, str, dict[str, Any], PreviewToolPolicy], Awaitable[str]]
        | None = None,
        allow_origin: Callable[[str, str], Awaitable[Any]] | None = None,
        scrub: Callable[[str, str], str] | None = None,
    ) -> None:
        self._commands = commands
        self._project_ports = project_ports
        self._allowed_origins = allowed_origins
        self._tainted_by = tainted_by
        self._add_taint = add_taint
        self._is_sign_in_active = is_sign_in_active
        self._agent_mode = agent_mode
        self._current_origin = current_origin
        self._simulator_service = simulator_service
        self._simulator_udid = simulator_udid
        self._request_approval = request_approval
        self._allow_origin = allow_origin
        self._scrub = scrub

    def _scrub_text(self, session_id: str, text: str) -> str:
        if self._scrub is None or not text:
            return text
        return self._scrub(session_id, text)

    async def _sign_in_active(self, session_id: str) -> bool:
        try:
            return bool(await self._is_sign_in_active(session_id))
        except Exception:
            # Fail closed so an unread sign-in guard never exposes signed-in pages.
            return True

    async def execute(
        self,
        session_id: str,
        tool_name: str,
        raw_arguments: dict[str, Any],
        *,
        target_info: Mapping[str, Any] | None = None,
        socket: Any = None,
        page: str | None = None,
        send_fn: Callable[[Any, dict[str, Any]], Awaitable[None]] | None = None,
    ) -> tuple[str, bool]:
        try:
            arguments = validate_preview_tool_arguments(tool_name, raw_arguments)
        except ValueError as exc:
            return self._scrub_text(session_id, str(exc)), True

        mode = await self._agent_mode(session_id)
        ports = await self._project_ports(session_id)
        allowed = self._allowed_origins(session_id)
        tainted = self._tainted_by(session_id)
        cur_origin = self._current_origin(session_id) if self._current_origin is not None else None
        sign_in_active = (
            await self._sign_in_active(session_id) if tool_name in SIGN_IN_GATED_TOOL_NAMES else False
        )
        policy = evaluate_preview_tool_policy(
            tool_name,
            arguments,
            agent_mode=mode,
            project_ports=ports,
            allowed_origins=allowed,
            current_origin=cur_origin,
            tainted_by=tainted,
            sign_in_active=sign_in_active,
            target_info=target_info,
        )
        if not policy.allowed:
            return policy.block_reason or words.PREVIEW_READ_ONLY, True

        start_tainted = bool(tainted)
        if policy.needs_approval:
            if self._request_approval is None:
                return self._scrub_text(session_id, policy.summary), True
            decision = await self._request_approval(session_id, tool_name, arguments, policy)
            if decision not in ("approve", "allow_site"):
                return "Rejected by user.", True

            fresh_mode = await self._agent_mode(session_id)
            fresh_ports = await self._project_ports(session_id)
            fresh_tainted = self._tainted_by(session_id)
            fresh_sign_in_active = (
                await self._sign_in_active(session_id)
                if tool_name in SIGN_IN_GATED_TOOL_NAMES
                else False
            )
            if fresh_mode in ("ask", "plan") and (
                tool_name in PREVIEW_INPUT_TOOL_NAMES
                or (
                    tool_name == BROWSER_LOOK_TOOL_NAME
                    and (policy.origin is None or not is_project_origin(policy.origin, fresh_ports))
                )
            ):
                return (
                    words.EXTERNAL_PREVIEW_READ_ONLY
                    if tool_name == BROWSER_LOOK_TOOL_NAME
                    else words.PREVIEW_READ_ONLY
                ), True
            if not start_tainted and fresh_tainted:
                return "Blocked: this session read outside content before this step ran.", True
            if not sign_in_active and fresh_sign_in_active:
                return "Blocked: Preview sign-in became active before this step ran.", True
            if decision == "allow_site":
                if fresh_mode in ("ask", "plan"):
                    return (
                        words.EXTERNAL_PREVIEW_READ_ONLY
                        if tool_name == BROWSER_LOOK_TOOL_NAME
                        else words.PREVIEW_READ_ONLY
                    ), True
                if not policy.may_allow_site or not policy.origin:
                    return words.NOT_OFFERED, True
                if fresh_tainted or fresh_sign_in_active:
                    return words.NOT_OFFERED, True
                if self._allow_origin is not None and not is_project_origin(policy.origin, fresh_ports):
                    await self._allow_origin(session_id, policy.origin)
            ports = fresh_ports

        if tool_name in (SIMULATOR_TAP_TOOL_NAME, SIMULATOR_TYPE_TOOL_NAME):
            udid = self._simulator_udid(session_id) if self._simulator_udid is not None else None
            if self._simulator_service is not None and udid:
                try:
                    if tool_name == SIMULATOR_TAP_TOOL_NAME:
                        await self._simulator_service.tap(udid, arguments["x"], arguments["y"])
                        return cap_text(f"Tapped simulator at ({arguments['x']:.2f}, {arguments['y']:.2f})."), False
                    await self._simulator_service.type_text(udid, arguments["text"])
                    return cap_text("Typed text into simulator."), False
                except Exception as exc:
                    return self._scrub_text(session_id, cap_text(str(exc))), True

        if socket is not None:
            arguments = dict(arguments)
            if tool_name in SIMULATOR_TOOL_NAMES and self._simulator_udid:
                arguments["udid"] = self._simulator_udid(session_id)
            if tool_name == BROWSER_LOOK_TOOL_NAME and policy.origin and policy.origin.startswith("https://"):
                arguments["approvedVisit"] = True
            if page:
                arguments["page"] = page
        try:
            ok, payload = await self._commands.send(
                session_id,
                tool_name,
                arguments,
                origin=policy.origin,
                socket=socket,
                send_fn=send_fn,
            )
        except BrowserCommandError as exc:
            return self._scrub_text(session_id, str(exc)), True

        text, payload_taint = format_browser_result(
            tool_name,
            payload,
            origin=policy.origin,
            project_ports=ports,
            scrub=lambda s: self._scrub_text(session_id, s),
        )
        taint_to_record = payload_taint or policy.taint_source
        if taint_to_record is not None:
            await self._add_taint(session_id, taint_to_record)
        return text, not ok
