import { api } from "../../../api/client";
import { wordsOf } from "../../../state/app";
import { Store } from "../../../state/store";
import { lengthLabel, sizeText } from "../../composer/lengths";
import { startDownload } from "./store";
import { downloadIdOf } from "./words";
import type { Download, Fit, Model, Offer, Offers, OfferVariant } from "./wire";
import { isFinished } from "./wire";

/** What huggingface.co has on offer: suggestions for this PC, or what a search found. */
interface OffersState {
  query: string;
  suggested: Offers | null;
  isLoadingSuggested: boolean;
  found: Offers | null;
  isSearching: boolean;
  /** `repo::variant` of downloads that are being asked for. */
  starting: ReadonlySet<string>;
  problems: Readonly<Record<string, string>>;
}

export const offers = new Store<OffersState>({ query: "", suggested: null, isLoadingSuggested: false, found: null, isSearching: false, starting: new Set(), problems: {} });

const SEARCH_DELAY = 400;
let asked = 0;
let timer = 0;

const failed = (error: unknown): Offers => ({ models: [], line: wordsOf(error), retryable: true });
const isWorthRetrying = (answer: Offers | null) => !answer || (!answer.models?.length && answer.retryable === true);

async function readSuggested(): Promise<void> {
  if (offers.get().isLoadingSuggested) return;
  offers.set({ isLoadingSuggested: true });
  try {
    offers.set({ suggested: (await api.getSuggestedModels()) as Offers });
  } catch (error) {
    if (!offers.get().suggested?.models?.length) offers.set({ suggested: failed(error) });
  } finally {
    offers.set({ isLoadingSuggested: false });
  }
}

export function search(query: string, atOnce = false): void {
  window.clearTimeout(timer);
  const mine = ++asked;
  const words = query.trim();
  offers.set({ query, isSearching: words !== "" });
  if (!words) {
    offers.set({ found: null });
    if (isWorthRetrying(offers.get().suggested)) void readSuggested();
    return;
  }
  timer = window.setTimeout(
    async () => {
      const found = await api.searchModels(words).then((answer) => answer as Offers, failed);
      // What was asked before a later letter is forgotten.
      if (mine === asked) offers.set({ found, isSearching: false });
    },
    atOnce ? 0 : SEARCH_DELAY
  );
}

export function openOffers(): void {
  if (offers.get().query.trim()) retryOffers();
  else void readSuggested();
}

/** Coming back to a page that was offline tries again by itself. */
export function retryOffers(): void {
  const { query, suggested, found, isSearching, isLoadingSuggested } = offers.get();
  if (query.trim() ? !isSearching && isWorthRetrying(found) : !isLoadingSuggested && isWorthRetrying(suggested)) search(query, true);
}

export const keyOf = (one: OfferVariant): string => `${one.repo}::${one.variant ?? ""}`;

export function forgetOfferProblem(key: string): void {
  offers.set((now) => {
    const { [key]: _, ...problems } = now.problems;
    return { problems };
  });
}

export async function getOffer(variant: OfferVariant): Promise<void> {
  const key = keyOf(variant);
  if (offers.get().starting.has(key)) return;
  forgetOfferProblem(key);
  offers.set((now) => ({ starting: new Set([...now.starting, key]) }));
  try {
    await startDownload(variant.repo, variant.variant || null);
  } catch (error) {
    const words = wordsOf(error);
    if (words) offers.set((now) => ({ problems: { ...now.problems, [key]: words } }));
  } finally {
    offers.set((now) => ({ starting: new Set([...now.starting].filter((one) => one !== key)) }));
  }
}

// What a row shows

const clean = (text: string | null | undefined): string => text?.trim() ?? "";

function usualVariant(offer: Offer): OfferVariant {
  const all = offer.variants ?? [];
  return (
    all.find((one) => one.repo === offer.repo && clean(one.variant) === clean(offer.variant)) ??
    (offer.variant ? all.find((one) => one.variant === offer.variant) : undefined) ??
    all.find((one) => one.repo === offer.repo) ??
    offer
  );
}

const belongs = (download: Download, variant: OfferVariant): boolean =>
  !download.helper_of && download.repo === variant.repo && (!variant.variant || !download.variant || download.variant === variant.variant);

export type OnThisPc = { model: Model; download?: Download };

/** The model or download that this variant already is here. */
function hereAs(offer: Offer, variant: OfferVariant, isUsual: boolean, rows: Model[], downloads: Download[]): OnThisPc | null {
  const active = downloads.find((one) => !isFinished(one) && (belongs(one, variant) || (isUsual && one.id === offer.download_id && !one.helper_of)));
  const coming = rows.find((row) => (active ? downloadIdOf(row) === active.id : row.state === "downloading" && row.repo === variant.repo && (isUsual || (offer.variants?.length ?? 0) <= 1)));
  if (coming?.state === "downloading") return { model: coming, download: active };
  const done = downloads.filter((one) => one.state === "done" && belongs(one, variant)).pop();
  const id = done?.model_id || (isUsual && offer.have === "yes" ? offer.model_id : null);
  const model = id && rows.find((row) => row.id === id);
  return model ? { model, download: downloads.find((one) => one.id === downloadIdOf(model)) } : null;
}

/** The chosen variant, else one that is here or on its way, else the usual one. */
export function resolve(offer: Offer, chosen: string | undefined, rows: Model[], downloads: Download[]): { variant: OfferVariant; isUsual: boolean; here: OnThisPc | null } {
  const usual = usualVariant(offer);
  const look = (variant: OfferVariant) => {
    const isUsual = keyOf(variant) === keyOf(usual);
    return { variant, isUsual, here: hereAs(offer, variant, isUsual, rows, downloads) };
  };
  const picked = offer.variants?.find((one) => keyOf(one) === chosen);
  if (picked) return look(picked);
  const all = [usual, ...(offer.variants ?? [])].map(look);
  return all.find((one) => one.here) ?? all[0];
}

export const fitWords = (fit: Fit | undefined): string => ({ yes: "Fits in memory", tight: "Fits if you close other apps", no: "Too large for your computer’s memory" })[fit ?? "yes"];

const publisherOf = (offer: Offer, variant: OfferVariant): string => (variant.repo.includes("/") ? variant.repo.split("/")[0] : clean(offer.publisher));

/** The helper says when there is no room. A smaller variant may still have some. */
export const roomLine = (offer: Offer, variant: OfferVariant, isUsual: boolean): string => (isUsual || (variant.size_bytes ?? 0) >= (offer.size_bytes ?? 0) ? clean(offer.room_line) : "");

export function offerSubtitle(offer: Offer, variant: OfferVariant, isUsual: boolean): string {
  const room = roomLine(offer, variant, isUsual);
  if (room) return room;
  if (offer.gated) return clean(offer.gated_line) || "You need an account and must accept this model’s terms on huggingface.co.";
  if (variant.fit === "no") return fitWords("no");
  if (clean(offer.note)) return variant.fit === "tight" ? fitWords("tight") : clean(offer.note);
  return [variant.fit === "tight" && fitWords("tight"), publisherOf(offer, variant)].filter(Boolean).join(", ");
}

export function pageOf(offer: Offer, variant: OfferVariant): string {
  const own = variant.repo === offer.repo ? clean(offer.page) : "";
  return /^https?:\/\/[^/]/i.test(own) ? own : `https://huggingface.co/${variant.repo}`;
}

const ENGINES: Record<string, string> = { mlx: "MLX", llama: "GGUF" };

export function offerFacts(offer: Offer, variant: OfferVariant, isUsual: boolean): Array<{ title: string; value: string; isMono?: boolean }> {
  const format = [ENGINES[clean(offer.engine).toLowerCase()], clean(variant.quant_format)].filter(Boolean).join(", ");
  const facts = [
    { title: "Publisher", value: publisherOf(offer, variant) },
    { title: "Format", value: format },
    { title: "Memory", value: fitWords(variant.fit) },
    { title: "Longest conversation", value: isUsual && offer.context_auto ? lengthLabel(offer.context_auto) : "", isMono: true },
  ];
  return facts.filter((fact) => fact.value);
}

export function offerNotes(offer: Offer, isUsual: boolean): string[] {
  const helper = sizeText(offer.helper_bytes ?? 0);
  return [
    clean(offer.licence_line) || (clean(offer.licence) && `Model license, ${clean(offer.licence)}`),
    // The helper works this out for the usual variant only.
    isUsual ? clean(offer.helper_line) || (helper && `Includes a helper model (${helper}) for faster replies`) : "",
  ].filter((line): line is string => !!line);
}

export function variantTitle(offer: Offer, variant: OfferVariant): string {
  const isOnly = (pick: (one: OfferVariant) => string) => pick(variant) !== "" && offer.variants!.filter((one) => pick(one).toLowerCase() === pick(variant).toLowerCase()).length === 1;
  const quant = (one: OfferVariant) => clean(one.quant_format);
  const name = (one: OfferVariant) => clean(one.variant);
  if (isOnly(quant)) return quant(variant);
  if (isOnly(name)) return name(variant);
  return [variant.repo.split("/").pop(), quant(variant)].filter(Boolean).join(", ");
}
