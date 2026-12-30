/** Lines of a file and what differs between two texts, as `Lines.swift` finds it. */

/** `count` lines from `line` on, counted from 1, make room for `lines`. */
export interface LineChange {
  line: number;
  count: number;
  lines: string[];
}

interface Range {
  from: number;
  to: number;
}

interface Piece {
  old: Range;
  new: Range;
}

export function applying(changes: LineChange[], lines: string[]): string[] {
  const now = [...lines];
  for (const change of [...changes].reverse()) now.splice(Math.min(Math.max(change.line - 1, 0), now.length), Math.max(change.count, 0), ...change.lines);
  return now.length ? now : [""];
}

export const changesBetween = (old: string[], now: string[]): LineChange[] =>
  pieces(old, now).map((piece) => ({ line: piece.old.from + 1, count: piece.old.to - piece.old.from, lines: now.slice(piece.new.from, piece.new.to) }));

/** Lines without the spaces that all of them begin with. */
export function outdented(lines: string[]): string[] {
  const indents = lines.filter((line) => line.trim()).map((line) => line.match(/^[ \t]*/)![0]);
  if (!indents.length) return lines;
  let shared = indents[0];
  for (const indent of indents) while (!indent.startsWith(shared)) shared = shared.slice(0, -1);
  return lines.map((line) => (line.startsWith(shared) ? line.slice(shared.length) : ""));
}

const bare = (lines: string[]) => lines.join("").replace(/\s/g, "");

function pieces(old: string[], now: string[]): Piece[] {
  let top = 0;
  while (top < old.length && top < now.length && old[top] === now[top]) top += 1;
  let [a, b] = [old.length, now.length];
  while (a > top && b > top && old[a - 1] === now[b - 1]) [a, b] = [a - 1, b - 1];
  if (a === top && b === top) return [];
  const found: Piece[] = [];
  compare(old, now, { from: top, to: a }, { from: top, to: b }, found);
  return found;
}

function compare(old: string[], now: string[], a: Range, b: Range, found: Piece[]): void {
  let [a0, a1, b0, b1] = [a.from, a.to, b.from, b.to];
  while (a0 < a1 && b0 < b1 && old[a0] === now[b0]) [a0, b0] = [a0 + 1, b0 + 1];
  while (a0 < a1 && b0 < b1 && old[a1 - 1] === now[b1 - 1]) [a1, b1] = [a1 - 1, b1 - 1];
  if (a0 === a1 || b0 === b1) {
    if (a0 < a1 || b0 < b1) found.push({ old: { from: a0, to: a1 }, new: { from: b0, to: b1 } });
    return;
  }
  const holds = holdsOf(old, now, { from: a0, to: a1 }, { from: b0, to: b1 });
  if (!holds.length) return shortest(old, now, { from: a0, to: a1 }, { from: b0, to: b1 }, found);
  let [x, y] = [a0, b0];
  for (const [p, q] of holds) {
    compare(old, now, { from: x, to: p }, { from: y, to: q }, found);
    [x, y] = [p + 1, q + 1];
  }
  compare(old, now, { from: x, to: a1 }, { from: y, to: b1 }, found);
}

/** Lines that each side has exactly once, in an order that both have: the rest hangs between them. */
function holdsOf(old: string[], now: string[], a: Range, b: Range): Array<[number, number]> {
  const places = new Map<string, { a: number; b: number; inA: number; inB: number }>();
  for (let i = a.from; i < a.to; i += 1) {
    const place = places.get(old[i]);
    if (place) place.inA += 1;
    else places.set(old[i], { a: i, b: 0, inA: 1, inB: 0 });
  }
  for (let j = b.from; j < b.to; j += 1) {
    const place = places.get(now[j]);
    if (place) Object.assign(place, { b: j, inB: place.inB + 1 });
  }
  const pairs = [...places.values()].filter((place) => place.inA === 1 && place.inB === 1);
  // The longest row in which both go down.
  const ends: number[] = [];
  const before: number[] = [];
  pairs.forEach((pair, index) => {
    let [low, high] = [0, ends.length];
    while (low < high) {
      const middle = (low + high) >> 1;
      if (pairs[ends[middle]].b < pair.b) low = middle + 1;
      else high = middle;
    }
    before[index] = low > 0 ? ends[low - 1] : -1;
    ends[low] = index;
  });
  const row: Array<[number, number]> = [];
  for (let at = ends.at(-1) ?? -1; at >= 0; at = before[at]) row.push([pairs[at].a, pairs[at].b]);
  return row.reverse();
}

const MOST_STEPS = 400;

/** The fewest lines out and in. What differs too much counts as one piece. */
function shortest(old: string[], now: string[], a: Range, b: Range, found: Piece[]): void {
  const [n, m] = [a.to - a.from, b.to - b.from];
  const most = Math.min(n + m, MOST_STEPS);
  const zero = most + 1;
  const far = new Array<number>(2 * most + 3).fill(0);
  const steps: number[][] = [];
  const isDown = (k: number, d: number, at: number[]) => k === -d || (k !== d && at[zero + k - 1] < at[zero + k + 1]);
  let isDone = false;
  for (let d = 0; d <= most && !isDone; d += 1) {
    steps.push([...far]);
    for (let k = -d; k <= d && !isDone; k += 2) {
      let x = isDown(k, d, far) ? far[zero + k + 1] : far[zero + k - 1] + 1;
      if (x <= n && x - k <= m) {
        while (x < n && x - k < m && old[a.from + x] === now[b.from + x - k]) x += 1;
        if (x >= n && x - k >= m) isDone = true;
      }
      far[zero + k] = x;
    }
  }
  if (!isDone) return void found.push({ old: a, new: b });
  // Back the same way, to see which lines were the same.
  const same: Array<[number, number]> = [[n, m]];
  let [x, y] = [n, m];
  for (let d = steps.length - 1; d >= 0; d -= 1) {
    const k = x - y;
    const from = d === 0 ? 0 : isDown(k, d, steps[d]) ? k + 1 : k - 1;
    const startX = d === 0 ? 0 : steps[d][zero + from];
    const startY = startX - from;
    while (x > startX && y > startY) {
      [x, y] = [x - 1, y - 1];
      same.push([x, y]);
    }
    [x, y] = [startX, startY];
  }
  let [i, j] = [0, 0];
  for (const [p, q] of same.reverse()) {
    if (p > i || q > j) found.push({ old: { from: a.from + i, to: a.from + p }, new: { from: b.from + j, to: b.from + q } });
    [i, j] = [p + 1, q + 1];
  }
}

/** Lines that two people changed at once, each side in its own count. */
export interface MergePlace {
  id: number;
  base: Range;
  mine: Range;
  theirs: Range;
}

/** Two edits of one text. What only the other side changed is taken, and only the same lines are a question. */
export class Merge {
  readonly places: MergePlace[] = [];
  private readonly taken: Piece[] = [];

  constructor(readonly base: string[], readonly mine: string[], readonly theirs: string[]) {
    const own = pieces(base, mine);
    const other = pieces(base, theirs);
    let [ownShift, otherShift] = [0, 0];
    while (own.length || other.length) {
      const first = !other.length || (own.length && own[0].old.from <= other[0].old.from) ? own[0] : other[0];
      const start = first.old.from;
      let end = first.old.to;
      let [ownNow, otherNow, isOwn, isOther] = [ownShift, otherShift, false, false];
      for (;;) {
        const isMine = own.length > 0 && own[0].old.from <= end;
        const piece = isMine ? own.shift()! : other.length > 0 && other[0].old.from <= end ? other.shift()! : null;
        if (!piece) break;
        const growth = piece.new.to - piece.new.from - (piece.old.to - piece.old.from);
        end = Math.max(end, piece.old.to);
        if (isMine) [ownNow, isOwn] = [ownNow + growth, true];
        else [otherNow, isOther] = [otherNow + growth, true];
      }
      const inMine = { from: start + ownShift, to: end + ownNow };
      const inTheirs = { from: start + otherShift, to: end + otherNow };
      [ownShift, otherShift] = [ownNow, otherNow];
      if (!isOther) continue;
      if (isOwn) {
        const [a, b] = [mine.slice(inMine.from, inMine.to), theirs.slice(inTheirs.from, inTheirs.to)];
        if (a.length === b.length && a.every((line, index) => line === b[index])) continue;
        if (bare(a) !== bare(b)) {
          this.places.push({ id: this.places.length, base: { from: start, to: end }, mine: inMine, theirs: inTheirs });
          continue;
        }
      }
      this.taken.push({ old: inMine, new: inTheirs });
    }
  }

  get isClean(): boolean {
    return this.places.length === 0;
  }

  /** What makes the merged text of mine, with the places in question as they were chosen. */
  changes(takesTheirs: (place: MergePlace) => boolean = () => false): LineChange[] {
    const chosen = this.places.filter(takesTheirs).map((place) => ({ old: place.mine, new: place.theirs }));
    return [...this.taken, ...chosen]
      .sort((a, b) => a.old.from - b.old.from)
      .map((piece) => ({ line: piece.old.from + 1, count: piece.old.to - piece.old.from, lines: this.theirs.slice(piece.new.from, piece.new.to) }));
  }
}
