import { useEffect, useRef, useState } from "react";
import { api } from "../../../api/client";
import { wordsOf } from "../../../state/app";
import { showSession } from "../../../state/window";
import { Pill, ProblemLine, Quiet, RowText, Sheet } from "../../mac";
import { store } from "./store";
import type { Run } from "./wire";
import { runLine, runTitle } from "./words";

const PAGE = 50;

/** The sessions behind the numbers of an agent, the newest first. */
export function RunsSheet({ agent, title, onClose }: { agent: string; title: string; onClose: () => void }) {
  const [runs, setRuns] = useState<Run[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [problem, setProblem] = useState<string | null>(null);
  const isOver = useRef(false);

  const load = async (from: Run[]) => {
    setIsLoading(true);
    setProblem(null);
    try {
      const page = await api.getWorkerRuns({ agent, path: store.get().path ?? undefined, limit: PAGE, offset: from.length });
      if (isOver.current) return;
      setRuns([...from, ...(page.runs as unknown as Run[])]);
      setHasMore(page.has_more);
    } catch (error) {
      if (!isOver.current) setProblem(wordsOf(error));
    } finally {
      if (!isOver.current) setIsLoading(false);
    }
  };
  useEffect(() => {
    isOver.current = false;
    void load([]);
    return () => {
      isOver.current = true;
    };
  }, []);

  return (
    <Sheet open onClose={onClose} width={500} padding={26} label={title}>
      <div className="pc-runs">
        <h2 className="mac-title">{title}</h2>
        {problem && (
          <div className="pc-runs-problem">
            <ProblemLine text={problem} onClose={() => setProblem(null)} />
            <Pill onClick={() => void load(runs)}>Try again</Pill>
          </div>
        )}
        <div className="pc-runs-list">
          {!runs.length && !problem && <p>{isLoading ? "Loading sessions" : "No finished sessions yet"}</p>}
          {runs.map((run, index) => {
            const words = <RowText title={runTitle(run)} note={runLine(run)} />;
            const id = run.deleted ? null : run.session_id;
            return id ? (
              <button key={index} type="button" onClick={() => (onClose(), showSession(id))}>{words}</button>
            ) : (
              <div key={index}>{words}</div>
            );
          })}
          {hasMore && <Quiet tone="accent" disabled={isLoading} onClick={() => void load(runs)}>Show more</Quiet>}
        </div>
        <footer>
          <Pill onClick={onClose}>Done</Pill>
        </footer>
      </div>
    </Sheet>
  );
}
