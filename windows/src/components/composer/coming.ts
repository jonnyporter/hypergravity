import { app } from "../../state/app";
import type { Coming } from "../../state/preparation";
import { modeFields, reposIn, workerParts, type StartState } from "../../state/start";
import type { SessionSummary } from "../../types/hypergravity";

/** The agents whose programs can start before their first message is there. */
const EARLY = ["codex", "claude", "antigravity"];

/** What the first message of a new session will be, for whoever has to get ready for it. */
export function comingFirst(chosen: StartState, worker: string, folder: string, readyId: string): Coming | null {
  if (!worker || worker.startsWith("download:")) return null;
  const { agent_id, model_id } = workerParts(worker, app.get().agents);
  const isLocal = agent_id === "local";
  // An agent that is ready early works in the whole folder.
  if (!isLocal && (!EARLY.includes(agent_id) || !app.get().status?.starts_agents_early || chosen.ownCopy || reposIn(folder))) return null;
  return {
    model_id: model_id ?? "", workspace_path: folder, reasoning_effort: chosen.effort, context_length: chosen.context, ...modeFields(chosen.mode),
    ...(isLocal ? {} : { ready_id: readyId, agent_id, sandbox_policy: chosen.sandbox, fast: chosen.isFast, auto_approve: chosen.approvesAll }),
  };
}

/** The next message of a session. Nothing when another agent works there. */
export function comingNext(session: SessionSummary): Coming | null {
  if (session.agent_id && session.agent_id !== "local") return null;
  return { session_id: session.id, model_id: session.model_id, context_length: session.context_length, reasoning_effort: session.reasoning_effort, agent_mode: session.agent_mode };
}
