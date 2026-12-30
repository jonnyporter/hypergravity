import type { MarkKind } from "../../graphics/markBody";
import { count } from "../../model/words";
import type { ActiveState, ApprovalRequest, ChatMessage, ToolCallItem } from "../../types/hypergravity";
import { argumentsOf, describeLooks, describeTool, hasDetails, isLook, isStopped, shortCommand, type StepText } from "./stepWords";

/** What a conversation shows from top to bottom, as `Timeline.swift` sorts it. */

/** Something the model thought about before a step or an answer. */
export interface Thought {
  id: string;
  text: string;
  isRunning: boolean;
  seconds?: number | null;
  startedAt?: number | null;
}

/** One agent that a step asked for help, with the calls it made in their order. */
export interface SubAgent {
  id: string;
  title: string;
  helper: ToolCallItem;
  tools: ToolCallItem[];
  depth: number;
  stoppedWithParent: boolean;
  /** Not for the step's own helper: its details stand with the step. */
  showsHelper: boolean;
}

/** One line in the list of what it did: a tool, several looks in a row, or a thought. */
export interface Step {
  id: string;
  tools: ToolCallItem[];
  thoughts: Thought[];
  /** Short remarks between two tools, kept with the step they led to. */
  remarks: string[];
  subAgents: SubAgent[];
  startedAt?: number | null;
  /** The messages it comes from. */
  sources: Set<string>;
}

export type Item = { kind: "message"; id: string; message: ChatMessage } | { kind: "activity"; id: string; steps: Step[] };

const isSubAgentRunning = (one: SubAgent) => [one.helper, ...one.tools].some((tool) => tool.status === "running");
export const isStepRunning = (step: Step): boolean =>
  step.tools.some((one) => one.status === "running") || step.subAgents.some(isSubAgentRunning) || (!step.tools.length && step.thoughts.some((one) => one.isRunning));
export const hasOwnDetails = (step: Step): boolean => step.remarks.length > 0 || step.thoughts.length > 0 || step.tools.some(hasDetails);
export const isHelperStep = (step: Step): boolean => step.subAgents.length > 0 || step.tools.some((one) => one.name === "helper");
const allTools = (step: Step) => [...step.tools, ...step.subAgents.flatMap((one) => one.tools)];
const needsAttention = (step: Step): boolean => allTools(step).some((one) => one.status !== "completed" && one.status !== "running");

export function subAgentMark(one: SubAgent): MarkKind {
  if (isSubAgentRunning(one)) return "working";
  const has = (...states: ToolCallItem["status"][]) => [one.helper, ...one.tools].some((tool) => states.includes(tool.status));
  if (has("pending_approval", "waiting_answer")) return "waiting";
  if (has("error")) return "failed";
  return one.helper.status === "rejected" || one.stoppedWithParent ? "unfinished" : "arrived";
}

export function subAgentsSummary(step: Step): string | null {
  if (!step.subAgents.length) return null;
  const calls = step.subAgents.reduce((sum, one) => sum + one.tools.length, 0);
  return `${count(step.subAgents.length, "other agent")}, ${count(calls, "step")}`;
}

export function describeStep(step: Step, seconds?: number): StepText {
  if (!step.tools.length) {
    const took = step.thoughts.reduce((sum, one) => sum + (one.seconds ?? 0), 0);
    const isRunning = step.thoughts.some((one) => one.isRunning);
    return { words: isRunning ? "Thinking" : "Thought", rest: "", isBad: false, seconds: !isRunning && took >= 1 ? took : undefined };
  }
  const text = step.tools.length === 1 ? describeTool(step.tools[0]) : describeLooks(step.tools);
  return !text.counts && seconds !== undefined && seconds >= 1 && !isStepRunning(step) ? { ...text, seconds } : text;
}

/** Which steps of a long list stand behind one line. Agents and what needs a look stay in sight. */
export function partition(steps: Step[], isQuiet: boolean, isExpanded: boolean, visible: number): { hidden: number; shown: Step[] } {
  if (isExpanded) return { hidden: 0, shown: steps };
  if (isQuiet) {
    // Never fold a refusal, a failure or a decision that is open.
    const first = steps.findIndex(needsAttention);
    const hidden = first < 0 ? steps.length : first;
    return { hidden, shown: steps.slice(hidden) };
  }
  const earlier = steps.length <= visible + 1 ? 0 : steps.length - visible;
  const pinned = steps.slice(0, earlier).filter((step) => isHelperStep(step) || needsAttention(step));
  return { hidden: earlier - pinned.length, shown: [...pinned, ...steps.slice(earlier)] };
}

/** One plain sentence between two tools belongs to the step it announces. */
const isShortRemark = (text: string) => text.length <= 160 && !text.includes("\n") && !text.includes("```") && !/^(#|- |\* |> )/.test(text);

interface Now {
  state: ActiveState;
  startedAt: number | null;
  thinking: Record<string, number>;
  /** Whether a tool waits for an approval or an answer, and so is shown elsewhere. */
  isPending: (tool: ToolCallItem, message: string) => boolean;
  /** A question right above the box. Some agents say all of it again beside the call. */
  question?: string;
}

const wordsIn = (text: string) => text.split(/\s+/).filter(Boolean).join(" ");

export function itemsOf(messages: ChatMessage[], now: Now): Item[] {
  const visible = messages.filter((one) => one.role !== "tool");
  const last = visible[visible.length - 1];
  // Only the newest answer can have work under way, and only while the session works.
  const working = now.state === "idle" ? undefined : [...visible].reverse().find((one) => one.role === "assistant")?.id;
  const folded = foldTools(visible, working, now.isPending);
  const items: Item[] = [];
  let steps: Step[] = [];
  let thoughts: Thought[] = [];
  let remarks: string[] = [];
  let sources = new Set<string>();
  let activity = "";
  const stepIs = (id: string, more: Partial<Step>): Step => ({ id, tools: [], thoughts: [], remarks: [], subAgents: [], sources, ...more });

  const flush = () => {
    if (thoughts.length || remarks.length) {
      steps.push(stepIs(thoughts[0]?.id ?? `REMARK_${steps.length}_${activity}`, { thoughts, remarks }));
      [thoughts, remarks, sources] = [[], [], new Set()];
    }
    if (steps.length) items.push({ kind: "activity", id: `ACTIVITY_${activity}`, steps });
    steps = [];
  };

  visible.forEach((message, index) => {
    if (message.role !== "assistant") {
      flush();
      items.push({ kind: "message", id: message.id, message });
      return;
    }
    const slots = (folded.slots.get(index) ?? []).filter((slot) => !folded.parent.has(slot));
    const isAsking = (message.tool_calls ?? []).some((tool) => now.isPending(tool, message.id));
    let words = message.content.trim();
    if (now.question && isAsking && wordsIn(words) === wordsIn(now.question)) words = "";
    const reasoning = message.reasoning_content?.trim() ?? "";
    if (!words && !reasoning && !slots.length) return;
    if (!steps.length && !thoughts.length && !remarks.length) activity = message.id;

    if (reasoning) {
      const isRunning = now.state === "thinking" && message === last && !words && !message.tool_calls?.length;
      sources.add(message.id);
      thoughts.push({
        id: `THOUGHT_${message.id}`,
        text: reasoning,
        isRunning,
        seconds: message.thinking_seconds,
        startedAt: isRunning ? (now.thinking[message.id] ?? now.startedAt) : null,
      });
    }

    if (words) {
      const isFollowed = visible[index + 1]?.role === "assistant";
      // A call that waits for a yes counts as well. Only what another agent did stands somewhere else.
      if ((slots.length || isAsking) && isFollowed && steps.length && isShortRemark(words)) {
        sources.add(message.id);
        remarks.push(words);
      } else {
        flush();
        items.push({ kind: "message", id: message.id, message: { ...message, reasoning_content: null, tool_calls: [] } });
        activity = `${message.id}_TOOLS`;
      }
    }

    for (const slot of slots) {
      sources.add(message.id);
      for (const child of descendants(slot, folded.children)) sources.add(folded.owner[child]);
      const tool = folded.tools[slot];
      const subAgents = folded.children.has(slot) ? subAgentsOf(slot, folded) : [];
      const before = steps[steps.length - 1];
      if (isLook(tool.name) && !subAgents.length && !remarks.length && before?.tools.length && !before.subAgents.length && before.tools.every((one) => isLook(one.name))) {
        before.tools = [...before.tools, tool];
        before.thoughts = [...before.thoughts, ...thoughts];
        sources.forEach((one) => before.sources.add(one));
        if (tool.status === "running") before.startedAt = now.startedAt;
      } else {
        const isRunning = tool.status === "running" || subAgents.some(isSubAgentRunning);
        steps.push(stepIs(`STEP_${message.id}_${tool.id}`, { tools: [tool], thoughts, remarks, subAgents, startedAt: isRunning ? now.startedAt : null }));
      }
      [thoughts, remarks, sources] = [[], [], new Set()];
    }
  });

  // A thought under way is a line of its own with a clock.
  const running = thoughts[thoughts.length - 1];
  if (running?.isRunning) {
    const earlier = thoughts.slice(0, -1);
    if (earlier.length) steps.push(stepIs(earlier[0].id, { thoughts: earlier }));
    steps.push(stepIs(running.id, { thoughts: [running], remarks, startedAt: running.startedAt }));
    [thoughts, remarks] = [[], []];
  }
  flush();
  return items;
}

/** The item that holds a message, also where the message is only a step in it. */
export function itemIndexOf(message: string, items: Item[]): number {
  const exact = items.findIndex((one) => one.id === message);
  return exact >= 0 ? exact : items.findIndex((one) => one.kind === "activity" && one.steps.some((step) => step.sources.has(message)));
}

// Calls of other agents stand under the call that asked them

interface Folded {
  tools: ToolCallItem[];
  /** The message of each. */
  owner: string[];
  slots: Map<number, number[]>;
  parent: Map<number, number>;
  children: Map<number, number[]>;
}

const isOpen = (tool: ToolCallItem) => ["running", "pending_approval", "waiting_answer"].includes(tool.status);

/** A step that still says it is open although nothing works on it any more, such as after the PC was switched off. */
const ended = (tool: ToolCallItem): ToolCallItem =>
  isOpen(tool) ? { ...tool, status: "rejected", output: ["Interrupted.", tool.output].filter(Boolean).join("\n") } : tool;

function descendants(slot: number, children: Map<number, number[]>): number[] {
  const below = children.get(slot) ?? [];
  return below.flatMap((one) => [one, ...descendants(one, children)]);
}

function foldTools(visible: ChatMessage[], working: string | undefined, isPending: Now["isPending"]): Folded {
  const raw: Array<{ tool: ToolCallItem; turn: number; message: string }> = [];
  const slots = new Map<number, number[]>();
  /** Calls are known by their turn and id: an agent counts them anew in each. */
  const known = new Map<string, number>();
  const pendingParents = new Map<string, string>();
  const live: string[] = [];
  const keyOf = (turn: number, id: string) => `${turn}\n${id}`;
  let turn = 0;
  visible.forEach((message, index) => {
    if (message.role === "user") turn += 1;
    if (message.role !== "assistant") return;
    for (const tool of message.tool_calls ?? []) {
      const key = keyOf(turn, tool.id);
      const parent = tool.parent_call_id && tool.parent_call_id !== tool.id ? keyOf(turn, tool.parent_call_id) : null;
      if (parent && message.id === working) live.push(parent);
      if (isPending(tool, message.id)) {
        if (parent && !pendingParents.has(key)) pendingParents.set(key, parent);
        continue;
      }
      const slot = raw.push({ tool, turn, message: message.id }) - 1;
      slots.set(index, [...(slots.get(index) ?? []), slot]);
      if (!known.has(key)) known.set(key, slot);
    }
  });

  const parentKey = (slot: number) => {
    const { tool, turn: when } = raw[slot];
    return tool.parent_call_id && tool.parent_call_id !== tool.id ? keyOf(when, tool.parent_call_id) : undefined;
  };
  const parent = new Map<number, number>();
  raw.forEach((_, slot) => {
    const key = parentKey(slot);
    const above = key === undefined ? undefined : known.get(key);
    if (above !== undefined && above !== slot) parent.set(slot, above);
  });
  // Calls that name each other in a circle all stay in sight.
  const circles = [...parent.keys()].filter((slot) => {
    const seen = new Set<number>();
    let one = parent.get(slot);
    while (one !== undefined && one !== slot && !seen.has(one)) {
      seen.add(one);
      one = parent.get(one);
    }
    return one === slot;
  });
  circles.forEach((slot) => parent.delete(slot));
  const children = new Map<number, number[]>();
  raw.forEach((_, slot) => {
    const above = parent.get(slot);
    if (above !== undefined) children.set(above, [...(children.get(above) ?? []), slot]);
  });

  // What the newest answer belongs to is still under way, in every message that it stands in.
  const open = new Set(raw.flatMap(({ message }, slot) => (message === working ? [slot] : [])));
  const seen = new Set<string>();
  const roots: number[] = [];
  for (let key = live.pop(); key !== undefined; key = live.pop()) {
    if (seen.has(key)) continue;
    seen.add(key);
    const slot = known.get(key);
    const above = slot === undefined ? pendingParents.get(key) : parentKey(slot);
    if (slot !== undefined && isOpen(raw[slot].tool)) roots.push(slot);
    if (above) live.push(above);
  }
  const spread = new Set<number>();
  for (let slot = roots.pop(); slot !== undefined; slot = roots.pop()) {
    if (spread.has(slot)) continue;
    spread.add(slot);
    open.add(slot);
    // Only through open ones, so that what a finished agent left behind still ends.
    roots.push(...(children.get(slot) ?? []).filter((child) => isOpen(raw[child].tool)));
  }
  return { tools: raw.map(({ tool }, slot) => (open.has(slot) ? tool : ended(tool))), owner: raw.map(({ message }) => message), slots, parent, children };
}

function subAgentsOf(root: number, { tools, children }: Folded): SubAgent[] {
  const wasStopped = isStopped(tools[root]);
  /** Only calls for an agent become one. What lies in between stays a step. */
  const parts = (slot: number) => {
    const [direct, helpers]: [ToolCallItem[], number[]] = [[], []];
    const waiting = [...(children.get(slot) ?? [])];
    for (let child = waiting.shift(); child !== undefined; child = waiting.shift()) {
      if (tools[child].name === "helper") helpers.push(child);
      else {
        direct.push(tools[child]);
        waiting.unshift(...(children.get(child) ?? []));
      }
    }
    return { direct, helpers };
  };
  const result: SubAgent[] = [];
  const add = (slot: number, depth: number, isRoot: boolean): void => {
    const { direct, helpers } = parts(slot);
    const helper = tools[slot];
    const isShown = !isRoot || direct.length > 0;
    if (isShown) {
      const task = argumentsOf(helper).task;
      const name = [helper, ...direct].map((one) => one.helper_name?.trim()).find(Boolean);
      const id = `AGENT_${helper.id}${isRoot ? "_SELF" : ""}`;
      result.push({
        id: result.some((one) => one.id === id) ? `${id}_${result.length}` : id,
        title: name ?? (typeof task === "string" && task.trim() ? shortCommand(task) : "Other agent"),
        helper,
        tools: direct,
        depth,
        stoppedWithParent: wasStopped && ((!isRoot && isStopped(helper)) || direct.some(isStopped)),
        showsHelper: !isRoot,
      });
    }
    for (const child of helpers) add(child, isShown ? depth + 1 : depth, false);
  };
  add(root, 0, true);
  return result;
}

/** What it said before it asked for this approval, to tell why it wants the change. */
export function reasonFor(approval: ApprovalRequest, messages: ChatMessage[]): string | null {
  const start = messages.map((one) => one.tool_calls?.some((call) => call.id === approval.tool_call_id) ?? false).lastIndexOf(true);
  for (let index = start; index >= 0; index -= 1) {
    const message = messages[index];
    if (message.role === "tool") continue;
    if (message.role !== "assistant") return null;
    // Words from before another change or command were about that one.
    if (index < start && message.tool_calls?.some((call) => !isLook(call.name))) return null;
    const words = message.content.trim();
    if (!words) continue;
    const end = words.split("\n\n").pop() ?? words;
    return end.length <= 400 && !end.includes("```") ? end : null;
  }
  return null;
}
