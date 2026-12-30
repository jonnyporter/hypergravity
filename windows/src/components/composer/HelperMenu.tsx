import { useState } from "react";
import type { AgentInfo } from "../../types/hypergravity";
import { HGIconButton } from "../Icons";
import { Menu, type MenuEntry } from "../mac";
import { names } from "../side/parts";
import { effortWord } from "./efforts";
import { helperModel, helpersIn, isHelperToken, plannedTeam, readyHelpers, swappedHelpers, swarmIn, toggledHelper, withSwarm } from "./helpers";

/** Who leads, so that a swarm can be made of the same model. */
export interface HelperLead {
  agent: string;
  model: string;
  effort: string;
  /** Ask and Plan change nothing, and neither does work without a project. */
  canEdit: boolean;
}

type Place = { x: number; y: number } | null;
/** A line that only says something. */
const saying = (title: string): MenuEntry => ({ title, disabled: true, onChoose: () => {} });
const within = (title: string, entries: MenuEntry[]): MenuEntry => ({ title, entries, onChoose: () => {} });
const USAGE = saying("Each helper uses your account and reviews the others’ work.");
const under = (element: HTMLElement): Place => {
  const at = element.getBoundingClientRect();
  return { x: at.left, y: at.bottom + 4 };
};
const tokenOf = (lead: HelperLead | null) => (lead && lead.model && lead.model !== "default" && isHelperToken(`@${lead.model}:${lead.agent}`) ? `@${lead.model}:${lead.agent}` : null);

/** Names other agents for this message. */
export function HelperMenu({ agents, lead, prompt, onPrompt }: { agents: AgentInfo[]; lead: HelperLead | null; prompt: string; onPrompt: (prompt: string) => void }) {
  const [at, setAt] = useState<Place>(null);
  const ready = readyHelpers(agents);
  if (!ready.length) return null;
  const chosen = helpersIn(prompt);
  const isFull = chosen.length >= 3 || swarmIn(prompt) !== null;
  const choice = (title: string, token: string): MenuEntry => ({
    title, isOn: chosen.includes(token), disabled: !chosen.includes(token) && isFull, onChoose: () => onPrompt(toggledHelper(token, prompt)),
  });
  const token = tokenOf(lead);
  const model = token && helperModel(token, agents);
  const effort = lead && model && model.efforts?.includes(lead.effort) ? lead.effort : null;
  const entries: MenuEntry[] = [
    saying("Reads and answers. Makes no changes."),
    "line",
    ...(!chosen.length && token && model
      ? ([
          within(`Swarm with ${model.name ?? model.id}`, [
            { title: "Swarm of 2", onChoose: () => onPrompt(withSwarm(2, effort, `${token} ${prompt}`)) },
            { title: "Swarm of 3", onChoose: () => onPrompt(withSwarm(3, effort, `${token} ${prompt}`)) },
            "line",
            USAGE,
          ]),
          "line",
        ] as MenuEntry[])
      : []),
    ...ready.map((agent): MenuEntry => {
      const models = (agent.models ?? []).filter((one) => one.id !== "default" && isHelperToken(`@${one.id}:${agent.id}`));
      return within(agent.name, [
        choice(agent.name, `@${agent.id}`),
        ...(models.length ? (["line", ...models.map((one) => choice(one.name ?? one.id, `@${one.id}:${agent.id}`))] as MenuEntry[]) : []),
      ]);
    }),
  ];
  return (
    <>
      <button
        type="button"
        className={names("box-at", chosen.length > 0 && "is-on")}
        aria-label={["Agents", ...chosen].join(", ")}
        title="Agents · Reads and answers. Makes no changes."
        aria-haspopup="menu"
        onClick={(event) => setAt(under(event.currentTarget))}
      >
        @
      </button>
      <Menu at={at} entries={entries} onClose={() => setAt(null)} />
    </>
  );
}

/** The team that was named, above the words: how many, how hard they think, and who does what. */
export function TeamPlan({ agents, lead, prompt, onPrompt }: { agents: AgentInfo[]; lead: HelperLead | null; prompt: string; onPrompt: (prompt: string) => void }) {
  const [menu, setMenu] = useState<{ at: Place; entries: MenuEntry[] }>({ at: null, entries: [] });
  const members = helpersIn(prompt);
  if (!members.length) return null;
  const swarm = swarmIn(prompt);
  const model = helperModel(members[0], agents);
  const levels = model?.efforts ?? [];
  const count = swarm?.count ?? 1;
  const inherited = lead && tokenOf(lead) === members[0] && levels.includes(lead.effort) ? lead.effort : null;
  const effort = swarm ? swarm.effort : inherited;
  const name = model?.name ?? members[0].slice(1);
  const canEdit = Boolean(lead?.canEdit);
  const COUNTS = ["One helper", "Swarm of 2", "Swarm of 3"];
  const show = (element: HTMLElement, entries: MenuEntry[]) => setMenu({ at: under(element), entries });
  return (
    <div className="box-team">
      {swarm && (
        <div>
          <strong>{name}</strong>
          {model && <span>{agents.find((one) => members[0].endsWith(`:${one.id}`))?.name}</span>}
          <HGIconButton icon="close" size={16} label="Remove swarm and keep the task" style={{ marginLeft: "auto" }} onClick={() => onPrompt(swarm.task)} />
        </div>
      )}
      <div>
        {members.length === 1 && (
          <button type="button" aria-haspopup="menu" aria-label="Agents" onClick={(event) => show(event.currentTarget, COUNTS.map((title, index) => ({
            title, isOn: count === index + 1, onChoose: () => onPrompt(withSwarm(index + 1, effort, prompt)),
          })))}>
            {COUNTS[count - 1]}
          </button>
        )}
        {members.length === 1 && count > 1 && levels.length > 0 && (
          <button type="button" aria-haspopup="menu" aria-label="Effort" onClick={(event) => show(event.currentTarget, [null, ...levels].map((level) => ({
            title: level ? effortWord(level) : "Automatic", isOn: effort === level, onChoose: () => onPrompt(withSwarm(count, level, prompt)),
          })))}>
            {effort ? effortWord(effort) : "Automatic"}
          </button>
        )}
        {(members.length > 1 || swarm) && (
          <button type="button" aria-haspopup="menu" onClick={(event) => show(event.currentTarget, [
            { title: "Review together", onChoose: () => onPrompt(plannedTeam("review", prompt)) },
            { title: "Work in separate copies", disabled: !canEdit, onChoose: () => onPrompt(plannedTeam("copies", prompt)) },
            { title: "Test after implementation", disabled: !canEdit, onChoose: () => onPrompt(plannedTeam("ordered", prompt)) },
            ...(canEdit ? [] : [saying("To edit, open a clean Git project in Confirm or Auto.")]),
            ...(members.length > 1 ? (["line", { title: "Swap the first two agents", onChoose: () => onPrompt(swappedHelpers(prompt)) }] as MenuEntry[]) : []),
            "line",
            USAGE,
          ])}>
            Assign tasks
          </button>
        )}
        {!swarm && <span>{members.length === 1 ? name : members.map((token, index) => `${index + 1} ${token.slice(1).split(":")[0]}`).join("   ")}</span>}
      </div>
      <Menu at={menu.at} entries={menu.entries} onClose={() => setMenu({ at: null, entries: [] })} />
    </div>
  );
}
