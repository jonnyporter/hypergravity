import type { MarkKind } from "../../graphics/markBody";
import { parseTime, shortDuration, shortTime } from "../../model/words";
import type { ApprovalRequest, ChatMessage, LastRun, PlanStep, SessionSummary, UserQuestion, Work, WorkStep } from "../../types/hypergravity";
import { keysIn } from "../composer/keyFinder";
import type { LiveState } from "./live";
import { approvalLine, approvalText, describeTool, plainText } from "./stepWords";

/** One of the buttons above the message box: a step of the work, the whole of an approval, or all who could go on. */
export type RowChoice = WorkStep | { do: "look" | "others"; title: string; note?: undefined; quiet?: undefined; agent?: undefined };

/** What stands above the message box: how the session stands, in one sentence, and what can be done about it. */
export interface WorkRow {
  mark: MarkKind;
  /** Code stands between backticks. */
  line: string;
  /** One more sentence, about the next step or what went wrong. */
  note?: string;
  /** When it ended and how long it took. */
  when?: string;
  /** Since when it has been at it, in milliseconds. */
  since?: number;
  next?: RowChoice;
  /** Plain words beside it. The first one belongs next to the button. */
  also: RowChoice[];
}

const step = (action: string, title: string, note?: string | null): WorkStep => ({ do: action, title, note });
const ABOUT_THE_RUN = ["writing", "approval", "question", "secret"];
const STEPS = new Set([
  "allow", "refuse", "answer", "stop", "land", "switch", "wait", "retry", "check", "commit", "push", "always_allow", "allow_site", "show_lost", "fix_clash", "show_clash", "fix_checks",
  "show_checks", "choose_checks", "show_changes", "go_on", "go_back", "pull_request", "open_request", "clean_up", "clean_switch", "keep_race", "remove_loser", "split_plan", "start_group",
  "land_group", "undo_merge", "push_all",
]);
const offered = (work: Work | null, action: string): WorkStep | undefined => [work?.next, ...(work?.also ?? [])].find((one) => one?.do === action) ?? undefined;

/** The one filled button of the screen, where this row has it. */
export function filledOf(row: WorkRow | null): RowChoice | undefined {
  const next = row?.next;
  return !next || next.do === "others" || next.do === "stop" || next.quiet ? undefined : next;
}

const inOneLine = (text: string) => text.split(/\s+/).filter(Boolean).join(" ");
/** The answers that a question offers. */
export const optionsOf = (question: UserQuestion): string[] => (question.options ?? []).map((one) => one.trim()).filter(Boolean);

/** How the last run ended, in words that leave nothing to guess. */
function runEnding(run: LastRun | null | undefined, steps: PlanStep[], messages: ChatMessage[], updatedAt?: string | null): { isDone: boolean; title: string; detail?: string; when?: string } {
  const open = steps.filter((one) => one.status === "in_progress" || one.status === "pending").length;
  const left = open ? `, ${open} of ${steps.length} ${steps.length === 1 ? "step" : "steps"} left` : "";
  const last = messages.findLast((one) => one.role !== "tool");
  const outcome = run?.outcome ?? (!last ? "completed" : last.role !== "assistant" ? "interrupted" : last.content.trim() ? "completed" : "empty");
  const [start, end] = [parseTime(run?.started_at), parseTime(run?.ended_at ?? updatedAt)];
  const seconds = start && run?.ended_at && end && end > start ? (end.getTime() - start.getTime()) / 1000 : null;
  const when = end ? timed(end, seconds) : undefined;
  const words: Record<LastRun["outcome"], string> = {
    completed: left ? `Stopped${left}` : "Done",
    empty: `Stopped without an answer${left}`,
    cut_off: "Answer cut off, too long",
    stopped: `Stopped by you${left}`,
    turn_limit: `${run?.detail ? `The agent stopped at its own limit of ${run.detail} steps` : "The agent stopped at its own step limit"}${left}`,
    interrupted: `Cut off when Hypergravity closed on your computer${left}`,
    error: "Stopped with an error",
  };
  return { isDone: outcome === "completed" && !left, title: words[outcome], detail: outcome === "error" ? (run?.detail ?? undefined) : undefined, when };
}

const timed = (at: Date, seconds?: number | null): string => `${shortTime(at)}${seconds ? `, took ${shortDuration(seconds)}` : ""}`;

const RUNNING = { loading_model: "Loading model", thinking: "Thinking", streaming: "Writing", running_tool: "Working" } as const;

/** What it does right now, in the best words at hand. */
function workWords(live: Pick<LiveState, "state" | "detail" | "messages">): string {
  const { state, detail, messages } = live;
  if (state === "running_tool") {
    const calls = messages.findLast((one) => one.role === "assistant")?.tool_calls ?? [];
    const name = /^Running ([a-z_]+)\.\.\.$/.exec(detail ?? "")?.[1];
    const tool = calls.findLast((one) => one.status === "running") ?? calls.findLast((one) => one.name === name) ?? (name ? { id: "", name, arguments_json: "{}", status: "running" as const } : null);
    if (tool) return plainText(describeTool(tool));
  }
  if ((state === "thinking" || state === "streaming") && detail?.trim() && !detail.trim().endsWith("...")) return detail.trim();
  return RUNNING[state as keyof typeof RUNNING] ?? "Working";
}

export interface RowNow {
  approval?: ApprovalRequest;
  question?: UserQuestion;
  /** The connection answers, so what is said is true now. */
  isInReach: boolean;
  /** All of the approval is in sight, so it can be answered right here. */
  isInSight: boolean;
}

const isAtWork = (state: LiveState["state"]) => !["idle", "waiting_approval", "waiting_answer"].includes(state);

/** Null where there is nothing to say yet. */
export function workRow(session: SessionSummary, work: Work | null, live: LiveState, now: RowNow): WorkRow | null {
  const row = standing(session, work, live, now);
  if (row && !now.isInReach && row.mark === "working") return { ...row, mark: "unfinished", line: "Lost connection to computer while working", since: undefined };
  return row;
}

function standing(session: SessionSummary, work: Work | null, live: LiveState, { approval, question, isInSight }: RowNow): WorkRow | null {
  if (approval) {
    // Only what was said about this very approval counts.
    const known = work?.why === "approval" && (!work.asks || work.asks.id === approval.id) ? work : null;
    const allow = offered(known, "allow") ?? step("allow", "Allow");
    const always = isInSight ? offered(known, "always_allow") : undefined;
    return {
      mark: "waiting", line: known?.line || approvalLine(approvalText(approval)), note: allow.note ?? undefined, next: isInSight ? allow : { do: "look", title: "Review" },
      also: [offered(known, "refuse") ?? step("refuse", "Deny"), ...(always ? [always] : [])],
    };
  }
  if (question) {
    const options = optionsOf(question);
    const next = options.length === 1 ? step("answer", options[0]) : ((work?.why === "question" ? offered(work, "answer") : undefined) ?? step("answer", "Answer"));
    // Nobody has to answer to get out of it.
    return { mark: "waiting", line: inOneLine(question.question), next, also: [step("stop", "Stop")] };
  }
  if (isAtWork(live.state)) return { mark: "working", line: workLine(live, work), since: live.startedAt ?? undefined, next: step("stop", "Stop"), also: [] };
  if (live.state !== "idle") return { mark: "waiting", line: work && ["approval", "question"].includes(work.why) ? work.line : "Waiting for you", also: [] };
  const isAboutTheRun = work ? ABOUT_THE_RUN.includes(work.why) : false;
  const isFresh = live.hasHistory ? live.messages.length === 0 : session.message_count === 0;
  if (isFresh) return work && work.why !== "new" && !isAboutTheRun ? ofWork(work) : null;
  const ending = runEnding(live.lastRun ?? session.last_run, live.hasHistory ? live.plan : session.plan_steps, live.messages, session.updated_at);
  if (work && !isAboutTheRun) return ofWork(work, ending.when);
  if (work && live.isSettling) return { mark: "working", line: work.line, also: [] };
  return { mark: ending.isDone ? "done" : "unfinished", line: ending.title, note: ending.detail, when: ending.when, next: ending.isDone ? undefined : step("go_on", "Continue"), also: [] };
}

/** The connection knows first what it does, but sometimes only that it thinks or writes, and then the helper's sentence says more. */
function workLine(live: LiveState, work: Work | null): string {
  const words = workWords(live);
  const line = Object.values(RUNNING).includes(words as never) && words !== "Loading model" && work?.why === "writing" && work.line ? work.line : words;
  const at = live.plan.findIndex((one) => one.status === "in_progress");
  return at < 0 || line.includes("step ") ? line : `${line}, step ${at + 1} of ${live.plan.length}`;
}

const NO_SNAPSHOT = "No checkpoint for this folder. Check changed files before continuing.";

function ofWork(work: Work, ended?: string): WorkRow {
  const next = work.next && STEPS.has(work.next.do) ? work.next : undefined;
  const mark: MarkKind = work.why === "tests_bent" ? "failed" : work.state === "needs_you" ? "waiting" : work.state === "ready" ? "ready" : work.state === "working" ? "working" : work.why === "in_main" ? "arrived" : "done";
  // Sometimes the sentence has room for the note.
  const row: WorkRow = { mark, line: work.line, note: next?.note && !work.line.includes(next.note) ? next.note : undefined, next, also: (work.also ?? []).filter((one) => STEPS.has(one.do)) };
  const since = (at: string | null | undefined) => parseTime(at)?.getTime();
  switch (work.why) {
    case "answered":
      // Whoever sees this row is reading it.
      return { ...row, mark: "done", line: "Answered", when: ended };
    case "changed": case "stopped": case "failed": case "unchecked": case "no_checks":
      return { ...row, when: ended };
    case "checked": case "checks_failed": {
      const at = parseTime(work.checks?.at);
      return { ...row, when: at ? timed(at, work.checks?.seconds) : undefined };
    }
    case "in_main": return { ...row, when: work.main?.at ? shortTime(work.main.at) : undefined };
    case "checking": return { ...row, since: since(work.checks?.at) };
    case "landing": return { ...row, since: since(work.landing?.at) };
    case "limit":
      // The one that is offered is not the only one.
      return next?.do === "switch" ? { ...row, also: [{ do: "others", title: "Choose another" }, ...row.also.filter((one) => one.do !== "clean_switch")] } : row;
    case "guard": {
      const guard = work.guard as { line?: string; at?: string | null; saved?: boolean } | null | undefined;
      const known = { ...row, line: row.line || guard?.line || "", when: guard?.at ? shortTime(guard.at) : ended };
      if (guard?.saved) return known;
      const isBack = known.next?.do === "go_back";
      return { ...known, next: isBack ? undefined : known.next, also: known.also.filter((one) => one.do !== "go_back"), note: isBack ? NO_SNAPSHOT : (known.note ?? NO_SNAPSHOT) };
    }
    default: return row;
  }
}

const PLACES: Record<string, string> = { show_changes: "changes", show_checks: "checks", choose_checks: "checks", show_clash: "clash", show_lost: "main", undo_merge: "main", push_all: "changes" };

/** The page that shows more than the sentence, where there is one. */
export function placeOf(work: Work | null): "main" | "checks" | "clash" | null {
  if (["landing", "lost", "not_landed"].includes(work?.why ?? "")) return "main";
  if (["checking", "checks_failed", "tests_bent", "rounds_exhausted"].includes(work?.why ?? "")) return "checks";
  return work?.why === "clash" ? "clash" : null;
}

/** Leaves out what only leads to a page that is open already. */
export function withoutPlace(row: WorkRow, place: string | null): WorkRow {
  const leads = (one: RowChoice | undefined) => Boolean(one && place && PLACES[one.do] === place);
  return { ...row, ...(leads(row.next) ? { next: undefined, note: undefined } : {}), also: row.also.filter((one) => !leads(one)) };
}

/** What the agent could be asked next, once it has stopped. */
export function nextPrompt(messages: ChatMessage[], plan: PlanStep[], work: Work | null): string | null {
  const last = messages.findLast((one) => one.role !== "tool") as (ChatMessage & { prompt_suggestion?: string | null }) | undefined;
  if (last?.role !== "assistant" || work?.state === "working" || ["stopped", "failed"].includes(work?.why ?? "")) return null;
  const safe = (raw: string | null | undefined) => {
    const value = raw?.trim();
    return value && value.length <= 240 && !value.startsWith("/") && !value.includes("\n") && !keysIn(value).length ? value : null;
  };
  const supplied = safe(last.prompt_suggestion);
  if (supplied) return supplied;
  // The filled button above the box may offer to fix them already.
  if (work?.checks?.state === "failed" && work.next?.do !== "fix_checks") {
    const failure = safe(work.checks.first_failure) ?? safe(work.checks.name);
    return failure ? `Fix the failed check: ${failure}` : "Fix the failed check";
  }
  const question = safe(last.content.trimEnd().split("\n").at(-1));
  if (question?.endsWith("?") && !question.includes("```")) return `Clarify this question: ${question}`;
  const planned = safe((plan.find((one) => one.status === "in_progress") ?? plan.find((one) => one.status === "pending"))?.title);
  return planned ? `Continue with: ${planned}` : null;
}
