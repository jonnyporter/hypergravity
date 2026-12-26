"""Encrypted MCP and web secrets store and global scrubber feeding `Nets`."""

from __future__ import annotations

import json
import logging
import os
import secrets
import stat
import subprocess
import threading
import time
from pathlib import Path

import pytest

from hypergravity_server import mcp_secrets
from hypergravity_server.files import keeping
from hypergravity_server.files import net as net_mod
from hypergravity_server.files.net import Nets, get_global_values, set_global_values
from hypergravity_server.mcp_secrets import (
    McpSecrets,
    RedactingFilter,
    SecretStoreError,
    SecretValues,
    WEB_SCOPE,
    default_secrets_dir,
    origin_of,
    same_origin,
)

KEY = bytes(range(32))
TOKEN = "lin_api_MARKED0123456789abcdef"
ACCESS = "oauth_at_MARKED_0123456789xyz"
REFRESH = "oauth_rt_MARKED_9876543210abc"
CLIENT_ID = "public-client-id-1234"


def make_store(tmp_path: Path, key: bytes | None = KEY, scrubber: SecretValues | None = None) -> McpSecrets:
    return McpSecrets(tmp_path / "tools-secrets", key=lambda: key, scrubber=scrubber or SecretValues())


def test_secrets_are_encrypted_with_private_modes_and_no_prune(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    names = store.set_server_header("srv_linear", "Authorization", f"Bearer {TOKEN}")
    assert names == ["Authorization"]
    assert store.set_server_env("srv_linear", {"LINEAR_TOKEN": "env_secret_MARKED_999"}) == [
        "Authorization",
        "LINEAR_TOKEN",
    ]
    assert store.set_server_oauth(
        "srv_linear",
        {"access_token": ACCESS, "refresh_token": REFRESH, "client_id": CLIENT_ID, "token_type": "Bearer"},
    ) == ["Authorization", "LINEAR_TOKEN", "oauth"]
    store.set_web_key("web_secret_MARKED_4242")

    assert not hasattr(store, "prune")
    files = [path for path in store.folder.iterdir() if path.is_file() and not path.name.startswith(".")]
    assert len(files) == 2
    assert {stat.S_IMODE(file.stat().st_mode) for file in store.folder.iterdir() if file.is_file()} == {0o600}
    assert stat.S_IMODE(store.folder.stat().st_mode) == 0o700
    raw = b"".join(file.name.encode() + file.read_bytes() for file in files)
    for leaked in (b"srv_linear", b"Authorization", b"MARKED", TOKEN.encode(), ACCESS.encode(), KEY, KEY.hex().encode()):
        assert leaked not in raw

    # Age past 30 days does not affect stored secrets.
    old = time.time() - 90 * 24 * 3600
    for file in files:
        os.utime(file, (old, old))
    assert store.get_web_key() == "web_secret_MARKED_4242"
    saved = store.get_server_secrets("srv_linear")
    assert saved is not None
    assert saved["headers"] == {"Authorization": f"Bearer {TOKEN}"}
    assert saved["env"] == {"LINEAR_TOKEN": "env_secret_MARKED_999"}
    assert store.get_server_oauth("srv_linear")["refresh_token"] == REFRESH  # type: ignore[index]


def test_writes_are_nonce_randomized_and_corrupt_or_wrong_key_keeps_file(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    store.set_web_key("web_secret_first_12345")
    file = next(path for path in store.folder.iterdir() if not path.name.startswith("."))
    first = file.read_bytes()
    store.set_web_key("web_secret_first_12345")
    second = file.read_bytes()
    assert first != second

    other = make_store(tmp_path, key=bytes(32))
    with pytest.raises(SecretStoreError):
        other.get_web_key()
    assert store.get_web_key() == "web_secret_first_12345"

    for broken in (second[:-1] + bytes([second[-1] ^ 1]), second[:10], b""):
        file.write_bytes(broken)
        with pytest.raises(SecretStoreError):
            store.get_web_key()
    assert file.exists()


def test_swapping_encrypted_files_fails_decrypt(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    store.set_web_key("web_key_1234567890")
    store.set_server_header("srv_one", "X-Key", "srv_key_1234567890")
    one, two = sorted(path for path in store.folder.iterdir() if not path.name.startswith("."))
    one_bytes, two_bytes = one.read_bytes(), two.read_bytes()
    one.write_bytes(two_bytes)
    two.write_bytes(one_bytes)
    with pytest.raises(SecretStoreError):
        store.get_web_key()
    with pytest.raises(SecretStoreError):
        store.get_server_secrets("srv_one")


def test_keychain_isolation_refuses_writes_without_spawning_security(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*_: object, **__: object) -> None:
        raise AssertionError("No program may be started")

    monkeypatch.setattr(subprocess, "Popen", never)
    monkeypatch.setattr(os, "posix_spawn", never)
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "isolated" / "test.db"))
    monkeypatch.delenv("HYPERGRAVITY_CONFIG", raising=False)
    monkeypatch.delenv("HYPERGRAVITY_KEEP_KEY", raising=False)

    assert default_secrets_dir() == tmp_path / "isolated" / "tools-secrets"
    assert keeping.key_of_this_mac() is None

    store = McpSecrets(scrubber=SecretValues())
    with pytest.raises(SecretStoreError):
        store.set_web_key("never_stored_123456")
    assert not store.folder.exists()
    assert not store.has_web_key()

    monkeypatch.setenv("HYPERGRAVITY_KEEP_KEY", KEY.hex())
    store.set_web_key("stored_with_env_key_123")
    assert store.get_web_key() == "stored_with_env_key_123"

    # Without the key, existing files stay untouched and cannot be read.
    monkeypatch.delenv("HYPERGRAVITY_KEEP_KEY")
    assert store.has_web_key()
    with pytest.raises(SecretStoreError):
        store.get_web_key()
    assert store.load_scrubber() == 0
    assert store.clear_web_key() is True
    assert not store.has_web_key()


def test_config_env_isolates_secrets_dir_and_keychain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HYPERGRAVITY_DB", raising=False)
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "cfg" / "config.json"))
    monkeypatch.delenv("HYPERGRAVITY_KEEP_KEY", raising=False)
    assert default_secrets_dir() == tmp_path / "cfg" / "tools-secrets"
    assert keeping.key_of_this_mac() is None


def test_invalid_scopes_and_server_ids_are_rejected(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    for bad in ("", "a/b", "../x", "..", ".", "a\\b", "a\0b", "x" * 201):
        with pytest.raises(ValueError):
            store.has_server_secret(bad)
        with pytest.raises(ValueError):
            store.set_server_header(bad, "X-Key", "value_123456")
    for bad_scope in ("", "a\0b", "x" * 257):
        with pytest.raises(ValueError):
            store.has(bad_scope)


def test_origin_change_deletes_secrets_and_keeps_old_values_scrubbed(tmp_path: Path) -> None:
    assert origin_of("https://MCP.Example.com:443/a") == origin_of("https://mcp.example.com/b")
    assert same_origin("https://mcp.example.com/a", "https://mcp.example.com:443/b")
    assert not same_origin("https://mcp.example.com/a", "http://mcp.example.com/a")
    assert not same_origin("https://mcp.example.com/a", "https://mcp.example.com:8443/a")
    assert not same_origin("https://mcp.example.com/a", "https://other.example.com/a")

    scrubber = SecretValues()
    store = make_store(tmp_path, scrubber=scrubber)
    store.set_server_header("srv_a", "X-Api-Key", TOKEN)
    assert not store.clear_on_origin_change("server:srv_a", "https://a.example/mcp", "https://a.example:443/v2")
    assert store.has_server_secret("srv_a")
    assert store.clear_on_origin_change("server:srv_a", "https://a.example/mcp", "https://b.example/mcp")
    assert not store.has_server_secret("srv_a")
    assert store.get_server_secrets("srv_a") is None
    assert TOKEN not in scrubber.out_of(f"still leaked {TOKEN}")


def test_scrubber_loads_at_startup_and_handles_explicit_values_and_logs(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    store.set_server_header("srv_linear", "Authorization", f"Bearer {TOKEN}")
    store.set_server_env("srv_linear", {"CUSTOM_FLAG": "mysecretphrase", "LOG_LEVEL": "warning"})
    store.set_server_oauth(
        "srv_linear",
        {"access_token": ACCESS, "refresh_token": REFRESH, "client_id": CLIENT_ID, "token_type": "Bearer"},
    )
    # Corrupted side file must be skipped without breaking startup scrubbing.
    (store.folder / ("f" * 64)).write_bytes(b"corrupt")

    restarted_scrubber = SecretValues()
    restarted = make_store(tmp_path, scrubber=restarted_scrubber)
    assert restarted.load_scrubber() == 1
    assert (store.folder / ("f" * 64)).exists()

    payload = {
        "id": TOKEN,
        "output": f"hdr=Bearer {TOKEN} bare={TOKEN} phrase=mysecretphrase at={ACCESS} rt={REFRESH}",
        "arguments_json": json.dumps({"nested": f"{ACCESS} {CLIENT_ID} warning"}),
    }
    clean = restarted_scrubber.scrub(payload)
    assert clean["id"] == TOKEN
    assert TOKEN not in clean["output"]
    assert "mysecretphrase" not in clean["output"]
    assert ACCESS not in clean["output"]
    assert REFRESH not in clean["output"]
    nested = json.loads(clean["arguments_json"])["nested"]
    assert ACCESS not in nested and CLIENT_ID in nested and "warning" in nested

    record = logging.LogRecord("mcp", logging.ERROR, __file__, 1, "failed with %s", (f"Bearer {TOKEN}",), None)
    assert RedactingFilter(restarted_scrubber).filter(record)
    assert TOKEN not in record.getMessage() and record.args is None

    try:
        raise RuntimeError(f"bad token {REFRESH}")
    except RuntimeError as exc:
        err_record = logging.LogRecord(
            "mcp", logging.ERROR, __file__, 1, "boom", None, (type(exc), exc, exc.__traceback__)
        )
    assert RedactingFilter(restarted_scrubber).filter(err_record)
    assert REFRESH not in (err_record.exc_text or "") and err_record.exc_info is None


async def test_scrubber_feeds_nets_before_and_during_sessions(tmp_path: Path) -> None:
    scrubber = SecretValues()
    store = make_store(tmp_path, scrubber=scrubber)
    store.set_web_key(TOKEN)
    nets = Nets(scrubber)

    # Unstarted session still gets global secrets scrubbed across output and streamed chunks.
    assert not nets.knows("unstarted")
    assert TOKEN not in nets.out_of("unstarted", f"echo {TOKEN}")
    events = [
        *nets.events("unstarted", {"type": "tool_output_delta", "message_id": "m", "delta": TOKEN[:10]}),
        *nets.events("unstarted", {"type": "tool_output_delta", "message_id": "m", "delta": TOKEN[10:]}),
        *nets.events("unstarted", {"type": "turn_completed"}),
    ]
    joined = "".join(str(e.get("delta", "")) for e in events if e["type"] == "tool_output_delta")
    assert TOKEN not in joined and "(hidden:" in joined
    assert not nets.knows("unstarted")
    assert not nets._fallback

    # Started session sees both initial secrets and secrets written afterward, even with longer overlap.
    await nets.begin("s1")
    longer = f"{TOKEN}_extended"
    store.set_server_header("srv_ext", "X-Token", longer)
    assert nets.out_of("s1", longer) == "(hidden: X-Token)"

    # Rotation preserves scrubbing of both old and new tokens.
    rotated = f"oauth_rot_{secrets.token_hex(12)}"
    store.set_server_oauth("srv_ext", {"access_token": rotated, "refresh_token": REFRESH})
    assert rotated not in nets.out_of("s1", rotated)
    assert REFRESH not in nets.out_of("s1", REFRESH)
    assert TOKEN not in nets.out_of("s1", TOKEN)


def test_default_global_scrubber_is_wired_into_nets(tmp_path: Path) -> None:
    unique = f"mcp_global_{secrets.token_hex(12)}"
    before = get_global_values()
    try:
        assert before is mcp_secrets.get_scrubber()
        store = McpSecrets(tmp_path / "tools-secrets", key=lambda: KEY)
        store.set_server_header("srv_global", "Authorization", f"Bearer {unique}")
        nets = Nets()
        assert unique not in nets.out_of("any", f"Bearer {unique}")
        assert store.has(WEB_SCOPE) is False
    finally:
        set_global_values(before)


async def test_begin_rebinds_fallback_streams_to_live_session_values(tmp_path: Path) -> None:
    scrubber = SecretValues()
    store = make_store(tmp_path, scrubber=scrubber)
    store.set_web_key("web_global_012345")
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / ".env").write_text("API_KEY=proj_secret_999999\n")

    nets = Nets(scrubber)
    first = list(
        nets.events(
            "s1",
            {"type": "tool_output_delta", "message_id": "m1", "tool_call_id": "c1", "delta": "see w"},
        )
    )
    assert "".join(str(e.get("delta", "")) for e in first) == "see "

    await nets.begin("s1", str(folder))
    store.set_server_header("srv_new", "X-Token", "new_mcp_secret_888")
    second = list(
        nets.events(
            "s1",
            {
                "type": "tool_output_delta",
                "message_id": "m1",
                "tool_call_id": "c1",
                "delta": "x proj_secret_999999 new_mcp_secret_888",
            },
        )
    )
    assert "".join(str(e.get("delta", "")) for e in second) == "wx (hidden: API_KEY) (hidden: X-Token)"


def test_header_casing_empty_containers_and_cross_instance_updates(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    assert store.set_server_header("srv_linear", "Authorization", "Bearer old_token_12345") == ["Authorization"]
    assert store.set_server_header("srv_linear", "authorization", "Bearer new_token_67890") == ["authorization"]
    assert store.get_server_secrets("srv_linear")["headers"] == {"authorization": "Bearer new_token_67890"}  # type: ignore[index]
    assert "old_token_12345" not in store.scrubber.out_of("old_token_12345")

    assert store.set_server_env("srv_empty", {}) == []
    assert not store.has_server_secret("srv_empty")
    assert store.set_server_oauth("srv_oauth_only", {"access_token": ACCESS}) == ["oauth"]
    assert store.set_server_oauth("srv_oauth_only", {}) == []
    assert not store.has_server_secret("srv_oauth_only")

    first_store = make_store(tmp_path)
    second_store = make_store(tmp_path)
    entered = threading.Event()
    original_put = first_store._put_locked

    def paused_put(scope: str, file_id: str, data: object, payload: bytes, key: bytes) -> None:
        entered.set()
        time.sleep(0.05)
        original_put(scope, file_id, data, payload, key)  # type: ignore[arg-type]

    first_store._put_locked = paused_put  # type: ignore[method-assign]
    t1 = threading.Thread(target=first_store.set_server_header, args=("srv_race", "Authorization", f"Bearer {TOKEN}"))
    t2 = threading.Thread(
        target=second_store.set_server_oauth,
        args=("srv_race", {"access_token": ACCESS, "refresh_token": REFRESH}),
    )
    t1.start()
    assert entered.wait(timeout=2)
    t2.start()
    t1.join(timeout=2)
    t2.join(timeout=2)
    saved = second_store.get_server_secrets("srv_race")
    assert saved is not None
    assert saved["headers"] == {"Authorization": f"Bearer {TOKEN}"}
    assert saved["oauth"] == {"access_token": ACCESS, "refresh_token": REFRESH}


def test_fallback_is_bounded_by_count_ttl_and_skips_non_text_events(monkeypatch: pytest.MonkeyPatch) -> None:
    scrubber = SecretValues()
    scrubber.learn_secret("X-Key", "sk-secret-123456")
    nets = Nets(scrubber)

    status = list(nets.events("no-stream", {"type": "status", "detail": "leak sk-secret-123456"}))
    assert status == [{"type": "status", "detail": "leak (hidden: X-Key)"}]
    assert not nets._fallback

    clock = [100.0]
    monkeypatch.setattr(net_mod.time, "monotonic", lambda: clock[0])
    for idx in range(net_mod._MAX_FALLBACK + 10):
        list(nets.events(f"s-{idx}", {"type": "content_delta", "message_id": "m1", "delta": "uses"}))
    assert len(nets._fallback) == net_mod._MAX_FALLBACK
    assert "s-0" not in nets._fallback

    clock[0] += net_mod._FALLBACK_TTL + 1.0
    list(nets.events("fresh", {"type": "content_delta", "message_id": "m1", "delta": "uses"}))
    assert list(nets._fallback) == ["fresh"]


def test_url_passwords_header_secrets_and_malformed_log_records(tmp_path: Path) -> None:
    scrubber = SecretValues()
    store = make_store(tmp_path, scrubber=scrubber)
    store.set_server_env(
        "srv_db",
        {
            "DATABASE_URL": "postgres://user:my_db_password_99@db.example.com:5432/prod?api_key=tok_secret_987654",
            "LOG_LEVEL": "warning",
        },
    )
    store.set_server_header("srv_a", "X-Session", "123456")
    store.set_server_header("srv_a", "X-Internal-Endpoint", "http://127.0.0.1:9000/s3cr3t")

    assert scrubber.out_of('password auth failed for "my_db_password_99"') == (
        'password auth failed for "(hidden: DATABASE_URL)"'
    )
    assert "tok_secret_987654" not in scrubber.out_of("api_key=tok_secret_987654")
    assert "warning" in scrubber.out_of("warning")
    assert scrubber.out_of("session=123456") == "session=(hidden: X-Session)"
    assert scrubber.out_of("url=http://127.0.0.1:9000/s3cr3t") == "url=(hidden: X-Internal-Endpoint)"

    try:
        raise RuntimeError(f"bad token {REFRESH}")
    except RuntimeError as exc:
        scrubber.learn_secret("oauth", REFRESH, check_harmless=False)
        bad_record = logging.LogRecord(
            "mcp", logging.ERROR, "x.py", 1, f"auth failed {TOKEN} %s %s", (TOKEN,), (type(exc), exc, exc.__traceback__)
        )
        dict_record = logging.LogRecord(
            "mcp", logging.ERROR, "x.py", 1, "auth failed %(tok)s %(missing)s", ({"tok": TOKEN},), None
        )
    scrubber.learn_secret("Authorization", TOKEN, check_harmless=False)
    filt = RedactingFilter(scrubber)
    assert filt.filter(bad_record)
    assert TOKEN not in str(bad_record.msg)
    assert TOKEN not in str(bad_record.args)
    assert REFRESH not in (bad_record.exc_text or "") and bad_record.exc_info is None
    assert filt.filter(dict_record)
    assert TOKEN not in str(dict_record.args)
