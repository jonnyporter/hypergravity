"""macOS Keychain storage for custom endpoint API keys, bound via ctypes. DPAPI on Windows, and the keyring on Linux.

Set `HYPERGRAVITY_KEYCHAIN=memory` in tests to keep keys in a process-local dictionary keyed
by service name without touching Keychain.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from .. import platform
from ..platform.names import here

KEYCHAIN_SERVICE = "net.oovra.hypergravity.endpoints"
KEYCHAIN_ENV = "HYPERGRAVITY_KEYCHAIN"

ERR_SEC_SUCCESS = 0
ERR_SEC_DUPLICATE_ITEM = -25299
ERR_SEC_ITEM_NOT_FOUND = -25300

_CF_STRING_ENCODING_UTF8 = 0x08000100
_CF_LIB_PATH = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
_SEC_LIB_PATH = "/System/Library/Frameworks/Security.framework/Security"

_framework: _SecurityFramework | None = None
_framework_lock = threading.Lock()
_dpapi_store: object | None = None
_memory_items: dict[str, dict[str, str]] = {}
_memory_lock = threading.Lock()


def _get_dpapi_store():
    global _dpapi_store
    with _framework_lock:
        if _dpapi_store is None:
            _dpapi_store = platform.DpapiSecretStore()
        return _dpapi_store


class KeychainError(RuntimeError):
    """Raised when Keychain cannot store, read, or delete an item. Never contains secret values."""


def _encode_utf8(
    text: str, error_message: str, *, error_type: type[Exception] = ValueError
) -> bytes:
    encoded: bytes | None = None
    try:
        encoded = text.encode("utf-8")
    except UnicodeEncodeError:
        pass
    # Raise outside except so UnicodeEncodeError.object never leaks secret text via __context__.
    if encoded is None:
        raise error_type(error_message)
    return encoded


def _check_name(value: object, label: str) -> str:
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError(f"{label} can’t be empty or contain null characters.")
    _encode_utf8(value, f"{label} isn’t valid UTF-8.")
    return value


def _cf_pointer_symbol(lib: ctypes.CDLL, name: str) -> int:
    value = ctypes.c_void_p.in_dll(lib, name).value
    if not value:
        raise KeychainError(f"Couldn’t load Keychain symbol {name}.")
    return value


def _cf_struct_address(lib: ctypes.CDLL, name: str) -> int:
    # CFDictionary callback symbols are exported structs, not pointers to structs.
    return ctypes.addressof(ctypes.c_char.in_dll(lib, name))


class _SecurityFramework:
    def __init__(self) -> None:
        try:
            cf = ctypes.CDLL(_CF_LIB_PATH)
            sec = ctypes.CDLL(_SEC_LIB_PATH)
        except OSError:
            raise KeychainError("Couldn’t load macOS Security framework.") from None

        cf.CFStringCreateWithBytes.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_long,
            ctypes.c_uint32,
            ctypes.c_ubyte,
        ]
        cf.CFStringCreateWithBytes.restype = ctypes.c_void_p

        cf.CFDataCreate.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long]
        cf.CFDataCreate.restype = ctypes.c_void_p

        cf.CFDataGetLength.argtypes = [ctypes.c_void_p]
        cf.CFDataGetLength.restype = ctypes.c_long

        cf.CFDataGetBytePtr.argtypes = [ctypes.c_void_p]
        cf.CFDataGetBytePtr.restype = ctypes.c_void_p

        cf.CFDictionaryCreate.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        cf.CFDictionaryCreate.restype = ctypes.c_void_p

        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRelease.restype = None

        sec.SecItemAdd.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        sec.SecItemAdd.restype = ctypes.c_int32

        sec.SecItemUpdate.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        sec.SecItemUpdate.restype = ctypes.c_int32

        sec.SecItemCopyMatching.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        sec.SecItemCopyMatching.restype = ctypes.c_int32

        sec.SecItemDelete.argtypes = [ctypes.c_void_p]
        sec.SecItemDelete.restype = ctypes.c_int32

        self.cf = cf
        self.sec = sec
        self.dict_key_callbacks = _cf_struct_address(cf, "kCFTypeDictionaryKeyCallBacks")
        self.dict_value_callbacks = _cf_struct_address(cf, "kCFTypeDictionaryValueCallBacks")
        self.k_cf_boolean_true = _cf_pointer_symbol(cf, "kCFBooleanTrue")
        self.k_sec_class = _cf_pointer_symbol(sec, "kSecClass")
        self.k_sec_class_generic_password = _cf_pointer_symbol(sec, "kSecClassGenericPassword")
        self.k_sec_attr_service = _cf_pointer_symbol(sec, "kSecAttrService")
        self.k_sec_attr_account = _cf_pointer_symbol(sec, "kSecAttrAccount")
        self.k_sec_value_data = _cf_pointer_symbol(sec, "kSecValueData")
        self.k_sec_return_data = _cf_pointer_symbol(sec, "kSecReturnData")
        self.k_sec_match_limit = _cf_pointer_symbol(sec, "kSecMatchLimit")
        self.k_sec_match_limit_one = _cf_pointer_symbol(sec, "kSecMatchLimitOne")
        self.k_sec_attr_accessible = _cf_pointer_symbol(sec, "kSecAttrAccessible")
        self.k_sec_attr_accessible_when_unlocked_this_device_only = _cf_pointer_symbol(
            sec, "kSecAttrAccessibleWhenUnlockedThisDeviceOnly"
        )

    @contextmanager
    def cf_string(self, text: str) -> Iterator[int]:
        encoded = _encode_utf8(
            text, "Keychain attribute isn’t valid UTF-8.", error_type=KeychainError
        )
        ref = self.cf.CFStringCreateWithBytes(
            None, encoded, len(encoded), _CF_STRING_ENCODING_UTF8, 0
        )
        if not ref:
            raise KeychainError("Couldn’t prepare Keychain attribute.")
        try:
            yield ref
        finally:
            self.cf.CFRelease(ref)

    @contextmanager
    def cf_data(self, data: bytes) -> Iterator[int]:
        ref = self.cf.CFDataCreate(None, data, len(data))
        if not ref:
            raise KeychainError("Couldn’t prepare Keychain data.")
        try:
            yield ref
        finally:
            self.cf.CFRelease(ref)

    @contextmanager
    def cf_dict(self, pairs: list[tuple[int, int]]) -> Iterator[int]:
        count = len(pairs)
        keys = (ctypes.c_void_p * count)(*(k for k, _ in pairs))
        values = (ctypes.c_void_p * count)(*(v for _, v in pairs))
        # CFDictionaryCreate retains all keys and values, so callers may release temps afterward.
        ref = self.cf.CFDictionaryCreate(
            None, keys, values, count, self.dict_key_callbacks, self.dict_value_callbacks
        )
        if not ref:
            raise KeychainError("Couldn’t prepare Keychain query.")
        try:
            yield ref
        finally:
            self.cf.CFRelease(ref)


def _get_security_framework() -> _SecurityFramework:
    global _framework
    if sys.platform != "darwin":
        raise KeychainError("macOS Keychain is only available on macOS.")
    with _framework_lock:
        if _framework is None:
            _framework = _SecurityFramework()
        return _framework


class _Keyring:
    """The keyring of a Linux desktop, through the small program of libsecret. A secret only ever goes through a pipe."""

    def _ask(self, what: str, service: str, account: str, *more: str, given: str = "") -> tuple[int, bytes]:
        program = shutil.which("secret-tool")
        if program is None:
            raise KeychainError(_NO_KEYRING)
        try:
            # It may first ask the person for the password of the keyring.
            done = subprocess.run(
                [program, what, *more, "service", service, "account", account],
                input=given.encode(), capture_output=True, timeout=120, check=False,
            )  # fmt: skip
        except (OSError, subprocess.SubprocessError):
            raise KeychainError(_NO_KEYRING) from None
        if done.returncode and done.stderr.strip():
            raise KeychainError(_NO_KEYRING)
        return done.returncode, done.stdout

    def set(self, service: str, account: str, secret: str) -> None:
        if self._ask("store", service, account, "--label=Hypergravity", given=secret)[0]:
            raise KeychainError(here("Couldn’t save API key to Keychain."))

    def get(self, service: str, account: str) -> str | None:
        code, found = self._ask("lookup", service, account)
        try:
            return None if code else found.decode("utf-8")
        except UnicodeDecodeError:
            pass
        raise KeychainError(here("Couldn’t read API key from Keychain."))

    def has(self, service: str, account: str) -> bool:
        return self._ask("lookup", service, account)[0] == 0

    def delete(self, service: str, account: str) -> bool:
        if not self.has(service, account):
            return False
        self._ask("clear", service, account)
        if self.has(service, account):
            raise KeychainError(here("Couldn’t delete API key from Keychain."))
        return True


# words: draft
_NO_KEYRING = "Couldn’t open the keyring of this computer. Install “secret-tool” (libsecret) and unlock the keyring, then try again."
_keyring = _Keyring()


class KeychainStore:
    """Stores generic password items under `KEYCHAIN_SERVICE` without logging or exposing secrets."""

    def __init__(self, service: str = KEYCHAIN_SERVICE) -> None:
        self.service = _check_name(service, "Keychain service")
        mode = os.environ.get(KEYCHAIN_ENV, "").strip().lower()
        if mode not in ("", "memory", "keychain"):
            raise KeychainError("Unsupported Keychain mode.")
        self._use_memory = mode == "memory"

    def __repr__(self) -> str:
        if self._use_memory:
            backend = "memory"
        elif sys.platform == "win32":
            backend = "dpapi"
        elif sys.platform == "linux":
            backend = "keyring"
        else:
            backend = "keychain"
        return f"KeychainStore(service={self.service!r}, backend={backend!r})"

    def set(self, account: str, secret: str) -> None:
        _check_name(account, "Keychain account")
        if not isinstance(secret, str) or not secret:
            raise ValueError("API key can’t be empty.")
        encoded = _encode_utf8(secret, "API key isn’t valid UTF-8.")
        if self._use_memory:
            with _memory_lock:
                _memory_items.setdefault(self.service, {})[account] = secret
            return
        if sys.platform == "win32":
            try:
                _get_dpapi_store().set(self.service, account, secret)
            except (platform.DpapiError, OSError):
                raise KeychainError(here("Couldn’t save API key to Keychain.")) from None
            return
        if sys.platform == "linux":
            return _keyring.set(self.service, account, secret)
        mac = _get_security_framework()
        status = ERR_SEC_SUCCESS
        with (
            mac.cf_string(self.service) as svc_ref,
            mac.cf_string(account) as acct_ref,
            mac.cf_data(encoded) as data_ref,
        ):
            attrs = [
                (mac.k_sec_class, mac.k_sec_class_generic_password),
                (mac.k_sec_attr_service, svc_ref),
                (mac.k_sec_attr_account, acct_ref),
                (mac.k_sec_value_data, data_ref),
                (
                    mac.k_sec_attr_accessible,
                    mac.k_sec_attr_accessible_when_unlocked_this_device_only,
                ),
            ]
            query = [
                (mac.k_sec_class, mac.k_sec_class_generic_password),
                (mac.k_sec_attr_service, svc_ref),
                (mac.k_sec_attr_account, acct_ref),
            ]
            updates = [
                (mac.k_sec_value_data, data_ref),
                (
                    mac.k_sec_attr_accessible,
                    mac.k_sec_attr_accessible_when_unlocked_this_device_only,
                ),
            ]
            # Retry add once if another caller deletes the item between add and update.
            for _ in range(2):
                with mac.cf_dict(attrs) as attrs_ref:
                    status = mac.sec.SecItemAdd(attrs_ref, None)
                if status == ERR_SEC_SUCCESS:
                    return
                if status != ERR_SEC_DUPLICATE_ITEM:
                    break
                with mac.cf_dict(query) as query_ref, mac.cf_dict(updates) as updates_ref:
                    status = mac.sec.SecItemUpdate(query_ref, updates_ref)
                if status == ERR_SEC_SUCCESS:
                    return
                if status != ERR_SEC_ITEM_NOT_FOUND:
                    break
        raise KeychainError(f"Couldn’t save API key to Keychain (error {status}).")

    def get(self, account: str) -> str | None:
        _check_name(account, "Keychain account")
        if self._use_memory:
            with _memory_lock:
                return _memory_items.get(self.service, {}).get(account)
        if sys.platform == "win32":
            try:
                return _get_dpapi_store().get(self.service, account)
            except (platform.DpapiError, OSError):
                raise KeychainError(here("Couldn’t read API key from Keychain.")) from None
        if sys.platform == "linux":
            return _keyring.get(self.service, account)
        mac = _get_security_framework()
        with mac.cf_string(self.service) as svc_ref, mac.cf_string(account) as acct_ref:
            query = [
                (mac.k_sec_class, mac.k_sec_class_generic_password),
                (mac.k_sec_attr_service, svc_ref),
                (mac.k_sec_attr_account, acct_ref),
                (mac.k_sec_return_data, mac.k_cf_boolean_true),
                (mac.k_sec_match_limit, mac.k_sec_match_limit_one),
            ]
            result = ctypes.c_void_p()
            with mac.cf_dict(query) as query_ref:
                status = mac.sec.SecItemCopyMatching(query_ref, ctypes.pointer(result))
        if status == ERR_SEC_ITEM_NOT_FOUND:
            return None
        if status != ERR_SEC_SUCCESS:
            raise KeychainError(f"Couldn’t read API key from Keychain (error {status}).")
        if not result.value:
            return None
        try:
            length = mac.cf.CFDataGetLength(result.value)
            if length <= 0:
                return ""
            ptr = mac.cf.CFDataGetBytePtr(result.value)
            if not ptr:
                raise KeychainError("Couldn’t read API key from Keychain.")
            raw = ctypes.string_at(ptr, length)
        finally:
            mac.cf.CFRelease(result.value)
        decoded: str | None = None
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            pass
        # Raise outside except so UnicodeDecodeError.object never retains raw bytes via __context__.
        if decoded is None:
            raise KeychainError("Stored Keychain item isn’t valid UTF-8.")
        return decoded

    def has(self, account: str) -> bool:
        _check_name(account, "Keychain account")
        if self._use_memory:
            with _memory_lock:
                return account in _memory_items.get(self.service, {})
        if sys.platform == "win32":
            try:
                return bool(_get_dpapi_store().has(self.service, account))
            except (platform.DpapiError, OSError):
                raise KeychainError(here("Couldn’t check Keychain.")) from None
        if sys.platform == "linux":
            return _keyring.has(self.service, account)
        mac = _get_security_framework()
        with mac.cf_string(self.service) as svc_ref, mac.cf_string(account) as acct_ref:
            query = [
                (mac.k_sec_class, mac.k_sec_class_generic_password),
                (mac.k_sec_attr_service, svc_ref),
                (mac.k_sec_attr_account, acct_ref),
                (mac.k_sec_match_limit, mac.k_sec_match_limit_one),
            ]
            with mac.cf_dict(query) as query_ref:
                status = mac.sec.SecItemCopyMatching(query_ref, None)
        if status == ERR_SEC_SUCCESS:
            return True
        if status == ERR_SEC_ITEM_NOT_FOUND:
            return False
        raise KeychainError(f"Couldn’t check Keychain (error {status}).")

    def delete(self, account: str) -> bool:
        _check_name(account, "Keychain account")
        if self._use_memory:
            with _memory_lock:
                bucket = _memory_items.get(self.service)
                if not bucket:
                    return False
                removed = bucket.pop(account, None) is not None
                if not bucket:
                    _memory_items.pop(self.service, None)
                return removed
        if sys.platform == "win32":
            try:
                return bool(_get_dpapi_store().delete(self.service, account))
            except (platform.DpapiError, OSError):
                raise KeychainError(here("Couldn’t delete API key from Keychain.")) from None
        if sys.platform == "linux":
            return _keyring.delete(self.service, account)
        mac = _get_security_framework()
        with mac.cf_string(self.service) as svc_ref, mac.cf_string(account) as acct_ref:
            query = [
                (mac.k_sec_class, mac.k_sec_class_generic_password),
                (mac.k_sec_attr_service, svc_ref),
                (mac.k_sec_attr_account, acct_ref),
            ]
            with mac.cf_dict(query) as query_ref:
                status = mac.sec.SecItemDelete(query_ref)
        if status == ERR_SEC_SUCCESS:
            return True
        if status == ERR_SEC_ITEM_NOT_FOUND:
            return False
        raise KeychainError(f"Couldn’t delete API key from Keychain (error {status}).")
