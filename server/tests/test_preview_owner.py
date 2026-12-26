"""The owner pipe is local to the Mac app and its child."""

import base64
import os
import sys
from pathlib import Path

import pytest

from hypergravity_server.cli import _app_secret


def test_owner_pipe_consumes_one_line_and_keeps_watching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = base64.b64encode(os.urandom(32))
    path = tmp_path / "input"
    path.write_bytes(secret + b"\nrest")
    with path.open("rb", buffering=0) as stream:
        monkeypatch.setattr(sys, "stdin", stream)
        monkeypatch.delenv("HYPERGRAVITY_APP_PIPE", raising=False)
        assert _app_secret(True) is None
        monkeypatch.setenv("HYPERGRAVITY_APP_PIPE", "1")
        assert _app_secret(False) is None
        assert stream.tell() == 0
        monkeypatch.setenv("HYPERGRAVITY_APP_PIPE", "1")
        assert _app_secret(True) == secret.decode("ascii")
        assert "HYPERGRAVITY_APP_PIPE" not in os.environ
        assert _app_secret(True) is None
        assert stream.read() == b"rest"


@pytest.mark.parametrize("bad", [b"", b"short\n", b"x" * 45, b"?" * 44 + b"\n"])
def test_bad_owner_pipe_has_no_app_access(
    bad: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "input"
    path.write_bytes(bad)
    with path.open("rb", buffering=0) as stream:
        monkeypatch.setattr(sys, "stdin", stream)
        monkeypatch.setenv("HYPERGRAVITY_APP_PIPE", "1")
        assert _app_secret(True) is None
