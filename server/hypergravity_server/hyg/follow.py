"""Shows the work in a session as it happens, and asks what has to be asked."""

from __future__ import annotations

from .. import i18n

import asyncio
import contextlib
import json
import time
from datetime import datetime
from typing import Any

from websockets.exceptions import ConnectionClosed

from ..config import get_config_path
from .. import words as texts
from . import computer
from .mac import HygProblem, Live, Mac
from .screen import Keyboard, Screen, on_interrupt
from .words import count, ending_of, lines_changed, moment, one_line, plain, sentence, span, step_of, took, wish_of

DONE, FAILED, STOPPED = 0, 1, 130
_LONGEST_DIFF = 80
# Steps that something else on the screen already shows.
_SHOWN_ELSEWHERE = {"update_plan", "update_focus", "ask_user", "work_list"}
# What does the steps here that the apps have buttons for.
_COMMANDS = {
    "allow": "hyg watch", "answer": "hyg watch", "check": "hyg check", "choose_checks": "hyg check", "clean_switch": "hyg go --clean", "clean_up": "hyg clean-up",
    "commit": "hyg commit", "fix_checks": "hyg fix", "fix_clash": "hyg fix", "go_back": "hyg back", "go_on": "hyg go",
    "keep_race": "hyg race keep", "land": "hyg land", "land_group": "hyg land --group", "open_request": "hyg pr", "pull_request": "hyg pr", "push": "hyg push", "push_all": "hyg push", "undo_merge": "hyg land --undo",
    "remove_loser": "hyg race remove-loser", "retry": "hyg go", "show_changes": "hyg diff", "show_checks": "hyg check --list", "show_clash": "hyg clash",
    "show_lost": "hyg project", "split_plan": "hyg split", "start_group": "hyg split --start", "stop": "hyg stop",
}  # fmt: skip
# How long the end waits for the last look at the files.
_LONGEST_LOOK = 15


def mark_of(screen: Screen, work: dict[str, Any]) -> str:
    if work["why"] == "new":
        return screen.dim("·")
    marks = {"needs_you": screen.accent("◉"), "ready": screen.good("●"), "working": screen.accent("◐")}
    return marks.get(work["state"], screen.dim("○"))


def proof_of(screen: Screen, work: dict[str, Any], *, with_line: bool = True) -> str:
    """How the work stands, and the command for what comes next."""
    step = work.get("next")
    if step and step.get("agent"):
        prefix = "hyg go --clean -a" if step.get("do") == "clean_switch" else "hyg go -a"
        command: str | None = f"{prefix} {step['agent']}"
    elif step:
        command = _COMMANDS.get(step.get("do"))
    else:
        command = None
    after = texts.with_command(step["title"], command) if step and command else ""
    for note in (work.get("main") or {}).get("solutions", []):
        after = " ".join(filter(None, (after, plain(note))))
    if not with_line:
        return screen.dim(after)
    line = plain(work["line"])
    if not after:
        return f"{mark_of(screen, work)} {line}"
    return f"{mark_of(screen, work)} {sentence(line)} " + screen.dim(after)


class Follower:
    def __init__(
        self,
        mac: Mac,
        screen: Screen,
        keyboard: Keyboard | None,
        session_id: str,
        *,
        stops: bool = True,
        as_json: bool = False,
        thoughts: bool = False,
    ) -> None:
        self._mac, self._screen, self._keyboard = mac, screen, keyboard
        self._id = session_id
        # Whether Ctrl-C ends the work, or only this look at it.
        self._stops = stops
        self._as_json = as_json
        self._thoughts = thoughts
        self._quiet_steps = not as_json and get_config_path().with_name("hyg-quiet").is_file()

        self._live: Live | None = None
        self._has_begun = False
        self._own_words: str | None = None
        self._waiting_for: str | None = None
        self._known: set[str] = set()
        self._shown: set[str] = set()
        self._running: dict[str, dict[str, Any]] = {}
        self._thought = ""
        self._thought_since: float | None = None
        self._since = time.monotonic()
        self._plan: list[dict[str, Any]] = []
        self._question: asyncio.Task[None] | None = None
        self._asking: set[asyncio.Task[None]] = set()
        self._asked_about = ""
        self._answered = False
        self._interrupts = 0
        self._leave: asyncio.Future[int] | None = None
        # The agent is done, and its checks run.
        self._is_checking = False
        self._round = 0
        self._reported: dict[str, Any] | None = None

    async def run(self, words: str | None = None, *, worker: dict[str, str] | None = None) -> int:
        """Sends `words`, if there are any, and stays until the work is over."""
        loop = asyncio.get_running_loop()
        self._leave = loop.create_future()
        stop_waiting = None
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
            stop_waiting = on_interrupt(loop, self._interrupted)
        async with self._mac.live(self._id) as live:
            self._live = live
            detail = await self._mac.get(f"/api/sessions/{self._id}")
            idle = words is None and not detail["is_active"]
            self._join(detail)
            if words is not None:
                self._own_words = words
                kind = {"type": "steer", "mode": "queue"} if detail["is_active"] else {"type": "send_message"}
                frame: dict[str, Any] = {**kind, "content": words}
                if worker:
                    items = await self._mac.get("/api/agents", params={"for_message": self._id})
                    choice = next((row for row in items.get("turn_workers", [])
                                   if all(row.get(k) == worker[k] for k in ("agent_id", "model_id"))
                                   and (not worker.get("effort") or worker["effort"] in row.get("efforts", []))), None)
                    if not choice or choice.get("blocked"):
                        raise HygProblem(one_line(choice["blocked"]) if choice else texts.NOT_OFFERED)
                    frame["worker"] = worker
                await live.send(json.dumps(frame))
                if detail["is_active"]:
                    self._note("Still working. Your message will run next.")
            listening = asyncio.create_task(self._listen(live, idle=idle))
            ticking = asyncio.create_task(self._tick())
            try:
                await asyncio.wait({listening, self._leave}, return_when=asyncio.FIRST_COMPLETED)
                if self._leave.done():
                    return self._leave.result()
                return listening.result()
            finally:
                await _end(listening, ticking, *self._asking)
                with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
                    if stop_waiting:
                        stop_waiting()
                self._screen.status(None)
                self._screen.end_answer()

    # ---------------------------------------------------------------- listening

    def _report(self, event: dict[str, Any]) -> None:
        if self._as_json:
            self._screen.tell(json.dumps(event, ensure_ascii=False))
            if event["type"] == "work_updated":
                self._reported = event["work"]

    async def _listen(self, live: Live, *, idle: bool = False) -> int:
        try:
            if idle and (code := await self._finish(live)) is not None:
                return code
            async for raw in live:
                event = json.loads(raw)
                self._report(event)
                is_over = self._take(event)
                if is_over is False:
                    return FAILED
                if is_over and (code := await self._finish(live)) is not None:
                    return code
        except ConnectionClosed:
            pass
        raise HygProblem(i18n.t("hyg.follow._listen", "Lost connection to Hypergravity while working."))

    async def _tick(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            self._screen.draw()

    def _join(self, detail: dict[str, Any]) -> None:
        """What was there before this look at it."""
        for message in detail["messages"]:
            for tool in message["tool_calls"]:
                if tool["status"] in _OPEN:
                    self._running[tool["id"]] = tool
                else:
                    self._shown.add(tool["id"])
        self._plan = detail["session"].get("plan_steps") or []
        if not detail["is_active"]:
            return
        self._round = ((detail["session"].get("work") or {}).get("checks") or {}).get("fix_round", 0)
        self._has_begun = True
        if began := moment(detail.get("active_started_at")):
            self._since -= max(0.0, (datetime.now().astimezone() - began).total_seconds())
        self._state(detail["active_state"], detail.get("active_detail") or "")
        if detail["pending_approvals"]:
            self._ask_approval(detail["pending_approvals"][0])
        elif detail["pending_questions"]:
            self._ask_question(detail["pending_questions"][0])

    def _take(self, event: dict[str, Any]) -> bool | None:
        """`True` when the work is over, `False` when it never began."""
        match event.get("type"):
            case "status":
                if event["state"] == "idle":
                    return True if self._has_begun and not self._waiting_for else None
                self._has_begun = True
                self._state(event["state"], event.get("detail") or "")
            case "model_load_progress":
                self._status(i18n.t("hyg.follow._take", "Loading model, {value1}%", value1=round(event['progress'] * 100)))
            case "message_created":
                self._message(event["message"])
            case "steer_queued":
                item = event["steer"]
                if item.get("paused"):
                    self._note(i18n.t("hyg.follow.paused", "Paused, not sent: {value1}", value1=one_line(item["content"])))  # words: draft
                    if item["id"] == self._waiting_for:
                        return False
                    return None
                if item["id"] == self._waiting_for or (self._own_words and item["content"] == self._own_words):
                    if reason := (item.get("worker") or {}).get("blocked"):
                        self._note(self._screen.bad(one_line(reason)))
                        return False
                    self._waiting_for = item["id"]
            case "steer_cancelled":
                if self._waiting_for and event.get("steer_id") == self._waiting_for:
                    return False
            case "steer_applied":
                if event.get("steer_id") == self._waiting_for:
                    self._waiting_for = None
                self._their_words(event.get("message", {}).get("content") or "")
            case "reasoning_delta":
                self._think(event["delta"])
            case "content_delta":
                self._end_thought()
                if event["message_id"] in self._known and not self._as_json:
                    self._screen.answer(event["delta"])
            case "tool_call_started" | "tool_call_updated":
                self._end_thought()
                self._step(event["tool_call"])
            case "approval_required":
                self._ask_approval(event["approval"])
            case "question_required":
                self._ask_question(event["question"])
            case "approval_cancelled" | "question_cancelled":
                self._forget_question(event.get("approval_id") or event.get("question_id"))
            case "computer_step":
                step = event["step"]
                if step.get("call"):
                    self._shown.add(step["call"])
                self._note(computer.step(step), "step")
            case "work_list_updated":
                self._note(computer.work_list(event), "step")
            case "computer_changed":
                if now := event["computer"].get("now"):
                    self._status(plain(now, strict=True))
            case "plan_updated":
                self._show_plan(event["steps"])
            case "turn_completed":
                self._turn_over(event["message"])
            case "error":
                if event.get("status_code") == 507:
                    self._screen.status(None)
                    if not self._as_json:
                        self._note(self._screen.bad(plain(event["message"])))
                    return False
                if not self._has_begun:
                    self._note(self._screen.bad(plain(event.get("message") or "Couldn’t start.")))
                    return False
        return None

    # -------------------------------------------------------------------- shown

    def _note(self, text: str, kind: str = "note") -> None:
        if not self._as_json:
            self._screen.say(text, kind)

    def _status(self, words: str) -> None:
        if not self._as_json:
            self._screen.status(words, self._since)

    def _state(self, state: str, detail: str) -> None:
        if state in ("waiting_approval", "waiting_answer"):
            return self._screen.status(None)
        running = list(self._running.values())
        if state == "running_tool" and running:
            words = str(step_of(running[-1]))
        elif state == "loading_model":
            words = i18n.t("hyg.follow._state", "Loading model")
        elif detail and not detail.endswith("...") and state in ("thinking", "streaming"):
            words = one_line(detail)
        else:
            words = {"thinking": "Thinking", "streaming": "Writing"}.get(state, "Working")
        if words != "Writing" and not self._as_json:
            self._screen.end_answer()
        self._status(words)

    def _message(self, message: dict[str, Any]) -> None:
        if message["role"] == "assistant":
            if (worker := message.get("worker")) and message["id"] not in self._known:
                self._note(one_line(worker["name"], strict=True))
            self._known.add(message["id"])
        elif message["role"] in ("user", "steer"):
            self._has_begun = True
            asked = message.get("asked") or {}
            if asked.get("auto") and asked.get("do") == "fix_checks":
                self._note(self._screen.accent("> ") + plain(message["content"], strict=True), "words")
            else:
                self._their_words(message.get("content") or "")

    def _their_words(self, words: str) -> None:
        """What was said from somewhere else. What was typed here is on the screen already."""
        if words == self._own_words:
            self._own_words = None
        elif words:
            self._note(self._screen.accent("> ") + one_line(words, 200), "words")

    def _think(self, piece: str) -> None:
        if self._thought_since is None:
            self._thought_since = time.monotonic()
        self._thought += piece
        lines = [line.strip() for line in self._thought[-600:].splitlines() if line.strip()]
        self._status("Thinking\n" + plain(lines[-1]) if lines else "Thinking")

    def _end_thought(self) -> None:
        if self._thought_since is None:
            return
        seconds, thought = time.monotonic() - self._thought_since, self._thought.strip()
        self._thought, self._thought_since = "", None
        if self._thoughts and thought:
            self._note("\n".join(self._screen.dim(line) for line in plain(thought).splitlines()), "thought")
        elif seconds >= 3:
            self._note(self._screen.dim(i18n.t("hyg.follow._end_thought", "· Thought for {value1}", value1=span(round(seconds)))), "step")

    def _step(self, tool: dict[str, Any]) -> None:
        if tool["id"] == self._asked_about and tool["status"] not in _ASKS:
            # Stopped or skipped, nobody answered. The line of the step says what became of it.
            self._forget_question(None, quietly=bool(step_of(tool).rest))
        if tool["status"] in _OPEN:
            self._running[tool["id"]] = tool
            if not self._quiet_steps and tool["status"] == "running" and tool["name"] not in _SHOWN_ELSEWHERE:
                self._status(str(step_of(tool)))
            return
        self._running.pop(tool["id"], None)
        if tool["id"] in self._shown or tool["name"] in _SHOWN_ELSEWHERE:
            return
        self._shown.add(tool["id"])
        step, screen = step_of(tool), self._screen
        if self._quiet_steps and tool["status"] == "completed" and not step.is_bad:
            return
        line = f"{screen.bad('×') if step.is_bad else screen.dim('·')} {screen.dim(step.words)}"
        if step.code:
            line += f" {step.code}"
        if step.rest:
            line += screen.bad(step.rest) if step.is_bad else screen.dim(step.rest)
        if counts := screen.counts(step.added, step.removed):
            line += f" {counts}"
        self._note(line, "step")

    def _turn_over(self, message: dict[str, Any]) -> None:
        self._end_thought()
        if message["id"] not in self._known and not self._as_json and message.get("content"):
            # It had begun before this look at it.
            self._screen.answer(message["content"])
        self._known.discard(message["id"])
        for tool in message["tool_calls"]:
            self._step(tool)
        if not self._as_json:
            self._screen.end_answer()

    def _show_plan(self, steps: list[dict[str, Any]]) -> None:
        before, self._plan = self._plan, steps
        screen = self._screen
        if [s["title"] for s in before] != [s["title"] for s in steps]:
            marks = {"done": screen.good("●"), "in_progress": screen.accent("◐"), "failed": screen.bad("×")}
            lines = [f"{marks.get(s['status'], screen.dim('○'))} {plain(s['title'])}" for s in steps]
            if lines:
                self._note("\n".join(lines), "plan")
            return
        for index, (old, new) in enumerate(zip(before, steps, strict=True), 1):
            if new["status"] == "in_progress" and old["status"] != "in_progress":
                self._note(f"{screen.accent('◐')} {screen.dim(i18n.t("hyg.follow._show_plan", "{index} of {value2}", index=i18n.number(index), value2=i18n.number(len(steps))))} {plain(new['title'])}", "plan")

    # -------------------------------------------------------------------- asked

    def _ask(self, step: str, asking: Any) -> None:
        self._forget_question(None, quietly=True)
        self._asked_about, self._answered = step, False
        self._question = asyncio.create_task(asking)
        # Kept until it is over, also when nothing waits for it any more.
        self._asking.add(self._question)
        self._question.add_done_callback(self._asked)

    def _asked(self, task: asyncio.Task[None]) -> None:
        self._asking.discard(task)
        if task.cancelled() or (problem := task.exception()) is None:
            return
        # Without the terminal nobody can answer here, but the work goes on.
        self._screen.is_asking = False
        if isinstance(problem, (OSError, EOFError)):
            self._note(i18n.t("hyg.follow._asked", "Waiting for you. Answer in Hypergravity or on your phone."), "asked")
        elif self._leave is not None and not self._leave.done():
            self._leave.set_exception(problem)

    def _ask_approval(self, approval: dict[str, Any]) -> None:
        if not self._as_json:
            self._ask(approval["tool_call_id"], self._approve(approval))

    def _ask_question(self, question: dict[str, Any]) -> None:
        if not self._as_json:
            self._ask(question["tool_call_id"], self._answer(question))

    def _forget_question(self, id: str | None, *, quietly: bool = False) -> None:
        """It was answered on another device, or is not needed any more."""
        task, self._question, self._asked_about = self._question, None, ""
        if task is None or task.done() or self._answered:
            return
        task.cancel()
        self._screen.is_asking = False
        if not quietly and id is None:
            self._note(self._screen.dim("Answered on another device."), "asked")

    async def _approve(self, approval: dict[str, Any]) -> None:
        if approval.get("tool_name") in computer.COMPUTER_TOOLS:
            text, options = computer.question(approval)
            self._screen.status(None)
            self._note(text, "asked")
            if not options or self._keyboard is None:
                return self._note(i18n.t("hyg.follow._answer.2", "Waiting for you. Answer in Hypergravity or on your phone."), "asked")
            answer = computer.decision(await self._key(computer.keys(options)))
            self._answered = True
            return await self._reply(f"/api/approvals/{approval['id']}", {"decision": answer})
        screen, wish = self._screen, wish_of(approval)
        serious = bool(approval.get("serious"))
        lines = [screen.bold(wish.question)]
        rest: list[str] = []
        if wish.command:
            lines += ["  " + line for line in wish.command.splitlines()]
        if wish.diff:
            changed = screen.diff(wish.diff)
            lines[0] += "  " + screen.counts(*lines_changed(wish.diff))
            lines += changed[:_LONGEST_DIFF]
            rest = changed[_LONGEST_DIFF:]
        if wish.more:
            lines += ["  " + line for line in wish.more.splitlines()]
        if wish.warning:
            lines.append(screen.bad(wish.warning))
        screen.status(None)
        self._note("\n".join(lines), "asked")
        if self._keyboard is None:
            return self._note(i18n.t("hyg.follow._approve", "Waiting for you. Answer in Hypergravity or on your phone."), "asked")
        while True:
            keys = {"y": i18n.t("hyg.key.yes", "yes"), "n": i18n.t("hyg.key.no", "no"), "r": i18n.t("hyg.follow._approve.1", "no, say why")}
            if wish.is_file and not serious:
                keys["a"] = i18n.t("hyg.follow._approve.2", "allow all file changes in this session")
            if rest:
                keys["v"] = i18n.t("hyg.follow._approve.3", "view {value1}", value1=count(len(rest), 'more line'))
            key = await self._key(keys, default_no=serious)
            if key == "v":
                self._note("\n".join(rest), "asked")
                rest = []
            elif key != "r" or (reason := await self._reason()):
                break
        self._answered = True
        if key == "r":
            # A message in between takes the question back, and goes on from there.
            return await self._say_instead(reason)
        if approval.get("tool_name") == "git_hook":
            digest = str(approval.get("hook_sha256") or "").strip()
            if digest:
                await self._reply(f"/api/sessions/{self._id}/do", {
                    "do": "allow" if key == "y" else "refuse", "why": "approval",
                    "asks": approval["id"], "hook_sha256": digest,
                })
                return
            if key != "n":
                return self._note(i18n.t("hyg.follow._approve", "Waiting for you. Answer in Hypergravity or on your phone."), "asked")
        decision = {"y": "approve", "n": "reject", "a": "approve_session"}[key]
        await self._reply(f"/api/approvals/{approval['id']}", {"decision": decision})

    async def _reason(self) -> str:
        assert self._keyboard is not None
        self._screen.is_asking = True
        self._note(self._screen.dim("What should the agent do instead? Leave blank and press Return to go back."), "asked")
        try:
            return await self._keyboard.line(or_empty=True)
        finally:
            self._screen.is_asking = False

    async def _say_instead(self, words: str) -> None:
        if self._live is None:
            return self._note(i18n.t("hyg.follow._say_instead", "Waiting for you. Answer in Hypergravity or on your phone."), "asked")
        await self._live.send(json.dumps({"type": "steer", "content": words, "mode": "interrupt"}))

    async def _key(self, keys: dict[str, str], *, default_no: bool = False) -> str:
        assert self._keyboard is not None
        screen = self._screen
        screen.is_asking = True
        choices = "  ".join(f"{screen.accent(key)} {screen.dim(words)}" for key, words in keys.items())
        screen.say(("[y/N]  " if default_no else "") + choices, "asked")
        try:
            pressed = await self._keyboard.key("".join(keys) + ("\r\n" if default_no else ""))
            return "n" if default_no and pressed in ("\r", "\n") else pressed
        finally:
            screen.is_asking = False

    async def _answer(self, question: dict[str, Any]) -> None:
        screen, options = self._screen, question.get("options") or []
        lines = [screen.bold(plain(question["question"]))]
        lines += [f"{screen.accent(str(n))} {plain(option)}" for n, option in enumerate(options, 1)]
        screen.status(None)
        self._note("\n".join(lines), "asked")
        if self._keyboard is None:
            return self._note(i18n.t("hyg.follow._answer.2", "Waiting for you. Answer in Hypergravity or on your phone."), "asked")
        if computer.is_continue(question):
            await self._key({"1": plain(options[0], strict=True)})
            self._answered = True
            return await self._reply(f"/api/questions/{question['id']}", {"answer": options[0]})
        hint = i18n.t("hyg.follow._answer", "Type a number or your own answer, then press Return.") if options else i18n.t("hyg.follow._answer.1", "Type your answer, then press Return.")
        screen.is_asking = True
        self._note(screen.dim(hint), "asked")
        try:
            words = await self._keyboard.line()
        finally:
            screen.is_asking = False
        if words.isdecimal() and 1 <= int(words) <= len(options):
            words = options[int(words) - 1]
        self._answered = True
        await self._reply(f"/api/questions/{question['id']}", {"answer": words})

    async def _reply(self, path: str, body: dict[str, Any]) -> None:
        try:
            await self._mac.post(path, body)
        except HygProblem as exc:
            self._note(str(exc), "asked")

    # ---------------------------------------------------------------------- end

    def _interrupted(self) -> None:
        self._interrupts += 1
        assert self._leave is not None
        if not self._stops:
            self._note("Session keeps running. Stop it with hyg stop.")
            if not self._leave.done():
                self._leave.set_result(DONE)
        elif self._interrupts > 1 or self._live is None:
            if not self._leave.done():
                self._leave.set_result(STOPPED)
        elif self._is_checking:
            self._sending = asyncio.ensure_future(self._mac.post(f"/api/sessions/{self._id}/do", {"do": "stop"}))
        elif self._live is not None:
            self._forget_question(None, quietly=True)
            self._status("Stopping")
            self._sending = asyncio.ensure_future(self._live.send(json.dumps({"type": "stop_generation"})))

    async def _finish(self, live: Live) -> int | None:
        self._forget_question(None, quietly=True)
        session = (await self._mac.get(f"/api/sessions/{self._id}"))["session"]
        work = await self._proven(live, session["work"])
        if work is None:
            return None
        words, is_good = ending_of(session)
        outcome = (session.get("last_run") or {}).get("outcome")
        code = DONE if is_good else STOPPED if outcome == "stopped" else FAILED
        screen = self._screen
        if not self._as_json:
            screen.status(None)
            line = sentence(words + (f" in {time_taken}" if (time_taken := took(session)) and is_good else ""))
            with contextlib.suppress(HygProblem):
                line += await self._changes()
            self._note(line if is_good or code == STOPPED else screen.bad(line), "end")
        if screen.is_live and not self._as_json:
            # It was read right here.
            with contextlib.suppress(HygProblem):
                work = (await self._mac.post(f"/api/sessions/{self._id}/seen"))["work"]
        if code == DONE and work["state"] == "needs_you":
            code = STOPPED if self._interrupts else FAILED
        if self._as_json:
            if self._reported != work:
                self._report({"type": "work_updated", "work": work})
            screen.tell(json.dumps({"type": "ended", "session_id": self._id, "outcome": outcome, "exit_code": code}))
        elif work["state"] == "needs_you" or (work["state"] == "ready" and work["next"]):
            if said := proof_of(screen, work, with_line=is_good or work["why"] == "limit"):
                self._note(said, "end")
        return code

    async def _proven(self, live: Live, work: dict[str, Any]) -> dict[str, Any] | None:
        """None means the helper has started fixing the failed checks."""
        replay: list[dict[str, Any]] = []
        checks = work.get("checks") or {}
        name = checks.get("name")
        asked = None
        while (runs := work["state"] == "working") or any((work[fact] or {}).get("state") == "looking" for fact in _FACTS):
            self._is_checking = runs
            self._status(plain(work["line"]))
            try:
                async with asyncio.timeout(None if runs else _LONGEST_LOOK):
                    event = json.loads(await live.recv())
            except TimeoutError:
                break
            self._report(event)
            if event["type"] == "work_updated":
                work = event["work"]
                current = work.get("checks") or {}
                name = current.get("name") or name
                if current.get("failed"):
                    checks = current
                continue
            if event["type"] == "message_created" and event["message"]["role"] == "user":
                asked = event["message"].get("asked") or {}
                if not (asked.get("do") == "fix_checks" and asked.get("auto")):
                    break  # Somebody else sent a message.
            if event["type"] != "check_output":
                replay.append(event)
            if event["type"] == "status" and event["state"] != "idle":
                number = (asked or {}).get("round") or checks.get("fix_round", 0)
                if number > self._round and (asked or checks.get("failed")):
                    self._round = number
                    total = (asked or {}).get("of_rounds")
                    self._is_checking = False
                    self._screen.status(None)
                    line = i18n.t("hyg.fix_round", "Asked agent to fix failed checks, round {number} of {total}",
                                  number=number, total=total) if total else i18n.t(
                        "hyg.fix_round_open", "Asked agent to fix failed checks, round {number}", number=number)  # words: draft
                    self._note(f"{sentence(texts.check_failed(one_line(name), 0))} {line}" if name else line)
                    for pending in replay:
                        self._take(pending)
                    return None
                break
        self._is_checking = False
        self._screen.status(None)
        return work

    async def _changes(self) -> str:
        """What is not committed, and how to look at it."""
        found = await self._mac.get(f"/api/sessions/{self._id}/changes")
        files = found.get("files") or []
        if not files:
            return ""
        counts = [lines_changed(file["diff"]) for file in files]
        total = self._screen.counts(sum(c[0] for c in counts), sum(c[1] for c in counts))
        return i18n.tn(
            "hyg.follow._changes", len(files),
            {"one": " Uncommitted changes in {files}{summary}. View them with hyg diff.",
             "other": " Uncommitted changes in {files}{summary}. View them with hyg diff."},
            files=count(len(files), "file"), summary=", " + total if total else "",
        )


_ASKS = ("pending_approval", "waiting_answer")
_OPEN = ("running", *_ASKS)
_FACTS = ("checks", "clash", "main")


async def _end(*tasks: asyncio.Task[Any]) -> None:
    for task in tasks:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
