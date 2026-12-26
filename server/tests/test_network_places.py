"""Where this Mac can be reached is read from the system, no other app is started for it."""

import pytest

from hypergravity_server import config

NETWORKS = """en0: flags=8863<UP,BROADCAST> mtu 1500
\tinet 192.168.1.20 netmask 0xffffff00 broadcast 192.168.1.255
utun3: flags=8051<UP,POINTOPOINT> mtu 1380
\tinet 10.8.0.2 --> 10.8.0.2 netmask 0xffffff00
utun5: flags=8051<UP,POINTOPOINT> mtu 1280
\tinet 100.101.102.103 --> 100.101.102.103 netmask 0xffffffff
"""


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    commands: list[list[str]] = []

    def run(args: list[str], timeout: float = 1.5) -> str | None:
        commands.append(args)
        return NETWORKS if args == ["ifconfig"] else None

    monkeypatch.setattr(config, "_run_short_cmd", run)
    monkeypatch.setattr(config.shutil, "which", lambda name: f"/usr/local/bin/{name}")
    return commands


def test_the_tailscale_address_comes_from_the_list_of_networks(started: list[list[str]]) -> None:
    assert config.get_tailscale_ip(use_cache=False) == "100.101.102.103"
    assert started == [["ifconfig"]]


def test_tailscale_is_never_started(started: list[list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "TAILSCALE_CGNAT", config.ipaddress.IPv4Network("100.64.0.0/32"))
    assert config.get_tailscale_ip(use_cache=False) is None
    assert not [args for args in started if "tailscale" in args[0].lower()]
