"""One small table with the limits of every plan, the same rows as `shared/Models/Workers.swift: PlanLimits`."""
from __future__ import annotations

import argparse
import json
import textwrap
from datetime import datetime, timedelta
from typing import Any

from .. import i18n
from .commands import DONE, Desk, all_agents, uses_24_hour_clock
from .mac import HygProblem

# Numbers older than this say from when they are.
_FRESH_FOR = 15 * 60
_PLAN_AGENTS = frozenset({"claude", "codex", "antigravity"})


def _rank(name: str) -> int:
    lower = name.lower()
    if name == "Week":
        return 6
    for rank, parts in ((5, ("month",)), (4, ("seven day", "week")), (3, ("day",)), (2, ("hour",)), (1, ("minute",))):
        if any(part in lower for part in parts):
            return rank
    return 0


def _span(usage: dict[str, Any], now: float) -> dict[str, Any]:
    used, resets = usage.get("used") or 0, usage.get("resets_at")
    if resets and resets <= now:
        return {"name": usage["name"], "state": "started_over", "used": None, "resets_at": None}
    # Only a full one says "Used up", so 99.6 percent stays 99.
    state = "used_up" if used >= 1 else "used"
    percent = 100 if used >= 1 else min(99, max(0, int(used * 100 + 0.5)))
    return {"name": usage["name"], "state": state, "used": percent, "resets_at": resets}


def _empty(state: str, resets: float | None = None) -> dict[str, Any]:
    return {"name": "Week", "state": state, "used": 100 if state == "used_up" else None, "resets_at": resets}


def rows(agents: list[dict[str, Any]], workers: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    """One for each account with a plan that is signed in, in the order given."""
    entries = {entry["id"]: entry for entry in workers}
    found = []
    for agent in agents:
        if agent.get("kind", "builtin") not in ("builtin", "account") or agent["id"] in ("local", "phone"):
            continue
        entry = entries.get(agent["id"]) or {}
        usage = agent.get("usage") or entry.get("usage") or []
        if agent["state"] != "ready" and not (agent["state"] == "checking" and usage):
            continue
        outlook = entry.get("outlook")
        base = agent.get("parent_id") or agent["id"]
        if not (usage or agent.get("plan") or outlook or base in _PLAN_AGENTS):
            continue
        outlook = outlook or {}
        seen = outlook.get("seen_at") or 0
        stopped = outlook.get("used_up_until")
        stopped = stopped if stopped and stopped > now else None
        spans = [_span(one, now) for one in usage]
        if not spans:
            if stopped:
                spans = [_empty("used_up", stopped)]
            else:
                # Numbers were read once, and the helper drops those whose time has passed.
                spans = [_empty("started_over" if seen > 0 else "no_numbers")]
        main = max(spans, key=lambda span: _rank(span["name"]))
        others = [span for span in spans if span is not main]
        counts = any(span["used"] is not None for span in spans)
        out, ends = outlook.get("runs_out_at"), outlook.get("resets_at")
        label = agent.get("label")
        name = agent["name"]
        found.append({
            "id": agent["id"],
            "name": name if not label or name.endswith(f", {label}") else f"{name}, {label}",
            "main": main,
            "others": others,
            "as_of": seen if counts and seen > 0 and now - seen > _FRESH_FOR else None,
            "lasts_until": out if not stopped and main["state"] != "used_up" and out and ends and now < out < ends else None,
        })
    return found


def moment(timestamp: float, now: float, military: bool, form: str = "column") -> str:
    at, today = datetime.fromtimestamp(timestamp), datetime.fromtimestamp(now).date()
    clock = i18n.clock(at, military)
    if at.date() == today:
        if form == "sentence":
            return i18n.t("hyg.limits.today_at", "today at {time}", time=clock) # words: draft
        if form == "since":
            return i18n.t("hyg.limits.today_since", "today, {time}", time=clock) # words: draft
        return i18n.t("hyg.limits.today", "Today, {time}", time=clock) # words: draft
    if at.date() == today + timedelta(days=1):
        if form != "column":
            return i18n.t("hyg.limits.tomorrow_at", "tomorrow at {time}", time=clock) # words: draft
        return i18n.t("hyg.limits.tomorrow", "Tomorrow, {time}", time=clock) # words: draft
    day = at.strftime("%a") if i18n.CURRENT_LOCALE.get() == "en" else i18n.date(at, True)
    return f"{day}, {i18n.date(at, False)}, {clock}"


def _title(name: str) -> str:
    words = name.split()
    if name == "Week":
        return i18n.t("hyg.limits.week", "Week") # words: draft
    if len(words) > 2 and words[:2] == ["seven", "day"]:
        model = " ".join(word.capitalize() for word in words[2:])
        return i18n.t("hyg.limits.week_of", "Week, {model}", model=model) # words: draft
    return name


def _value(span: dict[str, Any]) -> str:
    match span["state"]:
        case "used":
            return f"{span['used']}%"
        case "used_up":
            return i18n.t("hyg.limits.used_up", "Used up") # words: draft
        case "started_over":
            return i18n.t("hyg.limits.started_over", "Started over") # words: draft
    return i18n.t("hyg.limits.no_numbers", "No numbers") # words: draft


def column(span: dict[str, Any]) -> str:
    if span["name"] == "Week" or span["state"] == "no_numbers":
        return _value(span)
    return f"{_title(span['name'])}: {_value(span)}"


def _line(span: dict[str, Any], now: float, military: bool) -> str:
    match span["state"]:
        case "used":
            value = i18n.t("hyg.limits.used", "{percent}% used", percent=span["used"]) # words: draft
        case "used_up":
            value = i18n.t("hyg.limits.used_up_in_line", "used up") # words: draft
        case _:
            value = i18n.t("hyg.limits.unchecked", "started over, not checked again yet") # words: draft
    line = f"{_title(span['name'])}: {value}"
    if span["resets_at"]:
        line = i18n.t("hyg.limits.resets_after", "{line}, resets {moment}", line=line, moment=moment(span["resets_at"], now, military, "sentence")) # words: draft
    return line


def notes(row: dict[str, Any], now: float, military: bool) -> list[str]:
    lines = []
    if row["main"]["state"] == "started_over":
        lines.append(i18n.t("hyg.limits.not_checked", "Not checked again yet")) # words: draft
    lines += [_line(span, now, military) for span in row["others"]]
    if row["lasts_until"]:
        lines.append(i18n.t("hyg.limits.lasts", "At this pace it lasts until {moment}", moment=moment(row["lasts_until"], now, military, "sentence"))) # words: draft
    if row["as_of"]:
        lines.append(i18n.t("hyg.limits.as_of", "Numbers from {moment}", moment=moment(row["as_of"], now, military, "since"))) # words: draft
    return lines


def table(found: list[dict[str, Any]], now: float, military: bool, width: int = 78) -> list[tuple[str, str]]:
    """Lines with what they are: `head`, `row`, `full` for one that is used up, or `note`."""
    used = i18n.t("hyg.limits.used_this_week", "Used this week") # words: draft
    resets = i18n.t("hyg.limits.resets", "Resets") # words: draft
    values = [column(row["main"]) for row in found]
    times = [moment(row["main"]["resets_at"], now, military) if row["main"]["resets_at"] else "" for row in found]
    second = max(map(len, [used, *values]))
    third = max(map(len, [resets, *times]))
    first = max(8, min(max(len(row["name"]) for row in found), width - second - third - 4))
    lines = [("head", f"{'':<{first}}  {used:>{second}}  {resets}".rstrip())]
    for row, value, time in zip(found, values, times, strict=True):
        name = textwrap.shorten(row["name"], first, placeholder="…") if len(row["name"]) > first else row["name"]
        kind = "full" if row["main"]["state"] == "used_up" else "row"
        lines.append((kind, f"{name:<{first}}  {value:>{second}}  {time}".rstrip()))
        for note in notes(row, now, military):
            lines += [("note", part) for part in textwrap.wrap(note, width, initial_indent="  ", subsequent_indent="    ")]
    return lines


async def limits(desk: Desk) -> int:
    screen = desk.screen
    screen.status(i18n.t("hyg.commands.agents", "Checking agents"))
    agents = await all_agents(desk.mac)
    try:
        workers = (await desk.mac.get("/api/workers")).get("agents") or []
    except HygProblem:
        workers = []  # An older helper: the table shows what the agents say.
    screen.status(None)
    now = datetime.now().timestamp()
    found = rows(agents, workers, now)
    if desk.args.json:
        screen.tell(json.dumps({"limits": found}))
        return DONE
    if not found:
        screen.tell(i18n.t("hyg.limits.none", "No signed-in agent has a plan. See hyg agents.")) # words: draft
        return DONE
    for kind, text in table(found, now, uses_24_hour_clock(), min(78, screen.width)):
        screen.tell(screen.bad(text) if kind == "full" else screen.dim(text) if kind in ("note", "head") else text)
    return DONE


def add_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true")
