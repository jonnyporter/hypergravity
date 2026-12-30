import { useEffect, useRef, useState } from "react";
import { openExternalUrl } from "../../../api/client";
import { useApp } from "../../../state/app";
import { showThisPc } from "../../../state/window";
import { sizeText } from "../../composer/lengths";
import { HGIconButton } from "../../Icons";
import { ChoiceMark, MacLabel, Pill, ProblemLine, Quiet, RowText } from "../../mac";
import { TopBar } from "../../TopBar";
import { BackLink, PcColumn } from "../parts";
import { ModelRow, RowFrame } from "./ModelRow";
import {
  fitWords,
  forgetOfferProblem,
  getOffer,
  keyOf,
  offerFacts,
  offerNotes,
  offers,
  offerSubtitle,
  openOffers,
  pageOf,
  resolve,
  retryOffers,
  roomLine,
  search,
  variantTitle,
} from "./offers";
import { actsOf, store, useModels, useModelsLive } from "./store";
import type { Offer, OfferVariant } from "./wire";

/** Suggestions that fit this PC and a search on huggingface.co, as `GetModelView.swift`. */
export function GetModelPage() {
  useModelsLive();
  const { problem } = useModels();
  const { query, suggested, isLoadingSuggested, found, isSearching } = offers.use((state) => state);
  const isConnected = useApp((state) => state.isConnected);
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (isConnected) openOffers();
  }, [isConnected]);
  useEffect(() => {
    window.addEventListener("focus", retryOffers);
    return () => window.removeEventListener("focus", retryOffers);
  }, []);

  const hasQuery = query.trim() !== "";
  // A search keeps what is shown until its answer is there.
  const answer = (hasQuery ? (found ?? (isSearching ? suggested : null)) : suggested) ?? {};
  const list = answer.models ?? [];
  const line = answer.line?.trim();
  const status = !hasQuery && isLoadingSuggested && !line ? "Looking for models" : isSearching ? "Searching" : line || (hasQuery ? "No matching models." : isLoadingSuggested ? "Looking for models" : null);
  const heading = !hasQuery ? "Suggested for this computer" : isSearching && list.length > 0 ? "Searching" : "Results";

  return (
    <div className="hg-column-page">
      <TopBar rule={false}>
        <BackLink title="This computer" onClick={() => showThisPc("overview")} />
      </TopBar>
      <PcColumn>
        <h1 className="mac-title pc-get-title">Get a model</h1>
        <div className="pc-get-search">
          <input
            ref={field}
            autoFocus
            type="text"
            value={query}
            placeholder="Search models or paste a link"
            aria-label="Search models on huggingface.co"
            autoComplete="off"
            spellCheck={false}
            onChange={(event) => search(event.target.value)}
            onKeyDown={(event) => event.key === "Enter" && search(query, true)}
          />
          {query && (
            <HGIconButton
              icon="close"
              label="Clear"
              size={16}
              onClick={() => {
                search("");
                field.current?.focus();
              }}
            />
          )}
        </div>
        {problem && (
          <div className="pc-get-problem">
            <ProblemLine text={problem} onClose={() => store.set({ problem: null })} />
          </div>
        )}
        {list.length > 0 || status ? <MacLabel style={{ paddingBottom: 8 }}>{heading}</MacLabel> : null}
        {list.length > 0 ? (
          <>
            {line && <p className="pc-get-banner">{line}</p>}
            <div className="pc-list">
              {list.map((offer, index) => (
                <OfferItem key={offer.repo} offer={offer} isFirst={!hasQuery && index === 0} />
              ))}
            </div>
          </>
        ) : (
          <p className="pc-empty" role="status">
            {status ?? "Search for a model, or paste a link to one."}
          </p>
        )}
      </PcColumn>
    </div>
  );
}

function OfferItem({ offer, isFirst }: { offer: Offer; isFirst: boolean }) {
  const { rows, downloads } = useModels();
  const { starting, problems } = offers.use((state) => state);
  const [chosen, setChosen] = useState<string>();
  const [isOpen, setIsOpen] = useState(false);
  const { variant, isUsual, here } = resolve(offer, chosen, rows, downloads);
  if (here) {
    const { model, download } = here;
    const subtitle = model.state === "ready" ? (model.fit === "tight" ? "Ready, fits if you close other apps" : "Ready") : undefined;
    return <ModelRow model={model} download={download} acts={actsOf(model)} subtitle={subtitle} onOpen={() => showThisPc(`model:${model.id}`)} />;
  }
  const name = offer.display_name || offer.repo;
  const key = keyOf(variant);
  const page = pageOf(offer, variant);
  const title = offer.gated ? "Open page" : "Download";
  const act = {
    disabled: starting.has(key),
    "aria-label": `${title} ${name}`,
    onClick: () => {
      if (offer.gated) return void openExternalUrl(page);
      setIsOpen(false);
      void getOffer(variant);
    },
  };
  return (
    <RowFrame
      name={name}
      subtitle={offerSubtitle(offer, variant, isUsual)}
      bytes={variant.size_bytes ?? 0}
      actions={
        !roomLine(offer, variant, isUsual) &&
        (isFirst && !offer.gated && variant.fit !== "no" ? (
          <Pill filled {...act}>
            {title}
          </Pill>
        ) : (
          <Quiet row tone="accent" style={{ minHeight: 32 }} {...act}>
            {title}
          </Quiet>
        ))
      }
      problem={problems[key]}
      onDismiss={() => forgetOfferProblem(key)}
      isExpanded={isOpen}
      onOpen={() => setIsOpen(!isOpen)}
    >
      {isOpen && <OfferDetails offer={offer} variant={variant} isUsual={isUsual} page={page} onChoose={setChosen} />}
    </RowFrame>
  );
}

function OfferDetails({ offer, variant, isUsual, page, onChoose }: { offer: Offer; variant: OfferVariant; isUsual: boolean; page: string; onChoose: (key: string) => void }) {
  const variants = offer.variants ?? [];
  return (
    <div className="pc-offer">
      <dl>
        {offerFacts(offer, variant, isUsual).map((fact) => (
          <div key={fact.title}>
            <dt>{fact.title}</dt>
            <dd className={fact.isMono ? "is-mono" : undefined}>{fact.value}</dd>
          </div>
        ))}
      </dl>
      {offerNotes(offer, isUsual).map((line) => (
        <p key={line}>{line}</p>
      ))}
      {variants.length > 1 && (
        <div className="pc-variants" role="radiogroup" aria-label="Variants">
          <MacLabel>Variants</MacLabel>
          {variants.map((one) => {
            const isOn = keyOf(one) === keyOf(variant);
            return (
              <button key={keyOf(one)} type="button" role="radio" aria-checked={isOn} onClick={() => onChoose(keyOf(one))}>
                <ChoiceMark isOn={isOn} />
                <RowText title={variantTitle(offer, one)} note={one.fit === "tight" || one.fit === "no" ? fitWords(one.fit) : undefined} strong={isOn} />
                <span className="pc-model-size">{sizeText(one.size_bytes ?? 0)}</span>
              </button>
            );
          })}
        </div>
      )}
      <Quiet tone="accent" icon="outside" onClick={() => void openExternalUrl(page)}>
        Show on huggingface.co
      </Quiet>
    </div>
  );
}
