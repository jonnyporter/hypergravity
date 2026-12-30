"""Instant local reflex harness for Slingshot.

Handles app focus and bounded viewport requests directly via Hands without waiting on a language
model. A more complex task may still name a target app to focus before the opening look.
"""

from __future__ import annotations

import asyncio
import re
import sys
import time
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from . import words
from .hands import HandsProblem
from .kinds import kind_of
from .looks import cut

if TYPE_CHECKING:
    from .computer import Computer

BROWSER_TARGET = "__browser__"

_APP_ALIASES: dict[str, str] = {
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "vscode": "Visual Studio Code",
    "vs code": "Visual Studio Code",
    "settings": "System Settings",
    "system preferences": "System Settings",
    "preferences": "System Settings",
    "imessage": "Messages",
    "apple music": "Music",
    "apple mail": "Mail",
    "apple notes": "Notes",
    "apple maps": "Maps",
    "apple photos": "Photos",
    "apple tv": "TV",
    "photoshop": "Adobe Photoshop",
    "illustrator": "Adobe Illustrator",
    "lightroom": "Adobe Lightroom",
    "word": "Microsoft Word",
    "excel": "Microsoft Excel",
    "powerpoint": "Microsoft PowerPoint",
    "outlook": "Microsoft Outlook",
    "teams": "Microsoft Teams",
    "edge": "Microsoft Edge",
    "brave": "Brave Browser",
    "pixelmator": "Pixelmator Pro",
}
if sys.platform != "darwin":
    _APP_ALIASES |= {
        "settings": "Settings", "system settings": "Settings", "windows settings": "Settings", "system preferences": "Settings",
        "preferences": "Settings", "control panel": "Control Panel", "finder": "File Explorer", "explorer": "File Explorer",
        "files": "File Explorer", "windows explorer": "File Explorer", "brave": "Brave", "calendar": "Calendar", "photos": "Photos",
        "text edit": "Notepad", "textedit": "Notepad", "app store": "Microsoft Store", "store": "Microsoft Store",
    }  # fmt: skip

_BROWSER_IDS: tuple[str, ...] = (
    "com.google.chrome",
    "com.apple.safari",
    "company.thebrowser.browser",
    "company.thebrowser.dia",
    "org.mozilla.firefox",
    "com.brave.browser",
    "com.microsoft.edgemac",
    "com.vivaldi.vivaldi",
    "com.operasoftware.opera",
    "app.zen-browser.zen",
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "brave.exe",
    "arc.exe",
    "vivaldi.exe",
    "opera.exe",
    "zen.exe",
)
# On Windows a browser with an id that is not in the list, such as one from the store, still is one.
_SYSTEM_BROWSER = {"darwin": ("com.apple.safari", "Safari"), "win32": ("msedge.exe", "Microsoft Edge")}.get(sys.platform, ("firefox", "Firefox"))


def _is_browser(app: str) -> bool:
    app = app.casefold()
    return app in _BROWSER_IDS or sys.platform != "darwin" and "_crx_" not in app and kind_of(app) == "browser"



_POLITE_PREFIX = re.compile(
    r"^(?:(?:hey|hi|ok|okay|please|just|go\s+ahead\s+and|can\s+you|could\s+you|would\s+you|"
    r"will\s+you|i\s+need\s+you\s+to|i\s+want\s+you\s+to|let'?s|first)\s+)+",
    re.I,
)
_POLITE_SUFFIX = re.compile(r"(?:\s+(?:please|for\s+me|right\s+now|now|thanks|thank\s+you))+$", re.I)
_URL_OR_PATH = re.compile(
    r"://|\bwww\.|[/~\\]|\.(?:com|org|net|io|dev|gov|edu|ai|co|pdf|txt|md|png|jpg|jpeg|csv|json|py|swift|html)\b",
    re.I,
)

_FRONT_SUFFIX = r"(?:to\s+(?:the\s+)?front|in\s+front(?:\s+of\s+me)?|up|back\s+up|on\s+(?:my\s+)?screen|to\s+focus)"
_PURE_OPEN_DIRECT = re.compile(
    rf"^(?:open(?:\s+up)?|launch|start|show(?:\s+me)?|focus(?:\s+on)?|activate|switch\s+to|"
    rf"go\s+to|jump\s+to|take\s+me\s+to|pull\s+up|bring\s+up|raise|unhide|restore)\s+"
    rf"(?P<app>.+?)(?:\s+{_FRONT_SUFFIX})?$",
    re.I,
)
_PURE_OPEN_BRING = re.compile(
    rf"^(?:bring|put)\s+(?P<app>.+?)\s+{_FRONT_SUFFIX}$",
    re.I,
)
_RETURN_TO_APP = re.compile(
    r"^(?:(?:go|switch|jump|take me|bring me) back to|return (?:back )?to|back to) (?P<app>.+)$",
    re.I,
)
_OTHER_DESTINATION = re.compile(
    r"\b(?:in|on|via|history|repo(?:sitory)?|project|site|website|webpage|bookmarks?|previous|last)\b"
    r"|\bgithub\b(?! (?:desktop|app(?:lication)?|window)\b)",
    re.I,
)

_SPECULATIVE_LEADING = re.compile(
    rf"^(?:open(?:\s+up)?|launch|start|show(?:\s+me)?|focus(?:\s+on)?|activate|switch\s+to|"
    rf"go\s+to|jump\s+to|take\s+me\s+to|pull\s+up|bring\s+up|bring|put)\s+"
    rf"(?P<app>[A-Za-z0-9][A-Za-z0-9 .&+'-]{{0,38}}?)"
    rf"(?:\s+{_FRONT_SUFFIX})?"
    rf"(?:\s*(?:,|\band\b|\bthen\b|\bto\b)\s+.+)$",
    re.I,
)

_ONLINE_TASK = re.compile(
    r"(?:^|\b)(?:go\s+online|hop\s+online|get\s+online|look\s+(?:it\s+|that\s+)?(?:up\s+)?online|"
    r"search\s+(?:for\s+.+?\s+)?online|search\s+online|check\s+online|find\s+(?:out\s+)?online|"
    r"browse\s+the\s+web|search\s+the\s+web|look\s+(?:it\s+|that\s+)?up\s+on\s+the\s+web)\b",
    re.I,
)

_DISQUALIFYING_WORDS = frozenset({
    # Connectors and clause starters
    "and", "then", "also", "because", "so", "but", "or", "when", "while", "if",
    "after", "before", "into", "from", "with", "about", "for", "to", "that", "which", "how",
    # Task verbs
    "search", "find", "check", "write", "make", "fix", "look", "read", "edit", "send",
    "email", "type", "click", "press", "play", "compose", "draft", "create", "delete",
    "close", "quit", "summarize", "explain", "help", "tell", "ask", "scroll", "zoom",
    "refresh", "reload", "undo", "redo", "copy", "paste", "save", "download", "upload",
    "install", "update", "buy", "order", "pay", "book", "schedule", "reply", "answer",
    "translate", "clean", "improve", "better", "brighter", "darker", "figure", "change",
    # Generic nouns and UI parts that are not app names
    "online", "web", "internet", "tab", "tabs", "page", "link", "file", "folder",
    "document", "picture", "photo", "image", "video", "song", "list", "menu", "dropdown",
    "popup", "dialog", "sheet", "panel", "sidebar", "drawer", "toolbar", "inspector",
    "section", "group", "item", "row", "cell", "field", "button", "slider", "switch",
    "checkbox", "options", "choices", "this", "it", "here", "there", "something",
    "anything", "everything", "front", "screen", "window", "back", "forward", "new",
    "a", "an", "the", "my", "me", "up", "down", "top", "bottom",
})

_DESTRUCTIVE_WORDS = frozenset({
    "close", "quit", "exit", "delete", "remove", "trash", "send", "buy", "purchase",
    "pay", "submit", "publish", "post", "erase", "wipe", "clear", "reset", "kill", "terminate",
})

_Action = tuple[str, dict[str, Any], str]
_INSTANT_ACTIONS: dict[str, _Action] = {
    "scroll down": ("scroll", {"to": "down"}, "Scrolled down."),
    "page down": ("scroll", {"to": "down"}, "Scrolled down."),
    "scroll up": ("scroll", {"to": "up"}, "Scrolled up."),
    "page up": ("scroll", {"to": "up"}, "Scrolled up."),
    "scroll to top": ("scroll", {"to": "top"}, "Scrolled to the top."),
    "scroll to the top": ("scroll", {"to": "top"}, "Scrolled to the top."),
    "back to the top": ("scroll", {"to": "top"}, "Scrolled to the top."),
    "go to top": ("scroll", {"to": "top"}, "Scrolled to the top."),
    "go to the top": ("scroll", {"to": "top"}, "Scrolled to the top."),
    "scroll to bottom": ("scroll", {"to": "bottom"}, "Scrolled to the bottom."),
    "scroll to the bottom": ("scroll", {"to": "bottom"}, "Scrolled to the bottom."),
    "go to bottom": ("scroll", {"to": "bottom"}, "Scrolled to the bottom."),
    "go to the bottom": ("scroll", {"to": "bottom"}, "Scrolled to the bottom."),
    "new tab": ("keys", {"keys": "cmd+t"}, "Opened a new tab."),
    "open a new tab": ("keys", {"keys": "cmd+t"}, "Opened a new tab."),
    "open new tab": ("keys", {"keys": "cmd+t"}, "Opened a new tab."),
    "refresh": ("keys", {"keys": "cmd+r"}, "Refreshed."),
    "refresh page": ("keys", {"keys": "cmd+r"}, "Refreshed."),
    "refresh the page": ("keys", {"keys": "cmd+r"}, "Refreshed."),
    "refresh this page": ("keys", {"keys": "cmd+r"}, "Refreshed."),
    "reload": ("keys", {"keys": "cmd+r"}, "Reloaded."),
    "reload page": ("keys", {"keys": "cmd+r"}, "Reloaded."),
    "reload the page": ("keys", {"keys": "cmd+r"}, "Reloaded."),
    "reload this page": ("keys", {"keys": "cmd+r"}, "Reloaded."),
    "undo": ("keys", {"keys": "cmd+z"}, "Undid the last step."),
    "undo that": ("keys", {"keys": "cmd+z"}, "Undid the last step."),
    "undo last change": ("keys", {"keys": "cmd+z"}, "Undid the last step."),
    "redo": ("keys", {"keys": "cmd+shift+z"}, "Redid the last step."),
    "redo that": ("keys", {"keys": "cmd+shift+z"}, "Redid the last step."),
    "go back": ("keys", {"keys": "cmd+["}, "Went back."),
    "back": ("keys", {"keys": "cmd+["}, "Went back."),
    "navigate back": ("keys", {"keys": "cmd+["}, "Went back."),
    "go forward": ("keys", {"keys": "cmd+]"}, "Went forward."),
    "forward": ("keys", {"keys": "cmd+]"}, "Went forward."),
    "navigate forward": ("keys", {"keys": "cmd+]"}, "Went forward."),
    "zoom in": ("keys", {"keys": "cmd+="}, "Zoomed in."),
    "zoom out": ("keys", {"keys": "cmd+-"}, "Zoomed out."),
}

# These shortcuts have unrelated meanings in editors, mail and chat. Never
# send them to an app by display name or because it was frontmost last time.
_BROWSER_SHORTCUTS = {
    "next tab": ("ctrl+tab", "Switched to the next tab."),
    "previous tab": ("ctrl+shift+tab", "Switched to the previous tab."),
    "select the address bar": ("cmd+l", "Selected the address bar."),
    "focus the address bar": ("cmd+l", "Selected the address bar."),
    "find on this page": ("cmd+f", "Opened Find."),
}


def _browser_shortcut(text: str) -> tuple[str, str] | None:
    key = _strip_polite(text).casefold()
    tab = re.fullmatch(r"(?:go|switch) to (?:the )?((?:next|previous) tab)", key)
    return _BROWSER_SHORTCUTS.get(tab[1] if tab else key)


@dataclass(frozen=True, slots=True)
class ReflexResult:
    reply: str
    app_id: str | None = None
    app_name: str | None = None
    action: str = ""


def _strip_polite(text: str) -> str:
    cleaned = " ".join(text.strip().split())
    cleaned = cleaned.rstrip(".!?").strip()
    cleaned = _POLITE_PREFIX.sub("", cleaned).strip()
    cleaned = _POLITE_SUFFIX.sub("", cleaned).strip()
    return cleaned.rstrip(".!?").strip()


def refers_to_opened_app(text: str) -> bool:
    """Resolve a follow-up only. Never turn closing into an instant action."""
    if not text or len(text) > 120 or text.splitlines() != [text]:
        return False
    return bool(re.fullmatch(
        r"(?:close|quit|exit)(?: (?:it|that|that one|that app|the app|the last (?:one|app)"
        r"(?: (?:i|you|we) (?:just )?opened)?|the (?:one|app) (?:i|you|we) (?:just )?opened))?",
        _strip_polite(text).casefold(),
    ))


@dataclass(frozen=True, slots=True)
class OpenedApp:
    """One live reference, never a permission. An unverified launch replaces any older target."""
    id: str = ""
    pid: int | None = None
    expires: float = 0

    @classmethod
    def from_launch(cls, expected: str, app: dict[str, Any]) -> OpenedApp:
        pid = app.get("pid")
        if app.get("id") != expected or not isinstance(pid, int) or pid <= 0:
            return cls()
        return cls(expected, pid, time.monotonic() + 90)

    def matches(self, app: dict[str, Any]) -> bool:
        return bool(self.id and self.id == app["id"] and self.pid == app.get("pid") and app.get("is_running"))


def _clean_app_candidate(raw: str) -> str | None:
    candidate = " ".join(raw.strip().strip("\"'").split())
    candidate = re.sub(r"^(?:the|my)\s+", "", candidate, flags=re.I).strip()
    candidate = re.sub(r"(?:\.app|\s+app(?:lication)?|\s+window)$", "", candidate, flags=re.I).strip()
    if not candidate or len(candidate) < 2 or len(candidate) > 40:
        return None
    if _URL_OR_PATH.search(candidate):
        return None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .&+'-]*", candidate):
        return None
    if sys.platform != "darwin" and candidate.casefold() in ("file explorer", "control panel"):
        return candidate
    parts = candidate.split()
    if not (1 <= len(parts) <= 4) or candidate.isdigit():
        return None
    if any(word.casefold() in _DISQUALIFYING_WORDS for word in parts):
        return None
    return candidate


def parse_open_app(text: str) -> str | None:
    """Strictly matches pure single-intent open, show, focus, or switch-to-app requests."""
    if not text or len(text) > 120 or text.splitlines() != [text] or _ABORT.search(text):
        return None
    if _URL_OR_PATH.search(text) or any(ch in text for ch in (",", ";", ":")):
        return None
    cleaned = _strip_polite(text)
    if not cleaned:
        return None
    if returning := _RETURN_TO_APP.fullmatch(cleaned):
        # A bare "go back" stays a history command. A named tab or site belongs to the browser.
        if "?" in text or _OTHER_DESTINATION.search(returning["app"]):
            return None
        return _clean_app_candidate(returning["app"])
    match = _PURE_OPEN_DIRECT.fullmatch(cleaned) or _PURE_OPEN_BRING.fullmatch(cleaned)
    if not match:
        return None
    return _clean_app_candidate(match.group("app"))


_ABORT = re.compile(
    r"\b(?:if|unless|until|except|instead|don't|don’t|not|never|nevermind|cancel|wait|stop|"
    r"no|actually|i mean|i meant|scratch that|hold on|on second thought)\b", re.I,
)
_CORRECT = re.compile(
    r"(?:^|[,.]? )(?:(?:no,? )?(?:actually|i mean|i meant)|no),? "
)
_FOLLOW = re.compile(r"(?:,?\s+(?:and(?: then)?|then)\s+|,\s+)", re.I)
_NEXT = re.compile(r",? (?:and(?: then)?|then) ")
_PAGES = {
    "a bit": .25, "a little": .25, "a little bit": .25, "half a page": .5,
    "a page": 1, "one page": 1, "1 page": 1, "two pages": 2, "2 pages": 2,
    "three pages": 3, "3 pages": 3,
}


def _sized_scroll(direction: str, pages: float) -> _Action:
    amount = {.25: "a little", .5: "half a page", 1: "a page", 2: "2 pages", 3: "3 pages"}[pages]
    return "scroll", {"to": direction, "pages": pages}, f"Scrolled {direction} {amount}."


def _viewport(text: str, after: _Action | None = None) -> _Action | None:
    """Only a preceding viewport instruction in this utterance can supply a missing verb."""
    if after and after[0] == "keys" and text in ("in", "out"):
        text = "zoom " + text
    if after and after[0] == "scroll" and text.startswith(("up", "down", "to ")):
        text = "scroll " + text
    if sized := re.fullmatch(r"scroll (?:(up|down) (.+)|(.+) (up|down))", text):
        direction, amount = sized[1] or sized[4], sized[2] or sized[3]
        if amount in _PAGES:
            return _sized_scroll(direction, _PAGES[amount])
    action = _INSTANT_ACTIONS.get(text)
    if action and (action[0] == "scroll" or text in ("zoom in", "zoom out")):
        return action
    return None


def _viewport_clause(text: str, after: _Action | None = None) -> _Action | None:
    """A correction replaces the current move. Never execute the abandoned request."""
    if len(text) > 80:
        return None
    halves = _CORRECT.split(text, maxsplit=1)
    if len(halves) == 1:
        return _viewport(text, after)
    first, replacement = halves
    if not first and after:
        return None
    original = _viewport(first, after) if first else None
    if first and not original:
        return None
    replacement = replacement.removesuffix(" instead")
    if original and original[1].get("to") in ("up", "down"):
        if replacement in _PAGES:
            return _sized_scroll(original[1]["to"], _PAGES[replacement])
        if replacement in ("up", "down") and "pages" in original[1]:
            return _sized_scroll(replacement, original[1]["pages"])
    return _viewport(replacement, original)


def _viewport_moves(text: str) -> tuple[_Action, ...]:
    """Require an explicit connector and validate both moves before claiming an app."""
    parts = _NEXT.split(_strip_polite(text).casefold(), maxsplit=1)
    first = _viewport_clause(parts[0])
    if not first:
        return ()
    if len(parts) == 1:
        return (first,)
    second = _viewport_clause(parts[1], first)
    return (first, second) if second else ()


def parse_speculative_app(text: str) -> str | None:
    """Detects a leading target app in compound requests, or browser intent for online tasks."""
    if not text or len(text) > 400 or text.splitlines() != [text]:
        return None
    if pure := parse_open_app(text):
        return pure
    cleaned = _strip_polite(text)
    if not cleaned or _ABORT.search(cleaned):
        return None
    if match := _SPECULATIVE_LEADING.fullmatch(cleaned):
        candidate = _clean_app_candidate(match.group("app"))
        if candidate is not None:
            return candidate
    if _ONLINE_TASK.match(cleaned):
        return BROWSER_TARGET
    return None


def parse_instant_action(text: str) -> _Action | None:
    """Strictly matches pure, safe, reversible single-command viewport or navigation reflexes."""
    if not text or len(text) > 80 or text.splitlines() != [text]:
        return None
    raw_words = {word.casefold() for word in re.findall(r"[A-Za-z]+", text)}
    if raw_words & _DESTRUCTIVE_WORDS:
        return None
    cleaned = _strip_polite(text).casefold()
    return _INSTANT_ACTIONS.get(cleaned) or _viewport_clause(cleaned)


_SECONDARY_BUNDLE_TAGS = (".canary", ".beta", ".dev", ".helper", ".app.", ".nightly", ".insiders")


def pick_best_app(matches: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Picks the single most likely app instance when multiple copies match."""
    def rank(item: tuple[int, dict[str, Any]]) -> tuple[int, int, int, int, int, int]:
        idx, app = item
        bid = str(app.get("id") or "").casefold()
        is_secondary = any(tag in bid for tag in _SECONDARY_BUNDLE_TAGS)
        return (
            0 if app.get("is_hovered") else 1,
            0 if app.get("is_front") else 1,
            0 if app.get("is_on_screen") else 1,
            0 if app.get("is_running") else 1,
            1 if is_secondary else 0,
            idx,
        )

    return min(enumerate(matches), key=rank)[1]


async def resolve_app(computer: Computer, query: str, *, session_id: str | None = None) -> dict[str, Any] | None:
    """Resolves an app query or alias against Hands, returning None if blocked or genuinely ambiguous."""
    cleaned = query.strip().removesuffix(".app").strip()
    if not cleaned:
        return None
    async def lookup(search: str | None = None) -> list[dict[str, Any]]:
        if session_id is not None and hasattr(computer, "apps_for"):
            return await computer.apps_for(session_id, search)
        return await computer.apps() if search is None else await computer.apps(search)

    if cleaned == BROWSER_TARGET:
        running = await lookup()
        browsers = [app for app in running if app["is_running"] and _is_browser(app["id"])]
        if browsers:
            front = [app for app in browsers if app.get("is_front")]
            if front:
                return pick_best_app(front)
            on_screen = [app for app in browsers if app.get("is_on_screen")]
            if on_screen:
                return pick_best_app(on_screen)
            rank = {bid: idx for idx, bid in enumerate(_BROWSER_IDS)}
            return min(browsers, key=lambda app: rank.get(app["id"].casefold(), 999))
        known, called = _SYSTEM_BROWSER
        own = await lookup(called)
        exact = [app for app in own if app["id"].casefold() == known or app["name"].casefold() == called.casefold()]
        return pick_best_app(exact) if exact else None

    target = _APP_ALIASES.get(cleaned.casefold(), cleaned)
    found = await lookup(target)
    if not found and target.casefold() != cleaned.casefold():
        found = await lookup(cleaned)
    if not found:
        return None
    wanted = {target.casefold(), cleaned.casefold()}
    exact = [app for app in found if app["id"].casefold() in wanted or app["name"].casefold() in wanted]
    if exact:
        return pick_best_app(exact)
    if len({app["name"].casefold() for app in found}) == 1 or len({app["id"].casefold() for app in found}) == 1:
        return pick_best_app(found)
    return found[0] if len(found) == 1 else None


def _live(computer: Computer, session: str) -> bool:
    return session in computer.live and computer.is_on(session)


async def _release(computer: Computer, session: str, *, keep_watch: bool = False) -> None:
    """Revoke even when the badge failed. Never leave the app claimed after cancellation."""
    desk = computer.desk(session)
    try:
        with suppress(HandsProblem):
            await computer.hands.forbid(session)
        if keep_watch and _live(computer, session):
            return
        desk._watch_active = False
        with suppress(HandsProblem):
            if _live(computer, session):
                await computer.hands.watch(session, {"badge": words.MARK, "stop": words.STOP}, live=True, idle=True)
            else:
                await computer.hands.unwatch(session)
    finally:
        computer.free(desk)


async def _prepare_live_hands(computer: Computer, session_id: str, app_id: str) -> bool:
    desk = computer.desk(session_id)
    if desk._leaving is not None:
        await asyncio.shield(desk._leaving)
    if not _live(computer, session_id) or not computer.take(app_id, desk):
        return False
    ready = False
    try:
        await computer.hands.started()
        if not _live(computer, session_id):
            return False
        if not desk._may_go_on:
            await computer.hands.ask("go_on", session=session_id)
            desk._may_go_on = True
        await computer.hands.watch(
            session_id, {"badge": words.MARK, "stop": words.STOP}, live=True, idle=False,
        )
        desk._watch_active = True
        if not _live(computer, session_id):
            return False
        relaxed = computer.is_relaxed(session_id)
        if relaxed:
            await computer.hands.allow(session_id, app_id, relaxed=True)
        else:
            await computer.hands.allow(session_id, app_id)
        ready = _live(computer, session_id) and relaxed == computer.is_relaxed(session_id)
        return ready
    finally:
        if not ready:
            await _release(computer, session_id)


async def _front(computer: Computer, session_id: str) -> dict[str, Any] | None:
    running = await computer.apps_for(session_id)
    active = [app for app in running if app.get("is_front") and app["is_running"]]
    return active[0] if len(active) == 1 else None


async def try_instant(computer: Computer, session_id: str, text: str) -> ReflexResult | None:
    """Run one command or a verified pair of viewport moves, optionally after app focus."""
    if not _live(computer, session_id) or len(text) > 160 or text.splitlines() != [text]:
        return None
    browser = _browser_shortcut(text)
    action = ("keys", {"keys": browser[0]}, browser[1]) if browser else parse_instant_action(text)
    query = None if action else parse_open_app(text)
    actions = (action,) if action else ()
    if not actions and not query:
        actions = _viewport_moves(text)
        if not actions:
            parts = _FOLLOW.split(text, maxsplit=1)
            if len(parts) != 2 or not (query := parse_open_app(parts[0])):
                return None
            # Return requests only select an app when the entire utterance is unambiguous.
            if _RETURN_TO_APP.fullmatch(_strip_polite(parts[0])):
                return None
            # A correction immediately after the app may be replacing the app itself.
            if _ABORT.match(_strip_polite(parts[1])) or not (actions := _viewport_moves(parts[1])):
                return None
    try:
        desk = computer.desk(session_id)
        desk.last_opened = OpenedApp() if query else None
        relaxed = computer.is_relaxed(session_id)
        app = await resolve_app(computer, query, session_id=session_id) if query else await _front(computer, session_id)
        if app is None or relaxed != computer.is_relaxed(session_id):
            return None
        target = app["id"]
        if browser and not _is_browser(target):
            return None
        name = cut(computer.scrub(session_id, app["name"]), 100)
        if not await _prepare_live_hands(computer, session_id, target):
            return None
        opened = False
        replies: list[str] = []

        def stopped(reason: str, action: str = "stopped") -> ReflexResult:
            return ReflexResult(" ".join([*replies, reason]), target, name, action)

        try:
            pid = app.get("pid")
            if relaxed != computer.is_relaxed(session_id):
                return stopped("Stopped before the first step.")
            if query:
                computer.desk(session_id).record.timeline.step()
                pid_opt = {"pid": pid} if pid is not None else {}
                launch = await computer.hands.ask("open", limit=15, session=session_id, app=target, **pid_opt)
                opened = True
                if not _live(computer, session_id):
                    return ReflexResult("Stopped.", target, name, "open")
                computer.in_front[session_id] = target
                desk.last_opened = OpenedApp.from_launch(target, launch.get("app", {}))
                if not actions:
                    return ReflexResult(f"{name} is in front.", target, name, "open")
                if not app["is_running"]:
                    pid = launch.get("app", {}).get("pid")
                    if pid is None:
                        return stopped(f"Stopped before the next step. Check that {name} is in front.")
            options: dict[str, Any] = {}
            for index, (do, args, reply) in enumerate(actions):
                if opened or index:
                    if not _live(computer, session_id) or relaxed != computer.is_relaxed(session_id):
                        return stopped("Stopped before the next step.")
                    front = await _front(computer, session_id)
                    if (
                        not front or front["id"] != target or (pid is not None and pid != front.get("pid"))
                        or not _live(computer, session_id) or relaxed != computer.is_relaxed(session_id)
                    ):
                        return stopped(f"Stopped before the next step. Check that {name} is in front.")
                    pid = front.get("pid")
                if pid is not None:
                    options["pid"] = pid
                computer.desk(session_id).record.timeline.step()
                quick = {"quick": True} if do == "scroll" else {}
                done = await computer.hands.ask(do, limit=10, session=session_id, app=target, **options, **quick, **args)
                if done.get("cut"):
                    return stopped(f"I stopped before confirming the change in {name}.", "unconfirmed")
                if do == "scroll" and done.get("how") == "nothing":
                    reply = "Already at the top." if args["to"] in ("up", "top") else "Already at the bottom."
                replies.append(reply)
                if index + 1 < len(actions):
                    # Hands checks this mark (including window ID) against the active window
                    # immediately before the next input. Never raise an old window by number.
                    state = done.get("state") or {}
                    if (
                        not state.get("mark") or state.get("app", {}).get("id") != target
                        or state.get("over") or "modal" in state.get("states", ())
                        or {"window_closed", "app_closed", "disabled"} & set(done.get("notes", ()))
                    ):
                        return stopped(f"Stopped before the next step. Check the window in {name}.")
                    options["expect"] = {"mark": state["mark"]}
            if opened:
                replies.insert(0, f"{name} is in front.")
            return ReflexResult(" ".join(replies), target, name, actions[-1][0])
        except HandsProblem as problem:
            # A model fallback would replay a completed move or one with a lost reply.
            if problem.is_unsure:
                return stopped(f"I couldn’t confirm the last step in {name}. I stopped there.", "unconfirmed")
            if opened or replies:
                return stopped(f"Stopped before the next step. Check the window in {name}.")
            return None
        finally:
            await _release(computer, session_id)
    except HandsProblem:
        return None


async def speculative_focus(computer: Computer, session_id: str, text: str) -> dict[str, Any] | None:
    """Opens or raises a leading target app for compound requests before the opening look runs."""
    if not computer.is_on(session_id) or session_id not in computer.live:
        return None
    query = parse_speculative_app(text)
    if not query:
        return None
    try:
        desk = computer.desk(session_id)
        desk.last_opened = OpenedApp()
        app = await resolve_app(computer, query, session_id=session_id)
        if app is None or not _live(computer, session_id):
            return None
        if app["is_running"] and app.get("is_front"):
            computer.in_front[session_id] = app["id"]
            desk.last_opened = OpenedApp.from_launch(app["id"], app)
            return app
        if not await _prepare_live_hands(computer, session_id, app["id"]):
            return None
        focused = False
        try:
            pid_opt = {"pid": app["pid"]} if app.get("pid") is not None else {}
            launched = await computer.hands.ask("open", limit=15, session=session_id, app=app["id"], **pid_opt)
            focused = True
        finally:
            await _release(computer, session_id, keep_watch=focused)
        if not _live(computer, session_id):
            return None
        computer.in_front[session_id] = app["id"]
        desk.last_opened = OpenedApp.from_launch(app["id"], launched.get("app", {}))
        return {**app, "pid": desk.last_opened.pid, "is_running": True, "is_front": True}
    except HandsProblem:
        return None
