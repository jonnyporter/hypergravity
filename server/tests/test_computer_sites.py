"""Which site a step acts on, in browsers and in other apps, and how the stand-in hands report sites."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from support.fake_hands import TEST_APP, Stage

from hypergravity_server.computer import sites
from hypergravity_server.computer.hands import Hands, HandsProblem
from hypergravity_server.computer.kinds import App, kind_of
from hypergravity_server.computer.sites import site_of

LOOKS = Path(__file__).parent / "support" / "looks"
SAFARI = App("com.apple.Safari", "Safari")
SLACK = App("com.tinyspeck.slackmacgap", "Slack")
MAIL = App("com.apple.mail", "Mail")
NOTES = App("com.apple.Notes", "Notes")


def _thing(
    role: str = "button", *, is_web: bool = True, site: str | None = None, name: str = "Go", n: int = 1
) -> dict[str, Any]:
    made: dict[str, Any] = {
        "n": n, "role": role, "name": name, "states": [], "frame": [0, 0, 80, 24], "is_web": is_web, "is_secret": False,
    }
    if site is not None:
        made["site"] = site
    return made


def _look(
    app: App, *, site: str | None = None, things: list[dict[str, Any]] | None = None, over: str | None = None,
    states: list[str] | None = None, more: int = 0,
) -> dict[str, Any]:
    made: dict[str, Any] = {
        "app": app.as_data(), "window": 1, "title": "Window", "size": [800, 600], "states": states or [],
        "more": more, "others": [], "things": things or [],
    }
    if site is not None:
        made["site"] = site
    if over is not None:
        made["over"] = over
    return made


def test_browser_uses_the_site_of_the_thing() -> None:
    look = _look(SAFARI, site="shop.example")
    main = _thing(site="shop.example")
    frame = _thing(site="pay.example")
    assert site_of(look, main, SAFARI) == "shop.example"
    assert site_of(look, frame, SAFARI) == "pay.example"
    assert site_of(look, main, SAFARI.as_data()) == "shop.example"
    assert site_of(look, main, SAFARI.id) == "shop.example"
    assert site_of(look, main) == "shop.example"

    for site in ("file:", "chrome://settings", "chrome-extension://abcdef", "safari-web-extension://1234", "ftp://files.example", "favorites:"):
        assert site_of(_look(SAFARI, site=site), _thing(site=site), SAFARI) == site

    for browser_id in (
        "com.google.Chrome.beta", "org.mozilla.firefox", "company.thebrowser.Browser", "com.brave.Browser",
        "com.microsoft.edgemac", "app.zen-browser.zen",
    ):
        assert site_of(_look(App(browser_id, "Browser"), site="file:"), _thing(site="file:"), browser_id) == "file:"


def test_browser_controls_have_no_site() -> None:
    look = _look(SAFARI, site="bank.example")
    for role in ("button", "tab", "field", "link", "menu"):
        assert site_of(look, _thing(role, is_web=False), SAFARI) is None
    assert site_of(look, _thing("button", is_web=False, site="leak.example"), SAFARI) is None

    for over in ("sheet", "alert"):
        sheet = _look(SAFARI, over=over, things=[_thing("button", is_web=False, name="Save")])
        assert site_of(sheet, sheet["things"][0], SAFARI) is None
        assert site_of(sheet, None, SAFARI) is None

    # Empty, incomplete, loading, truncated, or drawn sheets may hide an unknown page.
    canvas = _thing("canvas", is_web=False, name="")
    for over in ("sheet", "alert"):
        assert site_of(_look(SAFARI, over=over, things=[]), None, SAFARI) == ""
        assert site_of(_look(SAFARI, over=over, states=["incomplete"], things=[_thing("button", is_web=False)]), None, SAFARI) == ""
        assert site_of(_look(SAFARI, over=over, states=["loading"], things=[_thing("button", is_web=False)]), None, SAFARI) == ""
        assert site_of(_look(SAFARI, over=over, more=1, things=[_thing("button", is_web=False)]), None, SAFARI) == ""
        assert site_of(_look(SAFARI, over=over, things=[canvas]), None, SAFARI) == ""
        assert site_of(_look(SAFARI, over=over, things=[canvas]), canvas, SAFARI) == ""
        assert site_of(_look(SAFARI, over=over, things=[_thing("button", is_web=False)]), canvas, SAFARI) == ""


def test_browser_window_site_for_drawings_places_and_unknown_goals() -> None:
    look = _look(SAFARI, site="maps.example")
    assert site_of(look, _thing("canvas", is_web=False, name=""), SAFARI) == "maps.example"
    assert site_of(look, _thing("canvas", is_web=False, site="leak.example", name=""), SAFARI) == "maps.example"
    assert site_of(look, _thing("canvas", is_web=True, site="game.example", name=""), SAFARI) == "game.example"
    assert site_of(look, None, SAFARI) == "maps.example"
    assert site_of(look, {}, SAFARI) == "maps.example"


def test_empty_site_in_a_browser_means_an_unknown_page() -> None:
    blank = _look(SAFARI)
    assert site_of(blank, _thing(is_web=True), SAFARI) == ""
    assert site_of(blank, _thing(is_web=True, site=""), SAFARI) == ""
    assert site_of(blank, _thing("canvas", is_web=False, name=""), SAFARI) == ""
    assert site_of(blank, None, SAFARI) == ""
    assert site_of(blank, {}, SAFARI) == ""
    assert site_of(None, None, SAFARI) == ""
    # An unknown frame or web canvas inside a known page must not inherit the outer page's site.
    assert site_of(_look(SAFARI, site="shop.example"), _thing(is_web=True), SAFARI) == ""
    assert site_of(_look(SAFARI, site="shop.example"), _thing("canvas", is_web=True, name=""), SAFARI) == ""
    assert site_of(_look(NOTES, site="shop.example"), _thing("canvas", is_web=True, name=""), NOTES) is None


def test_empty_app_argument_falls_back_to_the_look() -> None:
    safari_file = _look(SAFARI, site="file:")
    safari_blank = _look(SAFARI)
    slack_own = _look(SLACK, site="slack.com")
    for empty in (None, "", "  ", {}, {"name": "Safari"}, App("", "Safari")):
        assert site_of(safari_file, _thing(site="file:"), empty) == "file:"
        assert site_of(safari_blank, _thing(is_web=True), empty) == ""
        assert site_of(slack_own, _thing(site="slack.com"), empty) is None


@pytest.mark.parametrize(
    ("app_id", "own", "foreign"),
    [
        ("com.tinyspeck.slackmacgap", ("slack.com", "app.slack.com", "acme.slack.com", "slack.com:8443", "SLACK.COM"),
         ("evilslack.com", "slack.com.evil.example", "docs.google.com")),
        ("com.tinyspeck.slackmacgap.beta", ("app.slack.com",), ("accounts.google.com",)),
        ("com.hnc.discord", ("discord.com", "canary.discord.com", "discordapp.com"), ("evil.example",)),
        ("com.hnc.discord.canary", ("discord.com",), ("notdiscord.com",)),
        ("notion.id", ("notion.so", "www.notion.so"), ("notion.site",)),
        ("com.linear", ("linear.app",), ("github.com",)),
        ("com.figma.Desktop", ("figma.com",), ("stripe.com",)),
        ("com.microsoft.teams", ("teams.microsoft.com", "teams.live.com"), ("portal.azure.com",)),
        ("com.microsoft.teams2", ("teams.microsoft.com",), ("evil.example",)),
        ("com.google.chat", ("chat.google.com",), ("mail.google.com",)),
    ],
)
def test_other_apps_skip_their_own_sites_and_keep_foreign_http_sites(
    app_id: str, own: tuple[str, ...], foreign: tuple[str, ...]
) -> None:
    app = App(app_id, "App")
    for site in own:
        look = _look(app, site=site)
        assert site_of(look, _thing(site=site), app) is None
        assert site_of(look, _thing("canvas", is_web=False, name=""), app) is None
        assert site_of(look, None, app) is None
    for site in foreign:
        look = _look(app, site=own[0])
        assert site_of(look, _thing(site=site), app) == site
        other_window = _look(app, site=site)
        assert site_of(other_window, _thing("canvas", is_web=False, name=""), app) == site
        assert site_of(other_window, None, app) == site


def test_other_apps_ignore_non_http_and_unknown_sites() -> None:
    for site in (None, "", "file:", "applewebdata://1234", "app://obsidian.md", "capacitor://localhost", "chrome-extension://abcdef", "mailto:", "about:blank"):
        for app in (MAIL, NOTES, SLACK):
            look = _look(app, site=site)
            assert site_of(look, _thing(is_web=True, site=site), app) is None
            assert site_of(look, _thing("canvas", is_web=False, name=""), app) is None
            assert site_of(look, None, app) is None

    for site in ("localhost", "localhost:3000", "127.0.0.1:8080", "[::1]", "[::1]:8080", "shop.example:8443"):
        assert site_of(_look(NOTES, site=site), _thing(site=site), NOTES) == site

    # Native controls in an app with an embedded page still have no site.
    assert site_of(_look(NOTES, site="shop.example"), _thing("button", is_web=False), NOTES) is None
    assert site_of(_look(NOTES), None, NOTES) is None


def test_web_look_fixture_has_sites_and_address() -> None:
    web = json.loads((LOOKS / "web.json").read_text())
    board = json.loads((LOOKS / "board.json").read_text())
    assert web["site"] == "shop.example" and web["address"] == "https://shop.example/order"
    tab = next(thing for thing in web["things"] if thing["n"] == 1)
    button = next(thing for thing in web["things"] if thing["n"] == 72)
    link = next(thing for thing in web["things"] if thing["n"] == 74)
    assert "site" not in tab and site_of(web, tab, web["app"]) is None
    assert all(thing["site"] == "shop.example" for thing in web["things"] if thing["is_web"])
    assert link["address"] == "https://shop.example/order#far"
    assert site_of(web, button, web["app"]) == "shop.example"
    assert site_of(web, None, web["app"]) == "shop.example"
    canvas = next(thing for thing in board["things"] if thing["role"] == "canvas")
    assert site_of(board, canvas, board["app"]) is None
    assert site_of(board, None, board["app"]) is None


async def test_fake_hands_checks_site_in_mark_and_expect(tmp_path: Path) -> None:
    stage = Stage(tmp_path / "hands")
    hands = Hands(stage.program)
    try:
        await hands.allow("a", TEST_APP)
        await hands.watch("a", {"badge": "Works here", "stop": "Stop"})
        web = (await hands.ask("press", session="a", app=TEST_APP, thing=4))["state"]
        assert web["site"] == "shop.example" and web["address"] == "https://shop.example/order"
        assert len(web["mark"]) == 12

        await hands.ask(
            "press", session="a", app=TEST_APP, thing=72, expect={"role": "button", "name": "Add a row", "site": "shop.example"}
        )
        with pytest.raises(HandsProblem) as wrong_site:
            await hands.ask(
                "press", session="a", app=TEST_APP, thing=72, expect={"role": "button", "name": "Add a row", "site": "other.example"}
            )
        assert wrong_site.value.why == "changed"

        stage.play("press", site="other.example")
        with pytest.raises(HandsProblem) as changed_mark:
            await hands.ask("press", session="a", app=TEST_APP, thing=72, expect={"mark": web["mark"]})
        assert changed_mark.value.why == "changed"

        after = await hands.ask("look", session="a", app=TEST_APP)
        assert after["site"] == "other.example" and after["mark"] != web["mark"]

        stage.play("look", site=None)
        unknown = await hands.ask("look", session="a", app=TEST_APP)
        assert "site" not in unknown and unknown["mark"] != after["mark"]
    finally:
        await hands.close()


@pytest.mark.parametrize(
    ("app", "kind"),
    [
        ("chrome.exe", "browser"), ("msedge.exe", "browser"), ("firefox", "browser"), ("Mozilla.Firefox_n80bbvh6b1yt2!App", "browser"),
        ("chrome._crx_cadlkienfkclaiaibeoongdcgmdikeeg", "browser"), ("MSTeams_8wekyb3d8bbwe!MSTeams", "messages"),
        ("91750D7E.Slack_8she8kybcnzg4!Slack", "messages"), ("discord.exe", "messages"), ("olk.exe", "mail"),
        ("Microsoft.OutlookForWindows_8wekyb3d8bbwe!Microsoft.OutlookforWindows", "mail"),
        ("microsoft.windowscommunicationsapps_8wekyb3d8bbwe!microsoft.windowslive.mail", "mail"),
        ("windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel", "settings"),
        ("notepad.exe", ""), ("Microsoft.WindowsNotepad_8wekyb3d8bbwe!App", ""), ("line.exe", "messages"), ("deadline.exe", ""),
    ],
)  # fmt: skip
def test_apps_of_windows_are_known_by_program_and_package(app: str, kind: str) -> None:
    assert kind_of(app) == kind


def test_the_own_sites_of_apps_of_windows() -> None:
    assert sites._is_own("app.slack.com", "91750d7e.slack_8she8kybcnzg4!slack")
    assert sites._is_own("open.spotify.com", "spotify.exe")
    assert not sites._is_own("slack.com.evil.example", "slack.exe")
    assert not sites._is_own("slack.com", "chrome.exe")
