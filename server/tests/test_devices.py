"""Who may come in, how often, and what is left in the file for somebody who reads it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from hypergravity_server import devices as devices_module
from hypergravity_server.config import (
    ConfigError,
    ServerConfig,
    decode_key,
    load_or_create_config,
    name_of_old_token,
    rotate_pairing_secrets,
)
from hypergravity_server.devices import (
    HELLO_SIZE,
    INVITATION_SECONDS,
    MAX_CONNECTIONS_PER_PHONE,
    Devices,
    Guest,
    NotKnown,
)
from hypergravity_server.noise import NoiseError, public
from tests.phone import Keys


class Visit:
    """One connection, as the list of phones sees it."""

    def __init__(self, book: Devices, address: str = "192.168.1.20") -> None:
        self.book, self.address, self.device, self.ended = book, address, "", False

    def end(self) -> None:
        self.ended = True
        self.book.gone(self)


@pytest.fixture
def path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "config.json"))
    return tmp_path / "config.json"


@pytest.fixture
def config(path: Path) -> ServerConfig:
    return load_or_create_config(path)


def _invited(book: Devices) -> Keys:
    return Keys(decode_key(book.public_key), decode_key(book.invite()))


def _meet(book: Devices, keys: Keys) -> Guest:
    greeting = keys.greet()
    assert len(greeting.hello) == HELLO_SIZE == 115
    guest = book.meet(greeting.hello)
    assert len(guest.answer) == 80
    greeting.finish(guest.answer)
    return guest


def _come_in(book: Devices, keys: Keys, **about: Any) -> Visit:
    visit = Visit(book)
    book.welcome(_meet(book, keys), {"name": "Phone", **about}, visit)
    return visit


def test_a_code_lets_one_phone_in_and_that_phone_again(config: ServerConfig, path: Path) -> None:
    book = Devices(config)
    first = _invited(book)
    _come_in(book, first, name="First")
    second = Keys(first.mac, first.secret)
    with pytest.raises(NotKnown):
        book.meet(second.greet().hello)
    _come_in(book, first, name="First")
    # The same after a start.
    again = Devices(load_or_create_config(path))
    _come_in(again, first)
    with pytest.raises(NotKnown):
        again.meet(second.greet().hello)


def test_nothing_is_kept_before_a_phone_has_shown_its_key(config: ServerConfig, path: Path) -> None:
    """An answer that got lost, or a hello that somebody sends again, must not use up the code."""
    book, before = Devices(config), path.read_text()
    keys = _invited(book)
    hello = keys.greet().hello
    for _ in range(50):
        book.meet(hello)
    assert path.read_text() == before and book.summary() == []
    _come_in(book, keys)
    assert len(book.summary()) == 1


def test_two_phones_with_one_code_at_the_same_time(config: ServerConfig) -> None:
    book = Devices(config)
    one = _invited(book)
    two = Keys(one.mac, one.secret)
    first, second = _meet(book, one), _meet(book, two)
    book.welcome(first, {}, Visit(book))
    with pytest.raises(NotKnown):
        book.welcome(second, {}, Visit(book))
    assert [row["id"] for row in book.summary()] == [one.id]


def test_a_phone_that_is_removed_between_its_first_two_messages(config: ServerConfig) -> None:
    book = Devices(config)
    keys = _invited(book)
    _come_in(book, keys)
    half = _meet(book, keys)
    assert book.remove(keys.id)
    with pytest.raises(NotKnown):
        book.welcome(half, {}, Visit(book))
    assert book.summary() == []


@pytest.mark.parametrize("was_paired", [True, False])
def test_starting_over_between_the_first_two_messages(config: ServerConfig, was_paired: bool) -> None:
    book = Devices(config)
    keys = _invited(book)
    if was_paired:
        _come_in(book, keys)
    half = _meet(book, keys)
    rotate_pairing_secrets(config)
    book.end_all()
    with pytest.raises(NotKnown):
        book.welcome(half, {}, Visit(book))
    with pytest.raises(NoiseError):
        book.meet(keys.greet().hello)


def test_the_same_phone_with_another_secret_in_between(config: ServerConfig) -> None:
    """Paired, greeted, removed and paired again with a new code, all before its second message."""
    book = Devices(config)
    keys = _invited(book)
    _come_in(book, keys)
    late = _meet(book, keys)
    book.remove(keys.id)
    again = Keys(keys.mac, decode_key(book.invite()), keys.own)
    _come_in(book, again)
    with pytest.raises(NotKnown):
        book.welcome(late, {}, Visit(book))


def test_a_code_gets_too_old(config: ServerConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(devices_module.time, "monotonic", lambda: now[0])
    book = Devices(config)
    keys, late = _invited(book), _invited(book)
    now[0] += INVITATION_SECONDS - 1
    _come_in(book, keys)
    half = _meet(book, late)
    now[0] += 2
    with pytest.raises(NotKnown):
        book.meet(late.greet().hello)
    with pytest.raises(NotKnown):
        book.welcome(half, {}, Visit(book))
    # A phone that is paired is not bound to the time of its code.
    _come_in(book, keys)


def test_removing_a_phone_ends_all_it_has_open(config: ServerConfig, path: Path) -> None:
    book = Devices(config)
    keys, other = _invited(book), _invited(book)
    open_now = [_come_in(book, keys) for _ in range(3)]
    stays = _come_in(book, other)
    assert book.remove(keys.id)
    assert all(visit.ended for visit in open_now) and not stays.ended
    assert keys.id not in path.read_text()
    with pytest.raises(NotKnown):
        book.meet(keys.greet().hello)
    assert not book.remove(keys.id)


def test_a_phone_stays_when_its_removal_cannot_be_saved(config: ServerConfig, path: Path) -> None:
    """Otherwise it would be back after the next start, and nobody would know."""
    book = Devices(config)
    keys = _invited(book)
    visit = _come_in(book, keys)
    path.write_text("not json")
    with pytest.raises(ConfigError):
        book.remove(keys.id)
    assert not visit.ended and len(book.summary()) == 1


def test_a_full_disk_keeps_no_phone_out(config: ServerConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    book = Devices(config)
    keys = _invited(book)
    _come_in(book, keys).end()

    def full(_: dict[str, Any]) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(devices_module, "update_saved_config", full)
    monkeypatch.setattr(devices_module, "SAVE_AFTER_SECONDS", -1)
    visit = _come_in(book, keys)
    assert book.summary()[0]["connected"]
    visit.end()
    assert not book.summary()[0]["connected"]
    # A new one is not told that it is paired when that cannot be written down.
    with pytest.raises(OSError):
        _come_in(book, _invited(book))
    assert len(book.summary()) == 1


def test_an_old_connection_does_not_bring_a_removed_phone_back(config: ServerConfig, path: Path) -> None:
    book = Devices(config)
    book._saved_at = -1e9
    keys = _invited(book)
    visit = _come_in(book, keys)
    book.remove(keys.id)
    book._saved_at = -1e9
    visit.end()
    assert json.loads(path.read_text())["devices"] == {}


def test_a_phone_has_only_so_many_connections(config: ServerConfig) -> None:
    book = Devices(config)
    keys = _invited(book)
    visits = [_come_in(book, keys) for _ in range(MAX_CONNECTIONS_PER_PHONE + 2)]
    assert [visit.ended for visit in visits] == [True, True] + [False] * MAX_CONNECTIONS_PER_PHONE


def test_the_file_is_no_key_for_the_way_in(config: ServerConfig, path: Path) -> None:
    """Whoever has read all of it knows the key of the Mac and the secret of the phone. The first
    message can be made from that, but not the second one, which needs the key in the phone."""
    book = Devices(config)
    keys = _invited(book)
    _come_in(book, keys)
    text = path.read_text()
    from hypergravity_server.config import encode_key

    assert encode_key(keys.own.private_bytes_raw()) not in text
    (record,) = json.loads(text)["devices"].values()
    thief = Keys(keys.mac, decode_key(record["secret"]), X25519PrivateKey.generate())
    with pytest.raises(NotKnown):
        book.meet(thief.greet().hello)


def test_words_from_a_phone_are_made_fit_to_show(config: ServerConfig) -> None:
    book = Devices(config)
    keys = _invited(book)
    _come_in(book, keys, name="  A\n\tphone\x1b[31m\u202e " + "x" * 500, model=["no text"], app=None)
    (row,) = book.summary()
    assert row["name"].startswith("A phone[31m xxx") and len(row["name"]) == 60
    assert row["model"] == row["app"] == ""
    _come_in(book, keys, name=" \n ")
    assert book.summary()[0]["name"] == "iPhone"


def test_the_list_says_who_is_here_and_how(config: ServerConfig) -> None:
    book = Devices(config)
    keys = _invited(book)
    visit = _come_in(book, keys, name="Mine", model="iPhone18,1", app="2.0")
    (row,) = book.summary()
    assert {k: row[k] for k in ("id", "name", "model", "app", "connected", "route")} == {
        "id": keys.id, "name": "Mine", "model": "iPhone18,1", "app": "2.0", "connected": True, "route": "lan",
    }
    assert not {"key", "secret"} & set(row)
    visit.end()
    (row,) = book.summary()
    assert row["connected"] is False and row["route"] is None and row["last_seen"] >= row["paired_at"]


def test_coming_and_going_rarely_writes(config: ServerConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    writes = []
    save = devices_module.update_saved_config
    monkeypatch.setattr(devices_module, "update_saved_config", lambda changes: (writes.append(1), save(changes)))
    book = Devices(config)
    keys = _invited(book)
    for _ in range(100):
        _come_in(book, keys).end()
    assert len(writes) == 1


# ---------------------------------------------------------------------------
# The update from the time when one key was for everything
# ---------------------------------------------------------------------------


def _old_file(path: Path) -> dict[str, Any]:
    old = {
        "token": "t" * 43, "port": 8765, "server_id": "the-same", "wormhole_room_id": "r" * 24,
        "wormhole_key_b64": "A" * 43, "wormhole_host_secret": "B" * 42 + "A",
    }
    path.write_text(json.dumps(old))
    return old


def test_no_key_of_before_is_good_for_anything(path: Path) -> None:
    old = _old_file(path)
    config = load_or_create_config(path)
    saved = path.read_text()
    assert old["token"] not in saved
    assert config.wormhole_room_id != old["wormhole_room_id"] and config.wormhole_host_secret != old["wormhole_host_secret"]
    assert config.server_id == "the-same" and config.devices == {}
    # What the old room needs to tell a phone what to do (before.py), and the key only as a hash.
    kept = {"key": old["wormhole_key_b64"], "room": old["wormhole_room_id"], "host_secret": old["wormhole_host_secret"]}
    assert config.before == {"token": name_of_old_token(old["token"]), **kept}
    # It stays like this, and what is new is not made again.
    again = load_or_create_config(path)
    assert (again.token, again.mac_key, again.before) == (config.token, config.mac_key, config.before)
    book = Devices(again)
    keys = _invited(book)
    _come_in(book, keys)
    assert again.before is load_or_create_config(path).before is None
    assert old["wormhole_key_b64"] not in path.read_text()
    book.remove(keys.id)
    assert load_or_create_config(path).before is None


def test_a_new_mac_had_no_phone_before(config: ServerConfig, path: Path) -> None:
    assert config.before is load_or_create_config(path).before is None
    assert public(X25519PrivateKey.from_private_bytes(decode_key(config.mac_key)))


@pytest.mark.parametrize("damage", [
    {"mac_key": "short"}, {"devices": []}, {"devices": {"a": {"key": "x"}}}, {"wormhole_client_proof": "x"},
])
def test_damaged_keys_are_said_and_not_replaced(config: ServerConfig, path: Path, damage: dict[str, Any]) -> None:
    path.write_text(json.dumps({**json.loads(path.read_text()), **damage}))
    before = path.read_text()
    with pytest.raises(ConfigError):
        load_or_create_config(path)
    assert path.read_text() == before
