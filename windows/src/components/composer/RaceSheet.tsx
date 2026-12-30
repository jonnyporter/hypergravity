import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { app, refresh, useApp, wordsOf } from "../../state/app";
import { showSession } from "../../state/window";
import type { ReasoningEffort, SessionSummary } from "../../types/hypergravity";
import { HGIconButton } from "../Icons";
import { Pill, ProblemLine, Quiet } from "../mac";
import { GrowingField } from "../side/parts";
import { ANY_MODEL, needOf, readWorker, writeWorker } from "./choices";
import type { Effort } from "./efforts";
import { WorkerChoice } from "./WorkerChoice";

const LEAST = 2;
const MOST = 3;

/** Everybody who could take part, each with the model they take by themselves. */
function ableNow(): string[] {
  const { agents, models } = app.get();
  const local = models?.models.find((one) => one.loaded) ?? models?.models.find((one) => one.fits_in_memory);
  return [
    ...agents.filter((one) => one.id !== "local" && one.id !== "phone" && !needOf(one)).map((one) => writeWorker({ agent: one.id, model: ANY_MODEL })),
    ...(local ? [writeWorker({ agent: "local", model: local.id })] : []),
  ];
}

/** Gives two or three agents the same task, each in a copy of its own. */
export function RaceSheet({ session, prompt, onClose }: { session: SessionSummary; prompt: string; onClose: () => void }) {
  const agents = useApp((state) => state.agents);
  const [task, setTask] = useState(prompt);
  const [effort, setEffort] = useState<Effort>("medium");
  const [workers, setWorkers] = useState<string[]>([]);
  const [isStarting, setIsStarting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const agentOf = (worker: string) => readWorker(worker, agents)?.agent;

  // Whoever works in this session takes part unless somebody says otherwise, and then the others who are ready.
  useEffect(() => {
    const able = ableNow();
    const own = writeWorker({ agent: session.agent_id || "local", model: session.model_id || ANY_MODEL });
    const isAble = (worker: string) => {
      const read = readWorker(worker, agents);
      if (read?.agent !== "local") return able.some((one) => agentOf(one) === read?.agent);
      return app.get().models?.models.some((one) => one.id === read.model && (one.loaded || one.fits_in_memory)) ?? false;
    };
    setWorkers((now) => {
      const next = now.filter(isAble);
      for (const one of [own, ...able]) if (next.length < LEAST && isAble(one) && !next.some((other) => agentOf(other) === agentOf(one))) next.push(one);
      return next;
    });
  }, [agents]);

  const others = ableNow().filter((one) => !workers.some((other) => agentOf(other) === agentOf(one)));
  const isCount = new Set(workers).size >= LEAST && workers.length === new Set(workers).size;
  const missing = !isCount ? "Choose 2 or 3 agents to compare." : !task.trim() ? "Enter a task before starting." : null;
  const start = async () => {
    if (isStarting || missing) return;
    setIsStarting(true);
    setProblem(null);
    try {
      const race = await api.startRace({
        project: session.project_path ?? session.copy_of ?? session.workspace_path,
        prompt: task.trim(),
        agents: workers.flatMap((one) => readWorker(one, agents) ?? []).map(({ agent, model }) => ({ agent_id: agent, model_id: model })),
        // Each works in its own copy, so nobody has to be asked in between.
        agent_mode: "agent",
        reasoning_effort: effort as ReasoningEffort,
      });
      await refresh();
      onClose();
      const first = race.entries[0]?.session_id;
      if (typeof first === "string") showSession(first, { side: "race" });
    } catch (error) {
      setProblem(wordsOf(error));
    } finally {
      setIsStarting(false);
    }
  };
  return (
    <form
      className="race-sheet"
      onSubmit={(event) => {
        event.preventDefault();
        void start();
      }}
    >
      <h2>Start race</h2>
      <label>
        Task
        <GrowingField least={2} most={5} value={task} autoFocus placeholder="What should the agents do?" onChange={(event) => setTask(event.target.value)} onEnter={() => void start()} />
      </label>
      <div role="group" aria-label="Agents, 2 or 3">
        <span>Agents, 2 or 3</span>
        <ul>
          {workers.map((worker, index) => (
            <li key={index}>
              <WorkerChoice
                worker={worker}
                effort={effort}
                context={0}
                isFast={false}
                onChange={(patch) => {
                  if (patch.worker !== undefined) setWorkers(workers.map((one, place) => (place === index ? patch.worker! : one)));
                  if (patch.effort !== undefined) setEffort(patch.effort);
                }}
              />
              {workers.length > LEAST && <HGIconButton icon="close" label="Remove agent" size={14} onClick={() => setWorkers(workers.filter((_, place) => place !== index))} />}
            </li>
          ))}
          {workers.length < MOST && others.length > 0 && <li><Quiet onClick={() => setWorkers([...workers, others[0]])}>Add agent</Quiet></li>}
        </ul>
      </div>
      {problem ? <ProblemLine text={problem} onClose={() => setProblem(null)} /> : missing && <p>{missing}</p>}
      <footer>
        <Pill onClick={onClose}>Cancel</Pill>
        <Pill filled type="submit" disabled={isStarting || missing !== null}>{isStarting ? `Starting ${workers.length} copies` : "Start race"}</Pill>
      </footer>
    </form>
  );
}
