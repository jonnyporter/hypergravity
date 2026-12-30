import { useEffect, useRef, useState } from "react";
import { showThisPc } from "../../../state/window";
import { lengthLabel, scaleOf } from "../../composer/lengths";
import { MacLabel, Pill, ProblemLine, Quiet, SwitchRow } from "../../mac";
import { TopBar } from "../../TopBar";
import { BackLink, PcColumn } from "../parts";
import { LengthChooser } from "./LengthChooser";
import { ActButton, ProgressLine, titleOf } from "./ModelRow";
import { actsOf, canRun, forgetProblem, helperActs, moveToRecycleBin, reveal, run, setHelperModels, store, useModels, useModelsLive, type Act } from "./store";
import { downloadIdOf, factsOf, helperLine, identityOf, progressOf, stateLine, type Fact } from "./words";
import type { Download, Model, ModelNow } from "./wire";

const loadedLength = (model: Model): number => (model.state === "loaded" ? (model.context_length ?? 0) : 0);
/** What the model has now. The length it takes by itself counts as automatic. */
const lengthNow = (model: Model): number => (loadedLength(model) === model.context_auto ? 0 : loadedLength(model));

function needsReload(model: Model, chosen: number, hasChanged: boolean): boolean {
  const loaded = loadedLength(model);
  if (!loaded || (chosen === 0 && !model.context_auto)) return hasChanged;
  return loaded !== (chosen === 0 ? model.context_auto : Math.min(chosen, model.context_max || chosen));
}

interface Choice {
  title: string;
  act: Act;
  isFilled?: boolean;
}

function choicesOf(model: Model, chosen: number, hasChanged: boolean): Choice[] {
  const load: Act = { do: "load", id: model.id, contextLength: chosen };
  const acts = actsOf(model);
  switch (model.state) {
    case "ready":
      return [{ title: "Load", act: load, isFilled: true }];
    case "loaded":
      return needsReload(model, chosen, hasChanged)
        ? [{ title: `Reload with ${chosen ? lengthLabel(chosen) : "automatic"}`, act: load, isFilled: true }, { title: "Unload", act: acts[0] }]
        : [{ title: "Unload", act: acts[0] }];
    case "downloading":
      return acts.map((act) => ({ title: titleOf(act), act, isFilled: act.do === "resume" }));
    default:
      return acts.map((act) => ({ title: titleOf(act), act, isFilled: act.do === "downloadRest" }));
  }
}

/** Everything known about one model, how long its conversations may be, and loading it, as `ModelPage.swift`. */
export function ModelPage({ id }: { id: string }) {
  useModelsLive();
  const { rows, downloads, now, problem, problems, settings, settingsProblem, runsHere, hasLoaded, busy } = useModels();
  const isBusy = busy.has(id);
  const model = rows.find((one) => one.id === id);
  const close = () => showThisPc("overview");

  // A download becomes a model with an id of its own, and the page goes along.
  const known = useRef<{ download: string | null; repo: string | null; folder: string | null }>({ download: id.startsWith("download:") ? id.slice("download:".length) : null, repo: null, folder: null });
  useEffect(() => {
    if (model) {
      known.current = { download: downloadIdOf(model) ?? known.current.download, repo: model.repo || known.current.repo, folder: model.folder || known.current.folder };
      return;
    }
    if (!hasLoaded) return;
    const { download, repo, folder } = known.current;
    const next = download
      ? rows.find((one) => one.id === `download:${download}`) ?? rows.find((one) => one.id === downloads.find((two) => two.id === download)?.model_id)
      : rows.find((one) => one.state === "downloading" && ((repo && one.repo === repo) || (folder && one.folder === folder)));
    showThisPc(next ? `model:${next.id}` : "overview");
  }, [downloads, hasLoaded, model, rows]);

  const [chosen, setChosen] = useState(() => (model ? lengthNow(model) : 0));
  const [hasChanged, setHasChanged] = useState(false);
  const loaded = model ? lengthNow(model) : 0;
  const isLoaded = model?.state === "loaded";
  useEffect(() => {
    setChosen(loaded);
    setHasChanged(false);
  }, [isLoaded, loaded]);

  const words = problems[id] ?? problem;
  const choices = model ? choicesOf(model, chosen, hasChanged) : [];
  const canGo = model && runsHere && !["loaded", "loading", "downloading", "drive_missing"].includes(model.state ?? "");

  return (
    <div className="hg-column-page">
      <TopBar rule={false}>
        <BackLink title="This computer" onClick={close} />
      </TopBar>
      {model && (
        <>
          <PcColumn className="pc-model-page">
            <Head model={model} download={downloads.find((one) => one.id === downloadIdOf(model))} />
            {words && <ProblemLine text={words} onClose={() => (problems[id] ? forgetProblem(id) : store.set({ problem: null }))} />}
            <Facts model={model} now={now} runsHere={runsHere} />
            {(model.state === "ready" || model.state === "loaded" || model.state === "loading") && (
              <LengthChooser
                value={chosen}
                scale={scaleOf(model)}
                disabled={model.state === "loading" || isBusy}
                onChange={(tokens) => {
                  setChosen(tokens);
                  setHasChanged(true);
                }}
              />
            )}
            {model.helper && (
              <section className="pc-helper">
                <MacLabel>Helper model</MacLabel>
                <p>A small second model guesses the next words ahead so replies arrive faster. Answers stay the same.</p>
                <Helper model={model} download={downloads.find((one) => one.id === model.helper?.download_id)} isOn={settings?.use_helper_models} canSet={runsHere && settings !== null} isBusy={isBusy} problem={settingsProblem} />
              </section>
            )}
          </PcColumn>
          {(choices.length > 0 || canGo) && (
            <footer className="pc-foot">
              <div>
                {choices[0] && (
                  <Pill filled={choices[0].isFilled} disabled={!canRun(choices[0].act)} onClick={() => void run(choices[0].act)}>
                    {choices[0].title}
                  </Pill>
                )}
                {choices[1] && (
                  <Quiet row tone="accent" disabled={!canRun(choices[1].act)} onClick={() => void run(choices[1].act)}>
                    {choices[1].title}
                  </Quiet>
                )}
                <span />
                {canGo && (
                  <Quiet row tone="bad" disabled={isBusy} onClick={() => void moveToRecycleBin(id, close)}>
                    Move to Recycle Bin
                  </Quiet>
                )}
              </div>
            </footer>
          )}
        </>
      )}
    </div>
  );
}

function Head({ model, download }: { model: Model; download?: Download }) {
  const progress = progressOf(model, download);
  return (
    <header className="pc-model-head">
      <h1 className="mac-title">{model.display_name}</h1>
      <p>{stateLine(model, download)}</p>
      {identityOf(model) && <small>{identityOf(model)}</small>}
      {progress !== null && <ProgressLine value={progress} />}
    </header>
  );
}

function Facts({ model, now, runsHere }: { model: Model; now: ModelNow | null; runsHere: boolean }) {
  const facts = factsOf(model, now, runsHere);
  if (!facts.length) return null;
  return (
    <dl className="pc-facts">
      {facts.map((fact) => (
        <FactRow key={fact.title} fact={fact} onReveal={() => void reveal(model.id)} />
      ))}
    </dl>
  );
}

function FactRow({ fact, onReveal }: { fact: Fact; onReveal: () => void }) {
  const [showsNote, setShowsNote] = useState(false);
  return (
    <div>
      <dt>{fact.title}</dt>
      <dd className={fact.isMono ? "is-mono" : undefined}>
        {fact.note ? (
          <button type="button" aria-expanded={showsNote} title={fact.note} onClick={() => setShowsNote(!showsNote)}>
            {fact.value}
          </button>
        ) : (
          fact.value
        )}
      </dd>
      {showsNote && <dd className="is-note">{fact.note}</dd>}
      {fact.canReveal && (
        <dd className="is-act">
          <Quiet tone="accent" onClick={onReveal}>
            Show in File Explorer
          </Quiet>
        </dd>
      )}
    </div>
  );
}

interface HelperProps {
  model: Model;
  download?: Download;
  isOn?: boolean | null;
  canSet: boolean;
  isBusy: boolean;
  problem: string | null;
}

function Helper({ model, download, isOn, canSet, isBusy, problem }: HelperProps) {
  const helper = model.helper!;
  const line = helperLine(helper, download);
  const acts = helperActs(model).map((act) => <ActButton key={act.do} act={act} helperBytes={helper.size_bytes} />);
  return (
    <>
      {canSet && <SwitchRow title="Use helper model" note={line} rule={false} isOn={isOn ?? false} disabled={isBusy} onChange={(next) => void setHelperModels(next, model)} />}
      {(!canSet || acts.length > 0) && (
        <div className="pc-helper-acts">
          {!canSet && line && <span>{line}</span>}
          {acts}
        </div>
      )}
      {problem && <ProblemLine text={problem} onClose={() => store.set({ settingsProblem: null })} />}
      {helper.state === "downloading" && <ProgressLine value={download?.progress ?? 0} />}
    </>
  );
}
