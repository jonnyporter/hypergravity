"""Instant local reflex harness and speculative app focusing for Slingshot."""

from __future__ import annotations

from typing import Any

import pytest
from support.fake_hands import MAIL, PAGES, SLEEPING, TEST_APP, Stage
from support.scripted_model import ScriptedModel
from test_computer import Work, computer, work  # noqa: F401
from test_computer_session import begin, stage  # noqa: F401

from hypergravity_server.computer import reflex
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
        ("Go back to Mail.", "Mail"),
        ("switch back to the Google Chrome app", "Google Chrome"),
        ("please return to my Safari window", "Safari"),
        ("Take me back to Duet please.", "Duet"),
        ("Bring me back to Visual Studio Code", "Visual Studio Code"),
        ("Back to Notes", "Notes"),
        ("Return to the Duet application", "Duet"),
        ("switch back to GitHub Desktop", "GitHub Desktop"),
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


@pytest.mark.parametrize("text", [
    "go back", "go back to the top", "go back to my previous tab", "go back to the Hypergravity tab",
    "switch back to Hypergravity in Chrome", "go back to the Hypergravity repo", "return to the Mail website",
    "go back to Hypergravity on GitHub", "go back to github.com", "return to https://example.org/notes",
    "go back to GitHub", "go back to Hypergravity GitHub", "go back to the Hypergravity browser tab",
    "go back to Mail?", "can you go back to Mail?", "how do I return to Mail", "don't go back to Mail",
    "return to Mail if it is open", "switch back to Mail, actually Notes", "go back to Mail and send",
    "go back to Mail\nopen Photos",
])
def test_return_does_not_force_app_focus(text: str) -> None:
    assert parse_open_app(text) is None
    assert parse_speculative_app(text) is None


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

    # When no browser is running, __browser__ falls back to the one that comes with the system.
    monkeypatch.setattr(reflex, "_SYSTEM_BROWSER", ("com.apple.safari", "Safari"))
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


@pytest.mark.parametrize("request_text", ["open Mail", "Go back to Mail", "switch back to Mail"])
async def test_live_session_runs_instant_reflex_without_calling_model(
    begin: Any, stage: Stage, request_text: str,
) -> None:
    session = await begin(ScriptedModel("Should never be called."))
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says(request_text)
    assert await session.done() == "completed"
    # Zero LLM calls: executed directly via the local reflex harness.
    assert session.model.requests == []
    assert stage.asked("open") and stage.asked("open")[-1]["app"] == MAIL
    messages = await session.runner.db.list_messages(session.id)
    assert messages[-1].role == "assistant" and messages[-1].content == "Mail is in front."


async def test_return_uses_the_named_app_without_browser_history(work: Work) -> None:
    computer, sid = work.computer, work.session
    assert await try_instant(computer, sid, "Go back to Mail") is None
    computer.take_over(sid, "", live=True)
    assert await try_instant(computer, sid, "Return to Missing") is None
    assert not work.stage.asked("allow", "open", "keys")
    work.stage.play("apps", front=TEST_APP)
    result = await try_instant(computer, sid, "Go back to Mail.")
    assert result and result.action == "open" and result.app_id == MAIL
    assert [item["app"] for item in work.stage.asked("open")] == [MAIL]
    assert work.stage.asked("allow") and work.stage.asked("forbid")
    assert not work.stage.asked("keys")


async def test_no_partial_return_from_a_question_or_browser_task(work: Work) -> None:
    computer, sid = work.computer, work.session
    computer.take_over(sid, "", live=True)
    for text in [
        "Go back to Mail?", "Can you go back to Mail and scroll down?",
        "go back to Mail, actually Notes", "return to Mail and close it", "don't return to Mail",
        "Switch back to the Mail tab", "go back to Mail in Chrome", "return to the Mail GitHub repo",
    ]:
        assert await try_instant(computer, sid, text) is None, text
        assert not work.stage.asked("allow", "open", "keys", "scroll")
    work.stage.play("apps", front=TEST_APP)
    result = await try_instant(computer, sid, "go back")
    assert result and result.action == "keys" and result.app_id == TEST_APP
    assert work.stage.asked("keys")[-1]["keys"] == "cmd+["
    assert not work.stage.asked("open")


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

@pytest.mark.parametrize("text", [
    "do not search online", "what if I go online?", "explain how to search the web",
    "open Mail if I finish", "open Mail and then cancel that", "tell them to go online",
    "search online if necessary", "open mail and wait, never mind",
])
def test_no_speculation_for_negation_corrections_or_conditional_instructions(text: str) -> None:
    assert parse_speculative_app(text) is None


@pytest.mark.parametrize(("text", "direction"), [
    ("Actually, scroll up instead.", "up"), ("No, scroll down", "down"),
    ("scroll down, no, scroll up", "up"), ("back to the top", "top"),
])
def test_corrected_viewport_command(text: str, direction: str) -> None:
    action = parse_instant_action(text)
    assert action and action[:2] == ("scroll", {"to": direction})


@pytest.mark.parametrize("text", [
    "no, undo that", "scroll down, no, delete this", "type scroll down, no, scroll up",
    "actually, send this", "if we can scroll up", "no, open mail", "no, go ahead and pay",
])
def test_corrections_are_limited_to_the_viewport(text: str) -> None:
    assert parse_instant_action(text) is None


async def test_focus_and_scroll_once_with_verified_frontmost_app(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    work.stage.play("apps", front=TEST_APP)
    work.stage.play("apps", front=MAIL)
    result = await try_instant(work.computer, "a", "Switch to Mail and scroll to the bottom")
    assert result and result.action == "scroll"
    assert [item["app"] for item in work.stage.asked("open")] == [MAIL]
    assert [item["app"] for item in work.stage.asked("scroll")] == [MAIL]
    assert work.stage.asked("forbid")


async def test_never_send_followup_to_changed_app(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    work.stage.play("apps", front=TEST_APP)
    work.stage.play("apps", front=PAGES)
    result = await try_instant(work.computer, "a", "Open Mail then zoom in")
    assert result and "stopped" in result.reply.lower()
    assert work.stage.asked("open") and not work.stage.asked("keys")


async def test_ended_session_cannot_rearm_during_lookup(work: Work, monkeypatch: pytest.MonkeyPatch) -> None:
    work.computer.take_over("a", "", live=True)
    lookup = work.computer.apps_for

    async def end_during_lookup(session: str, search: str | None = None) -> list[dict[str, Any]]:
        result = await lookup(session, search)
        work.computer.take_over(session, None)
        return result

    monkeypatch.setattr(work.computer, "apps_for", end_during_lookup)
    await try_instant(work.computer, "a", "open Mail")
    assert not work.stage.asked("open") and not work.stage.asked("allow")


async def test_unsure_action_is_not_retried_and_watch_failure_cannot_skip_revoke(
    work: Work, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hypergravity_server.computer.hands import HandsProblem

    work.computer.take_over("a", "", live=True)
    ask = work.computer.hands.ask

    async def lost_reply(command: str, **kwargs: Any) -> dict[str, Any]:
        if command == "keys":
            raise HandsProblem("busy", "late", is_unsure=True)
        if command == "watch" and kwargs.get("idle"):
            raise HandsProblem("broken", "badge")
        return await ask(command, **kwargs)

    monkeypatch.setattr(work.computer.hands, "ask", lost_reply)
    work.stage.play("apps", front=TEST_APP)
    result = await try_instant(work.computer, "a", "undo")
    assert result and "confirm" in result.reply.lower()
    assert work.stage.asked("forbid")
    assert work.computer.take(TEST_APP, work.computer.desk("b"))


@pytest.mark.parametrize(("text", "keys"), [
    ("next tab", "ctrl+tab"), ("go to the previous tab", "ctrl+shift+tab"),
    ("select the address bar", "cmd+l"), ("find on this page", "cmd+f"),
])
async def test_browser_shortcuts_only_go_to_a_verified_browser(
    work: Work, monkeypatch: pytest.MonkeyPatch, text: str, keys: str,
) -> None:
    work.computer.take_over("a", "", live=True)
    work.stage.play("apps", front=MAIL)
    assert await try_instant(work.computer, "a", text) is None
    assert not work.stage.asked("keys")
    calls: list[dict[str, Any]] = []
    ask = work.computer.hands.ask

    async def with_browser(command: str, **kwargs: Any) -> dict[str, Any]:
        if command == "apps":
            return {"apps": [{"id": "com.apple.Safari", "name": "Safari", "pid": 31, "is_running": True, "is_front": True}]}
        if command == "keys":
            calls.append(kwargs)
            return {}
        return await ask(command, **kwargs)

    monkeypatch.setattr(work.computer.hands, "ask", with_browser)
    result = await try_instant(work.computer, "a", text)
    assert result and result.action == "keys"
    assert len(calls) == 1 and calls[0]["keys"] == keys and calls[0]["pid"] == 31


async def test_negated_online_query_never_summons_browser_and_stop_is_not_a_task(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    for text in ["don't go online", "type next tab", "actually, never mind", "open Mail and click Send"]:
        assert await try_instant(work.computer, "a", text) is None
    assert not work.stage.asked("keys", "open", "scroll")

async def test_verified_scroll_requests_quick_feedback(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    work.stage.play("apps", front=TEST_APP)
    result = await try_instant(work.computer, "a", "scroll down")
    assert result and work.stage.asked("scroll")[-1].get("quick") is True


@pytest.mark.parametrize(("phrase","size"), [("a little",.25),("half a page",.5),("two pages",2),("three pages",3)])
def test_spoken_amount_is_bounded(phrase: str, size: float) -> None:
    action = parse_instant_action("Scroll down " + phrase)
    assert action and action[1] == {"to":"down","pages":size}
    assert parse_instant_action("scroll down " + phrase + " then submit") is None
    assert parse_instant_action("scroll down eighty pages") is None


@pytest.mark.parametrize(("text", "direction", "pages"), [
    ("Scroll down 2 pages.", "down", 2),
    ("scroll half a page up", "up", .5),
    ("scroll down a bit", "down", .25),
    ("scroll a little bit down", "down", .25),
    ("scroll up one page", "up", 1),
    ("scroll down two pages, no, up a little", "up", .25),
    ("scroll down. I mean up.", "up", 1),
    ("scroll up, no, I meant down half a page instead", "down", .5),
    ("scroll to the bottom actually to the top", "top", 1),
    ("actually, scroll up 3 pages instead", "up", 3),
    ("scroll down 2 pages, actually half a page", "down", .5),
    ("scroll up two pages, no, down", "down", 2),
])
def test_spoken_viewport_correction_is_one_action(text: str, direction: str, pages: float) -> None:
    action = parse_instant_action(text)
    assert action and action[0] == "scroll" and action[1]["to"] == direction
    assert action[1].get("pages", 1) == pages


@pytest.mark.parametrize("text", [
    "Up a little", "Actually, up", "I meant out", "no, down 2 pages",
    "undo, actually scroll up", "type scroll down, no, up", "scroll up, actually delete this",
    "scroll up, no, next tab", "scroll up, no, up 4 pages", "scroll up then down half a page",
    "scroll up or down", "zoom in, no, down", "scroll up, no, out", "scroll up, no, no",
    "scroll up, don't, down", "scroll up; no, down", "scroll to the top, no, a bit",
])
def test_viewport_repair_needs_a_clear_anchor_and_safe_replacement(text: str) -> None:
    assert parse_instant_action(text) is None


async def test_corrections_and_pair_reach_hands_without_model_or_duplicate_work(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel("Unexpected model request."))
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Scroll down 2 pages, no, up a little.")
    assert await session.done() == "completed"
    await session.says("Scroll to the top then down half a page.")
    assert await session.done() == "completed"
    assert not session.model.requests
    moves = stage.asked("scroll")
    assert [(move["to"], move.get("pages")) for move in moves] == [("up", .25), ("top", None), ("down", .5)]
    assert all(move["app"] == TEST_APP and move["quick"] for move in moves)
    assert moves[-1]["expect"]["mark"]
    assert not stage.asked("open", "keys")
    messages = await session.runner.db.list_messages(session.id)
    assert [m.content for m in messages if m.role == "assistant"] == [
        "Scrolled up a little.", "Scrolled to the top. Scrolled down half a page.",
    ]


async def test_focus_pair_and_final_correction_share_one_claim(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    work.stage.play("apps", front=TEST_APP)
    work.stage.play("apps", front=MAIL)
    result = await try_instant(work.computer, "a", "Open Mail and scroll down, then zoom in, actually out")
    assert result and result.reply == "Mail is in front. Scrolled down. Zoomed out."
    steps = work.stage.asked("open", "scroll", "keys")
    assert [step["do"] for step in steps] == ["open", "scroll", "keys"]
    assert all(step["app"] == MAIL for step in steps)
    assert steps[-1]["keys"] == "cmd+-" and steps[-1]["expect"]["mark"]
    assert len(work.stage.asked("allow")) == 1 and work.stage.asked("forbid")


async def test_no_partial_execution_for_mixed_ambiguous_or_overlong_sequences(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    for text in [
        "scroll down, up", "scroll up then undo", "zoom in then click Send",
        "scroll up then select the address bar", "scroll up and then next tab",
        "scroll up then scroll down then zoom in", "scroll up then down four pages",
        "open Mail then scroll down then send", "open Mail and scroll down if you can",
        "scroll up and don't scroll down", "scroll up then actually undo",
        "type scroll up then down", "scroll up, no, cancel", "scroll up and wait then down",
        "scroll up then down\nzoom in", "scroll up then down\rzoom in",
    ]:
        assert await try_instant(work.computer, "a", text) is None, text
    assert not work.stage.asked("open", "keys", "scroll", "allow")


@pytest.mark.parametrize("text", [
    "open Mail, actually, open Pages", "open Mail, no, scroll down", "open Mail, I meant Pages",
    "open Mail and scroll down then cancel", "open Mail then never mind", "open Mail instead",
    "open Mail, not Pages", "open Mail then scratch that", "open Mail and hold on",
])
def test_changed_mind_never_preopens_the_original_app(text: str) -> None:
    assert parse_open_app(text) is None
    assert parse_speculative_app(text) is None


@pytest.mark.parametrize("fault", ["changed app", "relaunch", "strict", "ended", "cut", "lost window", "modal"])
async def test_partial_pair_never_reroutes_or_repeats(work: Work, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    work.computer.take_over("a", "", live=True, strict=False)
    work.stage.play("apps", front=TEST_APP)
    if fault == "changed app":
        work.stage.play("apps", front=PAGES)
    if fault == "cut":
        work.stage.play("scroll", cut="locked")
    if fault == "lost window":
        work.stage.play("scroll", no_window=True)
    ask = work.computer.hands.ask
    moved = False

    async def change_between_steps(command: str, **kwargs: Any) -> dict[str, Any]:
        nonlocal moved
        answer = await ask(command, **kwargs)
        if command == "apps":
            for app in answer["apps"]:
                app["pid"] = 32 if fault == "relaunch" and moved else 31
        if command == "scroll":
            moved = True
            if fault == "strict":
                await work.computer.set_strict("a", True)
            if fault == "ended":
                work.computer.take_over("a", None)
            if fault == "modal":
                answer["state"]["states"] = ["modal"]
        return answer

    monkeypatch.setattr(work.computer.hands, "ask", change_between_steps)
    result = await try_instant(work.computer, "a", "Scroll down and then zoom in")
    assert result and "stopped" in result.reply.lower()
    assert [step["pid"] for step in work.stage.asked("scroll")] == [31]
    assert not work.stage.asked("keys")
    assert work.stage.asked("forbid") and work.computer.take(TEST_APP, work.computer.desk("b"))


async def test_changed_window_rejects_second_step_without_replaying_first(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel("Unexpected replay."))
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    stage.play("scroll")
    stage.play("scroll", change={"Name": "New name"})
    await session.says("Scroll to the bottom then up a little")
    assert await session.done() == "completed"
    assert not session.model.requests
    assert [step["to"] for step in stage.asked("scroll")] == ["bottom", "up"]
    messages = await session.runner.db.list_messages(session.id)
    assert "stopped" in messages[-1].content.lower() and "Scrolled up" not in messages[-1].content


async def test_relaunch_between_open_and_first_move_cannot_take_the_command(
    work: Work, monkeypatch: pytest.MonkeyPatch,
) -> None:
    work.computer.take_over("a", "", live=True)
    work.stage.play("apps", front=TEST_APP)
    work.stage.play("apps", front=SLEEPING)
    lookup = work.computer.apps_for

    async def relaunch(session: str, search: str | None = None) -> list[dict[str, Any]]:
        running = await lookup(session, search)
        if not search:
            for app in running:
                if app["id"] == SLEEPING:
                    app["pid"] = 2  # Hands opened PID 1.
        return running

    monkeypatch.setattr(work.computer, "apps_for", relaunch)
    result = await try_instant(work.computer, "a", "Open Sleeping then scroll down and zoom out")
    assert result and "stopped" in result.reply.lower()
    assert len(work.stage.asked("open")) == 1 and not work.stage.asked("scroll", "keys")


@pytest.mark.parametrize("fault", ["changed", "lost reply"])
async def test_second_step_problem_reports_completed_step_without_replay(
    work: Work, monkeypatch: pytest.MonkeyPatch, fault: str,
) -> None:
    from hypergravity_server.computer.hands import HandsProblem

    work.computer.take_over("a", "", live=True)
    work.stage.play("apps", front=TEST_APP)
    ask = work.computer.hands.ask

    async def miss_second_reply(command: str, **kwargs: Any) -> dict[str, Any]:
        if command == "keys":
            raise HandsProblem("changed", "lost", is_unsure=fault == "lost reply")
        return await ask(command, **kwargs)

    monkeypatch.setattr(work.computer.hands, "ask", miss_second_reply)
    result = await try_instant(work.computer, "a", "Scroll down then zoom in")
    assert result and result.reply.startswith("Scrolled down.") and "stopped" in result.reply.lower()
    assert "Zoomed in" not in result.reply
    assert ("confirm" in result.reply) == (fault == "lost reply")
    assert len(work.stage.asked("scroll")) == 1 and work.stage.asked("forbid")


@pytest.mark.parametrize("request_text", ["Close.", "Close it", "Please quit that app.", "Close the last app I opened"])
@pytest.mark.parametrize("still_running", [True, False])
async def test_close_after_two_opens_never_uses_the_old_front_app(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch, request_text: str, still_running: bool,
) -> None:
    # Use the stand-in apps so even a model that explicitly picks Chrome cannot touch a real window.
    model = ScriptedModel(("app_look", {"app": "Google Chrome"}), "Which app?")
    session = await begin(model)
    computer, sid = session.computer, session.id
    computer.take_over(sid, "", live=True)
    chrome = dict(id=TEST_APP, name="Google Chrome", is_running=True, pid=1, is_front=True, is_hovered=True)
    duet = dict(id=MAIL, name="Claude Duet", is_running=True, pid=1, is_front=False)

    async def apps(search: str | None = None) -> list[dict[str, Any]]:
        term = (search or "").lower()
        return [a for a in (chrome, duet) if term in a["name"].lower() or term == a["id"].lower()]

    monkeypatch.setattr(computer, "apps", apps)
    for command in ("Open Chrome", "Open Duet"):
        await session.says(command)
        assert await session.done() == "completed"
    assert [a["app"] for a in stage.asked("open")] == [TEST_APP, MAIL]
    assert not model.requests
    if not still_running:
        duet["pid"] = 42  # A new instance with the same name and bundle identifier.
    await session.says(request_text)
    assert await session.done() == "completed"
    assert not any(row["app"] == TEST_APP for row in stage.asked("look", "press", "keys"))
    assert len(stage.asked("open")) == 2
    if still_running:
        assert "Claude Duet" in model.requests[0]["messages"][-1]["content"]
        assert "BLOCKED" in str(model.requests[-1])
    else:
        assert not stage.asked("look")
        assert "Which app" in str(model.requests[0]["messages"][-1]["content"])


@pytest.mark.parametrize("launch", ["fast", "compound", "tool"])
async def test_close_reference_checks_the_process_and_still_asks_before_a_background_look(
    work: Work, monkeypatch: pytest.MonkeyPatch, launch: str,
) -> None:
    computer, sid = work.computer, work.session
    computer.take_over(sid, "", live=True)
    desk = computer.desk(sid)
    apps = computer.apps

    async def with_pid(search: str | None = None) -> list[dict[str, Any]]:
        return [{**app, "pid": 1} for app in await apps(search)]

    monkeypatch.setattr(computer, "apps", with_pid)
    work.stage.play("apps", front=TEST_APP)
    if launch == "fast":
        assert await try_instant(computer, sid, "Open Mail")
    elif launch == "compound":
        assert await speculative_focus(computer, sid, "Open Mail and check messages")
    else:
        assert (await work.do("app_open", app="Mail")).status == "OK"
    computer.end_run(sid, completed=True)
    assert not computer.in_front[sid]
    assert desk.last_opened is not None
    assert "Mail" in await desk.close_reference(desk.last_opened)
    work.person.questions.clear()
    before = len(work.stage.asked("open"))
    assert (await work.do("app_look")).status == "OK"
    assert work.person.kinds() == ["app"]
    look = work.stage.asked("look")[-1]
    assert (look["app"], look["pid"]) == (MAIL, 1)
    assert (await work.do("app_open", app="Hands Test")).status == "BLOCKED"
    assert len(work.stage.asked("open")) == before
    computer.take_over(sid, None)
    assert desk.last_opened is None


@pytest.mark.parametrize("phrase", [
    "close Chrome", "quit Mail", "close this tab", "close the window", "close it and quit", "don't close it",
    "close this", "explain how to close it", "open it", "close that file", "close it\nopen mail",
])
def test_close_reference_does_not_override_specific_requests(phrase: str) -> None:
    from hypergravity_server.computer.reflex import refers_to_opened_app

    assert not refers_to_opened_app(phrase)


@pytest.mark.parametrize("no_front", [True, False])
async def test_manual_close_prefers_active_process_and_never_uses_hover(
    work: Work, monkeypatch: pytest.MonkeyPatch, no_front: bool,
) -> None:
    computer, sid = work.computer, work.session
    computer.take_over(sid, "", live=True)
    desk = computer.desk(sid)

    async def apps() -> list[dict[str, Any]]:
        return [
            dict(id=MAIL, name="Mail", is_running=True, pid=10, is_front=not no_front),
            dict(id=TEST_APP, name="Hands Test", is_running=True, pid=11, is_hovered=True),
        ]

    monkeypatch.setattr(computer, "apps", apps)
    reply = await desk.close_reference(None)
    if no_front:
        assert "Which app" in reply
        assert desk.app is None
    else:
        assert "Mail" in reply
        assert desk.app is not None and desk.app.id == MAIL
    assert not work.stage.asked("allow", "look", "open", "keys")


async def test_failed_open_clears_the_previous_app_reference(work: Work) -> None:
    computer, sid = work.computer, work.session
    computer.take_over(sid, "", live=True)
    desk = computer.desk(sid)
    assert await try_instant(computer, sid, "Open Mail")
    assert await try_instant(computer, sid, "Open Absent") is None
    assert desk.last_opened is not None
    assert "Which app" in await desk.close_reference(desk.last_opened)
    assert (await work.do("app_look", app="Mail")).status == "BLOCKED"
    assert not work.stage.asked("look", "keys")
