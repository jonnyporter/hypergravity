"""`hyg decisions`: step through waiting decisions across all projects."""

from __future__ import annotations

from .. import i18n

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from ..platform.names import here
from . import words as hyg_words
from .commands import DONE, FAILED, Desk, _until_text
from .mac import HygProblem
from .screen import Screen
from .words import one_line, plain

_OLD_HELPER = here("Update Hypergravity on your Mac to use this command.")
_MAX_DIFF_LINES = 12
_RULE_KEYS = ("rule_id", "step_run_id", "payload_sha256", "effect", "is_uncertain")
_RULE_WHYS = frozenset({"rule_step", "external_once", "change_rule", "uncertain"})
_SAFE_RULE_EFFECTS = frozenset({"read_only", "local_copy"})
_REVIEW_RULE_WHYS = frozenset({"external_once", "change_rule", "uncertain", "secret", "lost", "tests_bent"})
_REVIEW_PROOF_KINDS = frozenset({"diff", "secret", "lost"})
_DEFER_WHYS = frozenset({"secret", "lost", "tests_bent", "external_once", "change_rule", "uncertain"})
_EXECUTABLE_SESSION_DOS = frozenset({"fix_checks", "fix_clash", "go_on", "retry", "switch", "wait"})


@dataclass(frozen=True)
class _Target:
    method: str
    path: str
    body: dict[str, Any]
    done_text: str
    is_rule: bool = False


@dataclass(frozen=True)
class _Plan:
    title: str
    is_rule: bool
    is_question: bool
    defer_reason: str | None
    yes: _Target | None
    yes_label: str
    no: _Target | None
    no_label: str
    can_later: bool
    question_id: str
    options: list[str]
    allow_custom: bool


def _raw_str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _single_line(value: str) -> str:
    # Escape control and line-break characters before any splitting so display stays one line.
    return plain(value, strict=True).replace("\n", "\\u000a").replace("\t", "\\u0009").strip(" ")


def _safe_id(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = value.strip()
    if not cleaned or cleaned in (".", "..") or cleaned != value:
        return ""
    return cleaned


def _actions(item: dict[str, Any]) -> list[dict[str, Any]]:
    raw = item.get("actions")
    if not isinstance(raw, list):
        return []
    return [entry for entry in raw if isinstance(entry, dict) and isinstance(entry.get("do"), str)]


def _is_rule_item(item: dict[str, Any]) -> bool:
    if any(item.get(key) not in (None, False, "") for key in _RULE_KEYS):
        return True
    return _text(item.get("why")) in _RULE_WHYS


def _later_timestamp(now: datetime | None = None) -> str:
    target = (now or datetime.now(UTC)).astimezone(UTC) + timedelta(hours=1)
    if target.microsecond:
        target = target.replace(microsecond=0) + timedelta(seconds=1)
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


def _title_of(item: dict[str, Any]) -> str:
    raw_title = _raw_str(item.get("title"))
    raw = raw_title if raw_title.strip(" \t\n") else (_text(item.get("why")) or "Decision")
    return one_line(_single_line(raw), 80)


def _plan_of(item: dict[str, Any]) -> _Plan:
    title = _title_of(item)
    why = _text(item.get("why"))
    session_id = _safe_id(item.get("session_id"))
    is_rule = _is_rule_item(item)
    asks = item.get("asks") if isinstance(item.get("asks"), dict) else {}
    asks_id = _safe_id(asks.get("id"))
    proof = item.get("proof") if isinstance(item.get("proof"), dict) else {}
    proof_kind = _text(proof.get("kind"))
    proof_text = proof.get("text") if isinstance(proof.get("text"), str) else ""
    actions = _actions(item)
    can_decide = item.get("can_decide") is True
    can_later = bool(session_id) and not is_rule
    must_read = _text(item.get("must_read_reason"))
    defer_fallback = must_read or (
        hyg_words.DECISION_RULE_UNCERTAIN
        if bool(item.get("is_uncertain")) or why == "uncertain"
        else hyg_words.DECISION_MUST_REVIEW
    )

    if why == "question":
        question_id = _safe_id(item.get("question_id"))
        raw_opts = item.get("options") if isinstance(item.get("options"), list) else []
        options = [opt for opt in raw_opts if isinstance(opt, str) and opt.strip()]
        # Fail closed when an older or partial payload omits `allow_custom` or carries an unsafe effect.
        allow_custom = item.get("allow_custom") is True
        rule_blocked = is_rule and (
            bool(item.get("is_uncertain"))
            or _text(item.get("effect")) not in _SAFE_RULE_EFFECTS
            or not all(_safe_id(item.get(field)) for field in ("rule_id", "step_run_id", "payload_sha256"))
        )
        defer_reason = (
            defer_fallback
            if (
                not can_decide
                or rule_blocked
                or proof_kind in _REVIEW_PROOF_KINDS
                or asks.get("at_stake") is True
                or not question_id
                or (not options and not allow_custom)
            )
            else None
        )
        return _Plan(
            title=title,
            is_rule=is_rule,
            is_question=True,
            defer_reason=defer_reason,
            yes=None,
            yes_label="",
            no=None,
            no_label="",
            can_later=can_later,
            question_id=question_id,
            options=options,
            allow_custom=allow_custom,
        )

    if is_rule:
        rule_id = _safe_id(item.get("rule_id"))
        step_run_id = _safe_id(item.get("step_run_id"))
        payload_sha256 = _safe_id(item.get("payload_sha256"))
        effect = _text(item.get("effect"))
        is_uncertain = bool(item.get("is_uncertain"))
        has_target = bool(rule_id and step_run_id and payload_sha256)
        rule_path = (
            f"/api/rules/{quote(rule_id, safe='')}/steps/{quote(step_run_id, safe='')}/decide"
            if has_target
            else ""
        )
        no_target: _Target | None = None
        no_label = ""
        if has_target:
            cancel_act = next((a for a in actions if a["do"] == "cancel"), None)
            deny_act = next((a for a in actions if a["do"] in ("deny", "refuse")), None)
            if cancel_act is not None and (is_uncertain or deny_act is None):
                no_target = _Target(
                    "POST",
                    rule_path,
                    {"decision": "cancel", "payload_sha256": payload_sha256},
                    hyg_words.decision_canceled(title),
                    is_rule=True,
                )
                no_label = "cancel"
            elif deny_act is not None:
                no_target = _Target(
                    "POST",
                    rule_path,
                    {"decision": "deny", "payload_sha256": payload_sha256},
                    hyg_words.decision_denied(title),
                    is_rule=True,
                )
                no_label = "deny"
        allow_act = next((a for a in actions if a["do"] == "allow"), None)
        must_defer = (
            not can_decide
            or is_uncertain
            or effect not in _SAFE_RULE_EFFECTS
            or why in _REVIEW_RULE_WHYS
            or proof_kind in _REVIEW_PROOF_KINDS
            or not has_target
            or allow_act is None
            or allow_act.get("irreversible") is True
        )
        yes_target = (
            None
            if must_defer
            else _Target(
                "POST",
                rule_path,
                {"decision": "allow", "payload_sha256": payload_sha256},
                hyg_words.decision_allowed(title),
                is_rule=True,
            )
        )
        return _Plan(
            title=title,
            is_rule=True,
            is_question=False,
            defer_reason=defer_fallback if must_defer else None,
            yes=yes_target,
            yes_label="allow" if yes_target is not None else "",
            no=no_target,
            no_label=no_label,
            can_later=False,
            question_id="",
            options=[],
            allow_custom=False,
        )

    do_path = f"/api/sessions/{quote(session_id, safe='')}/do" if session_id else ""

    if why == "approval":
        has_target = bool(session_id and asks_id)
        refuse_act = next((a for a in actions if a["do"] in ("refuse", "deny")), None)
        allow_act = next((a for a in actions if a["do"] == "allow"), None)
        no_target = (
            _Target(
                "POST",
                do_path,
                {"do": "refuse", "why": "approval", "asks": asks_id},
                hyg_words.decision_denied(title),
            )
            if has_target and refuse_act is not None
            else None
        )
        must_defer = (
            not can_decide
            or asks.get("at_stake") is not False
            or asks.get("fits_banner") is not True
            or proof_kind != "command"
            or not proof_text.strip()
            or not has_target
            or allow_act is None
            or allow_act.get("irreversible") is True
        )
        yes_target = (
            None
            if must_defer
            else _Target(
                "POST",
                do_path,
                {"do": "allow", "why": "approval", "asks": asks_id},
                hyg_words.decision_allowed(title),
            )
        )
        return _Plan(
            title=title,
            is_rule=False,
            is_question=False,
            defer_reason=defer_fallback if must_defer else None,
            yes=yes_target,
            yes_label="allow" if yes_target is not None else "",
            no=no_target,
            no_label="deny" if no_target is not None else "",
            can_later=can_later,
            question_id="",
            options=[],
            allow_custom=False,
        )

    primary = actions[0] if actions else None
    primary_do = _text(primary.get("do")) if primary is not None else ""
    refuse_act = next((a for a in actions if a["do"] in ("refuse", "deny")), None)
    no_body: dict[str, Any] = {"do": refuse_act["do"], "why": why} if refuse_act is not None else {}
    if no_body and asks_id:
        no_body["asks"] = asks_id
    no_target = (
        _Target("POST", do_path, no_body, hyg_words.decision_denied(title))
        if session_id and refuse_act is not None
        else None
    )
    must_defer = (
        not can_decide
        or why in _DEFER_WHYS
        or proof_kind in _REVIEW_PROOF_KINDS
        or not session_id
        or primary is None
        or primary_do not in _EXECUTABLE_SESSION_DOS
        or primary.get("irreversible") is True
    )
    yes_target: _Target | None = None
    yes_label = ""
    if not must_defer and primary is not None:
        raw_action_title = _raw_str(primary.get("title"))
        action_title = _single_line(raw_action_title if raw_action_title.strip(" \t\n") else primary_do)
        body: dict[str, Any] = {"do": primary_do, "why": why}
        if asks_id:
            body["asks"] = asks_id
        yes_target = _Target("POST", do_path, body, hyg_words.decision_action_sent(action_title, title))
        yes_label = action_title.lower()
    return _Plan(
        title=title,
        is_rule=False,
        is_question=False,
        defer_reason=defer_fallback if must_defer else None,
        yes=yes_target,
        yes_label=yes_label,
        no=no_target,
        no_label="deny" if no_target is not None else "",
        can_later=can_later,
        question_id="",
        options=[],
        allow_custom=False,
    )


def _render_item(screen: Screen, item: dict[str, Any], plan: _Plan, index: int, total: int) -> None:
    if total > 1:
        screen.tell(screen.dim(i18n.t("hyg.decisions._render_item", "{index} of {total}", index=index, total=total)))
    raw_project = _raw_str(item.get("project"))
    project = _single_line(raw_project) if raw_project.strip(" \t\n") else ""
    header = f"{screen.bold(plan.title)}  {screen.dim(project)}" if project else screen.bold(plan.title)
    screen.tell(header)

    raw_line = _raw_str(item.get("line"))
    line = _single_line(raw_line) if raw_line.strip(" \t\n") else ""
    if line:
        screen.tell(line)

    proof = item.get("proof") if isinstance(item.get("proof"), dict) else {}
    proof_kind = _text(proof.get("kind"))
    proof_text = _raw_str(proof.get("text"))
    raw_note = _raw_str(proof.get("note"))
    proof_note = _single_line(raw_note) if raw_note.strip(" \t\n") else ""
    escaped_proof = plain(proof_text, strict=True)
    proof_body = escaped_proof.strip(" \t\n")
    show_text = bool(proof_body) and (proof_kind == "command" or proof_body != line)
    if show_text or proof_note:
        screen.tell(screen.dim(hyg_words.DECISIONS_PROOF))
        if show_text:
            if proof_kind == "diff":
                diff_lines = screen.diff(proof_text)
                for diff_line in diff_lines[:_MAX_DIFF_LINES]:
                    screen.tell(f"  {diff_line}")
                if len(diff_lines) > _MAX_DIFF_LINES:
                    screen.tell(screen.dim("  …"))
            else:
                for proof_line in escaped_proof.split("\n"):
                    screen.tell(f"  {proof_line}")
        if proof_note:
            screen.tell(f"  {screen.dim(proof_note)}")

    if plan.is_question and plan.options:
        for num, option in enumerate(plan.options, 1):
            screen.tell(f"  {screen.accent(str(num))} {_single_line(option)}")

    if plan.defer_reason is not None:
        reason = _single_line(plan.defer_reason)
        notice = (
            reason
            if getattr(plan.defer_reason, "key", None) == "hyg.DECISION_MUST_REVIEW"
            else f"{reason}  {hyg_words.DECISION_OPEN_IN_APP}"
        )
        screen.tell(screen.bad(notice))


async def _send_target(desk: Desk, target: _Target) -> bool:
    try:
        await desk.mac.call(target.method, target.path, json=target.body)
    except HygProblem as exc:
        message = (
            hyg_words.DECISION_RULE_UPDATE_MAC
            if target.is_rule and exc.matches("old_helper", _OLD_HELPER)
            else plain(str(exc))
        )
        desk.screen.say(desk.screen.bad(message), "asked")
        return False
    desk.screen.tell(target.done_text)
    return True


async def _snooze(desk: Desk, session_id: str, title: str) -> bool:
    stamp = _later_timestamp()
    try:
        await desk.mac.patch(f"/api/sessions/{quote(session_id, safe='')}", {"later": stamp})
    except HygProblem as exc:
        desk.screen.say(desk.screen.bad(plain(str(exc))), "asked")
        return False
    desk.screen.tell(hyg_words.decision_later(title, _until_text(stamp)))
    return True


async def _handle_question(desk: Desk, item: dict[str, Any], plan: _Plan) -> str:
    """Returns `done`, `aside`, `failed`, or `quit`."""
    assert desk.keyboard is not None
    screen = desk.screen
    session_id = _safe_id(item.get("session_id"))
    if not plan.allow_custom and 1 <= len(plan.options) <= 9:
        allowed = "123456789"[: len(plan.options)] + ("l" if plan.can_later else "") + "sq"
        hint = hyg_words.decision_question_hint(len(plan.options), allow_custom=False, can_later=plan.can_later)
        screen.say(screen.dim(hint), "asked")
        screen.is_asking = True
        try:
            choice = await desk.keyboard.key(allowed)
        except EOFError:
            return "quit"
        finally:
            screen.is_asking = False
        if choice == "q":
            return "quit"
        if choice == "s":
            screen.tell(hyg_words.decision_put_aside(plan.title))
            return "aside"
        if choice == "l" and plan.can_later:
            return "done" if await _snooze(desk, session_id, plan.title) else "failed"
        answer = plan.options[int(choice) - 1]
    else:
        hint = hyg_words.decision_question_hint(
            len(plan.options), allow_custom=plan.allow_custom, can_later=plan.can_later
        )
        screen.say(screen.dim(hint), "asked")
        while True:
            screen.is_asking = True
            try:
                raw = (await desk.keyboard.line(or_empty=True)).strip()
            except EOFError:
                return "quit"
            finally:
                screen.is_asking = False
            if not raw:
                continue
            if raw.isdecimal() and 1 <= int(raw) <= len(plan.options):
                answer = plan.options[int(raw) - 1]
                break
            low = raw.lower()
            if low == "q":
                return "quit"
            if low == "s":
                screen.tell(hyg_words.decision_put_aside(plan.title))
                return "aside"
            if low == "l" and plan.can_later:
                return "done" if await _snooze(desk, session_id, plan.title) else "failed"
            if plan.allow_custom:
                answer = raw
                break
            screen.say(screen.dim(hyg_words.DECISION_QUESTION_INVALID), "asked")

    if plan.is_rule:
        rule = quote(_safe_id(item.get("rule_id")), safe="")
        step = quote(_safe_id(item.get("step_run_id")), safe="")
        target = _Target(
            "POST", f"/api/rules/{rule}/steps/{step}/decide",
            {"decision": "allow", "payload_sha256": item["payload_sha256"], "answer": answer},
            hyg_words.decision_answered(plan.title), is_rule=True,
        )
    else:
        target = _Target(
            "POST",
            f"/api/questions/{quote(plan.question_id, safe='')}",
            {"answer": answer},
            hyg_words.decision_answered(plan.title),
        )
    return "done" if await _send_target(desk, target) else "failed"


async def _handle_keys(desk: Desk, item: dict[str, Any], plan: _Plan) -> str:
    """Returns `done`, `aside`, `failed`, or `quit`."""
    assert desk.keyboard is not None
    screen = desk.screen
    keys: dict[str, str] = {}
    if plan.yes is not None:
        keys["y"] = plan.yes_label
    if plan.no is not None:
        keys["n"] = plan.no_label
    if plan.can_later:
        keys["l"] = "later"
    keys["s"] = "put aside"
    keys["q"] = "quit"

    prompt = "  ".join(f"{screen.accent(key)} {screen.dim(label)}" for key, label in keys.items())
    screen.say(prompt, "asked")
    screen.is_asking = True
    try:
        choice = await desk.keyboard.key("".join(keys))
    except EOFError:
        return "quit"
    finally:
        screen.is_asking = False

    if choice == "q":
        return "quit"
    if choice == "s":
        screen.tell(hyg_words.decision_put_aside(plan.title))
        return "aside"
    if choice == "l" and plan.can_later:
        return "done" if await _snooze(desk, _safe_id(item.get("session_id")), plan.title) else "failed"
    if choice == "y" and plan.yes is not None:
        return "done" if await _send_target(desk, plan.yes) else "failed"
    if choice == "n" and plan.no is not None:
        return "done" if await _send_target(desk, plan.no) else "failed"
    return "aside"


async def decisions(desk: Desk) -> int:
    raw = await desk.mac.get("/api/decisions")
    payload = raw if isinstance(raw, dict) else {}
    raw_items = payload.get("items")
    items = [entry for entry in raw_items if isinstance(entry, dict)] if isinstance(raw_items, list) else []
    raw_seconds = payload.get("estimated_seconds")
    estimated = raw_seconds if isinstance(raw_seconds, int) and not isinstance(raw_seconds, bool) else 0

    if getattr(desk.args, "json", False):
        out = dict(payload)
        out["count"] = len(items)
        out["estimated_seconds"] = estimated
        out["items"] = items
        desk.screen.tell(json.dumps(out, ensure_ascii=False))
        return DONE if not items else FAILED

    screen = desk.screen
    if not items:
        screen.tell(hyg_words.DECISIONS_EMPTY)
        return DONE

    shown_total = len(items)
    screen.tell(screen.bold(hyg_words.decisions_summary(shown_total, estimated)))

    if desk.keyboard is None:
        for index, item in enumerate(items, 1):
            screen.tell("")
            _render_item(screen, item, _plan_of(item), index, len(items))
        screen.say(screen.dim(hyg_words.DECISIONS_NEEDS_TERMINAL))
        return FAILED

    remaining = 0
    for index, item in enumerate(items, 1):
        screen.tell("")
        plan = _plan_of(item)
        _render_item(screen, item, plan, index, len(items))
        if plan.is_question and plan.defer_reason is None:
            outcome = await _handle_question(desk, item, plan)
        else:
            outcome = await _handle_keys(desk, item, plan)
        if outcome == "quit":
            remaining += len(items) - index + 1
            break
        if outcome != "done":
            remaining += 1

    if remaining:
        screen.tell("")
        screen.tell(screen.dim(hyg_words.decisions_remaining(remaining)))
        return FAILED
    return DONE
