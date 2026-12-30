import { count, nameOf, number, parseTime } from "../../model/words";
import { Store } from "../../state/store";

/** The night as `NightShift.swift` reads and says it. */

type Raw = Record<string, unknown>;
const object = (value: unknown): Raw => (value && typeof value === "object" && !Array.isArray(value) ? (value as Raw) : {});
const text = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value.trim() : null);
const amount = (value: unknown, otherwise = 0): number => (typeof value === "number" && Number.isFinite(value) ? value : otherwise);
const list = (value: unknown): Raw[] => (Array.isArray(value) ? value.map(object) : []);

export interface NightSettings {
  morningHour: number;
  diskFloor: number;
  onlyWhenIdle: boolean;
}

export interface Night {
  state: "draft" | "running" | "paused" | "stopping" | "stopped" | "completed" | "unknown";
  power: { canStart: boolean; summary: string | null; reason: string | null } | null;
  settings: NightSettings;
  queued: number;
  lastReport: string | null;
}

/** The night that is on the screen, for the commands that act on it. */
export const shownNight = new Store<{ state: Night["state"] }>({ state: "unknown" });

export interface NightItem {
  id: string;
  project: string;
  title: string;
  agent: string;
  agentName: string;
  mode: string;
  sandbox: string;
  approvesItself: boolean;
  fit: string;
  reason: string | null;
}

export interface NightPlan {
  hash: string;
  morningTarget: string | null;
  items: NightItem[];
}

export interface ReportItem {
  id: string;
  sessionID: string | null;
  title: string;
  note: string;
}

export interface NightReport {
  id: string;
  isUnread: boolean;
  stopReason: string | null;
  ready: ReportItem[];
  needsYou: ReportItem[];
  notDone: ReportItem[];
  cost: { lines: string[]; dollars: string; time: string };
}

const STATES = ["draft", "running", "paused", "stopping", "stopped", "completed"] as const;

export function readNight(value: unknown): Night {
  const raw = object(value);
  const [shift, power, settings] = [object(raw.shift), object(raw.power), object(raw.settings)];
  return {
    state: shift.state == null ? "draft" : (STATES.find((one) => one === shift.state) ?? "unknown"),
    power: raw.power ? { canStart: power.can_start === true, summary: text(power.summary), reason: text(power.reason) } : null,
    settings: { morningHour: amount(settings.morning_hour, 7), diskFloor: amount(settings.disk_floor_gb, 5), onlyWhenIdle: settings.only_when_idle !== false },
    queued: amount(raw.queued_count),
    lastReport: text(object(raw.last_report).shift_id),
  };
}

const nameOfAgent = (id: string, name: string | null) => (name && name !== "This Mac" ? name : id === "local" ? "This computer" : id);

export function readPlan(value: unknown): NightPlan {
  const raw = object(value);
  return {
    hash: text(raw.plan_hash) ?? "",
    morningTarget: text(raw.morning_target),
    items: list(raw.items).map((item) => {
      const agent = text(item.assigned_agent) ?? "local";
      return {
        id: String(item.id ?? ""),
        project: text(item.project) ?? "",
        title: text(item.title) ?? "",
        agent,
        agentName: nameOfAgent(agent, text(item.agent_name)),
        mode: text(item.agent_mode) ?? "agent",
        sandbox: text(item.sandbox_policy) ?? "workspace",
        approvesItself: item.auto_approve === true,
        fit: text(item.fit) ?? text(item.fit_state) ?? "",
        reason: text(item.reason) ?? text(item.defer_reason),
      };
    }),
  };
}

export function readReport(value: unknown): NightReport | null {
  const raw = object(value);
  const id = text(raw.shift_id);
  if (!id) return null;
  const items = (all: unknown, note: string): ReportItem[] =>
    list(all).map((item, index) => ({ id: text(item.task_id) ?? String(index), sessionID: text(item.session_id), title: text(item.title) ?? "", note: text(item[note]) ?? "" }));
  const cost = object(raw.cost);
  return {
    id,
    isUnread: raw.is_unread === true,
    stopReason: text(raw.stop_reason),
    ready: items(raw.ready, "proof"),
    needsYou: items(raw.needs_you, "question"),
    notDone: items(raw.not_done, "reason"),
    cost: {
      lines: list(cost.by_agent).map((one) => {
        const agent = text(one.agent_id) ?? "local";
        const tasks = count(amount(one.tasks), "task");
        return agent === "local" ? `Model on this computer, ${tasks}, $0` : `${nameOfAgent(agent, text(one.agent_name))}, ${tasks}, about ${dollars(amount(one.estimated_usd))}`;
      }),
      dollars: dollars(amount(cost.estimated_usd)),
      time: `Total time ${duration(amount(cost.duration_seconds))}`,
    },
  };
}

// Words

export const dollars = (value: number) => (value > 0 ? `$${value.toFixed(2)}` : "$0");

export function duration(seconds: number): string {
  const total = Math.round(Math.max(0, seconds));
  if (total < 60) return `${total} s`;
  const [hours, minutes] = [Math.floor(total / 3600), Math.floor((total % 3600) / 60)];
  if (!hours) return `${minutes} min`;
  return minutes ? `${hours} h ${String(minutes).padStart(2, "0")} min` : `${hours} h`;
}

export const hourWords = (hour: number) => `${hour % 12 || 12}:00 ${hour >= 12 ? "PM" : "AM"}`;

/** The clock of the target in the zone that it was written in. */
function targetClock(target: string | null, hour: number): string {
  const [, hours, minutes] = /T(\d\d):(\d\d)/.exec(target ?? "") ?? [];
  if (hours === undefined || !parseTime(target)) return hourWords(hour);
  return `${Number(hours) % 12 || 12}:${minutes} ${Number(hours) >= 12 ? "PM" : "AM"}`;
}

/** Someone who chose an afternoon does not read about a night. */
export function nightWords(hour: number) {
  const isNight = hour >= 4 && hour <= 11;
  return {
    queue: isNight ? "Queue for tonight" : "Queue for later",
    editTime: isNight ? "Edit morning time" : "Edit end time",
    empty: isNight ? "No tasks queued for tonight." : "No tasks queued.",
    building: isNight ? "Building tonight’s plan" : "Building the plan",
    status: (tasks: number, target: string | null) => {
      const queued = `${count(tasks, "task")} queued`;
      return isNight ? `Tonight, ${queued}, morning target ${targetClock(target, hour)}` : `${queued}, done by ${targetClock(target, hour)}`;
    },
  };
}

const MODES: Record<string, string> = { ask: "Ask", plan: "Plan", agent: "Confirm", auto: "Auto", bypass: "Bypass" };
const SANDBOXES: Record<string, string> = { workspace: "Project", read_only: "Read-only", unrestricted: "Unrestricted" };

export function planLines(item: NightItem): string[] {
  const fit = item.fit === "fits" ? (item.agent === "local" ? "Fits, free" : (item.reason ?? "Fits")) : (item.reason ?? (item.fit === "waits" ? "Waiting, near limit" : ""));
  const about = [nameOf(item.project), item.agentName, fit, item.reason === fit ? "" : (item.reason ?? "")];
  return [
    about.filter(Boolean).join(" · "),
    `${MODES[item.mode] ?? "Confirm"} · ${SANDBOXES[item.sandbox] ?? "Project"}`,
    ...(item.approvesItself ? ["Project file edits are allowed. Unapproved commands wait for you."] : []),
  ];
}

export function reportCounts({ ready, needsYou, notDone }: NightReport): string {
  const parts = [
    (ready.length > 0 || (!needsYou.length && !notDone.length)) && `${number(ready.length)} ready`,
    needsYou.length > 0 && count(needsYou.length, "needs you", "need you"),
    notDone.length > 0 && `${number(notDone.length)} not done`,
  ].filter(Boolean);
  return parts.join(", ");
}

/** The order after one task moved up or down. */
export function moved(items: NightItem[], id: string, by: -1 | 1): string[] {
  const ids = items.map((item) => item.id);
  const at = ids.indexOf(id);
  const other = at + by;
  if (at < 0 || other < 0 || other >= ids.length) return ids;
  ids[at] = ids[other];
  ids[other] = id;
  return ids;
}
