"""The certificates we trust, read once.

Reading them takes up to half a second on Windows, and each client that is made without this reads them again.
"""

from __future__ import annotations

import ssl
import threading

import certifi

_lock = threading.Lock()
_known: ssl.SSLContext | None = None


def trusted() -> ssl.SSLContext:
    """For clients that speak HTTP/1.1 and send no certificate of their own."""
    global _known
    with _lock:
        if _known is None:
            _known = ssl.create_default_context(cafile=certifi.where())
        return _known
