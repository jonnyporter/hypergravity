"""Work in Mac apps from a terminal. No window pictures are requested here."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from .. import i18n
from ..computer.tools import COMPUTER_TOOLS
from ..computer.words import GO_ON
from .mac import HygProblem
from .words import plain

if TYPE_CHECKING:
    from .commands import Desk

# words: draft
HELP = """  hyg computer           check Mac permissions, --ask accessibility or screen
                         --apps [NAME] lists apps and their IDs
                         --all --on or --all --off for this whole Mac
                         --asks each, serious or never sets when agents ask
  hyg computer SESSION   show steps, work list and questions, --last N
                         --on or --off for this session
                         --allow APP_ID [--project] or --revoke WHAT
                         --answer ID DECISION or --go-on ID"""
if sys.platform != "darwin":  # `here` only knows "this Mac" and "your Mac".
    HELP = HELP.replace("check Mac permissions", "check permissions").replace("this whole Mac", "this whole computer")

_KEYS = {"approve": "y", "approve_session": "s", "approve_always": "p", "reject": "n"}
_ASKS = {
    "each": "Asks for each app and before serious steps",  # words: draft
    "serious": "Asks only before serious steps",  # words: draft
    "never": "Never asks",  # words: draft
}
_KINDS = {"app", "site", "typing", "files", "clipboard", "script", "step"}
_BAD_ANSWER = "This session has no such question or choice. Check hyg computer SESSION."  # words: draft


def add_parser(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--on", action="store_true")
    group.add_argument("--off", action="store_true")
    group.add_argument("--apps", nargs="?", const="")
    group.add_argument("--ask", choices=("accessibility", "screen"))
    group.add_argument("--asks", choices=("each", "serious", "never"))
    group.add_argument("--allow")
    group.add_argument("--revoke")
    group.add_argument("--answer", nargs=2)
    group.add_argument("--go-on")
    group.add_argument("--last", type=int)
    parser.add_argument("--project", action="store_true")
    parser.add_argument("--all", action="store_true")


def _line(value: Any) -> str:
    return plain(str(value or ""), strict=True).replace("\n", r"\n").replace("\t", r"\t")


def _state(is_on: Any) -> str:
    return i18n.t("hyg.computer.on", "On") if is_on else i18n.t("hyg.computer.off", "Off")  # words: draft


def _path(value: str) -> str:
    if not value.strip() or value in (".", ".."):
        raise HygProblem(i18n.t("hyg.computer.name", "Specify a name or ID."))  # words: draft
    return quote(value, safe="")


def step(data: dict[str, Any]) -> str:
    app = (data.get("app") or {}).get("name")
    return "  ".join(_line(item) for item in (data.get("n"), app, data.get("line"), data.get("why")) if item)


def work_list(data: dict[str, Any]) -> str:
    lines = [_line(data.get("words"))]
    for number, item in enumerate(data.get("items") or [], 1):
        detail = "  ".join(_line(item.get(key)) for key in ("state", "text", "note") if item.get(key))
        lines.append(f"  {number}  {detail}")
    return "\n".join(lines).strip()


def question(approval: dict[str, Any]) -> tuple[str, dict[str, str]]:
    """The whole proposal and only the choices this question offers."""
    try:
        body = json.loads(approval.get("arguments_json") or "{}")
    except (ValueError, TypeError):
        body = {}
    if not isinstance(body, dict) or body.get("kind") not in _KINDS:
        return _line(approval.get("summary")), {}
    lines = [_line(body.get("title") or approval.get("summary")), _line(body.get("text"))]
    for app in body.get("apps") or [body.get("app")]:
        if app:
            lines.append(f"  {_line(app.get('name'))}  {_line(app.get('id'))}")
    for key in ("site", "address", "window", "file"):
        if body.get(key):
            lines.append(f"  {key}  {_line(body[key])}")
    for field in body.get("fields") or []:
        length = f"  ({field['length']})" if field.get("length") else ""
        lines.append(f"  {_line(field.get('name'))}  {_line(field.get('value'))}{_line(length)}")
    for key in ("script", "writes"):
        if body.get(key):
            lines.append(key)
            lines.extend("  | " + _line(line) for line in body[key].split("\n"))
    if body.get("read"):
        lines.append(_line(body["read"]))
    for item in body.get("read_texts") or []:
        lines.append(f"  | {_line(item.get('source'))}  {_line(item.get('text'))}")
    choices = {
        item["decision"]: _line(item["words"]) for item in body.get("choices") or []
        if item.get("decision") in _KEYS and item.get("words")
    }
    return "\n".join(filter(None, lines)), choices if "reject" in choices else {}


def keys(choices: dict[str, str]) -> dict[str, str]:
    return {_KEYS[decision]: label for decision, label in choices.items()}


def decision(key: str) -> str:
    return next(name for name, letter in _KEYS.items() if letter == key)


def is_continue(item: dict[str, Any]) -> bool:
    options = item.get("options") or []
    if item.get("allow_custom") is not False or len(options) != 1:
        return False
    if item.get("purpose") is None:
        return options == [GO_ON]
    return item["purpose"] == "computer_continue"


def _pending(detail: dict[str, Any]) -> dict[str, tuple[str, dict[str, str]]]:
    found = {
        item["id"]: question(item) for item in detail.get("pending_approvals") or []
        if item.get("tool_name") in COMPUTER_TOOLS
    }
    calls = {
        call["id"] for message in detail.get("messages") or [] for call in message.get("tool_calls") or []
        if call.get("name") in COMPUTER_TOOLS
    }
    for item in detail.get("pending_questions") or []:
        options = item.get("options") or []
        if item.get("tool_call_id") in calls and is_continue(item):
            found[item["id"]] = (_line(item["question"]), {"go-on": options[0]})
    return found


async def computer(desk: Desk) -> int:
    args, mac, tell = desk.args, desk.mac, desk.screen.tell
    if args.project and not args.allow:
        raise HygProblem(i18n.t("hyg.computer.project", "Use --project with --allow APP_ID."))  # words: draft
    if args.last is not None and not 0 <= args.last <= 2000:
        raise HygProblem(i18n.t("hyg.computer.last", "Use --last with a number from 0 to 2000."))  # words: draft
    if args.session and (args.apps is not None or args.ask or args.asks):
        raise HygProblem(i18n.t("hyg.computer.session", "Use --apps, --ask or --asks without a session."))  # words: draft
    if args.all and (args.session or not (args.on or args.off)):
        raise HygProblem(i18n.t("hyg.computer.all", "Use --all with --on or --off, without a session."))  # words: draft
    if args.apps is not None:
        data = await mac.get("/api/computer/apps", params={"search": args.apps})
        for app in data.get("apps") or []:
            running = "  running" if app.get("is_running") else ""  # words: draft
            tell(f"{_line(app['id'])}  {_line(app['name'])}{running}")
        if not data.get("apps"):
            tell("No matching apps.")  # words: draft
        return 0
    specific = args.session or ((args.on or args.off) and not args.all) or args.answer or any(
        item is not None for item in (args.allow, args.revoke, args.last, args.go_on)
    )
    if not specific:
        if args.all:
            data = await mac.patch("/api/computer", {"is_on": args.on})
        elif args.asks:
            data = await mac.patch("/api/computer", {"asks": args.asks})
        elif args.ask:
            data = await mac.post("/api/computer/permissions", {"ask": args.ask})
        else:
            data = await mac.get("/api/computer")
        tell(_line(data.get("text")) or (_state(data.get("is_on", True)) if data.get("is_there") else i18n.t("hyg.computer.unavailable", "Unavailable")))  # words: draft
        if data.get("is_on") and data.get("asks") in _ASKS:
            tell(_ASKS[data["asks"]])
        for entry in data.get("permissions") or []:
            state = i18n.t("hyg.computer.allowed", "allowed") if entry.get("is_given") else i18n.t("hyg.computer.needed", "needed") if entry.get("is_needed") else i18n.t("hyg.computer.optional", "optional")  # words: draft
            tell(f"{_line(entry.get('title') or entry['name'])}  {state}")
            if not entry.get("is_given") and entry.get("text"):
                tell(_line(entry["text"]))
        return 0

    sid = _path((await desk.session())["id"])
    path = f"/api/sessions/{sid}/computer"
    pending: dict[str, tuple[str, dict[str, str]]] = {}
    if args.on or args.off:
        data = await mac.patch(path, {"is_on": args.on})
    elif args.allow is not None:
        until = "project" if args.project else "session"
        data = await mac.call("PUT", f"/api/sessions/{sid}/computer/allowed/{_path(args.allow)}", json={"until": until})
    elif args.revoke is not None:
        data = await mac.delete(f"/api/sessions/{sid}/computer/allowed/{_path(args.revoke)}")
    else:
        pending = _pending(await mac.get(f"/api/sessions/{sid}"))
        if args.answer or args.go_on is not None:
            which, answer = args.answer or (args.go_on, "go-on")
            options = pending.get(which, ("", {}))[1]
            if answer not in options or (answer == "go-on") != (args.go_on is not None):
                raise HygProblem(i18n.t("hyg.computer.bad_answer", _BAD_ANSWER))
            if args.answer:
                await mac.post(f"/api/approvals/{_path(which)}", {"decision": answer})
            else:
                await mac.post(f"/api/questions/{_path(which)}", {"answer": options[answer]})
            tell(_line(options[answer]))
            return 0
        data = await mac.get(path, params={"last": args.last if args.last is not None else 200})

    tell(f"{sid}  {_state(data.get('is_on'))}")
    if data.get("is_there") is False:
        tell(i18n.t("hyg.computer.unavailable_here", "Work in apps is unavailable on this computer."))  # words: draft
    if data.get("now"):
        tell(_line(data["now"]))
    for grant in data.get("allowed") or []:
        tell(f"{_line(grant.get('line'))}  ({_line(grant.get('until'))})  --revoke {shlex.quote(_line(grant['what']))}")
    for item in data.get("steps") or []:
        tell(step(item))
    if data.get("work_list"):
        tell(work_list(data["work_list"]))
    for which, (text, options) in pending.items():
        tell(text)
        for answer, label in options.items():
            flag = f"--go-on {_line(which)}" if answer == "go-on" else f"--answer {_line(which)} {answer}"
            tell(f"  {_line(label)}  {flag}")
    return 0
