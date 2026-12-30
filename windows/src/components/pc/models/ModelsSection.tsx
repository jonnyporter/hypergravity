import { useState } from "react";
import { showThisPc } from "../../../state/window";
import { MacLabel, Pill, Quiet } from "../../mac";
import { FoldersSheet } from "./FoldersSheet";
import { ModelRow } from "./ModelRow";
import { actsOf, useModels } from "./store";
import { downloadIdOf, placeProblem, placesSummary } from "./words";
import type { Model } from "./wire";

const SEARCH_FROM = 7;

const matches = (model: Model, wanted: string): boolean =>
  [model.display_name, model.id, model.architecture, model.params_label, model.quant_format].some((text) => text?.toLowerCase().includes(wanted));

/** The models on this PC, what each is up to, and where they were looked for. */
export function ModelsSection({ isLmStudioOpen }: { isLmStudioOpen: boolean }) {
  const { rows, downloads, places, hasLoaded, isLooking, runsHere, usesLmStudio } = useModels();
  const [query, setQuery] = useState("");
  const [showsFolders, setShowsFolders] = useState(false);
  const canGet = runsHere || !hasLoaded;
  const wanted = query.trim().toLowerCase();
  const found = wanted ? rows.filter((model) => matches(model, wanted)) : rows;
  const problems = [...new Set(places.map(placeProblem).filter((line) => line !== null))];
  const summary = placesSummary(places);
  const isWaiting = isLooking || !hasLoaded;
  const getOne = () => showThisPc("get-model");
  const nothing = usesLmStudio && !isLmStudioOpen ? "LM Studio isn’t open on this computer." : "No models on this computer. Download one or add a model folder.";
  return (
    <section>
      <header className="pc-head is-models">
        <MacLabel>Models on this computer</MacLabel>
        {rows.length > 0 && canGet && <Quiet tone="accent" onClick={getOne}>Get a model</Quiet>}
      </header>
      <div className="pc-list">
        {rows.length >= SEARCH_FROM && <input type="search" className="pc-search" placeholder="Search" aria-label="Search models" spellCheck={false} value={query} onChange={(event) => setQuery(event.target.value)} />}
        {problems.length > 0 && (
          <div className="pc-places-problem">
            {problems.map((line) => <p key={line}>{line}</p>)}
          </div>
        )}
        {found.map((model) => (
          <ModelRow key={model.id} model={model} download={downloads.find((one) => one.id === downloadIdOf(model))} acts={actsOf(model)} onOpen={() => showThisPc(`model:${model.id}`)} />
        ))}
        {rows.length > 0 && !found.length && <p className="pc-empty">No matching models.</p>}
        {!rows.length && !problems.length && (isWaiting ? (
          <p className="pc-empty">Looking for models</p>
        ) : (
          <div className="pc-no-models">
            <p>{nothing}</p>
            {canGet && <Pill onClick={getOne}>Get a model</Pill>}
          </div>
        ))}
      </div>
      {(places.length > 0 || runsHere) && (
        <footer className="pc-places-foot">
          <p>{summary}</p>
          <Quiet tone="accent" onClick={() => setShowsFolders(true)}>Model folders</Quiet>
        </footer>
      )}
      {showsFolders && <FoldersSheet onClose={() => setShowsFolders(false)} />}
    </section>
  );
}
