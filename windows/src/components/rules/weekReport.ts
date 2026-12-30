import { count, nameOf, number } from "../../model/words";
import { dollars, duration } from "./night";

/** The last seven days as `WeekReport.swift` reads and says them. */

type Raw = Record<string, unknown>;
const object = (value: unknown): Raw => (value && typeof value === "object" && !Array.isArray(value) ? (value as Raw) : {});
const text = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value.trim() : null);
const amount = (value: unknown): number => (typeof value === "number" && Number.isFinite(value) ? Math.max(0, value) : 0);
const list = (value: unknown): Raw[] => (Array.isArray(value) ? value.map(object) : []);

/** One line that leads to the sessions behind its number. */
export interface WeekLine {
  text: string;
  /** What `/api/week/items` calls it. */
  metric: string;
}

export interface Week {
  isEmpty: boolean;
  inMain: WeekLine;
  waiting: WeekLine[];
  /** A command that agents wait for most, and the project where it could be allowed. */
  allowable: { command: string; project: string } | null;
  caught: WeekLine[];
  guards: WeekLine[];
  rework: WeekLine[];
  spent: WeekLine[];
}

export interface WeekItem {
  id: string;
  sessionID: string | null;
  title: string;
  detail: string | null;
  isDeleted: boolean;
}

function tokens(value: number): string {
  if (value < 1000) return number(value);
  if (value < 999_500) return `${Math.round(value / 1000)}K`;
  return `${(value / 1_000_000).toLocaleString("en-US", { maximumFractionDigits: 1 })}M`;
}

const agentName = (one: Raw) => {
  const name = text(one.agent_name) ?? text(one.agent_id) ?? "";
  return name === "This Mac" || name === "local" ? "This computer" : name;
};

export function readWeek(value: unknown): Week {
  const raw = object(value);
  const [main, waited, caught] = [object(raw.in_main), object(raw.waiting), object(raw.caught)];
  const blocker = object(waited.top_blocker);

  const sessions = amount(main.sessions);
  const verified = amount(main.lines_verified);
  const reached = `${count(sessions, "session")} reached ${text(main.branch) ?? "main"}`;

  const command = text(blocker.command);
  const project = blocker.can_always_allow === true ? text(blocker.project) : null;
  const forYou = command ? amount(blocker.wait_seconds) || amount(waited.for_you_seconds) : amount(waited.for_you_seconds);
  const forAgents = amount(waited.for_agents_seconds);
  const median = amount(waited.for_agents_median_seconds);
  const waiting: WeekLine[] = [];
  if (command || forYou > 0) {
    const mostly = command ? `, mostly for \`${command}\`` : " for you";
    const ask = project ? ` Always allow it in ${text(blocker.project_name) ?? nameOf(project)}?` : "";
    waiting.push({ text: `Sessions waited ${duration(forYou)}${command ? " for you" : ""}${mostly}.${command ? ask : ""}`, metric: "waiting_you" });
  }
  if (forAgents > 0) waiting.push({ text: `You waited ${duration(forAgents)} for agents${median > 0 ? `, ${duration(median)} median` : ""}`, metric: "waiting_agents" });

  const checks = list(caught.checks).map((one) => {
    const name = text(one.check_name) ?? "";
    const [failures, removed] = [amount(one.failures), amount(one.removed_tests_stopped)];
    const parts = [
      failures > 0 ? `${name} caught ${count(failures, "failure")} in ${count(amount(one.sessions), "session")}` : name,
      removed > 0 && `${count(removed, "test removal")} stopped`,
    ];
    return { text: parts.filter(Boolean).join(", "), metric: `check:${name}` };
  });
  const guards = list(caught.guards).map((one) => ({ text: text(one.line) ?? "", metric: "guard" })).filter((one) => one.text);

  const rework = list(object(raw.rework).agents).map((one) => {
    const [fixes, undone] = [amount(one.needed_fixes ?? one.follow_up_fixes), amount(one.undone)];
    const parts = [`${number(amount(one.in_main))} in main`, fixes > 0 && `${number(fixes)} needed ${fixes === 1 ? "a fix" : "fixes"}`, undone > 0 && `${number(undone)} undone`];
    return { text: `${agentName(one)}: ${parts.filter(Boolean).join(", ")}`, metric: `rework:${text(one.agent_id) ?? ""}` };
  });

  const spent = list(object(raw.spend).agents).map((one) => {
    const [read, cached] = [amount(one.tokens_in), amount(one.tokens_cached)];
    const isLocal = one.is_local === true || one.agent_id === "local";
    const parts = isLocal
      ? [`${tokens(read)} read`, "$0"]
      : [
          `${tokens(read)} read`,
          read > 0 && cached > 0 && `${Math.round((100 * Math.min(cached, read)) / read)}% cached`,
          typeof one.estimated_usd === "number" && (one.estimated_usd > 0 ? `about ${dollars(one.estimated_usd)}` : "$0"),
        ];
    return { text: `${agentName(one)}: ${parts.filter(Boolean).join(", ")}`, metric: `spend:${text(one.agent_id) ?? ""}` };
  });

  return {
    isEmpty: !sessions && !waiting.length && !checks.length && !guards.length && !rework.length && !spent.length,
    inMain: { text: verified > 0 ? `${reached}, ${count(verified, "line")} verified` : reached, metric: "in_main" },
    waiting,
    allowable: command && project ? { command, project } : null,
    caught: checks,
    guards,
    rework,
    spent,
  };
}

export function readWeekItems(value: unknown): WeekItem[] {
  return list(object(value).items).map((one, index) => {
    const isDeleted = one.deleted === true;
    return {
      id: text(one.id) ?? `${text(one.session_id) ?? ""}:${index}`,
      sessionID: text(one.session_id),
      title: isDeleted ? "Deleted session" : (text(one.title) ?? ""),
      detail: text(one.detail),
      isDeleted,
    };
  });
}
