"""Pin normalization, scrubbing, serialization, and exact origin validation."""

from __future__ import annotations

import base64
import binascii
import ipaddress
import json
import re
import unicodedata
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import urlparse

from pydantic import ValidationError

from ..models import MAX_PREVIEW_PINS, PreviewPin

SCRUBBED_PIN_FIELDS: tuple[str, ...] = ("id", "label", "role", "text", "selector", "source_file")
_IMAGE_DATA_URL_RE = re.compile(
    r"^data:image/(png|jpeg|webp|gif);base64,([A-Za-z0-9+/]+={0,2})$",
    re.IGNORECASE,
)


def _is_valid_image_data_url(value: str) -> bool:
    header, sep, payload = value.partition(",")
    if not sep:
        return False
    compact_payload = payload.replace("\r", "").replace("\n", "")
    match = _IMAGE_DATA_URL_RE.fullmatch(f"{header},{compact_payload}")
    if match is None:
        return False
    kind = match.group(1).lower()
    try:
        decoded = base64.b64decode(match.group(2), validate=True)
    except (ValueError, binascii.Error):
        return False
    if kind == "png":
        return decoded.startswith(b"\x89PNG\r\n\x1a\n")
    if kind == "jpeg":
        return decoded.startswith(b"\xff\xd8\xff")
    if kind == "webp":
        return len(decoded) >= 12 and decoded[:4] == b"RIFF" and decoded[8:12] == b"WEBP"
    if kind == "gif":
        return decoded[:6] in (b"GIF87a", b"GIF89a")
    return False


def normalize_pins(
    pins: Sequence[PreviewPin | dict[str, Any]] | None,
    *,
    limit: int = MAX_PREVIEW_PINS,
) -> list[PreviewPin]:
    """Validate preview pins and cap the list at `limit` items."""
    if not pins or limit <= 0:
        return []
    out: list[PreviewPin] = []
    for raw in pins:
        pin = raw if isinstance(raw, PreviewPin) else PreviewPin.model_validate(raw)
        out.append(pin)
        if len(out) >= limit:
            break
    return out


def scrub_pin(pin: PreviewPin, scrub: Callable[[str], str]) -> PreviewPin:
    """Scrub text fields and any non-image payload placed in `image_data_url`."""
    updates: dict[str, Any] = {}
    for field_name in SCRUBBED_PIN_FIELDS:
        value = getattr(pin, field_name)
        if isinstance(value, str) and value:
            cleaned = scrub(value)
            if cleaned != value:
                updates[field_name] = cleaned
    image = pin.image_data_url
    if isinstance(image, str) and image and not _is_valid_image_data_url(image):
        cleaned_image = scrub(image)
        if cleaned_image != image:
            updates["image_data_url"] = cleaned_image
    return pin.model_copy(update=updates) if updates else pin


def scrub_pins(
    pins: Sequence[PreviewPin | dict[str, Any]] | None,
    scrub: Callable[[str], str],
    *,
    limit: int = MAX_PREVIEW_PINS,
) -> list[PreviewPin]:
    """Validate, cap, and scrub preview pins."""
    return [scrub_pin(pin, scrub) for pin in normalize_pins(pins, limit=limit)]


def encode_pins(
    pins: Sequence[PreviewPin | dict[str, Any]] | None,
    *,
    scrub: Callable[[str], str] | None = None,
    limit: int = MAX_PREVIEW_PINS,
) -> str | None:
    """Serialize pins for `messages.pins_json`, returning None when empty."""
    items = (
        scrub_pins(pins, scrub, limit=limit)
        if scrub is not None
        else normalize_pins(pins, limit=limit)
    )
    if not items:
        return None
    return json.dumps([pin.model_dump() for pin in items])


def decode_pins(raw: str | None, *, limit: int = MAX_PREVIEW_PINS) -> list[PreviewPin]:
    """Deserialize `messages.pins_json`, skipping invalid or newer-schema entries."""
    if not raw or limit <= 0:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    out: list[PreviewPin] = []
    for item in parsed:
        try:
            pin = item if isinstance(item, PreviewPin) else PreviewPin.model_validate(item)
        except ValidationError:
            continue
        out.append(pin)
        if len(out) >= limit:
            break
    return out


def merge_pins_json(
    existing_raw: str | None,
    pins: Sequence[PreviewPin | dict[str, Any]] | None,
    *,
    scrub: Callable[[str], str] | None = None,
    limit: int = MAX_PREVIEW_PINS,
) -> str | None:
    """Update valid pins while keeping unrecognized newer-schema entries from `existing_raw`."""
    items = (
        scrub_pins(pins, scrub, limit=limit)
        if scrub is not None
        else normalize_pins(pins, limit=limit)
    )
    new_dicts = [pin.model_dump() for pin in items]
    if not existing_raw:
        return json.dumps(new_dicts) if new_dicts else None
    try:
        parsed = json.loads(existing_raw)
    except ValueError:
        return json.dumps(new_dicts) if new_dicts else None
    if not isinstance(parsed, list):
        return json.dumps(new_dicts) if new_dicts else None

    merged: list[Any] = []
    next_idx = 0
    for entry in parsed:
        try:
            entry if isinstance(entry, PreviewPin) else PreviewPin.model_validate(entry)
        except ValidationError:
            merged.append(entry)
            continue
        if next_idx < len(new_dicts):
            merged.append(new_dicts[next_idx])
            next_idx += 1
    merged.extend(new_dicts[next_idx:])
    return json.dumps(merged) if merged else None


def _has_bad_origin_char(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if code <= 0x20 or code == 0x7F:
            return True
        if unicodedata.category(ch)[0] in ("C", "Z"):
            return True
    return False


def normalize_origin(raw: str) -> str | None:
    """Return canonical `scheme://host[:port]` for an exact http or https origin, or None."""
    if not isinstance(raw, str):
        return None
    text = raw.strip(" ")
    if not text or "*" in text or "\\" in text or "%" in text:
        return None
    if "?" in text or "#" in text or ";" in text or _has_bad_origin_char(text):
        return None
    try:
        parsed = urlparse(text)
        port = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return None
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment or parsed.params:
        return None
    host = (parsed.hostname or "").lower()
    if not host or "*" in host or "\\" in host or "%" in host or _has_bad_origin_char(host):
        return None
    if "[" in parsed.netloc or "]" in parsed.netloc:
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            return None
    if port is not None and not (1 <= port <= 65535):
        return None
    host_part = f"[{host}]" if ":" in host else host
    default_port = 443 if scheme == "https" else 80
    if port is not None and port != default_port:
        return f"{scheme}://{host_part}:{port}"
    return f"{scheme}://{host_part}"


def add_allowed_origin(origins: Sequence[str], raw_origin: str) -> list[str]:
    """Normalize existing entries, drop invalid ones, and append a validated origin."""
    normalized = normalize_origin(raw_origin)
    if normalized is None:
        raise ValueError(f"Invalid origin: {raw_origin!r}")
    out: list[str] = []
    for item in origins:
        canon = normalize_origin(item)
        if canon is not None and canon not in out:
            out.append(canon)
    if normalized not in out:
        out.append(normalized)
    return out
