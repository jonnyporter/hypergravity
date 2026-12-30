import type { AgentInfo, WorkerAgentUsage } from "../types/hypergravity";

/** Plan limits as `PlanLimits` and `PlanReading` say them on the Mac. */

export type Amount = { used: number } | "usedUp" | "startedOver" | "noNumbers";

export interface Span {
  /** "Week", "5 hours", or whatever the agent calls it. */
  name: string;
  amount: Amount;
  resetsAt: number | null;
}

export interface LimitsRow {
  id: string;
  name: string;
  /** The number that stands in the column. */
  main: Span;
  others: Span[];
  /** When the numbers were read, if that is long ago. */
  asOf: number | null;
  /** At this pace the plan runs out here, before it starts over. */
  lastsUntil: number | null;
}

interface Usage {
  name: string;
  /** 0 to 1 */
  used: number;
  resets_at?: number | null;
}

/** What the helper adds to an agent beyond the shared type. */
type Planned = AgentInfo & { usage?: Usage[]; usage_at?: number | null; state?: string; plan?: string | null; parent_id?: string | null; label?: string | null; place_id?: string | null; kind?: string };

const FRESH_FOR = 15 * 60;
const PLAN_AGENTS = ["claude", "codex", "antigravity"];

const wordsIn = (span: Span) => span.name.split(" ").filter(Boolean);
const isWeek = (span: Span) => span.name === "Week";
const isOfModel = (span: Span) => {
  const words = wordsIn(span);
  return words.length > 2 && words[0] === "seven" && words[1] === "day";
};

/** "seven day opus" reads as "Week, Opus". */
export function spanTitle(span: Span): string {
  if (!isOfModel(span)) return span.name;
  return `Week, ${wordsIn(span).slice(2).map((word) => word[0].toUpperCase() + word.slice(1).toLowerCase()).join(" ")}`;
}

/** The longer, the higher. */
function rank(span: Span): number {
  const lower = span.name.toLowerCase();
  if (isWeek(span)) return 6;
  if (lower.includes("month")) return 5;
  if (lower.startsWith("seven day") || lower.includes("week")) return 4;
  if (lower.includes("day")) return 3;
  if (lower.includes("hour")) return 2;
  return lower.includes("minute") ? 1 : 0;
}

function amountOf(used: number, resetsAt: number | null, now: number): Amount {
  if (resetsAt !== null && resetsAt <= now) return "startedOver";
  if (!Number.isFinite(used)) return "noNumbers";
  if (used >= 1) return "usedUp";
  // What is left is rounded down, as the agents do it: of 12.9 percent there are 12.
  const left = Math.floor((1 - Math.max(0, used)) * 100 + 1e-6);
  return { used: Math.min(99, 100 - left) };
}

function spanOf(usage: Usage, now: number): Span {
  const amount = amountOf(usage.used, usage.resets_at ?? null, now);
  return { name: usage.name, amount, resetsAt: amount === "startedOver" ? null : (usage.resets_at ?? null) };
}

export function planLimits(agents: AgentInfo[], workers: WorkerAgentUsage[] = [], now = Date.now() / 1000): LimitsRow[] {
  const known = new Map(workers.map((one) => [one.id, one]));
  return (agents as Planned[]).flatMap((agent): LimitsRow[] => {
    if ((agent.kind !== "builtin" && agent.kind !== "account") || agent.id === "local" || agent.id === "phone") return [];
    if (agent.place_id && agent.place_id !== "local") return [];
    const entry = known.get(agent.id);
    const usage = (agent.usage?.length ? agent.usage : (entry?.usage as unknown as Usage[] | undefined)) ?? [];
    const state = agent.state ?? (agent.status === "ready" ? "ready" : undefined);
    // While one that was ready is looked at again, its row stays.
    if (state !== "ready" && !(state === "checking" && usage.length)) return [];
    const outlook = entry?.outlook as { used_up_until?: number | null; seen_at?: number; runs_out_at?: number | null; resets_at?: number | null } | null | undefined;
    if (!usage.length && !agent.plan && !outlook && !PLAN_AGENTS.includes(agent.parent_id ?? agent.id)) return [];

    let spans = usage.map((one) => spanOf(one, now));
    const stopped = outlook?.used_up_until && outlook.used_up_until > now ? outlook.used_up_until : null;
    if (!spans.length) {
      // Numbers were read once, and the helper drops those whose time has passed.
      const amount: Amount = stopped ? "usedUp" : (outlook?.seen_at ?? 0) > 0 ? "startedOver" : "noNumbers";
      spans = [{ name: "Week", amount, resetsAt: stopped }];
    }
    const main = spans.reduce((best, one) => (rank(one) > rank(best) ? one : best));
    const read = (agent.usage?.length ? agent.usage_at : null) ?? outlook?.seen_at ?? 0;
    const counts = spans.some(({ amount }) => amount === "usedUp" || typeof amount === "object");
    const out = outlook?.runs_out_at ?? 0;
    const lasts = !stopped && main.amount !== "usedUp" && out > now && out < (outlook?.resets_at ?? 0);
    return [
      {
        id: agent.id,
        name: agent.label && !agent.name.endsWith(`, ${agent.label}`) ? `${agent.name}, ${agent.label}` : agent.name,
        main,
        others: spans.filter((one) => one !== main),
        asOf: counts && read > 0 && now - read > FRESH_FOR ? read : null,
        lastsUntil: lasts ? out : null,
      },
    ];
  });
}

/** Without the plans about which no number has been read yet. */
export function withNumbers(rows: LimitsRow[]): LimitsRow[] {
  return rows.filter((row) => [row.main, ...row.others].some((span) => span.amount !== "noNumbers"));
}

/** "Today, 4:00 PM" alone in its column, "today at 4:00 PM" after "resets", "today, 4:00 PM" after "Updated". */
export function moment(timestamp: number, form: "column" | "sentence" | "since" = "column", now = Date.now() / 1000): string {
  const date = new Date(timestamp * 1000);
  const clock = date.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  const day = (at: Date) => new Date(at.getFullYear(), at.getMonth(), at.getDate()).getTime();
  const today = new Date(now * 1000);
  if (day(date) === day(today)) return form === "column" ? `Today, ${clock}` : form === "sentence" ? `today at ${clock}` : `today, ${clock}`;
  if (day(date) === day(new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1))) return form === "column" ? `Tomorrow, ${clock}` : `tomorrow at ${clock}`;
  return `${date.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" })}, ${clock}`;
}

/** Few words instead of a number, which run over both columns. */
export const hasNoNumber = (row: LimitsRow): boolean => row.main.amount === "startedOver" || row.main.amount === "noNumbers";

/** What stands in the column. A span that is not the week says its name. */
export function columnOf(span: Span): string {
  const { amount } = span;
  const value = typeof amount === "object" ? `${amount.used}%` : amount === "usedUp" ? "Used up" : amount === "startedOver" ? "Limit reset" : "No data";
  return isWeek(span) || amount === "noNumbers" ? value : `${spanTitle(span)}: ${value}`;
}

/** "5 hours: 12% used, resets today at 4:00 PM" */
function lineOf(span: Span, now: number): string {
  const { amount } = span;
  const value = typeof amount === "object" ? `${amount.used}% used` : amount === "usedUp" ? "Used up" : amount === "startedOver" ? "limit reset, not checked yet" : "No data";
  const line = `${spanTitle(span)}: ${value}`;
  return span.resetsAt === null ? line : `${line}, resets ${moment(span.resetsAt, "sentence", now)}`;
}

/** The quiet lines under a row. */
export function notesOf(row: LimitsRow, now = Date.now() / 1000): string[] {
  return [
    ...(row.main.amount === "startedOver" ? ["Not checked since reset"] : []),
    ...row.others.map((span) => lineOf(span, now)),
    ...(row.lastsUntil === null ? [] : [`At this pace, it lasts until ${moment(row.lastsUntil, "sentence", now)}`]),
    ...(row.asOf === null ? [] : [`Updated ${moment(row.asOf, "since", now)}`]),
  ];
}
