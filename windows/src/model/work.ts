import type { MarkKind } from "../graphics/markBody";
import type { SessionSummary, Work, WorkChecks, WorkClash, WorkMain, WorkState } from "../types/hypergravity";
import { count, cut, number } from "./words";

export function isWaiting(session: SessionSummary): boolean {
  return (
    session.has_pending_approval ||
    session.has_pending_question ||
    session.active_state === "waiting_approval" ||
    session.active_state === "waiting_answer"
  );
}

export function stateOf(session: SessionSummary): WorkState {
  return session.work?.state ?? (isWaiting(session) ? "needs_you" : session.is_active ? "working" : "done");
}

/** The small mark at the front of a session. */
export function markOf(session: SessionSummary): MarkKind {
  switch (stateOf(session)) {
    case "needs_you":
      return "waiting";
    case "ready":
      return "ready";
    case "working":
      return "working";
    default:
      return session.work?.why === "in_main" ? "arrived" : "done";
  }
}

/** Archiving waits while an agent, checks or a merge are at work. */
export function canArchive(session: SessionSummary): boolean {
  return session.work ? session.work.state !== "working" : !session.is_active;
}

export type WorkPlace = "changes" | "checks" | "clash" | "main";

/** One of the short facts below a session's title, as `WorkFacts.swift`. */
export interface WorkFact {
  id: string;
  text?: string;
  lines?: { added: number; removed: number };
  tone: "strong" | "quiet" | "bad";
  opens?: WorkPlace;
  /** All of it, where a name was too long for the line. */
  inFull?: string;
  /** Nobody knows yet, it is being found out. */
  isOpen?: boolean;
}

const say = (id: string, text: string, tone: WorkFact["tone"] = "quiet", opens?: WorkPlace): WorkFact => ({ id, text, tone, opens });

/** A session that changed nothing has none. */
export function factsOf(work: Work | null | undefined): WorkFact[] {
  const changes = work?.changes;
  if (!work || !changes || (changes.files <= 0 && (changes.commits ?? 0) <= 0)) return [];
  const { added, removed } = { added: changes.added ?? 0, removed: changes.removed ?? 0 };
  const facts = [
    added || removed
      ? ({ id: "changes", lines: { added, removed }, tone: "strong", opens: "changes" } satisfies WorkFact)
      : say("changes", count(changes.files, "file"), "strong", "changes"),
    work.checks ? checksFact(work.checks) : null,
    clashFact(work.clash, work.main, work.checks),
    work.main ? mainFact(work.main) : null,
  ].filter((fact): fact is WorkFact => fact !== null);
  // One by one they would jump in within a second.
  if (facts.filter((fact) => fact.isOpen).length <= 1) return facts;
  return [...facts.filter((fact) => !fact.isOpen), { ...say("rest", "checking the rest"), isOpen: true }];
}

function checksFact(checks: WorkChecks): WorkFact {
  const fact = (text: string, tone?: WorkFact["tone"]) => say("checks", text, tone, "checks");
  if ((checks.guard_blocked ?? 0) > 0 && !["waiting", "running", "looking", "old"].includes(checks.state)) {
    return fact(`${number(checks.guard_blocked ?? 0)} blocked`, "bad");
  }
  switch (checks.state) {
    case "none":
      return fact("no checks");
    case "looking":
      return { ...fact("looking for checks"), isOpen: true };
    case "waiting":
      return fact("checks waiting");
    case "running":
      return fact("running checks");
    case "old":
      return fact("not checked");
    case "stopped":
      return fact("checks stopped");
    case "passed":
      if ((checks.guard_warned ?? 0) > 0) return fact("Review findings", "bad");
      return fact(checks.passed > 0 ? `${number(checks.passed)} passed` : "checks passed", "strong");
    case "failed":
      return fact(checks.failed > 0 ? `${number(checks.failed)} failed` : "checks failed", "bad");
  }
}

function clashFact(clash?: WorkClash | null, main?: WorkMain | null, checks?: WorkChecks | null): WorkFact | null {
  // What has arrived has nothing left to clash with.
  if (!clash || main?.state === "in_main") return null;
  if (clash.state === "looking") return { ...say("clash", "checking clashes"), isOpen: true };
  if (clash.state === "none") return (checks?.guard_warned ?? 0) > 0 ? null : say("clash", "no clash");
  const other = clash.with?.find((one) => (one.kind ?? "lines") === clash.state);
  const isLines = clash.state === "lines";
  const tone = isLines ? (other?.is_main === false ? "strong" : "bad") : "quiet";
  if (!other) return say("clash", isLines ? "clash" : "same file", tone, "clash");
  const name = other.is_main ? (main?.branch ?? other.title) : other.title;
  const words = (one: string) => (isLines ? `clash with ${one}` : `same file as ${one}`);
  const short = cut(name, 24);
  return { ...say("clash", words(short), tone, "clash"), inFull: short === name ? undefined : words(name) };
}

function mainFact(main: WorkMain): WorkFact {
  const branch = main.branch || "main";
  const fact = (text: string, tone?: WorkFact["tone"]) => say("main", text, tone, "main");
  switch (main.state) {
    case "open":
      return fact(`not in ${branch}`);
    case "in_main":
      return fact(`in ${branch}`, "strong");
    case "lost":
      return fact(`${count(main.missing ?? 0, "line")} missing`, "bad");
    case "unclear":
      return fact(`${count(main.missing ?? 0, "line")} not found`);
    case "looking":
      return { ...fact(`verifying in ${branch}`), isOpen: true };
  }
}
