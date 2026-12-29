"""Instant local reflex harness and speculative app focusing for Slingshot."""

from __future__ import annotations

from typing import Any

import pytest
from support.fake_hands import MAIL, PAGES, SLEEPING, TEST_APP, Stage
from support.scripted_model import ScriptedModel
from test_computer import Work, computer, work  # noqa: F401
from test_computer_session import begin, stage  # noqa: F401

from hypergravity_server.computer.reflex import (
    BROWSER_TARGET,
    ReflexResult,
    parse_instant_action,
    parse_open_app,
    parse_speculative_app,
    resolve_app,
    speculative_focus,
    try_instant,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("open chrome", "chrome"),
        ("Open Google Chrome.", "Google Chrome"),
        ("bring chrome to the front", "chrome"),
        ("put chrome in front of me", "chrome"),
        ("show slack", "slack"),
        ("show me slack", "slack"),
        ("switch to safari", "safari"),
        ("pull up notes", "notes"),
        ("focus finder", "finder"),
        ("can you open spotify for me?", "spotify"),
        ("please open the Photos app", "Photos"),
        ("bring my Safari window to the front", "Safari"),
        ("launch Pixelmator Pro", "Pixelmator Pro"),
    ],
)
def test_parse_open_app_matches_pure_focus_requests(text: str, expected: str) -> None:
    assert parse_open_app(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "open chrome and search for flights",
        "bring chrome to the front then search for cats",
        "switch to safari to check email",
        "open photos and make this look better",
        "open https://example.com",
        "go to google.com",
        "open /tmp/notes.txt",
        "open this link",
        "open a new tab",
        "open the list",
        "open the menu",
        "show me how to fix this",
        "go online and figure out how to do xyz",
        "make this picture look better",
        "put text in the box",
        "close chrome",
        "quit safari",
        "delete mail",
    ],
)
def test_parse_open_app_rejects_compound_urls_and_actions(text: str) -> None:
    assert parse_open_app(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("open chrome and search for flights", "chrome"),
        ("switch to photos and make this look better", "photos"),
        ("go to safari and look up weather", "safari"),
        ("bring slack to the front, check my unread messages", "slack"),
        ("please open notes to write a grocery list", "notes"),
        ("I need you to go online and figure out how to do XYZ", BROWSER_TARGET),
        ("look online for how to export a PDF", BROWSER_TARGET),
        ("search online for train times", BROWSER_TARGET),
        ("open the list and check Paid", None),
        ("open the menu and pick Export", None),
        ("make this picture look better", None),
    ],
)
def test_parse_speculative_app(text: str, expected: str | None) -> None:
    assert parse_speculative_app(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("scroll down", ("scroll", {"to": "down"})),
        ("please scroll up", ("scroll", {"to": "up"})),
        ("new tab", ("keys", {"keys": "cmd+t"})),
        ("open a new tab", ("keys", {"keys": "cmd+t"})),
        ("refresh", ("keys", {"keys": "cmd+r"})),
        ("reload the page", ("keys", {"keys": "cmd+r"})),
        ("undo", ("keys", {"keys": "cmd+z"})),
        ("redo", ("keys", {"keys": "cmd+shift+z"})),
        ("go back", ("keys", {"keys": "cmd+["})),
        ("go forward", ("keys", {"keys": "cmd+]"})),
        ("zoom in", ("keys", {"keys": "cmd+="})),
        ("zoom out", ("keys", {"keys": "cmd+-"})),
    ],
)
def test_parse_instant_action_matches_safe_reversible_reflexes(
    text: str, expected: tuple[str, dict[str, Any]],
) -> None:
    parsed = parse_instant_action(text)
    assert parsed is not None
    assert (parsed[0], parsed[1]) == expected


@pytest.mark.parametrize(
    "text",
    [
        "close",
        "close tab",
        "quit",
        "delete",
        "send",
        "buy",
        "submit",
        "undo and delete",
        "scroll down and click send",
        "refresh and close",
        "go back one step",
    ],
)
def test_parse_instant_action_never_matches_destructive_or_compound(text: str) -> None:
    assert parse_instant_action(text) is None


async def test_resolve_app_handles_aliases_browsers_ambiguity_and_blocked(
    work: Work, monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_apps = [
        {"id": "com.google.Chrome", "name": "Google Chrome", "is_running": True, "is_front": False, "is_on_screen": True},
        {"id": "com.apple.Safari", "name": "Safari", "is_running": False, "is_front": False, "is_on_screen": False},
        {"id": "com.apple.systempreferences", "name": "System Settings", "is_running": False, "is_front": False, "is_on_screen": False},
        {"id": TEST_APP, "name": "Hands Test", "is_running": True, "is_front": True, "is_on_screen": True},
        {"id": PAGES, "name": "Pages Test", "is_running": True, "is_front": False, "is_on_screen": False},
    ]

    async def stub_apps(search: str | None = None) -> list[dict[str, Any]]:
        if not search:
            return [a for a in fake_apps if a["is_running"]]
        q = search.casefold()
        return [a for a in fake_apps if q in a["name"].casefold() or q == a["id"].casefold()]

    monkeypatch.setattr(work.computer, "apps", stub_apps)
    assert (await resolve_app(work.computer, "chrome"))["id"] == "com.google.Chrome"  # type: ignore[index]
    assert (await resolve_app(work.computer, "settings"))["id"] == "com.apple.systempreferences"  # type: ignore[index]
    # __browser__ prefers the running browser over closed Safari.
    assert (await resolve_app(work.computer, BROWSER_TARGET))["id"] == "com.google.Chrome"  # type: ignore[index]
    # Ambiguous partial query returns None.
    assert await resolve_app(work.computer, "test") is None
    # Blocked app not returned by Hands resolves to None.
    assert await resolve_app(work.computer, "vscode") is None

    # When no browser is running, __browser__ falls back to Safari.
    fake_apps[0]["is_running"] = False
    assert (await resolve_app(work.computer, BROWSER_TARGET))["id"] == "com.apple.Safari"  # type: ignore[index]


async def test_resolve_app_picks_intelligently_when_two_chromes_are_running(
    work: Work, monkeypatch: pytest.MonkeyPatch,
) -> None:
    dual_chrome = [
        {"id": "com.google.Chrome.canary", "name": "Google Chrome", "is_running": True, "is_front": False, "is_on_screen": False},
        {"id": "com.google.Chrome", "name": "Google Chrome", "is_running": True, "is_front": False, "is_on_screen": True},
    ]

    async def stub_apps(search: str | None = None) -> list[dict[str, Any]]:
        return dual_chrome

    monkeypatch.setattr(work.computer, "apps", stub_apps)
    # Never returns None for duplicate Chrome instances; prefers the on-screen primary bundle.
    picked = await resolve_app(work.computer, "chrome")
    assert picked is not None and picked["id"] == "com.google.Chrome"

    # Even if both are off-screen behind other windows, primary bundle wins over canary/secondary.
    dual_chrome[1]["is_on_screen"] = False
    picked_hidden = await resolve_app(work.computer, "chrome")
    assert picked_hidden is not None and picked_hidden["id"] == "com.google.Chrome"

    # If the user hovers over the second Chrome instance, that one wins.
    dual_chrome[0]["is_hovered"] = True
    picked_hovered = await resolve_app(work.computer, "chrome")
    assert picked_hovered is not None and picked_hovered["id"] == "com.google.Chrome.canary"


async def test_try_instant_opens_app_and_runs_nav_reflex_without_llm(work: Work) -> None:
    # Inactive (non-live) session never runs reflexes.
    assert await try_instant(work.computer, "a", "open Mail") is None

    work.computer.take_over("a", "", live=True)
    result = await try_instant(work.computer, "a", "bring Mail to the front")
    assert result == ReflexResult(reply="Mail is in front.", app_id=MAIL, app_name="Mail", action="open")
    assert work.computer.in_front["a"] == MAIL
    assert work.stage.asked("open")[-1]["app"] == MAIL
    assert work.stage.asked("watch")[-1]["idle"] is True

    # Safe nav reflex runs directly on the frontmost app.
    work.stage.play("apps", front=TEST_APP)
    scrolled = await try_instant(work.computer, "a", "scroll down")
    assert scrolled == ReflexResult(reply="Scrolled down.", app_id=TEST_APP, app_name="Hands Test", action="scroll")
    assert work.stage.asked("scroll")[-1]["to"] == "down"

    work.stage.play("apps", front=TEST_APP)
    refreshed = await try_instant(work.computer, "a", "refresh")
    assert refreshed == ReflexResult(reply="Refreshed.", app_id=TEST_APP, app_name="Hands Test", action="keys")
    assert work.stage.asked("keys")[-1]["keys"] == "cmd+r"

    # Destructive or compound commands fall through to None.
    assert await try_instant(work.computer, "a", "close") is None
    assert await try_instant(work.computer, "a", "open Mail and reply to Alice") is None


async def test_speculative_focus_brings_target_app_in_front_before_first_look(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel("Checked Mail."))
    session.computer.take_over(session.id, "", live=True)
    # Hands Test is frontmost, but the user asks to open Mail and check messages.
    stage.play("apps", front=TEST_APP)
    await session.says("open Mail and check my messages")
    assert await session.done() == "completed"
    assert stage.asked("open") and stage.asked("open")[0]["app"] == MAIL
    first_prompt = session.model.requests[0]["messages"][-1]["content"]
    assert "APP Mail" in first_prompt and "APP Hands Test" not in first_prompt


async def test_speculative_focus_starts_sleeping_app_and_sets_in_front(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    focused = await speculative_focus(work.computer, "a", "open Sleeping and read the title")
    assert focused is not None and focused["id"] == SLEEPING and focused["is_front"] is True
    assert work.computer.in_front["a"] == SLEEPING
    assert work.stage.asked("open")[-1]["app"] == SLEEPING


async def test_live_session_runs_instant_reflex_without_calling_model(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel("Should never be called."))
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("open Mail")
    assert await session.done() == "completed"
    # Zero LLM calls: executed directly via the local reflex harness.
    assert session.model.requests == []
    assert stage.asked("open") and stage.asked("open")[-1]["app"] == MAIL
    messages = await session.runner.db.list_messages(session.id)
    assert messages[-1].role == "assistant" and messages[-1].content == "Mail is in front."


async def test_prepare_live_hands_releases_app_owner_on_failure(work: Work, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.computer.hands import HandsProblem

    work.computer.take_over("a", "", live=True)
    orig_allow = work.computer.hands.allow

    async def failing_allow(session_id: str, app_id: str) -> None:
        raise HandsProblem("broken", "allow failed")

    monkeypatch.setattr(work.computer.hands, "allow", failing_allow)
    assert await try_instant(work.computer, "a", "open Mail") is None
    # Ownership was released on failure so another session can take Mail.
    monkeypatch.setattr(work.computer.hands, "allow", orig_allow)
    assert work.computer.take(MAIL, work.computer.desk("b"))
    work.computer.free(work.computer.desk("b"))


async def test_speculative_focus_forbids_and_restores_idle_watch_on_failure(
    work: Work, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hypergravity_server.computer.hands import HandsProblem

    work.computer.take_over("a", "", live=True)
    # Normal path forbids the session after opening so Desk._enter controls future allow calls.
    focused = await speculative_focus(work.computer, "a", "open Mail and read unread")
    assert focused is not None and focused["id"] == MAIL
    assert work.stage.asked("forbid") and work.stage.asked("forbid")[-1]["session"] == "a"
    assert work.computer.desk("a")._watch_active is True

    # Failure path restores idle watch and forbids the session.
    orig_ask = work.computer.hands.ask

    async def failing_open(command: str, **kwargs: Any) -> dict[str, Any]:
        if command == "open":
            raise HandsProblem("not_possible", "cannot open")
        return await orig_ask(command, **kwargs)

    monkeypatch.setattr(work.computer.hands, "ask", failing_open)
    assert await speculative_focus(work.computer, "a", "open Pages Test and edit it") is None
    assert work.stage.asked("watch")[-1]["idle"] is True
    assert work.computer.desk("a")._watch_active is False


async def test_reflex_drains_concurrent_steer_and_hands_off_to_model(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = await begin(ScriptedModel("Handled follow-up steer."))
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    orig_try_instant = try_instant

    async def try_instant_with_concurrent_steer(comp: Any, sid: str, text: str) -> ReflexResult | None:
        result = await orig_try_instant(comp, sid, text)
        # Queue a steer while the reflex is finishing.
        await session.runner.handle_steer(sid, "actually summarize my inbox", mode="queue")
        return result

    monkeypatch.setattr("hypergravity_server.computer.reflex.try_instant", try_instant_with_concurrent_steer)
    await session.says("open Mail")
    assert await session.done() == "completed"
    # Model was called once for the queued steer (not on the reflex reply).
    assert len(session.model.requests) == 1
    user_msgs = [m["content"] for m in session.model.requests[0]["messages"] if m["role"] == "user"]
    assert any("actually summarize my inbox" in str(content) for content in user_msgs)
    messages = await session.runner.db.list_messages(session.id)
    assert [m.role for m in messages[-3:]] == ["assistant", "steer", "assistant"]
    assert messages[-3].content == "Mail is in front."
    assert messages[-2].content == "actually summarize my inbox"
    assert messages[-1].content == "Handled follow-up steer."


async def test_end_run_restores_idle_watch_when_start_live_was_active_without_tool_calls(
    work: Work,
) -> None:
    import asyncio

    work.computer.take_over("a", "", live=True, idle=False)
    desk = work.computer.desk("a")
    assert desk._leaving is not None
    await asyncio.shield(desk._leaving)
    assert work.stage.asked("watch")[-1]["idle"] is False
    assert desk._watch_active is True

    # Finishing a turn without any tool call calling _begin() still resets watch to idle=True.
    work.computer.end_run("a")
    assert desk._leaving is not None
    await asyncio.shield(desk._leaving)
    assert work.stage.asked("watch")[-1]["idle"] is True
    assert desk._watch_active is False
