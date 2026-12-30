import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from hypergravity_server.localmodels import drives
from hypergravity_server.permissions import MacFolders, register_permissions


class FakeFolders:
    def __init__(self) -> None:
        self.seen: list[Path] = []

    def targets(self) -> dict[str, Path]:
        return {"desktop": Path("/private/example"), "disk": Path("/Volumes/Secret")}

    def readable(self, path: Path) -> bool:
        self.seen.append(path)
        return True


def test_only_fixed_names_and_booleans_leave_this_mac() -> None:
    app = FastAPI()
    folders = FakeFolders()
    register_permissions(app, lambda: None, folders)
    app.state.config = SimpleNamespace(token="local-test")
    with TestClient(app, client=("127.0.0.1", 1), headers={"Authorization": "Bearer local-test"}) as client:
        url = "/api/permissions"
        assert client.get(url).json() == {"states": {}}
        for states in ({"/Volumes/Secret": True}, {"desktop": "/private/example"}):
            assert client.post(url, json={"states": states}).status_code == 422
        assert client.get(url + "/folders").json() == ["desktop", "disk"]
        assert not client.post(url + "/folders", json={"key": "/private/example"}).json()["given"]
        assert not folders.seen
        assert client.post(url + "/folders", json={"key": "desktop"}).json()["given"]
        assert folders.seen == [Path("/private/example")]
        report = {"states": {"desktop": True, "screen": False}}
        assert client.post(url, json=report).json() == report
        assert client.get(url).json() == report


def test_mount_keys_hide_names_and_change_when_a_drive_is_replaced(monkeypatch: pytest.MonkeyPatch) -> None:
    mounts = {"Another Disk": b"disk", "Private Share": b"network"}
    monkeypatch.setattr(drives, "connected", lambda *, exact: mounts)
    folders = MacFolders()
    original = folders.targets()
    assert list(original)[:3] == ["desktop", "documents", "downloads"]
    assert list(original.values())[3:] == [Path(drives.folder_of(name)) for name in mounts]
    if sys.platform == "darwin":
        assert drives.folder_of("Another Disk") == "/Volumes/Another Disk"
    assert not any("Disk" in key or "Private" in key for key in original)
    mounts["Another Disk"] = b"replacement"
    assert list(original)[3] not in folders.targets()


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS asks the person first")
def test_nothing_has_to_be_allowed_elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folders = MacFolders()
    assert folders.readable(tmp_path) and folders.readable(tmp_path / "not there")

    def turned_away(*_given: object, **_named: object) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("hypergravity_server.platform.at.open", turned_away)
    assert not folders.readable(tmp_path)


@pytest.mark.skipif(sys.platform == "darwin", reason="There they always have these names")
def test_a_persons_own_folders_are_where_their_system_keeps_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    if sys.platform != "win32":
        (tmp_path / ".config").mkdir()
        (tmp_path / ".config/user-dirs.dirs").write_text('XDG_DOCUMENTS_DIR="$HOME/Dokumente"\nXDG_DESKTOP_DIR="$HOME/"\n')
    found = MacFolders().targets()
    assert found["documents"] == tmp_path / ("Documents" if sys.platform == "win32" else "Dokumente")
    assert found["desktop"] == tmp_path / "Desktop" and os.path.isabs(found["downloads"])
