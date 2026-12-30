"""The index of Windows Search: a PC may have it switched off, and then the question for models ends at once."""

import subprocess
import sys
import time

import pytest

from hypergravity_server.localmodels import find

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Only Windows has this index")


def test_a_pc_without_the_index_is_not_searched_for_ever(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(find, "_WINDOWS_SEARCH", find._WINDOWS_SEARCH.replace("Search.CollatorDSO", "Not.There"))
    ran: list[subprocess.CompletedProcess[bytes]] = []
    run = subprocess.run

    def kept(*args: object, **more: object) -> subprocess.CompletedProcess[bytes]:
        ran.append(run(*args, **more))  # type: ignore[call-overload]
        return ran[-1]

    monkeypatch.setattr(find.subprocess, "run", kept)
    began = time.monotonic()
    assert find._ask_index("*.gguf", 60) == []
    assert time.monotonic() - began < 55
    assert ran and ran[0].returncode != 0
