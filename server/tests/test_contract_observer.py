"""Deliberately misspell fields at real routes, without sending a request."""

import json
from pathlib import Path

import pytest

from hypergravity_server.config import ServerConfig
from hypergravity_server.main import create_app
from tests import contract_helper
from tests.contract_helper import ignored
from tests.contracts import ROOT


def test_ignored_fields() -> None:
    app = create_app(config=ServerConfig(token="fields", default_workspace=str(ROOT)), enable_wormhole=False, enable_mdns=False)
    routes = {(method, r.path): r for r in app.routes for method in getattr(r, "methods", ())}

    def extras(path: str, **body: object) -> set[str]:
        scope = {"route": routes["POST", path], "query_string": b"misspelled="}
        return ignored(scope, json.dumps(body).encode())

    assert extras("/api/sessions/{session_id}/do", do="allow", also_ask=[]) == {"also_ask", "misspelled"}
    assert extras("/api/tools/web/secret", key="sample", cleared=True) == {"cleared", "misspelled"}
    assert extras("/api/tools/servers/{id}/secret", env={"A": "sample"}, headers="one") == {"headers", "misspelled"}
    assert extras("/api/sessions/{session_id}/seen", tests=["g1"]) == {"misspelled"}
    assert extras("/api/sessions/{session_id}/clean-up", force=True) == {"unexpected body", "misspelled"}


def test_contract_helper_prepare_accepts_symlinked_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_root = tmp_path / "real"
    real_home = real_root / "hg-phone-symlink-test"
    project = real_home / "project"
    (real_home / "programs").mkdir(parents=True)
    project.mkdir(parents=True)
    symlink_root = tmp_path / "alias"
    symlink_root.symlink_to(real_root)
    symlink_home = symlink_root / "hg-phone-symlink-test"

    monkeypatch.setenv("HOME", str(symlink_home))
    monkeypatch.setattr(contract_helper, "agents_api", contract_helper.agents_api)
    # Restore module attributes mutated by prepare().
    monkeypatch.setattr(contract_helper.agents_api, "httpx", contract_helper.agents_api.httpx)
    monkeypatch.setattr(contract_helper.remote_api, "httpx", contract_helper.remote_api.httpx)
    monkeypatch.setattr(contract_helper.tools_api, "asyncio", contract_helper.tools_api.asyncio)
    monkeypatch.setattr(contract_helper.routes, "asyncio", contract_helper.routes.asyncio)
    monkeypatch.setattr(contract_helper.work_requests, "host_for_folder", contract_helper.work_requests.host_for_folder)
    monkeypatch.delenv("HYPERGRAVITY_KEEP_KEY", raising=False)
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    monkeypatch.delenv("GIT_CONFIG_NOSYSTEM", raising=False)

    contract_helper.prepare(project.resolve())
    assert (project / ".git").is_dir()

    monkeypatch.setenv("HOME", str(tmp_path / "other"))
    with pytest.raises(AssertionError):
        contract_helper.prepare(project.resolve())
