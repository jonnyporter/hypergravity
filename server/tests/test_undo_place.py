from pathlib import Path

from fastapi.testclient import TestClient

from tests.test_workers_api import _make_app


def test_undo_only_in_the_original_place(tmp_path: Path) -> None:
    app, cfg = _make_app(tmp_path)
    with TestClient(app, headers={"Authorization": f"Bearer {cfg.token}"}) as mac:
        def session(name: str) -> dict[str, str]:
            root = tmp_path / name
            root.mkdir()
            (root / "notes").write_text(name)
            made = mac.post("/api/sessions", json={"workspace_path": str(root), "model_id": "m"})
            return {"session": made.json()["id"]}

        here, there = session("here"), session("there")
        undo = mac.post("/api/files/delete", params=here, json={"path": "notes"}).json()["undo"]
        url = "/api/files/undo"
        assert mac.post(url, params=there, json={"undo": undo}).status_code == 404
        assert not (tmp_path / "here/notes").exists()
        assert mac.post(url, params=here, json={"undo": undo}).json()["path"] == "notes"
        assert (tmp_path / "here/notes").read_text() == "here"
