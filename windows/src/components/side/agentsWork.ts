import { number } from "../../model/words";
import type { ChatMessage, ToolCallItem } from "../../types/hypergravity";
import { effortWord } from "../composer/efforts";
import { argumentsOf, isSwarm, markOfTool, providerOf } from "../conversation/stepWords";
import { spokenMarkKind, type MarkKind } from "../Icons";
import { AgentBoard, Helpers, Screen } from "./words";

/** What the agents that a session asked for help are doing, read from the steps that asked them. */

type Values = Record<string, unknown>;
const text = (values: Values, key: string): string => (typeof values[key] === "string" ? (values[key] as string).trim() : "");
const list = <T>(value: unknown): T[] => (Array.isArray(value) ? value : []);
const isSeat = (value: unknown): value is number => value === 1 || value === 2 || value === 3;

export interface TeamMessage {
  seq: number;
  from: number;
  to: number;
  text: string;
  isChallenge: boolean;
}

/** One of up to three agents that work on the same task and read each other's results. */
export interface TeamSeat {
  team: string;
  owner: number;
  size: number;
  role: string;
  effort: string;
  phase: string;
  assignment: string;
  after: number[];
  notes: string[];
  messages: TeamMessage[];
  files: string[];
  conflicts: string[];
  problem: string;
  decision: string;
  combined: string;
  result: string;
  review: string;
  reply: string;
  isSeparate: boolean;
  isReadOnly: boolean;
  access: string;
  selection: string;
  reported: string;
  usage: string;
  session: string;
  summary: string;
}

export interface SwarmWorker {
  id: string;
  name: string;
  task?: string;
  model?: string;
  status: MarkKind;
}

export interface AgentEntry {
  id: string;
  helper: ToolCallItem;
  children: ToolCallItem[];
  session?: string;
  provider: string;
  title: string;
  task?: string;
  model?: string;
  isSwarm: boolean;
  swarmTitle?: string;
  workers: SwarmWorker[];
  seat?: TeamSeat;
  status: MarkKind;
  active: number;
  total: number;
  modelLabel: string;
  phase: string;
}

/** What a report says, without the lines that only name who wrote it and what it changed. */
function excerptOf(report: string, agent: string): string {
  let parts = report.split("\n\n");
  if (parts.length < 2 || parts[0] !== `${agent} has finished.`) return report;
  parts = parts.slice(1);
  if (parts.length > 1 && (parts[0].startsWith("Changed files:\n") || parts[0] === "It changed no files.")) parts = parts.slice(1);
  return parts.join("\n\n");
}

function seatOf(values: Values): TeamSeat | undefined {
  const [team, owner] = [text(values, "team_id"), values.owner];
  if (!team || !isSeat(owner)) return undefined;
  const isReadOnly = typeof values.read_only === "boolean" ? values.read_only : true;
  const assignment = text(values, "assignment") || text(values, "task");
  const conflicts = list<string>(values.overlap);
  const problem = text(values, "problem");
  const result = text(values, "contribution");
  const isCounted = typeof values.tokens_in === "number" && typeof values.tokens_out === "number";
  return {
    team, owner, assignment, conflicts, problem, result, isReadOnly,
    size: Math.min(3, Math.max(owner, typeof values.team_size === "number" ? values.team_size : owner)),
    role: text(values, "role"),
    effort: text(values, "effort") && effortWord(text(values, "effort")),
    phase: text(values, "phase"),
    after: list<number>(values.after).filter((one) => one > 0 && one < owner),
    notes: list<string>(values.exchange),
    messages: list<Values>(values.messages).flatMap((one) =>
      typeof one.seq === "number" && one.seq > 0 && isSeat(one.from) && isSeat(one.to) && one.from !== one.to && text(one, "text")
        ? [{ seq: one.seq, from: one.from, to: one.to, text: one.text as string, isChallenge: one.kind === "challenge" }]
        : [],
    ),
    files: list<string>(values.files),
    decision: text(values, "decision"),
    combined: text(values, "combined"),
    review: text(values, "review"),
    reply: text(values, "reply"),
    isSeparate: typeof values.separate_copy === "boolean" ? values.separate_copy : !isReadOnly,
    access: [text(values, "agent"), isReadOnly ? Helpers.reader : Helpers.writer].filter(Boolean).join(", "),
    selection: [text(values, "requested"), text(values, "model_name")].filter(Boolean).join(" → "),
    reported: list<string>(values.reported).join(", "),
    usage: isCounted ? AgentBoard.usage(values.tokens_in as number, values.tokens_out as number) : "",
    session: text(values, "session"),
    summary: problem || (conflicts.length ? `${Helpers.overlap}\n${conflicts.join(", ")}` : excerptOf(result, text(values, "agent")) || assignment),
  };
}

const STATES: Record<string, MarkKind> = {
  working: "working", running: "working", active: "working", starting: "working",
  waiting: "waiting", pending: "waiting", pending_approval: "waiting", waiting_answer: "waiting",
  failed: "failed", error: "failed",
  killed: "unfinished", stopped: "unfinished", unfinished: "unfinished", cancelled: "unfinished", canceled: "unfinished", rejected: "unfinished",
  done: "arrived", completed: "arrived", complete: "arrived", arrived: "arrived", idle: "arrived", ready: "arrived",
};

/** One name for each agent, whatever the helper or the plan calls it. */
export function providerId(raw: string | null | undefined): string {
  const id = (raw ?? "").trim().toLowerCase();
  if (id === "agy") return "antigravity";
  if (id === "claude-code" || id === "anthropic") return "claude";
  return id.startsWith("mlx") || id.startsWith("llama") ? "local" : id;
}

const NAMES: Record<string, string> = {
  antigravity: "Antigravity", claude: "Claude Code", codex: "Codex", local: Helpers.local, opencode: "OpenCode", kiro: "Kiro", "kiro-cli": "Kiro",
  copilot: "Copilot", grok: "Grok", pi: "Pi", muse: "Muse", fx: "fx", "": Helpers.agent,
};
export const providerName = (raw: string): string => NAMES[providerId(raw)] ?? raw;

function statusOf(helper: ToolCallItem, seat: TeamSeat | undefined, workers: SwarmWorker[] | null): MarkKind {
  if (seat) {
    if (seat.problem || seat.phase === "Blocked" || seat.phase === "Failed") return "failed";
    if (helper.status !== "running") return markOfTool(helper);
    const known = ({ Waiting: "waiting", Ready: "ready", Reviewed: "arrived" } as Record<string, MarkKind>)[seat.phase];
    if (known) return known;
  }
  if (workers) {
    if (workers.some((one) => one.status === "working")) return "working";
    if (workers.some((one) => one.status === "failed")) return "failed";
    return workers.every((one) => one.status === "unfinished") ? "unfinished" : "arrived";
  }
  return markOfTool(helper);
}

function collect(messages: ChatMessage[], parentAgent: string): AgentEntry[] {
  const tools = messages.flatMap((message) => message.tool_calls ?? []);
  const children = new Map<string, ToolCallItem[]>();
  const killed = new Map<string, Set<string>>();
  const models = new Map<string, Record<string, string>>();
  for (const tool of tools) {
    const parent = tool.parent_call_id;
    if (!parent || parent === tool.id) continue;
    children.set(parent, [...(children.get(parent) ?? []), tool]);
    if (!isSwarm(tool) || tool.status === "error" || tool.status === "rejected") continue;
    const values = argumentsOf(tool);
    const [target, model] = [text(values, "agent"), text(values, "model")];
    if (!target) continue;
    if (text(values, "swarm_action") === "kill") killed.set(parent, (killed.get(parent) ?? new Set()).add(target));
    else if (text(values, "swarm_action") === "model" && model) models.set(parent, { ...models.get(parent), [target]: model });
  }

  return tools.flatMap((helper): AgentEntry[] => {
    if (helper.name !== "helper" || helper.parent_call_id) return [];
    const values = argumentsOf(helper);
    const swarms = isSwarm(helper);
    if (swarms && text(values, "swarm_action") !== "add") return [];
    const seat = seatOf(values);
    const agent = text(values, "agent") || helper.helper_name || Screen.labelOtherAgent;
    const title = seat ? seat.role || AgentBoard.agent(seat.owner) : agent;
    const task = text(values, "task") || text(values, "prompt") || undefined;
    const changed = models.get(helper.id) ?? {};
    const usual = text(values, "model_name") || text(values, "model") || undefined;
    const model = changed[title] ?? usual;
    const named = providerId(text(values, "agent"));
    const provider = providerId(providerOf(helper)) || (["antigravity", "claude", "codex", "local"].includes(named) ? named : providerId(parentAgent));

    const gone = killed.get(helper.id);
    const stateOf = (name: string, state: string): MarkKind =>
      gone?.has(name) || gone?.has(title) ? "unfinished" : (STATES[state.toLowerCase()] ?? markOfTool(helper));
    const state = text(values, "swarm_status") || text(values, "status");
    const told = list<Values>(values.swarm_workers);
    const workers = !swarms
      ? []
      : told.length
        ? told.map((one, index): SwarmWorker => {
            const name = text(one, "name") || `${title}-${index + 1}`;
            return {
              id: `${helper.id}::${name}`, name, task: text(one, "task") || task,
              model: changed[name] ?? changed[title] ?? (text(one, "model") || usual),
              status: stateOf(name, text(one, "status") || state),
            };
          })
        : [{ id: `${helper.id}::${title}`, name: title, task, model, status: stateOf(title, state) }];

    const status = statusOf(helper, seat, swarms ? workers : null);
    const name = model ?? providerName(provider);
    return [{
      id: helper.id, helper, children: children.get(helper.id) ?? [], session: text(values, "session") || undefined, provider, title, task, model,
      isSwarm: swarms, swarmTitle: text(values, "swarm_title") || undefined, workers, seat, status,
      active: swarms ? workers.filter((one) => one.status === "working").length : status === "working" ? 1 : 0,
      total: Math.max(1, workers.length),
      modelLabel: seat?.effort ? `${name}, ${seat.effort}` : name,
      phase: seat?.phase && status !== "unfinished" && status !== "failed" ? seat.phase : spokenMarkKind(status),
    }];
  });
}

let last: { tools: ToolCallItem[]; agent: string; entries: AgentEntry[] } = { tools: [], agent: "", entries: [] };

/** The agents of a conversation. They stay the same objects until one of their steps changes. */
export function agentsOf(messages: ChatMessage[], parentAgent: string): AgentEntry[] {
  const tools = messages.flatMap((message) => (message.tool_calls ?? []).filter((tool) => tool.name === "helper" || tool.parent_call_id));
  const isSame = last.agent === parentAgent && last.tools.length === tools.length && tools.every((tool, index) => tool === last.tools[index]);
  if (!isSame) last = { tools, agent: parentAgent, entries: collect(messages, parentAgent) };
  return last.entries;
}

export interface TeamNote {
  id: number;
  from: string;
  to: string;
  text: string;
  isChallenge: boolean;
}

export interface Team {
  id: string;
  members: Array<{ entry: AgentEntry; seat: TeamSeat }>;
  size: number;
  notes: TeamNote[];
  isSeparate: boolean;
  /** What all may do, if that is the same for each of them. */
  isReadOnly: boolean | null;
  decision?: string;
  combined?: string;
  needsReview: boolean;
  progress: string;
}

export function teamsOf(entries: AgentEntry[]): Team[] {
  const groups = new Map<string, Team["members"]>();
  for (const entry of entries) {
    if (entry.seat) groups.set(entry.seat.team, [...(groups.get(entry.seat.team) ?? []), { entry, seat: entry.seat }]);
  }
  return [...groups].reverse().map(([id, all]) => {
    const members = all.sort((a, b) => a.seat.owner - b.seat.owner);
    const seats = members.map((one) => one.seat);
    const size = Math.max(...seats.map((one) => one.size));
    const notes = notesOf(seats);
    const isSeparate = seats.some((one) => one.isSeparate);
    const checked = members.filter(({ entry, seat }) => seat.phase === "Reviewed" && entry.status === "arrived").length;
    const active = members.reduce((sum, { entry }) => sum + entry.active, 0);
    const isChecking = checked > 0 || seats.some((one) => one.phase === "Cross-checking" || one.phase === "Answering");
    return {
      id, members, size, notes, isSeparate,
      isReadOnly: isSeparate && seats.every((one) => one.isReadOnly === seats[0].isReadOnly) ? seats[0].isReadOnly : null,
      decision: seats.find((one) => one.decision)?.decision,
      combined: seats.find((one) => one.combined)?.combined,
      needsReview: members.some(({ entry, seat }) => entry.status === "failed" || seat.conflicts.length > 0) || notes.some((one) => one.isChallenge),
      progress: isChecking ? Helpers.checked(checked, size) : active > 0 ? Helpers.workingOf(active, size) : Helpers.count(size),
    };
  });
}

function notesOf(seats: TeamSeat[]): TeamNote[] {
  const nameOf = (owner: number) => seats.find((one) => one.owner === owner)?.role || AgentBoard.agent(owner);
  const messages = new Map(seats.flatMap((one) => one.messages).reverse().map((one) => [one.seq, one]));
  if (messages.size) {
    return [...messages.values()].sort((a, b) => a.seq - b.seq).map((one) => ({ id: one.seq, from: nameOf(one.from), to: nameOf(one.to), text: one.text, isChallenge: one.isChallenge }));
  }

  // Older sessions keep what each agent saw, and those histories overlap. A line comes next once
  // everybody who saw it has reached it. Only one copy of each history goes on, so that the same
  // words said twice stay two.
  const merged: string[] = [];
  const histories = seats.map((one) => [...one.notes]);
  for (;;) {
    const firsts = histories.flatMap((one) => one.slice(0, 1));
    if (!firsts.length) break;
    const next = firsts.find((line) => histories.every((one) => one[0] === line || !one.includes(line))) ?? firsts[0];
    merged.push(next);
    for (const history of histories) if (history[0] === next) history.shift();
  }
  return merged.map((line, id) => {
    const at = line.indexOf("   ");
    const names = at < 0 ? [] : line.slice(0, at).split(" → ");
    if (names.length !== 2) return { id, from: "", to: "", text: line, isChallenge: false };
    const said = line.slice(at + 3);
    return { id, from: names[0], to: names[1], text: said, isChallenge: /^[\s*#_]*CHALLENGE\b/i.test(said) };
  });
}

/** How many agents each provider has here, the most first. */
export function providersOf(entries: AgentEntry[]): Array<{ id: string; words: string }> {
  const counts = new Map<string, number>();
  for (const one of entries) counts.set(one.provider, (counts.get(one.provider) ?? 0) + one.total);
  return [...counts].sort(([a, many], [b, more]) => more - many || (a < b ? -1 : 1)).map(([id, many]) => ({ id, words: number(many) }));
}
