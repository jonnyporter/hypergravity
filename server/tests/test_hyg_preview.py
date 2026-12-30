"""Tests for `hyg preview` and `hyg proof` against mock transports, FastAPI, and the CLI."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from support.shell import needed
# Import main before helpers that pull in git_work to avoid the git_work/agents import cycle.
from hypergravity_server.main import create_app

from hypergravity_server import words as texts
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.hyg import preview, proof
from hypergravity_server.hyg import words as hyg_words
from hypergravity_server.hyg.__main__ import HELP, read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem, Mac, NeedsYes
from hypergravity_server.hyg.screen import Screen
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.preview.api import MAC_APP_HEADER
from hypergravity_server.preview.proof import folder_tree_digest
from hypergravity_server.preview.simulators import SimulatorService
from hypergravity_server.work_projects import Program

KEY = "test-key-of-some-length"
MAC_SECRET = "mac-app-ephemeral-secret-for-hyg-preview"
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\r\n\x00\xff\xd9"
SIM_BOOTED_FREE = "11111111-1111-1111-1111-111111111111"
SIM_BOOTED_BUSY = "22222222-2222-2222-2222-222222222222"
SIM_SHUTDOWN = "33333333-3333-3333-3333-333333333333"


def _session(
    session_id: str = "s-1",
    *,
    title: str = "Checkout flow",
    workspace_path: str = "/tmp/harbor-web",
    updated_at: str = "2026-12-26T02:00:00Z",
) -> dict[str, Any]:
    return {
        "id": session_id,
        "title": title,
        "workspace_path": workspace_path,
        "copy_of": None,
        "updated_at": updated_at,
    }


def _run_cmd(handler: Any, argv: list[str]) -> tuple[int, str, str]:
    _, args, action = read(argv)
    out, err = io.StringIO(), io.StringIO()
    screen = Screen(out=out, err=err)

    async def go() -> int:
        client = httpx.AsyncClient(base_url="http://127.0.0.1", transport=httpx.MockTransport(handler))
        async with Mac("http://127.0.0.1", "tok", client=client) as mac:
            return await action(Desk(mac, screen, None, args))  # type: ignore[arg-type]

    code = asyncio.run(go())
    return code, out.getvalue(), err.getvalue()


def _jpeg_data_url() -> str:
    return "data:image/jpeg;base64," + base64.b64encode(JPEG_BYTES).decode("ascii")


def test_help_and_argument_parsing() -> None:
    assert hyg_words.HELP_PREVIEW in HELP
    for line in hyg_words.HELP_PREVIEW.splitlines():
        assert len(line) <= 72, line
    for line in HELP.splitlines():
        assert len(line) <= 80, line

    name, args, action = read(["preview"])
    assert name == "preview" and args.json is False and action is preview.preview
    _, p_args, _ = read(["preview", "s-1", "--json", "-C", "/tmp"])
    assert p_args.session == ["s-1"] and p_args.json is True and p_args.folder == "/tmp"

    name, args, action = read(["proof"])
    assert name == "proof" and args.json is False and action is proof.proof
    _, pr_args, _ = read(["proof", "s-1", "--json"])
    assert pr_args.session == ["s-1"] and pr_args.json is True

    with pytest.raises(HygProblem):
        read(["preview", "--unknown"])
    with pytest.raises(HygProblem):
        read(["proof", "--unknown"])


def test_preview_prints_url_origins_and_booted_simulators_read_only() -> None:
    seen: list[tuple[str, str, bool]] = []
    sims = [
        {
            "udid": SIM_BOOTED_FREE,
            "name": "iPhone 16",
            "runtime": "iOS 18.0",
            "state": "Booted",
            "in_use_by_session": None,
            "is_free": True,
        },
        {
            "udid": SIM_BOOTED_BUSY,
            "name": "iPhone 16 Pro",
            "runtime": "iOS 18.1",
            "state": "Booted",
            "in_use_by_session": "s-2",
            "is_free": False,
        },
        {
            "udid": SIM_SHUTDOWN,
            "name": "iPhone SE",
            "runtime": "iOS 17.5",
            "state": "Shutdown",
            "in_use_by_session": None,
            "is_free": True,
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii").split("?", 1)[0]
        seen.append((request.method, path, MAC_APP_HEADER in request.headers))
        if path == "/api/sessions":
            return httpx.Response(200, json={"sessions": [_session("s/1", title="Checkout")]})
        if path == "/api/sessions/s%2F1/preview":
            return httpx.Response(
                200,
                json={
                    "port": 5173,
                    "url": "http://127.0.0.1:5173",
                    "project_ports": [5173, 5174],
                    "allowed_origins": ["https://docs.stripe.com", "https://api.example.com"],
                    "simulator_udid": SIM_BOOTED_FREE,
                    "has_mac_view": True,
                },
            )
        if path == "/api/simulators":
            return httpx.Response(200, json={"simulators": sims})
        return httpx.Response(404, json={"detail": "Not Found"})

    code, out, err = _run_cmd(handler, ["preview", "s/1"])
    assert code == 0
    assert all(method == "GET" and not has_secret for method, _, has_secret in seen)
    assert "http://127.0.0.1:5173" in out
    assert "ports 5173, 5174" in out
    assert "https://docs.stripe.com" in out
    assert "https://api.example.com" in out
    assert "iPhone 16" in out and "selected" in out and "available" in out
    assert "iPhone 16 Pro" in out and "in use" in out
    assert "iPhone SE" not in out
    assert "Checkout" in err

    code, jout, jerr = _run_cmd(handler, ["preview", "s/1", "--json"])
    assert code == 0 and jerr == ""
    data = json.loads(jout)
    assert data["session_id"] == "s/1"
    assert data["port"] == 5173
    assert data["url"] == "http://127.0.0.1:5173"
    assert data["project_ports"] == [5173, 5174]
    assert data["allowed_origins"] == ["https://docs.stripe.com", "https://api.example.com"]
    assert data["simulator_udid"] == SIM_BOOTED_FREE
    assert data["has_mac_view"] is True
    assert [s["udid"] for s in data["booted_simulators"]] == [SIM_BOOTED_FREE, SIM_BOOTED_BUSY]


def test_preview_empty_partial_and_simulator_errors() -> None:
    def empty_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/sessions":
            return httpx.Response(200, json={"sessions": [_session()]})
        if request.url.path == "/api/sessions/s-1/preview":
            return httpx.Response(200, json={})
        return httpx.Response(200, json={})

    code, out, _ = _run_cmd(empty_handler, ["preview", "s-1"])
    assert code == 0
    assert hyg_words.PREVIEW_EMPTY in out
    assert out.count(hyg_words.PREVIEW_NONE) == 2

    code, jout, _ = _run_cmd(empty_handler, ["preview", "s-1", "--json"])
    assert code == 0
    parsed = json.loads(jout)
    assert parsed["url"] is None and parsed["project_ports"] == []
    assert parsed["allowed_origins"] == [] and parsed["booted_simulators"] == []
    assert parsed["has_mac_view"] is False

    # Missing simulators (503) or older /api/simulators (404) still reports URL and origins.
    for sim_status, sim_body, expected_error in (
        (503, {"detail": texts.NO_SIMULATOR}, texts.NO_SIMULATOR),
        (503, {"detail": "Couldn’t list iOS simulators. It said: bad."}, "Couldn’t list iOS simulators. It said: bad."),
        (504, {"detail": "xcrun timed out after 15 s."}, "xcrun timed out after 15 s."),
        (404, {"detail": "Not Found"}, hyg_words.PREVIEW_UPDATE_MAC),
    ):
        def partial_handler(
            request: httpx.Request,
            status: int = sim_status,
            body: dict[str, Any] = sim_body,
        ) -> httpx.Response:
            if request.url.path == "/api/sessions":
                return httpx.Response(200, json={"sessions": [_session()]})
            if request.url.path == "/api/sessions/s-1/preview":
                return httpx.Response(
                    200,
                    json={"project_ports": [3000], "allowed_origins": ["https://example.org"]},
                )
            return httpx.Response(status, json=body)

        code, out, _ = _run_cmd(partial_handler, ["preview", "s-1"])
        assert code == 0
        assert "http://127.0.0.1:3000" in out
        assert "https://example.org" in out
        assert expected_error in out

        _, jout, _ = _run_cmd(partial_handler, ["preview", "s-1", "--json"])
        assert json.loads(jout)["simulator_error"] == expected_error

    # Auth, access, conflict, and unexpected detail errors on /api/simulators are not swallowed.
    for status, body, pattern in (
        (401, {"detail": "Unauthorized"}, "key changed"),
        (403, {"detail": texts.INSUFFICIENT_RIGHTS}, texts.INSUFFICIENT_RIGHTS),
        (403, {"detail": "Custom forbidden"}, "Custom forbidden"),
        (404, {"detail": "Custom missing"}, "Custom missing"),
        (409, {"detail": "Conflict", "question": "Allow?"}, "Conflict"),
    ):
        def auth_err_handler(
            request: httpx.Request,
            code: int = status,
            payload: dict[str, Any] = body,
        ) -> httpx.Response:
            if request.url.path == "/api/sessions":
                return httpx.Response(200, json={"sessions": [_session()]})
            if request.url.path == "/api/sessions/s-1/preview":
                return httpx.Response(200, json={})
            return httpx.Response(code, json=payload)

        with pytest.raises(HygProblem, match=pattern):
            _run_cmd(auth_err_handler, ["preview", "s-1"])
    assert not preview.is_fallback_error(NeedsYes("Allow?"), allow_simulator=True)


def test_preview_external_url_port_fallback_and_is_free_consistency() -> None:
    def external_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/sessions":
            return httpx.Response(200, json={"sessions": [_session()]})
        if request.url.path == "/api/sessions/s-1/preview":
            return httpx.Response(
                200,
                json={
                    "port": 5173,
                    "url": "https://docs.stripe.com",
                    "project_ports": [5173],
                    "allowed_origins": ["https://docs.stripe.com"],
                },
            )
        return httpx.Response(
            200,
            json={
                "simulators": [
                    {
                        "udid": SIM_BOOTED_BUSY,
                        "name": "iPhone 16 Pro",
                        "runtime": "iOS 18.1",
                        "state": "Booted",
                        "in_use_by_session": "s-2",
                        "is_free": True,
                    }
                ]
            },
        )

    code, out, _ = _run_cmd(external_handler, ["preview", "s-1"])
    assert code == 0
    assert "https://docs.stripe.com" in out
    assert "port 5173" in out
    assert "in use" in out and "free" not in out

    code, jout, _ = _run_cmd(external_handler, ["preview", "s-1", "--json"])
    assert code == 0
    assert json.loads(jout)["booted_simulators"][0]["is_free"] is False

    # Standalone port with null url and empty project_ports still renders the localhost URL.
    def port_only_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/sessions":
            return httpx.Response(200, json={"sessions": [_session()]})
        if request.url.path == "/api/sessions/s-1/preview":
            return httpx.Response(200, json={"port": 5173, "url": None, "project_ports": []})
        return httpx.Response(200, json={"simulators": []})

    code, out, _ = _run_cmd(port_only_handler, ["preview", "s-1"])
    assert code == 0
    assert "http://127.0.0.1:5173" in out
    assert hyg_words.PREVIEW_EMPTY not in out


def test_preview_older_helper_and_sanitization() -> None:
    for status, detail in ((404, "Not Found"), (405, "Method Not Allowed")):
        def old_handler(
            request: httpx.Request,
            code: int = status,
            msg: str = detail,
        ) -> httpx.Response:
            if request.url.path == "/api/sessions":
                return httpx.Response(200, json={"sessions": [_session()]})
            return httpx.Response(code, json={"detail": msg})

        with pytest.raises(HygProblem, match=hyg_words.PREVIEW_UPDATE_MAC):
            _run_cmd(old_handler, ["preview", "s-1"])

    def dirty_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/sessions":
            return httpx.Response(
                200,
                json={"sessions": [_session(title="Bad\x1b[31m\u202eTitle\nFake", workspace_path="/tmp/web\nFAKE\tcol")]},
            )
        if request.url.path == "/api/sessions/s-1/preview":
            return httpx.Response(
                200,
                json={
                    "port": 5173,
                    "url": "http://127.0.0.1:5173/\u202e\nInjected",
                    "project_ports": [5173, True, "bad", 99999],  # type: ignore[list-item]
                    "allowed_origins": ["https://ok.example\u200b\tSpoof", " ", 123],
                },
            )
        return httpx.Response(
            200,
            json={
                "simulators": [
                    "bad",
                    {
                        "udid": "u-1\x1b[32m",
                        "name": "iPhone\nFake",
                        "runtime": "iOS\u202818.0",
                        "state": "Booted",
                    },
                ]
            },
        )

    code, out, err = _run_cmd(dirty_handler, ["preview", "s-1"])
    assert code == 0
    combined = out + err
    assert "\x1b" not in combined and "\u202e" not in combined and "\u200b" not in combined and "\u2028" not in combined
    assert "\nFake" not in combined and "\nFAKE" not in err and "\nInjected" not in combined
    assert "web\\u000aFAKE\\u0009col" in err
    assert "\\u202e" in out and "\\u200b" in out and "\\u2028" in out
    assert "iPhone\\u000aFake" in out
    assert "https://ok.example\\u200b\\u0009Spoof" in out
    assert "99999" not in out and "True" not in out and "bad" not in out

    code, jout, _ = _run_cmd(dirty_handler, ["preview", "s-1", "--json"])
    assert code == 0
    parsed = json.loads(jout)
    assert parsed["project_ports"] == [5173]
    assert parsed["allowed_origins"] == ["https://ok.example\u200b\tSpoof"]


def test_proof_freshness_exit_codes_and_edge_cases() -> None:
    calls: list[tuple[str, str]] = []

    def make_handler(
        proof_body: Any,
        changes_body: Any = None,
        *,
        proof_status: int = 200,
        changes_status: int = 200,
    ) -> Any:
        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.raw_path.decode("ascii").split("?", 1)[0]
            calls.append((request.method, path))
            if path == "/api/sessions":
                return httpx.Response(200, json={"sessions": [_session("s/1", title="Proof\u202eCheck")]})
            if path == "/api/sessions/s%2F1/proof":
                return httpx.Response(proof_status, json=proof_body)
            if path == "/api/sessions/s%2F1/changes":
                return httpx.Response(changes_status, json=changes_body if changes_body is not None else {})
            return httpx.Response(404, json={"detail": "Not Found"})

        return handler

    # Current proof matching facts.tree -> exit 0.
    calls.clear()
    current_body = {
        "before_url": "/api/sessions/s%2F1/proof/p_b",
        "after_url": "/api/sessions/s%2F1/proof/p_a",
        "recording_url": None,
        "before_tree": "tree0",
        "after_tree": "tree1",
        "is_stale": False,
        "captured_at": "2026-12-26T02:14:00Z",
        "had_sign_in": True,
    }
    code, out, _ = _run_cmd(make_handler(current_body, {"tree": "tree1"}), ["proof", "s/1"])
    assert code == 0
    assert all(method == "GET" for method, _ in calls)
    assert hyg_words.PROOF_CURRENT in out
    assert "before, after" in out
    assert "tree1" in out
    assert hyg_words.PROOF_SIGN_IN_WARN in out

    code, jout, jerr = _run_cmd(make_handler(current_body, {"tree": "tree1"}), ["proof", "s/1", "--json"])
    assert code == 0 and jerr == ""
    assert json.loads(jout) == {
        "session_id": "s/1",
        "status": "current",
        "has_proof": True,
        "is_stale": False,
        "before_url": "/api/sessions/s%2F1/proof/p_b",
        "after_url": "/api/sessions/s%2F1/proof/p_a",
        "recording_url": None,
        "before_tree": "tree0",
        "after_tree": "tree1",
        "current_tree": "tree1",
        "captured_at": "2026-12-26T02:14:00Z",
        "had_sign_in": True,
    }

    # Stale when facts.tree differs even if server returned is_stale=False.
    code, out, _ = _run_cmd(make_handler(current_body, {"tree": "tree2"}), ["proof", "s/1"])
    assert code == 1 and hyg_words.PROOF_STALE in out
    assert "tree1" in out and "tree2" in out

    code, jout, _ = _run_cmd(make_handler(current_body, {"tree": "tree2"}), ["proof", "s/1", "--json"])
    assert code == 1
    assert json.loads(jout)["status"] == "stale" and json.loads(jout)["is_stale"] is True

    # Stale when server sets is_stale=True even if after_tree equals current_tree.
    stale_server = {**current_body, "is_stale": True}
    code, jout, _ = _run_cmd(make_handler(stale_server, {"tree": "tree1"}), ["proof", "s/1", "--json"])
    assert code == 1 and json.loads(jout)["status"] == "stale"

    # Missing proof skips /changes and exits 1.
    calls.clear()
    empty_proof = {"before_url": None, "after_url": None, "recording_url": None, "is_stale": False}
    code, out, _ = _run_cmd(make_handler(empty_proof), ["proof", "s/1"])
    assert code == 1 and hyg_words.PROOF_MISSING in out
    assert all("/changes" not in path for _, path in calls)

    code, jout, _ = _run_cmd(make_handler(empty_proof), ["proof", "s/1", "--json"])
    assert code == 1 and json.loads(jout)["status"] == "missing" and json.loads(jout)["has_proof"] is False

    # Before-only proof skips /changes, stays current, and labels baseline clearly.
    calls.clear()
    before_only = {"before_url": "/api/sessions/s%2F1/proof/p_b", "before_tree": "tree0", "is_stale": "false"}
    code, out, _ = _run_cmd(make_handler(before_only, {"tree": "tree2"}), ["proof", "s/1"])
    assert code == 0 and hyg_words.PROOF_CURRENT in out
    assert f"{hyg_words.PROOF_BEFORE_TREE}: tree0" in out
    assert f"{hyg_words.PROOF_TREE}: tree0" not in out
    assert all("/changes" not in path for _, path in calls)
    code, jout, _ = _run_cmd(make_handler(before_only, {"tree": "tree2"}), ["proof", "s/1", "--json"])
    assert code == 0 and json.loads(jout)["status"] == "current" and json.loads(jout)["is_stale"] is False

    # Non-Git dir: proof skips /changes and relies on /proof recomputing folder_tree_digest.
    calls.clear()
    dir_proof = {**current_body, "after_tree": "dir:abc123", "is_stale": False}
    code, jout, jerr = _run_cmd(make_handler(dir_proof, changes_status=500, changes_body={}), ["proof", "s/1", "--json"])
    assert code == 0 and jerr == ""
    assert json.loads(jout)["status"] == "current"
    assert all("/changes" not in path for _, path in calls)

    # Non-Git folder (tree is None without is_git_repo) falls back cleanly to server is_stale without warnings.
    code, jout, jerr = _run_cmd(make_handler(current_body, {"tree": None}), ["proof", "s/1", "--json"])
    assert code == 0 and jerr == ""
    assert json.loads(jout)["current_tree"] is None and "changes_error" not in json.loads(jout)

    # Git repo where /changes returned tree: None (e.g. after has_no_copy) fails closed as unknown.
    code, out, _ = _run_cmd(make_handler(current_body, {"is_git_repo": True, "tree": None}), ["proof", "s/1"])
    assert code == 1 and hyg_words.PROOF_UNKNOWN in out
    code, jout, _ = _run_cmd(make_handler(current_body, {"is_git_repo": True, "tree": None}), ["proof", "s/1", "--json"])
    assert code == 1 and json.loads(jout)["status"] == "unknown" and json.loads(jout)["current_tree"] is None

    # /changes 500 without detail keeps stale verdict when server already marked stale, else fails closed.
    code, out, err = _run_cmd(make_handler(stale_server, changes_status=500, changes_body={}), ["proof", "s/1"])
    assert code == 1 and hyg_words.PROOF_STALE in out and "error 500" in err
    code, jout, jerr = _run_cmd(make_handler(stale_server, changes_status=500, changes_body={}), ["proof", "s/1", "--json"])
    assert code == 1 and jerr == ""
    parsed_fallback = json.loads(jout)
    assert parsed_fallback["status"] == "stale" and parsed_fallback["current_tree"] is None
    assert parsed_fallback["changes_error"] == "Hypergravity returned error 500."

    code, out, err = _run_cmd(make_handler(current_body, changes_status=404, changes_body={"detail": "Not Found"}), ["proof", "s/1"])
    assert code == 1 and hyg_words.PROOF_UNKNOWN in out and hyg_words.PREVIEW_UPDATE_MAC in err
    code, jout, jerr = _run_cmd(make_handler(current_body, changes_status=404, changes_body={"detail": "Not Found"}), ["proof", "s/1", "--json"])
    assert code == 1 and jerr == ""
    parsed_old = json.loads(jout)
    assert parsed_old["status"] == "unknown" and parsed_old["is_stale"] is False
    assert parsed_old["changes_error"] == hyg_words.PREVIEW_UPDATE_MAC

    code, jout, _ = _run_cmd(make_handler(current_body, changes_status=503, changes_body={}), ["proof", "s/1", "--json"])
    assert code == 1 and json.loads(jout)["status"] == "unknown"
    assert json.loads(jout)["changes_error"] == "Hypergravity returned error 503."

    # Malformed non-dict proof payload behaves as missing without crashing.
    code, jout, _ = _run_cmd(make_handler(["bad"]), ["proof", "s/1", "--json"])
    assert code == 1 and json.loads(jout)["status"] == "missing"

    # Auth, deleted session, permission, and unknown detail errors on /changes are not swallowed.
    for status, body, pattern in (
        (401, {"detail": "Unauthorized"}, "key changed"),
        (404, {"detail": "Session not found"}, "Session not found"),
        (403, {"detail": texts.INSUFFICIENT_RIGHTS}, texts.INSUFFICIENT_RIGHTS),
        (403, {"detail": "Custom forbidden"}, "Custom forbidden"),
        (403, {}, "error 403"),
        (409, {"detail": "Conflict", "question": "Allow?"}, "Conflict"),
        (500, {"detail": "boom"}, "boom"),
        (503, {"detail": texts.NO_SIMULATOR}, texts.NO_SIMULATOR),
    ):
        with pytest.raises(HygProblem, match=pattern):
            _run_cmd(make_handler(current_body, changes_status=status, changes_body=body), ["proof", "s/1"])

    # Older helper returning 404/405 on /proof raises update message.
    for status, detail in ((404, "Not Found"), (405, "Method Not Allowed")):
        with pytest.raises(HygProblem, match=hyg_words.PREVIEW_UPDATE_MAC):
            _run_cmd(make_handler({"detail": detail}, proof_status=status), ["proof", "s/1"])


def test_proof_refreshes_stale_verdict_after_changes_and_handles_concurrent_capture() -> None:
    def run_sequence(
        proofs: list[dict[str, Any]], changes_tree: str
    ) -> tuple[int, str, str, list[str]]:
        idx = 0
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal idx
            path = request.url.raw_path.decode("ascii").split("?", 1)[0]
            paths.append(path)
            if path == "/api/sessions":
                return httpx.Response(200, json={"sessions": [_session("s-1")]})
            if path == "/api/sessions/s-1/proof":
                body = proofs[min(idx, len(proofs) - 1)]
                idx += 1
                return httpx.Response(200, json=body)
            if path == "/api/sessions/s-1/changes":
                return httpx.Response(200, json={"is_git_repo": True, "tree": changes_tree})
            return httpx.Response(404, json={"detail": "Not Found"})

        code, out, err = _run_cmd(handler, ["proof", "s-1", "--json"])
        return code, out, err, paths

    base = {
        "before_url": "/api/sessions/s-1/proof/p_b",
        "after_url": "/api/sessions/s-1/proof/p_a",
        "recording_url": None,
        "before_tree": "tree1",
        "after_tree": "tree2",
        "captured_at": "2026-12-26T02:14:00Z",
        "had_sign_in": False,
    }
    # Stale facts.tree refreshed by /changes transitions /proof from stale to current.
    code, jout, _, paths = run_sequence([{**base, "is_stale": True}, {**base, "is_stale": False}], "tree2")
    assert code == 0
    assert json.loads(jout)["status"] == "current" and json.loads(jout)["is_stale"] is False
    assert paths == ["/api/sessions", "/api/sessions/s-1/proof", "/api/sessions/s-1/changes", "/api/sessions/s-1/proof"]

    # Concurrent newer capture replaced after_tree during the second fetch: trust refreshed verdict.
    newer = {**base, "after_tree": "tree3", "is_stale": False}
    code, jout, _, _ = run_sequence([{**base, "is_stale": True}, newer], "tree2")
    assert code == 0
    assert json.loads(jout)["status"] == "current" and json.loads(jout)["after_tree"] == "tree3"

    # Recording-only proof transitioning from stale to current after /changes refreshes facts.tree.
    rec = {
        "before_url": None,
        "after_url": None,
        "recording_url": "/api/sessions/s-1/proof/p_rec",
        "before_tree": None,
        "after_tree": None,
        "captured_at": "2026-12-26T02:14:00Z",
        "had_sign_in": False,
    }
    code, jout, _, paths = run_sequence([{**rec, "is_stale": True}, {**rec, "is_stale": False}], "tree2")
    assert code == 0
    assert json.loads(jout)["status"] == "current" and json.loads(jout)["is_stale"] is False
    assert paths.count("/api/sessions/s-1/proof") == 2


def test_name_it_blank_title_and_invalid_session_id() -> None:
    def blank_title_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/sessions":
            return httpx.Response(200, json={"sessions": [_session("s-1", title="   ", workspace_path="/tmp/harbor-web")]})
        if request.url.path == "/api/sessions/s-1/preview":
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"simulators": []})

    code, _, err = _run_cmd(blank_title_handler, ["preview", "s-1"])
    assert code == 0
    assert err.strip() == "s-1, harbor-web"

    out_buf, err_buf = io.StringIO(), io.StringIO()
    _, args, _ = read(["preview"])
    preview.name_it(
        Desk(None, Screen(out=out_buf, err=err_buf), None, args),  # type: ignore[arg-type]
        {"id": "   ", "title": "   ", "workspace_path": "/tmp/harbor-web"},
    )
    assert err_buf.getvalue().strip() == "harbor-web"

    for bad_id in ("", "   ", ".", "..", " s-1"):
        calls: list[str] = []

        def bad_id_handler(request: httpx.Request, sid: str = bad_id, seen: list[str] = calls) -> httpx.Response:
            seen.append(request.url.path)
            if request.url.path == "/api/sessions":
                return httpx.Response(200, json={"sessions": [_session(sid, title="Bad")]})
            raise AssertionError(f"unexpected path: {request.url.path}")

        for cmd in (["preview", "Bad"], ["proof", "Bad"]):
            calls.clear()
            with pytest.raises(HygProblem, match=hyg_words.LINK_BAD_SESSION_ID):
                _run_cmd(bad_id_handler, cmd)
            assert calls == ["/api/sessions"]


def test_proof_recording_only_refreshes_after_changes_and_uses_60s_timeout() -> None:
    calls: list[tuple[str, str]] = []
    proof_reads = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal proof_reads
        path = request.url.raw_path.decode("ascii").split("?", 1)[0]
        calls.append((request.method, path))
        if path == "/api/sessions":
            return httpx.Response(200, json={"sessions": [_session("s-1", workspace_path="/tmp/web\nFAKE\tcol")]})
        if path == "/api/sessions/s-1/proof":
            proof_reads += 1
            return httpx.Response(
                200,
                json={
                    "before_url": None,
                    "after_url": None,
                    "recording_url": "/api/sessions/s-1/proof/p_rec",
                    "before_tree": None,
                    "after_tree": None,
                    "is_stale": proof_reads >= 2,
                    "captured_at": "2026-12-26T02:14:00Z",
                    "had_sign_in": False,
                },
            )
        if path == "/api/sessions/s-1/changes":
            return httpx.Response(200, json={"tree": "tree2"})
        return httpx.Response(404, json={"detail": "Not Found"})

    code, out, err = _run_cmd(handler, ["proof", "s-1"])
    assert code == 1 and proof_reads == 2
    assert hyg_words.PROOF_STALE in out
    assert "\nFAKE" not in err and "web\\u000aFAKE\\u0009col" in err
    assert calls == [
        ("GET", "/api/sessions"),
        ("GET", "/api/sessions/s-1/proof"),
        ("GET", "/api/sessions/s-1/changes"),
        ("GET", "/api/sessions/s-1/proof"),
    ]

    # Verify /changes is requested with a 60 s timeout matching keeper.look.
    limits: dict[str, float | None] = {}

    class RecordingMac:
        async def get(self, path: str, **more: Any) -> Any:
            limits[path] = more.get("limit")
            if path == "/api/sessions":
                return {"sessions": [_session("s-1")]}
            if path == "/api/sessions/s-1/proof":
                return {"after_url": "/api/sessions/s-1/proof/p_a", "after_tree": "t1", "is_stale": False}
            if path == "/api/sessions/s-1/changes":
                return {"tree": "t1"}
            raise AssertionError(path)

    _, args, _ = read(["proof", "s-1", "--json"])
    out_buf = io.StringIO()
    code = asyncio.run(proof.proof(Desk(RecordingMac(), Screen(out=out_buf, err=io.StringIO()), None, args)))  # type: ignore[arg-type]
    assert code == 0
    assert limits["/api/sessions/s-1/changes"] == 60


def test_real_fastapi_app_preview_and_proof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proj = (tmp_path / "site").resolve()
    proj.mkdir()
    index_file = proj / "index.html"
    index_file.write_text("<h1>v1</h1>\n", encoding="utf-8")

    db_path = tmp_path / "home" / "test.db"
    monkeypatch.setenv("HYPERGRAVITY_DB", str(db_path))

    async def _sim_run(argv: list[str], _timeout: float) -> tuple[int, str, str]:
        devices = {
            "com.apple.CoreSimulator.SimRuntime.iOS-18-0": [
                {"udid": SIM_BOOTED_FREE, "name": "iPhone 16", "state": "Booted", "isAvailable": True},
                {"udid": SIM_SHUTDOWN, "name": "iPhone SE", "state": "Shutdown", "isAvailable": True},
            ]
        }
        if argv[:4] == ["xcrun", "simctl", "list", "devices"]:
            return 0, json.dumps({"devices": devices}), ""
        return 1, "", "unexpected"

    app = create_app(
        config=ServerConfig(token=KEY, default_workspace=str(tmp_path)),
        db=Database(db_path),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
        mac_app_secret=MAC_SECRET,
        simulators=SimulatorService(run_cmd=_sim_run, accessibility_check=lambda: True),
    )

    class FakeProjects:
        async def running(self, projects: list[str] | None = None) -> list[Program]:
            return [
                Program(
                    pid=4242,
                    started_at="2026-12-26T00:00:00Z",
                    seconds=10,
                    name="vite",
                    command="vite",
                    folder=str(proj),
                    project=str(proj),
                    session=None,
                    ports=[5173],
                    cpu=0.0,
                    memory=1024,
                    is_agent=False,
                    is_left_over=False,
                    runs_away=False,
                )
            ]

    async def run() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
                base_url="http://mac",
                headers={"Authorization": f"Bearer {KEY}"},
            ) as http,
        ):
            created = await http.post("/api/sessions", json={"title": "Site", "workspace_path": str(proj)})
            assert created.status_code == 200, created.text
            sid = created.json()["id"]
            app.state.work.projects = FakeProjects()
            app.state.work.record_of(sid).allowed_origins = ["https://docs.stripe.com"]

            async with Mac("http://mac", KEY, client=http) as mac:
                _, p_args, _ = read(["preview", sid, "--json"])
                pout = io.StringIO()
                pcode = await preview.preview(Desk(mac, Screen(out=pout, err=io.StringIO()), None, p_args))
                assert pcode == 0
                pdata = json.loads(pout.getvalue())
                assert pdata["url"] == "http://127.0.0.1:5173"
                assert pdata["allowed_origins"] == ["https://docs.stripe.com"]
                assert [s["udid"] for s in pdata["booted_simulators"]] == [SIM_BOOTED_FREE]

                _, pr_args, _ = read(["proof", sid, "--json"])
                miss_out = io.StringIO()
                miss_code = await proof.proof(Desk(mac, Screen(out=miss_out, err=io.StringIO()), None, pr_args))
                assert miss_code == 1 and json.loads(miss_out.getvalue())["status"] == "missing"

                digest = folder_tree_digest(proj)
                uploaded = await http.post(
                    f"/api/sessions/{sid}/proof",
                    json={"kind": "after", "tree": digest, "data_url": _jpeg_data_url(), "had_sign_in": False},
                    headers={MAC_APP_HEADER: MAC_SECRET},
                )
                assert uploaded.status_code == 200, uploaded.text

                cur_out = io.StringIO()
                cur_code = await proof.proof(Desk(mac, Screen(out=cur_out, err=io.StringIO()), None, pr_args))
                assert cur_code == 0 and json.loads(cur_out.getvalue())["status"] == "current"

                index_file.write_text("<h1>v2 updated</h1>\n", encoding="utf-8")
                stale_out = io.StringIO()
                stale_code = await proof.proof(Desk(mac, Screen(out=stale_out, err=io.StringIO()), None, pr_args))
                assert stale_code == 1 and json.loads(stale_out.getvalue())["status"] == "stale"

    asyncio.run(run())


def test_cli_entrypoint_json_exit_codes_and_help(tmp_path: Path) -> None:
    state: dict[str, Any] = {
        "proof": {"before_url": None, "after_url": None, "recording_url": None, "is_stale": False},
        "changes": {"tree": "t1"},
    }

    class FakeHelper(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            if path == "/health":
                body: Any = {"server_id": "srv-1"}
            elif path == "/api/sessions":
                body = {"sessions": [_session(workspace_path=str(tmp_path))]}
            elif path == "/api/sessions/s-1/preview":
                body = {
                    "port": 5173,
                    "url": "http://127.0.0.1:5173",
                    "project_ports": [5173],
                    "allowed_origins": ["https://docs.stripe.com"],
                    "simulator_udid": None,
                    "has_mac_view": True,
                }
            elif path == "/api/simulators":
                body = {"simulators": [{"udid": SIM_BOOTED_FREE, "name": "iPhone 16", "runtime": "iOS 18.0", "state": "Booted", "is_free": True}]}
            elif path == "/api/sessions/s-1/proof":
                body = state["proof"]
            elif path == "/api/sessions/s-1/changes":
                body = state["changes"]
            else:
                self.send_response(404)
                self.end_headers()
                return
            data = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_: Any) -> None: ...

    server = HTTPServer(("127.0.0.1", 0), FakeHelper)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        cfg = tmp_path / "config.json"
        cfg.write_text(json.dumps({"token": "t" * 32, "server_id": "srv-1", "port": server.server_port}), encoding="utf-8")
        server_dir = Path(__file__).resolve().parents[1]
        env = {
            **needed(tmp_path),
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path),
            "PYTHONPATH": str(server_dir),
            "HYPERGRAVITY_CONFIG": str(cfg),
            "HYPERGRAVITY_DB": str(tmp_path / "fake.db"),
        }

        prev = subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", "preview", "--json"],
            env=env, cwd=tmp_path, text=True, capture_output=True, timeout=20,
        )
        assert prev.returncode == 0, prev.stderr
        assert json.loads(prev.stdout)["url"] == "http://127.0.0.1:5173"
        assert len(json.loads(prev.stdout)["booted_simulators"]) == 1

        missing = subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", "proof", "--json"],
            env=env, cwd=tmp_path, text=True, capture_output=True, timeout=20,
        )
        assert missing.returncode == 1, missing.stderr
        assert json.loads(missing.stdout)["status"] == "missing"

        state["proof"] = {
            "before_url": "/api/sessions/s-1/proof/p_b",
            "after_url": "/api/sessions/s-1/proof/p_a",
            "recording_url": None,
            "before_tree": "t0",
            "after_tree": "t1",
            "is_stale": False,
            "captured_at": "2026-12-26T02:14:00Z",
            "had_sign_in": False,
        }
        current = subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", "proof", "--json"],
            env=env, cwd=tmp_path, text=True, capture_output=True, timeout=20,
        )
        assert current.returncode == 0, current.stderr
        assert json.loads(current.stdout)["status"] == "current"

        state["changes"] = {"tree": "t2"}
        stale = subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", "proof", "--json"],
            env=env, cwd=tmp_path, text=True, capture_output=True, timeout=20,
        )
        assert stale.returncode == 1, stale.stderr
        assert json.loads(stale.stdout)["status"] == "stale"

        helped = subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", "help", "all"],
            env=env, cwd=tmp_path, text=True, capture_output=True, timeout=20,
        )
        assert helped.returncode == 0
        assert hyg_words.HELP_PREVIEW in helped.stdout
    finally:
        server.shutdown()
        server.server_close()
