import type { LineChange } from "./lines";

/** Edits of one text at once, and the way back, as `TextChanges.swift` keeps them. */
export interface TextRange {
  at: number;
  length: number;
}

export interface TextChange extends TextRange {
  text: string;
}

export type TextChanges = TextChange[];

const endOf = (range: TextRange) => range.at + range.length;

/** In order from the top, with pieces that touch as one. */
export function textChanges(changes: TextChange[]): TextChanges {
  const all: TextChange[] = [];
  for (const change of changes) {
    if (!change.length && !change.text) continue;
    const last = all.at(-1);
    if (last && endOf(last) === change.at) all[all.length - 1] = { at: last.at, length: last.length + change.length, text: last.text + change.text };
    else all.push(change);
  }
  return all;
}

export function applied(changes: TextChanges, text: string): string {
  const parts: string[] = [];
  let at = 0;
  for (const change of changes) {
    parts.push(text.slice(at, change.at), change.text);
    at = endOf(change);
  }
  return parts.join("") + text.slice(at);
}

/** Changes of whole lines as changes of letters. `starts` are the places where the lines of `text` begin. */
export function fromLines(changes: LineChange[], text: string, starts: number[]): TextChanges {
  return textChanges(
    changes.map(({ line, count, lines }) => {
      const first = Math.min(Math.max(line - 1, 0), starts.length);
      const last = Math.min(first + count, starts.length);
      const from = first < starts.length ? starts[first] : text.length;
      const to = last < starts.length ? starts[last] : text.length;
      if (last < starts.length) return { at: from, length: to - from, text: lines.map((one) => `${one}\n`).join("") };
      // The last line has no break of its own, so the one above it goes or comes.
      if (first === 0) return { at: 0, length: text.length, text: lines.join("\n") };
      const above = first < starts.length ? from - 1 : text.length;
      return { at: above, length: text.length - above, text: lines.map((one) => `\n${one}`).join("") };
    })
  );
}

/** The one edit that lies between two texts. */
export function differenceOf(old: string, now: string): TextChange | null {
  if (old === now) return null;
  let start = 0;
  const least = Math.min(old.length, now.length);
  while (start < least && old.charCodeAt(start) === now.charCodeAt(start)) start += 1;
  let end = 0;
  while (end < least - start && old.charCodeAt(old.length - 1 - end) === now.charCodeAt(now.length - 1 - end)) end += 1;
  return { at: start, length: old.length - end - start, text: now.slice(start, now.length - end) };
}

function inverted(changes: TextChanges, old: string): TextChanges {
  let shift = 0;
  return textChanges(
    changes.map((change) => {
      const back = { at: change.at + shift, length: change.text.length, text: old.slice(change.at, endOf(change)) };
      shift += change.text.length - change.length;
      return back;
    })
  );
}

/** Where a place is after the changes. */
export function moved(changes: TextChanges, place: number, isEnd?: boolean): number {
  let shift = 0;
  for (const change of changes) {
    const end = endOf(change);
    if (place < change.at) break;
    if (place === change.at && (end > change.at || (isEnd ?? !change.text.endsWith("\n")))) break;
    if (place < end) return change.at + shift + Math.min(place - change.at, change.text.length);
    shift += change.text.length - change.length;
  }
  return place + shift;
}

export function movedRange(changes: TextChanges, range: TextRange): TextRange {
  if (!range.length) return { at: moved(changes, range.at), length: 0 };
  const at = moved(changes, range.at, false);
  return { at, length: Math.max(0, moved(changes, endOf(range), true) - at) };
}

/** The same changes in a text that others have changed meanwhile. */
function after(changes: TextChanges, others: TextChanges, isFirst: boolean): TextChanges {
  return textChanges(
    changes.flatMap((change) => {
      const left = leaves(others, change);
      if (left.length) return left.map((piece, index) => ({ ...piece, text: index === 0 ? change.text : "" }));
      return change.text ? [{ at: landing(others, change, isFirst), length: 0, text: change.text }] : [];
    })
  );
}

/** What is left of a range after others took letters out of it. */
function leaves(others: TextChanges, range: TextRange): TextRange[] {
  if (!range.length) return [];
  const left: TextRange[] = [];
  const add = (from: number, to: number) => {
    const last = left.at(-1);
    if (last && endOf(last) === from) last.length += to - from;
    else left.push({ at: from, length: to - from });
  };
  let [at, shift] = [range.at, 0];
  for (const change of others) {
    if (change.at >= endOf(range)) break;
    if (change.at > at) add(at + shift, change.at + shift);
    at = Math.max(at, endOf(change));
    shift += change.text.length - change.length;
  }
  if (at < endOf(range)) add(at + shift, endOf(range) + shift);
  return left;
}

function landing(others: TextChanges, range: TextRange, isFirst: boolean): number {
  let shift = 0;
  for (const change of others) {
    const end = endOf(change);
    if (range.at < change.at) break;
    if (range.at === change.at && range.length === change.length) {
      // Both say something about the very same place. One has to be first.
      if (isFirst) break;
      return change.at + shift + change.text.length;
    }
    if (range.at === change.at && end > change.at) break;
    if (range.at < end) return change.at + shift + change.text.length;
    shift += change.text.length - change.length;
  }
  return range.at + shift;
}

interface Entry {
  back: TextChanges;
  selection: TextRange;
}

export type EditKind = "typing" | "deleting" | "composing" | "other";

const MOST_STEPS = 1000;
const MOST_LETTERS = 8_000_000;
const PAUSE = 2000;

/** What can be taken back. Letters typed in a row are one step, and what others write is no step at all. */
export class EditHistory {
  private undo: Entry[] = [];
  private redo: Entry[] = [];
  private last: { kind: EditKind; at: number } | null = null;

  add(change: TextChange, old: string, selection: TextRange, kind: EditKind): void {
    if (!change.length && !change.text) return;
    const now = performance.now();
    this.redo = [];
    const entry = this.undo.at(-1);
    if (this.last && entry?.back.length === 1 && this.goesOn(kind, change, old, entry.back[0], now)) {
      const joined = join(entry.back[0], change, old);
      const isNothing = !joined.length && !joined.text;
      if (isNothing) this.undo.pop();
      else entry.back = [joined];
      this.last = isNothing ? null : { kind, at: now };
      return;
    }
    this.undo.push({ back: textChanges([{ at: change.at, length: change.text.length, text: old }]), selection });
    this.last = { kind, at: now };
    this.trim();
  }

  pauseHere(): void {
    this.last = null;
  }

  private goesOn(kind: EditKind, change: TextChange, old: string, step: TextChange, now: number): boolean {
    const touches = change.at <= endOf(step) && endOf(change) >= step.at;
    if (!touches || this.last!.kind !== kind) return false;
    if (kind === "composing") return true;
    if (kind === "other" || now - this.last!.at >= PAUSE) return false;
    if (kind === "deleting") return !change.text && !old.includes("\n") && !step.length;
    return !old && !change.text.includes("\n") && change.at === endOf(step);
  }

  /** Takes one step back or forth in `text`. */
  step(isUndo: boolean, text: string): Entry | null {
    this.last = null;
    const entry = (isUndo ? this.undo : this.redo).pop();
    if (!entry) return null;
    (isUndo ? this.redo : this.undo).push({ back: inverted(entry.back, text), selection: entry.selection });
    return entry;
  }

  /** Others changed the text, so each step moves with it. */
  outside(changes: TextChanges): void {
    this.last = null;
    this.undo = follow(this.undo, changes);
    this.redo = follow(this.redo, changes);
  }

  private trim(): void {
    if (this.undo.length > MOST_STEPS) this.undo.splice(0, this.undo.length - MOST_STEPS);
    let letters = 0;
    for (let index = this.undo.length - 1; index >= 0; index -= 1) {
      letters += this.undo[index].back.reduce((sum, one) => sum + one.text.length, 0);
      if (letters > MOST_LETTERS) return void this.undo.splice(0, index + 1);
    }
  }
}

function join(step: TextChange, change: TextChange, old: string): TextChange {
  const head = old.slice(0, Math.max(0, Math.min(step.at - change.at, old.length)));
  const tail = old.slice(Math.min(Math.max(0, endOf(step) - change.at), old.length));
  const at = Math.min(step.at, change.at);
  const end = Math.max(endOf(step), endOf(change)) + change.text.length - change.length;
  return { at, length: end - at, text: head + step.text + tail };
}

function follow(entries: Entry[], changes: TextChanges): Entry[] {
  let outside = changes;
  const result: Entry[] = [];
  for (const entry of [...entries].reverse()) {
    const back = after(entry.back, outside, true);
    outside = after(outside, entry.back, false);
    if (back.length) result.push({ back, selection: movedRange(outside, entry.selection) });
  }
  return result.reverse();
}
