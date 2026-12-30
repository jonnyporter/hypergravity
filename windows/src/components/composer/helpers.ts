import type { AgentInfo, AgentModelInfo } from "../../types/hypergravity";

/** Other agents named at the start of a message, such as "@codex" or "@nova:codex Swarm of 3 at High": `HelperSelection`. */
export interface Swarm {
  count: number;
  effort: string | null;
  task: string;
}

const TOKEN = /^@[\w.-]+(?::[\w.-]+)?$/;
const PLANS = ["Review together: ", "Work in copies: "];
const TESTS = "2 after 1: Add and run tests against the implementation.";

export const isHelperToken = (token: string): boolean => TOKEN.test(token);
export const readyHelpers = (agents: AgentInfo[]): AgentInfo[] => agents.filter((one) => one.id !== "local" && one.state === "ready" && isHelperToken(`@${one.id}`));

export function helpersIn(prompt: string): string[] {
  if (!prompt.startsWith("@")) return [];
  const found: string[] = [];
  for (const word of prompt.split(/\s+/).slice(0, 3)) {
    if (!isHelperToken(word)) break;
    found.push(word);
  }
  return found;
}

const withoutTokens = (prompt: string, tokens: string[]) => tokens.reduce((rest, token) => rest.slice(token.length).trimStart(), prompt);

export function helperModel(token: string, agents: AgentInfo[]): AgentModelInfo | undefined {
  const [model, agent] = token.slice(1).split(":");
  return agent ? readyHelpers(agents).find((one) => one.id === agent)?.models?.find((one) => one.id === model) : undefined;
}

/** Its header has a line of its own, so that words that begin the same way stay words. */
export function swarmIn(prompt: string): Swarm | null {
  const tokens = helpersIn(prompt);
  if (tokens.length !== 1) return null;
  const found = /^swarm of ([23])(?: at ([a-z][a-z0-9_-]{0,23}))?\n([\s\S]*)$/i.exec(withoutTokens(prompt, tokens));
  return found && { count: Number(found[1]), effort: found[2]?.toLowerCase() ?? null, task: found[3] };
}

export function withSwarm(count: number, effort: string | null, prompt: string): string {
  const tokens = helpersIn(prompt);
  if (tokens.length !== 1) return prompt;
  const task = swarmIn(prompt)?.task ?? withoutTokens(prompt, tokens);
  const level = effort ? ` at ${effort.charAt(0).toUpperCase()}${effort.slice(1)}` : "";
  return `${tokens[0]} ${count === 1 ? "" : `Swarm of ${count}${level}\n`}${task}`;
}

export function toggledHelper(token: string, prompt: string): string {
  const tokens = helpersIn(prompt);
  const swarm = swarmIn(prompt);
  if (swarm) return tokens[0] === token ? swarm.task : prompt;
  const task = withoutTokens(prompt, tokens);
  const next = tokens.includes(token) ? tokens.filter((one) => one !== token) : tokens.length < 3 ? [...tokens, token] : tokens;
  return `${next.map((one) => `${one} `).join("")}${task}`;
}

export function swappedHelpers(prompt: string): string {
  const [first, second, ...rest] = helpersIn(prompt);
  return second ? `${[second, first, ...rest].join(" ")} ${withoutTokens(prompt, [first, second, ...rest])}` : prompt;
}

export function plannedTeam(plan: "review" | "copies" | "ordered", prompt: string): string {
  const tokens = helpersIn(prompt);
  const swarm = swarmIn(prompt);
  if (tokens.length < 2 && !swarm) return prompt;
  let body = swarm?.task ?? withoutTokens(prompt, tokens);
  const before = PLANS.find((one) => body.startsWith(one));
  if (before) body = body.slice(before.length);
  if (plan === "ordered") {
    // Whatever was assigned already stays.
    const lines = body.split("\n");
    const second = lines.findIndex((line) => /^2[:.]/.test(line));
    if (second >= 0) lines[second] = `2 after 1:${lines[second].slice(2)}`;
    else if (!lines.some((line) => line.startsWith("2 after "))) lines.push(TESTS);
    body = lines.join("\n");
  }
  const next = `${tokens.join(" ")} ${plan === "review" ? PLANS[0] : PLANS[1]}${body}`;
  return swarm ? withSwarm(swarm.count, swarm.effort, next) : next;
}

/** A team without a task has nothing to do. */
export function needsTask(prompt: string): boolean {
  const swarm = swarmIn(prompt) ?? swarmIn(`${prompt}\n`);
  if (!swarm) return false;
  const plan = PLANS.find((one) => swarm.task.trim().startsWith(one.trim()));
  const task = swarm.task.trim().slice(plan ? plan.trim().length : 0).trim();
  return !task || task === TESTS;
}

/** The words that somebody edits. The header of a swarm stands in the line above them. */
export const taskOf = (prompt: string): string => swarmIn(prompt)?.task ?? prompt;
export function withTask(prompt: string, task: string): string {
  const swarm = swarmIn(prompt);
  return swarm ? prompt.slice(0, prompt.length - swarm.task.length) + task : task;
}
