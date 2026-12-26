"""A preview and its matching write for terminal transport tests."""

import json
from collections.abc import Awaitable, Callable
from typing import TextIO

import httpx

from hypergravity_server.hyg.confirm import NotConfirmed

Handler = Callable[[httpx.Request], httpx.Response]


def with_preview(handler: Handler) -> Handler:
    pending = None

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal pending
        if request.method != "GET":
            assert request.headers["X-Hypergravity-Sure"] == "1"
        if request.url.path == "/api/sure":
            pending = json.loads(request.content)
            return httpx.Response(200, json={
                "required": True, "code": "one-use", "title": "Continue?", "action": "Continue", "facts": ["Test"],
            })
        if pending:
            assert request.headers["X-Hypergravity-Code"] == "one-use"
            assert pending["path"] == request.url.raw_path.decode()
            assert pending["method"] == request.method
            assert pending.get("body") == json.loads(request.content or b"null")
            pending = None
        return handler(request)

    return respond


async def run_review(action: Awaitable[int], err: TextIO) -> int:
    try:
        return await action
    except NotConfirmed as exc:
        if exc.status != 1:
            raise
        print(exc, file=err)
        return exc.status
