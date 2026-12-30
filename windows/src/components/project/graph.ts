import { number, parseTime, shortTime } from "../../model/words";
import type { Commit, Picture, Piece } from "./model";

/** Which pieces of work are drawn beside the main branch, and how. From `ProjectGraph.swift`. */
export type Tone = "active" | "quiet" | "accent" | "ink" | "bad";
type Node = "recent" | "landed" | "unclear" | "lost" | { ring: Tone; hasDot: boolean };
export type Group = "lost" | "open" | "landed" | "cleanUp";
type Unfolded = Readonly<Record<Group, boolean>>;

export const FOLDED: Unfolded = { lost: false, open: false, landed: false, cleanUp: false };

export interface GraphRow {
  piece: Piece;
  node: Node;
  arm: { tone: Tone; isDashed: boolean } | null;
  above: Tone;
  below: Tone | null;
  clash: { text: string; isMain: boolean } | null;
  time: string | null;
  label: string;
}

export interface Fold {
  group: Group;
  title: string;
  above: Tone;
  below: Tone | null;
}

type GraphEntry = GraphRow | Fold;

export interface Graph {
  target: string;
  count: number;
  hasFilter: boolean;
  entries: GraphEntry[];
  /** Merges that are too old to be listed. */
  more: string | null;
  cleanUp: Piece[];
  cleanUpFold: string | null;
}

const FILTER_FROM = 12;
const LIMITS: Record<Group, { from: number; shown: number }> = {
  lost: { from: 20, shown: 20 },
  open: { from: 15, shown: 10 },
  landed: { from: 5, shown: 5 },
  cleanUp: { from: 5, shown: 5 },
};
const DAY = 86_400_000;

function matches(piece: Piece, words: string): boolean {
  const { title, note, branch, folder, clash, mainClash } = piece;
  return [title, note, branch, folder, clash?.title, ...(clash?.files ?? []), ...mainClash].some((one) => one?.toLowerCase().includes(words));
}

function isRecent(piece: Piece, last: Commit | null, now: Date): boolean {
  if (last && piece.tip && piece.tip === last.id) return true;
  const at = parseTime(piece.landedAt)?.getTime();
  if (at === undefined) return false;
  return (last !== null && !piece.tip && at === parseTime(last.at)?.getTime()) || now.getTime() - at <= DAY;
}

const stageWords = (piece: Piece, target: string) =>
  ({ lost: "missing lines", committed: "committed", working: "working", unclear: `unclear in ${target}`, landed: `in ${target}` })[piece.stage];

function drawn(piece: Piece, target: string, last: Commit | null, now: Date): Pick<GraphRow, "node" | "arm" | "clash"> {
  if (piece.stage === "landed") return { node: isRecent(piece, last, now) ? "recent" : "landed", arm: null, clash: null };
  if (piece.stage === "unclear") return { node: "unclear", arm: null, clash: null };
  if (piece.stage === "lost") return { node: "lost", arm: { tone: "bad", isDashed: false }, clash: null };
  if (piece.mainClash.length > 0) {
    const text = `Clashes with ${target}: ${piece.mainClash.join(", ")}`;
    return { node: { ring: "bad", hasDot: false }, arm: { tone: "bad", isDashed: false }, clash: { text, isMain: true } };
  }
  if (piece.clash) {
    const { title, files } = piece.clash;
    const text = `Clashes with ${title}${files.length ? `: ${files.join(", ")}` : ""}`;
    return { node: { ring: "ink", hasDot: true }, arm: { tone: "ink", isDashed: true }, clash: { text, isMain: false } };
  }
  const tone = piece.stage === "committed" ? "accent" : "ink";
  return { node: { ring: tone, hasDot: false }, arm: { tone, isDashed: false }, clash: null };
}

export function graphOf(picture: Picture, filter: string, unfolded: Unfolded, now = new Date()): Graph {
  const target = picture.target ?? "main";
  const groups: Record<Group, Piece[]> = { lost: [], open: [], landed: [], cleanUp: [] };
  for (const piece of picture.pieces) {
    // A copy that has just landed stays on the line and is also among what can go.
    if (piece.liesAround && piece.stage !== "lost") groups.cleanUp.push(piece);
    if (piece.stage === "lost" || piece.stage === "landed") groups[piece.stage].push(piece);
    else if (!piece.liesAround) groups.open.push(piece);
  }
  const count = groups.lost.length + groups.open.length + groups.landed.length;
  const hasFilter = count > FILTER_FROM;
  const words = hasFilter ? filter.trim().toLowerCase() : "";
  const more = picture.moreLanded > 0 && !words ? `${number(picture.moreLanded)} older in ${target}` : null;

  const parts = (["lost", "open", "landed"] as const).map((group) => {
    const pieces = words ? groups[group].filter((one) => matches(one, words)) : groups[group];
    const folds = !words && pieces.length > LIMITS[group].from;
    return { group, pieces, folds, shown: folds && !unfolded[group] ? pieces.slice(0, LIMITS[group].shown) : pieces };
  });

  const entries: GraphEntry[] = [];
  let line: Tone = "active";
  for (const { group, pieces, folds, shown } of parts) {
    for (const piece of shown) {
      const above = line;
      if (group === "landed") line = "quiet";
      const time = piece.stage === "landed" ? shortTime(piece.landedAt, now) || null : null;
      const look = drawn(piece, target, picture.lastMerge, now);
      const label = [`${piece.title}, ${stageWords(piece, target)}`, piece.note, look.clash?.text, time].filter(Boolean).join(", ");
      entries.push({ piece, ...look, above, below: line, time, label });
    }
    if (folds) entries.push({ group, title: unfolded[group] ? "Show fewer" : `Show all ${number(pieces.length)}`, above: line, below: line });
  }
  if (!more && entries.length > 0) entries[entries.length - 1].below = null;

  const cleanUpFolds = groups.cleanUp.length > LIMITS.cleanUp.from;
  return {
    target,
    count,
    hasFilter,
    entries,
    more,
    cleanUp: cleanUpFolds && !unfolded.cleanUp ? groups.cleanUp.slice(0, LIMITS.cleanUp.shown) : groups.cleanUp,
    cleanUpFold: cleanUpFolds ? (unfolded.cleanUp ? "Show fewer" : `Show all ${number(groups.cleanUp.length)}`) : null,
  };
}
