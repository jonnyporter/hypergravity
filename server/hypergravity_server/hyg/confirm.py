"""Show the helper's preview before sending a serious write."""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

import httpx

from .. import words as texts
from ..sure.actions import CONDITIONAL, ROUTES, action
from . import words
from .mac import HygProblem, Mac
from .screen import Keyboard, Screen

CODE = "X-Hypergravity-Code"
Prompt = Callable[[str | None], Awaitable[bool]]


class NotConfirmed(Exception):
    def __init__(self, message: str, status: int = 3) -> None:
        super().__init__(message)
        self.status = status


def _kind(request: httpx.Request, body: dict[str, Any]) -> str | None:
    target = request.method + " " + request.url.path
    for pattern in ROUTES.keys() | CONDITIONAL:
        regex = re.sub(r"\{(\w+):path}", r"(?P<\1>.+)", pattern)
        if match := re.fullmatch(re.sub(r"\{(\w+)}", r"(?P<\1>[^/]+)", regex), target):
            kind = action(pattern, match.groupdict(), body)
            # Only the helper knows which branch is shared.
            return kind or ("commit" if pattern.endswith("/git/commit") else None)
    return None


def _text(value: Any) -> str:
    return words.plain(value, strict=True).replace("\n", " ").replace("\t", " ") if isinstance(value, str) else ""


@dataclass
class Review:
    screen: Screen
    keyboard: Keyboard | None
    yes: bool = False
    question: str = ""

    async def ask(
        self, view: Any, *, changed: bool, local: bool = False, prompt: Prompt | None = None, bypass: bool = False,
        approved_default: bool = False,
    ) -> str | None:
        if not isinstance(view, dict) or type(view.get("required")) is not bool:
            raise NotConfirmed(texts.SURE_UNAVAILABLE)
        if not view["required"] and not changed:
            if not self.question:
                return None
            # A commit to several private branches still has a local selection.
            local = True
            view = {"title": self.question, "facts": []}
            self.question = ""
        code = view.get("code")
        title, facts = _text(view.get("title")), view.get("facts")
        if (not title or not isinstance(facts, list) or not all(isinstance(line, str) for line in facts)
                or not local and (not isinstance(code, str) or not re.fullmatch(r"[!-~]+", code))):
            raise NotConfirmed(texts.SURE_UNAVAILABLE)
        if not self.yes and self.keyboard is None:
            raise NotConfirmed(words.SURE_TERMINAL)
        if bypass and approved_default and not changed:
            return code
        screen = self.screen
        screen.status(None)
        warning = _text(view.get("warning")) or (texts.SURE_CHANGED if changed else "")
        if warning and (view.get("changed_tests") or not (changed and prompt)):
            screen.say(screen.bad(warning), "asked")
        if changes := view.get("comparison"):
            if not isinstance(changes, list) or not isinstance(changes[0], dict):
                raise NotConfirmed(texts.SURE_UNAVAILABLE)
            first = changes[0]
            screen.say(screen.dim("  ".join(_text(first.get(k)) for k in ("path", "name"))), "asked")
            for sign, key in (("-", "before"), ("+", "after")):
                if line := _text(first.get(key)).strip():
                    screen.say(f"{sign} {line}", "asked")
            if len(changes) > 1:
                screen.say(texts.more_tests(len(changes) - 1), "asked")
        screen.say(screen.bad(title) if view.get("destructive") else screen.bold(title), "asked")
        tasks = view.get("tasks")
        if isinstance(tasks, list) and len(tasks) > 1:
            for number, task in enumerate(tasks, 1):
                if not isinstance(task, dict):
                    raise NotConfirmed(texts.SURE_UNAVAILABLE)
                row = [_text(task.get(k)) for k in ("title", "project", "branch", "summary")]
                screen.say(f"  {number}. " + "  ".join(filter(None, row)), "asked")
        if not prompt or self.yes:
            for fact in facts:
                screen.say("  " + _text(fact), "asked")
        if checks := view.get("checks"):
            if not isinstance(checks, dict):
                raise NotConfirmed(texts.SURE_UNAVAILABLE)
            paint = {"passed": screen.good, "failed": screen.bad}.get(_text(checks.get("state")), screen.dim)
            stamp = words.when(_text(checks.get("at")))
            screen.say(paint("  " + "  ".join(filter(None, (_text(checks.get("text")), stamp)))), "asked")
        if undo := _text(view.get("undo")):
            screen.say("  " + undo, "asked")
        question, self.question = self.question, ""
        if question:
            screen.say(_text(question), "asked")
        if self.yes and not changed and not view.get("changed_tests"):
            return code
        if self.keyboard is None:
            raise NotConfirmed(words.SURE_TERMINAL)
        try:
            if bypass:
                screen.say(screen.bad(words.BYPASS_CONFIRM), "asked")
                accepted = await self.keyboard.line(or_empty=True) == "yes"
            elif prompt:
                # An empty warning asks the checkpoint picker to show its own changed-files notice.
                notice = "" if view.get("warning_code") == "changed" else warning
                accepted = await prompt(notice if changed else None)
            else:
                yes, no = words.SURE_YES, words.SURE_NO
                screen.say(f"{_text(view.get('action'))} [y/N]  y {yes}  n {no}", "asked")
                accepted = await self.keyboard.key("yn\r\n") == "y"
        except EOFError:
            accepted = False
        if not accepted:
            raise NotConfirmed(words.NOTHING_CHANGED, 1)
        return code


async def send(
    mac: Mac, request: httpx.Request, prompt: Prompt | None = None, before_send: Callable[[], None] | None = None,
) -> httpx.Response:
    request.headers["X-Hypergravity-Sure"] = "1"
    request.headers["X-Hypergravity-Test-Diff"] = "1"
    body = json.loads(request.content) if request.content else {}
    kind = _kind(request, body)
    bypass = kind == "bypass"
    review = mac.review or Review(Screen(), None)

    if bypass and (review.keyboard is None or review.yes):
        raise NotConfirmed(words.BYPASS_TERMINAL)

    async def ask(view: dict[str, Any], *, changed: bool) -> str | None:
        try:
            if bypass and (not isinstance(view, dict) or view.get("required") is not True):
                raise NotConfirmed(texts.SURE_UNAVAILABLE)
            default = (request.method == "POST" and request.url.path == "/api/sessions"
                       and request.extensions.get("bypass_default") is True)
            return await review.ask(view, changed=changed, prompt=prompt, bypass=bypass, approved_default=default)
        finally:
            if review.keyboard and isinstance(view, dict) and view.get("changed_tests"):
                for item in view.get("tasks") or []:
                    if isinstance(item, dict) and item.get("tests") and re.fullmatch(r"[\w-]+", str(item.get("id", ""))):
                        try:
                            await mac.post(f"/api/sessions/{item['id']}/seen", {"tests": item["tests"]})
                        except HygProblem:
                            pass

    if kind:
        path = request.url.raw_path.decode("ascii")
        proposal: dict[str, Any] = {"method": request.method, "path": path}
        if request.content:
            proposal["body"] = body
        try:
            view = await mac.post("/api/sure", proposal)
            mac.has_sure = True
        except HygProblem as error:
            if bypass or mac.has_sure or error.status != 404 or error.code != "old_helper":
                raise
            # Older helpers have no receipts. Never echo bodies or query values.
            verb = texts.SURE_ACTIONS["merge" if kind == "external" else kind]
            view = {"required": True, "title": verb, "action": verb, "facts": [unquote(path.split("?")[0])],
                    "warning": words.SURE_OLDER}
            await review.ask(view, changed=False, local=True, prompt=prompt)
        else:
            if code := await ask(view, changed=False):
                request.headers[CODE] = code
    if before_send:
        before_send()
    while True:
        response = await mac._http.send(request)
        if response.status_code != 409:
            return response
        try:
            data = response.json()
        except ValueError:
            return response
        if not isinstance(data, dict) or "sure" not in data:
            return response
        mac.has_sure = True
        if prompt:
            # A new preview can restart the request. Never reuse --yes after a refusal.
            review.yes = False
        code = await ask(data["sure"], changed=True)
        if not code:
            raise NotConfirmed(texts.SURE_UNAVAILABLE)
        request.headers[CODE] = code
