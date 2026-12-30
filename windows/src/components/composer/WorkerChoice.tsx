import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api/client";
import { app, useApp } from "../../state/app";
import { box } from "../../state/box";
import type { WorkerAgentUsage } from "../../types/hypergravity";
import { Chevron, Popover } from "../mac";
import { computeMemoryShare } from "../MemoryRing";
import { Choices, chosenWords, effortsOf, fastPrice, isLocal, readWorker, workerName, writeWorker, type Known, type Who } from "./choices";
import type { Effort } from "./efforts";
import { scaleOf } from "./lengths";
import { ModelChooser, type Extra } from "./ModelChooser";
import "../../styles/composer.css";

export interface WorkerPatch<E extends string> {
  worker: string;
  effort: E;
  context: number;
  isFast: boolean;
}

export interface WorkerChoiceProps<E extends string> extends WorkerPatch<E> {
  onChange: (patch: Partial<WorkerPatch<E>>) => void;
  onOpenModels?: () => void;
  /** While it works, only a model of the same agent can take over. */
  isWorking?: boolean;
  /** Work that has not begun can wait for a model that is still downloading. */
  takesDownloads?: boolean;
  /** Another one goes on from here with a summary. */
  onCleanHandOver?: (worker: string) => void;
  onStartRace?: () => void;
  onClosed?: () => void;
}

/** What the helper last said about the plans, kept so that the chooser opens with numbers. */
let lastUsage: WorkerAgentUsage[] = [];

/** Who works, with which model and how hard it thinks. The button says it, a click opens the chooser. */
export function WorkerChoice<E extends string>({
  worker: chosen, effort, context, isFast, onChange, onOpenModels, isWorking = false, takesDownloads = false, onCleanHandOver, onStartRace, onClosed,
}: WorkerChoiceProps<E>) {
  const button = useRef<HTMLButtonElement>(null);
  const [isOpen, setIsOpen] = useState(false);
  const [usage, setUsage] = useState(lastUsage);
  const agents = useApp((state) => state.agents);
  const models = useApp((state) => state.models);
  const status = useApp((state) => state.status);
  const sessions = useApp((state) => state.sessions);
  const all = models?.models ?? NO_MODELS;
  const worker = useMemo(() => readWorker(chosen, agents), [agents, chosen]);
  const levels = effortsOf(worker, all, agents);
  const price = fastPrice(worker, agents);

  useEffect(() => {
    if (!isOpen) return;
    let isGone = false;
    const look = async () => {
      const [found, limits, local] = await Promise.all([api.getAgents({ in_view: true }).catch(() => null), api.getWorkers().catch(() => null), api.getModels().catch(() => null)]);
      if (isGone) return;
      if (limits) setUsage((lastUsage = limits.agents));
      app.set({ ...(found && { agents: found }), ...(local && { models: local }) });
    };
    void look();
    const timer = window.setInterval(look, 30_000);
    return () => {
      isGone = true;
      window.clearInterval(timer);
    };
  }, [isOpen]);

  // Somebody who asked for it with the keys.
  const asked = box.use((state) => state.whoRequest);
  const answered = useRef(asked);
  useEffect(() => {
    if (asked !== answered.current && onClosed) setIsOpen(true);
    answered.current = asked;
  }, [asked, onClosed]);

  const known = useMemo<Known>(() => ({
    agents,
    models: all,
    usage,
    memory: computeMemoryShare(status, all),
    recent: [...sessions].sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1)).map((one) => ({ agent: one.agent_id || "local", model: one.model_id || "default" })),
    noModels: "No models on this computer. Download one or add a model folder.",
  }), [agents, all, sessions, status, usage]);
  const choices = useMemo(() => new Choices(known, worker, { isWorking, takesDownloads }), [isWorking, known, takesDownloads, worker]);

  const close = () => {
    setIsOpen(false);
    onClosed?.();
  };
  const extrasOf = (who: Who): Extra[] => {
    const heir = onCleanHandOver && choices.heir(who);
    return [
      ...(heir ? [{ title: "Clean handover", disabled: isWorking, onChoose: () => { close(); onCleanHandOver(writeWorker(heir)); } }] : []),
      ...(who === "local" && onOpenModels ? [{ title: "Models and memory", onChoose: () => { close(); onOpenModels(); } }] : []),
    ];
  };
  const words = worker
    ? chosenWords(workerName(worker, all, agents), levels, effort, price !== null && isFast)
    : { short: agents.length || models ? "No model" : "Agent or model", rest: null, text: "No model" };

  return (
    <>
      <button
        ref={button}
        type="button"
        className={`pick-button is-worker${words.text.length > 12 ? " is-long" : ""}`}
        aria-label={`Agent or model, ${words.text}`}
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        onClick={() => (isOpen ? close() : setIsOpen(true))}
      >
        <span className="pick-button-cut">{words.short}</span>
        {words.rest && <span>{`, ${words.rest}`}</span>}
        <Chevron to="down" width={7} />
      </button>
      <Popover anchor={button.current} open={isOpen} onClose={close} width={540} bare label="Agent or model">
        <ModelChooser
          choices={choices}
          dials={{
            name: choices.chosenName, levels, effort: effort as Effort, price, isFast, isWorking, length: context,
            scale: worker && isLocal(worker) && all.some((one) => one.id === worker.model) ? scaleOf(all.find((one) => one.id === worker.model)) : null,
            onEffort: (next) => onChange({ effort: next as E }),
            onFast: (next) => onChange({ isFast: next }),
          }}
          extrasOf={extrasOf}
          below={onStartRace && { title: "Start race", icon: "race", disabled: isWorking, onChoose: () => { close(); onStartRace(); } }}
          onTake={(next) => onChange({ worker: writeWorker(next) })}
          onLength={(next) => onChange({ context: next })}
          onClose={close}
        />
      </Popover>
    </>
  );
}

const NO_MODELS: Known["models"] = [];
