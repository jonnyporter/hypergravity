import { useEffect, useState } from "react";
import { api, openExternalUrl } from "../../api/client";
import { app, useApp, wordsOf } from "../../state/app";
import { start } from "../../state/start";
import { showThisPc } from "../../state/window";
import type { AgentInfo, ModelDownload } from "../../types/hypergravity";
import { Pill, ProblemLine, Quiet } from "../mac";
import { AgentSetup } from "../settings/AgentSetup";
import { useAgents, useEvery } from "../settings/helper";
import type { Agent } from "../settings/wire";
import { names } from "../side/parts";
import { putAgent, readAgents } from "./agents";
import { planNote, plansToUse, type PlanToUse } from "./startPoints";
import { cutMiddle } from "./choices";

interface ModelOffer {
  repo: string;
  display_name: string;
  size_bytes: number;
  helper_bytes?: number | null;
  fit?: string;
  variants?: Array<{ variant?: string; repo?: string; fit?: string; size_bytes?: number }>;
  room_line?: string | null;
  gated?: boolean;
  gated_line?: string | null;
  page?: string | null;
  note?: string | null;
}
type Suggested = { models: ModelOffer[]; line?: string | null };

/** "Free model on this PC, 2.2 GB, about 1 to 4 min" */
function estimate(offer: ModelOffer): string {
  const bytes = offer.size_bytes + Math.max(0, offer.helper_bytes ?? 0);
  if (bytes <= 0) return offer.note ?? "";
  const gb = bytes / 1e9;
  const size = `${gb < 99.95 ? gb.toFixed(1) : gb.toFixed(0)} GB`;
  if (bytes / 10e6 < 60) return `Free model on this computer, ${size}, under 1 min`;
  const low = Math.max(1, Math.round(bytes / 50e6 / 60));
  const high = Math.max(low, Math.round(bytes / 10e6 / 60));
  return `Free model on this computer, ${size}, about ${low === high ? low : `${low} to ${high}`} min`;
}

const isComing = (one: ModelDownload) => !["done", "cancelled", "failed"].includes(one.state) && !one.helper_of;

/**
 * While nobody can work, this stands in place of the starting points: the plans that people have already, and a free
 * model. One of them is enough, and what stands in the box waits for it.
 */
export function WaysToStart() {
  const { agents } = useAgents();
  const models = useApp((state) => state.models?.models);
  const [suggested, setSuggested] = useState<Suggested | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [downloads, setDownloads] = useState<ModelDownload[]>([]);
  const [isBusy, setIsBusy] = useState(false);
  useEffect(() => {
    void api.getSuggestedModels().then((found) => setSuggested(found as unknown as Suggested)).catch((error) => setSuggested({ models: [], line: wordsOf(error) }));
  }, []);
  useEvery(2000, async () => {
    const all = await api.listModelDownloads().catch(() => null);
    if (all) setDownloads(all.filter(isComing));
  });

  const plans = plansToUse(agents as unknown as AgentInfo[]);
  const offer = suggested?.models.find((one) => one.fit !== "no");
  const canGet = Boolean(offer && !offer.room_line && !offer.gated);
  // Only the nearest of them is filled: what is going on already, then a plan that needs a sign-in, then the free model.
  const isSigningIn = plans.find(({ agent }) => (agent as unknown as Agent).sign_in)?.agent.id;
  const nearest = isSigningIn ?? (downloads.length ? "" : (plans.find(({ agent }) => agent.state === "signed_out")?.agent.id ?? (canGet ? "model" : plans.find(({ agent }) => agent.state === "missing")?.agent.id)));
  const asksHere = plans.some(({ agent }) => (agent as unknown as Agent).sign_in_asks);

  const get = async (chosen: ModelOffer) => {
    setIsBusy(true);
    setProblem(null);
    try {
      const best = chosen.variants?.find((one) => one.fit !== "no");
      const begun = await api.startModelDownload(best?.repo ?? chosen.repo, best?.variant || null);
      setDownloads((all) => [begun, ...all.filter((one) => one.id !== begun.id)]);
      // From now on the model is in the list too, with its name.
      await api.getModels().then((found) => app.set({ models: found }), () => undefined);
      if (!start.get().queued) start.set({ worker: `download:${begun.id}` });
    } catch (error) {
      setProblem(wordsOf(error));
    }
    setIsBusy(false);
  };
  const tooLarge = (models ?? []).filter((one) => !one.fits_in_memory);
  return (
    <section className="start-ways" aria-label="Ways to start">
      <p>Use a plan you have or a free model on this computer. Hypergravity never {asksHere ? "keeps" : "sees"} your password.</p>
      {plans.map((plan) => <Way key={plan.agent.id} plan={plan} isFilled={nearest === plan.agent.id} />)}
      {downloads.length > 0
        ? downloads.map((one) => <Coming key={one.id} download={one} />)
        : suggested && (
            <div className={names("start-way", nearest === "model" && "is-filled")}>
              <div>
                <div className="start-way-words">
                  {offer && <b>{offer.display_name}</b>}
                  <span>{offer ? (offer.room_line ?? (offer.gated ? (offer.gated_line ?? "") : estimate(offer))) : (suggested.line ?? "")}</span>
                </div>
                <div className="start-way-acts">
                  <Quiet row onClick={() => showThisPc("get-model")}>More models</Quiet>
                  {offer && canGet && <Pill disabled={isBusy} onClick={() => void get(offer)}>Download</Pill>}
                  {offer?.gated && offer.page && <Pill onClick={() => void openExternalUrl(offer.page!)}>Open website</Pill>}
                </div>
              </div>
            </div>
          )}
      {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
      {tooLarge.length > 0 && (
        <small>{tooLarge.length === 1 ? `${cutMiddle(tooLarge[0].display_name ?? tooLarge[0].id, 40)} is` : `${tooLarge.length} models here are`} too large for your computer’s memory</small>
      )}
    </section>
  );
}

/** "ChatGPT", what is missing, and the one button that helps. */
function Way({ plan, isFilled }: { plan: PlanToUse; isFilled: boolean }) {
  return (
    <div className={names("start-way", isFilled && "is-filled")}>
      <div>
        <div className="start-way-words">
          <b>{plan.name}</b>
          <span>{planNote(plan)}</span>
        </div>
      </div>
      <AgentSetup agent={plan.agent as unknown as Agent} onChange={putAgent} lookAgain={readAgents} />
    </div>
  );
}

function Coming({ download }: { download: ModelDownload }) {
  const [problem, setProblem] = useState<string | null>(null);
  const act = (action: "pause" | "resume" | "cancel") => void api.controlModelDownload(download.id, action).catch((error) => setProblem(wordsOf(error)));
  const line = [download.line, download.left_line].filter(Boolean).join(", ");
  return (
    <div className="start-way">
      <div>
        <div className="start-way-words">
          <b>{String(download.display_name ?? download.repo)}</b>
          <span>{line}</span>
          <div className="start-way-bar" role="progressbar" aria-valuenow={Math.round((download.progress ?? 0) * 100)}><span style={{ width: `${(download.progress ?? 0) * 100}%` }} /></div>
        </div>
        <div className="start-way-acts">
          <Quiet row onClick={() => act("cancel")}>Cancel</Quiet>
          {download.state === "paused" ? <Pill onClick={() => act("resume")}>Resume</Pill> : <Pill onClick={() => act("pause")}>Pause</Pill>}
        </div>
      </div>
      {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
    </div>
  );
}
