import { useEffect, useState, type ReactNode } from "react";
import { api } from "../../../api/client";
import { openWindow } from "../../../api/native";
import type { LimitsRow } from "../../../model/limits";
import { nameOf } from "../../../model/words";
import { app, useApp } from "../../../state/app";
import type { AgentInfo } from "../../../types/hypergravity";
import { HGIconButton } from "../../Icons";
import { Chevron, MacLabel, Quiet } from "../../mac";
import { AgentProgram, AgentSetup } from "../../settings/AgentSetup";
import { isRouteMissing, useAgents } from "../../settings/helper";
import { CopyButton, Marked } from "../../settings/parts";
import { agentName, type Agent } from "../../settings/wire";
import { loadWorkers, useWorkers } from "./store";
import type { Entry } from "./wire";
import { costLine, paceLine, recordLine, standingOf, usageLines } from "./words";

export type ShowRuns = (agent: string, title: string) => void;

function hostOf(address: string | null | undefined): string | null {
  try {
    return address ? new URL(address).hostname : null;
  } catch {
    return null;
  }
}

function EndpointLines({ agent }: { agent: Agent }) {
  const protocol = agent.protocol === "anthropic" ? "Anthropic" : agent.protocol === "openai" ? "OpenAI" : null;
  const about = [protocol, hostOf(agent.base_url)].filter(Boolean).join(", ");
  return (
    <>
      {about && <p>{about}</p>}
      {agent.state !== "ready" && <p>{agent.detail?.trim() || `${agentName(agent)} isn’t responding.`}</p>}
    </>
  );
}

/** Pace, record and cost of an agent that can work. */
function WorkerLines({ agent, entry, isInTable, onRuns }: { agent: Agent; entry?: Entry; isInTable: boolean; onRuns: ShowRuns }) {
  const { workers, path } = useWorkers();
  const [isOpen, setIsOpen] = useState(false);
  const usage = isInTable ? [] : usageLines(entry?.usage?.length ? entry.usage : (agent.usage ?? []));
  const folds = usage.length > 1 || Boolean(entry?.cost) || Boolean(agent.notes?.length);
  const advice = workers?.settings.suggest_local_when_low && workers.advice?.plan === agent.id ? workers.advice.line : null;
  const { record } = entry ?? {};
  return (
    <div className="pc-agent-lines">
      {usage.length > 0 && <p>{usage[0]}</p>}
      {entry?.outlook && <p>{paceLine(entry.outlook)}</p>}
      {advice && <p className="is-advice">{advice}</p>}
      {record &&
        (record.sessions > 0 ? (
          <Quiet className="pc-record" onClick={() => onRuns(agent.id, agentName(agent))}>
            {recordLine(record, path && nameOf(path))}
          </Quiet>
        ) : (
          <p>No finished sessions yet</p>
        ))}
      {isOpen && entry?.cost && <p>{costLine(entry.cost, false)}</p>}
      {isOpen && agent.notes?.map((note) => <p key={note}><Marked text={note} /></p>)}
      {folds && (
        <Quiet tone="dim" className="pc-details" aria-expanded={isOpen} onClick={() => setIsOpen(!isOpen)}>
          {isOpen ? "Show less" : "Show details"}
          <Chevron to={isOpen ? "up" : "down"} width={5} />
        </Quiet>
      )}
      {isOpen && usage.slice(1).map((line) => <p key={line}>{line}</p>)}
    </div>
  );
}

/** What an agent says about its plan, where the helper keeps no record. */
function PlainLines({ agent, isInTable }: { agent: Agent; isInTable: boolean }) {
  const [isOpen, setIsOpen] = useState(false);
  const usage = isInTable ? [] : usageLines(agent.usage ?? []);
  const notes = agent.notes ?? [];
  if (!usage.length && !notes.length) return null;
  return (
    <div className="pc-agent-lines">
      {usage.map((line) => <p key={line}>{line}</p>)}
      {notes.length > 0 && (
        <Quiet tone="dim" className="pc-details" aria-expanded={isOpen} onClick={() => setIsOpen(!isOpen)}>
          {isOpen ? "Less" : "Details"}
        </Quiet>
      )}
      {isOpen && notes.map((note) => <p key={note}><Marked text={note} /></p>)}
    </div>
  );
}

const take = (agent: Agent) => app.set((state) => ({ agents: state.agents.map((one) => (one.id === agent.id ? (agent as unknown as AgentInfo) : one)) }));
const lookForAgents = async () => app.set({ agents: await api.getAgents({ again: true, in_view: true }).catch(() => app.get().agents) });

/** An older helper knows nothing of agents. Then none is to come. */
function useHasNoAgents(isEmpty: boolean): boolean {
  const isConnected = useApp((state) => state.isConnected);
  const [hasNone, setHasNone] = useState(false);
  useEffect(() => {
    if (!isConnected || !isEmpty) return setHasNone(false);
    let isOver = false;
    void api.getAgents({ in_view: true }).catch((error) => !isOver && setHasNone(isRouteMissing(error)));
    return () => {
      isOver = true;
    };
  }, [isConnected, isEmpty]);
  return hasNone;
}

function AgentRow({ agent, isInTable, onRuns }: { agent: Agent; isInTable: boolean; onRuns: ShowRuns }) {
  const { workers, isSupported, isLoading } = useWorkers();
  const isEndpoint = agent.kind === "api";
  const isReady = agent.state === "ready";
  const usage = isInTable ? [] : usageLines(agent.usage ?? []);
  let lines: ReactNode = null;
  if (isLoading && !workers && usage.length > 0) {
    lines = (
      <div className="pc-agent-lines">
        <p>Checking status</p>
        {usage.map((line) => <p key={line} className="is-old">{line}</p>)}
      </div>
    );
  } else if (isReady) {
    lines = isSupported ? (
      <WorkerLines agent={agent} entry={workers?.agents.find((one) => one.id === agent.id)} isInTable={isInTable} onRuns={onRuns} />
    ) : (
      <PlainLines agent={agent} isInTable={isInTable} />
    );
  }
  const updates = !isEndpoint && agent.state === "too_old" && !agent.command?.trim() ? agent.update_command?.trim() : null;
  return (
    <section className="pc-agent">
      <header>
        <h4 title={agentName(agent)}>{agentName(agent)}</h4>
        <span>{standingOf(agent)}</span>
      </header>
      {isEndpoint && <EndpointLines agent={agent} />}
      {lines}
      {!isEndpoint && ((!isReady && agent.state !== "checking") || agent.sign_in) && <AgentSetup agent={agent} onChange={take} lookAgain={lookForAgents} />}
      {agent.can_check_update ? (
        <AgentProgram key={agent.version} agent={agent} isUpdate lookAgain={lookForAgents} />
      ) : (
        updates && (
          <div className="pc-agent-update">
            {!agent.detail?.trim() && agent.version && <p><Marked text={`${agentName(agent)} ${agent.version} is older than recommended. Run \`${updates}\` in a terminal to update.`} /></p>}
            <CopyButton title="Copy command" text={updates} />
          </div>
        )
      )}
    </section>
  );
}

/** The agents on this PC: who is ready, how each keeps pace with its plan, and what came of its work. */
export function AgentsSection({ limits, onRuns }: { limits: LimitsRow[]; onRuns: ShowRuns }) {
  const isConnected = useApp((state) => state.isConnected);
  const { agents } = useAgents(true);
  const hasNone = useHasNoAgents(agents.length === 0);
  const { isSupported, isLoading } = useWorkers();
  const lookAgain = async () => {
    await lookForAgents();
    await loadWorkers();
  };
  return (
    <section>
      <header className="pc-head">
        <MacLabel>{isSupported ? "Agents and limits" : "Agents"}</MacLabel>
        <HGIconButton icon="refresh" label="Refresh" size={16} disabled={!isConnected || isLoading} onClick={() => void lookAgain()} />
        <Quiet tone="accent" onClick={() => void openWindow("settings", { path: "agents" })}>Manage agents</Quiet>
      </header>
      {agents.length ? (
        <>
          <p className="pc-note">Agents run on this computer using your own account and plan. Hypergravity never sees your password.</p>
          <div className="pc-list">
            {agents.map((agent) => (
              <AgentRow key={agent.id} agent={agent} isInTable={limits.some((row) => row.id === agent.id)} onRuns={onRuns} />
            ))}
          </div>
        </>
      ) : (
        <p className="pc-said">{hasNone ? "Update Hypergravity on your computer to manage agents here." : "Checking status"}</p>
      )}
    </section>
  );
}
