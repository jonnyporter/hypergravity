"""Outbound SSRF guard, redirect auth stripping, web fetch, and web search."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import re
import socket
import unicodedata
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from .config import TAILSCALE_CGNAT
from .platform.names import here

USER_AGENT = "Hypergravity/2.0"
DUCKDUCKGO_LITE_URL = "https://lite.duckduckgo.com/lite/"
DEFAULT_TIMEOUT_SECONDS = 15.0
MAX_FETCH_BYTES = 1024 * 1024
MAX_OUTPUT_CHARS = 16384  # Matches tools.MAX_OUTPUT_CHARS without importing tools.
MAX_REDIRECTS = 5
MAX_SEARCH_RESULTS = 10

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_BLOCKED_SEARCH_STATUSES = frozenset({202, 403, 429, 503})
_DEFAULT_AUTH_HEADERS = frozenset({
    "authorization",
    "proxy-authorization",
    "cookie",
    "x-api-key",
    "api-key",
    "x-auth-token",
})
_RAW_SKIP_TAGS = frozenset({
    "script", "style", "iframe", "noscript", "title", "textarea", "xmp", "noembed", "noframes",
})
_SKIP_TAGS = _RAW_SKIP_TAGS | {"head", "template", "svg", "math", "object", "embed", "canvas"}
_NAT64_WELL_KNOWN = ipaddress.IPv6Network("64:ff9b::/96")
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr",
})
_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt", "fieldset", "figcaption",
    "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav",
    "ol", "p", "pre", "section", "table", "tbody", "tfoot", "thead", "tr", "ul",
})
_TEXT_MIME_TYPES = frozenset({"application/xhtml+xml", "application/xml", "application/json", "application/javascript"})

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f\s]")
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_ZERO_SIZE_RE = re.compile(r"(?:0+(?:\.0+)?|\.0+)(?:px|pt|em|rem|ex|ch|vw|vh|%)?")
_TRANSPARENT_RE = re.compile(r"(?:rgba|hsla)\([^)]*,\s*(?:0+(?:\.0+)?|\.0+)\s*\)")
_CHARSET_RE = re.compile(r'charset\s*=\s*"?([A-Za-z0-9._-]+)"?', re.I)
_HTML_SNIFF_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)", re.I)
_EXTERNAL_TAG_RE = re.compile(r"<(\s*/?\s*external_content\b)", re.I)
_DDG_CHALLENGE_RE = re.compile(
    r"anomaly-modal|cc=botnet|bots use duckduckgo|select all squares|unusual traffic|"
    r"please complete the following challenge|id=[\"']challenge-form[\"']",
    re.I,
)
_EXTRA_HIDDEN_CHARS = frozenset({"\u034f", "\u115f", "\u1160", "\u3164", "\uffa0"})

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str, int], Awaitable[list[str]]]


class WebError(ValueError):
    """Raised when a web fetch or search cannot safely complete."""


class UnsafeURLError(WebError):
    """Raised when a URL fails scheme, domain, DNS, SSRF, or redirect checks."""


@dataclass(frozen=True)
class ValidatedURL:
    url: str
    scheme: str
    host: str
    port: int
    resolved_ips: tuple[str, ...]
    host_header: str
    pinned_url: str
    sni_hostname: str | None


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str


@dataclass(frozen=True)
class WebResult:
    content: str
    source: str
    url: str
    truncated: bool = False


def _idna_host(host: str) -> str:
    cleaned = strip_invisible_unicode(host).strip().lower().rstrip(".")
    if not cleaned:
        return ""
    if cleaned.isascii():
        return cleaned
    return cleaned.encode("idna").decode("ascii").lower().rstrip(".")


def _norm_host(host: str) -> str:
    try:
        return _idna_host(host)
    except UnicodeError:
        return ""


def _format_host(host: str, port: int, scheme: str) -> str:
    display = f"[{host}]" if ":" in host else host
    default_port = 443 if scheme == "https" else 80
    return f"{display}:{port}" if port != default_port else display


def _parse_ip(value: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def _is_loopback_name(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    parsed = _parse_ip(host)
    return parsed is not None and parsed.is_loopback


def _check_ip(ip_text: str, host: str, *, allow_loopback: bool) -> None:
    if "%" in ip_text:
        raise UnsafeURLError("Links to local network addresses aren’t allowed.")
    ip = _parse_ip(ip_text)
    if ip is None:
        raise UnsafeURLError("Couldn’t read the destination IP address.")
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64_WELL_KNOWN:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        elif ip.sixtofour is not None or ip.teredo is not None:
            raise UnsafeURLError("That address isn’t allowed.")
    if ip.is_unspecified:
        raise UnsafeURLError("That address isn’t allowed.")
    if ip.is_loopback:
        # Only explicit loopback literals and localhost may reach loopback, blocking DNS rebinding.
        if allow_loopback and _is_loopback_name(host):
            return
        raise UnsafeURLError(here("Requests to this Mac aren’t allowed here."))
    in_cgnat = isinstance(ip, ipaddress.IPv4Address) and ip in TAILSCALE_CGNAT
    if in_cgnat or not ip.is_global or ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_reserved:
        raise UnsafeURLError("Requests to private or local network addresses aren’t allowed.")


async def _default_resolve(host: str, port: int) -> list[str]:
    def _lookup() -> list[str]:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        return list(dict.fromkeys(str(info[4][0]) for info in infos))

    return await asyncio.to_thread(_lookup)


def origin_of(url: str) -> tuple[str, str, int] | None:
    """Return canonical (scheme, host, port) matching StrictRedirectDelegate, or None."""
    try:
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https") or not parts.hostname:
            return None
        host = _norm_host(parts.hostname)
        if not host:
            return None
        port = parts.port if parts.port is not None else (443 if scheme == "https" else 80)
    except ValueError:
        return None
    return (scheme, host, port)


def same_origin(url_a: str, url_b: str) -> bool:
    """Return True only when scheme, normalized host, and effective port match."""
    left, right = origin_of(url_a), origin_of(url_b)
    return left is not None and left == right


def strip_auth_headers(headers: Mapping[str, str], sensitive_headers: Iterable[str] = ()) -> dict[str, str]:
    """Return headers without authorization, cookie, API key, or caller-specified secrets."""
    blocked = _DEFAULT_AUTH_HEADERS | {name.strip().lower() for name in sensitive_headers if name.strip()}
    return {key: val for key, val in headers.items() if key.lower() not in blocked}


def domain_allowed(
    host: str,
    allowed_domains: Sequence[str] = (),
    blocked_domains: Sequence[str] = (),
) -> bool:
    """Check a normalized hostname against block and allow rules (block takes precedence)."""
    target = _norm_host(host)
    if not target:
        return False

    def _matches(rule: str) -> bool:
        norm = _norm_host(rule.strip().lower().lstrip("*.")).lstrip("*.")
        return bool(norm) and (target == norm or target.endswith(f".{norm}"))

    if any(_matches(rule) for rule in blocked_domains):
        return False
    cleaned_allowed = [rule for rule in allowed_domains if _norm_host(rule.strip().lower().lstrip("*.")).lstrip("*.")]
    return not cleaned_allowed or any(_matches(rule) for rule in cleaned_allowed)


async def validate_outbound_url(
    url: str,
    *,
    allow_loopback: bool = False,
    require_https: bool = False,
    allowed_domains: Sequence[str] = (),
    blocked_domains: Sequence[str] = (),
    resolver: Resolver | None = None,
) -> ValidatedURL:
    """Validate scheme, domain rules, and DNS once before connect, returning a pinned target."""
    if not isinstance(url, str) or not url or _CONTROL_RE.search(url):
        raise UnsafeURLError("That web address isn’t valid.")
    try:
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        raw_host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise UnsafeURLError("That web address isn’t valid.") from exc
    if scheme not in ("http", "https") or not raw_host:
        raise UnsafeURLError("Only http and https web addresses are allowed.")
    if parts.username is not None or parts.password is not None:
        raise UnsafeURLError("Web addresses can’t include sign-in credentials.")
    if "%" in raw_host or raw_host != strip_invisible_unicode(raw_host):
        raise UnsafeURLError("That web address isn’t valid.")
    try:
        host = _idna_host(raw_host)
    except UnicodeError as exc:
        raise UnsafeURLError("That web address isn’t valid.") from exc
    if not host or host == "local" or host.endswith(".local"):
        raise UnsafeURLError("Local network (.local) addresses aren’t allowed.")
    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    if not (1 <= effective_port <= 65535):
        raise UnsafeURLError("That web address has an invalid port.")
    if require_https and scheme != "https" and not (allow_loopback and _is_loopback_name(host)):
        raise UnsafeURLError("Only https addresses are allowed.")
    if not domain_allowed(host, allowed_domains, blocked_domains):
        raise UnsafeURLError(f"Access to {host} isn’t allowed by your web settings.")

    literal = _parse_ip(host)
    if literal is not None:
        ips = [str(literal)]
    else:
        lookup = resolver or _default_resolve
        try:
            ips = list(dict.fromkeys(await lookup(host, effective_port)))
        except OSError as exc:
            raise UnsafeURLError(f"Couldn’t look up {host}.") from exc
        if not ips:
            raise UnsafeURLError(f"Couldn’t look up {host}.")
    for ip_text in ips:
        _check_ip(ip_text, host, allow_loopback=allow_loopback)
    if require_https and scheme != "https":
        if not (allow_loopback and _is_loopback_name(host) and all(
            (parsed := _parse_ip(ip_text)) is not None and (
                parsed.ipv4_mapped if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None else parsed
            ).is_loopback
            for ip_text in ips
        )):
            raise UnsafeURLError("Only https addresses are allowed.")

    host_header = _format_host(host, effective_port, scheme)
    canonical = urlunsplit((scheme, host_header, parts.path or "/", parts.query, ""))
    pinned_netloc = _format_host(ips[0], effective_port, scheme)
    pinned_url = urlunsplit((scheme, pinned_netloc, parts.path or "/", parts.query, ""))
    sni = host if scheme == "https" and literal is None else None
    return ValidatedURL(canonical, scheme, host, effective_port, tuple(ips), host_header, pinned_url, sni)


@asynccontextmanager
async def safe_stream(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    content: bytes | str | None = None,
    allow_loopback: bool = False,
    require_https: bool = False,
    allowed_domains: Sequence[str] = (),
    blocked_domains: Sequence[str] = (),
    sensitive_headers: Iterable[str] = (),
    max_redirects: int = MAX_REDIRECTS,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver | None = None,
    client: httpx.AsyncClient | None = None,
) -> AsyncIterator[tuple[httpx.Response, ValidatedURL]]:
    """Send an HTTP request pinned to validated IPs, re-checking each hop up to max_redirects."""
    deadline = asyncio.get_running_loop().time() + timeout
    async with asyncio.timeout_at(deadline):
        target = await validate_outbound_url(
            url, allow_loopback=allow_loopback, require_https=require_https,
            allowed_domains=allowed_domains, blocked_domains=blocked_domains, resolver=resolver,
        )
    req_headers = {k: v for k, v in (headers or {}).items() if k.lower() not in ("host", "referer", "accept-encoding")}
    if not any(k.lower() == "user-agent" for k in req_headers):
        req_headers["User-Agent"] = USER_AGENT
    req_headers["Accept-Encoding"] = "identity"
    cur_method, cur_content = method.upper(), content
    cur_allow_loopback = allow_loopback
    owns_client = client is None
    active = client or httpx.AsyncClient(
        follow_redirects=False, trust_env=False, timeout=timeout, transport=transport
    )
    try:
        for redirects in range(max_redirects + 1):
            if owns_client:
                active.cookies.clear()
            hop_headers = dict(req_headers)
            hop_headers["Host"] = target.host_header
            if target.sni_hostname:
                # Close IP-pinned TLS sockets so httpcore never reuses one cert across hostnames.
                hop_headers = {k: v for k, v in hop_headers.items() if k.lower() != "connection"}
                hop_headers["Connection"] = "close"
            extensions = {"sni_hostname": target.sni_hostname} if target.sni_hostname else {}
            request = active.build_request(
                cur_method, target.pinned_url, headers=hop_headers, content=cur_content, extensions=extensions
            )
            caller_cookie = next((v for k, v in req_headers.items() if k.lower() == "cookie"), None)
            request.headers.pop("cookie", None)
            if caller_cookie is not None:
                request.headers["Cookie"] = caller_cookie
            async with asyncio.timeout_at(deadline):
                if owns_client:
                    response = await active.send(request, stream=True, follow_redirects=False)
                else:
                    # Bypass active.send so httpx neither attaches nor saves IP-keyed cookies.
                    hop_transport = transport or active._transport_for_url(request.url)
                    response = await hop_transport.handle_async_request(request)
                    response.request = request
            location = response.headers.get("location")
            if response.status_code in _REDIRECT_STATUSES and location:
                await response.aclose()
                if redirects >= max_redirects:
                    raise UnsafeURLError("Too many redirects.")
                next_url = urljoin(target.url, location.strip())
                cur_allow_loopback = cur_allow_loopback and _is_loopback_name(target.host)
                async with asyncio.timeout_at(deadline):
                    next_target = await validate_outbound_url(
                        next_url, allow_loopback=cur_allow_loopback, require_https=require_https,
                        allowed_domains=allowed_domains, blocked_domains=blocked_domains, resolver=resolver,
                    )
                if not same_origin(target.url, next_target.url):
                    req_headers = strip_auth_headers(req_headers, sensitive_headers)
                if response.status_code == 303 and cur_method not in ("GET", "HEAD"):
                    cur_method, cur_content = "GET", None
                elif response.status_code in (301, 302) and cur_method == "POST":
                    cur_method, cur_content = "GET", None
                if cur_content is None:
                    req_headers = {
                        k: v for k, v in req_headers.items()
                        if k.lower() not in ("content-length", "content-type", "transfer-encoding")
                    }
                target = next_target
                continue
            try:
                yield response, target
            finally:
                await response.aclose()
            return
    finally:
        if owns_client:
            await active.aclose()


async def _iter_raw_chunks(response: httpx.Response, chunk_size: int = 16384) -> AsyncIterator[bytes]:
    if response.is_stream_consumed:
        # MockTransport responses with content=/text= pre-mark the stream consumed on a ByteStream.
        stream = response.stream
        if not isinstance(stream, httpx.ByteStream):
            stream = getattr(stream, "_stream", None)
        if isinstance(stream, httpx.ByteStream):
            data = bytes(stream._stream)
            for offset in range(0, len(data), chunk_size):
                yield data[offset : offset + chunk_size]
            return
    async for chunk in response.aiter_raw(chunk_size=chunk_size):
        yield chunk


async def read_bounded_bytes(response: httpx.Response, max_bytes: int = MAX_FETCH_BYTES) -> tuple[bytes, bool]:
    """Read at most max_bytes with bounded incremental decompression."""
    encoding = response.headers.get("content-encoding", "").strip().lower()
    if encoding in ("", "identity"):
        decompressor = None
    elif encoding in ("gzip", "x-gzip"):
        decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    elif encoding == "deflate":
        decompressor = zlib.decompressobj(zlib.MAX_WBITS)
    else:
        raise WebError(f"Unsupported content encoding: {encoding}.")
    chunks: list[bytes] = []
    total = 0
    raw_total = 0
    max_raw = max(max_bytes * 2, 65536)
    async for chunk in _iter_raw_chunks(response, chunk_size=16384):
        if decompressor is None:
            remaining = max_bytes - total
            if remaining <= 0:
                if chunk:
                    return b"".join(chunks), True
                continue
            if len(chunk) > remaining:
                chunks.append(chunk[:remaining])
                return b"".join(chunks), True
            chunks.append(chunk)
            total += len(chunk)
            continue
        raw_total += len(chunk)
        if raw_total > max_raw:
            raise WebError("Response exceeded the size limit.")
        pending = chunk
        try:
            while pending and not decompressor.eof:
                remaining = max_bytes - total
                if remaining <= 0:
                    if decompressor.decompress(pending, max_length=1):
                        return b"".join(chunks), True
                    break
                out = decompressor.decompress(pending, max_length=remaining + 1)
                if len(out) > remaining:
                    chunks.append(out[:remaining])
                    return b"".join(chunks), True
                chunks.append(out)
                total += len(out)
                pending = decompressor.unconsumed_tail
        except zlib.error as exc:
            raise WebError("Couldn’t decode the response body.") from exc
    return b"".join(chunks), False


def strip_invisible_unicode(text: str) -> str:
    """Remove bidi, zero-width, control, tag, and filler characters used to hide text."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch in "\n\t":
            out.append(ch)
            continue
        if ch in _EXTRA_HIDDEN_CHARS or 0xFE00 <= code <= 0xFE0F or 0xE0100 <= code <= 0xE01EF:
            continue
        cat = unicodedata.category(ch)
        if cat in ("Zl", "Zp"):
            out.append("\n")
        elif cat in ("Cf", "Cc"):
            continue
        else:
            out.append(ch)
    return "".join(out)


def _is_hidden_style(style: str) -> bool:
    cleaned = _CSS_COMMENT_RE.sub("", style).lower()
    for part in cleaned.split(";"):
        if ":" not in part:
            continue
        prop, val = part.split(":", 1)
        prop = prop.strip()
        val = val.replace("!important", "").strip()
        if prop == "display" and val == "none":
            return True
        if prop == "visibility" and val in ("hidden", "collapse"):
            return True
        if prop == "opacity" and _ZERO_SIZE_RE.fullmatch(val) and not re.search(r"[a-z%]", val):
            return True
        if prop == "font-size" and _ZERO_SIZE_RE.fullmatch(val):
            return True
        if prop == "color" and (val == "transparent" or _TRANSPARENT_RE.fullmatch(val)):
            return True
    return False


def _is_hidden_attrs(tag: str, attrs: Mapping[str, str | None]) -> bool:
    if "hidden" in attrs or (attrs.get("aria-hidden") or "").strip().lower() == "true":
        return True
    if tag == "input" and (attrs.get("type") or "").strip().lower() == "hidden":
        return True
    return bool(attrs.get("style") and _is_hidden_style(attrs["style"] or ""))


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, bool]] = []
        self._hide_depth = 0
        self._raw_skip_tag = ""
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self._raw_skip_tag:
            return
        attr_map: dict[str, str | None] = {}
        for key, value in attrs:
            attr_map.setdefault(key.lower(), value)
        hides = tag in _SKIP_TAGS or _is_hidden_attrs(tag, attr_map)
        if tag in _VOID_TAGS:
            if not self._hide_depth and tag in ("br", "hr"):
                self._parts.append("\n")
            return
        self._stack.append((tag, hides))
        if tag in _RAW_SKIP_TAGS:
            self._raw_skip_tag = tag
        if hides:
            self._hide_depth += 1
        elif not self._hide_depth:
            if tag in _BLOCK_TAGS:
                self._parts.append("\n")
            elif tag in ("td", "th"):
                self._parts.append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._raw_skip_tag:
            if tag != self._raw_skip_tag:
                return
            self._raw_skip_tag = ""
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx][0] == tag:
                while len(self._stack) > idx:
                    _, hides = self._stack.pop()
                    if hides:
                        self._hide_depth -= 1
                break
        if not self._hide_depth and tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hide_depth:
            self._parts.append(data)

    def text(self) -> str:
        raw = strip_invisible_unicode("".join(self._parts))
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.split("\n")]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def html_to_text(markup: str) -> str:
    """Strip tags, scripts, styles, comments, hidden nodes, and invisible Unicode."""
    parser = _TextExtractor()
    parser.feed(markup)
    parser.close()
    return parser.text()


def wrap_external_content(text: str, source: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    """Wrap untrusted text in <external_content source="..."> within limit chars."""
    clean_source = strip_invisible_unicode(source).strip()[:200] or "unknown"
    safe_source = html.escape(clean_source, quote=True)
    safe_text = _EXTERNAL_TAG_RE.sub(r"&lt;\1", strip_invisible_unicode(text))
    prefix = f'<external_content source="{safe_source}">\n'
    suffix = "\n</external_content>"
    body_limit = max(0, limit - len(prefix) - len(suffix))
    if len(safe_text) > body_limit:
        note = "\n... [truncated]"
        safe_text = (safe_text[: body_limit - len(note)].rstrip() + note) if body_limit >= len(note) else safe_text[:body_limit]
    return f"{prefix}{safe_text}{suffix}"


def _clean_ddg_href(raw: str) -> str | None:
    href = strip_invisible_unicode(raw).strip()
    if href.startswith("//"):
        href = f"https:{href}"
    try:
        parts = urlsplit(href)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    host = _norm_host(parts.hostname)
    is_ddg = host == "duckduckgo.com" or host.endswith(".duckduckgo.com")
    if is_ddg and parts.path == "/l/":
        unwrapped = parse_qs(parts.query).get("uddg", [None])[0]
        if not unwrapped:
            return None
        cleaned = strip_invisible_unicode(unwrapped).strip()
        try:
            inner = urlsplit(cleaned)
        except ValueError:
            return None
        return cleaned if inner.scheme.lower() in ("http", "https") and inner.hostname else None
    if is_ddg and parts.path.startswith("/y.js"):
        return None
    return href


class _DuckDuckGoParser(HTMLParser):
    def __init__(self, max_results: int | None) -> None:
        super().__init__(convert_charrefs=True)
        self._max = max_results
        self._in_link = False
        self._snippet_tag = ""
        self._snippet_depth = 0
        self._href = ""
        self._buf: list[str] = []
        self._links: list[tuple[str, str]] = []
        self._snippets: dict[int, str] = {}
        self._cur_idx = -1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map: dict[str, str] = {}
        for key, value in attrs:
            attr_map.setdefault(key.lower(), value or "")
        classes = set(attr_map.get("class", "").split())
        if self._snippet_depth:
            if tag == self._snippet_tag:
                self._snippet_depth += 1
            return
        if tag == "a" and "result-link" in classes and (self._max is None or len(self._links) < self._max):
            href = _clean_ddg_href(attr_map.get("href", ""))
            if href:
                self._in_link, self._href, self._buf = True, href, []
            else:
                self._cur_idx = -1
        elif "result-snippet" in classes and self._cur_idx >= 0 and self._cur_idx not in self._snippets:
            self._snippet_tag, self._snippet_depth, self._buf = tag, 1, []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._in_link and tag == "a":
            title = " ".join(strip_invisible_unicode("".join(self._buf)).split())
            self._cur_idx = len(self._links)
            self._links.append((title or self._href, self._href))
            self._in_link, self._href, self._buf = False, "", []
        elif self._snippet_depth and tag == self._snippet_tag:
            self._snippet_depth -= 1
            if not self._snippet_depth:
                snippet = " ".join(strip_invisible_unicode("".join(self._buf)).split())
                self._snippets[self._cur_idx] = snippet
                self._snippet_tag, self._buf = "", []

    def handle_data(self, data: str) -> None:
        if self._in_link or self._snippet_depth:
            self._buf.append(data)

    def results(self) -> list[SearchResult]:
        return [
            SearchResult(title=title, url=href, snippet=self._snippets.get(idx, ""))
            for idx, (title, href) in enumerate(self._links)
        ]


def parse_duckduckgo_results(markup: str, *, max_results: int | None = MAX_SEARCH_RESULTS) -> list[SearchResult]:
    """Extract search results from DuckDuckGo Lite HTML."""
    if max_results is not None and max_results <= 0:
        return []
    parser = _DuckDuckGoParser(max_results=max_results)
    parser.feed(markup)
    parser.close()
    return parser.results()


def _parse_custom_results(payload: Any, *, max_results: int | None = None) -> list[SearchResult]:
    if max_results is not None and max_results <= 0:
        return []
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        if isinstance(payload.get("results"), list):
            items = payload["results"]
        elif isinstance(payload.get("items"), list):
            items = payload["items"]
        elif isinstance(payload.get("web"), dict) and isinstance(payload["web"].get("results"), list):
            items = payload["web"]["results"]
        else:
            raise WebError("Custom search endpoint returned an unrecognized JSON shape.")
    else:
        raise WebError("Custom search endpoint returned an unrecognized JSON shape.")
    found: list[SearchResult] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_url = strip_invisible_unicode(str(item.get("url") or item.get("link") or "")).strip()
        try:
            parts = urlsplit(raw_url)
        except ValueError:
            continue
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
            continue
        title = " ".join(strip_invisible_unicode(str(item.get("title") or item.get("name") or raw_url)).split())
        snippet = " ".join(
            strip_invisible_unicode(str(item.get("snippet") or item.get("content") or item.get("description") or "")).split()
        )
        found.append(SearchResult(title=title, url=raw_url, snippet=snippet))
        if max_results is not None and len(found) >= max_results:
            break
    return found


def _format_results(
    results: Sequence[SearchResult],
    allowed_domains: Sequence[str],
    blocked_domains: Sequence[str],
    max_results: int = MAX_SEARCH_RESULTS,
) -> str:
    if max_results <= 0:
        return "No results found."
    kept: list[SearchResult] = []
    for item in results:
        clean_url = strip_invisible_unicode(item.url).strip()
        try:
            host = urlsplit(clean_url).hostname
        except ValueError:
            continue
        if host and domain_allowed(host, allowed_domains, blocked_domains):
            kept.append(SearchResult(item.title, clean_url, item.snippet))
            if len(kept) >= max_results:
                break
    if not kept:
        return "No results found."
    blocks = []
    for idx, item in enumerate(kept, start=1):
        lines = [f"{idx}. {item.title}", f"   {item.url}"]
        if item.snippet:
            lines.append(f"   {item.snippet}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _decode_body(raw: bytes, content_type: str) -> tuple[str, str]:
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime and not (mime.startswith("text/") or mime in _TEXT_MIME_TYPES or mime.endswith(("+json", "+xml"))):
        raise WebError(f"Unsupported content type: {mime}.")
    if b"\x00" in raw[:8192]:
        raise WebError("This page isn’t readable text.")
    match = _CHARSET_RE.search(content_type)
    charset = match.group(1) if match else "utf-8"
    try:
        return raw.decode(charset, errors="replace"), mime
    except LookupError:
        return raw.decode("utf-8", errors="replace"), mime


async def web_fetch(
    url: str,
    *,
    allowed_domains: Sequence[str] = (),
    blocked_domains: Sequence[str] = (),
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = MAX_FETCH_BYTES,
    max_chars: int = MAX_OUTPUT_CHARS,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver | None = None,
) -> WebResult:
    """Fetch a public web page safely and return stripped text wrapped in <external_content>."""
    try:
        async with asyncio.timeout(timeout):
            async with safe_stream(
                "GET", url,
                headers={"Accept": "text/html,application/xhtml+xml,text/plain,application/json,application/xml;q=0.9,*/*;q=0.1"},
                allow_loopback=False, allowed_domains=allowed_domains, blocked_domains=blocked_domains,
                timeout=timeout, transport=transport, resolver=resolver,
            ) as (response, target):
                if response.status_code >= 400:
                    raise WebError(f"Page returned HTTP {response.status_code}.")
                raw, truncated = await read_bounded_bytes(response, max_bytes=max_bytes)
                content_type = response.headers.get("content-type", "")
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise WebError("The request timed out.") from exc
    except httpx.HTTPError as exc:
        raise WebError("Couldn’t reach that address.") from exc

    decoded, mime = _decode_body(raw, content_type)
    is_html = mime in ("text/html", "application/xhtml+xml") or (not mime and _HTML_SNIFF_RE.search(decoded) is not None)
    body = html_to_text(decoded) if is_html else strip_invisible_unicode(decoded).strip()
    if truncated:
        cap = "1 MB" if max_bytes == MAX_FETCH_BYTES else f"{max_bytes:,} bytes"
        body = f"{body}\n... [download capped at {cap}]" if body else f"[download capped at {cap}]"
    return WebResult(
        content=wrap_external_content(body, target.host, limit=max_chars),
        source=target.host,
        url=target.url,
        truncated=truncated,
    )


async def web_search(
    query: str,
    *,
    provider: str = "duckduckgo",
    custom_url: str | None = None,
    api_key: str | None = None,
    allowed_domains: Sequence[str] = (),
    blocked_domains: Sequence[str] = (),
    allow_loopback: bool = False,
    max_results: int = MAX_SEARCH_RESULTS,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = MAX_FETCH_BYTES,
    max_chars: int = MAX_OUTPUT_CHARS,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver | None = None,
) -> WebResult:
    """Search the web via DuckDuckGo Lite or a custom JSON endpoint."""
    cleaned_query = strip_invisible_unicode(query).strip()
    if not cleaned_query:
        raise WebError("Enter search words first.")
    mode = provider.strip().lower()
    if mode == "duckduckgo":
        method, url = "POST", DUCKDUCKGO_LITE_URL
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "text/html"}
        content: bytes | None = urlencode({"q": cleaned_query}).encode("utf-8")
        use_loopback = False
    elif mode == "custom":
        if not custom_url or not custom_url.strip():
            raise WebError("Set a custom search address first.")
        try:
            parts = urlsplit(custom_url.strip())
            parts.port
        except ValueError as exc:
            raise UnsafeURLError("That web address isn’t valid.") from exc
        pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "q"]
        pairs.append(("q", cleaned_query))
        method = "GET"
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), ""))
        headers = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        content = None
        use_loopback = allow_loopback
    else:
        raise WebError(f"Unknown search provider: {provider}.")

    try:
        async with asyncio.timeout(timeout):
            async with safe_stream(
                method, url, headers=headers, content=content, allow_loopback=use_loopback,
                require_https=True, timeout=timeout, transport=transport, resolver=resolver,
            ) as (response, target):
                status = response.status_code
                if mode == "duckduckgo" and status in _BLOCKED_SEARCH_STATUSES:
                    raise WebError(
                        here("DuckDuckGo blocked or challenged this search. Switch to a custom search endpoint under This Mac, Tools.")
                    )
                if status >= 400:
                    raise WebError(f"Search returned HTTP {status}.")
                raw, _ = await read_bounded_bytes(response, max_bytes=max_bytes)
                content_type = response.headers.get("content-type", "")
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise WebError("The search timed out.") from exc
    except httpx.HTTPError as exc:
        raise WebError("Couldn’t reach the search endpoint.") from exc

    text, _ = _decode_body(raw, content_type)
    if mode == "duckduckgo":
        results = parse_duckduckgo_results(text, max_results=None)
        if not results and _DDG_CHALLENGE_RE.search(text):
            raise WebError(
                here("DuckDuckGo blocked or challenged this search. Switch to a custom search endpoint under This Mac, Tools.")
            )
    else:
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise WebError("Custom search endpoint didn’t return valid JSON.") from exc
        results = _parse_custom_results(payload, max_results=None)

    formatted = _format_results(results, allowed_domains, blocked_domains, max_results=max_results)
    return WebResult(content=wrap_external_content(formatted, target.host, limit=max_chars), source=target.host, url=target.url)
