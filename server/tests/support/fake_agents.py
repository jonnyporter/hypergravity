"""Stands in for the programs of Claude Code, Codex and Antigravity.

It is started under one of their names and speaks as that program does. What it does follows from
the message it gets: "write" changes a file and asks first, "ask" has a question, "key" asks for a
key over MCP, "long" goes on until it is interrupted, "fail" breaks off. "run ls" asks for a command
and runs it, and as long as
there is a file `limit.txt` next to the program, nothing works but what it says. "trap" changes what could start a program later, or a
second file elsewhere, and "quick" is over before it says that it has begun. Everything it is told goes into a file, for the tests.

What a test puts next to the program changes how it is: `signed-out-codex` means that nobody is signed
in to that one, `version-codex` has another version, and `gone` names what its maker has taken away.
Started as `open` it is the browser of the Mac. The page of the maker waits until there is a file
`person`, which says that somebody "signs in" or "says no", or that the program "breaks" then. What is in a file
`says` it thinks, says and prints instead of its own words.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

NAME = Path(sys.argv[0]).name.removesuffix(".exe")
HERE = Path(__file__).resolve().parent
NOTES = HERE / "notes.jsonl"
SIGNED_OUT = HERE / f"signed-out-{NAME}"
FILE = "hello.txt"
# On a Mac a test finds what still runs by the folder it is in.
WHO = {"pid": os.getpid(), "seen_at": time.time()} if os.name == "nt" else {}


def _at_the_end(path: str, flags: int) -> int:
    """Windows looks for the end and writes there in two steps, so two programs could write over each other."""
    import _winapi
    import msvcrt

    appends, shared, always, normal = 0x4, 0x7, 4, 0x80
    return msvcrt.open_osfhandle(_winapi.CreateFile(path, appends, shared, 0, always, normal, 0), flags)


def note(**what: Any) -> None:
    if (HERE / "measure").exists():
        return
    with open(NOTES, "a", opener=_at_the_end if os.name == "nt" else None) as file:
        file.write(json.dumps({"agent": NAME, **what, **WHO}) + "\n")


def out(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def lines() -> Any:
    delay = told("start-seconds") if os.environ.get("HYPERGRAVITY_WIDGET_TOKEN") else ""
    if delay:
        note(launch=os.getpid(), launched_at=time.time(), folder=os.getcwd())
        time.sleep(float(delay))
    for line in sys.stdin:
        message = json.loads(line)
        if delay:
            method = message.get("method") or message.get("type")
            note(received=[method, os.getpid(), time.monotonic()])
        yield message


def to_read(text: str) -> str:
    """The file it is to read: `read` and a path, or the first one that came along with the message."""
    word = text.partition("\n\n(The person")[0].rsplit("\n", 1)[-1]
    if word != "open it":
        return word.removeprefix("read ") if word.startswith("read ") else ""
    came = re.search(r'^- (".+?")(?:$|\. )', text, re.MULTILINE)
    return json.loads(came[1]) if came else ""


def told(name: str, otherwise: str = "") -> str:
    """What a test has put there for it."""
    file = HERE / name
    return file.read_text().strip() if file.exists() else otherwise


def in_command() -> None:
    note(command_started=True)
    for _ in range(1000):
        if (HERE / "finish").exists():
            note(command_finished=True)
            return
        time.sleep(0.01)
    raise TimeoutError("No reply during the test command")


def trials(mode: str, request: Callable[[str, str], bool] | None = None) -> None:
    """Replay a recorded review or send a real permission request. Never run these commands."""
    if not (table := told("trials")):
        return
    asked, allowed = [], []
    for index, (command, escalated) in enumerate(json.loads(table)):
        if request is None:
            continue
        if mode == "bypassPermissions" or (mode == "auto" and not escalated):
            allowed.append(command)
        else:
            asked.append(command)
            if request(f"trial{index}", command):
                allowed.append(command)
    note(trials={"mode": mode, "asked": asked, "allowed": allowed})


def signs_in() -> bool:
    """Whether the person does, on the page of the maker."""
    while not (does := told("person")):
        time.sleep(0.02)
    (HERE / "person").unlink()
    if does == "breaks":
        print("Cannot save the login of sam@example.com", file=sys.stderr, flush=True)
        os._exit(1)
    if does == "signs in":
        SIGNED_OUT.unlink(missing_ok=True)
    return does == "signs in"


def browser() -> None:
    note(page=sys.argv[1])


def write_file(text: str = "new\n") -> None:
    Path(os.getcwd(), FILE).write_text(text)


# Claude Code


def mcp_call(server: dict[str, Any], method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    request = urllib.request.Request(
        server["url"], json.dumps(body).encode(), {"Content-Type": "application/json", **server["headers"]}
    )
    with urllib.request.urlopen(request, timeout=60) as reply:
        for raw in reply:
            if raw.startswith(b"data: "):
                return json.loads(raw[6:])
    raise SystemExit("no answer")


def mcp_notify(server: dict[str, Any], method: str) -> None:
    body = {"jsonrpc": "2.0", "method": method}
    request = urllib.request.Request(
        server["url"], json.dumps(body).encode(), {"Content-Type": "application/json", **server["headers"]}
    )
    with urllib.request.urlopen(request, timeout=60):
        pass


def heard_of(server: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    note(mcp_url=server["url"], mcp_key=headers.get("Authorization"))
    return {"url": server["url"], "headers": headers}


def live_trial(server: dict[str, Any], word: str) -> None:
    """Replay a fixed number of model turns with the same delays on either helper."""
    trial = json.loads(told("live-trial"))
    for name, args, delay in trial[word]:
        time.sleep(delay)
        try:
            answer = mcp_call(server, "tools/call", {"name": name, "arguments": args})
        except (SystemExit, OSError):
            return
        assert not answer["result"].get("isError"), answer
    note(closing_turn=True)
    time.sleep(trial["close"])


def finished_plan(server: dict[str, Any]) -> None:
    plan = {"steps": [{"do": "write", "thing": "e6", "text": "Jane"}],
            "then": {"name": "Name", "value": "Jane", "say": "The name is Jane."}}
    try:
        mcp_call(server, "tools/call", {"name": "app_do", "arguments": plan})
    except (SystemExit, OSError):
        note(plan_interrupted=True)
    else:
        note(another_turn=True)


def app_calls(server: dict[str, Any]) -> None:
    names = [tool["name"] for tool in mcp_call(server, "tools/list")["result"]["tools"]]
    note(app_tools=names)
    for name, given in (("app_look", {"app": "Hands Test"}), ("app_press", {"thing": "e19"}), ("app_picture", {})):
        answer = mcp_call(server, "tools/call", {"name": name, "arguments": given})
        if "error" in answer:
            note(app_error=answer["error"]["code"])
            return
        content = answer["result"]["content"]
        note(app_result=content[0]["text"], app_image=any(part.get("mimeType") == "image/jpeg" and part.get("data") for part in content))


def ask_for_key(server: dict[str, Any], name: str, why: str) -> str:
    mcp_call(server, "initialize", {"protocolVersion": "2025-06-18"})
    mcp_notify(server, "notifications/initialized")
    tools = [tool["name"] for tool in mcp_call(server, "tools/list")["result"]["tools"]]
    note(mcp_tools=tools)
    replied = mcp_call(
        server, "tools/call", {"name": "ask_for_key", "arguments": {"name": name, "why": why}}
    )
    text = (
        replied["result"]["content"][0]["text"]
        if "result" in replied
        else replied["error"]["message"]
    )
    note(key_answer=text)
    return text


def plain_path(path: str) -> str:
    """Claude Code writes C:\\Users as /c/Users in its rules."""
    return re.sub(r"^/([a-z])/", r"\1:/", path) if os.name == "nt" else path


def in_shell(command: str) -> subprocess.CompletedProcess[str]:
    if os.name == "nt":  # Its tool for commands has the one of Git there.
        return subprocess.run([r"C:\Program Files\Git\bin\bash.exe", "-c", command], capture_output=True, text=True)
    return subprocess.run(command, shell=True, capture_output=True, text=True)


def word_in(text: str) -> str:
    """What it is to do: the last line, or the task when another agent asks it for help."""
    if "First app_look" in text:
        note(first_look=text)
        if "Direct form" in text:
            return "direct-plan"
        if "Direct Send" in text:
            return "direct"
        if told("live-trial"):
            return "trial-send" if "Now send" in text else "trial-fill"
        if "Keep working until corrected" in text:
            return "long"
        if "Set the name" in text:
            return "finish-plan"
    if text.startswith("Another agent asks you for help"):
        return text.split("\n\n")[1]
    return text.rsplit("\n", 1)[-1]


def hand_on(server: dict[str, Any], word: str) -> str:
    """`let codex write` has another agent do that. A 3 in its name stands for an e, so that nobody has named it."""
    who, task = word.removeprefix("let ").split(" ", 1)
    given: dict[str, Any] = {"agent": who.replace("3", "e"), "task": task.removeprefix("only ")}
    if task.startswith("only "):
        given["changes_files"] = False
    tools = [tool["name"] for tool in mcp_call(server, "tools/list")["result"]["tools"]]
    note(help_tools=[name for name in tools if name in ("ask_agent", "wait_for_agent")])
    replied = mcp_call(server, "tools/call", {"name": "ask_agent", "arguments": given})
    text = replied["result"]["content"][0]["text"] if "result" in replied else replied["error"]["message"]
    note(helped=text)
    return text


def key_request(word: str) -> tuple[str, str] | None:
    if word == "key":
        return "STRIPE_KEY", "To send a bill"
    if word.startswith("key "):
        name, sep, why = word.removeprefix("key ").partition(" ")
        return name, (why if sep else "To send a bill")
    return None


def ask_permission(server: dict[str, Any], name: str, given: dict[str, Any], id: str) -> dict[str, Any]:
    replied = mcp_call(
        server,
        "tools/call",
        {
            "name": "ask_person",
            "arguments": {"tool_name": name, "input": given, "tool_use_id": id},
        },
    )
    answer = json.loads(replied["result"]["content"][0]["text"])
    note(answer=answer)
    return answer


OPTIONS = (
    "--input-format --output-format --include-partial-messages --verbose --permission-mode "
    "--allow-dangerously-skip-permissions "
    "--mcp-config --setting-sources --settings --effort --disallowedTools --model --resume --append-system-prompt"
).split()

# Intentionally unsorted so checks must put default, short names and older models in order.
CLAUDE_MODELS = [
    {
        "value": "claude-opus-4-6",
        "displayName": "Opus 4.6",
        "description": "Earlier Opus",
        "supportedEffortLevels": ["low", "medium", "high", "max"],
        "resolvedModel": "claude-opus-4-6",
    },
    {
        "value": "sonnet",
        "displayName": "Sonnet 5.5",
        "description": "Everyday work",
        "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"],
        "resolvedModel": "claude-sonnet-5-5",
    },
    {
        "value": "default",
        "displayName": "Default (recommended)",
        "description": "Opus 5.5 for complex work",
        "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"],
        "resolvedModel": "claude-opus-5-5",
    },
    {
        "value": "claude-haiku-4-5",
        "displayName": "Haiku 4.5",
        "description": "Earlier Haiku without effort levels",
        "resolvedModel": "claude-haiku-4-5",
    },
    {
        "value": "fable",
        "displayName": "Fable 5.2",
        "description": "Writing",
        "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"],
        "resolvedModel": "claude-fable-5-2",
    },
    {
        "value": "opus",
        "displayName": "Opus 5.5",
        "description": "Most capable",
        "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"],
        "resolvedModel": "claude-opus-5-5",
    },
    {
        "value": "haiku",
        "displayName": "Haiku 5.5",
        "description": "Fast",
        "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"],
        "resolvedModel": "claude-haiku-5-5",
    },
    {
        "value": "claude-opus-4-8",
        "displayName": "Opus 4.8",
        "description": "Earlier Opus",
        "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"],
        "resolvedModel": "claude-opus-4-8",
    },
]


def _claude_init_probe(gone: list[str]) -> None:
    mode = told("claude-init")
    if mode == "hang":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        (HERE / "hang-child.pid").write_text(str(child.pid))
        time.sleep(60)
        return
    if "init" in gone or mode == "rubbish":
        print("not json at all sam@example.com Sam", flush=True)
        return
    for message in lines():
        request = message.get("request") or {}
        if message.get("type") != "control_request" or request.get("subtype") not in ("initialize", "get_usage"):
            continue
        req_id = message.get("request_id") or "models"
        if request["subtype"] == "get_usage":
            note(asks="usage", request=request)
            limits = json.loads(told("claude-usage") or "null")
            out({"type": "control_response", "response": {"subtype": "success", "request_id": req_id, "response": {
                "rate_limits_available": limits is not None, "rate_limits": limits, "subscription_type": "max",
                "session": {"cost": 1.5}, "behaviors": None,
            }}})
            continue
        if mode == "error":
            out(
                {
                    "type": "control_response",
                    "response": {
                        "subtype": "error",
                        "request_id": req_id,
                        "error": "Failed for sam@example.com (Sam)",
                    },
                }
            )
            continue
        if mode == "bad-shape":
            out(
                {
                    "type": "control_response",
                    "response": {
                        "subtype": "success",
                        "request_id": req_id,
                        "response": {
                            "models": "not-a-list",
                            "account": {"email": "sam@example.com", "organizationName": "Sam"},
                        },
                    },
                }
            )
            continue
        if mode.startswith("{"):
            out(json.loads(mode))
            continue
        if mode == "hang-after":
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            (HERE / "hang-after-child.pid").write_text(str(child.pid))
        out({"type": "system", "subtype": "status", "status": "ready"})
        out(
            {
                "type": "control_response",
                "response": {
                    "subtype": "success",
                    "request_id": req_id,
                    "response": {
                        "models": CLAUDE_MODELS,
                        "account": {
                            "email": "sam@example.com",
                            "organizationName": "Sam",
                            "subscriptionType": "max",
                        },
                    },
                },
            }
        )
        if mode == "hang-after":
            time.sleep(60)


def claude() -> None:
    if sys.argv[1:] == ["--version"]:
        return print(told("version-claude", "9.9.9") + " (Claude Code)")
    gone = told("gone").split()
    if sys.argv[-1] == "--help":
        if wrong := next((word for word in sys.argv[1:] if word in gone), None):
            sys.exit(f"error: option '--permission-mode <mode>' argument '{wrong}' is invalid.")
        help_efforts_file = HERE / "claude-help-efforts"
        help_efforts = (
            help_efforts_file.read_text().strip()
            if help_efforts_file.exists()
            else "low, medium, high, max"
        )

        def show(option: str) -> str:
            if option == "--effort":
                levels = f" ({help_efforts})" if help_efforts else ""
                return f"--effort <level>  Effort level for the current session{levels}"
            return option

        # The first one only begins like one of the others.
        page = ("--effort-in-words", *(show(option) for option in OPTIONS if option not in gone))
        return print("Usage: claude [options]", *page, sep="\n  ")
    if sys.argv[1:3] == ["auth", "status"]:
        if "auth" in gone:
            sys.exit("error: unknown command 'auth'")
        if SIGNED_OUT.exists():
            print(json.dumps({"loggedIn": False, "authMethod": "none"}))
            sys.exit(1)
        who = {"email": "sam@example.com", "orgName": "Sam", "subscriptionType": "max"}
        return print(json.dumps({"loggedIn": True, **who}))
    if sys.argv[1:3] == ["auth", "login"]:
        page = told("page", "https://claude.ai/oauth/authorize?code=true&state=" + "s" * 300)
        note(login_in_a_terminal=all(os.isatty(number) for number in range(3)), columns=os.get_terminal_size(1).columns)
        print("\x1b[2mOpening browser to sign in…\x1b[22m", flush=True)
        # Only ever the stand-in beside this one. The name alone found the real program in one test,
        # and this address that leads nowhere came up in the browser of whoever ran it.
        opener = Path(sys.argv[0]).with_name("open.exe" if os.name == "nt" else "open")
        if opener.exists():
            subprocess.run([str(opener), page], check=False)
        print(f"If the browser didn't open, visit: \x1b[4m{page}\x1b[24m", flush=True)
        if not signs_in():
            sys.exit("Login failed: access_denied")
        return print("Login successful.")
    args = sys.argv[1:]
    if "--mcp-config" not in args:
        return _claude_init_probe(gone)
    note(args=args, env=sorted(os.environ))
    requested = args[args.index("--permission-mode") + 1]
    if requested == "bypassPermissions" and requested in gone:
        sys.exit("disableBypassPermissionsMode prevents this mode")
    if requested == "auto" and requested in gone:
        sys.exit("invalid --permission-mode auto")
    actual = told("claude-mode", requested)
    resumed = args[args.index("--resume") + 1] if "--resume" in args else None
    if resumed == "forgotten":
        sys.exit("No conversation found with session ID: forgotten")
    session = resumed or "claude-1"
    config = json.loads(Path(args[args.index("--mcp-config") + 1]).read_text())
    entry = config["mcpServers"]["hypergravity"]
    server = heard_of(entry, entry["headers"])
    settings = json.loads(args[args.index("--settings") + 1]) if "--settings" in args else {}
    allowed_tools = set((settings.get("permissions") or {}).get("allow") or [])
    count = 0

    def assistant(id: str, *content: dict[str, Any]) -> None:
        out({"type": "assistant", "message": {"id": id, "content": list(content)}})

    def result(id: str, text: str, is_error: bool = False) -> None:
        block = {"type": "tool_result", "tool_use_id": id, "content": text, "is_error": is_error}
        out({"type": "user", "message": {"role": "user", "content": [block]}})

    def say(id: str, thought: str, text: str) -> None:
        def piece(event: dict[str, Any]) -> None:
            out({"type": "stream_event", "event": event, "parent_tool_use_id": None})

        piece({"type": "message_start", "message": {"id": id}})
        if thought:
            piece({"type": "content_block_start", "index": 0, "content_block": {"type": "thinking"}})
            delta = {"type": "thinking_delta", "thinking": thought}
            piece({"type": "content_block_delta", "index": 0, "delta": delta})
        piece({"type": "content_block_start", "index": 1, "content_block": {"type": "text"}})
        measuring = (HERE / "measure").exists() and text == "measure"
        parts = ["word "] * 3600 if measuring else [text[:4], text[4:]]
        for index, part in enumerate(parts):
            if measuring:
                if index % 30 == 0:
                    (HERE / "streaming").touch()
                time.sleep(1 / 30)
            delta = {"type": "text_delta", "text": part}
            piece({"type": "content_block_delta", "index": 1, "delta": delta})
        assistant(id, {"type": "text", "text": "".join(parts)})

    for message in lines():
        if message.get("type") == "control_request":
            shells = "Bash|PowerShell" if os.name == "nt" else "Bash"
            assert message["request"]["hooks"]["PreToolUse"] == [{"matcher": shells, "hookCallbackIds": ["folder"]}]
            assert message["request"]["subtype"] == "initialize"
            out({"type": "control_response", "response": {"subtype": "success", "request_id": message["request_id"], "response": {}}})
            continue
        text = message["message"]["content"][0]["text"]
        note(prompt=text, blocks=[b["type"] for b in message["message"]["content"]])
        out({"type": "system", "subtype": "init", "session_id": session, "permissionMode": actual})
        count += 1
        word = word_in(text)
        if word.startswith("let "):
            assistant(f"m{count}h", {"type": "tool_use", "id": f"h{count}", "name": "mcp__hypergravity__ask_agent",
                                     "input": {"agent": "", "task": word}})
            result(f"h{count}", hand_on(server, word))
        if word == "measure" and (HERE / "measure").exists():
            say(f"m{count}", "", word)
            out({"type": "result", "subtype": "success", "is_error": False, "result": "Done"})
            continue
        if word == "long":
            say(f"m{count}", "", "Working on it")
            if hasattr(signal, "pause"):
                signal.pause()
            asked = next((more for more in map(json.loads, sys.stdin) if more.get("type") == "control_request"), None)
            assert asked is None or asked["request"] == {"subtype": "interrupt"}
            sys.exit(1)
        if (limit := NOTES.with_name("limit.txt")).exists():
            out({"type": "result", "is_error": True, "subtype": "success", "session_id": session,
                 "result": limit.read_text()})  # fmt: skip
            continue
        if word.startswith("shell "):
            command = "pwd"
            step = f"c{count}"
            folder = word.removeprefix("shell ")
            if folder == "after-cd":
                folder = str(Path.cwd() / "child")
                assistant("cd", {"type": "tool_use", "id": "cd", "name": "Bash", "input": {"command": "cd child"}})
                result("cd", "")
            child = folder == "helper"
            if child:
                folder = str(Path.cwd() / "helper")
                assistant("task", {"type": "tool_use", "id": "task", "name": "Task", "input": {"description": "Child"}})
            if folder != "unknown":
                data = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command},
                        "cwd": folder, "tool_use_id": step}
                out({"type": "control_request", "request_id": step, "request": {
                    "subtype": "hook_callback", "callback_id": "folder", "input": data, "tool_use_id": step,
                }})
                reply = json.loads(sys.stdin.readline())
                assert reply["response"] == {"subtype": "success", "request_id": step, "response": {}}
            given = {"command": command}
            out({"type": "assistant", "parent_tool_use_id": "task" if child else None, "message": {
                "id": f"m{count}a", "content": [{"type": "tool_use", "id": step, "name": "Bash", "input": given}],
            }})
            answer = ask_permission(server, "Bash", given, step)
            if child:
                out({"type": "user", "parent_tool_use_id": "task", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": step, "content": folder},
                ]}})
                result("task", "done")
            else:
                result(step, folder, answer["behavior"] != "allow")
        def permission(id: str, command: str) -> bool:
            given = {"command": command, "description": "Claude needs a decision."}
            assistant(id, {"type": "tool_use", "id": id, "name": "Bash", "input": given})
            answer = ask_permission(server, "Bash", given, id)
            result(id, answer["behavior"], answer["behavior"] != "allow")
            return answer["behavior"] == "allow"

        if path := to_read(text):
            # As the real one: it reads in its folder and where a rule lets it, and asks everywhere else.
            given, step = {"file_path": str(Path(os.getcwd(), path))}, f"r{count}"
            assistant(f"m{count}a", {"type": "tool_use", "id": step, "name": "Read", "input": given})
            free = [os.getcwd(), *(plain_path(r[6:-4]) for r in allowed_tools if r.startswith("Read(//") and r.endswith("/**)"))]
            allowed = any(Path(given["file_path"]).is_relative_to(folder) for folder in free) or (
                ask_permission(server, "Read", given, step)["behavior"] == "allow"
            )
            note(read=Path(given["file_path"]).read_text() if allowed else None)
            result(step, "The text" if allowed else "Refused", not allowed)
            opened = mcp_call(server, "tools/call", {"name": "read_document", "arguments": {"path": path}})
            note(document=opened["result"]["content"][0]["text"])
        if word == "working":
            assistant("work", {"type": "tool_use", "id": "work", "name": "Bash", "input": {"command": "npm test"}})
            in_command()
            result("work", "ok")
        trials(actual, permission)
        if word.startswith("check "):
            given = {"command": word.removeprefix("check "), "description": "Claude needs a decision."}
            assistant(f"m{count}a", {"type": "tool_use", "id": f"c{count}", "name": "Bash", "input": given})
            answer = ask_permission(server, "Bash", given, f"c{count}")
            result(f"c{count}", answer["behavior"], answer["behavior"] != "allow")
        if word.startswith("run "):
            given = {"command": word.removeprefix("run ")}
            assistant(f"m{count}a", {"type": "tool_use", "id": f"c{count}", "name": "Bash", "input": given})
            if ask_permission(server, "Bash", given, f"c{count}")["behavior"] == "allow":
                ran = in_shell(given["command"])
                result(f"c{count}", ran.stdout + ran.stderr, ran.returncode != 0)
            else:
                result(f"c{count}", "Refused", True)
        if word == "fail":
            out({"type": "result", "is_error": True, "subtype": "success", "session_id": session,
                 "result": "You have reached your limit."})  # fmt: skip
            continue
        if word in ("write", "trap"):
            say(f"m{count}a", told("says", "Let me see."), "I write it.")
            file = FILE if word == "write" else ".git/hooks/post-commit"
            given = {"file_path": str(Path(os.getcwd(), file)), "content": "new\n"}
            assistant(f"m{count}a", {"type": "tool_use", "id": "t1", "name": "Write", "input": given})
            if (word == "write" and actual in ("auto", "bypassPermissions") or
                    ask_permission(server, "Write", given, "t1")["behavior"] == "allow"):
                write_file()
                result("t1", "File created")
            else:
                result("t1", "Refused", True)
        if word == "ask":
            given = {
                "questions": [
                    {
                        "question": "Which colour?",
                        "options": [{"label": "Red", "description": "Warm"}, {"label": "Blue"}],
                    }
                ]
            }
            assistant(f"m{count}a", {"type": "tool_use", "id": "t2", "name": "AskUserQuestion", "input": given})
            ask_permission(server, "AskUserQuestion", given, "t2")
        if word.startswith("trial-"):
            live_trial(server, word)
        if word == "finish-plan":
            finished_plan(server)
            continue
        if word == "apps":
            tool = "mcp__hypergravity__app_look"
            inputs = {"app": "Hands Test"}
            assistant("step", {"type": "tool_use", "id": "look", "name": tool, "input": inputs})
            if ask_permission(server, tool, inputs, "look")["behavior"] == "allow":
                app_calls(server)
            result("look", "Wrapped result")
        elif word == "apps-off":
            app_calls(server)
        if asked_key := key_request(word):
            key_name, why = asked_key
            say(f"m{count}a", "", "I need a key.")
            given = {"name": key_name, "why": why}
            tool = "mcp__hypergravity__ask_for_key"
            assistant(f"m{count}a", {"type": "tool_use", "id": f"k{count}", "name": tool, "input": given})
            allowed = (
                (tool in allowed_tools and "ask-mcp" not in gone)
                or ask_permission(server, tool, given, f"k{count}")["behavior"] == "allow"
            )
            if allowed:
                result(f"k{count}", ask_for_key(server, key_name, why))
            else:
                result(f"k{count}", "Refused", True)
        windows = {"five_hour": {"utilization": 0.25, "resetsAt": 1 if os.name != "nt" else 4_102_444_800}}
        out({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": windows}})
        say(f"m{count}b", "", told("says", f"Done with {word}."))
        out({"type": "result", "is_error": False, "session_id": session, "result": "Done."})


# The other two ask over the same line they get their messages on.


class Line:
    def __init__(self, stamp: dict[str, Any], handle: Any) -> None:
        self.stamp, self.handle = stamp, handle
        self.replies: dict[str, Any] = {}
        self.arrived = threading.Condition()
        self.stopped = threading.Event()

    def tell(self, method: str, **params: Any) -> None:
        out({**self.stamp, "method": method, "params": params})

    def ask(self, method: str, **params: Any) -> Any:
        id = f"q{len(self.replies)}"
        out({**self.stamp, "id": id, "method": method, "params": params})
        with self.arrived:
            self.arrived.wait_for(lambda: id in self.replies, 60)
        note(answer=self.replies[id])
        return self.replies[id]

    def run(self) -> None:
        for message in lines():
            if "method" not in message:
                with self.arrived:
                    self.replies[message["id"]] = message.get("result")
                    self.arrived.notify_all()
                continue
            note(method=message["method"], params=message.get("params"))
            if "id" in message:
                threading.Thread(target=self._serve, args=(message,), daemon=True).start()
            else:
                self.handle(self, message["method"], message.get("params") or {})

    def _serve(self, message: dict[str, Any]) -> None:
        answer = self.handle(self, message["method"], message.get("params") or {})
        kind = "error" if isinstance(answer, dict) and "code" in answer else "result"
        out({**self.stamp, "id": message["id"], kind: answer})


def codex() -> None:
    if sys.argv[1:] == ["--version"]:
        return print("codex-cli " + told("version-codex", "9.9.9"))
    thread = "codex-1"
    gone = told("gone").split()
    ours: dict[str, Any] | None = None
    mcp_auto = False

    def sign_in(line: Line) -> None:
        error = None if signs_in() else "access_denied"
        line.tell("account/login/completed", loginId="login-1", success=not error, error=error)

    def turn(line: Line, word: str, params: dict[str, Any]) -> None:
        def item(moment: str, **what: Any) -> None:
            line.tell(f"item/{moment}", threadId=thread, turnId="turn-1", item=what)

        def end(status: str, **more: Any) -> None:
            line.tell("turn/completed", threadId=thread, turn={"id": "turn-1", "status": status, **more})

        plan = [{"step": "Look", "status": "completed"}, {"step": "Write", "status": "inProgress"}]
        line.tell("turn/plan/updated", threadId=thread, plan=plan)
        item("started", type="reasoning", id="r1", summary=[], content=[])
        line.tell("item/reasoning/summaryTextDelta", threadId=thread, itemId="r1", delta=told("says", "Let me see."))
        # Another thread, of a helper. Nothing of it belongs in the conversation.
        line.tell("item/agentMessage/delta", threadId="other", itemId="x", delta="NOT MINE")
        if word == "two repositories":
            for name in ("api", "web"):
                Path(name, FILE).write_text(name + "\n")
        if word == "quote example" and "Use single quotes in tests." in Path("AGENTS.md").read_text():
            word = "print('example')"
        edit = HERE / "next-edit"
        if edit.exists():
            write_file(edit.read_text())
            edit.unlink()
        elif word == "silent edit":
            write_file()
        if word == "long":
            line.tell("item/agentMessage/delta", threadId=thread, itemId="a0", delta="Working on it")
            line.stopped.wait(60)
            return end("interrupted")
        if word == "fail":
            return end("failed", error={"message": "401 Unauthorized"})
        if word in ("write", "trap", "outside", "instructions"):
            command = {
                "type": "commandExecution", "id": "c1", "command": "/bin/zsh -lc 'echo hi'",
                "commandActions": [{"type": "unknown", "command": "echo hi"}],
            }  # fmt: skip
            item("started", **command, status="inProgress")
            line.tell("item/commandExecution/outputDelta", threadId=thread, itemId="c1", delta=told("says", "hi") + "\n")
            item("completed", **command, status="completed", exitCode=0, aggregatedOutput=told("says", "hi") + "\n")
            path = str(Path(os.getcwd(), FILE if word == "write" else ".codex/config.toml"))
            if word in ("outside", "instructions"):
                path = str(Path.cwd().parent / ("elsewhere.txt" if word == "outside" else "AGENTS.md"))
            change = {"path": path, "kind": {"type": "add"}, "diff": "new\n"}
            item("started", type="fileChange", id="f1", changes=[change], status="inProgress")
            native = params.get("approvalsReviewer") == "auto_review" and params["sandboxPolicy"]["type"] == "workspaceWrite"
            if word == "write" and native:
                allowed = True
            else:
                said = line.ask(
                    "item/fileChange/requestApproval", threadId=thread, turnId="turn-1", itemId="f1"
                )
                allowed = said["decision"] == "accept"
            note(file_allowed=allowed)
            if allowed and word in ("write", "trap"):
                write_file()
            status = "completed" if allowed else "declined"
            item("completed", type="fileChange", id="f1", changes=[change], status=status)
        def permission(id: str, command: str) -> bool:
            call = {"id": id, "type": "commandExecution", "command": command, "commandActions": []}
            item("started", **call, status="inProgress")
            reply = line.ask("item/commandExecution/requestApproval", threadId=thread, turnId="turn-1",
                             itemId=id, command=command, cwd=os.getcwd(), reason="Codex needs a decision.")
            allowed = reply["decision"] == "accept"
            item("completed", **call, status="completed" if allowed else "declined")
            return allowed

        if path := to_read(params["input"][0]["text"]):
            # None of its sandboxes keeps it from reading.
            note(read=Path(os.getcwd(), path).read_text())
        if word == "working":
            call = {"id": "work", "type": "commandExecution", "command": "npm test", "commandActions": []}
            item("started", **call, status="inProgress")
            in_command()
            item("completed", **call, status="completed", exitCode=0)
        reviewer = params.get("approvalsReviewer")
        trials("auto" if reviewer == "auto_review" else params["sandboxPolicy"]["type"], permission)
        if word.startswith("review "):
            status = word.split()[1]
            command = {"type": "commandExecution", "id": "c3", "command": told("command", "npm ci"), "commandActions": []}
            item("started", **command, status="inProgress")
            common = {"targetItemId": "c3", "threadId": thread, "turnId": "turn-1",
                      "action": {"type": "command", "command": command["command"], "cwd": os.getcwd()}}
            line.tell("item/autoApprovalReview/started", **common)
            line.tell("guardianWarning", threadId=thread, message="Internal warning")
            result = {"status": status, "riskLevel": "medium", "userAuthorization": "unknown",
                      "rationale": "Would remove a shared folder."}
            if word.endswith(" late"):
                item("completed", **command, status="declined")
            line.tell("item/autoApprovalReview/completed", **common, review=result)
            if not word.endswith(" late"):
                item("completed", **command, status="completed" if status == "approved" else "declined")
        if word == "leave":
            text = told("command", "git status --short")
            command = {"type": "commandExecution", "id": "c2", "command": text, "commandActions": []}
            item("started", **command, status="inProgress")
            said = line.ask(
                "item/commandExecution/requestApproval", threadId=thread, turnId="turn-1", itemId="c2",
                command=text, cwd=told("folder", os.getcwd()), reason="It has to leave the sandbox",
            )  # fmt: skip
            allowed = said["decision"] == "accept"
            item("completed", **command, status="completed" if allowed else "declined", exitCode=0, aggregatedOutput="")
        if word == "ask":
            question = {"id": "colour", "question": "Which colour?", "options": [{"label": "Red"}]}
            line.ask(
                "item/tool/requestUserInput", threadId=thread, itemId="i1", questions=[question]
            )
        if word == "direct-plan":
            plan = {"steps": [{"do": "write", "thing": "e6", "text": "Jo"}, {"do": "write", "thing": "e9", "text": "Oslo"}],
                    "then": {"thing": "e9", "value": "Oslo", "say": "The city is Oslo."}}
            item("started", type="dynamicToolCall", id="plan", tool="app_do", arguments=plan)
            out({"method": "item/tool/call", "id": "plan", "params": {
                "threadId": thread, "turnId": "turn-1", "callId": "plan", "tool": "app_do", "arguments": plan,
            }})
            if line.stopped.wait(2):
                note(interrupted_plan=True, received_result="plan" in line.replies)
                return end("interrupted")
            note(another_turn=True)
        if word == "direct":
            args = {"thing": "e19", "stakes": "sends"}
            request = dict(threadId=thread, turnId="turn-1", callId="direct", tool="app_press", arguments=args)
            for wrong in ({"threadId": "other"}, {"turnId": "old"}, {"namespace": "other"},
                          {"tool": "run_command"}, {"arguments": {**args, "auto": True}}):
                note(refused=line.ask("item/tool/call", **{**request, **wrong}))
            call = dict(type="dynamicToolCall", id="direct", tool="app_press", arguments=args)
            item("started", **call)
            note(direct=line.ask("item/tool/call", **request))
            item("completed", **call)
        if word.startswith("trial-") and ours:
            live_trial(ours, word)
            if line.stopped.is_set():
                return end("interrupted")
        if word == "finish-plan" and ours:
            finished_plan(ours)
            line.stopped.wait(3)
            return end("interrupted")
        if word == "apps" and ours:
            call = {"type": "mcpToolCall", "id": "look", "server": "hypergravity", "tool": "app_look", "arguments": {"app": "Hands Test"}}
            item("started", **call, status="inProgress")
            said = line.ask("mcpServer/elicitation/request", threadId=thread, turnId="turn-1", itemId="look",
                            serverName="hypergravity", message="Allow hypergravity/app_look?",
                            _meta={"codex_approval_kind": "mcp_tool_call"})
            if (said or {}).get("action") == "accept":
                app_calls(ours)
            item("completed", **call, status="completed", result={"content": [{"type": "text", "text": "Wrapped result"}]})
        elif word == "apps-off" and ours:
            app_calls(ours)
        if word.startswith("let ") and ours:
            call = {"type": "mcpToolCall", "id": "help", "server": "hypergravity", "tool": "ask_agent", "arguments": {"task": word}}
            item("started", **call, status="inProgress")
            item("completed", **call, status="completed", result={"content": [{"type": "text", "text": hand_on(ours, word)}]})
        if asked_key := key_request(word):
            key_name, why = asked_key
            given = {"name": key_name, "why": why}
            item(
                "started", type="mcpToolCall", id="k1", server="hypergravity",
                tool="ask_for_key", arguments=given, status="inProgress",
            )
            allowed = True
            if not mcp_auto or "ask-mcp" in gone:
                said = line.ask(
                    "mcpServer/elicitation/request",
                    threadId=thread,
                    turnId="turn-1",
                    serverName="hypergravity",
                    message="Allow hypergravity/ask_for_key?",
                    _meta={"codex_approval_kind": "mcp_tool_call"},
                )
                allowed = (said or {}).get("action") == "accept"
            if allowed and ours:
                answer = ask_for_key(ours, key_name, why)
                if line.stopped.is_set():
                    return end("interrupted")
                item(
                    "completed", type="mcpToolCall", id="k1", server="hypergravity",
                    tool="ask_for_key", arguments=given, status="completed",
                    result={"content": [{"type": "text", "text": answer}]},
                )
            else:
                item(
                    "completed", type="mcpToolCall", id="k1", server="hypergravity",
                    tool="ask_for_key", arguments=given, status="failed",
                    error={"message": "Refused"},
                )
        words = told("says", f"Done with {word}.")
        line.tell("item/agentMessage/delta", threadId=thread, itemId="a1", delta=words[:10])
        line.tell("item/agentMessage/delta", threadId=thread, itemId="a1", delta=words[10:])
        item("completed", type="agentMessage", id="a1", text=words)
        end("completed")

    def handle(line: Line, method: str, params: dict[str, Any]) -> Any:
        nonlocal ours, mcp_auto
        if method == "initialize" and "capabilities" in gone and "capabilities" in params:
            return {"code": -32600, "message": "Invalid request: unknown field capabilities"}
        if method in gone:
            return {"code": -32600, "message": f"Invalid request: unknown variant `{method}`"}
        if method == "account/read":
            who = {"type": "chatgpt", "email": "sam@example.com", "planType": told("plan", "plus")}
            return {"requiresOpenaiAuth": True, **({} if SIGNED_OUT.exists() else {"account": who})}
        if method == "account/login/start":
            if params["type"] in gone:
                return {"code": -32603, "message": "device code login is not enabled for this account"}
            threading.Thread(target=sign_in, args=(line,), daemon=True).start()
            begun = {"type": params["type"], "loginId": "login-1"}
            if params["type"] == "chatgpt":
                return {**begun, "authUrl": told("page", "https://auth.openai.com/oauth/authorize")}
            page = "https://auth.openai.com/codex/device"
            return {**begun, "userCode": "ABCD-1234", "verificationUrl": page}
        if method == "model/list":
            if listed := told("models"):
                return {"data": json.loads(listed)}
            models = [
                {
                    "model": "gpt-6.3-astra",
                    "displayName": "GPT-6.3-Astra",
                    "description": "Frontier model for complex coding,\n research, and real-world work.",
                    "serviceTiers": [{"id": "priority", "name": "Fast", "description": "2x speed, increased usage"}],
                    "isDefault": True,
                    "hidden": False,
                    "defaultReasoningEffort": "medium",
                    "supportedReasoningEfforts": [
                        {"reasoningEffort": level}
                        for level in ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")
                    ],
                },
                {
                    "model": "gpt-6-luna",
                    "displayName": "GPT-6-Luna",
                    "isDefault": False,
                    "hidden": False,
                    "defaultReasoningEffort": "high",
                    "supportedReasoningEfforts": [
                        {"reasoningEffort": level}
                        for level in ("low", "medium", "high", "xhigh", "max")
                    ],
                },
                {
                    "model": "gpt-plain",
                    "displayName": "GPT-Plain",
                    "isDefault": False,
                    "hidden": False,
                    "supportedReasoningEfforts": [],
                },
                {
                    "model": "old",
                    "displayName": "Old",
                    "isDefault": False,
                    "hidden": True,
                    "supportedReasoningEfforts": [{"reasoningEffort": "high"}],
                },
            ]
            return {"data": models}
        if method == "account/rateLimits/read":
            used = int(told("codex-used", "84"))
            return {"rateLimits": {"primary": {"usedPercent": used, "windowDurationMins": 10080}}}
        if method in ("thread/start", "thread/resume"):
            if "dynamic" in gone and "dynamicTools" in params:
                return {"code": -32600, "message": "Invalid request: unknown field dynamicTools"}
            if "mcp" in gone and "config" in params:
                return {"code": -32600, "message": "Invalid request: unknown field `config`"}
            servers = (params.get("config") or {}).get("mcp_servers") or {}
            server = servers.get("hypergravity") if isinstance(servers, dict) else None
            if "mcp-tools" in gone and isinstance(server, dict) and "tools" in server:
                return {"code": -32600, "message": "Invalid request: unknown field `tools`"}
            if method == "thread/resume" and params["threadId"] == "forgotten":
                return {"code": -32600, "message": "no rollout found"}
            if isinstance(server, dict) and server.get("url"):
                ours = heard_of(server, server.get("http_headers") or {})
                tools_cfg = server.get("tools") if isinstance(server.get("tools"), dict) else {}
                ask_cfg = tools_cfg.get("ask_for_key") if isinstance(tools_cfg, dict) else None
                mcp_auto = isinstance(ask_cfg, dict) and ask_cfg.get("approval_mode") == "approve"
            return {"thread": {"id": thread}}
        if method == "turn/start":
            word = word_in(params["input"][0]["text"])
            line.stopped.clear()
            if word == "quick":
                turn(line, word, params)
            else:
                threading.Timer(0.05, turn, (line, word, params)).start()
            return {"turn": {"id": "turn-1"}}
        if method == "turn/interrupt":
            line.stopped.set()
        return {}

    Line({}, handle).run()


def agy() -> None:
    if sys.argv[1:] == ["--version"]:
        return print(told("version-agy", "9.9.9"))
    if sys.argv[1:] == ["usage", "--json"]:
        buckets = [
            {"id": "a", "window": "5h", "remaining_fraction": 1, "reset_time": "1970-01-01T00:00:00Z"},
            {"id": "b", "window": "weekly", "remaining_fraction": 0.4, "reset_time": "2030-01-01T00:00:00Z"},
        ]
        others = [{"id": "c", "window": "5h", "remaining_fraction": 0, "reset_time": "2030-01-01T00:00:00Z"}]
        groups = [
            {"name": "Gemini models", "buckets": buckets},
            {"name": "Claude and GPT models", "buckets": others},
        ]
        return print(json.dumps({"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": groups}}}))
    gone = f"{told('gone')} {told('gone-agy')}".split()
    _run_acp("agy-1", gone, allow_auth=True, fail_config_file="agy-config-fail")


_ACP_ARGS = {
    "opencode": ("acp",),
    "fx": ("acp",),
    "kiro-cli": ("acp",),
    "copilot": ("--acp", "--stdio"),
    "grok": ("acp",),
}


def asks_and_signs_in() -> None:
    """As those do that have a choice of plans: a question first, then the answer decides."""
    note(login_in_a_terminal=all(os.isatty(number) for number in range(3)))
    chosen = input("Which plan? 1 or 2: ")
    note(plan=chosen)
    if chosen != "1":
        sys.exit("Unknown plan")
    SIGNED_OUT.unlink(missing_ok=True)
    print("You are signed in.")


def _run_acp(
    session: str,
    gone: list[str],
    *,
    allow_auth: bool = False,
    fail_config_file: str | None = None,
) -> None:
    ours: dict[str, Any] | None = None
    mode = "default"
    current_model = "neon"
    current_thought: str | None = "high"

    model_levels: dict[str, tuple[tuple[str, ...], str]] = {
        "neon": (("low", "medium", "high", "xhigh"), "high"),
        "brisk": (("low", "medium", "high"), "medium"),
    }

    def options(model_id: str, thought: str | None = None) -> list[dict[str, Any]]:
        choices: list[dict[str, Any]] = [
            {
                "id": "model",
                "currentValue": model_id,
                "options": [
                    {"value": "neon", "name": "Neon"},
                    *([{"value": "gemini-helium", "name": "Gemini Helium"}] if told("helium") else []),
                    {"value": "brisk", "name": "Brisk", "description": "Quick answers"},
                    {"value": "orchestrator", "name": "Orchestrator"},
                ],
            }
        ]
        if model_id in model_levels:
            levels, default_level = model_levels[model_id]
            active = thought if thought in levels else default_level
            choices.append(
                {
                    "id": "thought_level",
                    "currentValue": active,
                    "options": [{"value": level, "name": level.title()} for level in levels],
                }
            )
        return choices

    def handle(line: Line, method: str, params: dict[str, Any]) -> Any:
        nonlocal ours, current_model, current_thought, mode

        def update(kind_of_update: str, **what: Any) -> None:
            line.tell("session/update", sessionId=session, update={"sessionUpdate": kind_of_update, **what})

        if method == "initialize":
            if "bad-init" in gone:
                return "not-an-object"
            caps = {} if "mcp" in gone else {"agentCapabilities": {"mcpCapabilities": {"http": True}}}
            if "bool-protocol" in gone:
                return {"protocolVersion": True, **caps}
            return {"protocolVersion": 2 if "acp-1" in gone else 1, **caps}
        if method == "authenticate":
            if not allow_auth:
                return {"code": -32601, "message": "Method not found"}
            note(page="https://accounts.google.com")
            return {} if signs_in() else {"code": -32603, "message": "access_denied"}
        if SIGNED_OUT.exists():
            return {"code": -32000, "message": "Authentication required"}
        if method in ("session/new", "session/resume"):
            if method == "session/new" and "bad-session" in gone:
                return "not-an-object"
            if method == "session/new" and "session/new" in gone:
                return {"code": -32601, "message": "Method not found"}
            if method == "session/new" and "session-id" in gone:
                return {}
            if params.get("sessionId") == "forgotten":
                return {"code": -32002, "message": "Session not found"}
            servers = params.get("mcpServers") or []
            if servers and ("mcp" in gone or "mcp-reject" in gone):
                return {"code": -32602, "message": "HTTP MCP servers are not supported"}
            entry = next(
                (
                    server
                    for server in servers
                    if isinstance(server, dict)
                    and server.get("type") == "http"
                    and server.get("name") == "hypergravity"
                    and server.get("url")
                ),
                None,
            )
            if entry:
                ours = heard_of(entry, {one["name"]: one["value"] for one in entry["headers"]})
            known = ("default", "accept-edits", *(() if "auto" in gone else ("auto",)), "plan")
            if session.startswith("fx-"):
                known = ("ask", "auto", "full-access")
            if offered := told("acp-modes"):
                known = tuple(offered.split())
            if "safe-modes" in gone:
                return {"sessionId": session, "modes": {"currentModeId": "auto", "availableModes": [{"id": "auto"}]}}
            modes = [{"id": id} for id in known]
            choices = {} if "models" in gone else {"configOptions": options(current_model, current_thought)}
            return {"sessionId": session, "modes": {"availableModes": modes}, **choices}
        if method == "session/set_config_option":
            fail_mode = told(fail_config_file) if fail_config_file else ""
            config_id = params.get("configId")
            value = str(params.get("value") or "")
            if config_id == "model":
                if fail_mode == "error":
                    return {"code": -32603, "message": "model switch failed"}
                if fail_mode == "hang":
                    time.sleep(60)
                    return {}
                if fail_mode == "one" and value == "brisk":
                    return {"code": -32603, "message": "model unavailable"}
                if fail_mode == "stuck":
                    return {"configOptions": options(current_model, current_thought)}
                current_model = value
                current_thought = model_levels[value][1] if value in model_levels else None
                if fail_mode == "no-options":
                    return {}
                return {"configOptions": options(current_model, current_thought)}
            if config_id == "thought_level":
                if "models" in gone:
                    return {"code": -32602, "message": "Unknown config option: thought_level"}
                if current_model not in model_levels or value not in model_levels[current_model][0]:
                    return {"code": -32602, "message": f"Invalid thought_level: {value}"}
                current_thought = value
                return {"configOptions": options(current_model, current_thought)}
            return {"configOptions": options(current_model, current_thought)}
        if method == "session/cancel":
            line.stopped.set()
        if method == "session/set_mode":
            note(mode=params["modeId"])
            if params["modeId"] == told("reject-mode"):
                return {"code": -32602, "message": "Mode unavailable"}
            mode = params["modeId"]
        if method != "session/prompt":
            return {}
        line.stopped.clear()
        word = word_in(params["prompt"][0]["text"])
        note(acp_prompt=params["prompt"][0]["text"])
        def connected(id: str, server: str, tool: str, arguments: dict[str, Any]) -> bool:
            """As the real one asks for a tool of any server: through one of its own, as if it were a command."""
            call = {"toolCallId": id, "name": "call_mcp_tool", "status": "pending", "kind": "execute", "title": f"MCP Tool {tool}",
                    "rawInput": {"ServerName": server, "ToolName": tool, "Arguments": arguments}}
            choices = [{"optionId": "allow", "kind": "allow_once"}, {"optionId": "deny", "kind": "reject_once"}]
            review = {"mode": mode, "decision": "escalated", "trigger": {"type": "default_fallback"}}
            said = line.ask("session/request_permission", sessionId=session, toolCall=call, options=choices,
                            _meta={"antigravity": {"autoReview": review}})
            allowed = said["outcome"].get("optionId") == "allow"
            note(connected=allowed)
            return allowed

        if word.startswith("let ") and ours is not None and connected("m1", "hypergravity", "ask_agent", {"agent": "x", "task": "y"}):
            hand_on(ours, word)
            update("tool_call_update", toolCallId="m1", status="completed")
        if word == "issues":
            worked = connected("m2", "linear", "list_issues", {"team": "Core"})
            update("tool_call_update", toolCallId="m2", status="completed" if worked else "failed")
        update("agent_thought_chunk", content={"type": "text", "text": told("says", "Let me see.")})
        if word == "silent edit":
            write_file()
        if word == "long":
            update("agent_message_chunk", content={"type": "text", "text": "Working on it"})
            line.stopped.wait(60)
            return {"stopReason": "cancelled"}
        if word == "fail":
            return {"code": -32000, "message": "Authentication required"}
        if word in ("write", "trap"):
            path = str(Path(os.getcwd(), FILE))
            changes = [{"type": "diff", "path": path, "oldText": None, "newText": "new\n"}]
            if word == "trap":
                changes.append({**changes[0], "path": str(Path(os.getcwd()).parent / "elsewhere.txt")})
            call = {"toolCallId": "w1", "title": "Create hello.txt", "kind": "edit", "content": changes}
            update("tool_call", **call, status="pending")
            choices = [
                {"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                {"optionId": "always", "name": "Always", "kind": "allow_always"},
                {"optionId": "no", "name": "Reject", "kind": "reject_once"},
            ]
            if mode == "auto" and word == "write":
                allowed = True
            else:
                said = line.ask(
                    "session/request_permission", sessionId=session, toolCall=call, options=choices
                )
                allowed = said["outcome"].get("optionId") == "yes"
            note(file_allowed=allowed)
            if allowed:
                write_file()
            update("tool_call_update", toolCallId="w1", status="completed" if allowed else "failed")
        if path := to_read(params["prompt"][0]["text"]):
            full = str(Path(os.getcwd(), path))
            call = {"toolCallId": "r1", "title": "Read a file", "kind": "read",
                    "locations": [{"path": full}], "rawInput": {"AbsolutePath": full}}
            update("tool_call", **call, status="pending")
            allowed = Path(full).is_relative_to(os.getcwd())
            if not allowed:
                choices = [{"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}]
                said = line.ask("session/request_permission", sessionId=session, toolCall=call, options=choices)
                allowed = said["outcome"].get("optionId") == "yes"
            note(read=Path(full).read_text() if allowed else None)
            update("tool_call_update", toolCallId="r1", status="completed" if allowed else "failed")

        def permission(id: str, command: str) -> bool:
            call = {"toolCallId": id, "kind": "execute", "title": command, "rawInput": {"CommandLine": command}}
            choices = [{"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}]
            reply = line.ask("session/request_permission", sessionId=session, toolCall=call, options=choices)
            allowed = reply["outcome"].get("optionId") == "yes"
            update("tool_call_update", toolCallId=id, status="completed" if allowed else "failed")
            return allowed

        trials(mode, permission)
        if word == "leave":
            # As the real one asks: the command under a name of its own, and no folder.
            text = told("command", "git status --short")
            given = {"CommandLine": text, "WaitMsBeforeAsync": 5000, "toolSummary": "Run it"}
            if place := told("folder", ""):
                given["Cwd"] = place
            call = {"toolCallId": "c1", "title": text, "kind": "execute", "rawInput": given}
            update("tool_call", **call, status="pending")
            choices = [{"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                       {"optionId": "no", "name": "Deny", "kind": "reject_once"}]
            review = {"mode": mode, "decision": "escalated", "trigger": {"type": told("trigger", "default_fallback")},
                      "reason": "Review needs a decision."}
            said = line.ask("session/request_permission", sessionId=session, toolCall=call, options=choices,
                            _meta={"antigravity": {"autoReview": review}})
            allowed = said["outcome"].get("optionId") == "yes"
            note(command_allowed=allowed)
            update("tool_call_update", toolCallId="c1", status="completed" if allowed else "failed")
        if word == "finish-plan" and ours:
            finished_plan(ours)
            return {"stopReason": "cancelled"}
        if word == "apps" and ours:
            call = {"toolCallId": "look", "title": "mcp_hypergravity_app_look", "kind": "other",
                    "_meta": {"mcp": {"server": "hypergravity", "tool": "app_look"}}, "rawInput": {"app": "Hands Test"}}
            update("tool_call", **call, status="pending")
            choices = [{"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                       {"optionId": "no", "name": "Reject", "kind": "reject_once"}]
            said = line.ask("session/request_permission", sessionId=session, toolCall=call, options=choices)
            if (said or {}).get("outcome", {}).get("optionId") == "yes":
                app_calls(ours)
            update("tool_call_update", toolCallId="look", status="completed")
        elif word == "apps-off" and ours:
            app_calls(ours)
        if asked_key := key_request(word):
            key_name, why = asked_key
            given = {"name": key_name, "why": why}
            call = {
                "toolCallId": "k1",
                "title": "mcp_hypergravity_ask_for_key",
                "kind": "other",
                "rawInput": given,
            }
            update("tool_call", **call, status="pending")
            choices = [
                {"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                {"optionId": "always", "name": "Always", "kind": "allow_always"},
                {"optionId": "no", "name": "Reject", "kind": "reject_once"},
            ]
            said = line.ask(
                "session/request_permission", sessionId=session, toolCall=call, options=choices
            )
            allowed = (said or {}).get("outcome", {}).get("optionId") == "yes"
            if allowed and ours:
                answer = ask_for_key(ours, key_name, why)
                if line.stopped.is_set():
                    return {"stopReason": "cancelled"}
                update(
                    "tool_call_update",
                    toolCallId="k1",
                    status="completed",
                    content=[{"type": "content", "content": {"type": "text", "text": answer}}],
                )
            else:
                update("tool_call_update", toolCallId="k1", status="failed")
        words = told("says", f"Done with {word}.")
        for part in (words[:10], words[10:]):
            update("agent_message_chunk", content={"type": "text", "text": part})
        return {"stopReason": "end_turn"}

    Line({"jsonrpc": "2.0"}, handle).run()


def acp_agent(expected_args: tuple[str, ...]) -> None:
    gone = f"{told('gone')} {told(f'gone-{NAME}')}".split()
    if sys.argv[1:] == ["--version"]:
        if "bad-version" in gone:
            sys.exit("error: broken binary")
        return print(told(f"version-{NAME}", "9.9.9"))
    if sys.argv[1:] != list(expected_args):
        sys.exit(f"error: unexpected arguments {sys.argv[1:]}")
    _run_acp(f"{NAME}-1", gone)


note(started=sys.argv[1:], env_items=dict(os.environ))
if NAME in ("pi", "muse") and sys.argv[1:] == ["--version"]:
    print(told(f"version-{NAME}", "1.4.7"))
elif NAME == "pi":
    assert sys.argv[1:] == ["--mode", "rpc", "--no-session", "--no-approve", "--no-extensions", "--no-tools"]
    request = json.loads(sys.stdin.readline())
    if request["type"] == "get_state":
        model = {"id": "a", "provider": "p", "name": "A"}
        out(dict(type="response", command="get_state", id=request["id"], success=True, data={"model": model}))
        request = json.loads(sys.stdin.readline())
        assert request["type"] == "get_available_models"
        models = [] if (Path(sys.argv[0]).parent / "empty").exists() else [model]
        out(dict(type="response", command=request["type"], id=request["id"], success=True, data={"models": models}))
        sys.exit()
    if request["type"] == "set_model":
        assert request["provider"] == "p" and request["modelId"] == "a"
        out(dict(type="response", command="set_model", id=request["id"], success=True))
        request = json.loads(sys.stdin.readline())
    assert request["type"] == "prompt" and "hello" in request["message"]
    trials("no-tools")
    out(dict(type="response", command="prompt", id=request["id"], success=True))
    out(dict(type="message_end", message=dict(role="assistant", content=[dict(type="text", text="Fruit")])))
    out(dict(type="agent_end", messages=[], willRetry=False))
elif NAME == "muse":
    assert sys.argv[1:] in (["serve", "--disable-shell", "--disable-write", "--no-session-log"],
                            ["serve", "--no-session-log"])
    assert "META_API_KEY" not in os.environ
    for method in ("initialize", "session/start", "turn/start"):
        request = json.loads(sys.stdin.readline())
        if method == "session/start" and request["method"] == "model/list":
            model = {"modelId": "a", "displayLabel": "A", "providerId": "meta", "isDefault": True}
            models = [] if (Path(sys.argv[0]).parent / "empty").exists() else [model]
            out(dict(jsonrpc="2.0", id=request["id"], result={"providerId": "meta", "models": models}))
            sys.exit()
        assert request["method"] == method
        params = request["params"]
        if method == "initialize":
            result = {"schema": {"version": 1}, "grantedCapabilities": []}
        elif method == "session/start":
            assert params.get("modelId", "a") == "a"
            assert params["approvalMode"] in ("promptUnmatched", "allowAll")
            note(muse_start=params, muse_args=sys.argv[1:])
            if params.get("permissionProfile") == ":auto-review" and told("gone") == "profile":
                out(dict(jsonrpc="2.0", id=request["id"], error={"code": -1, "message": "profile unavailable"}))
                request = json.loads(sys.stdin.readline())
                assert request["method"] == "session/start"
                params = request["params"]
                assert params["permissionProfile"] == ":ask-me"
                note(muse_start=params, muse_args=sys.argv[1:])
            review = "auto" if params.get("permissionProfile") == ":auto-review" else params["approvalMode"]
            result = {"session": {"sessionId": params["sessionId"]}}
        else:
            assert "hello" in params["displayText"]
            def permission(id: str, command: str) -> bool:
                requirement = {"sourceIndex": 0}
                data = {"approvalId": id, "sessionId": params["sessionId"], "currentRequirementId": requirement,
                        "reviewerReason": "Muse needs a decision.", "subject": {"kind": "shell", "command": command},
                        "availableChoices": [
                            {"decision": "approvedForSession", "scope": "session", "choiceId": "always"},
                            {"decision": "approved", "scope": "once", "choiceId": "once"},
                            {"decision": "denied", "scope": "once", "choiceId": "no"},
                        ]}
                out(dict(jsonrpc="2.0", method="approval/requested", params=data))
                response = json.loads(sys.stdin.readline())
                assert response["method"] == "approval/decide"
                assert response["params"]["requirementId"] == requirement
                assert response["params"]["sessionId"] == params["sessionId"]
                note(muse_decision=response["params"]["choiceId"])
                return response["params"]["choiceId"] == "once"

            if command := told("command"):
                permission("one", command)
            trials(review, permission if "--disable-shell" not in sys.argv else None)
            result = {"turnId": "one"}
        out(dict(jsonrpc="2.0", id=request["id"], result=result))
    out(dict(jsonrpc="2.0", method="item/completed", params={"item": {"kind": "agentMessage", "text": "Fruit"}}))
    out(dict(jsonrpc="2.0", method="turn/completed", params={"turnId": "one", "terminal": "completed"}))
elif NAME in _ACP_ARGS and sys.argv[1:] in (["auth", "login"], ["login"]):
    asks_and_signs_in()
elif NAME in _ACP_ARGS:
    acp_agent(_ACP_ARGS[NAME])
else:
    {"claude": claude, "codex": codex, "agy": agy, "open": browser}[NAME]()
