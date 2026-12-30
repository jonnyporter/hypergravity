"""`hyg night`: queue tasks, inspect the plan, control shifts, and read morning reports."""

from __future__ import annotations

import argparse
import json
import math
import unicodedata
from collections.abc import Awaitable, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .. import words as texts
from .. import i18n
from ..platform.names import here
from . import words as hyg_words
from .commands import DONE, FAILED, Desk, reviews, agent_choice
from .mac import HygProblem
from .screen import Screen
from .words import MODE_NAMES, ModeChoice, count, moment, one_line, plain, span, uses_24_hour_clock, when

_OLD_HELPER = here("Update Hypergravity on your Mac to use this command.")
_MIN_MORNING_HOUR = 0
_MAX_MORNING_HOUR = 23
_MIN_DISK_FLOOR_GB = 1.0
_MAX_DISK_FLOOR_GB = 100.0
_SOURCES = ("composer", "issue", "open_point")
_RECOVERABLE_STATES = frozenset({"session_created", "dispatching", "running", "checking"})
_SUBCOMMANDS = frozenset(
    {"status", "plan", "add", "rm", "reorder", "settings", "start", "pause", "stop", "report"}
)
_NO_EXTRA_ARGS_SUBS = frozenset({"status", "plan", "start", "pause", "stop"})
_AGENT_LABELS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "antigravity": "Antigravity",
    "opencode": "OpenCode",
    "pi": "Pi",
    "muse": "Muse Code",
    "fx": "fx",
    "kiro": "Kiro",
    "copilot": "Copilot",
    "grok": "Grok Build",
    "local": hyg_words.NIGHT_LOCAL_AGENT,
}


def add_parser(
    made: dict[str, tuple[argparse.ArgumentParser, Any]],
    parser_cls: type[argparse.ArgumentParser],
) -> None:
    class _NightParser(parser_cls):  # type: ignore[valid-type, misc]
        def parse_intermixed_args(
            self,
            args: Sequence[str] | None = None,
            namespace: argparse.Namespace | None = None,
        ) -> argparse.Namespace:
            parsed = super().parse_intermixed_args(args, namespace)
            check_args(parsed)
            return parsed

    parser = _NightParser(prog="hyg night", add_help=False, allow_abbrev=False)
    parser.add_argument("what", nargs="*")
    parser.add_argument("-C", "--folder")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("-a", "--agent", type=agent_choice)
    parser.add_argument("--mode", action=ModeChoice, bypass=False)
    parser.add_argument("--source", choices=_SOURCES)
    parser.add_argument("--ref")
    parser.add_argument("--title")
    parser.add_argument("--morning", type=int)
    parser.add_argument("--disk-floor", dest="disk_floor", type=float)
    parser.add_argument("--only-when-idle", dest="only_when_idle", action="store_true")
    parser.add_argument("--anytime", action="store_true")
    parser.add_argument("--seen", action="store_true")
    made["night"] = (parser, night)


def _safe_id(raw: Any) -> bool:
    if not isinstance(raw, str) or not raw or raw in (".", "..") or raw != raw.strip():
        return False
    for ch in raw:
        if ch.isspace() or ch in "/\\?#&":
            return False
        if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp"):
            return False
    return True


def _require_id(raw: str) -> str:
    if not _safe_id(raw):
        raise HygProblem(hyg_words.NIGHT_BAD_ID)
    return raw


def _subcommand(args: argparse.Namespace) -> tuple[str, list[str]]:
    what = list(getattr(args, "what", None) or ())
    if not what:
        return "status", []
    return what[0], what[1:]


def check_args(args: argparse.Namespace) -> None:
    """Reject unknown `hyg night` subcommands, invalid IDs, and misplaced or out-of-range flags."""
    action, rest = _subcommand(args)
    if action not in _SUBCOMMANDS:
        raise HygProblem(hyg_words.NIGHT_USAGE)

    has_add_flags = any(
        getattr(args, name, None) is not None for name in ("agent", "mode", "source", "ref", "title")
    )
    if action != "add" and has_add_flags:
        raise HygProblem(hyg_words.NIGHT_ADD_ONLY_FLAGS)

    morning = getattr(args, "morning", None)
    disk_floor = getattr(args, "disk_floor", None)
    only_when_idle = bool(getattr(args, "only_when_idle", False))
    anytime = bool(getattr(args, "anytime", False))
    has_settings_flags = (
        morning is not None or disk_floor is not None or only_when_idle or anytime
    )
    if action != "settings" and has_settings_flags:
        raise HygProblem(hyg_words.NIGHT_SETTINGS_ONLY_FLAGS)

    if action != "report" and getattr(args, "seen", False):
        raise HygProblem(hyg_words.NIGHT_SEEN_ONLY_FLAG)

    if action in _NO_EXTRA_ARGS_SUBS:
        if rest:
            raise HygProblem(hyg_words.NIGHT_NO_EXTRA_ARGS)
        return
    if action == "add":
        if not " ".join(rest).strip():
            raise HygProblem(hyg_words.NIGHT_ADD_USAGE)
        return
    if action == "rm":
        if len(rest) != 1:
            raise HygProblem(hyg_words.NIGHT_RM_USAGE)
        _require_id(rest[0])
        return
    if action == "reorder":
        if not rest:
            raise HygProblem(hyg_words.NIGHT_REORDER_USAGE)
        for task_id in rest:
            _require_id(task_id)
        if len(set(rest)) != len(rest):
            raise HygProblem(hyg_words.NIGHT_REORDER_DUPLICATE)
        return
    if action == "settings":
        if rest:
            raise HygProblem(hyg_words.NIGHT_SETTINGS_USAGE)
        if only_when_idle and anytime:
            raise HygProblem(hyg_words.NIGHT_IDLE_CONFLICT)
        if morning is not None and (
            isinstance(morning, bool) or not (_MIN_MORNING_HOUR <= morning <= _MAX_MORNING_HOUR)
        ):
            raise HygProblem(hyg_words.NIGHT_MORNING_RANGE)
        if disk_floor is not None and (
            isinstance(disk_floor, bool)
            or not math.isfinite(disk_floor)
            or not (_MIN_DISK_FLOOR_GB <= disk_floor <= _MAX_DISK_FLOOR_GB)
        ):
            raise HygProblem(hyg_words.NIGHT_FLOOR_RANGE)
        return
    if action == "report":
        if len(rest) > 1:
            raise HygProblem(hyg_words.NIGHT_REPORT_USAGE)
        if rest:
            _require_id(rest[0])


async def _request(call: Awaitable[Any]) -> Any:
    try:
        return await call
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            raise HygProblem(hyg_words.NIGHT_UPDATE_MAC) from exc
        raise


def _json(desk: Desk, value: Any) -> None:
    desk.screen.tell(json.dumps(value, ensure_ascii=False))


def _single_line(value: Any) -> str:
    text = value if isinstance(value, str) else str(value or "")
    return plain(text, strict=True).replace("\n", "\\u000a").replace("\t", "\\u0009").strip(" ")


def _dict_list(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _int_or_zero(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _float_or_zero(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    number = float(value)
    return number if math.isfinite(number) else 0.0


def _format_hour(hour: int) -> str:
    if uses_24_hour_clock() or i18n.CURRENT_LOCALE.get() != "en":
        return f"{hour:02d}:00"
    suffix = "AM" if hour < 12 else "PM"
    shown = hour % 12 or 12
    return f"{shown}:00 {suffix}"


def _format_clock(stamp: str | None) -> str:
    if not stamp:
        return ""
    at = moment(stamp)
    if at is None:
        return _single_line(stamp)
    return i18n.clock(at, uses_24_hour_clock())


def _format_cost(amount: float) -> str:
    if amount <= 0:
        return "$0"
    if amount < 0.005:
        return i18n.t("hyg.night._format_cost", "less than $0.01")
    return i18n.t("hyg.night.estimate", "about ${amount}", amount=i18n.number(amount, ".2f"))


def _agent_label(agent_id: str) -> str:
    return _AGENT_LABELS.get(agent_id, _single_line(agent_id))


def _project_name(raw_path: Any) -> str:
    text = str(raw_path or "").strip()
    if not text:
        return ""
    return _single_line(Path(text).name or text)


def _task_mark(screen: Screen, state: str) -> str:
    if state == "ready":
        return screen.good("●")
    if state == "needs_you":
        return screen.accent("◉")
    if state in ("not_done", "skipped"):
        return screen.bad("×")
    if state in _RECOVERABLE_STATES:
        return screen.accent("◐")
    return screen.dim("○")


def _emit_lines(screen: Screen, lines: list[str], *, to_stderr: bool) -> None:
    if to_stderr:
        screen.say("\n".join(lines), "asked")
        return
    for line in lines:
        screen.tell(line)


def _permission_label(item: dict[str, Any]) -> str:
    parts: list[str] = []
    raw_mode = item.get("agent_mode")
    if isinstance(raw_mode, str) and raw_mode.strip():
        parts.append(MODE_NAMES.get(raw_mode) or _single_line(raw_mode))
    raw_policy = item.get("sandbox_policy")
    if isinstance(raw_policy, str) and raw_policy.strip():
        parts.append(_single_line(raw_policy))
    raw_auto = item.get("auto_approve")
    if isinstance(raw_auto, bool):
        parts.append("auto-approve" if raw_auto else "asks")
    return "/".join(parts)


def _plan_lines(
    screen: Screen,
    plan: dict[str, Any],
    power: dict[str, Any] | None = None,
    recoverable: Sequence[dict[str, Any]] = (),
) -> list[str]:
    items = _dict_list(plan.get("items"))
    fits = _int_or_zero(plan.get("fits_count"))
    waits = _int_or_zero(plan.get("waits_count"))
    morning_target = plan.get("morning_target")
    morning_label = _format_clock(morning_target if isinstance(morning_target, str) else None)
    heading = f"{screen.bold(hyg_words.NIGHT_PLAN_HEADING)}"
    if morning_label:
        heading = f"{heading}  {screen.dim(hyg_words.night_plan_summary(fits, waits, morning_label))}"
    lines = [heading]

    if isinstance(power, dict) and power.get("summary"):
        lines.append(screen.dim(_single_line(power["summary"])))

    if recoverable:
        lines.append(screen.bold(hyg_words.NIGHT_RESUME_HEADING))
        for task in recoverable:
            task_id = _single_line(task.get("id") or "")
            tstate = str(task.get("state") or "running")
            title = one_line(_single_line(task.get("title") or task_id), 64)
            project = _project_name(task.get("project"))
            raw_agent = task.get("assigned_agent") or task.get("preferred_agent")
            agent = _agent_label(str(raw_agent)) if isinstance(raw_agent, str) and raw_agent.strip() else ""
            perms = _permission_label(task)
            lines.append(f"{_task_mark(screen, tstate)} {title}  {screen.dim(task_id)}")
            meta = ", ".join(part for part in (project, agent, perms, tstate.replace("_", " ")) if part)
            if meta:
                lines.append(f"    {screen.dim(meta)}")

    if not items and not recoverable:
        lines.append(screen.dim(texts.NIGHT_NO_TASKS))
    elif items:
        pos_width = max(len(str(_int_or_zero(item.get("position")) or idx)) for idx, item in enumerate(items, 1))
        for idx, item in enumerate(items, 1):
            pos = _int_or_zero(item.get("position")) or idx
            task_id = _single_line(item.get("id") or "")
            title = one_line(_single_line(item.get("title") or task_id), 64)
            project = _project_name(item.get("project"))
            raw_agent_name = item.get("agent_name")
            raw_assigned = item.get("assigned_agent")
            if isinstance(raw_agent_name, str) and raw_agent_name.strip():
                agent = _single_line(raw_agent_name)
            elif isinstance(raw_assigned, str) and raw_assigned.strip():
                agent = _agent_label(raw_assigned.strip())
            else:
                agent = ""
            perms = _permission_label(item)
            fit = str(item.get("fit") or "waits")
            reason = _single_line(item.get("reason") or "")
            mark = screen.good("●") if fit == "fits" else screen.dim("○")
            lines.append(f"{mark} {pos:>{pos_width}}  {title}  {screen.dim(task_id)}")
            meta = ", ".join(part for part in (project, agent, perms, fit, reason) if part)
            if meta:
                lines.append(f"    {screen.dim(meta)}")

    raw_not_touched = plan.get("not_touched")
    not_touched = (
        [_single_line(entry) for entry in raw_not_touched if isinstance(entry, str) and entry.strip()]
        if isinstance(raw_not_touched, list)
        else list(texts.NIGHT_NOT_TOUCHED)
    )
    if not_touched:
        lines.append(screen.dim(hyg_words.night_will_not_touch(not_touched)))
    return lines


def _render_status(screen: Screen, payload: dict[str, Any]) -> None:
    shift = payload.get("shift") if isinstance(payload.get("shift"), dict) else None
    power = payload.get("power") if isinstance(payload.get("power"), dict) else None
    settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}
    disk_paused = bool(payload.get("disk_paused"))
    queued_count = _int_or_zero(payload.get("queued_count"))
    tasks = _dict_list(payload.get("tasks"))
    last_report = payload.get("last_report") if isinstance(payload.get("last_report"), dict) else None

    state = str(shift.get("state") or "") if shift else ""
    morning_hour = _int_or_zero(settings.get("morning_hour"))
    summary_parts: list[str] = []
    if state and state != "draft":
        summary_parts.append(_single_line(state.replace("_", " ").capitalize()))
    if queued_count:
        summary_parts.append(i18n.t("hyg.night._render_status", "{value1} queued", value1=count(queued_count, 'task')))
    if morning_hour:
        summary_parts.append(i18n.t("hyg.night._render_status.1", "done by {value1}", value1=_format_hour(morning_hour)))
    header = screen.bold(hyg_words.NIGHT_TITLE)
    if summary_parts:
        header = f"{header}  {screen.dim(', '.join(summary_parts))}"
    screen.tell(header)

    if disk_paused:
        disk_msg = (
            _single_line(power.get("reason"))
            if power and power.get("disk_low_path") and power.get("reason")
            else texts.NIGHT_DISK_FULL_PAUSE
        )
        screen.tell(screen.bad(disk_msg))
    if power and power.get("summary"):
        screen.tell(screen.dim(_single_line(power["summary"])))
    if shift and shift.get("stop_reason"):
        screen.tell(screen.bad(_single_line(shift["stop_reason"])))

    if not tasks and state in ("", "draft"):
        screen.tell(screen.dim(texts.NIGHT_NO_TASKS))
    elif tasks:
        screen.tell("")
        id_room = max(len(_single_line(t.get("id") or "")) for t in tasks)
        for task in tasks:
            tid = _single_line(task.get("id") or "")
            tstate = str(task.get("state") or "queued")
            title = one_line(_single_line(task.get("title") or tid), 64)
            project = _project_name(task.get("project"))
            reason = (
                task.get("pending_text")
                or task.get("outcome_reason")
                or (task.get("defer_reason") if tstate == "waiting" else None)
            )
            meta = ", ".join(
                part
                for part in (
                    project,
                    tstate.replace("_", " "),
                    _single_line(reason) if reason else "",
                )
                if part
            )
            screen.tell(f"{_task_mark(screen, tstate)} {tid:<{id_room}}  {title}  {screen.dim(meta)}")

    if last_report is not None:
        raw_stop = last_report.get("stop_reason")
        stop_reason = (
            _single_line(raw_stop) if isinstance(raw_stop, str) and raw_stop.strip() else None
        )
        alert = texts.night_report_alert(
            _int_or_zero(last_report.get("ready_count")),
            _int_or_zero(last_report.get("needs_you_count")),
            _int_or_zero(last_report.get("not_done_count")),
            stop_reason=stop_reason,
        )
        tail: list[str] = []
        est_usd = _float_or_zero(last_report.get("estimated_usd"))
        if est_usd > 0:
            tail.append(_format_cost(est_usd))
        if last_report.get("is_unread"):
            tail.append(hyg_words.NIGHT_UNREAD)
        summary_line = (
            f"{alert} ({', '.join(tail)})"
            if (stop_reason and tail)
            else ", ".join([alert, *tail])
        )
        screen.tell(f"\n{screen.dim(summary_line)}")


def _render_report(screen: Screen, report: dict[str, Any]) -> None:
    ready = _dict_list(report.get("ready"))
    needs_you = _dict_list(report.get("needs_you"))
    not_done = _dict_list(report.get("not_done"))
    cost = report.get("cost") if isinstance(report.get("cost"), dict) else {}

    title = screen.bold(hyg_words.NIGHT_REPORT_TITLE)
    ended_at = report.get("ended_at")
    ended_label = when(ended_at if isinstance(ended_at, str) else None)
    if ended_label:
        title = f"{title}  {screen.dim(ended_label)}"
    screen.tell(title)

    summary = texts.night_report_alert(len(ready), len(needs_you), len(not_done), heading=False)
    screen.tell(summary.capitalize())
    if report.get("stop_reason"):
        screen.tell(screen.dim(_single_line(report["stop_reason"])))

    if ready:
        screen.tell(f"\n{screen.bold(hyg_words.NIGHT_REPORT_READY)}")
        for item in ready:
            item_title = one_line(_single_line(item.get("title") or item.get("task_id") or ""), 70)
            proof = _single_line(item.get("proof") or "")
            screen.tell(f"{screen.good('●')} {item_title}")
            if proof:
                screen.tell(f"    {screen.dim(proof)}")

    if needs_you:
        screen.tell(f"\n{screen.bold(hyg_words.NIGHT_REPORT_NEEDS_YOU)}")
        for item in needs_you:
            item_title = one_line(_single_line(item.get("title") or item.get("task_id") or ""), 70)
            question = _single_line(item.get("question") or "")
            screen.tell(f"{screen.accent('◉')} {item_title}")
            if question:
                screen.tell(f"    {screen.dim(question)}")

    if not_done:
        screen.tell(f"\n{screen.bold(hyg_words.NIGHT_REPORT_NOT_DONE)}")
        for item in not_done:
            item_title = one_line(_single_line(item.get("title") or item.get("task_id") or ""), 70)
            reason = _single_line(item.get("reason") or "")
            screen.tell(f"{screen.bad('×')} {item_title}")
            if reason:
                screen.tell(f"    {screen.dim(reason)}")

    screen.tell(f"\n{screen.bold(hyg_words.NIGHT_REPORT_COST)}")
    local_tasks = _int_or_zero(cost.get("local_tasks"))
    if local_tasks > 0:
        screen.tell(f"  {hyg_words.night_cost_line(hyg_words.NIGHT_LOCAL_AGENT, local_tasks, '$0')}")
    for row in _dict_list(cost.get("by_agent")):
        agent_id = str(row.get("agent_id") or "")
        tasks = _int_or_zero(row.get("tasks"))
        usd = _float_or_zero(row.get("estimated_usd"))
        screen.tell(f"  {hyg_words.night_cost_line(_agent_label(agent_id), tasks, _format_cost(usd))}")
    duration = max(0, _int_or_zero(cost.get("duration_seconds")))
    screen.tell(f"  {screen.dim(hyg_words.night_total_time(span(duration)))}")


async def _status(desk: Desk) -> int:
    raw = await _request(desk.mac.get("/api/night"))
    payload = raw if isinstance(raw, dict) else {}
    if desk.args.json:
        _json(desk, payload)
        return DONE
    _render_status(desk.screen, payload)
    return DONE


async def _plan(desk: Desk) -> int:
    raw = await _request(desk.mac.get("/api/night/plan"))
    plan = raw if isinstance(raw, dict) else {}
    if desk.args.json:
        _json(desk, plan)
        return DONE
    _emit_lines(desk.screen, _plan_lines(desk.screen, plan), to_stderr=False)
    return DONE


async def _add(desk: Desk, words_list: list[str]) -> int:
    prompt = " ".join(words_list).strip()
    if not prompt:
        raise HygProblem(hyg_words.NIGHT_ADD_USAGE)
    body: dict[str, Any] = {
        "project": str(desk.folder),
        "prompt": prompt,
        "source": desk.args.source or "composer",
        "agent_mode": desk.args.mode or "agent",
    }
    if desk.args.ref and desk.args.ref.strip():
        body["source_ref"] = desk.args.ref.strip()
    if desk.args.title and desk.args.title.strip():
        body["title"] = desk.args.title.strip()
    if desk.args.agent:
        body["preferred_agent"] = desk.args.agent
    raw = await _request(desk.mac.post("/api/night/tasks", body))
    task = raw if isinstance(raw, dict) else {}
    if desk.args.json:
        _json(desk, task)
        return DONE
    task_id = _single_line(task.get("id") or "")
    title = one_line(_single_line(task.get("title") or prompt), 64)
    desk.screen.tell(hyg_words.night_task_added(task_id, title))
    return DONE


async def _remove(desk: Desk, task_id: str) -> int:
    raw = await _request(desk.mac.delete(f"/api/night/tasks/{quote(task_id, safe='')}"))
    payload = raw if isinstance(raw, dict) else {"deleted": True, "id": task_id}
    if desk.args.json:
        _json(desk, payload)
        return DONE
    desk.screen.tell(hyg_words.night_task_removed(_single_line(payload.get("id") or task_id)))
    return DONE


async def _reorder(desk: Desk, ids: list[str]) -> int:
    raw = await _request(desk.mac.post("/api/night/plan/reorder", {"ids": ids}))
    plan = raw if isinstance(raw, dict) else {}
    if desk.args.json:
        _json(desk, plan)
        return DONE
    _emit_lines(desk.screen, _plan_lines(desk.screen, plan), to_stderr=False)
    return DONE


def _settings_line(settings: dict[str, Any]) -> str:
    raw_morning = settings.get("morning_hour")
    morning_label = (
        _format_hour(raw_morning)
        if isinstance(raw_morning, int)
        and not isinstance(raw_morning, bool)
        and _MIN_MORNING_HOUR <= raw_morning <= _MAX_MORNING_HOUR
        else None
    )
    raw_floor = settings.get("disk_floor_gb")
    disk_floor = (
        float(raw_floor)
        if not isinstance(raw_floor, bool)
        and isinstance(raw_floor, (int, float))
        and math.isfinite(float(raw_floor))
        and _MIN_DISK_FLOOR_GB <= float(raw_floor) <= _MAX_DISK_FLOOR_GB
        else None
    )
    raw_idle = settings.get("only_when_idle")
    only_idle = raw_idle if isinstance(raw_idle, bool) else None
    return hyg_words.night_settings_line(morning_label, disk_floor, only_idle)


async def _settings(desk: Desk) -> int:
    body: dict[str, Any] = {}
    if desk.args.morning is not None:
        body["morning_hour"] = desk.args.morning
    if desk.args.disk_floor is not None:
        body["disk_floor_gb"] = desk.args.disk_floor
    if desk.args.only_when_idle:
        body["only_when_idle"] = True
    elif desk.args.anytime:
        body["only_when_idle"] = False

    if not body:
        raw = await _request(desk.mac.get("/api/night"))
        payload = raw if isinstance(raw, dict) else {}
        settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}
        if desk.args.json:
            _json(desk, settings)
            return DONE
        if line := _settings_line(settings):
            desk.screen.tell(line)
        return DONE

    raw = await _request(desk.mac.patch("/api/night/settings", body))
    updated = raw if isinstance(raw, dict) else {}
    if desk.args.json:
        _json(desk, updated)
        return DONE
    desk.screen.tell(hyg_words.NIGHT_SETTINGS_SAVED)
    if line := _settings_line(updated):
        desk.screen.tell(line)
    return DONE


async def _start(desk: Desk) -> int:
    raw_plan = await _request(desk.mac.get("/api/night/plan"))
    plan = raw_plan if isinstance(raw_plan, dict) else {}
    raw_status = await _request(desk.mac.get("/api/night"))
    status = raw_status if isinstance(raw_status, dict) else {}

    plan_hash = plan.get("plan_hash")
    if not isinstance(plan_hash, str) or not plan_hash.strip():
        raise HygProblem(texts.NIGHT_PLAN_CHANGED)

    shift = status.get("shift") if isinstance(status.get("shift"), dict) else None
    if shift is not None and str(shift.get("state") or "") in ("working", "stopping"):
        raise HygProblem(texts.NIGHT_ALREADY_RUNNING)

    items = _dict_list(plan.get("items"))
    tasks = _dict_list(status.get("tasks"))
    recoverable = [t for t in tasks if str(t.get("state") or "") in _RECOVERABLE_STATES]
    if not items and not recoverable:
        raise HygProblem(texts.NIGHT_NO_TASKS)

    power = status.get("power") if isinstance(status.get("power"), dict) else None
    if bool(status.get("disk_paused")) and (
        power is None
        or power.get("can_start") is False
        or power.get("disk_low_path") is not None
    ):
        reason = (
            _single_line(power.get("reason"))
            if power and power.get("disk_low_path") and power.get("reason")
            else texts.NIGHT_DISK_FULL_PAUSE
        )
        raise HygProblem(reason)
    if power is not None and power.get("can_start") is False:
        raise HygProblem(_single_line(power.get("reason") or texts.NIGHT_DISK_FULL_PAUSE))

    fitting = [it for it in items if it.get("fit") == "fits" and it.get("assigned_agent")]
    if not recoverable and not fitting:
        first_reason = items[0].get("reason") if items else None
        raise HygProblem(_single_line(first_reason or texts.NIGHT_WAIT_NO_AGENT))
    first_agent = (
        recoverable[0].get("assigned_agent")
        or recoverable[0].get("preferred_agent")
        or "local"
        if recoverable
        else fitting[0].get("assigned_agent")
    )
    if (
        str(first_agent) == "local"
        and power is not None
        and power.get("can_start_local") is False
    ):
        raise HygProblem(texts.NIGHT_LOW_MEMORY)

    _emit_lines(desk.screen, _plan_lines(desk.screen, plan, power, recoverable), to_stderr=True)
    if desk.keyboard is None and not reviews(desk):
        raise HygProblem(hyg_words.NIGHT_NEEDS_TERMINAL)

    task_count = len(recoverable) + len(fitting)
    resuming = bool(recoverable)
    try:
        approved = await desk.review(hyg_words.night_start_confirm(task_count, resuming=resuming))
    except EOFError:
        approved = False
    if not approved:
        desk.screen.say(hyg_words.NIGHT_NOTHING_CHANGED)
        return FAILED

    raw_started = await _request(desk.mac.post("/api/night/start", {"plan_hash": plan_hash}))
    started = raw_started if isinstance(raw_started, dict) else {}
    if desk.args.json:
        _json(desk, started)
        return DONE
    desk.screen.tell(hyg_words.night_started(task_count))
    return DONE


async def _pause_or_stop(desk: Desk, *, stop: bool) -> int:
    raw = await _request(desk.mac.post("/api/night/stop", {}) if stop else desk.mac.post("/api/night/pause", {}))
    payload = raw if isinstance(raw, dict) else {}
    if desk.args.json:
        _json(desk, payload)
        return DONE
    state = str(payload.get("status") or "")
    if state == "completed":
        message = hyg_words.NIGHT_SHIFT_FINISHED
    elif stop:
        message = hyg_words.NIGHT_SHIFT_STOPPING if state == "stopping" else hyg_words.NIGHT_SHIFT_STOPPED
    elif state == "stopped":
        message = hyg_words.NIGHT_SHIFT_STOPPED
    else:
        message = hyg_words.NIGHT_SHIFT_PAUSED
    desk.screen.tell(message)
    return DONE


async def _report(desk: Desk, shift_id: str | None) -> int:
    params = {"shift_id": shift_id} if shift_id else None
    raw = await _request(desk.mac.get("/api/night/report", params=params))
    report = raw if isinstance(raw, dict) else {}
    seen_failed = False
    if desk.args.seen:
        target_id = report.get("shift_id") or shift_id
        body = {"shift_id": str(target_id)} if target_id else {}
        seen_raw = await _request(desk.mac.post("/api/night/report/seen", body))
        if isinstance(seen_raw, dict) and seen_raw.get("seen") is True:
            report["is_unread"] = False
        else:
            seen_failed = True
    if desk.args.json:
        _json(desk, report)
        if seen_failed:
            desk.screen.say(desk.screen.bad(hyg_words.NIGHT_REPORT_NOT_MARKED_SEEN))
        return FAILED if seen_failed else DONE
    _render_report(desk.screen, report)
    if desk.args.seen:
        desk.screen.say(
            desk.screen.bad(hyg_words.NIGHT_REPORT_NOT_MARKED_SEEN)
            if seen_failed
            else hyg_words.NIGHT_REPORT_MARKED_SEEN
        )
    return FAILED if seen_failed else DONE


async def night(desk: Desk) -> int:
    check_args(desk.args)
    action, rest = _subcommand(desk.args)
    if action == "status":
        return await _status(desk)
    if action == "plan":
        return await _plan(desk)
    if action == "add":
        return await _add(desk, rest)
    if action == "rm":
        return await _remove(desk, rest[0])
    if action == "reorder":
        return await _reorder(desk, rest)
    if action == "settings":
        return await _settings(desk)
    if action == "start":
        return await _start(desk)
    if action == "pause":
        return await _pause_or_stop(desk, stop=False)
    if action == "stop":
        return await _pause_or_stop(desk, stop=True)
    if action == "report":
        return await _report(desk, rest[0] if rest else None)
    raise HygProblem(hyg_words.NIGHT_USAGE)
