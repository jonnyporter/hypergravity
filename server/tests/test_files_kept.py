"""What an agent changed or took out of files with keys during a run, and the way back."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest
from support.rights import has_rights, open_to_others
from test_files import Mac, mac

__all__ = ["mac"]

FILE = "# one\nA=1\nB='two MARKED words'\nC=3 # three\n"


@pytest.fixture(autouse=True)
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_KEEP_KEY", "ab" * 32)


def run(mac: Mac, what: str, *given: Any) -> Any:  # noqa: F811
    return mac.client.portal.call(getattr(mac.client.app.state.losses, what), *given)  # type: ignore[attr-defined]


def kept(mac: Mac) -> list[dict[str, Any]]:  # noqa: F811
    answer = mac.client.get("/api/env/kept", params=mac.here)
    assert answer.status_code == 200 and "MARKED" not in answer.text and answer.headers["cache-control"] == "no-store"
    return answer.json()


def back(mac: Mac, id: str, names: list[str] | None, status: int = 200) -> None:  # noqa: F811
    answer = mac.client.post(f"/api/env/kept/{id}/back", params=mac.here, json={"names": names})
    assert answer.status_code == status and "MARKED" not in answer.text, answer.text


def test_only_what_was_taken_out_comes_back(mac: Mac) -> None:  # noqa: F811
    file = mac.repo / ".env"
    file.write_text(FILE)
    run(mac, "before", mac.session, "run-1", str(mac.repo))
    file.write_text("# one\nA=1\nB=other\nNEW=4\n")
    assert run(mac, "after", mac.session, "run-1", "Codex") == ["B", "C"]
    [one] = kept(mac)
    assert (one["names"], one["who"], one["session"], one["is_gone"]) == (["B", "C"], "Codex", mac.session, False)
    back(mac, one["id"], ["C"])
    assert file.read_text().startswith("# one\nA=1\nB=other\nNEW=4\n") and "C=3" in file.read_text()
    assert kept(mac)[0]["names"] == ["B"]
    back(mac, one["id"], None)
    assert "two MARKED words" in file.read_text() and "NEW=4" in file.read_text() and kept(mac) == []


def test_a_file_that_was_deleted_comes_back_as_it_was(mac: Mac) -> None:  # noqa: F811
    file = mac.repo / "web" / ".env"
    file.parent.mkdir()
    file.write_bytes(FILE.replace("\n", "\r\n").encode())
    file.chmod(0o600)
    run(mac, "before", mac.session, "run-1", str(mac.repo))
    file.unlink()
    open_to_others(mac.repo)
    run(mac, "after", mac.session, "run-1", "Codex")
    [one] = kept(mac)
    assert one["is_gone"] is True and one["names"] == ["A", "B", "C"]
    back(mac, one["id"], None)
    assert file.read_bytes() == FILE.replace("\n", "\r\n").encode() and has_rights(file, 0o600)
    back(mac, "not-there", None, 404)


def test_what_the_person_changes_meanwhile_is_not_the_agents_doing(mac: Mac) -> None:  # noqa: F811
    (mac.repo / ".env").write_text(FILE)
    run(mac, "before", mac.session, "run-1", str(mac.repo))
    saved = mac.client.post("/api/env/save", params=mac.here, json={"path": ".env", "set": {"A": "2"}, "remove": ["C"]})
    assert saved.status_code == 200
    assert run(mac, "after", mac.session, "run-1", "Codex") == [] and kept(mac) == []


def test_without_a_key_nothing_is_kept(mac: Mac, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.delenv("HYPERGRAVITY_KEEP_KEY")
    (mac.repo / ".env").write_text(FILE)
    run(mac, "before", mac.session, "run-1", str(mac.repo))
    (mac.repo / ".env").unlink()
    assert run(mac, "after", mac.session, "run-1", "Codex") == [] and kept(mac) == []


def test_a_run_that_never_ended_is_compared_without_holding_up_the_start(  # noqa: F811
    mac: Mac, monkeypatch: pytest.MonkeyPatch
) -> None:
    (mac.repo / ".env").write_text(FILE)
    run(mac, "before", mac.session, "run-1", str(mac.repo))
    (mac.repo / ".env").write_text("A=1\n")
    losses = mac.client.app.state.losses  # type: ignore[attr-defined]
    opened, read = threading.Event(), losses._keeping.kept

    def slowly(id: str) -> dict[str, bytes]:
        assert opened.wait(20)
        found: dict[str, bytes] = read(id)
        return found

    monkeypatch.setattr(losses._keeping, "kept", slowly)
    # Comes back although the Keychain has not answered.
    run(mac, "start")
    assert kept(mac) == []
    opened.set()
    for _ in range(200):
        if kept(mac):
            break
        time.sleep(0.05)
    assert [one["names"] for one in kept(mac)] == [["B", "C"]]


def test_a_start_goes_on_when_the_store_is_broken(  # noqa: F811
    mac: Mac, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def broken() -> list[Any]:
        raise OSError("MARKED")

    monkeypatch.setattr(mac.client.app.state.losses._db, "load_open_kept_runs", broken)  # type: ignore[attr-defined]
    run(mac, "start")
    assert "never ended" in caplog.text and "MARKED" not in caplog.text


def test_a_save_counts_although_noting_it_went_wrong(  # noqa: F811
    mac: Mac, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def broken(*_: Any) -> None:
        raise RuntimeError("MARKED")

    (mac.repo / ".env").write_text(FILE)
    monkeypatch.setattr(mac.client.app.state.keys, "on_change", broken)  # type: ignore[attr-defined]
    saved = mac.client.post("/api/env/save", params=mac.here, json={"path": ".env", "set": {"A": "2"}})
    assert saved.status_code == 200 and "A=2" in (mac.repo / ".env").read_text()
    assert "note a change" in caplog.text and "MARKED" not in caplog.text
