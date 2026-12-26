"""An app, and what kind of app it is. In some of them others write what can be read, and a button says less."""

from __future__ import annotations

from typing import Literal, NamedTuple


class App(NamedTuple):
    """`id` is the name that macOS has for it, `name` the one for people."""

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


def kind_of(app: str) -> Kind:
    """By the name that macOS has for the app. Versions such as `com.google.chrome.beta` count as the same."""
    app = app.casefold()
    for kind, beginnings in _KINDS.items():
        if any(app == name or app.startswith(name if name.endswith(".") else name + ".") for name in beginnings):
            return kind
    return ""
