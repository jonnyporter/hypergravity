import { api } from "../../api/client";
import { app, putSession, wordsOf, type AppState } from "../../state/app";
import { modeFields, modeOf } from "../../state/start";
import type { ComposerMode, SessionSummary } from "../../types/hypergravity";
import { ANY_MODEL, type Worker } from "../composer/choices";
import { ranked, wordsIn } from "./hits";

/** Who works on the open session, and how freely, changed right from the search. */
export interface QuickAction {
  id: string;
  title: string;
  change: Parameters<typeof api.updateSession>[1];
}

const MODES: Array<[ComposerMode, string]> = [["ask", "Ask"], ["plan", "Plan"], ["confirm", "Confirm"], ["auto", "Auto"], ["bypass", "Bypass"]];
const MOST = 10;
const MOST_UNASKED = 4;

const toMode = (mode: ComposerMode, title: string): QuickAction => ({ id: `mode:${mode}`, title: `Switch mode to ${title}`, change: modeFields(mode) });
const toWorker = ({ agent, model }: Worker, name: string): QuickAction => ({ id: `worker:${agent}:${model}`, title: `Switch to ${name}`, change: { agent_id: agent, model_id: model } });

function actionsFor(session: SessionSummary, { agents, models, status }: AppState): QuickAction[] {
  const now: Worker = { agent: session.agent_id ?? "local", model: session.model_id };
  const isWorking = session.is_active === true;
  const isNow = (worker: Worker) => worker.agent === now.agent && worker.model === now.model;
  const modes = MODES.filter(([mode]) => mode !== modeOf(session) && (mode !== "bypass" || status?.bypass_modes === true));
  const workers = agents
    .filter((agent) => agent.id !== "local" && agent.state === "ready" && (!isWorking || agent.id === now.agent))
    .flatMap((agent) =>
      agent.models?.length
        ? agent.models.map((model): [Worker, string] => [{ agent: agent.id, model: model.id }, `${agent.name}, ${model.name || model.display_name || model.id}`])
        : [[{ agent: agent.id, model: ANY_MODEL }, agent.name] as [Worker, string]]
    );
  const local = isWorking && now.agent !== "local" ? [] : (models?.models ?? []);
  const here = local
    .filter((model) => model.id && !model.id.startsWith("download:") && (model.loaded || model.state === "loaded" || (model.state === "ready" && model.fits_in_memory)))
    .map((model): [Worker, string] => [{ agent: "local", model: model.id }, model.display_name]);
  return [...modes.map(([mode, title]) => toMode(mode, title)), ...[...workers, ...here].filter(([worker]) => !isNow(worker)).map(([worker, name]) => toWorker(worker, name))];
}

export function quickActions(session: SessionSummary | null, state: AppState, query: string): QuickAction[] {
  if (!session) return [];
  const all = actionsFor(session, state);
  if (!wordsIn(query).length) return all.slice(0, MOST_UNASKED);
  return ranked(all, query, (action) => action.title, (action) => `${action.title} ${action.id}`).slice(0, MOST);
}

export async function runQuickAction(session: SessionSummary, { change }: QuickAction): Promise<void> {
  try {
    putSession(await api.updateSession(session.id, change));
  } catch (error) {
    app.set({ problem: wordsOf(error) });
  }
}
