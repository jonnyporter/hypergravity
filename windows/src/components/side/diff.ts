import type { RepoChanges } from "./multiWork";
import { Changes, Checks, Review, Summary, Transcript } from "./words";

/** Reads a unified diff of one file, and says which of its parts the helper knows. `Diff.swift` on the Mac. */
export type Side = "old" | "new" | "context";
export interface DiffLine {
  id: number;
  kind: "added" | "removed" | "context" | "note";
  /** Without its leading sign, which is drawn on its own. */
  text: string;
  /** In the new file, or in the old one for removed lines. */
  number?: number;
}
/** A stretch of changed lines with the lines around it. */
export interface DiffPlace {
  id: number;
  lines: DiffLine[];
  range?: { oldStart: number; oldCount: number; newStart: number; newCount: number };
}

export interface FilePart {
  id: string;
  header: string;
  old_start: number;
  old_count: number;
  new_start: number;
  new_count: number;
  excluded: boolean;
}
export interface ChangedFile {
  path: string;
  status: string;
  diff: string;
  content_hash?: string | null;
  is_own?: boolean | null;
  is_fine?: boolean | null;
  parts?: FilePart[];
  doc_diff?: string[] | null;
  doc_diff_more?: number | null;
}
export interface LineComment {
  id: string;
  path: string;
  line?: number | null;
  side: Side;
  excerpt: string;
  body: string;
  created_at?: string;
  sent_in_message_id?: string | null;
}
export interface GuardFinding {
  id: string;
  path: string;
  kind?: string;
  name: string;
  fact: string;
  before: string;
  after: string;
  clear: boolean;
  before_line?: number | null;
  after_line?: number | null;
}
export interface ReadFirst {
  total: number;
  places: { path: string; first: number; last: number; side: string; reason: string }[];
  folded: { path: string; why: string; detail: string }[];
  touches: { path: string; label: string; detail: string }[];
}
export interface ChangeReview {
  state: string;
  agent_id?: string | null;
  tree?: string | null;
  is_stale?: boolean;
  summary?: string;
  problem?: string;
  notes: { path: string; line?: number | null; kind: string; text: string }[];
}
export interface ChangesAnswer {
  is_git_repo: boolean;
  branch?: string | null;
  files: ChangedFile[];
  tree?: string | null;
  guard_findings: GuardFinding[];
  read_first?: ReadFirst | null;
  review?: ChangeReview | null;
  comments: LineComment[];
  /** Only where the project has several repositories. */
  repos?: RepoChanges[];
}

/** Older helpers leave some of it out. */
export function wholeAnswer(answer: Partial<ChangesAnswer>): ChangesAnswer {
  const { read_first: first, review } = answer;
  return {
    ...answer,
    repos: answer.repos?.map((one) => ({ ...one, files: one.files ?? [] })),
    is_git_repo: answer.is_git_repo ?? false,
    files: answer.files ?? [],
    guard_findings: answer.guard_findings ?? [],
    comments: answer.comments ?? [],
    read_first: first ? { ...first, total: first.total ?? 0, places: first.places ?? [], folded: first.folded ?? [], touches: first.touches ?? [] } : null,
    review: review ? { ...review, notes: review.notes ?? [] } : null,
  };
}

const HEADERS = ["+++ ", "--- ", "index ", "new file mode", "deleted file mode", "old mode", "new mode", "similarity index", "rename from", "rename to"];

export class FileDiff {
  readonly places: DiffPlace[] = [];
  readonly added: number = 0;
  readonly removed: number = 0;
  /** The old side was empty. */
  readonly isNewFile: boolean = false;

  constructor(diff: string) {
    let [oldNumber, newNumber, nextId, isInside] = [0, 0, 0, false];
    const append = (kind: DiffLine["kind"], text: string, number?: number) => {
      // Lines outside any place come from a diff without @@ marks.
      if (this.places.length === 0) this.places.push({ id: 0, lines: [] });
      this.places[this.places.length - 1].lines.push({ id: nextId++, kind, text, number: isInside ? number : undefined });
    };
    const source = diff.split(/\r\n|\n|\r/);
    if (source[source.length - 1] === "") source.pop();
    for (const line of source) {
      if (line.startsWith("@@")) {
        const [, before, after] = line.split(" ");
        const [old, now] = [rangeOf(before), rangeOf(after)];
        [oldNumber, newNumber, isInside] = [old?.start ?? 0, now?.start ?? 0, true];
        const range = old && now ? { oldStart: old.start, oldCount: old.count, newStart: now.start, newCount: now.count } : undefined;
        this.places.push({ id: this.places.length, lines: [], range });
      } else if (line.startsWith("diff --git")) isInside = false;
      else if (!isInside && HEADERS.some((one) => line.startsWith(one))) {
        if (line.startsWith("--- /dev/null") || line.startsWith("new file mode")) this.isNewFile = true;
      } else if (line.startsWith("\\")) append("note", Transcript.labelNoLineBreakAtEndOfFile);
      else if (line.startsWith("+")) {
        append("added", line.slice(1), newNumber++);
        this.added += 1;
      } else if (line.startsWith("-")) {
        append("removed", line.slice(1), oldNumber++);
        this.removed += 1;
      } else {
        append("context", line.startsWith(" ") ? line.slice(1) : line, newNumber++);
        oldNumber += 1;
      }
    }
    this.places = this.places.filter((place) => place.lines.length > 0);
  }

  /** Where the file looks different now, for a page that opens there. */
  get firstLine(): number | undefined {
    const lines = this.places[0]?.lines ?? [];
    const first = lines.findIndex((one) => one.kind === "added" || one.kind === "removed");
    if (first < 0) return undefined;
    return lines.slice(first).find((one) => one.kind === "added" || one.kind === "context")?.number ?? lines[first].number;
  }

  get lineCount(): number {
    return this.places.reduce((sum, place) => sum + place.lines.length, 0);
  }
}

function rangeOf(range = ""): { start: number; count: number } | null {
  const found = range.match(/^[-+](\d+)(?:,(\d+))?/);
  return found ? { start: Number(found[1]), count: found[2] === undefined ? 1 : Number(found[2]) } : null;
}

const read = new Map<string, FileDiff>();

/** Diffs are read again on every redraw of a list, so the last ones are kept. */
export function diffOf(diff: string): FileDiff {
  const kept = read.get(diff);
  if (kept) return kept;
  const value = new FileDiff(diff);
  read.set(diff, value);
  if (read.size > 64) read.delete(read.keys().next().value!);
  return value;
}

export const sideOf = (line: DiffLine): Side | null => (line.kind === "removed" ? "old" : line.kind === "note" ? null : "new");

/** One row of a side by side diff. Without both it is the gap between two places. */
export interface SplitRow {
  old?: DiffLine;
  new?: DiffLine;
  isGap?: boolean;
}

export function splitRows(places: DiffPlace[]): SplitRow[] {
  const rows: SplitRow[] = [];
  // Old minus new, carried across places that have no removed line of their own.
  let offset = 0;
  for (const place of places) {
    if (rows.length > 0) rows.push({ isGap: true });
    let [oldCount, newCount] = [0, 0];
    let oldStart: number | undefined;
    let newStart: number | undefined;
    for (const { kind, number } of place.lines) {
      if (kind === "note") continue;
      if (kind === "removed" && number !== undefined) oldStart ??= number - oldCount;
      if (kind !== "removed" && number !== undefined) newStart ??= number - newCount;
      if (kind !== "added") oldCount += 1;
      if (kind !== "removed") newCount += 1;
    }
    if (oldStart !== undefined && newStart !== undefined) offset = oldStart - newStart;

    let at = 0;
    const take = (kind: DiffLine["kind"]) => {
      const from = at;
      while (place.lines[at]?.kind === kind) at += 1;
      return place.lines.slice(from, at);
    };
    const pair = (old: DiffLine[], now: DiffLine[]) => {
      for (let index = 0; index < Math.max(old.length, now.length); index += 1) rows.push({ old: old[index], new: now[index] });
    };
    while (at < place.lines.length) {
      const line = place.lines[at];
      if (line.kind === "context") {
        rows.push({ old: { ...line, number: line.number === undefined ? undefined : line.number + offset }, new: line });
        at += 1;
      } else if (line.kind === "note") {
        rows.push({ old: line, new: line });
        at += 1;
      } else {
        const removed = take("removed");
        const removedNotes = take("note");
        const added = take("added");
        const addedNotes = take("note");
        offset += removed.length - added.length;
        pair(removed, added);
        pair(removedNotes, addedNotes);
      }
    }
  }
  return rows;
}

const overlaps = (aStart: number, aCount: number, bStart: number, bCount: number) =>
  aStart <= bStart + Math.max(bCount, 1) - 1 && bStart <= aStart + Math.max(aCount, 1) - 1;
const isSame = ({ range }: DiffPlace, part: FilePart) =>
  range !== undefined && part.old_start === range.oldStart && part.old_count === range.oldCount && part.new_start === range.newStart && part.new_count === range.newCount;
const touches = ({ range }: DiffPlace, part: FilePart) =>
  range !== undefined &&
  overlaps(range.oldStart, range.oldCount, part.old_start, part.old_count) &&
  overlaps(range.newStart, range.newCount, part.new_start, part.new_count);

/** Which of the helper's parts a place is. A part that spaces cut in two belongs to neither piece. */
export function bindParts(places: DiffPlace[], file: ChangedFile): Map<number, FilePart> {
  const bound = new Map<number, FilePart>();
  const used = new Set<string>();
  const attach = (place: DiffPlace, part: FilePart) => {
    bound.set(place.id, part);
    used.add(part.id);
  };
  const parts = (file.parts ?? []).filter((part) => part.id);
  for (const place of places) {
    const exact = parts.filter((part) => !used.has(part.id) && isSame(place, part));
    if (exact.length === 1) attach(place, exact[0]);
  }
  const open = places.filter((place) => !bound.has(place.id));
  const left = parts.filter((part) => !used.has(part.id));
  for (const place of open) {
    const matching = left.filter((part) => touches(place, part));
    if (matching.length === 1 && open.filter((other) => touches(other, matching[0])).length === 1) attach(place, matching[0]);
  }
  return bound;
}

/** Where a comment is being written. */
export interface CommentAnchor {
  path: string;
  line?: number;
  side: Side;
  excerpt: string;
  partId?: string;
}

export function anchorAt(path: string, line: DiffLine, part?: FilePart): CommentAnchor | null {
  const side = sideOf(line);
  return side && line.number !== undefined ? { path, line: line.number, side, excerpt: line.text, partId: part?.id } : null;
}

export function anchorOf(path: string, part: FilePart, lines: DiffLine[]): CommentAnchor {
  const canHold = (line: DiffLine) => sideOf(line) !== null && line.number !== undefined;
  const best = lines.find((line) => (line.kind === "added" || line.kind === "removed") && canHold(line)) ?? lines.find(canHold);
  return (best && anchorAt(path, best, part)) || { path, side: "new", excerpt: "", partId: part.id };
}

export const isAt = (comment: LineComment, path: string, line: DiffLine) =>
  comment.path === path && line.number !== undefined && comment.line === line.number && (comment.side === sideOf(line) || (line.kind === "context" && comment.side === "context"));

// The order in which changes are read

export type Bucket = "blocked" | "flagged" | "other" | "fine" | "folded";
const BUCKETS: Bucket[] = ["blocked", "flagged", "other", "fine", "folded"];

export function bucketOf(file: ChangedFile, { guard_findings: findings, read_first: first }: ChangesAnswer): Bucket {
  if (findings.some((one) => one.path === file.path && one.clear)) return "blocked";
  // A file that was read drops below flagged work even if it is among what to read first.
  if (file.is_fine) return "fine";
  if (first?.places.some((one) => one.path === file.path) || first?.touches.some((one) => one.path === file.path)) return "flagged";
  return first?.folded.some((one) => one.path === file.path) ? "folded" : "other";
}

export function groupsOf(files: ChangedFile[], changes: ChangesAnswer): { bucket: Bucket; files: ChangedFile[] }[] {
  return BUCKETS.map((bucket) => ({ bucket, files: files.filter((file) => bucketOf(file, changes) === bucket) })).filter((group) => group.files.length > 0);
}

export interface Target {
  path: string;
  line?: number;
  side?: Side;
}

/** Where the keys go: what is to be read first, else every file. */
export function stopsOf(files: ChangedFile[], first?: ReadFirst | null): Target[] {
  const order = new Map(files.map((file, index) => [file.path, index]));
  const places = (first?.places ?? []).filter((one) => order.has(one.path)).sort((a, b) => order.get(a.path)! - order.get(b.path)! || a.first - b.first);
  if (places.length > 0) return places.map((one) => ({ path: one.path, line: one.first, side: one.side === "base" ? "old" : "new" }));
  return files.map((file) => ({ path: file.path, line: diffOf(file.diff).firstLine, side: "new" }));
}

export function stopAfter(stops: Target[], step: 1 | -1, path?: string, line?: number): Target | undefined {
  let index = stops.findIndex((one) => one.path === path && line !== undefined && one.line === line);
  if (index < 0) index = stops.findIndex((one) => one.path === path);
  if (index < 0) return step === 1 ? stops[0] : stops[stops.length - 1];
  return stops[(index + step + stops.length) % stops.length];
}

/** How many of the changed lines are worth a look, each counted once. */
export function linesToReadFirst(first: ReadFirst): number {
  const seen = new Map<string, Set<number>>();
  for (const { path, side, first: from, last } of first.places) {
    const lines = seen.get(`${side}:${path}`) ?? new Set<number>();
    for (let line = Math.min(from, last); line <= Math.max(from, last); line += 1) lines.add(line);
    seen.set(`${side}:${path}`, lines);
  }
  const sum = [...seen.values()].reduce((total, lines) => total + lines.size, 0);
  return first.total > 0 ? Math.min(sum, first.total) : sum;
}

export function noteOf(file: ChangedFile, { guard_findings: findings, read_first: first }: ChangesAnswer): string {
  const blocked = findings.filter((one) => one.path === file.path && one.clear).length;
  if (blocked > 0) return Checks.blocked(blocked);
  const diff = diffOf(file.diff);
  const base = file.status.includes("D")
    ? Summary.deleted
    : diff.isNewFile ? Summary.newFile : diff.places.length > 1 ? Summary.changedPlaces(diff.places.length) : Summary.changed;
  const how = file.is_own === false ? Changes.byOthers(base) : base;
  const fold = first?.folded.find((one) => one.path === file.path);
  const folded = fold ? (fold.why ? Review.folded(fold.why) : fold.detail) : "";
  if (file.is_fine) return folded ? `${Changes.fineNote(how)}, ${folded}` : Changes.fineNote(how);
  const why = first?.touches.find((one) => one.path === file.path)?.label ?? (first?.places.find((one) => one.path === file.path)?.reason || folded);
  return why ? `${how}, ${why}` : how;
}

const has = (needle: string) => (...texts: (string | undefined)[]) => texts.some((text) => text?.toLowerCase().includes(needle));

export function isFound(file: ChangedFile, query: string, changes: ChangesAnswer): boolean {
  const holds = has(query.trim().toLowerCase());
  const here = (one: { path: string }) => one.path === file.path;
  const { guard_findings: findings, read_first: first, review, comments } = changes;
  return (
    holds(file.path, file.diff) ||
    findings.some((one) => here(one) && holds(one.name, one.fact, one.before, one.after)) ||
    (first?.places.some((one) => here(one) && holds(one.reason)) ?? false) ||
    (first?.touches.some((one) => here(one) && holds(one.detail, one.label)) ?? false) ||
    (first?.folded.some((one) => here(one) && holds(one.why, one.detail)) ?? false) ||
    (review?.notes.some((one) => here(one) && holds(one.text, one.kind)) ?? false) ||
    comments.some((one) => here(one) && holds(one.body, one.excerpt))
  );
}

export function firstMatch(file: ChangedFile, query: string): string | null {
  const holds = has(query.trim().toLowerCase());
  for (const place of diffOf(file.diff).places)
    for (const line of place.lines)
      if (holds(line.text)) return line.number === undefined ? line.text.trim() : `${line.number}: ${line.text.trim()}`;
  return null;
}
