"""Tests for default keybindings manifest, validator rules, storage, and /api/keys routes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from support.rights import has_rights, open_to_others

from hypergravity_server import keys_api, words
from hypergravity_server.config import decode_key, load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.keys_api import (
    KeyBinding,
    get_default_keybindings_path,
    get_keybindings_path,
    load_default_keybindings,
    validate_bindings,
)
from hypergravity_server.main import create_app
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient


@pytest.fixture(autouse=True)
def _on_a_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    """The keys of the Mac hold on every computer that runs these tests."""
    monkeypatch.setattr(keys_api, "IS_MAC", True)


def _binding(
    command: str,
    key: str | None,
    modifiers: tuple[str, ...] = (),
    when: str = "everywhere",
) -> KeyBinding:
    return KeyBinding(command=command, key=key, modifiers=modifiers, when=when)


def test_default_manifest_is_valid_and_mirrors_terminal_table() -> None:
    defaults = load_default_keybindings()
    assert validate_bindings(defaults) == []
    by_id = {entry.command: entry for entry in defaults}
    assert len(by_id) == len(defaults)

    expected = {
        "changes": ("1", ("command", "option"), "everywhere"),
        "plan": ("2", ("command", "option"), "everywhere"),
        "files": ("3", ("command", "option"), "everywhere"),
        "checks": ("4", ("command", "option"), "everywhere"),
        "env": ("5", ("command", "option"), "everywhere"),
        "agreed": ("6", ("command", "option"), "everywhere"),
        "preview": ("7", ("command", "option"), "everywhere"),
        "terminal": ("`", ("control",), "everywhere"),
        "whyLine": ("y", ("command", "option"), "everywhere"),
        "rules": ("r", ("command", "control"), "everywhere"),
        "decisions": ("j", ("command", "option"), "everywhere"),
        "dictate": ("m", ("command", "option"), "everywhere"),
        "readAloud": ("l", ("command", "control"), "everywhere"),
        "thisMac": ("0", ("command",), "everywhere"),
        "listOrder": ("g", ("command", "option"), "everywhere"),
        "later": ("l", ("command", "shift"), "everywhere"),
        "archive": ("e", ("command", "shift"), "everywhere"),
        "previousSession": ("up", ("command", "option"), "everywhere"),
        "nextSession": ("down", ("command", "option"), "everywhere"),
        "send": ("return", (), "composer"),
    }
    for command, (key, modifiers, when) in expected.items():
        assert by_id[command] == _binding(command, key, modifiers, when), command


_ALL_CONTEXTS = ("everywhere", "composer", "changes", "files", "checks", "list")
_RESERVED_KEYS = (
    ("q", ("command",)),
    ("h", ("command",)),
    ("h", ("command", "option")),
    ("w", ("command",)),
    ("m", ("command",)),
    (",", ("command",)),
    ("f", ("command", "control")),
    ("tab", ("command",)),
    ("tab", ("command", "shift")),
    ("space", ("command",)),
    ("space", ("control",)),
    ("space", ("command", "control")),
)
_FIXED_MENU_KEYS = (
    ("f", ("command",)),
    ("f", ("command", "option")),
    ("g", ("command",)),
    ("g", ("command", "shift")),
    ("e", ("command",)),
    ("0", ("command", "option")),
    *( (str(digit), ("command",)) for digit in range(1, 10) ),
)
_EDITING_KEYS = (
    ("e", ("option",)),
    ("n", ("option", "shift")),
    ("z", ("command",)),
    ("z", ("command", "shift")),
    ("x", ("command",)),
    ("c", ("command",)),
    ("v", ("command",)),
    ("a", ("command",)),
)
_EDITING_CONTEXTS = ("everywhere", "composer", "files")


def test_reserved_escape_and_fixed_menu_keys_rejected() -> None:
    for key, modifiers in _RESERVED_KEYS:
        for when in ("everywhere", "list"):
            issues = validate_bindings([_binding("changes", key, modifiers, when)])
            assert [issue["code"] for issue in issues] == ["reserved"], (key, modifiers, when)

    for modifiers in ((), ("command",), ("option",)):
        for when in _ALL_CONTEXTS:
            issues = validate_bindings([_binding("changes", "escape", modifiers, when)])
            assert [issue["code"] for issue in issues] == ["escape"], (modifiers, when)

    for key, modifiers in _FIXED_MENU_KEYS:
        for when in ("everywhere", "changes"):
            issues = validate_bindings([_binding("changes", key, modifiers, when)])
            assert [issue["code"] for issue in issues] == ["fixed_menu"], (key, modifiers, when)


def test_editing_keys_enforced_by_context() -> None:
    for key, modifiers in _EDITING_KEYS:
        for when in _ALL_CONTEXTS:
            issues = validate_bindings([_binding("changes", key, modifiers, when)])
            if when in _EDITING_CONTEXTS:
                assert [issue["code"] for issue in issues] == ["editing"], (key, modifiers, when)
            else:
                assert issues == [], (key, modifiers, when)


def test_non_printing_and_bare_key_rules() -> None:
    for key in ("a", "1", ".", "/", "`", "space", "tab"):
        for when in _ALL_CONTEXTS:
            issues = validate_bindings([_binding("changes", key, (), when)])
            assert [issue["code"] for issue in issues] == ["modifier_required"], (key, when)

    for key in ("a", "return", "delete", "up", "space"):
        issues = validate_bindings([_binding("changes", key, ("shift",), "list")])
        assert [issue["code"] for issue in issues] == ["modifier_required"], key

    for when in _ALL_CONTEXTS:
        issues = validate_bindings([_binding("send", "return", (), when)])
        if when in ("composer", "list", "checks"):
            assert issues == [], when
        else:
            assert [issue["code"] for issue in issues] == ["context_restricted"], when

        issues = validate_bindings([_binding("delete", "delete", (), when)])
        if when == "list":
            assert issues == [], when
        else:
            assert [issue["code"] for issue in issues] == ["context_restricted"], when

        for arrow in ("up", "down", "left", "right"):
            issues = validate_bindings([_binding("nextSession", arrow, (), when)])
            if when in ("list", "checks"):
                assert issues == [], (arrow, when)
            else:
                assert [issue["code"] for issue in issues] == ["context_restricted"], (arrow, when)

    assert validate_bindings([_binding("changes", "space", ("option",), "everywhere")]) == []


def test_direct_keybinding_normalizes_key_and_modifiers() -> None:
    upper = _binding("changes", "D", ("option", "command", "command"), "everywhere")
    assert upper.to_dict() == {
        "command": "changes",
        "key": "d",
        "modifiers": ["command", "option"],
        "when": "everywhere",
    }

    assert [i["code"] for i in validate_bindings([_binding("changes", "Q", ("command",), "everywhere")])] == ["reserved"]
    assert [i["code"] for i in validate_bindings([_binding("changes", "esc", (), "everywhere")])] == ["escape"]
    assert validate_bindings([_binding("changes", "uparrow", (), "list")]) == []
    assert [
        i["code"]
        for i in validate_bindings([
            _binding("changes", "D", ("command",), "everywhere"),
            _binding("files", "d", ("command",), "everywhere"),
        ])
    ] == ["clash"]
    assert [i["code"] for i in validate_bindings([_binding("changes", "bogus", ("command",), "everywhere")])] == ["invalid_key"]
    assert [i["code"] for i in validate_bindings([_binding("changes", "d", ("hyper",), "everywhere")])] == ["invalid_key"]


def test_rejected_bindings_do_not_cause_false_clashes() -> None:
    return_issues = validate_bindings([
        _binding("newSession", "return", (), "everywhere"),
        _binding("send", "return", (), "composer"),
    ])
    assert [(issue["code"], issue["command"]) for issue in return_issues] == [
        ("context_restricted", "newSession")
    ]

    editing_issues = validate_bindings([
        _binding("newSession", "z", ("command",), "everywhere"),
        _binding("files", "z", ("command",), "changes"),
    ])
    assert [(issue["code"], issue["command"]) for issue in editing_issues] == [
        ("editing", "newSession")
    ]


@pytest.mark.asyncio
async def test_loads_packaged_manifest_when_repo_path_is_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = get_default_keybindings_path()
    packaged = tmp_path / "pkg" / "default-keybindings.json"
    packaged.parent.mkdir(parents=True)
    packaged.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(keys_api, "PACKAGED_KEYBINDINGS_PATH", packaged)
    monkeypatch.setattr(keys_api, "DEFAULT_KEYBINDINGS_PATH", tmp_path / "missing" / "default-keybindings.json")

    assert get_default_keybindings_path() == packaged
    defaults = load_default_keybindings()
    assert len(defaults) > 0
    assert validate_bindings(defaults) == []

    config = load_or_create_config()
    config.default_workspace = str(tmp_path)
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    app = create_app(
        config=config,
        db=Database(tmp_path / "packaged.db"),
        lmstudio=models,
        enable_mdns=False,
        enable_wormhole=False,
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers={"Authorization": f"Bearer {config.token}"},
        ) as mac,
    ):
        reply = await mac.get("/api/keys")
        assert reply.status_code == 200
        assert len(reply.json()["defaults"]) == len(defaults)


def test_context_overlap_and_unbinding() -> None:
    disjoint = [
        _binding("changes", "d", ("command", "option"), "changes"),
        _binding("files", "d", ("command", "option"), "files"),
        _binding("send", "return", (), "composer"),
        _binding("checks", "return", (), "checks"),
    ]
    assert validate_bindings(disjoint) == []

    overlapping = [
        _binding("changes", "d", ("command", "option"), "everywhere"),
        _binding("files", "d", ("command", "option"), "changes"),
    ]
    issues = validate_bindings(overlapping)
    assert len(issues) == 1
    assert issues[0]["code"] == "clash"
    assert issues[0]["command"] == "files"
    assert issues[0]["conflicting_command"] == "changes"
    assert issues[0]["conflicting_context"] == "everywhere"

    unbound = [
        _binding("changes", None, (), "everywhere"),
        _binding("files", None, (), "everywhere"),
    ]
    assert validate_bindings(unbound) == []


@pytest.mark.asyncio
async def test_api_keys_routes_permissions_and_atomic_storage(tmp_path: Path) -> None:
    config = load_or_create_config()
    config.default_workspace = str(tmp_path)
    listener = free_socket()
    port = listener.getsockname()[1]
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    app = create_app(
        config=config,
        db=Database(tmp_path / "test.db"),
        lmstudio=models,
        enable_mdns=False,
        enable_wormhole=False,
        network=listener,
    )
    bearer = {"Authorization": f"Bearer {config.token}"}
    key_path = get_keybindings_path()
    open_to_others(key_path.parent)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=bearer,
        ) as mac,
    ):
        books = app.state.devices
        look_phone = await DoorPhone.connect(
            Keys(decode_key(books.public_key), decode_key(books.invite(rights="look"))),
            port,
        )
        all_phone = await DoorPhone.connect(
            Keys(decode_key(books.public_key), decode_key(books.invite(rights="all"))),
            port,
        )

        initial = await mac.get("/api/keys")
        assert initial.status_code == 200
        body = initial.json()
        assert body["version"] == 1
        assert body["path"] == str(key_path)
        assert body["overrides"] == []
        assert body["issues"] == []
        assert body["clashes"] == []
        assert body["error"] is None
        assert len(body["bindings"]) == len(body["defaults"])
        assert not key_path.exists()

        # Phones may read merged bindings (look), never write (mac_only).
        for phone in (look_phone, all_phone):
            reply = await phone.get("/api/keys")
            assert reply.status == 200
            denied = await phone.request(
                "PUT",
                "/api/keys",
                json={"version": 1, "bindings": []},
            )
            assert denied.status == 403
            assert denied.json() == {"detail": words.MAC_ONLY}

        # Valid overrides normalize modifiers/case, free replaced defaults, and write 0600 atomically.
        valid_payload = {
            "version": 1,
            "bindings": [
                {"command": "changes", "key": "D", "modifiers": ["option", "command"], "when": "everywhere"},
                {"command": "send", "key": "enter", "modifiers": ["control"], "when": "composer"},
                {"command": "files", "key": None, "modifiers": [], "when": "everywhere"},
                {"command": "checks", "key": "1", "modifiers": ["command", "option"], "when": "everywhere"},
            ],
        }
        saved = await mac.put("/api/keys", json=valid_payload)
        assert saved.status_code == 200, saved.text
        saved_body = saved.json()
        assert saved_body["issues"] == []
        assert saved_body["clashes"] == []
        assert saved_body["overrides"] == [
            {"command": "changes", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"},
            {"command": "send", "key": "return", "modifiers": ["control"], "when": "composer"},
            {"command": "files", "key": None, "modifiers": [], "when": "everywhere"},
            {"command": "checks", "key": "1", "modifiers": ["command", "option"], "when": "everywhere"},
        ]
        effective = {entry["command"]: entry for entry in saved_body["bindings"]}
        assert effective["changes"]["key"] == "d"
        assert effective["send"]["modifiers"] == ["control"]
        assert effective["files"]["key"] is None
        assert effective["checks"]["key"] == "1"

        assert key_path.exists()
        assert has_rights(key_path, 0o600)
        leftover_tmps = [p for p in key_path.parent.iterdir() if p.name.endswith(".tmp")]
        assert leftover_tmps == []
        previous_bytes = key_path.read_bytes()

        # Invalid PUTs all return the same 422 JSON shape and never touch the previous file.
        invalid_payloads: list[Any] = [
            {"version": 2, "bindings": []},
            {"version": True, "bindings": []},
            {"version": "1", "bindings": []},
            {"version": 1, "bindings": {}},
            {},
            [],
            {"version": 1, "bindings": [{"command": "changes", "key": "q", "modifiers": ["command"], "when": "everywhere"}]},
            {"version": 1, "bindings": [{"command": "changes", "key": "escape", "modifiers": [], "when": "everywhere"}]},
            {"version": 1, "bindings": [{"command": "changes", "key": "z", "modifiers": ["command"], "when": "composer"}]},
            {"version": 1, "bindings": [{"command": "changes", "key": "f", "modifiers": ["command"], "when": "everywhere"}]},
            {"version": 1, "bindings": [{"command": "changes", "key": "a", "modifiers": [], "when": "everywhere"}]},
            {"version": 1, "bindings": [{"command": "changes", "key": "delete", "modifiers": [], "when": "composer"}]},
            {"version": 1, "bindings": [{"command": "newSession", "key": "return", "modifiers": [], "when": "everywhere"}]},
            {"version": 1, "bindings": [{"command": "changes", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"}, {"command": "files", "key": "d", "modifiers": ["command", "option"], "when": "changes"}]},
            {"version": 1, "bindings": [{"command": "changes", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"}, {"command": "changes", "key": "b", "modifiers": ["command", "option"], "when": "everywhere"}]},
            {"version": 1, "bindings": [{"command": "noSuchCommand", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"}]},
            {"version": 1, "bindings": [{"command": "changes", "key": "d", "modifiers": ["super"], "when": "everywhere"}]},
            {"version": 1, "bindings": [{"command": "changes", "key": "d", "modifiers": ["command"], "when": "sidebar"}]},
            {"version": 1, "bindings": [{"command": "changes", "key": "", "modifiers": ["command"], "when": "everywhere"}]},
        ]
        for bad in invalid_payloads:
            reply = await mac.put("/api/keys", json=bad)
            assert reply.status_code == 422, bad
            err_body = reply.json()
            assert isinstance(err_body["detail"], str) and err_body["detail"], bad
            assert isinstance(err_body["issues"], list) and err_body["issues"], bad
            assert isinstance(err_body["clashes"], list), bad
            if bad == {"version": 1, "bindings": [{"command": "newSession", "key": "return", "modifiers": [], "when": "everywhere"}]}:
                assert [issue["code"] for issue in err_body["issues"]] == ["context_restricted"]
                assert err_body["clashes"] == []
            assert key_path.read_bytes() == previous_bytes

        malformed = await mac.put(
            "/api/keys",
            content=b"{not valid json",
            headers={"Content-Type": "application/json"},
        )
        assert malformed.status_code == 422
        assert isinstance(malformed.json()["detail"], str) and malformed.json()["detail"]
        assert isinstance(malformed.json()["issues"], list) and malformed.json()["issues"]
        assert key_path.read_bytes() == previous_bytes

        # Hand-edited file with a clash reports it cleanly via GET.
        key_path.write_text(
            json.dumps({
                "version": 1,
                "bindings": [
                    {"command": "changes", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"},
                    {"command": "files", "key": "d", "modifiers": ["command", "option"], "when": "changes"},
                    {"command": "futureCommand", "key": "b", "modifiers": ["command", "option"], "when": "everywhere"},
                ],
            }),
            encoding="utf-8",
        )
        clashed = await mac.get("/api/keys")
        assert clashed.status_code == 200
        clashed_body = clashed.json()
        assert clashed_body["error"] is None
        assert len(clashed_body["clashes"]) == 1
        assert clashed_body["clashes"][0]["command"] == "files"
        assert clashed_body["clashes"][0]["conflicting_command"] == "changes"

        # One bad entry keeps valid custom overrides active and surfaces the parse issue.
        key_path.write_text(
            json.dumps({
                "version": 1,
                "bindings": [
                    {"command": "changes", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"},
                    {"command": "terminal", "key": "t", "modifiers": ["hyper"], "when": "everywhere"},
                ],
            }),
            encoding="utf-8",
        )
        partial = await mac.get("/api/keys")
        assert partial.status_code == 200
        partial_body = partial.json()
        assert partial_body["error"] == words.KEYBINDINGS_LOAD_FAILED
        assert partial_body["overrides"] == [
            {"command": "changes", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"},
        ]
        partial_effective = {entry["command"]: entry for entry in partial_body["bindings"]}
        assert partial_effective["changes"]["key"] == "d"
        assert partial_effective["terminal"]["key"] == "`"
        assert [(issue["code"], issue["command"]) for issue in partial_body["issues"]] == [
            ("invalid_key", "terminal")
        ]

        # Wrong version or non-list bindings falls back to defaults.
        for bad_disk in ({"version": 2, "bindings": []}, {"version": 1, "bindings": {}}):
            key_path.write_text(json.dumps(bad_disk), encoding="utf-8")
            fallback = await mac.get("/api/keys")
            assert fallback.status_code == 200
            fallback_body = fallback.json()
            assert fallback_body["error"] == words.KEYBINDINGS_LOAD_FAILED
            assert fallback_body["overrides"] == []
            assert fallback_body["bindings"] == fallback_body["defaults"]

        # Corrupt JSON on disk falls back to defaults and reports the error.
        key_path.write_text("{not valid json", encoding="utf-8")
        broken = await mac.get("/api/keys")
        assert broken.status_code == 200
        broken_body = broken.json()
        assert broken_body["error"] == words.KEYBINDINGS_LOAD_FAILED
        assert broken_body["overrides"] == []
        assert broken_body["bindings"] == broken_body["defaults"]

        # Resetting clears overrides atomically.
        reset = await mac.put("/api/keys", json={"version": 1, "bindings": []})
        assert reset.status_code == 200
        assert reset.json()["overrides"] == []
        assert reset.json()["bindings"] == reset.json()["defaults"]
        assert has_rights(key_path, 0o600)

        await look_phone.leave()
        await all_phone.leave()


def test_installed_helpers_include_the_shared_defaults():
    import tomllib

    root = Path(__file__).resolve().parents[2]
    manifest = "shared/Resources/default-keybindings.json"
    destination = "hypergravity_server/default-keybindings.json"
    build = (root / "mac/make-app.sh").read_text()
    assert f'cp "$MAC/../{manifest}" "$LIBRARY/site-packages/{destination}"' in build
    config = tomllib.loads((root / "server/pyproject.toml").read_text())
    wheel = config["tool"]["hatch"]["build"]["targets"]["wheel"]
    assert wheel["force-include"][f"../{manifest}"] == destination
    pc = "default-keybindings-windows.json"
    assert wheel["force-include"][f"../shared/Resources/{pc}"] == f"hypergravity_server/{pc}"
    assert (root / manifest).samefile(keys_api.DEFAULT_KEYBINDINGS_PATH)


def test_windows_defaults_are_valid_and_cover_every_command(monkeypatch: pytest.MonkeyPatch) -> None:
    mac = {entry.command: entry for entry in load_default_keybindings()}
    monkeypatch.setattr(keys_api, "IS_MAC", False)
    defaults = load_default_keybindings()
    assert validate_bindings(defaults) == []
    assert [entry.command for entry in defaults] == list(mac)
    assert all(entry.when == mac[entry.command].when for entry in defaults)
    # The Windows key belongs to Windows.
    assert all("control" not in entry.modifiers for entry in defaults)
    by_id = {entry.command: entry for entry in defaults}
    assert keys_api.format_keys(by_id["nextSession"].key, by_id["nextSession"].modifiers) == "Ctrl+Alt+Down"
    assert keys_api.format_keys(by_id["steerNow"].key, by_id["steerNow"].modifiers) == "Ctrl+Enter"


@pytest.mark.parametrize(
    ("key", "modifiers"),
    [("space", ("option", "shift")), ("space", ("command", "option")), ("escape", ("command", "option")), ("w", ("command",)), ("e", ("control",))],
)
def test_windows_keeps_its_own_keys(monkeypatch: pytest.MonkeyPatch, key: str, modifiers: tuple[str, ...]) -> None:
    monkeypatch.setattr(keys_api, "IS_MAC", False)
    issues = validate_bindings([_binding("newSession", key, modifiers)])
    assert [issue["command"] for issue in issues] == ["newSession"]
