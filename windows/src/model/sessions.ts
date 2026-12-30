import type { ApprovalRequest, ProjectSummary, SessionSummary, UserQuestion, WorkState } from "../types/hypergravity";
import { isWaiting, stateOf } from "./work";
import { count, nameOf, parseTime, samePath } from "./words";

/** The list of sessions, as `SessionGroups.swift` orders it. */

const RANK: Record<WorkState, number> = { needs_you: 0, ready: 1, working: 2, done: 3 };
const TITLES: Record<WorkState, string> = { needs_you: "Needs you", ready: "Ready", working: "Working", done: "Done" };
const FEW_DONE = 5;
const FEW_PER_PROJECT = 3;
export const NO_FOLDER = "";

export interface PlanRoof {
  id: string;
  title: string;
  state: WorkState;
  summary: string;
  sessions: SessionSummary[];
  parts: number;
}

export type ListEntry = { id: string; session: SessionSummary; plan?: undefined } | { id: string; plan: PlanRoof; session?: undefined };

export interface SessionGroup {
  id: string;
  kind: "state" | "pinned" | "project";
  state: WorkState;
  title: string;
  /** The folder of a project. Sessions without one have `NO_FOLDER`. */
  path?: string;
  sessions: SessionSummary[];
}

export interface SessionList {
  groups: SessionGroup[];
  plans: Map<string, PlanRoof>;
  later: SessionSummary[];
  all: SessionSummary[];
  waiting: SessionSummary[];
}

export function projectOf(session: SessionSummary): string {
  return session.project_path ?? session.copy_of ?? session.workspace_path;
}

export function hasNoProject(session: SessionSummary): boolean {
  return session.without_project === true;
}

/** What a session calls its folder. A copy is known by the folder it was made from. */
export function folderName(session: SessionSummary): string {
  return hasNoProject(session) ? "No folder" : nameOf(session.copy_of ?? session.workspace_path);
}

export function isInCopy(session: SessionSummary): boolean {
  return Boolean(session.copy_of && session.copy_of !== session.workspace_path);
}

const byOrderThenTime = (a: SessionSummary, b: SessionSummary): number =>
  (a.work?.order ?? Infinity) - (b.work?.order ?? Infinity) || newer(a, b);

function newer(a: SessionSummary, b: SessionSummary): number {
  return b.updated_at.localeCompare(a.updated_at) || b.id.localeCompare(a.id);
}

const rank = (session: SessionSummary) => RANK[stateOf(session)];
const topState = (sessions: SessionSummary[]): WorkState =>
  sessions.map(stateOf).reduce((top, state) => (RANK[state] < RANK[top] ? state : top), "done" as WorkState);

export function listSessions(sessions: SessionSummary[], order: "state" | "project", projects: ProjectSummary[] = []): SessionList {
  // Work for another session is shown there. Here it only stands while it waits for the person.
  const seen = sessions.filter((one) => !one.archived_at && (!one.helper_of || stateOf(one) === "needs_you" || isWaiting(one)));
  const active = seen.filter((one) => !one.later_until);
  const sorted = [...active].sort((a, b) => {
    const [x, y] = [a.work?.order ?? Number.MAX_SAFE_INTEGER, b.work?.order ?? Number.MAX_SAFE_INTEGER];
    return x - y || newer(a, b);
  });
  const waiting = sorted.filter((one) => stateOf(one) === "needs_you");
  const groups = order === "state" ? byState(sorted, waiting) : byProject(active, projects);
  return {
    groups,
    plans: plansOf(active),
    later: seen.filter((one) => one.later_until).sort((a, b) => time(a.later_until) - time(b.later_until) || newer(a, b)),
    all: groups.flatMap((group) => group.sessions),
    waiting,
  };
}

const time = (raw: string | null | undefined) => parseTime(raw)?.getTime() ?? Number.MAX_SAFE_INTEGER;

function byState(sorted: SessionSummary[], waiting: SessionSummary[]): SessionGroup[] {
  const pinned = sorted.filter((one) => one.pinned && stateOf(one) !== "needs_you").sort((a, b) => rank(a) - rank(b));
  const group = (state: WorkState, sessions: SessionSummary[]): SessionGroup => ({ id: `state:${state}`, kind: "state", state, title: TITLES[state], sessions });
  return [
    group("needs_you", waiting),
    { id: "pinned", kind: "pinned" as const, state: topState(pinned), title: "Pinned", sessions: pinned },
    ...(["ready", "working", "done"] as const).map((state) => group(state, sorted.filter((one) => !one.pinned && stateOf(one) === state))),
  ].filter((one) => one.sessions.length > 0);
}

function byProject(active: SessionSummary[], projects: ProjectSummary[]): SessionGroup[] {
  const known = new Map(projects.map((project) => [samePath(project.path), project]));
  const buckets = new Map<string, SessionSummary[]>();
  for (const session of active) {
    const key = hasNoProject(session) ? NO_FOLDER : samePath(projectOf(session));
    buckets.set(key, [...(buckets.get(key) ?? []), session]);
  }
  const groups = [...buckets].flatMap(([key, members]): SessionGroup[] => {
    const state = topState(members);
    if (known.get(key)?.archived && state !== "needs_you") return [];
    const path = key === NO_FOLDER ? NO_FOLDER : (known.get(key)?.path ?? projectOf(members[0]));
    const needs = (one: SessionSummary) => (stateOf(one) === "needs_you" ? 0 : 1);
    return [
      {
        id: `project:${key}`,
        kind: "project",
        state,
        path,
        title: key === NO_FOLDER ? "No folder" : nameOf(path),
        sessions: members.sort(
          (a, b) => needs(a) - needs(b) || Number(b.pinned ?? false) - Number(a.pinned ?? false) || rank(a) - rank(b) || byOrderThenTime(a, b) || newer(a, b)
        ),
      },
    ];
  });
  const recent = (group: SessionGroup) => group.sessions.reduce((last, one) => (one.updated_at > last ? one.updated_at : last), "");
  const isPinned = (group: SessionGroup) => Number(known.get(group.id.slice("project:".length))?.pinned ?? false);
  const needs = (group: SessionGroup) => Number(group.state === "needs_you");
  return groups.sort(
    (a, b) =>
      needs(b) - needs(a) ||
      isPinned(b) - isPinned(a) ||
      RANK[a.state] - RANK[b.state] ||
      recent(b).localeCompare(recent(a)) ||
      a.title.toLowerCase().localeCompare(b.title.toLowerCase())
  );
}

/** Parts of one plan stand under one line. */
function plansOf(active: SessionSummary[]): Map<string, PlanRoof> {
  const plans = new Map<string, SessionSummary[]>();
  for (const session of active) {
    const id = session.work?.group?.id;
    if (id) plans.set(id, [...(plans.get(id) ?? []), session]);
  }
  return new Map(
    [...plans].map(([id, members]) => {
      const sessions = members.sort((a, b) => (a.work?.group?.part ?? 0) - (b.work?.group?.part ?? 0) || newer(a, b));
      const title = sessions.map((one) => one.work?.group?.title).find(Boolean) ?? sessions[0].title;
      const parts = Math.max(sessions.length, ...sessions.map((one) => one.work?.group?.of ?? 0));
      return [id, { id, title, state: topState(sessions), summary: planSummary(sessions), sessions, parts }];
    })
  );
}

function planSummary(sessions: SessionSummary[]): string {
  const waits = sessions.filter((one) => stateOf(one) === "working" && one.work?.group?.waits_for);
  const rest = sessions.filter((one) => !waits.includes(one));
  const of = (state: WorkState) => rest.filter((one) => stateOf(one) === state).length;
  return [
    of("working") && `${of("working")} working`,
    waits.length === 1 && `1 waiting for ${waits[0].work?.group?.waits_for}`,
    waits.length > 1 && `${waits.length} waiting`,
    of("needs_you") && (of("needs_you") === 1 ? "1 needs you" : `${of("needs_you")} need you`),
    of("ready") && `${of("ready")} ready`,
    of("done") && `${of("done")} done`,
  ]
    .filter(Boolean)
    .join(", ");
}

function allEntries(group: SessionGroup, plans: Map<string, PlanRoof>): ListEntry[] {
  const shown = new Set<string>();
  return group.sessions.flatMap((session): ListEntry[] => {
    const plan = plans.get(session.work?.group?.id ?? "");
    if (!plan) return [{ id: session.id, session }];
    const isPinned = plan.state !== "needs_you" && plan.sessions.some((one) => one.pinned);
    const belongs = group.kind === "project" || (group.kind === "pinned" ? isPinned : !isPinned && plan.state === group.state);
    if (!belongs || shown.has(plan.id)) return [];
    shown.add(plan.id);
    return [{ id: `plan:${plan.id}`, plan }];
  });
}

/** What a group shows: a few of those that are done, and all that someone may look for. */
export function entriesOf(group: SessionGroup, plans: Map<string, PlanRoof>, openID: string | null, isExpanded: boolean): { shown: ListEntry[]; hidesSome: boolean } {
  const all = allEntries(group, plans);
  const isProject = group.kind === "project";
  const limit = isProject ? FEW_PER_PROJECT : group.kind === "state" && group.state === "done" ? FEW_DONE : Infinity;
  const few = all.filter((entry, index) => {
    if (index < limit) return true;
    const sessions = entry.session ? [entry.session] : entry.plan.sessions;
    if (sessions.some((one) => one.id === openID)) return true;
    return isProject && sessions.some((one) => one.pinned || stateOf(one) !== "done");
  });
  return { shown: isExpanded ? all : few, hidesSome: few.length < all.length };
}

const STATE_WORDS: Record<string, string> = { loading_model: "Loading model", thinking: "Thinking", streaming: "Writing" };

export interface SessionLine {
  /** One sentence, with code between backticks. */
  reason: string;
  folder: string | null;
}

/** Why a session stands where it does. */
export function lineOf(session: SessionSummary, approval?: ApprovalRequest, question?: UserQuestion): SessionLine {
  const { work } = session;
  const folder = hasNoProject(session) ? null : folderName(session);
  if (isWaiting(session)) {
    if (approval) {
      const isKnown = work?.why === "approval" && (!work.asks || work.asks.id === approval.id);
      return { reason: isKnown && work.line ? work.line : approval.summary, folder };
    }
    if (question) return { reason: question.question.replace(/\s+/g, " ").trim(), folder };
    return { reason: work?.line || (session.has_pending_question ? "Waiting for your answer" : "Waiting for you"), folder };
  }
  if (work?.line) return { reason: work.line, folder };
  if (work?.guard?.line) return { reason: work.guard.line, folder };
  if (session.is_active) {
    const step = session.plan_steps.find((one) => one.status === "in_progress");
    const focus = session.active_state === "running_tool" ? session.current_focus?.replace(/\s+/g, " ").trim() : "";
    return { reason: step?.title || focus || STATE_WORDS[session.active_state ?? ""] || "Working", folder: null };
  }
  return { reason: folder ? `${folder}, not started` : "Not started", folder: null };
}

/** Since when it runs, for the clock at the right. */
export function runsSince(session: SessionSummary): Date | null {
  if (session.work?.why === "checking") return parseTime(session.work.checks?.at);
  if (session.work?.why === "landing") return parseTime(session.work.landing?.at);
  return session.is_active && !isWaiting(session) ? parseTime(session.active_started_at) : null;
}

export interface LaterChoice {
  title: string;
  value: () => string;
}

/** Until when a session can be put aside. */
export function laterChoices(now = new Date()): LaterChoice[] {
  const at = (days: number, hour: number) => () => new Date(now.getFullYear(), now.getMonth(), now.getDate() + days, hour).toISOString();
  return [
    { title: "In 1 hour", value: () => new Date(Date.now() + 3_600_000).toISOString() },
    now.getHours() < 17 ? { title: "Later today, 6:00 PM", value: at(0, 18) } : { title: "Tomorrow, 9:00 AM", value: at(1, 9) },
    { title: "Next Monday, 9:00 AM", value: at((8 - now.getDay()) % 7 || 7, 9) },
    { title: "Until it needs you", value: () => "needs_you" },
  ];
}

export const updates = (value: number) => count(value, "update");
