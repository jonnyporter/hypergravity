"""Validation and normalization for custom OpenAI or Anthropic endpoint base URLs."""

from __future__ import annotations

import ipaddress
from urllib.parse import unquote, urlsplit

from .. import words

_MAX_URL_LENGTH = 2048


class EndpointURLError(ValueError):
    """Raised when a custom endpoint address is rejected. Never contains the raw input."""


def _is_loopback(hostname: str) -> bool:
    if hostname == "localhost":
        return True
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return False
    if address.is_loopback:
        return True
    # Treat IPv4-mapped IPv6 loopback (`::ffff:127.0.0.1`) the same as IPv4 loopback.
    return (
        isinstance(address, ipaddress.IPv6Address)
        and address.ipv4_mapped is not None
        and address.ipv4_mapped.is_loopback
    )


def validate_endpoint_url(raw: object) -> str:
    """Validate and normalize a custom endpoint base URL.

    Allows path prefixes such as `/api/v1`, requires `https://` unless the host is loopback,
    rejects credentials, queries, and fragments without echoing `raw` or retaining parser
    exceptions in `__context__`, and strips trailing slashes and trailing `/v1` segments so
    callers never produce `/v1/v1/`.
    """
    if not isinstance(raw, str):
        raise EndpointURLError(words.ENDPOINT_INVALID_URL)
    stripped = raw.strip()
    if not stripped or len(stripped) > _MAX_URL_LENGTH:
        raise EndpointURLError(words.ENDPOINT_INVALID_URL)
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in stripped) or "\\" in stripped:
        raise EndpointURLError(words.ENDPOINT_INVALID_URL)
    if stripped.startswith("//"):
        raise EndpointURLError(words.ENDPOINT_INVALID_URL)

    candidate = stripped if "://" in stripped else f"https://{stripped}"
    parsed = None
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        pass
    # Raise outside except blocks so Python does not attach raw-bearing ValueErrors to __context__.
    if parsed is None:
        raise EndpointURLError(words.ENDPOINT_INVALID_URL)

    scheme = parsed.scheme.lower()
    if scheme not in ("https", "http"):
        raise EndpointURLError(words.ENDPOINT_UNSUPPORTED_SCHEME)
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise EndpointURLError(words.ENDPOINT_NO_CREDENTIALS)
    # Catch bare trailing `?` and `#`, which urlsplit reports as empty strings.
    if parsed.query or parsed.fragment or "?" in stripped or "#" in stripped:
        raise EndpointURLError(words.ENDPOINT_NO_QUERY_OR_FRAGMENT)

    decoded_netloc = unquote(parsed.netloc)
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in decoded_netloc) or any(
        ch in ("\\", "/", "?", "#", "@") for ch in decoded_netloc
    ):
        raise EndpointURLError(words.ENDPOINT_INVALID_URL)

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise EndpointURLError(words.ENDPOINT_NO_HOST)
    if parsed.netloc.startswith("["):
        # Reject zone IDs (both raw `%` and encoded `%25`) and validate strict IPv6 syntax.
        if "%" in hostname:
            raise EndpointURLError(words.ENDPOINT_INVALID_URL)
        valid_ipv6 = False
        try:
            ipaddress.IPv6Address(hostname)
            valid_ipv6 = True
        except ValueError:
            pass
        if not valid_ipv6:
            raise EndpointURLError(words.ENDPOINT_INVALID_URL)

    port: int | None = None
    port_ok = False
    try:
        port = parsed.port
        port_ok = True
    except ValueError:
        pass
    if not port_ok or (port is not None and not (1 <= port <= 65535)):
        raise EndpointURLError(words.ENDPOINT_INVALID_PORT)

    if scheme == "http" and not _is_loopback(hostname):
        raise EndpointURLError(words.ENDPOINT_NEEDS_HTTPS)

    decoded_path = unquote(parsed.path)
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in decoded_path) or "\\" in decoded_path:
        raise EndpointURLError(words.ENDPOINT_INVALID_URL)
    if "?" in decoded_path or "#" in decoded_path:
        raise EndpointURLError(words.ENDPOINT_NO_QUERY_OR_FRAGMENT)
    if any(part in (".", "..") for part in decoded_path.split("/")):
        raise EndpointURLError(words.ENDPOINT_NO_RELATIVE_PATH)

    path = parsed.path.rstrip("/")
    while path.endswith("/v1"):
        path = path[:-3].rstrip("/")

    host_part = f"[{hostname}]" if ":" in hostname else hostname
    default_port = 443 if scheme == "https" else 80
    port_part = f":{port}" if port is not None and port != default_port else ""
    return f"{scheme}://{host_part}{port_part}{path}"


def endpoint_api_url(base_url: str, path: str) -> str:
    """Append a `/v1/...` API path without duplicating `/v1`."""
    base = validate_endpoint_url(base_url)
    if not isinstance(path, str) or not path:
        raise EndpointURLError(words.ENDPOINT_INVALID_URL)
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in path) or "\\" in path:
        raise EndpointURLError(words.ENDPOINT_INVALID_URL)
    if "://" in path:
        raise EndpointURLError(words.ENDPOINT_INVALID_URL)
    suffix = path if path.startswith("/") else f"/{path}"
    decoded = unquote(suffix)
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in decoded) or "\\" in decoded:
        raise EndpointURLError(words.ENDPOINT_INVALID_URL)
    if "?" in decoded or "#" in decoded:
        raise EndpointURLError(words.ENDPOINT_NO_QUERY_OR_FRAGMENT)
    if any(part in (".", "..") for part in decoded.split("/")):
        raise EndpointURLError(words.ENDPOINT_NO_RELATIVE_PATH)
    if not suffix.startswith("/v1/") or suffix == "/v1/":
        raise EndpointURLError(words.ENDPOINT_INVALID_URL)
    return f"{base}{suffix}"
