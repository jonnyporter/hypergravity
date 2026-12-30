import { useState } from "react";
import { nameOf, parseTime } from "../../../model/words";
import { useApp } from "../../../state/app";
import type { ProjectSummary } from "../../../types/hypergravity";
import { Chevron, MacLabel, ProblemLine, Quiet } from "../../mac";
import type { ShowRuns } from "./AgentsSection";
import { loadWorkers, store, useWorkers } from "./store";
import { LOCAL, type Entry, type UsageDay } from "./wire";
import { costLine, hasUsage, modelLine } from "./words";

const newest = (projects: ProjectSummary[]): string | null =>
  projects.reduce<ProjectSummary | null>((best, one) => (!best || (parseTime(one.updated_at as string)?.getTime() ?? 0) > (parseTime(best.updated_at as string)?.getTime() ?? 0) ? one : best), null)?.path ?? null;

function DayLine({ day, isLocal }: { day: UsageDay; isLocal: boolean }) {
  const line = `${day.day} · ${costLine(day, isLocal)}`;
  if (!day.by_model?.length) return <p>{line}</p>;
  return (
    <details>
      <summary>
        <Chevron width={5} />
        {line}
      </summary>
      {day.by_model.map((model) => (
        <p key={model.model_id}>
          <strong>{model.model_id || "Model not reported"}</strong>
          {modelLine(model, isLocal)}
        </p>
      ))}
    </details>
  );
}

function UsageRow({ entry, onRuns }: { entry: Entry; onRuns: ShowRuns }) {
  const [isOpen, setIsOpen] = useState(false);
  const isLocal = entry.id === LOCAL;
  const title = isLocal ? "Model on this computer" : entry.name;
  const days = entry.cost?.by_day ?? [];
  const showRuns = () => onRuns(entry.id, title);
  return (
    <section className="pc-usage">
      <button type="button" aria-expanded={days.length ? isOpen : undefined} onClick={() => (days.length ? setIsOpen(!isOpen) : showRuns())}>
        <span>{title}</span>
        <small>{costLine(entry.cost!, isLocal)}</small>
        {days.length > 0 && <Chevron to={isOpen ? "down" : "forward"} width={5} />}
      </button>
      {isOpen && (
        <div>
          {days.map((day) => <DayLine key={day.day} day={day} isLocal={isLocal} />)}
          <Quiet tone="accent" onClick={showRuns}>Show sessions</Quiet>
        </div>
      )}
    </section>
  );
}

/** What each agent read in the last 7 days, and what that would cost by API. */
export function UsageSection({ onRuns }: { onRuns: ShowRuns }) {
  const { workers, isLoading, path, problem } = useWorkers();
  const isConnected = useApp((state) => state.isConnected);
  const project = useApp((state) => newest(state.projects));
  const entries = (workers?.agents ?? []).filter((entry) => entry.cost);
  const hasAny = entries.some((entry) => hasUsage(entry.cost!));
  return (
    <section>
      <header className="pc-head">
        <MacLabel>Usage, last 7 days</MacLabel>
        {(project || path) && (
          <Quiet tone="accent" disabled={isLoading || !isConnected} onClick={() => void loadWorkers(path ? null : project)}>{path ? nameOf(path) : "All projects"}</Quiet>
        )}
      </header>
      {problem && (
        <div className="pc-above">
          <ProblemLine text={problem} onClose={() => store.set({ problem: null })} />
        </div>
      )}
      {hasAny ? (
        <div className={`pc-list ${isLoading ? "is-old" : ""}`}>
          {entries.map((entry) => <UsageRow key={entry.id} entry={entry} onRuns={onRuns} />)}
        </div>
      ) : (
        <p className="pc-said">{isLoading && !entries.length ? "Loading usage" : "No usage recorded in the last 7 days"}</p>
      )}
    </section>
  );
}
