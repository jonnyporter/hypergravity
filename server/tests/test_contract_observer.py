"""Deliberately misspell fields at real routes, without sending a request."""

import json

from hypergravity_server.config import ServerConfig
from hypergravity_server.main import create_app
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
