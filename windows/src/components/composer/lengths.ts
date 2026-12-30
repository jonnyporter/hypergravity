import { number } from "../../model/words";
import type { ModelInfo } from "../../types/hypergravity";

/** How much a model on this PC can keep in mind: bounds, stops and memory, as `ContextScale` on the Mac. */
export interface LengthScale {
  /** What the model was made for. */
  most: number | null;
  /** What this PC has room for. */
  possible: number | null;
  /** What the model gets by itself. */
  automatic: number | null;
  memory: Array<{ tokens: number; bytes: number }>;
}

const START = 8192;
const KILO = 1024;
const MEGA = 1_048_576;
const GIGA = 1_073_741_824;
const known = (value: number | null | undefined) => (value && value > 0 ? value : null);

export const scaleOf = (model: ModelInfo | undefined): LengthScale => ({
  most: known(model?.context_max),
  possible: known(model?.context_possible),
  automatic: known(model?.context_auto),
  memory: model?.context_memory ?? [],
});

export const endOf = (scale: LengthScale): number => scale.most ?? MEGA;
const ceilingOf = (scale: LengthScale) => Math.min(scale.possible ?? Infinity, endOf(scale));
export const isCapped = (scale: LengthScale): boolean => scale.possible !== null && scale.possible < endOf(scale);
export const fits = (scale: LengthScale, tokens: number): boolean => tokens <= ceilingOf(scale);

/** The last five doublings from 8K below the end, and the end itself. */
export function quickLengths(scale: LengthScale): number[] {
  const all: number[] = [];
  for (let value = START; value < endOf(scale); value *= 2) all.push(value);
  return [...all.slice(-5), endOf(scale)];
}

/** Four even steps in each doubling from 8K, up to what is possible. */
function stopsOf(scale: LengthScale): number[] {
  const most = ceilingOf(scale);
  const all: number[] = [];
  for (let base = START; base < most; base *= 2) for (let step = 0; step < 4; step += 1) all.push(base + (step * base) / 4);
  return [...all.filter((one) => one < most), most];
}

/** 0...1 along the slider. */
export function placeOf(scale: LengthScale, tokens: number): number {
  const value = tokens || scale.automatic || 0;
  const end = endOf(scale);
  if (end <= START || value <= START) return 0;
  return value >= end ? 1 : Math.log2(value / START) / Math.log2(end / START);
}

export function lengthAt(scale: LengthScale, place: number): number {
  const away = (one: number) => Math.abs(placeOf(scale, one) - place);
  return stopsOf(scale).reduce((best, one) => (away(one) < away(best) ? one : best));
}

export const settled = (scale: LengthScale, tokens: number): number => (tokens ? Math.min(Math.max(tokens, KILO), ceilingOf(scale)) : 0);

export function steppedLength(scale: LengthScale, now: number, step: 1 | -1): number {
  const stops = stopsOf(scale);
  const base = now || scale.automatic || stops[0];
  if (step > 0) return stops.find((one) => one > base) ?? now;
  if (base > stops[stops.length - 1]) return stops[Math.max(stops.length - 2, 0)];
  return [...stops].reverse().find((one) => one < base) ?? now;
}

export function lengthLabel(tokens: number): string {
  if (tokens > 0 && tokens % MEGA === 0) return `${tokens / MEGA}M`;
  return tokens > 0 && tokens % KILO === 0 ? `${tokens / KILO}K` : number(tokens);
}

export const lengthWords = (scale: LengthScale, tokens: number): string =>
  tokens > 0 ? lengthLabel(tokens) : ["Automatic", ...(scale.automatic ? [lengthLabel(scale.automatic)] : [])].join(", ");

/** "128K", "1.5m", "32,768" or "32 768 tokens". Null for anything else. */
export function readLength(text: string): number | null {
  const match = /^([\d.,'’\s]+)([km]?)$/i.exec(text.trim().replace(/\s+tokens?$/i, ""));
  if (!match) return null;
  const times = match[2] ? (match[2].toLowerCase() === "k" ? KILO : MEGA) : 1;
  let digits = match[1].trim();
  const isGrouped = /^[1-9]\d{0,2}([.,'’\s]\d{3})+$/.test(digits) && (times === 1 || /['’\s]|[.,].*[.,]/.test(digits));
  digits = isGrouped ? digits.replace(/\D/g, "") : digits.replace(",", ".");
  if (!/^\d+(\.\d+)?$/.test(digits) || (times === 1 && digits.includes("."))) return null;
  const value = Math.round(Number(digits) * times);
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

/** The size in memory once a conversation of this length is full, between what the helper has measured. */
export function memoryWhenFull(scale: LengthScale, tokens: number): string | null {
  const target = tokens || scale.automatic;
  const points = [...scale.memory].filter((one) => one.tokens > 0).sort((a, b) => a.tokens - b.tokens);
  if (!target || !points.length) return null;
  const high = points.find((one) => one.tokens >= target) ?? points[points.length - 1];
  const low = [...points].reverse().find((one) => one.tokens <= target) ?? points[0];
  const share = high.tokens === low.tokens ? 0 : (target - low.tokens) / (high.tokens - low.tokens);
  return gigabytes((low.bytes + (high.bytes - low.bytes) * share) / GIGA);
}

export function gigabytes(value: number): string {
  const most = Math.max(0, value);
  return `${most.toLocaleString("en-US", { maximumFractionDigits: most < 99.95 ? 1 : 0 })} GB`;
}

/** The memory that somebody bought. Windows takes a little for its devices and reports 63.9 of 64 GB. */
export const allMemory = (value: number): string => gigabytes(value > 6 && Math.ceil(value) - value < 0.25 ? Math.ceil(value) : value);

export const sizeText = (bytes: number): string | null => (bytes > 0 ? gigabytes(bytes / GIGA) : null);
