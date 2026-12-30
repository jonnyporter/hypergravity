"""An app, and what kind of app it is. In some of them others write what can be read, and a button says less."""

from __future__ import annotations

import re
from typing import Literal, NamedTuple


class App(NamedTuple):
    """`id` is the name that the system has for it, `name` the one for people.

    On Windows that is the name of its program, such as `chrome.exe`, or of its package, such as `MSTeams_8wekyb3d8bbwe!MSTeams`.
    """

    id: str
    name: str

    def as_data(self) -> dict[str, str]:
        return {"id": self.id, "name": self.name}


Kind = Literal["mail", "messages", "browser", "settings", ""]

_KINDS: dict[Kind, tuple[str, ...]] = {
    "mail": (
        "com.apple.mail", "com.microsoft.outlook", "com.readdle.smartemail", "com.readdle.sparkdesktop", "com.airmail.",
        "it.bloop.airmail", "org.mozilla.thunderbird", "com.freron.mailmate", "com.superhuman.", "com.mimestream.mimestream",
        "ch.protonmail.desktop", "com.canarymail.",
    ),
    "messages": (
        "com.apple.mobilesms", "com.apple.ichat", "com.apple.facetime", "com.tinyspeck.slackmacgap", "net.whatsapp.whatsapp",
        "ru.keepcoder.telegram", "org.telegram.desktop", "com.tdesktop.telegram", "org.whispersystems.signal-desktop",
        "com.hnc.discord", "com.microsoft.teams", "us.zoom.xos", "com.facebook.archon", "com.wire.", "im.riot.app",
        "com.skype.skype", "jp.naver.line.mac", "com.tencent.xinwechat", "com.google.chat",
    ),
    "browser": (
        "com.apple.safari", "com.google.chrome", "org.chromium.chromium", "org.mozilla.firefox", "org.mozilla.nightly",
        "com.microsoft.edgemac", "com.brave.browser", "company.thebrowser.", "com.vivaldi.vivaldi", "com.operasoftware.opera",
        "com.kagi.kagimacos", "app.zen-browser.zen", "com.duckduckgo.macos.browser",
    ),
    "settings": ("com.apple.systempreferences",),
}  # fmt: skip

# Programs of Windows and Linux without their ending, and Windows packages up to the mark of their maker.
_PROGRAMS: dict[Kind, frozenset[str]] = {
    "mail": frozenset((
        "outlook", "olk", "hxoutlook", "hxmail", "wlmail", "thunderbird", "betterbird", "mailbird", "emclient", "mailclient", "postbox",
        "mailspring", "superhuman", "proton mail", "protonmail-bridge-gui", "canary mail", "spark desktop", "spark", "thebat", "thebat64",
        "evolution", "geary", "kmail", "microsoft.windowscommunicationsapps", "microsoft.outlookforwindows", "mozilla.thunderbird",
    )),
    "messages": frozenset((
        "teams", "ms-teams", "slack", "discord", "discordptb", "discordcanary", "whatsapp", "whatsapp.root", "telegram", "telegram-desktop",
        "unigram", "signal", "signal-desktop", "zoom", "messenger", "wire", "element", "element-desktop", "skype", "line", "wechat", "weixin",
        "wechatappex", "phoneexperiencehost", "webexhost", "ciscocollabhost", "viber", "threema", "msteams", "microsoftteams",
        "91750d7e.slack", "5319275a.whatsappdesktop", "5319275a.51895fa4ea97f", "telegrammessengerllp.telegramdesktop",
        "38833ff26ba1d.unigrampreview", "microsoft.skypeapp", "microsoft.yourphone", "facebook.317180b0bb486", "facebook.messenger",
        "zoomcommunications.zoom", "wiredswissgmbh.wire", "naver.linewin8", "tencentwechatlimited.forwindows10",
    )),
    "browser": frozenset((
        "chrome", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "msedge", "microsoft-edge", "firefox", "firefox-esr",
        "librewolf", "waterfox", "floorp", "palemoon", "brave", "brave-browser", "opera", "opera_gx", "vivaldi", "vivaldi-bin", "arc", "dia",
        "zen", "zen-bin", "duckduckgo", "iexplore", "epiphany", "falkon", "comet", "thorium", "chatgpt atlas", "mozilla.firefox",
        "thebrowsercompany.arc", "duckduckgo.desktopbrowser", "microsoft.microsoftedge", "microsoft.microsoftedge.stable",
        "microsoft.microsoftedge.beta", "microsoft.microsoftedge.dev",
    )),
    "settings": frozenset(("systemsettings", "control", "gnome-control-center", "windows.immersivecontrolpanel")),
}  # fmt: skip
_WINDOWS_PACKAGE = re.compile(r"^(?P<name>[^!_]+)_[^!]+![^!]*$")


def program_of(app: str) -> str:
    """The bare name of a program or package of Windows. `chrome._crx_…` is a page that Chrome shows as an app."""
    if "_crx_" in app:
        return app.split(".", 1)[0]
    if package := _WINDOWS_PACKAGE.match(app):
        return package["name"]
    return app.removesuffix(".exe").removesuffix(".desktop")


def kind_of(app: str) -> Kind:
    """By the name that the system has for the app. Versions such as `com.google.chrome.beta` count as the same."""
    app = app.casefold()
    for kind, beginnings in _KINDS.items():
        if any(app == name or app.startswith(name if name.endswith(".") else name + ".") for name in beginnings):
            return kind
    program = program_of(app)
    return next((kind for kind, programs in _PROGRAMS.items() if program in programs), "")


def shows_files(app: str) -> bool:
    """Whether what it shows are names of files, which anybody can have chosen."""
    return app.casefold() in ("com.apple.finder", "explorer.exe", "org.gnome.nautilus", "nautilus")
