"""Instant local reflex harness for Slingshot.

Handles pure single-intent app focus/open requests and safe reversible navigation commands directly
via Hands without waiting on a language model, and speculatively focuses target apps at the start
of compound requests before the opening look runs.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from . import words
from .hands import HandsProblem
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
)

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
    "a", "an", "the", "my", "me", "up", "down",
})

_DESTRUCTIVE_WORDS = frozenset({
    "close", "quit", "exit", "delete", "remove", "trash", "send", "buy", "purchase",
    "pay", "submit", "publish", "post", "erase", "wipe", "clear", "reset", "kill", "terminate",
})

_INSTANT_ACTIONS: dict[str, tuple[str, dict[str, Any], str]] = {
    "scroll down": ("scroll", {"to": "down"}, "Scrolled down."),
    "page down": ("scroll", {"to": "down"}, "Scrolled down."),
    "scroll down a bit": ("scroll", {"to": "down"}, "Scrolled down."),
    "scroll down a page": ("scroll", {"to": "down"}, "Scrolled down."),
    "scroll up": ("scroll", {"to": "up"}, "Scrolled up."),
    "page up": ("scroll", {"to": "up"}, "Scrolled up."),
    "scroll up a bit": ("scroll", {"to": "up"}, "Scrolled up."),
    "scroll up a page": ("scroll", {"to": "up"}, "Scrolled up."),
    "scroll to top": ("scroll", {"to": "top"}, "Scrolled to the top."),
    "scroll to the top": ("scroll", {"to": "top"}, "Scrolled to the top."),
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


def _clean_app_candidate(raw: str) -> str | None:
    candidate = " ".join(raw.strip().strip("\"'").split())
    candidate = re.sub(r"^(?:the|my)\s+", "", candidate, flags=re.I).strip()
    candidate = re.sub(r"(?:\.app|\s+app|\s+window)$", "", candidate, flags=re.I).strip()
    if not candidate or len(candidate) < 2 or len(candidate) > 40:
        return None
    if _URL_OR_PATH.search(candidate):
        return None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .&+'-]*", candidate):
        return None
    parts = candidate.split()
    if not (1 <= len(parts) <= 4) or candidate.isdigit():
        return None
    if any(word.casefold() in _DISQUALIFYING_WORDS for word in parts):
        return None
    return candidate


def parse_open_app(text: str) -> str | None:
    """Strictly matches pure single-intent open, show, focus, or switch-to-app requests."""
    if not text or "\n" in text or len(text) > 120:
        return None
    if _URL_OR_PATH.search(text) or any(ch in text for ch in (",", ";", ":")):
        return None
    cleaned = _strip_polite(text)
    if not cleaned:
        return None
    match = _PURE_OPEN_DIRECT.fullmatch(cleaned) or _PURE_OPEN_BRING.fullmatch(cleaned)
    if not match:
        return None
    return _clean_app_candidate(match.group("app"))


def parse_speculative_app(text: str) -> str | None:
    """Detects a leading target app in compound requests, or browser intent for online tasks."""
    if not text or "\n" in text or len(text) > 400:
        return None
    if pure := parse_open_app(text):
        return pure
    cleaned = _strip_polite(text)
    if not cleaned:
        return None
    if match := _SPECULATIVE_LEADING.fullmatch(cleaned):
        candidate = _clean_app_candidate(match.group("app"))
        if candidate is not None:
            return candidate
    if _ONLINE_TASK.search(cleaned):
        return BROWSER_TARGET
    return None


def parse_instant_action(text: str) -> tuple[str, dict[str, Any], str] | None:
    """Strictly matches pure, safe, reversible single-command viewport or navigation reflexes."""
    if not text or "\n" in text or len(text) > 80:
        return None
    if any(ch in text for ch in (",", ";", ":")):
        return None
    raw_words = {word.casefold() for word in re.findall(r"[A-Za-z]+", text)}
    if raw_words & _DESTRUCTIVE_WORDS:
        return None
    cleaned = _strip_polite(text).casefold()
    return _INSTANT_ACTIONS.get(cleaned)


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


async def resolve_app(computer: Computer, query: str) -> dict[str, Any] | None:
    """Resolves an app query or alias against Hands, returning None if blocked or genuinely ambiguous."""
    cleaned = query.strip().removesuffix(".app").strip()
    if not cleaned:
        return None
    if cleaned == BROWSER_TARGET:
        running = await computer.apps()
        browsers = [app for app in running if app["is_running"] and app["id"].casefold() in _BROWSER_IDS]
        if browsers:
            front = [app for app in browsers if app.get("is_front")]
            if front:
                return pick_best_app(front)
            on_screen = [app for app in browsers if app.get("is_on_screen")]
            if on_screen:
                return pick_best_app(on_screen)
            rank = {bid: idx for idx, bid in enumerate(_BROWSER_IDS)}
            return min(browsers, key=lambda app: rank.get(app["id"].casefold(), 999))
        safari = await computer.apps("Safari")
        exact = [app for app in safari if app["id"].casefold() == "com.apple.safari" or app["name"].casefold() == "safari"]
        return pick_best_app(exact) if exact else None

    target = _APP_ALIASES.get(cleaned.casefold(), cleaned)
    found = await computer.apps(target)
    if not found and target.casefold() != cleaned.casefold():
        found = await computer.apps(cleaned)
    if not found:
        return None
    wanted = {target.casefold(), cleaned.casefold()}
    exact = [app for app in found if app["id"].casefold() in wanted or app["name"].casefold() in wanted]
    if exact:
        return pick_best_app(exact)
    if len({app["name"].casefold() for app in found}) == 1 or len({app["id"].casefold() for app in found}) == 1:
        return pick_best_app(found)
    return found[0] if len(found) == 1 else None


async def _prepare_live_hands(computer: Computer, session_id: str, app_id: str) -> bool:
    desk = computer.desk(session_id)
    if desk._leaving is not None:
        await asyncio.shield(desk._leaving)
    if not computer.take(app_id, desk):
        return False
    try:
        await computer.hands.started()
        if not desk._may_go_on:
            await computer.hands.ask("go_on", session=session_id)
            desk._may_go_on = True
        await computer.hands.watch(
            session_id, {"badge": words.MARK, "stop": words.STOP}, live=True, idle=False,
        )
        desk._watch_active = True
        await computer.hands.allow(session_id, app_id)
    except BaseException:
        try:
            if session_id in computer.live:
                await computer.hands.watch(
                    session_id, {"badge": words.MARK, "stop": words.STOP}, live=True, idle=True,
                )
            else:
                await computer.hands.unwatch(session_id)
            await computer.hands.forbid(session_id)
        except HandsProblem:
            pass
        desk._watch_active = False
        computer.free(desk)
        raise
    return True


async def try_instant(computer: Computer, session_id: str, text: str) -> ReflexResult | None:
    """Runs pure open/focus app or pure safe nav reflexes directly via Hands without calling an LLM."""
    if not computer.is_on(session_id) or session_id not in computer.live:
        return None

    desk = computer.desk(session_id)
    if query := parse_open_app(text):
        try:
            app = await resolve_app(computer, query)
            if app is None:
                return None
            if not await _prepare_live_hands(computer, session_id, app["id"]):
                return None
            try:
                pid_opt = {"pid": app["pid"]} if app.get("pid") is not None else {}
                await computer.hands.ask("open", limit=15, session=session_id, app=app["id"], **pid_opt)
                computer.in_front[session_id] = app["id"]
                name = cut(computer.scrub(session_id, app["name"]), 100)
                return ReflexResult(reply=f"{name} is in front.", app_id=app["id"], app_name=name, action="open")
            finally:
                try:
                    if session_id in computer.live:
                        await computer.hands.watch(
                            session_id, {"badge": words.MARK, "stop": words.STOP}, live=True, idle=True,
                        )
                    else:
                        await computer.hands.unwatch(session_id)
                    await computer.hands.forbid(session_id)
                except HandsProblem:
                    pass
                desk._watch_active = False
                computer.free(desk)
        except HandsProblem:
            return None

    if action := parse_instant_action(text):
        do, args, reply = action
        try:
            running = await computer.apps()
            active = [app for app in running if app.get("is_front") and app["is_running"]]
            if len(active) != 1:
                return None
            app = active[0]
            if not await _prepare_live_hands(computer, session_id, app["id"]):
                return None
            try:
                pid_opt = {"pid": app["pid"]} if app.get("pid") is not None else {}
                await computer.hands.ask(do, limit=10, session=session_id, app=app["id"], **pid_opt, **args)
                name = cut(computer.scrub(session_id, app["name"]), 100)
                return ReflexResult(reply=reply, app_id=app["id"], app_name=name, action=do)
            finally:
                try:
                    if session_id in computer.live:
                        await computer.hands.watch(
                            session_id, {"badge": words.MARK, "stop": words.STOP}, live=True, idle=True,
                        )
                    else:
                        await computer.hands.unwatch(session_id)
                    await computer.hands.forbid(session_id)
                except HandsProblem:
                    pass
                desk._watch_active = False
                computer.free(desk)
        except HandsProblem:
            return None

    return None


async def speculative_focus(computer: Computer, session_id: str, text: str) -> dict[str, Any] | None:
    """Opens or raises a leading target app for compound requests before the opening look runs."""
    if not computer.is_on(session_id) or session_id not in computer.live:
        return None
    query = parse_speculative_app(text)
    if not query:
        return None
    try:
        app = await resolve_app(computer, query)
        if app is None:
            return None
        if app["is_running"] and app.get("is_front"):
            computer.in_front[session_id] = app["id"]
            return app
        desk = computer.desk(session_id)
        if not await _prepare_live_hands(computer, session_id, app["id"]):
            return None
        focused = False
        try:
            pid_opt = {"pid": app["pid"]} if app.get("pid") is not None else {}
            await computer.hands.ask("open", limit=15, session=session_id, app=app["id"], **pid_opt)
            focused = True
        finally:
            try:
                await computer.hands.forbid(session_id)
                if not focused and session_id in computer.live:
                    await computer.hands.watch(
                        session_id, {"badge": words.MARK, "stop": words.STOP}, live=True, idle=True,
                    )
                    desk._watch_active = False
                elif session_id not in computer.live:
                    await computer.hands.unwatch(session_id)
                    desk._watch_active = False
            except HandsProblem:
                pass
            computer.free(desk)
        if session_id not in computer.live:
            return None
        computer.in_front[session_id] = app["id"]
        return {**app, "is_running": True, "is_front": True}
    except HandsProblem:
        return None
