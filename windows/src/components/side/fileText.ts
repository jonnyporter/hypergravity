import { AT_START, languageOf, readLine, runsOf, type CodeEnd, type CodeLanguage, type CodeRun } from "./codeColors";
import type { LineChange } from "./lines";
import { changesBetween } from "./lines";
import { applied, differenceOf, EditHistory, fromLines, type EditKind, type TextChange, type TextChanges, type TextRange } from "./textChanges";

/** The text of an open file with its marks, its colors and its own way back, as `FileText.swift` holds it. */
export type LineState = "same" | "new" | "changed";

export interface LineMark {
  line: number;
  count: number;
  kind: "new" | "changed" | "gone";
}

/** Where to go in a file: a line, or a word in it. */
export interface FileTarget {
  line?: number;
  word?: string;
  column?: number;
  length?: number;
}

type Writer = "person" | "others" | "history";
type Listener = (changes: TextChanges | null, selection?: TextRange) => void;

function startsOf(text: string): number[] {
  const starts = [0];
  for (let at = text.indexOf("\n"); at >= 0; at = text.indexOf("\n", at + 1)) starts.push(at + 1);
  return starts;
}

const areSame = (a: CodeEnd | undefined, b: CodeEnd) => a !== undefined && a.length === b.length && a.every((one, index) => one.kind === b[index].kind && one.n === b[index].n);

export class FileText {
  starts: number[];
  states: LineState[];
  /** Lines were taken out above these. */
  gaps = new Set<number>();
  isComposing = false;
  onEdit: () => void = () => {};
  private history = new EditHistory();
  private readonly language: CodeLanguage | undefined;
  /** How each line ended, as far as somebody looked. */
  private ends: CodeEnd[] = [];
  private readonly listeners = new Set<Listener>();
  private waiting: Array<() => void> = [];
  private readonly spaces: number;

  constructor(public text: string, path: string) {
    this.language = languageOf(path);
    this.starts = startsOf(text);
    this.states = this.starts.map(() => "same");
    this.spaces = this.indentOf();
  }

  subscribe = (listener: Listener): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  private tell(changes: TextChanges | null, selection?: TextRange): void {
    this.listeners.forEach((listener) => listener(changes, selection));
  }

  // Lines

  get count(): number {
    return this.starts.length;
  }

  lineAt(place: number): number {
    let [low, high] = [0, this.starts.length - 1];
    while (low < high) {
      const middle = (low + high + 1) >> 1;
      if (this.starts[middle] <= place) low = middle;
      else high = middle - 1;
    }
    return low;
  }

  endOf(line: number): number {
    return line + 1 < this.starts.length ? this.starts[line + 1] - 1 : this.text.length;
  }

  line(index: number): string {
    return this.text.slice(this.starts[index], this.endOf(index));
  }

  /** How many letters the longest line has, as far as that matters. */
  columns(most = Infinity): number {
    let longest = 0;
    for (let line = 0; line < this.count && longest < most; line += 1) longest = Math.max(longest, this.endOf(line) - this.starts[line]);
    return Math.min(longest, most);
  }

  runs(line: number): CodeRun[] {
    const text = this.line(line);
    if (!this.language) return [{ text }];
    while (this.ends.length < line) this.ends.push(readLine(this.language, this.line(this.ends.length), this.ends.at(-1) ?? AT_START).end);
    const read = readLine(this.language, text, line > 0 ? this.ends[line - 1] : AT_START);
    this.ends[line] = read.end;
    return runsOf(text, read.pieces);
  }

  // Edits

  /** What the person wrote. `before` is what was selected until then. */
  type(now: string, before: TextRange): void {
    const change = differenceOf(this.text, now);
    if (!change) return;
    const old = this.text.slice(change.at, change.at + change.length);
    this.history.add(change, old, before, this.isComposing ? "composing" : kindOf(old, change.text));
    this.write([change], "person");
    this.tell(null);
    this.onEdit();
  }

  /** What others wrote, with the changes of the person left as they are. */
  take(changes: LineChange[]): void {
    const pieces = fromLines(changes, this.text, this.starts);
    if (!pieces.length) return;
    this.history.outside(pieces);
    this.write(pieces, "others");
    this.tell(pieces);
  }

  /** Another text as one step that can be taken back. */
  replaceAll(lines: string[]): void {
    const pieces = fromLines(changesBetween(this.text.split("\n"), lines), this.text, this.starts);
    if (!pieces.length) return;
    const step = differenceOf(this.text, applied(pieces, this.text));
    if (step) this.history.add(step, this.text.slice(step.at, step.at + step.length), { at: pieces[0].at, length: 0 }, "other");
    this.write(pieces, "person");
    this.tell(pieces);
  }

  step(isUndo: boolean): void {
    if (this.isComposing) return;
    const entry = this.history.step(isUndo, this.text);
    if (!entry) return;
    const last = entry.back.at(-1)!;
    const growth = entry.back.slice(0, -1).reduce((sum, one) => sum + one.text.length - one.length, 0);
    this.write(entry.back, "history");
    const end = { at: last.at + growth + last.text.length, length: 0 };
    this.tell(entry.back, isUndo && entry.selection.at + entry.selection.length <= this.text.length ? entry.selection : end);
    this.onEdit();
  }

  private write(changes: TextChanges, writer: Writer): void {
    for (const change of [...changes].reverse()) this.writeOne(change, writer);
  }

  private writeOne({ at, length, text }: TextChange, writer: Writer): void {
    const [first, last] = [this.lineAt(at), this.lineAt(at + length)];
    const startsAtStart = at === this.starts[first];
    const endsAtStart = at + length === this.starts[last];
    const isLast = endsAtStart && (text ? text.endsWith("\n") : startsAtStart);
    const isFirst = at === this.endOf(first) && (!text || text.startsWith("\n"));
    const kept = { first: isFirst && !(isLast && !text), last: isLast && !(isFirst && text) };

    this.text = this.text.slice(0, at) + text + this.text.slice(at + length);
    const added = startsOf(text).slice(1).map((start) => start + at);
    const growth = text.length - length;
    const below = this.starts.slice(last + 1);
    this.starts = [...this.starts.slice(0, first + 1), ...added, ...(growth ? below.map((start) => start + growth) : below)];
    this.followMarks(first, last + 1, added.length + 1, writer, kept);
    this.followColors(first, last + 1, added.length + 1);
  }

  private followMarks(from: number, to: number, count: number, writer: Writer, kept: { first: boolean; last: boolean }): void {
    const [first, last] = [this.states[from], this.states[to - 1]];
    const growth = count - (to - from);
    const now = new Array<LineState>(count).fill(writer === "others" ? first : "new");
    now[0] = kept.first ? first : kept.last ? (count === 1 ? last : "new") : first === "new" ? "new" : "changed";
    if (count > 1 && kept.last) now[count - 1] = last;
    this.states = [...this.states.slice(0, from), ...now, ...this.states.slice(to)];
    if (this.gaps.size && growth) this.gaps = new Set([...this.gaps].map((gap) => (gap >= to ? gap + growth : Math.min(gap, from + count - 1))));
    if (growth < 0 && count === 1 && writer !== "others") this.gaps.add(kept.last ? from : from + 1);
  }

  /** Reads the lines again that are new, and the ones below only as long as something is different for them. */
  private followColors(from: number, to: number, count: number): void {
    if (!this.language || this.ends.length <= from) return;
    if (this.ends.length < to) return void (this.ends.length = from);
    const below = this.ends.slice(to - 1);
    this.ends.length = from;
    for (let line = from; line < from + count + below.length - 1; line += 1) {
      const { end } = readLine(this.language, this.line(line), this.ends.at(-1) ?? AT_START);
      this.ends.push(end);
      const known = line - (from + count - 1);
      if (known >= 0 && areSame(below[known], end)) return void this.ends.push(...below.slice(known + 1));
    }
  }

  // A word that is being composed

  composing(isOn: boolean): void {
    if (isOn === this.isComposing) return;
    this.isComposing = isOn;
    this.history.pauseHere();
    if (isOn) return;
    const all = this.waiting;
    this.waiting = [];
    all.forEach((go) => go());
  }

  written(): Promise<void> {
    return this.isComposing ? new Promise((done) => this.waiting.push(done)) : Promise.resolve();
  }

  // Marks

  setMarks(marks: LineMark[]): void {
    const states = this.starts.map((): LineState => "same");
    const gaps = new Set<number>();
    for (const { line, count, kind } of marks) {
      const first = Math.min(Math.max(line - 1, 0), states.length);
      if (kind === "gone") gaps.add(first);
      else states.fill(kind, first, Math.min(first + Math.max(count, 0), states.length));
    }
    this.states = states;
    this.gaps = gaps;
    this.tell(null);
  }

  // Tabs or spaces

  private indentOf(): number {
    let [tabs, last] = [0, 0];
    const steps = new Array<number>(9).fill(0);
    for (let line = 0; line < Math.min(this.count, 2000); line += 1) {
      const text = this.line(line);
      const width = text.length - text.trimStart().length;
      if (!text.trim()) continue;
      if (text[0] === "\t") {
        tabs += 1;
        continue;
      }
      // Half a step or less are the lines of a comment.
      const step = Math.abs(width - last);
      if (step > 1 && step <= 8) steps[step] += 1;
      last = width;
    }
    const spaces = steps.reduce((sum, one) => sum + one, 0);
    if (tabs || spaces) return tabs >= spaces ? 0 : steps.indexOf(Math.max(...steps));
    const name = this.language?.name ?? "";
    if (["go", "make", "gd"].includes(name)) return 0;
    return ["js", "json", "yaml", "html", "css", "rb", "md", "docker", "hcl", "lua"].includes(name) ? 2 : 4;
  }

  /** What Tab writes at this place. */
  tab(at: number): string {
    return this.spaces ? " ".repeat(this.spaces - ((at - this.starts[this.lineAt(at)]) % this.spaces)) : "\t";
  }

  newLine(at: number): string {
    const start = this.starts[this.lineAt(at)];
    return `\n${this.text.slice(start, at).match(/^[ \t]*/)![0]}`;
  }

  /** The spaces that Backspace takes at once, or null where it takes one letter. */
  stepBack(at: number): number | null {
    const column = at - this.starts[this.lineAt(at)];
    if (this.spaces < 2 || column < 2 || /[^ ]/.test(this.text.slice(at - column, at))) return null;
    const count = ((column - 1) % this.spaces) + 1;
    return count > 1 ? count : null;
  }

  /** The selected lines one step in or out, with what is selected then. Tab in one line writes a tab, which is null here. */
  indentLines(selection: TextRange, isBack: boolean): { text: string; selection: TextRange } | null {
    const end = selection.at + selection.length;
    const first = this.lineAt(selection.at);
    let last = this.lineAt(end);
    if (selection.length > 0 && last > first && this.starts[last] === end) last -= 1;
    if (!isBack && first === last) return null;
    let [from, to] = [selection.at, end];
    const changes: TextChange[] = [];
    let shift = 0;
    for (let line = first; line <= last; line += 1) {
      const start = this.starts[line];
      const text = this.line(line);
      if (isBack) {
        const count = text[0] === "\t" ? 1 : text.match(/^ */)![0].slice(0, this.spaces || 4).length;
        if (!count) continue;
        changes.push({ at: start, length: count, text: "" });
        if (line === first) from = Math.max(start, from - count);
        shift -= Math.min(count, Math.max(0, end - start));
      } else if (text) {
        const add = this.spaces ? " ".repeat(this.spaces) : "\t";
        changes.push({ at: start, length: 0, text: add });
        if (line === first && start < selection.at) from += add.length;
        shift += add.length;
      }
    }
    to = Math.max(from, end + shift);
    return { text: applied(changes, this.text), selection: { at: from, length: selection.length ? to - from : 0 } };
  }

  // Finding

  rangeOf({ line, word, column = 1, length = 0 }: FileTarget): TextRange {
    if (line === undefined && word) {
      const at = this.text.indexOf(word);
      if (at >= 0) return { at, length: word.length };
    }
    const index = Math.min(Math.max((line ?? 1) - 1, 0), this.count - 1);
    const [start, text] = [this.starts[index], this.line(index)];
    const found = word ? text.indexOf(word) : -1;
    if (found >= 0) return { at: start + found, length: word!.length };
    if (length > 0 || column > 1) {
      const at = Math.min(Math.max(column - 1, 0), text.length);
      return { at: start + at, length: Math.min(length, text.length - at) };
    }
    const spaces = text.length - text.trimStart().length;
    return { at: start + spaces, length: text.length - spaces };
  }
}

function kindOf(old: string, now: string): EditKind {
  if (!now) return old.length === 1 ? "deleting" : "other";
  const typed = now.startsWith("\n") ? now.slice(1) : now;
  return typed.length <= 1 || /^[ \t]*$/.test(typed) ? "typing" : "other";
}

const UNSEEN = /[\0-\x08\x0b-\x1f\x7f-\xa0\xad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180e\u2000-\u200b\u200e\u200f\u2028-\u202f\u205f-\u206f\u3000\u3164\ufeff\uffa0\ufff9-\ufffb]|(?<![\u0600-\u1fff\u2070-\uffff])[\u200c\u200d]/u;

/** Letters that nobody sees, which can hide something. Each comes alone. */
export const splitUnseen = (text: string): Array<{ text: string; isUnseen: boolean }> =>
  UNSEEN.test(text) ? text.split(new RegExp(`(${UNSEEN.source})`, "u")).filter(Boolean).map((part) => ({ text: part, isUnseen: UNSEEN.test(part) })) : [{ text, isUnseen: false }];
