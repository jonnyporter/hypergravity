import { useState } from "react";
import { useApp } from "../../state/app";
import type { AgentInfo, ModelInfo } from "../../types/hypergravity";
import { Chevron, Menu, type MenuEntry } from "../mac";
import type { RuleSpec } from "./model";

type Who = RuleSpec["who"];

const EFFORTS = ["none", "on", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"];
const EFFORT_WORDS: Record<string, string> = { none: "No thinking", on: "Thinking", xhigh: "Extra high" };
const effortWord = (effort: string) => EFFORT_WORDS[effort] ?? effort.charAt(0).toUpperCase() + effort.slice(1);

/** The level that a model has and that comes nearest to the wished one, rather above than below. */
function nearest(effort: string, levels: string[]): string | null {
  if (!levels.length) return null;
  if (levels.includes(effort)) return effort;
  if (levels.length === 2 && levels.includes("none") && levels.includes("on")) return effort === "none" ? "none" : "on";
  const rank = (level: string) => EFFORTS.indexOf(level);
  const above = levels.filter((level) => rank(level) >= rank(effort)).sort((a, b) => rank(a) - rank(b));
  return above[0] ?? levels[levels.length - 1];
}

function partsOf(who: Who, agents: AgentInfo[], models: ModelInfo[]): { name: string; owner: string | null; levels: string[] } {
  if (who.agent === "local") {
    const model = models.find((one) => one.id === who.model);
    if (who.model === "default") return { name: "Picked when it runs", owner: "This computer", levels: ["low", "medium", "high"] };
    return { name: model?.display_name ?? who.model, owner: "This computer", levels: model?.efforts ?? [] };
  }
  const agent = agents.find((one) => one.id === who.agent);
  const model = agent?.models?.find((one) => one.id === (who.model === "default" ? agent.default_model : who.model)) ?? (who.model === "default" ? agent?.models?.[0] : undefined);
  const owner = agent?.name ?? who.agent;
  return { name: model?.display_name ?? model?.name ?? (who.model === "default" ? owner : who.model), owner, levels: model?.efforts ?? [] };
}

function useParts(who: Who) {
  const agents = useApp((state) => state.agents);
  const models = useApp((state) => state.models?.models);
  return { agents, models: models ?? [], ...partsOf(who, agents, models ?? []) };
}

export function useWorkerName(who: Who): string {
  const { name, levels } = useParts(who);
  const level = levels.length > 1 ? nearest(who.effort ?? "medium", levels) : null;
  const said = who.agent === "local" && who.model === "default" ? "Model on your computer" : name;
  return [said, level && level !== "none" ? effortWord(level) : null].filter(Boolean).join(", ");
}

/** Who works on a rule: any model of this PC, one of them, or an agent. */
export function WorkerField({ who, onChange }: { who: Who; onChange: (who: Who) => void }) {
  const { agents, models, name, owner, levels } = useParts(who);
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const level = nearest(who.effort ?? "medium", levels);
  const choose = (agent: string, model: string) => onChange({ ...who, agent, model });
  const isNow = (agent: string, model: string) => who.agent === agent && who.model === model;
  const entries: MenuEntry[] = [
    { title: "Model on your computer", isOn: isNow("local", "default"), onChoose: () => choose("local", "default") },
    ...models
      .filter((one) => one.loaded || one.fits_in_memory)
      .map((one) => ({ title: one.display_name, isOn: isNow("local", one.id), onChoose: () => choose("local", one.id) })),
    "line",
    ...agents
      .filter((one) => one.id !== "local")
      .map((agent) => ({
        title: agent.name,
        isOn: who.agent === agent.id,
        onChoose: () => choose(agent.id, "default"),
        entries: agent.models?.length ? agent.models.filter((one) => !one.is_older).map((one) => ({ title: one.display_name ?? one.name ?? one.id, onChoose: () => choose(agent.id, one.id) })) : undefined,
      })),
    ...(levels.length > 1 ? ["line" as const, ...levels.map((one) => ({ title: effortWord(one), isOn: one === level, onChoose: () => onChange({ ...who, effort: one }) }))] : []),
  ];
  return (
    <>
      <button
        type="button"
        className="rl-worker"
        aria-label="Agent"
        aria-haspopup="menu"
        aria-expanded={at !== null}
        onClick={(event) => {
          const place = event.currentTarget.getBoundingClientRect();
          setAt({ x: place.left, y: place.bottom + 4 });
        }}
      >
        <span>
          <strong>{name}</strong>
          {owner && <span className="is-muted">{owner}</span>}
          {levels.length > 1 && level && level !== "none" && <span className="is-muted">{effortWord(level)}</span>}
        </span>
        <Chevron to="down" width={9} />
      </button>
      <Menu at={at} entries={entries} onClose={() => setAt(null)} />
    </>
  );
}
