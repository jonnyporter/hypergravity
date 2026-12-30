"""`hyg rules`: list, create, inspect, toggle, run, approve, pause, resume, and inspect history."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import unicodedata
from collections.abc import Awaitable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .. import words as texts
from .. import i18n
from ..platform.names import here
from . import words as hyg_words
from .commands import DONE, FAILED, Desk, reviews
from .mac import HygProblem
from .screen import Screen
from .words import MODE_NAMES, count, moment, one_line, plain, uses_24_hour_clock, when

_OLD_HELPER = here("Update Hypergravity on your Mac to use this command.")
_TIMED_OUT = "Hypergravity timed out."
_DEFAULT_HISTORY_LIMIT = 50
_MAX_HISTORY_LIMIT = 200
_RUN_TIMEOUT_FLOOR = 300
_DEFAULT_RUN_SECONDS = 900
_RUN_TIMEOUT_GRACE = 60
_ALL_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri")
_ATTENTION_REASONS = frozenset(
    {"failed_three_times", "file_changed", "disk_low", "gh_missing", "gh_signed_out"}
)
_SUBCOMMANDS = frozenset(
    {"list", "new", "show", "on", "off", "run", "approve", "pause", "resume", "history", "suggest"}
)
_EXACT_ONE_ARG = {
    "show": hyg_words.RULES_SHOW_USAGE,
    "on": hyg_words.RULES_ON_USAGE,
    "off": hyg_words.RULES_OFF_USAGE,
    "run": hyg_words.RULES_RUN_USAGE,
    "history": hyg_words.RULES_HISTORY_USAGE,
}


def add_parser(
    made: dict[str, tuple[argparse.ArgumentParser, Any]],
    parser_cls: type[argparse.ArgumentParser],
) -> None:
    class _RulesParser(parser_cls):  # type: ignore[valid-type, misc]
        def parse_intermixed_args(
            self,
            args: Sequence[str] | None = None,
            namespace: argparse.Namespace | None = None,
        ) -> argparse.Namespace:
            parsed = super().parse_intermixed_args(args, namespace)
            check_args(parsed)
            return parsed

    parser = _RulesParser(prog="hyg rules", add_help=False, allow_abbrev=False)
    parser.add_argument("what", nargs="*")
    parser.add_argument("-C", "--folder")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--offset", type=int)
    parser.add_argument("--accept", metavar="ID")
    parser.add_argument("--never", metavar="ID")
    parser.add_argument("--later", metavar="ID")
    made["rules"] = (parser, rules)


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
        raise HygProblem(hyg_words.RULES_BAD_ID)
    return raw


def _subcommand(args: argparse.Namespace) -> tuple[str, list[str]]:
    what = list(getattr(args, "what", None) or ())
    if not what:
        return "list", []
    return what[0], what[1:]


def check_args(args: argparse.Namespace) -> None:
    """Rejects bad `hyg rules` subcommands, IDs, and flags before reaching the helper."""
    action, rest = _subcommand(args)
    if action not in _SUBCOMMANDS:
        raise HygProblem(hyg_words.RULES_USAGE)
    limit = getattr(args, "limit", None)
    offset = getattr(args, "offset", None)
    if action != "history" and (limit is not None or offset is not None):
        raise HygProblem(hyg_words.RULES_HISTORY_ONLY_FLAGS)
    accept_id = getattr(args, "accept", None)
    later_id = getattr(args, "later", None)
    never_id = getattr(args, "never", None)
    suggest_flags = [val for val in (accept_id, later_id, never_id) if val is not None]
    if action != "suggest" and suggest_flags:
        raise HygProblem(hyg_words.RULES_SUGGEST_ONLY_FLAGS)

    if action == "suggest":
        if rest:
            raise HygProblem(hyg_words.RULES_SUGGEST_USAGE)
        if len(suggest_flags) > 1:
            raise HygProblem(hyg_words.RULES_SUGGEST_CONFLICT)
        if suggest_flags:
            _require_id(suggest_flags[0])
        return

    if action in ("list", "pause", "resume"):
        if rest:
            usage = {
                "list": hyg_words.RULES_USAGE,
                "pause": hyg_words.RULES_PAUSE_USAGE,
                "resume": hyg_words.RULES_RESUME_USAGE,
            }[action]
            raise HygProblem(usage)
        return
    if action == "new":
        if getattr(args, "json", False) and not " ".join(rest).strip():
            raise HygProblem(hyg_words.RULES_NEW_USAGE)
        return
    if action == "approve":
        if len(rest) not in (1, 2):
            raise HygProblem(hyg_words.RULES_APPROVE_USAGE)
        _require_id(rest[0])
        if len(rest) == 2:
            _require_id(rest[1])
        return
    if len(rest) != 1:
        raise HygProblem(_EXACT_ONE_ARG[action])
    _require_id(rest[0])
    if action == "history":
        if limit is not None and (isinstance(limit, bool) or not (1 <= limit <= _MAX_HISTORY_LIMIT)):
            raise HygProblem(hyg_words.RULES_HISTORY_LIMIT)
        if offset is not None and (isinstance(offset, bool) or offset < 0):
            raise HygProblem(hyg_words.RULES_HISTORY_OFFSET)


async def _request(call: Awaitable[Any]) -> Any:
    try:
        return await call
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            raise HygProblem(hyg_words.RULES_UPDATE_MAC) from exc
        raise


def _json(desk: Desk, value: Any) -> None:
    desk.screen.tell(json.dumps(value, ensure_ascii=False))


def _single_line(value: Any) -> str:
    text = value if isinstance(value, str) else str(value or "")
    return plain(text, strict=True).replace("\n", "\\u000a").replace("\t", "\\u0009").strip(" ")


def _sanitized_block(value: str) -> str:
    return plain(value.replace("\r\n", "\n").replace("\r", "\n"), strict=True)


def _needs_attention(rule: dict[str, Any]) -> bool:
    paused_reason = rule.get("paused_reason") if isinstance(rule.get("paused_reason"), str) else None
    return paused_reason in _ATTENTION_REASONS or bool(rule.get("file_changed"))


def _question_options(step: dict[str, Any]) -> list[str]:
    raw_opts = step.get("options")
    if not isinstance(raw_opts, list):
        return []
    return [opt for opt in raw_opts if isinstance(opt, str) and opt.strip()]


def _is_quiet_run(run: dict[str, Any]) -> bool:
    state = str(run.get("state") or "")
    raw_summary = run.get("summary")
    summary = raw_summary.strip() if isinstance(raw_summary, str) else ""
    return (
        state == "succeeded"
        and not run.get("has_result")
        and summary in ("", texts.RULE_QUIET_NONE)
    )


def _step_timeout_seconds(rule: dict[str, Any], step: dict[str, Any]) -> int:
    spec = rule.get("spec")
    steps = _dict_list(spec.get("steps")) if isinstance(spec, dict) else []
    if not steps:
        return 0
    step_id = step.get("step_id")
    if not isinstance(step_id, str) or not step_id:
        proof = step.get("proof") if isinstance(step.get("proof"), dict) else {}
        raw_proof = proof.get("text")
        if isinstance(raw_proof, str) and raw_proof.strip():
            with contextlib.suppress(ValueError):
                parsed = json.loads(raw_proof)
                if isinstance(parsed, dict) and isinstance(parsed.get("step_id"), str):
                    step_id = parsed["step_id"]
    if isinstance(step_id, str) and step_id:
        for entry in steps:
            if entry.get("id") == step_id:
                return max(0, _int_or_zero(entry.get("timeout_seconds")))
    gate_timeouts = [
        _int_or_zero(entry.get("timeout_seconds"))
        for entry in steps
        if entry.get("kind") == "gate"
    ]
    return max(gate_timeouts, default=0)


def _run_timeout(
    rule: dict[str, Any],
    *,
    step: dict[str, Any] | None = None,
    decision: str | None = None,
) -> float:
    if decision in ("deny", "cancel"):
        return float(_RUN_TIMEOUT_FLOOR)
    spec = rule.get("spec")
    stop = spec.get("stop") if isinstance(spec, dict) and isinstance(spec.get("stop"), dict) else {}
    max_minutes = _int_or_zero(stop.get("max_minutes"))
    base_seconds = max_minutes * 60 if max_minutes > 0 else _DEFAULT_RUN_SECONDS
    extra_seconds = _step_timeout_seconds(rule, step) if step is not None else 0
    return float(max(_RUN_TIMEOUT_FLOOR, base_seconds + extra_seconds + _RUN_TIMEOUT_GRACE))


def _dict_list(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _int_or_zero(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _valid_zone(name: str | None) -> str | None:
    if not name:
        return None
    candidate = name.strip().lstrip(":")
    if not candidate:
        return None
    try:
        ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return candidate


def _local_zone() -> str:
    if tz := _valid_zone(os.environ.get("TZ")):
        return tz
    with contextlib.suppress(OSError):
        target = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in target:
            if tz := _valid_zone(target.rsplit("zoneinfo/", 1)[1]):
                return tz
    tzinfo = datetime.now().astimezone().tzinfo
    if tz := _valid_zone(getattr(tzinfo, "key", None)):
        return tz
    return "UTC"


def _format_slot(stamp: str, zone_name: str | None) -> str:
    at = moment(stamp)
    if at is None:
        return _single_line(stamp)
    if valid := _valid_zone(zone_name):
        at = at.astimezone(ZoneInfo(valid))
    clock = i18n.clock(at, uses_24_hour_clock())
    if i18n.CURRENT_LOCALE.get() != "en":
        return texts.at_a_time(clock, i18n.date(at, False))
    return f"{at:%a %b} {at.day} at {clock}"


def _paused_reason_text(reason: str | None, failures: int = 0) -> str:
    if not reason:
        return ""
    if reason == "failed_three_times":
        return texts.rule_failed_stop(failures or 3)
    if reason == "file_changed":
        return texts.RULE_FILE_CHANGED
    if reason == "disk_low":
        return texts.RULE_DISK_LOW
    if reason == "gh_missing":
        return hyg_words.RULES_GH_MISSING
    if reason == "gh_signed_out":
        return hyg_words.RULES_GH_SIGNED_OUT
    return i18n.t("hyg.rules._paused_reason_text", "Paused ({value1}).", value1=_single_line(reason))


def _spec_from_parts(parts: dict[str, Any]) -> dict[str, Any]:
    spec = dict(parts)
    raw_where = spec.get("where")
    if isinstance(raw_where, dict):
        # Preview attaches `where.project_path`, which rule_from_dict rejects inside `[where]`.
        spec["where"] = {key: value for key, value in raw_where.items() if key != "project_path"}
    return spec


def _format_when(when_data: Any) -> str:
    if not isinstance(when_data, dict):
        return i18n.t("hyg.rules._format_when", "Not set")
    kind = str(when_data.get("kind") or "")
    if kind == "schedule":
        zone = str(when_data.get("zone") or "UTC")
        missed = str(when_data.get("missed_policy") or "once")
        raw_days = when_data.get("days")
        time_text = when_data.get("time")
        if isinstance(raw_days, list) and raw_days and isinstance(time_text, str):
            days = tuple(str(day) for day in raw_days)
            if days == _WEEKDAYS:
                day_label = i18n.t("hyg.rules._format_when.6", "Weekdays")
            elif days == _ALL_DAYS:
                day_label = i18n.t("hyg.rules._format_when.14", "Daily")
            else:
                day_label = ", ".join(_single_line(day).title() for day in days)
            return i18n.t("hyg.rules._format_when.2", "{day_label} at {value2} ({value3}), missed: {value4}", day_label=day_label, value2=_single_line(time_text), value3=_single_line(zone), value4=_single_line(missed))
        fields = [
            f"{name}={_single_line(when_data[name])}"
            for name in ("minute", "hour", "dom", "month", "dow")
            if when_data.get(name) is not None
        ]
        cron_text = " ".join(fields) if fields else "schedule"
        return i18n.t("hyg.rules._format_when.1", "Cron {cron_text} ({value2}), missed: {value3}", cron_text=cron_text, value2=_single_line(zone), value3=_single_line(missed))
    if kind == "local":
        parts = [i18n.t("hyg.rules._format_when.3", "Local event: {value1}", value1=_single_line(when_data.get('event') or ''))]
        if when_data.get("branch"):
            parts.append(i18n.t("hyg.rules._format_when.7", "branch {value1}", value1=_single_line(when_data['branch'])))
        if when_data.get("agent"):
            parts.append(i18n.t("hyg.rules._format_when.8", "agent {value1}", value1=_single_line(when_data['agent'])))
        return ", ".join(parts)
    if kind == "github":
        parts = [i18n.t("hyg.rules._format_when.4", "GitHub: {value1}", value1=_single_line(when_data.get('event') or ''))]
        if when_data.get("interval_seconds") is not None:
            parts.append(i18n.t("hyg.rules._format_when.9", "every {value1} s", value1=_int_or_zero(when_data['interval_seconds'])))
        labels = when_data.get("labels")
        if isinstance(labels, list) and labels:
            parts.append(i18n.t("hyg.rules._format_when.10", "labels: {value1}", value1=', '.join((_single_line(label) for label in labels))))
        if when_data.get("author_filter"):
            parts.append(i18n.t("hyg.rules._format_when.11", "author: {value1}", value1=_single_line(when_data['author_filter'])))
        if when_data.get("branch"):
            parts.append(i18n.t("hyg.rules._format_when.12", "branch {value1}", value1=_single_line(when_data['branch'])))
        return ", ".join(parts)
    if kind == "webhook":
        parts = [i18n.t("hyg.rules._format_when.5", "Web message ({value1})", value1=_single_line(when_data.get('scheme') or 'hmac_v1'))]
        if when_data.get("accept_queued"):
            parts.append(i18n.t("hyg.rules._format_when.13", "accept queued"))
        filters = _dict_list(when_data.get("filters"))
        if filters:
            parts.append(count(len(filters), "filter"))
        return ", ".join(parts)
    return _single_line(kind) or i18n.t("hyg.rules._format_when", "Not set")


def _format_where(where_data: Any) -> str:
    if not isinstance(where_data, dict):
        return i18n.t("hyg.rules._format_where", "Not set")
    place = where_data.get("project_path") or where_data.get("project_rel") or "."
    session = i18n.t("hyg.rules._format_where.1", "same session") if where_data.get("session") == "same" else i18n.t("hyg.rules._format_where.2", "new session")
    copy = i18n.t("hyg.rules._format_where.3", "own copy") if where_data.get("copy", True) else i18n.t("hyg.rules._format_where.4", "project folder")
    return f"{_single_line(place)}, {session}, {copy}"


def _format_who(who_data: Any) -> str:
    if not isinstance(who_data, dict):
        return i18n.t("hyg.rules._format_who", "Not set")
    parts = [_single_line(who_data.get("agent") or "local")]
    model = who_data.get("model")
    if isinstance(model, str) and model and model != "default":
        parts.append(_single_line(model))
    if who_data.get("effort"):
        parts.append(i18n.t("hyg.rules._format_who.1", "effort {value1}", value1=_single_line(who_data['effort'])))
    return ", ".join(parts)


def _format_may_do(may_do_data: Any) -> str:
    if not isinstance(may_do_data, dict):
        return i18n.t("hyg.rules._format_may_do", "Not set")
    mode = may_do_data.get("mode") or "agent"
    parts = [MODE_NAMES.get(mode) or _single_line(mode)]
    commands = may_do_data.get("commands")
    if isinstance(commands, list) and commands:
        parts.append(i18n.t("hyg.rules._format_may_do.1", "commands: {value1}", value1=', '.join((_single_line(cmd) for cmd in commands))))
    paths = may_do_data.get("paths")
    if isinstance(paths, list) and paths:
        parts.append(i18n.t("hyg.rules._format_may_do.2", "paths: {value1}", value1=', '.join((_single_line(path) for path in paths))))
    return ", ".join(parts)


def _format_stop(stop_data: Any) -> str:
    if not isinstance(stop_data, dict):
        return i18n.t("hyg.rules._format_stop.1", "Not set")
    return (
        i18n.t("hyg.rules._format_stop", "{value1} min, usage limit {value2}, {value3} per day, {value4} failures", value1=_int_or_zero(stop_data.get('max_minutes')), value2=f"{_int_or_zero(stop_data.get('max_tokens')):,}", value3=_int_or_zero(stop_data.get('max_runs_per_day')), value4=_int_or_zero(stop_data.get('max_consecutive_failures')))
    )


def _spec_lines(screen: Screen, spec: dict[str, Any]) -> list[str]:
    lines = [
        f"  {screen.dim(hyg_words.RULES_PART_WHEN)}  {_format_when(spec.get('when'))}",
        f"  {screen.dim(hyg_words.RULES_PART_WHERE)}  {_format_where(spec.get('where'))}",
        f"  {screen.dim(hyg_words.RULES_PART_WHO)}  {_format_who(spec.get('who'))}",
        f"  {screen.dim(hyg_words.RULES_PART_MAY_DO)}  {_format_may_do(spec.get('may_do'))}",
        f"  {screen.dim(hyg_words.RULES_PART_STOP)}  {_format_stop(spec.get('stop'))}",
    ]
    steps = _dict_list(spec.get("steps"))
    if steps:
        lines.append(f"  {screen.dim(hyg_words.RULES_PART_STEPS)}")
        for step in steps:
            step_id = _single_line(step.get("id") or "")
            meta = ", ".join(
                part
                for part in (
                    _single_line(step.get("kind") or ""),
                    _single_line(step.get("effect") or ""),
                    i18n.t("hyg.rules._spec_lines.1", "when {value1}", value1=_single_line(step['when'])) if step.get("when") not in (None, "", "always") else "",
                )
                if part
            )
            detail = ""
            multiline: list[str] = []
            if step.get("action"):
                detail = i18n.t("hyg.rules._spec_lines", "action: {value1}", value1=_single_line(step['action']))
            elif step.get("command"):
                detail = _single_line(step["command"])
            elif isinstance(step.get("question"), str) and step["question"]:
                sanitized = _sanitized_block(step["question"])
                if "\n" in sanitized:
                    multiline = sanitized.split("\n")
                else:
                    detail = sanitized
            elif isinstance(step.get("prompt"), str) and step["prompt"]:
                sanitized = _sanitized_block(step["prompt"])
                if "\n" in sanitized:
                    multiline = sanitized.split("\n")
                else:
                    detail = sanitized
            tail = f"  {detail}" if detail else ""
            lines.append(f"    {step_id}  {screen.dim(meta)}{tail}")
            for text_line in multiline:
                lines.append(f"      {text_line}")
    return lines


def _run_mark(screen: Screen, state: str) -> str:
    if state == "succeeded":
        return screen.good("●")
    if state in ("failed", "cancelled", "denied", "uncertain"):
        return screen.bad("×")
    if state in ("running", "waiting_approval", "pending"):
        return screen.accent("◐")
    return screen.dim("○")


def _run_summary_line(run: dict[str, Any]) -> str:
    state = str(run.get("state") or "")
    raw_summary = run.get("summary")
    summary = one_line(_single_line(raw_summary), 80) if isinstance(raw_summary, str) and raw_summary.strip() else ""
    stamp = when(run.get("started_at") if isinstance(run.get("started_at"), str) else None)
    if _is_quiet_run(run):
        parts = [stamp, texts.RULE_QUIET_NONE]
    else:
        parts = [stamp, summary or _single_line(state)]
    return ", ".join(part for part in parts if part)


def _external_budget_note(spec: dict[str, Any] | None) -> str | None:
    if not isinstance(spec, dict):
        return None
    who = spec.get("who")
    agent = who.get("agent") if isinstance(who, dict) else None
    if isinstance(agent, str) and agent and agent != "local":
        return texts.RULE_EXTERNAL_BUDGET
    return None


def _emit_lines(screen: Screen, lines: list[str], *, to_stderr: bool, kind: str = "asked") -> None:
    if to_stderr:
        screen.say("\n".join(lines), kind)
        return
    for line in lines:
        screen.tell(line)


async def _confirm(desk: Desk, prompt: str) -> bool:
    if reviews(desk):
        return await desk.review(prompt)
    if desk.keyboard is None:
        raise HygProblem(hyg_words.RULES_NEEDS_TERMINAL)
    try:
        return await desk.confirm(prompt)
    except EOFError:
        return False


def _render_rule_list(screen: Screen, payload: dict[str, Any]) -> None:
    paused_all = bool(payload.get("paused_all"))
    disk_paused = bool(payload.get("disk_paused"))
    waiting = _dict_list(payload.get("waiting"))
    suggestions = _dict_list(payload.get("suggestions"))
    all_rules = _dict_list(payload.get("rules"))
    counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}

    on_rules = [item for item in all_rules if item.get("enabled") and not _needs_attention(item)]
    paused_rules = [item for item in all_rules if not item.get("enabled") or _needs_attention(item)]
    failures_by_id = {
        item["id"]: _int_or_zero(item.get("consecutive_failures"))
        for item in all_rules
        if isinstance(item.get("id"), str)
    }
    raw_summary = counts.get("summary")
    summary = (
        _single_line(raw_summary)
        if isinstance(raw_summary, str) and raw_summary.strip()
        else texts.rule_summary(len(on_rules), len(waiting), paused_all=paused_all)
    )
    screen.tell(f"{screen.bold(hyg_words.RULES_TITLE)}  {screen.dim(summary)}")
    if paused_all:
        screen.tell(screen.bad(texts.RULE_PAUSED_ALL))
    if disk_paused:
        screen.tell(screen.bad(texts.RULE_DISK_LOW))

    if not waiting and not suggestions and not all_rules:
        screen.tell(screen.dim(hyg_words.RULES_EMPTY))
        return

    if waiting:
        screen.tell(f"\n{screen.bold(hyg_words.RULES_WAITING)}")
        for item in waiting:
            kind = str(item.get("kind") or "")
            title = one_line(_single_line(item.get("title") or item.get("rule_id") or ""), 70)
            if kind == "rule_paused":
                wait_rule_id = item.get("rule_id")
                failures = _int_or_zero(item.get("consecutive_failures")) or (
                    failures_by_id.get(wait_rule_id, 0) if isinstance(wait_rule_id, str) else 0
                )
                reason = _paused_reason_text(
                    item.get("reason") if isinstance(item.get("reason"), str) else None,
                    failures,
                )
                screen.tell(f"{screen.bad('×')} {title}  {screen.dim(reason)}")
            else:
                line = one_line(_single_line(item.get("line") or ""), 80)
                rule_id = _single_line(item.get("rule_id") or "")
                step_run_id = _single_line(item.get("step_run_id") or "")
                screen.tell(f"{screen.accent('◉')} {title}  {screen.dim(line)}")
                if rule_id and step_run_id:
                    screen.tell(f"    {screen.dim(hyg_words.rule_approve_hint(rule_id, step_run_id))}")

    if suggestions:
        screen.tell(f"\n{screen.bold(hyg_words.RULES_SUGGESTIONS)}")
        for item in suggestions:
            sid = _single_line(item.get("id") or "")
            sentence = one_line(_single_line(item.get("sentence") or ""), 70)
            target = _single_line(item.get("target_file") or item.get("target") or "")
            project_name = Path(str(item.get("project_path") or "")).name
            meta = ", ".join(part for part in (target, _single_line(project_name) if project_name else "") if part)
            tail = f"  {screen.dim(meta)}" if meta else ""
            screen.tell(f"{screen.dim('○')} {sid}  {sentence}{tail}")

    for heading, group in ((hyg_words.RULES_ACTIVE, on_rules), (hyg_words.RULES_PAUSED, paused_rules)):
        if not group:
            continue
        screen.tell(f"\n{screen.bold(heading)}")
        id_room = max(len(_single_line(item.get("id") or "")) for item in group)
        for item in group:
            rule_id = _single_line(item.get("id") or "")
            name = one_line(_single_line(item.get("name") or rule_id), 70)
            paused_reason = item.get("paused_reason") if isinstance(item.get("paused_reason"), str) else None
            if _needs_attention(item):
                mark = screen.bad("×")
            elif item.get("enabled"):
                mark = screen.good("●")
            else:
                mark = screen.dim("○")
            screen.tell(f"{mark} {rule_id:<{id_room}}  {name}")
            meta_parts: list[str] = []
            if paused_reason:
                meta_parts.append(_paused_reason_text(paused_reason, _int_or_zero(item.get("consecutive_failures"))))
            elif item.get("file_changed"):
                meta_parts.append(texts.RULE_FILE_CHANGED)
            elif item.get("summary"):
                meta_parts.append(_single_line(item["summary"]))
            if isinstance(item.get("last_run"), dict):
                if last_line := _run_summary_line(item["last_run"]):
                    meta_parts.append(last_line)
            if meta_parts:
                screen.tell(f"    {screen.dim('  '.join(meta_parts))}")


def _preview_lines(screen: Screen, sentence: str, preview: dict[str, Any]) -> list[str]:
    parts = preview.get("parts") if isinstance(preview.get("parts"), dict) else {}
    name = one_line(_single_line(parts.get("name") or "New rule"), 70)
    rule_id = _single_line(parts.get("id") or "")
    header = f"{screen.bold(name)}  {screen.dim(rule_id)}" if rule_id else screen.bold(name)
    lines = [header, screen.dim(_single_line(sentence))]
    lines.extend(_spec_lines(screen, parts))

    when_data = parts.get("when") if isinstance(parts.get("when"), dict) else {}
    zone = when_data.get("zone") if isinstance(when_data.get("zone"), str) else None
    raw_runs = preview.get("last_three_runs")
    if isinstance(raw_runs, list) and raw_runs:
        formatted = ", ".join(_format_slot(str(slot), zone) for slot in raw_runs if isinstance(slot, str))
        if formatted:
            lines.append(f"  {screen.dim(hyg_words.RULES_WOULD_HAVE_RUN)}  {formatted}")
    if dst_note := preview.get("dst_note"):
        lines.append(f"  {screen.dim(_single_line(dst_note))}")
    if parse_note := preview.get("parse_note"):
        lines.append(f"  {screen.bad(_single_line(parse_note))}")
    if budget_note := _external_budget_note(parts):
        lines.append(f"  {screen.dim(budget_note)}")
    lines.append(f"  {screen.dim(hyg_words.RULES_LIMITS_NOTE)}")
    return lines


def _rule_detail_lines(screen: Screen, rule: dict[str, Any]) -> list[str]:
    rule_id = _single_line(rule.get("id") or "")
    name = one_line(_single_line(rule.get("name") or rule_id), 70)
    enabled = bool(rule.get("enabled"))
    paused_reason = rule.get("paused_reason") if isinstance(rule.get("paused_reason"), str) else None
    if _needs_attention(rule):
        mark, state_label = screen.bad("×"), "paused"
    elif enabled:
        mark, state_label = screen.good("●"), "on"
    else:
        mark, state_label = screen.dim("○"), "off"
    lines = [f"{mark} {screen.bold(name)}  {screen.dim(f'{rule_id}, {state_label}')}"]
    if rule.get("summary"):
        lines.append(f"  {screen.dim(_single_line(rule['summary']))}")
    if rule.get("file_path"):
        lines.append(f"  {screen.dim(_single_line(rule['file_path']))}")
    if paused_reason:
        lines.append(f"  {screen.bad(_paused_reason_text(paused_reason, _int_or_zero(rule.get('consecutive_failures'))))}")
    elif rule.get("file_changed"):
        lines.append(f"  {screen.bad(texts.RULE_FILE_CHANGED)}")
    if isinstance(rule.get("diff"), str) and rule["diff"].strip():
        lines.extend(f"  {diff_line}" for diff_line in screen.diff(rule["diff"]))
    elif rule.get("file_changed") and isinstance(rule.get("file_content"), str) and rule["file_content"].strip():
        lines.append(f"  {screen.dim(i18n.t("hyg.rules._rule_detail_lines.5", "File content"))}")
        lines.extend(f"  {content_line}" for content_line in _sanitized_block(rule["file_content"]).split("\n"))
    if isinstance(rule.get("spec"), dict):
        lines.extend(_spec_lines(screen, rule["spec"]))
        if budget_note := _external_budget_note(rule["spec"]):
            lines.append(f"  {screen.dim(budget_note)}")
    if rule.get("hook_url"):
        secret_state = (
            hyg_words.RULES_HOOK_SECRET_SET
            if rule.get("has_webhook_secret")
            else hyg_words.RULES_HOOK_SECRET_MISSING
        )
        lines.append(f"  {screen.dim(i18n.t("hyg.rules._rule_detail_lines", "Web message address"))}  {_single_line(rule['hook_url'])}  {screen.dim(secret_state)}")
    if rule.get("relay_note"):
        lines.append(f"  {screen.dim(_single_line(rule['relay_note']))}")
    if isinstance(rule.get("next_due_at"), str) and rule["next_due_at"]:
        spec = rule.get("spec") if isinstance(rule.get("spec"), dict) else {}
        when_data = spec.get("when") if isinstance(spec.get("when"), dict) else {}
        zone = when_data.get("zone") if isinstance(when_data.get("zone"), str) else None
        lines.append(f"  {screen.dim(i18n.t("hyg.rules._rule_detail_lines.1", "Next run"))}  {_format_slot(rule['next_due_at'], zone)}")
    failures = _int_or_zero(rule.get("consecutive_failures"))
    if failures:
        lines.append(f"  {screen.dim(i18n.t("hyg.rules._rule_detail_lines.2", "Consecutive failures"))}  {failures}")
    if isinstance(rule.get("last_run"), dict):
        lines.append(f"  {screen.dim(i18n.t("hyg.rules._rule_detail_lines.3", "Last run"))}  {_run_summary_line(rule['last_run'])}")
    if isinstance(rule.get("active_run"), dict):
        active = rule["active_run"]
        lines.append(
            f"  {screen.dim(i18n.t("hyg.rules._rule_detail_lines.4", "Current run"))}  {_single_line(active.get('run_id') or '')}  "
            f"{_run_summary_line(active)}"
        )
    for step in _dict_list(rule.get("held_steps")):
        step_id = _single_line(step.get("step_run_id") or "")
        line = _single_line(step.get("line") or "")
        effect = _single_line(step.get("effect") or "")
        lines.append(f"  {screen.accent('◉')} {step_id}  {screen.dim(effect)}  {line}")
        if rule_id and step_id:
            lines.append(f"    {screen.dim(hyg_words.rule_approve_hint(rule_id, step_id))}")
    return lines


def _held_step_lines(screen: Screen, rule_id: str, step: dict[str, Any]) -> list[str]:
    title = one_line(_single_line(step.get("title") or rule_id), 70)
    step_run_id = _single_line(step.get("step_run_id") or "")
    effect = _single_line(step.get("effect") or "")
    why = _single_line(step.get("why") or "")
    sha = _single_line(step.get("payload_sha256") or "")
    meta = ", ".join(part for part in (rule_id, step_run_id, why, effect) if part)
    lines = [f"{screen.bold(title)}  {screen.dim(meta)}"]
    if line := step.get("line"):
        lines.append(_single_line(line))
    if sha:
        lines.append(f"{screen.dim(i18n.t("hyg.rules._held_step_lines", "Payload SHA-256"))}  {sha}")
    proof = step.get("proof") if isinstance(step.get("proof"), dict) else {}
    raw_proof = proof.get("text")
    if isinstance(raw_proof, str) and raw_proof.strip():
        lines.append(screen.dim(hyg_words.DECISIONS_PROOF))
        for proof_line in plain(raw_proof, strict=True).split("\n"):
            lines.append(f"  {proof_line}")
    if step.get("why") == "question":
        for idx, opt in enumerate(_question_options(step), 1):
            lines.append(f"  {screen.accent(str(idx))} {_single_line(opt)}")
    if step.get("is_uncertain") or step.get("why") == "uncertain":
        lines.append(screen.bad(texts.RULE_UNCERTAIN))
    return lines


def _render_run(screen: Screen, rule_id: str, run: dict[str, Any]) -> None:
    run_id = _single_line(run.get("run_id") or "")
    state = str(run.get("state") or "")
    trigger = _single_line(run.get("trigger_kind") or "")
    tokens = _int_or_zero(run.get("tokens_used"))
    summary = _run_summary_line(run)
    quiet = _is_quiet_run(run)
    mark = _run_mark(screen, state)
    if quiet:
        tail = f"  {screen.dim(trigger)}" if trigger else ""
        screen.tell(f"{mark} {summary}{tail}")
        return
    meta_parts = [run_id, _single_line(state), trigger]
    if tokens:
        meta_parts.append(i18n.t("hyg.rules._render_run", "{tokens} tokens", tokens=i18n.number(tokens)))
    meta = ", ".join(part for part in meta_parts if part)
    screen.tell(f"{mark} {summary}  {screen.dim(meta)}")
    for step in _dict_list(run.get("steps")):
        step_state = str(step.get("state") or "")
        step_id = _single_line(step.get("step_id") or step.get("step_run_id") or "")
        step_run_id = _single_line(step.get("step_run_id") or "")
        step_meta = ", ".join(
            part
            for part in (
                _single_line(step.get("kind") or ""),
                _single_line(step.get("effect") or ""),
                _single_line(step_state),
            )
            if part
        )
        error = f"  {screen.bad(_single_line(step['error']))}" if step.get("error") else ""
        screen.tell(f"    {step_id}  {screen.dim(step_meta)}{error}")
        if step_state in ("waiting_approval", "uncertain") and rule_id and step_run_id:
            screen.tell(f"      {screen.dim(hyg_words.rule_approve_hint(rule_id, step_run_id))}")


async def _list_rules(desk: Desk) -> int:
    raw = await _request(desk.mac.get("/api/rules"))
    payload = raw if isinstance(raw, dict) else {}
    if desk.args.json:
        _json(desk, payload)
        return DONE
    _render_rule_list(desk.screen, payload)
    return DONE


async def _new_rule(desk: Desk, words_list: list[str]) -> int:
    sentence = " ".join(words_list).strip()
    if not sentence:
        if desk.keyboard is None or desk.args.json:
            raise HygProblem(hyg_words.RULES_NEW_USAGE)
        desk.screen.say(desk.screen.bold(hyg_words.RULES_NEW_PROMPT), "asked")
        try:
            sentence = (await desk.keyboard.line(or_empty=True)).strip()
        except EOFError:
            desk.screen.say(hyg_words.RULES_NOTHING_CHANGED)
            return FAILED
        if not sentence:
            raise HygProblem(hyg_words.RULES_NEW_USAGE)

    folder = str(desk.folder)
    zone = _local_zone()
    raw_preview = await _request(
        desk.mac.post(
            "/api/rules/preview",
            {"sentence": sentence, "project_path": folder, "zone": zone},
        )
    )
    preview = raw_preview if isinstance(raw_preview, dict) else {}
    parts = preview.get("parts") if isinstance(preview.get("parts"), dict) else {}
    recognized = bool(preview.get("recognized")) and isinstance(parts.get("when"), dict)
    if not recognized:
        if desk.args.json:
            _json(desk, preview)
        else:
            _emit_lines(desk.screen, _preview_lines(desk.screen, sentence, preview), to_stderr=False)
        return FAILED

    _emit_lines(desk.screen, _preview_lines(desk.screen, sentence, preview), to_stderr=True)
    if not await _confirm(desk, hyg_words.RULES_NEW_CONFIRM):
        desk.screen.say(hyg_words.RULES_NOTHING_CHANGED)
        return FAILED

    spec = _spec_from_parts(parts)
    raw_created = await _request(
        desk.mac.post(
            "/api/rules",
            {"project_path": folder, "spec": spec, "confirm": True, "enabled": True},
        )
    )
    created = raw_created if isinstance(raw_created, dict) else {}
    if desk.args.json:
        _json(desk, created)
        return DONE
    _emit_lines(desk.screen, _rule_detail_lines(desk.screen, created), to_stderr=False)
    secret = created.get("webhook_secret")
    if isinstance(secret, str) and secret:
        desk.screen.say(f"{desk.screen.bold(hyg_words.RULES_WEBHOOK_SECRET_ONCE)}\n{secret}")
    return DONE


async def _show_rule(desk: Desk, rule_id: str) -> int:
    raw = await _request(desk.mac.get(f"/api/rules/{quote(rule_id, safe='')}"))
    rule = raw if isinstance(raw, dict) else {}
    if desk.args.json:
        _json(desk, rule)
        return DONE
    _emit_lines(desk.screen, _rule_detail_lines(desk.screen, rule), to_stderr=False)
    return DONE


async def _turn_on_rule(desk: Desk, rule_id: str) -> int:
    encoded = quote(rule_id, safe="")
    raw = await _request(desk.mac.get(f"/api/rules/{encoded}"))
    rule = raw if isinstance(raw, dict) else {}
    current_hash = rule.get("current_hash")
    if not isinstance(current_hash, str) or not current_hash:
        raise HygProblem(texts.RULE_FILE_CHANGED)
    name = one_line(_single_line(rule.get("name") or rule_id), 70)
    _emit_lines(desk.screen, _rule_detail_lines(desk.screen, rule), to_stderr=True)
    if not await _confirm(desk, hyg_words.rule_turn_on_confirm(name)):
        desk.screen.say(hyg_words.RULES_NOTHING_CHANGED)
        return FAILED

    raw_updated = await _request(
        desk.mac.post(
            f"/api/rules/{encoded}/enable",
            {"enabled": True, "expected_hash": current_hash},
        )
    )
    updated = raw_updated if isinstance(raw_updated, dict) else {}
    if desk.args.json:
        _json(desk, updated)
        return DONE
    desk.screen.tell(hyg_words.rule_turned_on(name))
    return DONE


async def _turn_off_rule(desk: Desk, rule_id: str) -> int:
    raw_updated = await _request(
        desk.mac.post(
            f"/api/rules/{quote(rule_id, safe='')}/enable",
            {"enabled": False, "expected_hash": None},
        )
    )
    updated = raw_updated if isinstance(raw_updated, dict) else {}
    if desk.args.json:
        _json(desk, updated)
        return DONE
    name = one_line(_single_line(updated.get("name") or rule_id), 70)
    desk.screen.tell(hyg_words.rule_turned_off(name))
    return DONE


async def _run_rule(desk: Desk, rule_id: str) -> int:
    encoded = quote(rule_id, safe="")
    raw = await _request(desk.mac.get(f"/api/rules/{encoded}"))
    rule = raw if isinstance(raw, dict) else {}
    if rule.get("file_changed") or rule.get("paused_reason") == "file_changed":
        raise HygProblem(texts.RULE_FILE_CHANGED)
    paused_reason = rule.get("paused_reason") if isinstance(rule.get("paused_reason"), str) else None
    if paused_reason:
        raise HygProblem(_paused_reason_text(paused_reason, _int_or_zero(rule.get("consecutive_failures"))))
    if not rule.get("enabled"):
        raise HygProblem(texts.RULE_TURN_ON_FIRST)

    name = one_line(_single_line(rule.get("name") or rule_id), 70)
    _emit_lines(desk.screen, _rule_detail_lines(desk.screen, rule), to_stderr=True)
    if not await _confirm(desk, hyg_words.rule_run_confirm(name)):
        desk.screen.say(hyg_words.RULES_NOTHING_CHANGED)
        return FAILED

    try:
        raw_result = await _request(
            desk.mac.post(
                f"/api/rules/{encoded}/run",
                {"confirm": True},
                limit=_run_timeout(rule),
            )
        )
    except HygProblem as exc:
        if exc.matches("timeout", _TIMED_OUT):
            raise HygProblem(hyg_words.rule_timed_out(rule_id)) from exc
        raise
    result = raw_result if isinstance(raw_result, dict) else {}
    run = result.get("run") if isinstance(result.get("run"), dict) else {}
    if desk.args.json:
        _json(desk, result)
    elif run:
        _render_run(desk.screen, rule_id, run)
    state = run.get("state")
    return DONE if state in (None, "succeeded", "waiting_approval") else FAILED


async def _prompt_decision(desk: Desk, step: dict[str, Any]) -> tuple[str, str | None] | None:
    """Return `(decision, answer)` or `None` when the person quits."""
    if desk.keyboard is None:
        raise HygProblem(hyg_words.RULES_NEEDS_TERMINAL)
    screen = desk.screen
    is_uncertain = bool(step.get("is_uncertain")) or step.get("why") == "uncertain"
    if is_uncertain:
        prompt = (
            f"{screen.accent('m')} {screen.dim(i18n.t("hyg.rules._prompt_decision.4", "mark done"))}  "
            f"{screen.accent('c')} {screen.dim(i18n.t("hyg.rules._prompt_decision.5", "cancel run"))}  "
            f"{screen.accent('q')} {screen.dim(i18n.t("hyg.rules._prompt_decision.6", "quit"))}"
        )
        screen.say(prompt, "asked")
        screen.is_asking = True
        try:
            choice = await desk.keyboard.key("mcq")
        except EOFError:
            return None
        finally:
            screen.is_asking = False
        if choice == "m":
            return "mark_done", None
        if choice == "c":
            return "cancel", None
        return None

    if step.get("why") == "question":
        options = _question_options(step)
        allow_custom = step.get("allow_custom") is True
        if not allow_custom and 1 <= len(options) <= 9:
            hint = hyg_words.rule_question_hint(len(options), allow_custom=False)
            screen.say(screen.dim(hint), "asked")
            screen.is_asking = True
            try:
                choice = await desk.keyboard.key("123456789"[: len(options)] + "ncq")
            except EOFError:
                return None
            finally:
                screen.is_asking = False
            if choice == "q":
                return None
            if choice == "n":
                return "deny", None
            if choice == "c":
                return "cancel", None
            return "allow", options[int(choice) - 1]
        if options or allow_custom:
            hint = hyg_words.rule_question_hint(len(options), allow_custom=allow_custom)
            screen.say(screen.dim(hint), "asked")
            while True:
                screen.is_asking = True
                try:
                    raw = (await desk.keyboard.line(or_empty=True)).strip()
                except EOFError:
                    return None
                finally:
                    screen.is_asking = False
                if not raw:
                    continue
                if raw.isdecimal() and 1 <= int(raw) <= len(options):
                    return "allow", options[int(raw) - 1]
                low = raw.lower()
                if low == "q":
                    return None
                if low == "n":
                    return "deny", None
                if low == "c":
                    return "cancel", None
                if allow_custom:
                    return "allow", raw
                screen.say(screen.dim(hyg_words.DECISION_QUESTION_INVALID), "asked")
        prompt = (
            f"{screen.accent('n')} {screen.dim(i18n.t("hyg.rules._prompt_decision.7", "deny"))}  "
            f"{screen.accent('c')} {screen.dim(i18n.t("hyg.rules._prompt_decision.8", "cancel run"))}  "
            f"{screen.accent('q')} {screen.dim(i18n.t("hyg.rules._prompt_decision.9", "quit"))}"
        )
        screen.say(prompt, "asked")
        screen.is_asking = True
        try:
            choice = await desk.keyboard.key("ncq")
        except EOFError:
            return None
        finally:
            screen.is_asking = False
        if choice == "n":
            return "deny", None
        if choice == "c":
            return "cancel", None
        return None

    prompt = (
        f"{screen.accent('y')} {screen.dim(i18n.t("hyg.rules._prompt_decision", "allow"))}  "
        f"{screen.accent('n')} {screen.dim(i18n.t("hyg.rules._prompt_decision.1", "deny"))}  "
        f"{screen.accent('c')} {screen.dim(i18n.t("hyg.rules._prompt_decision.2", "cancel run"))}  "
        f"{screen.accent('q')} {screen.dim(i18n.t("hyg.rules._prompt_decision.3", "quit"))}"
    )
    screen.say(prompt, "asked")
    screen.is_asking = True
    try:
        choice = await desk.keyboard.key("yncq")
    except EOFError:
        return None
    finally:
        screen.is_asking = False
    if choice == "y":
        return "allow", None
    if choice == "n":
        return "deny", None
    if choice == "c":
        return "cancel", None
    return None


async def _approve_step(desk: Desk, rule_id: str, step_run_id: str | None) -> int:
    encoded_rule = quote(rule_id, safe="")
    raw = await _request(desk.mac.get(f"/api/rules/{encoded_rule}"))
    rule = raw if isinstance(raw, dict) else {}
    held_steps = _dict_list(rule.get("held_steps"))
    if step_run_id is not None:
        step = next((item for item in held_steps if item.get("step_run_id") == step_run_id), None)
        if step is None:
            raise HygProblem(hyg_words.rule_step_not_found(step_run_id, rule_id))
    elif not held_steps:
        raise HygProblem(hyg_words.RULES_NO_HELD_STEPS)
    elif len(held_steps) > 1:
        ids = [_single_line(item.get("step_run_id") or "") for item in held_steps]
        raise HygProblem(hyg_words.rule_multiple_held_steps(rule_id, ids))
    else:
        step = held_steps[0]

    target_step_id = step.get("step_run_id")
    if not isinstance(target_step_id, str) or not _safe_id(target_step_id):
        raise HygProblem(texts.RULE_DECISION_CONFLICT)
    payload_sha256 = step.get("payload_sha256")
    if not isinstance(payload_sha256, str) or not payload_sha256.strip():
        raise HygProblem(texts.RULE_DECISION_CONFLICT)

    _emit_lines(desk.screen, _held_step_lines(desk.screen, rule_id, step), to_stderr=True)
    chosen = await _prompt_decision(desk, step)
    if chosen is None:
        desk.screen.say(hyg_words.RULES_NOTHING_CHANGED)
        return FAILED

    decision, answer = chosen
    body: dict[str, Any] = {"decision": decision, "payload_sha256": payload_sha256}
    if answer is not None:
        body["answer"] = answer
    encoded_step = quote(target_step_id, safe="")
    try:
        raw_result = await _request(
            desk.mac.post(
                f"/api/rules/{encoded_rule}/steps/{encoded_step}/decide",
                body,
                limit=_run_timeout(rule, step=step, decision=decision),
            )
        )
    except HygProblem as exc:
        if exc.matches("timeout", _TIMED_OUT):
            raise HygProblem(hyg_words.rule_timed_out(rule_id)) from exc
        raise
    result = raw_result if isinstance(raw_result, dict) else {}
    run = result.get("run") if isinstance(result.get("run"), dict) else {}
    if desk.args.json:
        _json(desk, result)
    else:
        desk.screen.tell(hyg_words.rule_decision_sent(decision, rule_id))
        if run:
            _render_run(desk.screen, rule_id, run)
    if decision in ("deny", "cancel"):
        return DONE
    state = run.get("state")
    return DONE if state in (None, "succeeded", "waiting_approval") else FAILED


async def _pause_all(desk: Desk, *, paused: bool) -> int:
    if not paused and not await _confirm(desk, hyg_words.RULES_RESUME_CONFIRM):
        desk.screen.say(hyg_words.RULES_NOTHING_CHANGED)
        return FAILED
    raw = await _request(desk.mac.post("/api/rules/pause-all", {"paused": paused}))
    payload = raw if isinstance(raw, dict) else {"paused_all": paused, "disk_paused": False}
    if desk.args.json:
        _json(desk, payload)
        return DONE
    if payload.get("paused_all"):
        desk.screen.tell(texts.RULE_PAUSED_ALL)
    else:
        desk.screen.tell(hyg_words.RULES_RESUMED_ALL)
    if payload.get("disk_paused"):
        desk.screen.tell(desk.screen.bad(texts.RULE_DISK_LOW))
    return DONE


async def _history(desk: Desk, rule_id: str) -> int:
    limit = _DEFAULT_HISTORY_LIMIT if desk.args.limit is None else desk.args.limit
    offset = 0 if desk.args.offset is None else desk.args.offset
    raw = await _request(
        desk.mac.get(
            f"/api/rules/{quote(rule_id, safe='')}/runs",
            params={"limit": limit, "offset": offset},
        )
    )
    payload = raw if isinstance(raw, dict) else {}
    if desk.args.json:
        _json(desk, payload)
        return DONE
    runs = _dict_list(payload.get("runs"))
    if not runs:
        desk.screen.tell(desk.screen.dim(hyg_words.RULES_HISTORY_EMPTY))
        return DONE
    for run in runs:
        _render_run(desk.screen, rule_id, run)
    return DONE


def _format_source_date(stamp: Any) -> str:
    if not isinstance(stamp, str) or not stamp.strip():
        return ""
    at = moment(stamp)
    if at is None:
        return ""
    return i18n.date(at, False)


def _suggestion_lines(screen: Screen, item: dict[str, Any], *, include_hint: bool = True) -> list[str]:
    sid = _single_line(item.get("id") or "")
    target_file = _single_line(item.get("target_file") or item.get("target") or "")
    sentence_text = _single_line(item.get("sentence") or "")
    raw_project = str(item.get("project_path") or "").strip()
    project_name = _single_line(Path(raw_project).name or raw_project) if raw_project else ""
    heading = screen.bold(hyg_words.rule_suggestion_heading(project_name))
    lines = [f"{heading}  {screen.dim(sid)}" if sid else heading]
    lines.append(hyg_words.rule_suggestion_add_to(target_file or "rule", sentence_text))

    evidence = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
    sources = _dict_list(evidence.get("sources"))
    if sources:
        formatted: list[str] = []
        for src in sources:
            title = one_line(_single_line(src.get("title") or src.get("session_id") or ""), 40)
            if not title:
                continue
            date_text = _format_source_date(src.get("at"))
            formatted.append(f"{title} ({date_text})" if date_text else title)
        if formatted:
            lines.append(screen.dim(f"{hyg_words.RULES_SUGGEST_FROM}: {', '.join(formatted)}"))
    elif isinstance(evidence.get("reason"), str) and evidence["reason"].strip():
        lines.append(screen.dim(_single_line(evidence["reason"])))

    diff_preview = item.get("diff_preview")
    if isinstance(diff_preview, str) and diff_preview.strip():
        lines.extend(f"  {diff_line}" for diff_line in screen.diff(diff_preview))
    if include_hint and sid:
        lines.append(screen.dim(hyg_words.rule_suggestion_hint(sid)))
    return lines


async def _fetch_suggestions(desk: Desk) -> list[dict[str, Any]]:
    params = {"path": str(desk.folder)} if getattr(desk.args, "folder", None) is not None else None
    raw = await _request(desk.mac.get("/api/rules/suggestions", params=params))
    payload = raw if isinstance(raw, dict) else {}
    return _dict_list(payload.get("suggestions"))


async def _suggest(desk: Desk) -> int:
    accept_id = getattr(desk.args, "accept", None)
    later_id = getattr(desk.args, "later", None)
    never_id = getattr(desk.args, "never", None)

    if accept_id is not None:
        suggestions = await _fetch_suggestions(desk)
        item = next((entry for entry in suggestions if entry.get("id") == accept_id), None)
        if item is None:
            raise HygProblem(hyg_words.rule_suggestion_not_found(accept_id))
        if "current_hash" not in item:
            raise HygProblem(texts.RULE_TARGET_CHANGED)
        expected_hash = item["current_hash"]
        if expected_hash is not None and (not isinstance(expected_hash, str) or not expected_hash.strip()):
            raise HygProblem(texts.RULE_TARGET_CHANGED)
        target_file = _single_line(item.get("target_file") or item.get("target") or "")
        _emit_lines(desk.screen, _suggestion_lines(desk.screen, item, include_hint=False), to_stderr=True)
        if not await _confirm(desk, hyg_words.rule_suggestion_accept_confirm(target_file)):
            desk.screen.say(hyg_words.RULES_NOTHING_CHANGED)
            return FAILED
        raw_result = await _request(
            desk.mac.post(
                f"/api/rules/suggestions/{quote(accept_id, safe='')}/accept",
                {"confirm": True, "expected_hash": expected_hash},
            )
        )
        result = raw_result if isinstance(raw_result, dict) else {}
        if desk.args.json:
            _json(desk, result)
            return DONE
        saved_rule = result.get("rule") if isinstance(result.get("rule"), dict) else None
        if isinstance(result.get("target_file"), str) and result["target_file"].strip():
            desk.screen.tell(hyg_words.rule_suggestion_accepted(_single_line(result["target_file"])))
        elif saved_rule is not None:
            rid = _single_line(saved_rule.get("id") or "")
            name = one_line(_single_line(saved_rule.get("name") or rid), 70)
            desk.screen.tell(hyg_words.rule_suggestion_rule_saved(name, rid))
        else:
            desk.screen.tell(hyg_words.rule_suggestion_accepted(target_file or "rule"))
        secret = result.get("webhook_secret")
        if isinstance(secret, str) and secret:
            desk.screen.say(f"{desk.screen.bold(hyg_words.RULES_WEBHOOK_SECRET_ONCE)}\n{secret}")
        return DONE

    if later_id is not None:
        if getattr(desk.args, "folder", None) is not None:
            suggestions = await _fetch_suggestions(desk)
            if not any(entry.get("id") == later_id for entry in suggestions):
                raise HygProblem(hyg_words.rule_suggestion_not_found(later_id))
        raw_result = await _request(
            desk.mac.post(f"/api/rules/suggestions/{quote(later_id, safe='')}/snooze", {})
        )
        result = raw_result if isinstance(raw_result, dict) else {}
        if desk.args.json:
            _json(desk, result)
            return DONE
        desk.screen.tell(hyg_words.RULES_SUGGEST_SNOOZED)
        return DONE

    if never_id is not None:
        if getattr(desk.args, "folder", None) is not None:
            suggestions = await _fetch_suggestions(desk)
            if not any(entry.get("id") == never_id for entry in suggestions):
                raise HygProblem(hyg_words.rule_suggestion_not_found(never_id))
        raw_result = await _request(
            desk.mac.post(
                f"/api/rules/suggestions/{quote(never_id, safe='')}/never",
                {"reason": "never"},
            )
        )
        result = raw_result if isinstance(raw_result, dict) else {}
        if desk.args.json:
            _json(desk, result)
            return DONE
        desk.screen.tell(hyg_words.RULES_SUGGEST_MUTED)
        return DONE

    params = {"path": str(desk.folder)} if getattr(desk.args, "folder", None) is not None else None
    raw = await _request(desk.mac.get("/api/rules/suggestions", params=params))
    payload = raw if isinstance(raw, dict) else {"suggestions": []}
    if desk.args.json:
        _json(desk, payload)
        return DONE
    suggestions = _dict_list(payload.get("suggestions"))
    if not suggestions:
        desk.screen.tell(desk.screen.dim(hyg_words.RULES_SUGGESTIONS_EMPTY))
        return DONE
    for idx, item in enumerate(suggestions):
        if idx:
            desk.screen.tell("")
        _emit_lines(desk.screen, _suggestion_lines(desk.screen, item), to_stderr=False)
    return DONE


async def rules(desk: Desk) -> int:
    check_args(desk.args)
    action, rest = _subcommand(desk.args)
    if action == "list":
        return await _list_rules(desk)
    if action == "new":
        return await _new_rule(desk, rest)
    if action == "show":
        return await _show_rule(desk, rest[0])
    if action == "on":
        return await _turn_on_rule(desk, rest[0])
    if action == "off":
        return await _turn_off_rule(desk, rest[0])
    if action == "run":
        return await _run_rule(desk, rest[0])
    if action == "approve":
        return await _approve_step(desk, rest[0], rest[1] if len(rest) == 2 else None)
    if action == "pause":
        return await _pause_all(desk, paused=True)
    if action == "resume":
        return await _pause_all(desk, paused=False)
    if action == "history":
        return await _history(desk, rest[0])
    if action == "suggest":
        return await _suggest(desk)
    raise HygProblem(hyg_words.RULES_USAGE)
