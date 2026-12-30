"""Tests for custom endpoint URL validation and Keychain storage."""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from hypergravity_server import words
from hypergravity_server.agents import keychain
from hypergravity_server.agents.endpoint_url import (
    EndpointURLError,
    endpoint_api_url,
    validate_endpoint_url,
)
from hypergravity_server.agents.keychain import (
    ERR_SEC_DUPLICATE_ITEM,
    ERR_SEC_ITEM_NOT_FOUND,
    ERR_SEC_SUCCESS,
    KEYCHAIN_SERVICE,
    KeychainError,
    KeychainStore,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://openrouter.ai/api/v1", "https://openrouter.ai/api"),
        ("https://openrouter.ai/api/v1/", "https://openrouter.ai/api"),
        ("https://openrouter.ai/api/v1/v1/", "https://openrouter.ai/api"),
        ("https://api.openai.com/v1", "https://api.openai.com"),
        ("https://api.anthropic.com/", "https://api.anthropic.com"),
        ("https://api.example.com/custom/v1beta", "https://api.example.com/custom/v1beta"),
        ("https://api.example.com/v1/extra", "https://api.example.com/v1/extra"),
        ("https://OPENROUTER.AI:443/api/v1", "https://openrouter.ai/api"),
        ("https://api.example.com:8443/proxy/v1", "https://api.example.com:8443/proxy"),
        ("openrouter.ai/api/v1", "https://openrouter.ai/api"),
        ("https://example.com/team@org/v1", "https://example.com/team@org"),
        ("http://127.0.0.1:1234/v1", "http://127.0.0.1:1234"),
        ("http://127.0.0.2:8000/api/v1", "http://127.0.0.2:8000/api"),
        ("http://localhost:8080/v1", "http://localhost:8080"),
        ("http://LOCALHOST:80/v1", "http://localhost"),
        ("http://[::1]:11434/v1", "http://[::1]:11434"),
        ("http://[::ffff:127.0.0.1]:8000/v1", "http://[::ffff:127.0.0.1]:8000"),
        ("https://[2001:db8::1]:8443/v1", "https://[2001:db8::1]:8443"),
    ],
)
def test_accepts_prefixes_loopback_and_normalizes_v1(raw: str, expected: str) -> None:
    assert validate_endpoint_url(raw) == expected


@pytest.mark.parametrize(
    ("base", "path", "expected"),
    [
        ("https://openrouter.ai/api/v1", "/v1/chat/completions", "https://openrouter.ai/api/v1/chat/completions"),
        ("https://openrouter.ai/api/v1/", "/v1/chat/completions", "https://openrouter.ai/api/v1/chat/completions"),
        ("https://openrouter.ai/api/v1/v1", "/v1/messages", "https://openrouter.ai/api/v1/messages"),
        ("https://api.anthropic.com", "/v1/messages", "https://api.anthropic.com/v1/messages"),
        ("http://127.0.0.1:1234/v1", "/v1/models", "http://127.0.0.1:1234/v1/models"),
        ("http://127.0.0.1:1234/v1", "v1/models", "http://127.0.0.1:1234/v1/models"),
    ],
)
def test_endpoint_api_url_has_no_double_v1(base: str, path: str, expected: str) -> None:
    joined = endpoint_api_url(base, path)
    assert joined == expected
    assert "/v1/v1/" not in joined


@pytest.mark.parametrize(
    "path",
    [
        "/chat/completions",
        "/v1/",
        "/v1/../admin",
        "/v1/%2e%2e/admin",
        "/v1/models?api_key=sk-topsecret",
        "/v1/models%3Fapi_key=sk-topsecret",
        "/v1/models#sk-topsecret",
        "https://evil.com/v1/models",
        "/v1/models\r\nX-Key: sk-topsecret",
        "/v1/models\\bad",
        "",
    ],
)
def test_endpoint_api_url_rejects_invalid_paths_without_echoing(path: str) -> None:
    with pytest.raises(EndpointURLError) as exc_info:
        endpoint_api_url("https://openrouter.ai/api/v1", path)
    exc = exc_info.value
    assert exc.__cause__ is None
    assert exc.__context__ is None
    for fragment in ("sk-topsecret", "api_key", "evil.com"):
        assert fragment not in str(exc)


@pytest.mark.parametrize(
    "raw",
    [
        "http://openrouter.ai/api/v1",
        "http://192.168.1.20:1234/v1",
        "http://100.64.0.1:1234/v1",
        "http://0.0.0.0:1234/v1",
        "http://localhost.evil.test/v1",
        "http://127.0.0.1.evil.test/v1",
    ],
)
def test_rejects_non_loopback_http(raw: str) -> None:
    with pytest.raises(EndpointURLError) as exc_info:
        validate_endpoint_url(raw)
    assert str(exc_info.value) == words.ENDPOINT_NEEDS_HTTPS
    assert raw not in str(exc_info.value)


@pytest.mark.parametrize(
    "raw",
    [
        "https://user:sk-topsecret@api.example.com/v1",
        "https://sk-topsecret@api.example.com/v1",
        "https://@sk-topsecret.example.com/v1",
        "https://api.example.com/v1?api_key=sk-topsecret",
        "https://api.example.com/v1#sk-topsecret",
        "https://api.example.com/v1%3Fapi_key=sk-topsecret",
        "https://api.example.com/v1%23sk-topsecret",
        "https://api.example.com/v1?",
        "https://api.example.com/v1#",
        "https://api.example.com:sk-topsecret/v1",
        "https://api.example.com:0/v1",
        "https://api.example.com:99999/v1",
        "https://api.example.com%0d%0aX-Key:1/v1",
        "https://api.example.com%20/v1",
        "https://api.example.com%5cevil.com/v1",
        "https://api.example.com%40evil.com/v1",
        "https://api.example.com%2fevil.com/v1",
        "https://api.example.com%3Fsk-topsecret/v1",
        "https://api.example.com%23sk-topsecret/v1",
        "https://[not-an-ip]/v1",
        "https://[not:an:ip]/v1",
        "https://[127.0.0.1]/v1",
        "http://[::1%sk-topsecret]:8000/v1",
        "http://[::1%25en0]:8000/v1",
        "ftp://sk-topsecret.example.com/v1",
        "ws://127.0.0.1:1234/v1",
        "wss://sk-topsecret.example.com/v1",
        "https:///sk-topsecret/v1",
        "https://api.example.com/v1\r\nX-Key: sk-topsecret",
        "https://api.example.com/v1%0d%0aX-Key:sk-topsecret",
        "https://evil.com\\@sk-topsecret.example.com/v1",
        "https://api.example.com/api/../sk-topsecret/v1",
        "https://api.example.com/api/%2e%2e/sk-topsecret/v1",
        "//sk-topsecret.example.com/v1",
        "https://[sk-topsecret",
        "",
        "   ",
        None,
        123,
    ],
)
def test_rejects_secret_and_malformed_urls_without_echoing_raw(raw: object) -> None:
    with pytest.raises(EndpointURLError) as exc_info:
        validate_endpoint_url(raw)
    exc = exc_info.value
    assert isinstance(exc, ValueError)
    assert exc.__cause__ is None
    assert exc.__context__ is None
    message = str(exc)
    for fragment in ("sk-topsecret", "api_key", "api.example.com", "evil.com", "user"):
        assert fragment not in message


def test_encoded_query_or_fragment_reports_query_error() -> None:
    for raw in (
        "https://api.example.com/v1%3Fapi_key=sk-topsecret",
        "https://api.example.com/v1%23sk-topsecret",
    ):
        with pytest.raises(EndpointURLError) as exc_info:
            validate_endpoint_url(raw)
        assert str(exc_info.value) == words.ENDPOINT_NO_QUERY_OR_FRAGMENT


def test_keychain_memory_store_round_trip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_KEYCHAIN", "memory")
    monkeypatch.setattr(keychain, "_memory_items", {})
    monkeypatch.setattr(
        keychain,
        "_get_security_framework",
        lambda: (_ for _ in ()).throw(AssertionError("memory mode must not load Security.framework")),
    )
    store = KeychainStore()
    other_handle = KeychainStore()
    other_service = KeychainStore("net.oovra.hypergravity.other")
    assert store.service == KEYCHAIN_SERVICE
    assert not store.has("api:openrouter")
    assert store.get("api:openrouter") is None

    store.set("api:openrouter", "sk-first-secret")
    assert store.has("api:openrouter")
    assert store.get("api:openrouter") == "sk-first-secret"
    # Separate handles for the same service share items, matching macOS Keychain.
    assert other_handle.get("api:openrouter") == "sk-first-secret"
    assert not other_service.has("api:openrouter")

    other_handle.set("api:openrouter", "sk-second-secret")
    assert store.get("api:openrouter") == "sk-second-secret"
    assert "sk-second-secret" not in repr(store)

    assert store.delete("api:openrouter") is True
    assert store.delete("api:openrouter") is False
    assert not other_handle.has("api:openrouter")
    assert store.get("api:openrouter") is None

    with pytest.raises(ValueError):
        store.set("", "sk-value")
    with pytest.raises(ValueError):
        store.set("bad\0acct", "sk-value")
    with pytest.raises(ValueError):
        store.set("api:openrouter", "")


def test_keychain_mode_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_KEYCHAIN", "memroy")
    monkeypatch.setattr(
        keychain,
        "_get_security_framework",
        lambda: (_ for _ in ()).throw(AssertionError("invalid mode must not touch Security.framework")),
    )
    with pytest.raises(KeychainError) as exc_info:
        KeychainStore()
    assert "memroy" not in str(exc_info.value)

    monkeypatch.setenv("HYPERGRAVITY_KEYCHAIN", "keychain")
    assert KeychainStore()._use_memory is False


class _FakeCF:
    def __init__(self, store: _FakeSecurityFramework) -> None:
        self._store = store

    def CFDataGetLength(self, ref: int) -> int:
        return len(self._store.data_refs[ref])

    def CFDataGetBytePtr(self, ref: int) -> int:
        if self._store.return_null_byte_ptr:
            return 0
        return ctypes.addressof(self._store.buffers[ref])

    def CFRelease(self, ref: int) -> None:
        self._store.released.append(ref)


class _FakeSec:
    def __init__(self, store: _FakeSecurityFramework) -> None:
        self._store = store

    def SecItemAdd(self, attrs_ref: int, result: Any) -> int:
        self._store.calls.append("add")
        attrs = self._store.dicts[attrs_ref]
        assert attrs[self._store.k_sec_class] == self._store.k_sec_class_generic_password
        assert self._store.k_sec_attr_service in attrs
        assert self._store.k_sec_attr_account in attrs
        assert self._store.k_sec_value_data in attrs
        assert (
            attrs[self._store.k_sec_attr_accessible]
            == self._store.k_sec_attr_accessible_when_unlocked_this_device_only
        )
        if self._store.add_status != ERR_SEC_SUCCESS:
            return self._store.add_status
        key = (attrs[self._store.k_sec_attr_service], attrs[self._store.k_sec_attr_account])
        if key in self._store.items:
            return ERR_SEC_DUPLICATE_ITEM
        self._store.items[key] = attrs[self._store.k_sec_value_data]
        return ERR_SEC_SUCCESS

    def SecItemUpdate(self, query_ref: int, updates_ref: int) -> int:
        self._store.calls.append("update")
        query = self._store.dicts[query_ref]
        updates = self._store.dicts[updates_ref]
        assert query[self._store.k_sec_class] == self._store.k_sec_class_generic_password
        assert self._store.k_sec_attr_service in query
        assert self._store.k_sec_attr_account in query
        assert self._store.k_sec_value_data in updates
        assert (
            updates[self._store.k_sec_attr_accessible]
            == self._store.k_sec_attr_accessible_when_unlocked_this_device_only
        )
        if self._store.update_status != ERR_SEC_SUCCESS:
            return self._store.update_status
        key = (query[self._store.k_sec_attr_service], query[self._store.k_sec_attr_account])
        if self._store.delete_on_update_once:
            self._store.delete_on_update_once = False
            self._store.items.pop(key, None)
            return ERR_SEC_ITEM_NOT_FOUND
        if key not in self._store.items:
            return ERR_SEC_ITEM_NOT_FOUND
        self._store.items[key] = updates[self._store.k_sec_value_data]
        return ERR_SEC_SUCCESS

    def SecItemCopyMatching(self, query_ref: int, out: Any) -> int:
        self._store.calls.append(("copy", out is not None))
        query = self._store.dicts[query_ref]
        assert query[self._store.k_sec_class] == self._store.k_sec_class_generic_password
        assert self._store.k_sec_attr_service in query
        assert self._store.k_sec_attr_account in query
        assert query[self._store.k_sec_match_limit] == self._store.k_sec_match_limit_one
        if out is not None:
            assert query[self._store.k_sec_return_data] == self._store.k_cf_boolean_true
        else:
            assert self._store.k_sec_return_data not in query
        if self._store.copy_status != ERR_SEC_SUCCESS:
            return self._store.copy_status
        key = (query[self._store.k_sec_attr_service], query[self._store.k_sec_attr_account])
        if key not in self._store.items:
            return ERR_SEC_ITEM_NOT_FOUND
        if out is not None and not self._store.return_null_result:
            raw = self._store.items[key]
            ref = self._store.next_ref()
            self._store.data_refs[ref] = raw
            self._store.buffers[ref] = ctypes.create_string_buffer(raw, len(raw))
            out[0] = ref
        return ERR_SEC_SUCCESS

    def SecItemDelete(self, query_ref: int) -> int:
        self._store.calls.append("delete")
        query = self._store.dicts[query_ref]
        assert query[self._store.k_sec_class] == self._store.k_sec_class_generic_password
        assert self._store.k_sec_attr_service in query
        assert self._store.k_sec_attr_account in query
        if self._store.delete_status != ERR_SEC_SUCCESS:
            return self._store.delete_status
        key = (query[self._store.k_sec_attr_service], query[self._store.k_sec_attr_account])
        return ERR_SEC_SUCCESS if self._store.items.pop(key, None) is not None else ERR_SEC_ITEM_NOT_FOUND


class _FakeSecurityFramework:
    k_cf_boolean_true = 1
    k_sec_class = 2
    k_sec_class_generic_password = 3
    k_sec_attr_service = 4
    k_sec_attr_account = 5
    k_sec_value_data = 6
    k_sec_return_data = 7
    k_sec_match_limit = 8
    k_sec_match_limit_one = 9
    k_sec_attr_accessible = 10
    k_sec_attr_accessible_when_unlocked_this_device_only = 11

    def __init__(self) -> None:
        self._counter = 100
        self.items: dict[tuple[str, str], bytes] = {}
        self.dicts: dict[int, dict[int, Any]] = {}
        self.data_refs: dict[int, bytes] = {}
        self.buffers: dict[int, Any] = {}
        self.released: list[int] = []
        self.calls: list[Any] = []
        self.add_status = ERR_SEC_SUCCESS
        self.update_status = ERR_SEC_SUCCESS
        self.copy_status = ERR_SEC_SUCCESS
        self.delete_status = ERR_SEC_SUCCESS
        self.delete_on_update_once = False
        self.return_null_result = False
        self.return_null_byte_ptr = False
        self.cf = _FakeCF(self)
        self.sec = _FakeSec(self)

    def next_ref(self) -> int:
        self._counter += 1
        return self._counter

    @contextmanager
    def cf_string(self, text: str) -> Iterator[Any]:
        yield text

    @contextmanager
    def cf_data(self, data: bytes) -> Iterator[Any]:
        yield data

    @contextmanager
    def cf_dict(self, pairs: list[tuple[int, Any]]) -> Iterator[int]:
        ref = self.next_ref()
        self.dicts[ref] = dict(pairs)
        try:
            yield ref
        finally:
            self.dicts.pop(ref, None)


@pytest.mark.parametrize("mode", ["memory", "macos"])
def test_keychain_rejects_surrogates_without_leaking_secret(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(keychain, "_memory_items", {})
    if mode == "memory":
        monkeypatch.setenv("HYPERGRAVITY_KEYCHAIN", "memory")
    else:
        monkeypatch.delenv("HYPERGRAVITY_KEYCHAIN", raising=False)
        monkeypatch.setattr(keychain, "_get_security_framework", _FakeSecurityFramework)
    store = KeychainStore()

    with pytest.raises(ValueError) as exc_info:
        store.set("api:openrouter", "sk-topsecret-\ud800")
    exc = exc_info.value
    assert exc.__cause__ is None
    assert exc.__context__ is None
    assert getattr(exc, "object", None) is None
    assert "sk-topsecret" not in str(exc)
    assert "sk-topsecret" not in repr(exc)

    with pytest.raises(ValueError) as exc_info:
        store.set("api-topsecret-\ud800", "sk-value")
    assert exc_info.value.__context__ is None
    assert "topsecret" not in str(exc_info.value)

    with pytest.raises(ValueError) as exc_info:
        KeychainStore("svc-topsecret-\ud800")
    assert exc_info.value.__context__ is None
    assert "topsecret" not in str(exc_info.value)


def test_keychain_macos_code_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HYPERGRAVITY_KEYCHAIN", raising=False)
    monkeypatch.setattr(keychain.sys, "platform", "darwin")
    fake = _FakeSecurityFramework()
    monkeypatch.setattr(keychain, "_get_security_framework", lambda: fake)
    store = KeychainStore()

    assert store.has("api:one") is False
    assert store.get("api:one") is None
    assert ("copy", False) in fake.calls

    store.set("api:one", "sk-first")
    store.set("api:one", "sk-updated")
    assert fake.calls.count("add") == 2
    assert fake.calls.count("update") == 1
    assert store.has("api:one") is True
    assert store.get("api:one") == "sk-updated"
    assert len(fake.released) == 1

    # Concurrent delete between add and update retries add once and succeeds.
    fake.calls.clear()
    fake.delete_on_update_once = True
    store.set("api:one", "sk-raced")
    assert fake.calls == ["add", "update", "add"]
    assert store.get("api:one") == "sk-raced"

    # Persistent add/update race stops after two attempts with KeychainError.
    fake.update_status = ERR_SEC_ITEM_NOT_FOUND
    fake.calls.clear()
    with pytest.raises(KeychainError) as exc_info:
        store.set("api:one", "sk-persistent-race")
    assert fake.calls == ["add", "update", "add", "update"]
    assert "-25300" in str(exc_info.value)
    assert "sk-persistent-race" not in str(exc_info.value)

    # Update error never echoes the secret value.
    fake.update_status = -25308
    with pytest.raises(KeychainError) as exc_info:
        store.set("api:one", "sk-update-err")
    assert "-25308" in str(exc_info.value)
    assert "sk-update-err" not in str(exc_info.value)
    fake.update_status = ERR_SEC_SUCCESS

    # Add error never echoes the secret value.
    fake.add_status = -25308
    with pytest.raises(KeychainError) as exc_info:
        store.set("api:err", "sk-never-echo")
    assert "-25308" in str(exc_info.value)
    assert "sk-never-echo" not in str(exc_info.value)
    fake.add_status = ERR_SEC_SUCCESS

    # CopyMatching and Delete error statuses propagate as KeychainError.
    fake.copy_status = -25308
    with pytest.raises(KeychainError) as exc_info:
        store.get("api:one")
    assert "-25308" in str(exc_info.value)
    with pytest.raises(KeychainError) as exc_info:
        store.has("api:one")
    assert "-25308" in str(exc_info.value)
    fake.copy_status = ERR_SEC_SUCCESS

    fake.delete_status = -25308
    with pytest.raises(KeychainError) as exc_info:
        store.delete("api:one")
    assert "-25308" in str(exc_info.value)
    fake.delete_status = ERR_SEC_SUCCESS

    # Empty CFData returns "" and releases the ref.
    fake.items[(KEYCHAIN_SERVICE, "api:empty")] = b""
    released_before = len(fake.released)
    assert store.get("api:empty") == ""
    assert len(fake.released) == released_before + 1

    # Null result pointer returns None without calling CFRelease.
    released_before = len(fake.released)
    fake.return_null_result = True
    assert store.get("api:one") is None
    assert len(fake.released) == released_before
    fake.return_null_result = False

    # Null CFDataGetBytePtr raises KeychainError and still releases the ref.
    released_before = len(fake.released)
    fake.return_null_byte_ptr = True
    with pytest.raises(KeychainError):
        store.get("api:one")
    assert len(fake.released) == released_before + 1
    fake.return_null_byte_ptr = False

    # Invalid UTF-8 releases CFDataRef and drops UnicodeDecodeError from __context__.
    fake.items[(KEYCHAIN_SERVICE, "api:bad")] = b"\xff\xfe"
    released_before = len(fake.released)
    with pytest.raises(KeychainError) as exc_info:
        store.get("api:bad")
    assert len(fake.released) == released_before + 1
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert getattr(exc_info.value, "object", None) is None

    assert store.delete("api:one") is True
    assert store.delete("api:one") is False


def test_keychain_non_darwin_fails_without_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HYPERGRAVITY_KEYCHAIN", raising=False)
    monkeypatch.setattr(keychain.sys, "platform", "linux")
    monkeypatch.setattr(keychain, "_framework", None)
    store = KeychainStore()
    with pytest.raises(KeychainError):
        store.get("api:one")


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Security.framework only")
def test_keychain_ctypes_loader_symbols() -> None:
    mac = keychain._get_security_framework()
    assert mac.dict_key_callbacks and mac.dict_value_callbacks
    assert mac.dict_key_callbacks != mac.dict_value_callbacks
    assert list(mac.sec.SecItemAdd.argtypes) == [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    assert mac.sec.SecItemAdd.restype is ctypes.c_int32
    assert list(mac.sec.SecItemUpdate.argtypes) == [ctypes.c_void_p, ctypes.c_void_p]
    assert mac.sec.SecItemUpdate.restype is ctypes.c_int32
    assert list(mac.sec.SecItemCopyMatching.argtypes) == [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    assert mac.sec.SecItemCopyMatching.restype is ctypes.c_int32
    assert list(mac.sec.SecItemDelete.argtypes) == [ctypes.c_void_p]
    assert mac.sec.SecItemDelete.restype is ctypes.c_int32
    for ptr in (
        mac.k_cf_boolean_true,
        mac.k_sec_class,
        mac.k_sec_class_generic_password,
        mac.k_sec_attr_service,
        mac.k_sec_attr_account,
        mac.k_sec_value_data,
        mac.k_sec_return_data,
        mac.k_sec_match_limit,
        mac.k_sec_match_limit_one,
        mac.k_sec_attr_accessible,
        mac.k_sec_attr_accessible_when_unlocked_this_device_only,
    ):
        assert isinstance(ptr, int) and ptr != 0

    with pytest.raises(KeychainError) as exc_info:
        with mac.cf_string("sk-topsecret-\ud800"):
            pass
    assert exc_info.value.__context__ is None
    assert "sk-topsecret" not in str(exc_info.value)

    payload = "sk-café-test".encode("utf-8")
    with (
        mac.cf_string(KEYCHAIN_SERVICE) as svc_ref,
        mac.cf_string("api:smoke") as acct_ref,
        mac.cf_data(payload) as data_ref,
    ):
        length = mac.cf.CFDataGetLength(data_ref)
        assert length == len(payload)
        assert ctypes.string_at(mac.cf.CFDataGetBytePtr(data_ref), length) == payload
        with mac.cf_dict(
            [
                (mac.k_sec_class, mac.k_sec_class_generic_password),
                (mac.k_sec_attr_service, svc_ref),
                (mac.k_sec_attr_account, acct_ref),
                (mac.k_sec_value_data, data_ref),
                (mac.k_sec_return_data, mac.k_cf_boolean_true),
                (mac.k_sec_match_limit, mac.k_sec_match_limit_one),
                (
                    mac.k_sec_attr_accessible,
                    mac.k_sec_attr_accessible_when_unlocked_this_device_only,
                ),
            ]
        ) as dict_ref:
            assert dict_ref != 0
