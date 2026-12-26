"""An endpoint saved by Settings must be usable when the session picks it."""

from dataclasses import replace
from unittest.mock import Mock

import pytest

from hypergravity_server.agents import AgentCatalog, AgentProblem
from hypergravity_server.agents.remote_api import resolve_endpoint
from hypergravity_server.db import AgentEndpoint
from hypergravity_server.pacing import Pacer
from hypergravity_server.work_texts import _pick_agent


def test_endpoint_keeps_its_private_key_reference() -> None:
    catalog = AgentCatalog(Pacer())
    row = AgentEndpoint("api:fruit", "Fruit", "openai", "https://example.test/v1", "pear", [], "endpoint:123", "")
    runner = Mock(agents=catalog)
    info = catalog.upsert_endpoint(row, has_key=True)
    resolved = resolve_endpoint(runner, info.id)
    assert resolved and resolved.keychain_ref == row.keychain_ref
    assert row.keychain_ref not in info.model_dump_json()
    assert info.state == "ready" and info.detail is None
    assert _pick_agent([info], info.id) is None  # Drafting uses a local program.
    for broken in (replace(row, base_url="ftp://example.test"), replace(row, protocol="other")):
        assert catalog.upsert_endpoint(broken, has_key=True).state == "problem"
        with pytest.raises(AgentProblem):
            resolve_endpoint(runner, row.id)
    assert catalog.upsert_endpoint(row, has_key=False).state == "problem"
