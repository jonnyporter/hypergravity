import type { AppPreferences } from "../state/preferences";
import type { ApprovalRequest, PendingWork, SessionSummary, Work } from "../types/hypergravity";
import { folderName, hasNoProject } from "./sessions";
import { stateOf } from "./work";

/**
 * When something is worth a notification, as `NotificationPolicy.swift` and
 * `MacNotificationState.swift`. It knows nothing of the system that shows them.
 */
export type NoticeChoice = AppPreferences["notificationsMode"];
export type NoticeActionId = "allow" | "always" | "review" | "deny" | "answer";

export interface Alert {
  /** The same thing never alerts twice. */
  eventId: string;
  sessionId: string;
  needsYou: boolean;
  title: string;
  subtitle: string;
  body: string;
  actions: Array<{ id: NoticeActionId; title: string }>;
  hasSound: boolean;
  approval: ApprovalRequest | null;
  /** It can be allowed from the notification: harmless, sandboxed and shown in full. */
  isSafe: boolean;
}

export interface Seen {
  sessions: SessionSummary[];
  pending: PendingWork;
  choice: NoticeChoice;
  /** The session that the person has in front of them. */
  inFront: string | null;
  now: number;
}

const GRACE = 5000;
const MOST_REMEMBERED = 2000;
const TITLES: Record<NoticeActionId, string> = { allow: "Allow", always: "Always here", review: "Review", deny: "Deny", answer: "Answer" };

export function alerts(needsYou: boolean, choice: NoticeChoice): boolean {
  return choice === "all" || (choice === "needs_you" && needsYou);
}

/** 48 characters at most, cut at a word where that leaves enough. */
export function shortTitle(raw: string, most = 48): string {
  const text = raw.split(/\s+/).filter(Boolean).join(" ");
  const letters = [...text];
  if (letters.length <= most) return text || "Hypergravity";
  let kept = letters.slice(0, most - 1).join("");
  const space = kept.lastIndexOf(" ");
  if (/[\p{L}\p{N}]/u.test(letters[most - 1]) && space * 2 >= most - 1) kept = kept.slice(0, space);
  return `${kept.replace(/[\s\p{P}]+$/u, "") || letters.slice(0, most - 1).join("")}…`;
}

const plain = (text: string | null | undefined): string => (text ?? "").replace(/`/g, "").trim();

function eventOf(session: SessionSummary, work: Work): string {
  return work.event_id?.trim() || (work.asks ? `${work.asks.kind}:${work.asks.id}` : `work:${session.id}:${work.why}:${work.order ?? 0}`);
}

export class NoticeState {
  private isSeeded = false;
  private told = new Map<string, Alert>();
  private live = new Map<string, Alert>();
  private sent = new Set<string>();
  private unseen = new Set<string>();
  private dismissed = new Set<string>();
  private awaiting = new Map<string, number>();
  private fallbacks = new Set<string>();

  /** What to show now, and what no longer holds. */
  next(seen: Seen): { show: Alert[]; remove: string[]; waitsUntil: number | null } {
    const found: Array<{ alert: Alert; order: number; isFallback: boolean; replaces: boolean }> = [];
    const events = new Set<string>();
    const active = new Map<string, Alert>();
    const awaiting = new Map<string, number>();
    let waitsUntil: number | null = null;

    for (const session of seen.sessions) {
      const work = session.work ?? null;
      const order = work?.order ?? Number.MAX_SAFE_INTEGER;
      const base = { sessionId: session.id, title: shortTitle(session.title), subtitle: hasNoProject(session) ? "" : folderName(session) };
      const add = (alert: Omit<Alert, keyof typeof base>, matching: Work | null) => {
        const full: Alert = { ...base, ...alert };
        active.set(full.eventId, full);
        let replaces = false;
        if (matching) replaces = this.fallbacks.has(full.eventId);
        else if (work && this.isSeeded) {
          // The helper says a moment later in its own careful words what is at stake.
          const since = this.awaiting.get(full.eventId) ?? seen.now;
          awaiting.set(full.eventId, since);
          if (seen.now - since < GRACE) {
            waitsUntil = Math.min(waitsUntil ?? Infinity, since + GRACE);
            return;
          }
        }
        found.push({ alert: full, order, isFallback: !matching && work !== null, replaces });
      };

      for (const approval of seen.pending.approvals.filter((one) => one.session_id === session.id)) {
        const matching = work?.asks?.kind === "approval" && work.asks.id === approval.id ? work : null;
        const eventId = matching?.event_id?.trim() || `approval:${approval.id}`;
        events.add(eventId);
        if (!this.holds(eventId, matching?.seen)) continue;
        const isSandboxed = approval.sandboxed === true;
        const atStake = (matching?.asks?.at_stake ?? true) || !isSandboxed;
        const fits = Boolean(matching?.asks?.fits_banner) && isSandboxed;
        const body = plain(matching?.line ?? approval.summary);
        const canAlways = !atStake && fits && Boolean([matching?.next, ...(matching?.also ?? [])].some((step) => step?.do === "always_allow"));
        const isSafe = fits && !atStake && body !== "";
        const actions: NoticeActionId[] = isSafe ? ["allow", "deny", ...(canAlways ? (["always"] as const) : [])] : ["review", "deny"];
        add({ eventId, needsYou: true, body, actions: named(actions), hasSound: true, approval, isSafe }, matching);
      }
      for (const question of seen.pending.questions.filter((one) => one.session_id === session.id)) {
        const matching = work?.asks?.kind === "question" && work.asks.id === question.id ? work : null;
        const eventId = matching?.event_id?.trim() || `question:${question.id}`;
        events.add(eventId);
        if (!this.holds(eventId, matching?.seen)) continue;
        add({ eventId, needsYou: true, body: plain(matching?.line ?? question.question), actions: named(["answer"]), hasSound: true, approval: null, isSafe: false }, matching);
      }

      if (!work || work.asks?.kind === "approval" || work.asks?.kind === "question") continue;
      const state = stateOf(session);
      if (state !== "needs_you" && state !== "ready") continue;
      const eventId = eventOf(session, work);
      events.add(eventId);
      if (state === "ready" && work.seen !== false) continue;
      if (!this.holds(eventId, work.seen)) continue;
      const actions = named(work.asks?.kind === "secret" || work.why === "secret" ? ["answer"] : []);
      add({ eventId, needsYou: state === "needs_you", body: plain(work.line), actions, hasSound: state === "needs_you", approval: null, isSafe: false }, work);
    }

    this.live = active;
    this.awaiting = awaiting;
    keepOnly(this.unseen, active);
    keepOnly(this.dismissed, events);
    keepOnly(this.fallbacks, active);

    if (!this.isSeeded) {
      // What waited before the app started is in the list, and no news.
      this.isSeeded = true;
      active.forEach((_, id) => this.sent.add(id));
      return { show: [], remove: [], waitsUntil };
    }

    const remove = [...this.told].filter(([id, alert]) => !active.has(id) || !alerts(alert.needsYou, seen.choice)).map(([id]) => id);
    remove.forEach((id) => {
      this.told.delete(id);
      this.fallbacks.delete(id);
    });

    const show: Alert[] = [];
    found.sort((a, b) => a.order - b.order || a.alert.eventId.localeCompare(b.alert.eventId));
    for (const { alert, isFallback, replaces } of found) {
      const id = alert.eventId;
      if (!replaces && this.sent.has(id)) continue;
      this.fallbacks.delete(id);
      this.sent.add(id);
      if (seen.inFront === alert.sessionId || !alerts(alert.needsYou, seen.choice)) continue;
      if (isFallback) this.fallbacks.add(id);
      this.told.set(id, alert);
      show.push(alert);
    }
    for (const id of this.sent) {
      if (this.sent.size <= MOST_REMEMBERED) break;
      if (!active.has(id)) this.sent.delete(id);
    }
    return { show, remove, waitsUntil };
  }

  /** The alert that was clicked, as it holds now. One from before a restart has lost its rights. */
  find(eventId: string): { alert: Alert; isCurrent: boolean } | null {
    const told = this.told.get(eventId);
    if (told) return { alert: told, isCurrent: true };
    const live = this.live.get(eventId);
    return live ? { alert: live, isCurrent: false } : null;
  }

  /** Something is over for a notification once it was seen, but not when it was never unseen. */
  private holds(id: string, isSeen: boolean | undefined): boolean {
    if (isSeen === undefined) return true;
    if (!isSeen) {
      this.unseen.add(id);
      this.dismissed.delete(id);
      return true;
    }
    if (this.unseen.delete(id)) {
      this.dismissed.add(id);
      return false;
    }
    return !this.dismissed.has(id);
  }
}

function named(ids: readonly NoticeActionId[]): Alert["actions"] {
  return ids.map((id) => ({ id, title: TITLES[id] }));
}

function keepOnly(set: Set<string>, kept: { has: (id: string) => boolean }): void {
  for (const id of set) if (!kept.has(id)) set.delete(id);
}
