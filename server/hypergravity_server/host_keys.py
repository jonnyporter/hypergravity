"""One Keychain item per adapter. Only adapter IDs appear on disk."""

from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from .agents.keychain import KeychainError, KeychainStore
from .config import _write_private_file, get_config_path
from .files.hiding import Values, without_secrets
from .files.net import get_global_values, set_global_source
from .platform.names import here

STORE = KeychainStore(service="net.oovra.hypergravity.hosts")
VALUES = Values()
INVALID = "Check the tracker address and account."  # words: draft
LOCKED = here("Couldn’t access the tracker key in your Mac’s Keychain.")  # words: draft


def safe(value: str) -> bool:
    values = get_global_values()
    return without_secrets(value) == value and (not values or values.out_of(value) == value)


def origin(url: str | None) -> str:
    if not url:
        return ""
    parts = urlsplit(url)
    if (parts.port == 0 or parts.scheme != "https" or not parts.hostname or parts.username is not None
            or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]+)?", parts.netloc)
            or not re.fullmatch(r"[/A-Za-z0-9._~-]*", parts.path)
            or parts.query or parts.fragment or not safe(url)):
        raise ValueError(INVALID)
    return f"https://{parts.hostname}:{parts.port or 443}"


class HostKeys:
    def __init__(self) -> None:
        self._saved: dict[str, dict[str, str]] = {}
        self.unavailable: set[str] = set()

    def load(self) -> None:
        from .hosts import ADAPTERS

        set_global_source("hosts_trackers", VALUES)
        self._saved.clear()
        self.unavailable.clear()
        for kind in ADAPTERS:
            if not get_config_path().with_suffix(f".{kind}.keychain").exists():
                continue
            try:
                raw = STORE.get(kind)
                if raw:
                    entry = json.loads(raw)
                    if not all(isinstance(entry[name], str) for name in ("origin", "account", "token")):
                        raise ValueError
                    VALUES.remember("TRACKER_TOKEN", entry["token"])
                    self._saved[kind] = entry
            except (KeychainError, OSError, ValueError, TypeError, KeyError):
                self.unavailable.add(kind)

    def save(self, kind: str, token: str, url: str | None, account: str | None) -> None:
        entry = {"origin": origin(url), "account": account or "", "token": token}
        VALUES.remember("TRACKER_TOKEN", token)
        set_global_source("hosts_trackers", VALUES)
        _write_private_file(get_config_path().with_suffix(f".{kind}.keychain"), kind)
        STORE.set(kind, json.dumps(entry))
        self._saved[kind] = entry
        self.unavailable.discard(kind)

    def clear(self, kind: str) -> None:
        if kind in self._saved or get_config_path().with_suffix(f".{kind}.keychain").exists():
            STORE.delete(kind)
            self._saved.pop(kind, None)
            self.unavailable.discard(kind)

    def has(self, kind: str) -> bool:
        return kind in self._saved

    def token(self, kind: str, url: str | None, account: str | None) -> str | None:
        entry = self._saved.get(kind)
        if entry and entry["origin"] == origin(url) and entry["account"] == (account or ""):
            return entry["token"]
        return None

    def changed(self, kind: str, url: str | None, account: str | None) -> None:
        if kind in self.unavailable or (self.has(kind) and not self.token(kind, url, account)):
            self.clear(kind)


keys = HostKeys()
