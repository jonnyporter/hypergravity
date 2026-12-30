import { useContext, useState, type ReactNode } from "react";
import { clock, count } from "../../model/words";
import { usePreferences } from "../../state/preferences";
import type { ToolCallItem } from "../../types/hypergravity";
import { TurningArc } from "../composer/ModelChooser";
import { HGIcon, StatusMark } from "../Icons";
import { Counts, names } from "../side/parts";
import { FileLink } from "../side/spots";
import { AroundContext } from "./around";
import { ProviderMark } from "./ProviderMark";
import { describeTool, gist, hasDetails, markOfTool, providerOf, spotOf, tail, type StepText } from "./stepWords";
import { describeStep, hasOwnDetails, isHelperStep, isStepRunning, partition, subAgentMark, subAgentsSummary, type Step, type SubAgent, type Thought } from "./timeline";
import { StepDetails, StepSentence, ToolDetails } from "./ToolDetails";
import { RunningClock } from "./WorkRow";
import "../../styles/conversation.css";

const VISIBLE = 3;
const dot = <span className="talk-dot" aria-hidden="true" />;
const flipped = (all: ReadonlySet<string>, id: string): ReadonlySet<string> => {
  const next = new Set(all);
  if (!next.delete(id)) next.add(id);
  return next;
};

/** What it did, one line per step. A press opens the details. Older steps of a long list stay behind one line. */
export function StepList({ steps, seconds, isWhole = false }: { steps: Step[]; seconds: Record<string, number>; isWhole?: boolean }) {
  const { openAgents } = useContext(AroundContext);
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const [openAgentsOf, setOpenAgentsOf] = useState<ReadonlySet<string>>(new Set());
  const [showsAll, setShowsAll] = useState(false);
  const isQuiet = usePreferences().quietSteps;
  const view = partition(steps, isQuiet, showsAll || isWhole, VISIBLE);
  const helpers = steps.filter(isHelperStep);
  const isBad = helpers.some((step) => [...step.tools, ...step.subAgents.flatMap((one) => one.tools)].some((one) => one.status !== "completed" && one.status !== "running"));
  return (
    <div className="talk-steps">
      {(view.hidden > 0 || helpers.length > 0) && (
        <div className="talk-steps-head">
          {view.hidden > 0 ? (
            <button type="button" onClick={() => setShowsAll(true)}>{dot}{isQuiet ? "Show steps" : `${view.hidden} earlier steps`}</button>
          ) : dot}
          {helpers.length > 0 && (
            <button type="button" className={names("talk-agents", isBad && "is-bad")} onClick={() => (openAgents ? openAgents(helpers[0].tools.find((one) => one.name === "helper")?.id ?? null) : setShowsAll(true))}>
              {count(helpers.length, "agent")}
            </button>
          )}
        </div>
      )}
      {view.shown.map((step) => (
        <StepRow
          key={step.id}
          step={step}
          seconds={seconds[step.id]}
          isOpen={open.has(step.id)}
          isAgentsOpen={openAgentsOf.has(step.id)}
          onToggle={() => setOpen((all) => flipped(all, step.id))}
          onToggleAgents={() => setOpenAgentsOf((all) => flipped(all, step.id))}
        />
      ))}
    </div>
  );
}

function StepRow({ step, seconds, isOpen, isAgentsOpen, onToggle, onToggleAgents }: { step: Step; seconds?: number; isOpen: boolean; isAgentsOpen: boolean; onToggle: () => void; onToggleAgents: () => void }) {
  const { isInReach } = useContext(AroundContext);
  const text = describeStep(step, seconds);
  const isRunning = isStepRunning(step);
  const spot = spotOf(step.tools);
  const asks = step.tools.length === 1 && step.tools[0].name === "helper";
  const provider = asks ? providerOf(step.tools[0]) : undefined;
  const [isOwn, summary] = [hasOwnDetails(step), subAgentsSummary(step)];
  const opensAgents = !isOwn && summary !== null;
  const canOpen = isOwn || summary !== null;
  const mark = isRunning && isInReach ? <span className="talk-arc"><TurningArc size={14} width={1.8} /></span> : dot;
  const trailing = <Trailing text={text} startedAt={isRunning ? step.startedAt : null} />;
  const toggle = opensAgents ? onToggleAgents : onToggle;
  const row = { type: "button" as const, disabled: !canOpen, "aria-expanded": canOpen ? (opensAgents ? isAgentsOpen : isOpen) : undefined, onClick: toggle };
  const thought = isOpen ? undefined : step.thoughts.at(-1);
  return (
    <div className="talk-step" data-sources={[...step.sources].join(" ")}>
      {spot && text.code ? (
        <div className="talk-step-row has-file">
          <button {...row} aria-label={isOpen ? "Hide details" : "Show details"} />
          {mark}
          <span className="talk-step-words">
            {text.words} <FileLink spot={spot} className="talk-step-file"><code>{text.code}</code></FileLink>{text.rest}
          </span>
          {trailing}
        </div>
      ) : (
        <button {...row} className="talk-step-row">
          {mark}
          {provider && <ProviderMark provider={provider} />}
          {asks ? (
            <span className="talk-step-task">{text.words}{text.rest}{!isOpen && text.code && <small>{text.code}</small>}</span>
          ) : (
            <StepSentence text={text} />
          )}
          {trailing}
          {asks && <HGIcon name={isOpen ? "up" : "down"} size={16} />}
        </button>
      )}
      {thought && <Glimpse thought={thought} onOpen={onToggle} />}
      {isOpen && isOwn && <StepDetails step={step} />}
      {summary && <SubAgents agents={step.subAgents} summary={summary} isOpen={isAgentsOpen} onToggle={onToggleAgents} />}
    </div>
  );
}

function Trailing({ text, startedAt }: { text: StepText; startedAt?: number | null }) {
  const { isInReach } = useContext(AroundContext);
  if (startedAt) return isInReach ? <RunningClock since={startedAt} /> : null;
  if (text.counts) return <Counts {...text.counts} />;
  return text.seconds === undefined ? null : <time className="talk-clock">{clock(Math.round(text.seconds))}</time>;
}

/** What it thinks, readable while it thinks it. Afterwards one line of it stays. */
function Glimpse({ thought, onOpen }: { thought: Thought; onOpen: () => void }) {
  const words = thought.isRunning ? tail(thought.text) : gist(thought.text);
  if (!words) return null;
  return (
    <button type="button" className={names("talk-glimpse", thought.isRunning && "is-running")} title={thought.isRunning ? undefined : "Shows full thought"} onClick={onOpen}>
      <span>{words}</span>
    </button>
  );
}

function SubAgents({ agents, summary, isOpen, onToggle }: { agents: SubAgent[]; summary: string; isOpen: boolean; onToggle: () => void }) {
  const [closed, setClosed] = useState<ReadonlySet<string>>(new Set());
  const [openTools, setOpenTools] = useState<ReadonlySet<string>>(new Set());
  return (
    <div className="talk-subs">
      <button type="button" className="talk-sub-row is-muted" aria-expanded={isOpen} onClick={onToggle}>{summary}</button>
      {isOpen && (
        <div className="talk-sub-list">
          {agents.map((agent) => (
            <SubAgentSection key={agent.id} agent={agent} isOpen={!closed.has(agent.id)} openTools={openTools} onToggle={() => setClosed((all) => flipped(all, agent.id))} onToggleTool={(id) => setOpenTools((all) => flipped(all, id))} />
          ))}
        </div>
      )}
    </div>
  );
}

function SubAgentSection({ agent, isOpen, openTools, onToggle, onToggleTool }: { agent: SubAgent; isOpen: boolean; openTools: ReadonlySet<string>; onToggle: () => void; onToggleTool: (id: string) => void }) {
  const showsHelper = agent.showsHelper && hasDetails(agent.helper);
  const canOpen = agent.tools.length > 0 || showsHelper;
  return (
    <section style={{ paddingLeft: Math.min(agent.depth, 4) * 16 }}>
      <button type="button" className="talk-sub-row" disabled={!canOpen} aria-expanded={canOpen ? isOpen : undefined} onClick={onToggle}>
        <SubMark kind={subAgentMark(agent)} />
        <strong>{agent.title}</strong>
      </button>
      {agent.stoppedWithParent && <small className="talk-sub-note">Stopped with parent step</small>}
      {isOpen && canOpen && (
        <div className="talk-sub-tools">
          {showsHelper && <ToolDetails tool={agent.helper} />}
          {agent.tools.map((tool) => <SubTool key={tool.id} tool={tool} isOpen={openTools.has(`${agent.id} ${tool.id}`)} onToggle={() => onToggleTool(`${agent.id} ${tool.id}`)} />)}
        </div>
      )}
    </section>
  );
}

function SubTool({ tool, isOpen, onToggle }: { tool: ToolCallItem; isOpen: boolean; onToggle: () => void }) {
  const canOpen = hasDetails(tool);
  return (
    <div>
      <button type="button" className="talk-sub-row" disabled={!canOpen} aria-expanded={canOpen ? isOpen : undefined} onClick={onToggle}>
        <SubMark kind={markOfTool(tool)} />
        <StepSentence text={describeTool(tool)} />
      </button>
      {isOpen && canOpen && <div className="talk-sub-details"><ToolDetails tool={tool} /></div>}
    </div>
  );
}

function SubMark({ kind }: { kind: ReturnType<typeof markOfTool> }): ReactNode {
  const { isInReach } = useContext(AroundContext);
  return kind === "working" && !isInReach ? dot : <StatusMark kind={kind} size={12} />;
}
