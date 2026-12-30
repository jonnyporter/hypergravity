import type { FileSpot } from "../../state/window";

/** What the helper finds in the files of a project: names, and lines with words in them. */

export interface FoundFile {
  path: string;
  /** The letters that matched. */
  at: number[];
  isChanged: boolean;
}

export interface FoundLine {
  path: string;
  line: number;
  text: string;
  /** Where the letters that matched start and end. */
  from: number;
  to: number;
}

export interface Found<Item> {
  items: Item[];
  hasMore: boolean;
}

export interface WordSearch {
  words: string;
  matchesCase: boolean;
  isWhole: boolean;
  isPattern: boolean;
}

type Raw = Record<string, unknown>;
const all = (value: unknown): Raw[] => (Array.isArray(value) ? (value as Raw[]) : []);
const numbers = (value: unknown): number[] => (Array.isArray(value) ? value.filter((one): one is number => typeof one === "number") : []);

export const readFiles = (reply: Raw): Found<FoundFile> => ({
  items: all(reply.files).map((file) => ({ path: String(file.path), at: numbers(file.at), isChanged: file.is_changed === true })),
  hasMore: reply.more === true,
});

export const readLines = (reply: Raw): Found<FoundLine> => ({
  items: all(reply.places).map((place) => {
    const text = String(place.text ?? "");
    const [start = 0, length = 0] = numbers(place.at);
    const from = Math.min(Math.max(start, 0), text.length);
    return { path: String(place.path), line: Number(place.line), text, from, to: Math.min(from + Math.max(length, 0), text.length) };
  }),
  hasMore: reply.more === true,
});

export const spotOf = (line: FoundLine): FileSpot => ({ path: line.path, line: line.line, word: line.text.slice(line.from, line.to) });

export function parts(path: string): { folder: string; name: string } {
  const cut = path.lastIndexOf("/");
  return { folder: path.slice(0, Math.max(cut, 0)), name: path.slice(cut + 1) };
}

/** The text in pieces that matched and pieces that did not. Letters of several characters stay whole. */
export function pieces(text: string, at: number[]): Array<{ text: string; isFound: boolean }> {
  const places = new Set(at);
  const found: Array<{ text: string; isFound: boolean }> = [];
  for (const { segment, index } of new Intl.Segmenter("en", { granularity: "grapheme" }).segment(text)) {
    const isFound = Array.from(segment, (_, step) => index + step).some((place) => places.has(place));
    const last = found[found.length - 1];
    if (last?.isFound === isFound) last.text += segment;
    else found.push({ text: segment, isFound });
  }
  return found;
}

/** The line without its indent. What was found is in sight, also far to the right. */
export function shownLine({ text, from, to }: FoundLine): { before: string; match: string; after: string } {
  const indent = Math.min(text.length - text.trimStart().length, from);
  const isCut = from - indent > 60;
  const start = isCut ? from - 30 : indent;
  return { before: `${isCut ? "…" : ""}${text.slice(start, from)}`, match: text.slice(from, to), after: text.slice(to) };
}
