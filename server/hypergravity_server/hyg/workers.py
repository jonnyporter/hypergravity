"""`hyg workers`, `hyg race`, `hyg split`, and `hyg land --group`."""

from __future__ import annotations

import argparse
import json
import math
import unicodedata
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .. import i18n
from . import limits, words as hyg_words
from .commands import (
    DONE,
    FAILED,
    MODES,
    Desk,
    reviews,
    agent_choice,
    in_folder,
    resolve_agent_id,
    short_id,
)
from .mac import HygProblem
from .screen import Screen
from .words import count, one_line, plain, span

_OLD_HELPER = "Update Hypergravity on your Mac to use this command."
_MAX_DAYS = 365
_MIN_RACE_AGENTS = 2
_MAX_RACE_AGENTS = 3


def add_parsers(add: Callable[..., argparse.ArgumentParser]) -> None:
    usage_parser = add("usage", usage)
    usage_parser.add_argument("--by", choices=("model", "day"), default="day")
    usage_parser.add_argument("--days", type=int)
    usage_parser.add_argument("--project")
    usage_parser.add_argument("--json", action="store_true")
    usage_parser.set_defaults(hand_over=None)

    workers_parser = add("workers", workers)
    workers_parser.add_argument("--project")
    workers_parser.add_argument("--days", type=int, default=None)
    workers_parser.add_argument("--hand-over", dest="hand_over", choices=("on", "off"))
    workers_parser.add_argument("--json", action="store_true")

    race_parser = add("race", race)
    race_parser.add_argument("words", nargs="*")
    race_parser.add_argument("-a", "--agent", action="append", dest="agents", type=agent_choice)
    race_parser.add_argument("-m", "--model", action="append", dest="models")
    race_parser.add_argument("--mode", choices=list(MODES))
    race_parser.add_argument("--effort")
    race_parser.add_argument("--json", action="store_true")

    split_parser = add("split", split)
    split_parser.add_argument("target", nargs="*")
    split_parser.add_argument("--start", action="store_true")
    split_parser.add_argument("--title")
    split_parser.add_argument("--target", dest="branch_target")
    split_parser.add_argument("--mode", choices=list(MODES))
    split_parser.add_argument("--json", action="store_true")


def _valid_id(raw: str) -> bool:
    return (
        bool(raw)
        and raw == raw.strip()
        and raw not in (".", "..")
        and not any(ch.isspace() or ch in ("/", "\\", "\0") for ch in raw)
        and not any(unicodedata.category(ch) == "Cc" for ch in raw)
    )


def _check_id(raw: str, error: str) -> str:
    cleaned = raw.strip()
    if not _valid_id(cleaned):
        raise HygProblem(error)
    return cleaned


def _check_go_clean_args(args: argparse.Namespace) -> None:
    if not getattr(args, "clean", False):
        return
    words_list = list(getattr(args, "words", None) or ())
    if (
        words_list
        or getattr(args, "model", None) is not None
        or getattr(args, "mode", None) is not None
        or getattr(args, "effort", None) is not None
        or getattr(args, "edits", False)
        or getattr(args, "copy", False)
    ):
        raise HygProblem(hyg_words.GO_CLEAN_EXTRA_ARGS)


def _check_land_args(args: argparse.Namespace) -> None:
    if not getattr(args, "group", False):
        return
    if getattr(args, "message", None) is not None:
        raise HygProblem(hyg_words.GROUP_LAND_NO_MESSAGE)
    session_parts = list(getattr(args, "session", None) or ())
    if len(session_parts) > 1:
        raise HygProblem(hyg_words.GROUP_LAND_USAGE)
    if len(session_parts) == 1:
        _check_id(session_parts[0], hyg_words.SPLIT_BAD_ID)


def check_args(name: str, args: argparse.Namespace) -> None:
    """Rejects bad flags or arguments before reaching or starting the helper."""
    if name == "go":
        _check_go_clean_args(args)
        return
    if name == "land":
        _check_land_args(args)
        return
    if name == "workers":
        if args.days is not None and not (1 <= args.days <= _MAX_DAYS):
            raise HygProblem(hyg_words.WORKERS_DAYS_INVALID)
        if args.hand_over is not None and (args.project is not None or args.days is not None):
            raise HygProblem(hyg_words.WORKERS_FLAGS_WITH_HANDOVER)
        return
    if name == "race":
        _check_race_args(args)
        return
    if name == "split":
        if args.start:
            if args.title is not None or args.branch_target is not None or args.mode is not None:
                raise HygProblem(hyg_words.SPLIT_START_FLAGS)
            if len(args.target) > 1:
                raise HygProblem(hyg_words.SPLIT_USAGE)
            if len(args.target) == 1:
                _check_id(args.target[0], hyg_words.SPLIT_BAD_ID)
        return


def _has_race_create_flags(args: argparse.Namespace) -> bool:
    return bool(
        args.agents
        or args.models
        or args.mode is not None
        or args.effort is not None
    )


def _check_race_args(args: argparse.Namespace) -> None:
    words_list = list(args.words or ())
    if args.agents:
        if not (_MIN_RACE_AGENTS <= len(args.agents) <= _MAX_RACE_AGENTS):
            raise HygProblem(hyg_words.RACE_AGENTS_COUNT)
        if args.models and len(args.models) != len(args.agents):
            raise HygProblem(hyg_words.RACE_MODELS_COUNT)
        if not " ".join(words_list).strip():
            raise HygProblem(hyg_words.RACE_PROMPT_REQUIRED)
        return
    if not words_list:
        raise HygProblem(hyg_words.RACE_USAGE)
    head = words_list[0]
    if head == "keep":
        if _has_race_create_flags(args):
            raise HygProblem(hyg_words.RACE_ACTION_FLAGS)
        if len(words_list) > 3:
            raise HygProblem(hyg_words.RACE_KEEP_USAGE)
        if len(words_list) >= 2:
            _check_id(words_list[1], hyg_words.RACE_BAD_ID)
        return
    if head == "remove-loser":
        if _has_race_create_flags(args):
            raise HygProblem(hyg_words.RACE_ACTION_FLAGS)
        if len(words_list) > 3:
            raise HygProblem(hyg_words.RACE_REMOVE_USAGE)
        if len(words_list) >= 2:
            _check_id(words_list[1], hyg_words.RACE_BAD_ID)
        return
    if _has_race_create_flags(args):
        raise HygProblem(hyg_words.RACE_AGENTS_COUNT)
    if len(words_list) == 1:
        _check_id(words_list[0], hyg_words.RACE_BAD_ID)
        return
    raise HygProblem(hyg_words.RACE_USAGE)


async def _request(call: Awaitable[Any]) -> Any:
    try:
        return await call
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            raise HygProblem(hyg_words.UPDATE_FOR_WORKERS) from exc
        raise


def _json(desk: Desk, value: Any) -> None:
    desk.screen.tell(json.dumps(value, ensure_ascii=False))


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _format_count_short(value: int) -> str:
    if value >= 1_000_000:
        return i18n.number(value / 1_000_000, ".1f").removesuffix(".0").removesuffix(",0") + "M"
    if value >= 1_000:
        return f"{value / 1_000:.0f}K"
    return i18n.number(value)


def _format_usd(value: float) -> str:
    if value == 0:
        return "$0"
    if value < 0.01:
        return "$" + i18n.number(value, ".4f")
    return "$" + i18n.number(value, ".2f")


def _format_reset_time(raw: Any) -> str:
    if raw is None:
        return ""
    from ..work_details import clock

    if _is_num(raw):
        from datetime import UTC, datetime

        try:
            iso = datetime.fromtimestamp(float(raw), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OSError, OverflowError, ValueError):
            return ""
        return clock(iso) or ""
    if isinstance(raw, str) and raw:
        return clock(raw) or ""
    return ""


def _resolve_project_arg(raw: str | None) -> str | None:
    if not raw:
        return None
    path = Path(raw).expanduser()
    return str(path.resolve()) if not path.is_absolute() else str(path)


def _agent_label(agent: dict[str, Any]) -> str:
    return plain(str(agent.get("name") or agent.get("id") or "Agent"), strict=True)


def _usage_parts(agent: dict[str, Any]) -> list[str]:
    parts: list[str] = []
    raw_usage = agent.get("usage")
    entries = [u for u in raw_usage if isinstance(u, dict)] if isinstance(raw_usage, list) else []
    for entry in entries:
        used = entry.get("used")
        if not _is_num(used):
            continue
        left_pct = max(0, min(100, round((1.0 - float(used)) * 100)))
        name = plain(str(entry.get("name") or "limit"), strict=True).lower()
        piece = i18n.t("hyg.workers._usage_parts", "{left_pct}% of {name} left", left_pct=left_pct, name=name)
        if reset := _format_reset_time(entry.get("resets_at")):
            piece += i18n.t("hyg.workers._usage_parts.2", ", resets {reset}", reset=reset)
        parts.append(piece)
    outlook = agent.get("outlook") if isinstance(agent.get("outlook"), dict) else None
    if outlook is not None and not parts and _is_num(outlook.get("left")):
        left_pct = max(0, min(100, round(float(outlook["left"]) * 100)))
        piece = i18n.t("hyg.workers._usage_parts.1", "{left_pct}% left", left_pct=left_pct)
        if reset := _format_reset_time(outlook.get("resets_at")):
            piece += i18n.t("hyg.workers._usage_parts.3", ", resets {reset}", reset=reset)
        parts.append(piece)
    return parts


def _pacing_line(outlook: dict[str, Any] | None) -> str:
    if outlook is None:
        return ""
    used_up = _format_reset_time(outlook.get("used_up_until"))
    if used_up:
        return i18n.t("hyg.workers._pacing_line", "Limit resets {used_up}", used_up=used_up)
    if outlook.get("runs_out_at") is not None:
        return hyg_words.WORKERS_PACING_AHEAD
    left = outlook.get("left")
    to_come = outlook.get("to_come")
    if _is_num(left) and _is_num(to_come):
        if float(left) >= float(to_come) - 0.1:
            return hyg_words.WORKERS_PACING_ROOM
        return hyg_words.WORKERS_PACING_TIGHT
    return ""


def _record_line(record: dict[str, Any] | None, project_name: str | None) -> str:
    if not isinstance(record, dict):
        return hyg_words.WORKERS_NO_RECORD
    sessions = record.get("sessions") if _is_int(record.get("sessions")) else 0
    landed = record.get("landed") if _is_int(record.get("landed")) else 0
    undone = record.get("undone") if _is_int(record.get("undone")) else 0
    if not (sessions or landed or undone):
        return hyg_words.WORKERS_NO_RECORD
    lead = f"In {project_name}, " if project_name else ""
    items = [i18n.t("hyg.workers._record_line", "{lead}{landed} of {sessions} reached main", lead=lead, landed=i18n.number(landed), sessions=i18n.number(sessions))]
    if _is_int(record.get("median_minutes")):
        items.append(i18n.t("hyg.workers._record_line.1", "{value1} min median", value1=f"{record['median_minutes']:,}"))
    if _is_int(record.get("median_rounds")):
        items.append(count(record["median_rounds"], "round"))
    if undone:
        items.append(i18n.t("hyg.workers._record_line.2", "{undone} undone", undone=i18n.number(undone)))
    return ", ".join(items)


def _cost_line(agent_id: str, cost: dict[str, Any] | None) -> str | None:
    if not isinstance(cost, dict):
        return None
    tokens_in = cost.get("tokens_in") if _is_int(cost.get("tokens_in")) else 0
    tokens_cached = cost.get("tokens_cached") if _is_int(cost.get("tokens_cached")) else None
    tokens_out = cost.get("tokens_out") if _is_int(cost.get("tokens_out")) else 0
    usd = cost.get("estimated_usd")
    if not (tokens_in or tokens_out or cost.get("by_day")):
        return None
    parts: list[str] = []
    if tokens_in:
        parts.append(i18n.t("hyg.workers._cost_line", "{value1} read", value1=_format_count_short(tokens_in)))
        if tokens_cached is not None and tokens_cached > 0:
            pct = max(0, min(100, round(tokens_cached / tokens_in * 100)))
            parts.append(i18n.t("hyg.workers._cost_line.1", "{pct}% cached", pct=pct))
    if tokens_out and "day" in cost:
        parts.append(i18n.t("hyg.usage.output", "{count} written", count=_format_count_short(tokens_out)))  # words: draft
    if agent_id == "local":
        parts.append("$0")
    elif _is_num(usd):
        parts.append(i18n.t("hyg.workers._cost_line.2", "about {value1} if billed by API", value1=_format_usd(float(usd))))
    return ", ".join(parts) if parts else None


def _print_workers(screen: Screen, payload: dict[str, Any], *, project_path: str | None, days: int) -> None:
    raw_agents = payload.get("agents")
    agents = [item for item in raw_agents if isinstance(item, dict)] if isinstance(raw_agents, list) else []
    project_name = plain(Path(project_path).name or project_path, strict=True) if project_path else None

    if not agents:
        screen.tell(hyg_words.WORKERS_NONE)
    else:
        for idx, agent in enumerate(agents):
            if idx:
                screen.tell("")
            label = _agent_label(agent)
            meta: list[str] = []
            if plan := agent.get("plan"):
                meta.append(plain(str(plan), strict=True))
            state = str(agent.get("state") or "ready")
            if state != "ready":
                meta.append(hyg_words.WORKERS_AGENT_STATES.get(state, plain(state, strict=True)))
            meta.extend(_usage_parts(agent))
            head = f"{screen.bold(label)}  {screen.dim(', '.join(meta))}" if meta else screen.bold(label)
            screen.tell(head)
            outlook = agent.get("outlook") if isinstance(agent.get("outlook"), dict) else None
            if pacing := _pacing_line(outlook):
                screen.tell(f"  {screen.dim(pacing)}")
            rec = _record_line(agent.get("record") if isinstance(agent.get("record"), dict) else None, project_name)
            screen.tell(f"  {screen.dim(rec)}")

    advice = payload.get("advice") if isinstance(payload.get("advice"), dict) else None
    if advice and isinstance(advice.get("line"), str) and advice["line"].strip():
        screen.tell("")
        screen.tell(plain(advice["line"].strip(), strict=True))

    cost_rows: list[tuple[str, str]] = []
    missing_cost: list[str] = []
    for agent in agents:
        agent_id = str(agent.get("id") or "")
        label = _agent_label(agent)
        line = _cost_line(agent_id, agent.get("cost") if isinstance(agent.get("cost"), dict) else None)
        if line is not None:
            cost_rows.append((label, line))
        elif agent_id != "local":
            missing_cost.append(label)
    screen.tell(f"\n{screen.bold(hyg_words.workers_usage_heading(days))}")
    if not cost_rows:
        screen.tell(screen.dim(hyg_words.workers_no_usage(days)))
    else:
        name_room = max(len(name) for name in [*(n for n, _ in cost_rows), *missing_cost])
        for name, line in cost_rows:
            screen.tell(f"  {name:<{name_room}}  {screen.dim(line)}")
        for label in missing_cost:
            screen.tell(f"  {label:<{name_room}}  {screen.dim(hyg_words.WORKERS_NO_COST)}")

    settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else None
    if settings is not None:
        auto = "on" if settings.get("hand_over_auto") else "off"
        suggest = "on" if settings.get("suggest_local_when_low", True) else "off"
        screen.tell("")
        screen.tell(screen.dim(f"{hyg_words.WORKERS_AUTO_HANDOVER}: {auto}"))
        screen.tell(screen.dim(f"{hyg_words.WORKERS_SUGGEST_LOCAL}: {suggest}"))


async def usage(desk: Desk) -> int:
    args = desk.args
    check_args("workers", args)
    params: dict[str, Any] = {"days": args.days or 7}
    if args.project is not None:
        params["path"] = _resolve_project_arg(args.project)
    elif args.folder is not None:
        params["path"] = str(desk.folder)
    found = await _request(desk.mac.get("/api/workers", params=params))
    agents = found.get("agents", [])
    # The workers reply already has the account facts. Keep older and offline records too.
    plans = limits.rows([a for a in agents if a.get("name") and a.get("state")], agents, datetime.now().timestamp())
    names = {plan["id"]: plan["name"] for plan in plans}
    workers = {agent["id"]: agent for agent in agents}
    rows = []
    for key in dict.fromkeys([*names, *workers]):
        agent = workers[key]
        for day in (agent.get("cost") or {}).get("by_day", []):
            parts = (day.get("by_model") or [day]) if args.by == "model" else [day]
            for part in parts:
                row = {"agent_id": agent["id"], "day": day["day"], "is_estimate": True}
                row.update({key: value for key, value in part.items() if key != "by_model"})
                rows.append(row)
    if args.json:
        _json(desk, {"usage": rows})
    elif not rows:
        desk.screen.tell(hyg_words.workers_no_usage(params["days"]))
    else:
        for item in rows:
            model = plain(str(item.get("model_id") or ""), strict=True)
            agent_id = item["agent_id"]
            name = plain(names.get(agent_id, agent_id), strict=True)
            line = _cost_line(agent_id, item) or hyg_words.WORKERS_NO_COST
            desk.screen.tell(f"{plain(item['day'])}  {name}  {model}  {line}")
    return DONE


async def workers(desk: Desk) -> int:
    check_args("workers", desk.args)
    args = desk.args
    if args.hand_over is not None:
        enabled = args.hand_over == "on"
        updated = await _request(
            desk.mac.patch("/api/workers/settings", {"hand_over_auto": enabled})
        )
        if args.json:
            _json(desk, updated if isinstance(updated, dict) else {"hand_over_auto": enabled})
        else:
            desk.screen.tell(hyg_words.workers_handover_set(enabled))
        return DONE

    days = args.days if args.days is not None else 7
    if args.project is not None:
        project_path = _resolve_project_arg(args.project)
    elif args.folder is not None:
        project_path = str(desk.folder)
    else:
        project_path = None
    params: dict[str, Any] = {"days": days}
    if project_path is not None:
        params["path"] = project_path
    found = await _request(desk.mac.get("/api/workers", params=params))
    payload = found if isinstance(found, dict) else {}
    if args.json:
        _json(desk, payload)
        return DONE
    _print_workers(desk.screen, payload, project_path=project_path, days=days)
    return DONE


# ----------------------------------------------------------------------- races


def _race_entry_summary(entry: dict[str, Any], *, kept_id: str | None, rec_id: str | None) -> str:
    parts: list[str] = []
    passed = entry.get("checks_passed")
    failed = entry.get("checks_failed")
    if _is_int(passed) or _is_int(failed):
        p = passed if _is_int(passed) else 0
        f = failed if _is_int(failed) else 0
        if f:
            parts.append(i18n.t("hyg.workers._race_entry_summary.1", "{p} passed, {f} failed", p=i18n.number(p), f=i18n.number(f)))
        else:
            parts.append(i18n.t("hyg.workers._race_entry_summary.2", "{p} passed", p=i18n.number(p)))
    added = entry.get("added")
    removed = entry.get("removed")
    if _is_int(added) or _is_int(removed):
        parts.append(f"+{(added if _is_int(added) else 0):,} -{(removed if _is_int(removed) else 0):,}")
    seconds = entry.get("seconds")
    if _is_num(seconds):
        parts.append(span(float(seconds)))
    usd = entry.get("estimated_usd")
    if _is_num(usd):
        parts.append(i18n.t("hyg.workers._race_entry_summary", "{value1} est.", value1=_format_usd(float(usd))))
    if entry.get("copy_removed"):
        parts.append(hyg_words.RACE_COPY_REMOVED)
    sid = str(entry.get("session_id") or "")
    if kept_id and sid == kept_id:
        parts.append(hyg_words.RACE_KEPT)
    elif rec_id and sid == rec_id and not kept_id:
        parts.append(hyg_words.RACE_RECOMMENDED)
    return ", ".join(parts)


def _print_race(screen: Screen, race_data: dict[str, Any]) -> None:
    race_id = plain(str(race_data.get("id") or ""), strict=True)
    base_commit = plain(str(race_data.get("base_commit") or "")[:8], strict=True)
    header = screen.bold(race_id) if race_id else screen.bold(i18n.t("hyg.workers._print_race", "Race"))
    if base_commit:
        header += f"  {screen.dim(base_commit)}"
    screen.tell(header)

    raw_entries = race_data.get("entries")
    entries = [item for item in raw_entries if isinstance(item, dict)] if isinstance(raw_entries, list) else []
    kept_id = race_data.get("kept_session_id") if isinstance(race_data.get("kept_session_id"), str) else None
    rec_id = (
        race_data.get("recommended_session_id")
        if isinstance(race_data.get("recommended_session_id"), str)
        else None
    )
    if entries:
        agents = [plain(str(e.get("agent_id") or ""), strict=True) for e in entries]
        agent_room = max(len(a) for a in agents)
        for entry, agent_name in zip(entries, agents, strict=True):
            sid = plain(short_id({"id": str(entry.get("session_id") or "")}), strict=True)
            is_winner = bool(kept_id and entry.get("session_id") == kept_id)
            is_rec = bool(not kept_id and rec_id and entry.get("session_id") == rec_id)
            mark = screen.good("●") if (is_winner or is_rec) else screen.dim("○")
            summary = _race_entry_summary(entry, kept_id=kept_id, rec_id=rec_id)
            tail = f"  {screen.dim(summary)}" if summary else ""
            screen.tell(f"{mark} {screen.dim(sid)}  {agent_name:<{agent_room}}{tail}")

    why = race_data.get("why_recommended")
    if isinstance(why, str) and why.strip():
        screen.tell(screen.dim(plain(why.strip(), strict=True)))

    if race_id:
        if not kept_id:
            screen.tell(screen.dim(hyg_words.race_keep_hint(race_id)))
        elif any(e.get("session_id") != kept_id and not e.get("copy_removed") for e in entries):
            screen.tell(screen.dim(hyg_words.race_remove_hint(race_id)))


async def _infer_race_id(desk: Desk, *, want_kept: bool) -> tuple[str, dict[str, Any] | None]:
    here = in_folder(await desk.sessions(), desk.folder)
    has_kept: dict[str, bool] = {}
    for session in here:
        work = session.get("work") if isinstance(session.get("work"), dict) else {}
        race_ref = work.get("race") if isinstance(work.get("race"), dict) else None
        rid = race_ref.get("id") if race_ref else None
        if isinstance(rid, str) and rid and _valid_id(rid):
            has_kept[rid] = has_kept.get(rid, False) or bool(race_ref.get("kept"))
    if not has_kept:
        raise HygProblem(hyg_words.RACE_ID_REQUIRED)
    matches: list[str] = []
    fetched: dict[str, dict[str, Any]] = {}
    for rid, known_kept in has_kept.items():
        is_kept = known_kept
        if not is_kept:
            found = await _request(desk.mac.get(f"/api/races/{quote(rid, safe='')}"))
            race_data = found if isinstance(found, dict) else {}
            fetched[rid] = race_data
            is_kept = isinstance(race_data.get("kept_session_id"), str) and bool(race_data["kept_session_id"])
        if is_kept == want_kept:
            matches.append(rid)
    if len(matches) == 1:
        rid = matches[0]
        return rid, fetched.get(rid)
    if len(matches) > 1:
        lines = "\n".join(f"  {plain(rid, strict=True)}" for rid in matches[:8])
        raise HygProblem(f"{hyg_words.RACE_SELECT_ID}\n{lines}")
    if len(has_kept) == 1:
        rid = next(iter(has_kept))
        return rid, fetched.get(rid)
    lines = "\n".join(f"  {plain(rid, strict=True)}" for rid in list(has_kept)[:8])
    raise HygProblem(f"{hyg_words.RACE_SELECT_ID}\n{lines}")


def _match_race_entry(
    entries: list[dict[str, Any]],
    wanted: str,
    *,
    not_found: str,
    ambiguous: str,
) -> dict[str, Any]:
    raw = wanted.strip()
    low = raw.lower()
    exact = [e for e in entries if str(e.get("session_id") or "").lower() == low]
    if len(exact) == 1:
        return exact[0]
    if len(low) >= 3:
        prefixed = [e for e in entries if str(e.get("session_id") or "").lower().startswith(low)]
        if len(prefixed) == 1:
            return prefixed[0]
        if len(prefixed) > 1:
            raise HygProblem(ambiguous)
    try:
        agent_key = resolve_agent_id(raw)
    except HygProblem:
        agent_key = None
    if agent_key:
        by_agent = [e for e in entries if str(e.get("agent_id") or "").lower() == agent_key]
        if len(by_agent) == 1:
            return by_agent[0]
        if len(by_agent) > 1:
            raise HygProblem(ambiguous)
    raise HygProblem(not_found)


async def _race_create(desk: Desk) -> int:
    args = desk.args
    models = list(args.models or ())
    specs: list[dict[str, str]] = []
    for idx, agent_id in enumerate(args.agents):
        model_id = models[idx].strip() if idx < len(models) and models[idx].strip() else "default"
        specs.append({"agent_id": agent_id, "model_id": model_id})
    body: dict[str, Any] = {
        "project": str(desk.folder),
        "prompt": " ".join(args.words).strip(),
        "agents": specs,
        "agent_mode": args.mode or "agent",
    }
    if args.effort is not None:
        body["reasoning_effort"] = args.effort
    created = await _request(desk.mac.post("/api/races", body, limit=120))
    payload = created if isinstance(created, dict) else {}
    if args.json:
        _json(desk, payload)
    else:
        _print_race(desk.screen, payload)
    return DONE


async def _race_show(desk: Desk, race_id: str) -> int:
    encoded = quote(_check_id(race_id, hyg_words.RACE_BAD_ID), safe="")
    found = await _request(desk.mac.get(f"/api/races/{encoded}"))
    payload = found if isinstance(found, dict) else {}
    if desk.args.json:
        _json(desk, payload)
    else:
        _print_race(desk.screen, payload)
    return DONE


async def _race_keep(desk: Desk, race_id: str | None, wanted_session: str | None) -> int:
    if race_id:
        resolved_race = _check_id(race_id, hyg_words.RACE_BAD_ID)
        cached_race: dict[str, Any] | None = None
    else:
        resolved_race, cached_race = await _infer_race_id(desk, want_kept=False)
    encoded = quote(resolved_race, safe="")
    if cached_race is not None:
        race_data = cached_race
    else:
        current = await _request(desk.mac.get(f"/api/races/{encoded}"))
        race_data = current if isinstance(current, dict) else {}
    raw_entries = race_data.get("entries")
    entries = [item for item in raw_entries if isinstance(item, dict)] if isinstance(raw_entries, list) else []
    if wanted_session:
        chosen = _match_race_entry(
            entries,
            wanted_session,
            not_found=hyg_words.RACE_NO_SESSION_MATCH,
            ambiguous=hyg_words.RACE_MANY_SESSION_MATCH,
        )
        session_id = str(chosen["session_id"])
    else:
        rec = race_data.get("recommended_session_id")
        if not isinstance(rec, str) or not rec:
            raise HygProblem(hyg_words.RACE_UNKNOWN_SESSION)
        session_id = rec
    updated = await _request(
        desk.mac.post(f"/api/races/{encoded}/keep", {"session_id": session_id}, limit=60)
    )
    payload = updated if isinstance(updated, dict) else {}
    if desk.args.json:
        _json(desk, payload)
    else:
        _print_race(desk.screen, payload)
    return DONE


async def _race_remove_loser(desk: Desk, race_id: str | None, wanted_session: str | None) -> int:
    if race_id:
        resolved_race = _check_id(race_id, hyg_words.RACE_BAD_ID)
        cached_race: dict[str, Any] | None = None
    else:
        resolved_race, cached_race = await _infer_race_id(desk, want_kept=True)
    encoded = quote(resolved_race, safe="")
    if cached_race is not None:
        race_data = cached_race
    else:
        current = await _request(desk.mac.get(f"/api/races/{encoded}"))
        race_data = current if isinstance(current, dict) else {}
    kept_id = race_data.get("kept_session_id")
    if not isinstance(kept_id, str) or not kept_id:
        raise HygProblem(hyg_words.RACE_NEEDS_WINNER)
    raw_entries = race_data.get("entries")
    entries = [item for item in raw_entries if isinstance(item, dict)] if isinstance(raw_entries, list) else []
    pending = [e for e in entries if e.get("session_id") != kept_id and not e.get("copy_removed")]
    target_session_id: str | None = None
    if wanted_session:
        chosen = _match_race_entry(
            pending,
            wanted_session,
            not_found=hyg_words.RACE_NO_LOSER_MATCH,
            ambiguous=hyg_words.RACE_MANY_SESSION_MATCH,
        )
        target_session_id = str(chosen["session_id"])
        pending = [chosen]
    if not pending:
        if desk.args.json:
            _json(desk, race_data)
        else:
            desk.screen.tell(f"{hyg_words.RACE_COPY_REMOVED}.")
        return DONE
    if desk.keyboard is None and not reviews(desk):
        raise HygProblem(i18n.t("hyg.workers._race_remove_loser", "Needs confirmation in a terminal."))
    screen = desk.screen
    kept_entry = next((e for e in entries if e.get("session_id") == kept_id), None)
    kept_sid = plain(short_id({"id": kept_id}), strict=True)
    kept_agent = plain(str(kept_entry.get("agent_id") or ""), strict=True) if kept_entry else ""
    kept_label = f"{kept_sid}  {kept_agent}".rstrip()
    lines = [
        screen.bold(plain(resolved_race, strict=True)),
        f"  {hyg_words.RACE_KEEPING}: {kept_label}",
        f"  {hyg_words.RACE_REMOVING}:",
    ]
    for entry in pending:
        sid = plain(short_id({"id": str(entry.get("session_id") or "")}), strict=True)
        agent_name = plain(str(entry.get("agent_id") or ""), strict=True)
        lines.append(f"    {sid}  {agent_name}".rstrip())
    screen.say("\n".join(lines), "asked")
    if not await desk.review(hyg_words.race_confirm_remove(len(pending))):
        return FAILED
    body: dict[str, Any] = {"confirm": True}
    if target_session_id is not None:
        body["session_id"] = target_session_id
    updated = await _request(
        desk.mac.post(f"/api/races/{encoded}/remove-loser", body, limit=120)
    )
    payload = updated if isinstance(updated, dict) else {}
    if desk.args.json:
        _json(desk, payload)
    else:
        _print_race(desk.screen, payload)
    return DONE


async def race(desk: Desk) -> int:
    check_args("race", desk.args)
    args = desk.args
    if args.agents:
        return await _race_create(desk)
    words_list = list(args.words or ())
    head = words_list[0]
    if head == "keep":
        return await _race_keep(
            desk,
            words_list[1] if len(words_list) >= 2 else None,
            words_list[2] if len(words_list) >= 3 else None,
        )
    if head == "remove-loser":
        return await _race_remove_loser(
            desk,
            words_list[1] if len(words_list) >= 2 else None,
            words_list[2] if len(words_list) >= 3 else None,
        )
    return await _race_show(desk, head)


# ------------------------------------------------------------ split plans


def _group_lines(screen: Screen, group: dict[str, Any]) -> list[str]:
    gid = plain(str(group.get("id") or ""), strict=True)
    title = plain(str(group.get("title") or gid or "Split plan"), strict=True)
    branch = plain(str(group.get("integration_branch") or ""), strict=True)
    target = plain(str(group.get("target") or ""), strict=True)
    state = plain(str(group.get("state") or "draft"), strict=True)
    line = plain(str(group.get("line") or ""), strict=True)

    meta = [part for part in (gid, f"{branch} -> {target}" if branch and target else target, state) if part]
    out = [f"{screen.bold(title)}  {screen.dim(', '.join(meta))}"]
    if line:
        out.append(screen.dim(line))
    if err := group.get("error"):
        out.append(screen.bad(plain(str(err), strict=True)))

    raw_parts = group.get("parts")
    parts = [item for item in raw_parts if isinstance(item, dict)] if isinstance(raw_parts, list) else []
    if parts:
        out.append(f"\n{screen.bold(hyg_words.SPLIT_PARTS_LABEL)}")
        for idx, part in enumerate(parts, 1):
            pid = plain(str(part.get("id") or f"p{idx}"), strict=True)
            ptitle = one_line(str(part.get("title") or pid), max(20, screen.width - 28), strict=True)
            agent_id = plain(str(part.get("agent_id") or ""), strict=True)
            stage = plain(str(part.get("stage") or "draft"), strict=True)
            pmeta = ", ".join(item for item in (pid, agent_id, stage if stage != "draft" else "") if item)
            out.append(f"  {idx}. {ptitle}  {screen.dim(pmeta)}")
            details: list[str] = []
            touches = [plain(str(p), strict=True) for p in (part.get("touches") or ()) if p]
            if touches:
                details.append(f"{hyg_words.SPLIT_TOUCHES}: {', '.join(touches)}")
            after = [plain(str(d), strict=True) for d in (part.get("after") or ()) if d]
            if after:
                details.append(f"{hyg_words.SPLIT_AFTER}: {', '.join(after)}")
            clashes = [plain(str(c), strict=True) for c in (part.get("clash_with") or ()) if c]
            if clashes:
                details.append(f"{hyg_words.SPLIT_CLASH}: {', '.join(clashes)}")
            if details:
                out.append(f"     {screen.dim('; '.join(details))}")
    return out


def _print_group(screen: Screen, group: dict[str, Any]) -> None:
    for line in _group_lines(screen, group):
        screen.tell(line)
    if group.get("state") == "draft" and (gid := group.get("id")):
        screen.tell(screen.dim(hyg_words.split_start_hint(plain(str(gid), strict=True))))


def _pick_group(groups: list[dict[str, Any]], *, empty_error: str, many_error: str) -> dict[str, Any]:
    if not groups:
        raise HygProblem(empty_error)
    if len(groups) > 1:
        names = "\n".join(
            f"  {plain(str(g.get('id') or ''), strict=True)}  {one_line(str(g.get('title') or ''), 60)}"
            for g in groups[:8]
        )
        raise HygProblem(f"{many_error}\n{names}")
    return groups[0]


async def _split_propose(desk: Desk) -> int:
    args = desk.args
    args.session = list(args.target or ())
    session = await desk.session()
    project = str(
        session.get("project_path")
        or session.get("copy_of")
        or session.get("workspace_path")
        or desk.folder
    )
    body: dict[str, Any] = {
        "session_id": session["id"],
        "project": project,
        "agent_mode": args.mode or "agent",
    }
    if args.title is not None:
        body["title"] = args.title
    if args.branch_target is not None:
        body["target"] = args.branch_target
    created = await _request(desk.mac.post("/api/groups/propose", body, limit=60))
    payload = created if isinstance(created, dict) else {}
    if args.json:
        _json(desk, payload)
    else:
        _print_group(desk.screen, payload)
    return DONE


async def _split_start(desk: Desk) -> int:
    args = desk.args
    if args.target:
        group_id = _check_id(args.target[0], hyg_words.SPLIT_BAD_ID)
        found = await _request(desk.mac.get(f"/api/groups/{quote(group_id, safe='')}"))
        group = found if isinstance(found, dict) else {}
    else:
        listed = await _request(desk.mac.get("/api/groups", params={"project": str(desk.folder)}))
        raw_groups = listed.get("groups") if isinstance(listed, dict) else None
        drafts = [
            g for g in (raw_groups or [])
            if isinstance(g, dict) and g.get("state") == "draft"
        ]
        group = _pick_group(
            drafts,
            empty_error=hyg_words.SPLIT_NO_GROUPS,
            many_error=hyg_words.SPLIT_SELECT_GROUP,
        )
        group_id = _check_id(str(group.get("id") or ""), hyg_words.SPLIT_BAD_ID)
    if group.get("state") != "draft":
        raise HygProblem(hyg_words.SPLIT_ALREADY_STARTED)
    if desk.keyboard is None and not reviews(desk):
        raise HygProblem(i18n.t("hyg.workers._split_start", "Needs confirmation in a terminal."))
    raw_parts = group.get("parts")
    part_count = len(raw_parts) if isinstance(raw_parts, list) else 0
    desk.screen.say("\n".join(_group_lines(desk.screen, group)), "asked")
    if not await desk.confirm(hyg_words.split_start_confirm(part_count)):
        return FAILED
    started = await _request(desk.mac.post(f"/api/groups/{quote(group_id, safe='')}/start", limit=120))
    payload = started if isinstance(started, dict) else {}
    if args.json:
        _json(desk, payload)
    else:
        _print_group(desk.screen, payload)
    return DONE


async def split(desk: Desk) -> int:
    check_args("split", desk.args)
    if desk.args.start:
        return await _split_start(desk)
    return await _split_propose(desk)


async def land_group(desk: Desk) -> int:
    check_args("land", desk.args)
    named = list(desk.args.session or ())
    if named:
        group_id = _check_id(named[0], hyg_words.SPLIT_BAD_ID)
    else:
        listed = await _request(desk.mac.get("/api/groups", params={"project": str(desk.folder)}))
        raw_groups = listed.get("groups") if isinstance(listed, dict) else None
        ready = [
            g for g in (raw_groups or [])
            if isinstance(g, dict) and g.get("state") == "ready"
        ]
        if len(ready) == 1:
            group_id = _check_id(str(ready[0].get("id") or ""), hyg_words.SPLIT_BAD_ID)
        elif len(ready) > 1:
            ready_ids = {str(g.get("id") or "") for g in ready if g.get("id")}
            matched_ids: set[str] = set()
            here = in_folder(await desk.sessions(), desk.folder)
            for session in here:
                work = session.get("work") if isinstance(session.get("work"), dict) else {}
                group_ref = work.get("group") if isinstance(work.get("group"), dict) else None
                nxt = work.get("next") if isinstance(work.get("next"), dict) else None
                if (
                    group_ref
                    and nxt
                    and nxt.get("do") == "land_group"
                    and str(group_ref.get("id") or "") in ready_ids
                ):
                    matched_ids.add(str(group_ref["id"]))
            if len(matched_ids) == 1:
                group_id = _check_id(next(iter(matched_ids)), hyg_words.SPLIT_BAD_ID)
            else:
                chosen = _pick_group(
                    ready,
                    empty_error=hyg_words.GROUP_NO_READY,
                    many_error=hyg_words.GROUP_SELECT_READY,
                )
                group_id = _check_id(str(chosen.get("id") or ""), hyg_words.SPLIT_BAD_ID)
        else:
            raise HygProblem(hyg_words.GROUP_NO_READY)
    landed = await _request(desk.mac.post(f"/api/groups/{quote(group_id, safe='')}/land", limit=620))
    payload = landed if isinstance(landed, dict) else {}
    if desk.args.json:
        _json(desk, payload)
    else:
        _print_group(desk.screen, payload)
    return DONE if payload.get("state") == "landed" else FAILED
