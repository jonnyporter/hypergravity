import { planLimits, notesOf } from "../../../model/limits";
import { count, nameOf, number } from "../../../model/words";
import type { AgentInfo } from "../../../types/hypergravity";
import { agentName, type Agent, type Usage } from "../../settings/wire";
import { LOCAL, type Amounts, type Guards, type Outlook, type Run, type TrackRecord } from "./wire";

const millions = (value: number) => (value / 1e6).toLocaleString("en-US", { maximumFractionDigits: 1 });

/** "1.2M", "680K" or "420" */
function tokenCount(tokens: number): string {
  if (tokens < 1000) return number(tokens);
  const thousands = Math.round(tokens / 1000);
  return thousands < 1000 ? `${thousands}K` : `${millions(Math.max(tokens, 1e6))}M`;
}

const dollars = (amount: number): string => (amount > 0 ? `$${amount.toFixed(2)}` : "$0");
export const hasUsage = (cost: Amounts): boolean => (cost.tokens_in ?? 0) > 0 || (cost.tokens_out ?? 0) > 0 || cost.estimated_usd != null;

export function costLine(cost: Amounts, isLocal: boolean): string {
  if (!hasUsage(cost)) return "Doesn’t report cost";
  const read = cost.tokens_in ?? 0;
  if (isLocal) return `${tokenCount(read)} read, $0`;
  const cached = read > 0 ? Math.min(100, Math.round(((cost.tokens_cached ?? 0) / read) * 100)) : 0;
  return [`${tokenCount(read)} read`, ...(cached > 0 ? [`${cached}% cached`] : []), ...(cost.estimated_usd == null ? [] : [`about ${dollars(cost.estimated_usd)} if billed by API`])].join(", ");
}

export const modelLine = (model: Amounts, isLocal: boolean): string => `${costLine(model, isLocal)} · ${tokenCount(model.tokens_out ?? 0)} written`;

const EARLY = 1 / 7;
const SLACK = 0.1;

export function paceLine(outlook: Outlook, now = Date.now() / 1000): string {
  const { left, to_come, used_up_until, runs_out_at } = outlook;
  if ((used_up_until ?? 0) > now || left - to_come < -SLACK) return "Running ahead of pace";
  return left < to_come || (to_come < 1 - EARLY && runs_out_at != null) ? "Usage pace is tight" : "Room for long work";
}

const rounds = (value: number) => count(Math.round(Math.max(0, value)), "round");

export function recordLine(record: TrackRecord, project: string | null): string {
  const core = `${number(record.landed)} of ${number(record.sessions)} reached main`;
  return [
    project ? `In ${project}, ${core}` : core,
    ...(record.median_minutes == null ? [] : [`${Math.round(Math.max(0, record.median_minutes))} min median`]),
    ...(record.median_rounds == null ? [] : [rounds(record.median_rounds)]),
  ].join(", ");
}

export function runLine(run: Run): string {
  return [
    ...(run.project ? [nameOf(run.project)] : []),
    ...(run.outcome ? [run.outcome] : []),
    ...(run.minutes == null ? [] : [`${Math.round(Math.max(0, run.minutes))} min`]),
    ...(run.rounds == null ? [] : [rounds(run.rounds)]),
    ...(run.estimated_usd == null ? [] : [run.agent_id === LOCAL ? "$0" : dollars(run.estimated_usd)]),
  ].join(", ");
}

export const runTitle = (run: Run): string => (!run.deleted && run.title) || "Deleted session";

export const guardsLine = (guards: Guards): string =>
  `Warns an agent if the same error happens ${number(guards.same_error_limit)} times. Stops work below ${guards.min_free_disk_gb.toLocaleString("en-US", { maximumFractionDigits: 1 })} GB of free disk space.`;

/** One line for each span of time, the longest first. */
export function usageLines(usage: Usage[]): string[] {
  const [row] = planLimits([{ id: "one", name: "", kind: "account", state: "ready", usage } as unknown as AgentInfo]);
  if (!usage.length || !row) return [];
  return notesOf({ ...row, main: { name: "", amount: "noNumbers", resetsAt: null }, others: [row.main, ...row.others], asOf: null, lastsUntil: null });
}

/** What stands at the right of an agent's name, unless something is wrong with it. */
export function standingOf(agent: Agent): string | null {
  if (agent.kind === "api") return agent.has_key ? "Custom, key saved" : "Custom, key missing";
  if (agent.state === "checking") return "Checking status";
  if (agent.state !== "ready") return null;
  if (agent.kind === "builtin" && ["pi", "muse"].includes(agent.id) && agent.notes?.length) return agent.notes[0];
  return ["Ready", agent.plan, agent.found_in && `from the ${agent.found_in} app`].filter(Boolean).join(", ");
}

export function workerName(id: string, agents: Agent[]): string {
  if (id === LOCAL) return "Model on this computer";
  const agent = agents.find((one) => one.id === id);
  return agent ? agentName(agent) : id;
}
