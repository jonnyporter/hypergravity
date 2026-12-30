"""Which site a step in a window acts on.

Browsers get a site for every web page, with an empty string when the page has no known site, and nothing for the
browser's own controls. Other apps get only http and https sites that do not belong to the app itself.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .kinds import App, kind_of, program_of
from .looks import Look, Thing

# Sites that an app uses for its own windows, so allowing the app already covers them.
# Versions such as `com.tinyspeck.slackmacgap.beta` count as the same.
_OWN_SITES: dict[str, tuple[str, ...]] = {
    "com.tinyspeck.slackmacgap": ("slack.com",),
    "com.hnc.discord": ("discord.com", "discordapp.com"),
    "com.microsoft.teams": ("teams.microsoft.com", "teams.live.com"),
    "com.microsoft.teams2": ("teams.microsoft.com", "teams.live.com"),
    "net.whatsapp.whatsapp": ("whatsapp.com", "whatsapp.net"),
    "ru.keepcoder.telegram": ("telegram.org",),
    "org.telegram.desktop": ("telegram.org",),
    "com.tdesktop.telegram": ("telegram.org",),
    "org.whispersystems.signal-desktop": ("signal.org",),
    "us.zoom.xos": ("zoom.us", "zoom.com"),
    "com.facebook.archon": ("messenger.com",),
    "com.wire.": ("wire.com",),
    "im.riot.app": ("element.io",),
    "com.skype.skype": ("skype.com",),
    "jp.naver.line.mac": ("line.me",),
    "com.tencent.xinwechat": ("wechat.com", "weixin.qq.com"),
    "com.google.chat": ("chat.google.com",),
    "ch.protonmail.desktop": ("proton.me", "protonmail.com"),
    "com.superhuman.": ("superhuman.com",),
    "com.microsoft.outlook": ("outlook.office.com", "outlook.live.com", "outlook.office365.com", "outlook.cloud.microsoft"),
    "com.mimestream.mimestream": ("mimestream.com",),
    "com.readdle.sparkdesktop": ("sparkmailapp.com",),
    "org.zulip.zulip-electron": ("zulipchat.com", "zulip.com"),
    "notion.id": ("notion.so",),
    "com.figma.desktop": ("figma.com",),
    "com.linear": ("linear.app",),
    "com.spotify.client": ("spotify.com",),
    "com.todoist.mac.todoist": ("todoist.com",),
    "com.atlassian.trello": ("trello.com",),
    "com.electron.asana": ("asana.com",),
    "com.electron.realtimeboard": ("miro.com",),
    "com.loom.desktop": ("loom.com",),
    "com.clickup.desktop-app": ("clickup.com",),
    "com.airtable.airtable": ("airtable.com",),
    "com.monday.desktop": ("monday.com",),
    "com.basecamp.bc3": ("basecamp.com",),
    "com.basecamp.bc4": ("basecamp.com",),
    "com.anthropic.claudefordesktop": ("claude.ai",),
    "com.openai.chat": ("chatgpt.com",),
    "com.postmanlabs.mac": ("postman.com",),
    "com.github.githubclient": ("github.com",),
}
# The same by the names of programs and packages on Windows and Linux.
_OWN_SITES_ELSEWHERE: dict[str, tuple[str, ...]] = {
    "slack": ("slack.com",),
    "91750d7e.slack": ("slack.com",),
    "discord": ("discord.com", "discordapp.com"),
    "discordptb": ("discord.com", "discordapp.com"),
    "discordcanary": ("discord.com", "discordapp.com"),
    "teams": ("teams.microsoft.com", "teams.live.com"),
    "ms-teams": ("teams.microsoft.com", "teams.live.com", "teams.cloud.microsoft"),
    "msteams": ("teams.microsoft.com", "teams.live.com", "teams.cloud.microsoft"),
    "microsoftteams": ("teams.microsoft.com", "teams.live.com", "teams.cloud.microsoft"),
    "whatsapp": ("whatsapp.com", "whatsapp.net"),
    "whatsapp.root": ("whatsapp.com", "whatsapp.net"),
    "5319275a.whatsappdesktop": ("whatsapp.com", "whatsapp.net"),
    "telegram": ("telegram.org",),
    "telegram-desktop": ("telegram.org",),
    "telegrammessengerllp.telegramdesktop": ("telegram.org",),
    "signal": ("signal.org",),
    "signal-desktop": ("signal.org",),
    "zoom": ("zoom.us", "zoom.com"),
    "zoomcommunications.zoom": ("zoom.us", "zoom.com"),
    "messenger": ("messenger.com",),
    "facebook.317180b0bb486": ("messenger.com",),
    "wire": ("wire.com",),
    "element": ("element.io",),
    "element-desktop": ("element.io",),
    "skype": ("skype.com",),
    "microsoft.skypeapp": ("skype.com",),
    "line": ("line.me",),
    "naver.linewin8": ("line.me",),
    "wechat": ("wechat.com", "weixin.qq.com"),
    "weixin": ("wechat.com", "weixin.qq.com"),
    "proton mail": ("proton.me", "protonmail.com"),
    "superhuman": ("superhuman.com",),
    "outlook": ("outlook.office.com", "outlook.live.com", "outlook.office365.com", "outlook.cloud.microsoft"),
    "olk": ("outlook.office.com", "outlook.live.com", "outlook.office365.com", "outlook.cloud.microsoft"),
    "microsoft.outlookforwindows": ("outlook.office.com", "outlook.live.com", "outlook.office365.com", "outlook.cloud.microsoft"),
    "spark desktop": ("sparkmailapp.com",),
    "zulip": ("zulipchat.com", "zulip.com"),
    "notion": ("notion.so",),
    "figma": ("figma.com",),
    "linear": ("linear.app",),
    "spotify": ("spotify.com",),
    "spotifyab.spotifymusic": ("spotify.com",),
    "todoist": ("todoist.com",),
    "88449bc3.todoistto-dolisttaskmanager": ("todoist.com",),
    "trello": ("trello.com",),
    "45273liamforsyth.pawsfortrello": ("trello.com",),
    "asana": ("asana.com",),
    "miro": ("miro.com",),
    "loom": ("loom.com",),
    "clickup": ("clickup.com",),
    "airtable": ("airtable.com",),
    "monday.com": ("monday.com",),
    "basecamp": ("basecamp.com",),
    "basecamp 3": ("basecamp.com",),
    "basecamp 4": ("basecamp.com",),
    "claude": ("claude.ai",),
    "chatgpt": ("chatgpt.com",),
    "openai.chatgpt-desktop": ("chatgpt.com",),
    "postman": ("postman.com",),
    "githubdesktop": ("github.com",),
}

# The hands format http and https sites as a host with an optional port, never with a scheme.
_HTTP = re.compile(r"^(?:\[[0-9a-f:.]+\]|[^.:/\s][^:/\s]*)(?::\d+)?$")


def _app_id(app: App | Mapping[str, Any] | str | None, look: Look) -> str:
    if isinstance(app, App):
        found = app.id
    elif isinstance(app, Mapping):
        found = str(app.get("id") or "")
    elif isinstance(app, str):
        found = app
    else:
        found = ""
    return (found.strip() or str((look.get("app") or {}).get("id") or "").strip()).casefold()


def _clean(value: Any) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _is_http(site: str) -> bool:
    return bool(site) and _HTTP.fullmatch(site) is not None


def _host(site: str) -> str:
    if site.startswith("["):
        return site.partition("]")[0][1:]
    return site.partition(":")[0].rstrip(".")


def _is_own(site: str, app_id: str) -> bool:
    host = _host(site)
    for prefix, domains in _OWN_SITES.items():
        if app_id == prefix or app_id.startswith(prefix if prefix.endswith(".") else prefix + "."):
            if any(host == domain or host.endswith("." + domain) for domain in domains):
                return True
    return any(host == domain or host.endswith("." + domain) for domain in _OWN_SITES_ELSEWHERE.get(program_of(app_id), ()))


def _is_native_sheet(window: Look, thing: Thing | None) -> bool:
    """Whether a browser sheet or alert was read completely and holds only native controls."""
    if not window.get("over") or (thing and thing.get("role") == "canvas"):
        return False
    states = window.get("states") or ()
    if "incomplete" in states or "loading" in states or window.get("more"):
        return False
    things = window.get("things") or ()
    return bool(things) and not any(t.get("is_web") or t.get("role") == "canvas" for t in things)


def site_of(look: Look | None, thing: Thing | None, app: App | Mapping[str, Any] | str | None = None) -> str | None:
    """The site of a step, `""` for a browser page whose site is unknown, or `None` when no site applies."""
    window = look or {}
    app_id = _app_id(app, window)
    is_browser = kind_of(app_id) == "browser"

    if thing and thing.get("is_web"):
        site = _clean(thing.get("site"))
    elif thing and thing.get("role") != "canvas":
        return None
    else:
        site = _clean(window.get("site"))
        if not site and is_browser and _is_native_sheet(window, thing):
            return None

    if is_browser:
        return site
    if not _is_http(site) or _is_own(site, app_id):
        return None
    return site
