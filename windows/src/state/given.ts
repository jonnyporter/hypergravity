import { api, ApiError } from "../api/client";
import { readGiven, type GivenPath } from "../api/native";
import { newId, type GivenFile } from "../components/composer/draft";
import type { MessageAttachment } from "../types/hypergravity";
import { wordsOf } from "./app";
import { copyOf, dropCopy, putCopy } from "./givenCopies";
import { Store } from "./store";

/** How far a document is on its way to the helper. One that waits for a lost connection has no state. */
export type GivenState = { is: "sending"; part: number } | { is: "arrived"; id: string; hidesValues: boolean } | { is: "failed"; why: string };

export const given = new Store<{ states: Record<string, GivenState> }>({ states: {} });

const PART = 1 << 20;
const COPIED = 4 << 20;
/** A larger file would have to go through the page twice. It can’t wait for a connection. */
const LARGEST_COPY = 256 << 20;
/** So long nothing may arrive before it says so, in seconds. */
const PATIENCE = [1, 2, 4, 8, 15, 15, 15];

/** A file from the page, or one that the native side reads part by part. */
interface Source {
  size: number;
  read: (from: number, to: number) => Promise<ArrayBuffer>;
}
type Answer = Awaited<ReturnType<typeof api.addGivenPart>>;

/** Why a document isn't there. */
export class GivenProblem extends Error {
  /** Trying again changes nothing: it can't be read, or the helper doesn't take it. */
  readonly isForGood: boolean;
  constructor(words: string, isForGood: boolean) {
    super(words);
    this.isForGood = isForGood;
  }
}

const sources = new Map<string, Source>();
const copying = new Map<string, Promise<boolean>>();
const running = new Map<string, Promise<void>>();
/** What the helper calls them. */
const tickets = new Map<string, string>();
const dropped = new Set<string>();

function put(id: string, state: GivenState | null): void {
  if (dropped.has(id)) return;
  given.set(({ states: { [id]: _, ...rest } }) => ({ states: state ? { ...rest, [id]: state } : rest }));
}

const ofBlob = (blob: Blob): Source => ({ size: blob.size, read: (from, to) => blob.slice(from, to).arrayBuffer() });
const unreadable = (file: GivenFile) => new GivenProblem(`Couldn’t open ${file.name}. Choose it again.`, true);
const passes = (error: unknown): boolean => error instanceof ApiError && (error.status === undefined || [408, 429, 502, 503, 504].includes(error.status));

/** Keeps a copy of what somebody has chosen and begins to send it. */
export const giveFile = (file: File): GivenFile => give(file.name, ofBlob(file));

/** The same for a file that was dropped on the window or picked in the dialog of the system. */
export const givePath = ({ path, name, size }: GivenPath): GivenFile => give(name, { size, read: (from, to) => readGiven(path, from, to - from) });

function give(name: string, source: Source): GivenFile {
  const file = { id: newId(), name: name.replace(/\s+/g, " ").trim(), size: source.size };
  sources.set(file.id, source);
  copying.set(file.id, keep(file.id, source));
  void arrive(file).catch(() => {});
  return file;
}

async function keep(id: string, source: Source): Promise<boolean> {
  if (source.size > LARGEST_COPY) return false;
  try {
    const parts: Blob[] = [];
    for (let from = 0; from < source.size; from += COPIED) parts.push(new Blob([await source.read(from, Math.min(source.size, from + COPIED))]));
    const copy = new Blob(parts);
    await putCopy(id, { file: copy });
    if (dropped.has(id)) await dropCopy(id);
    else sources.set(id, ofBlob(copy));
    return true;
  } catch {
    return false;
  }
}

/** A message that waits needs its documents also when the app was closed in between. */
export async function areKept(files: GivenFile[]): Promise<boolean> {
  const all = await Promise.all(files.map((file) => copying.get(file.id) ?? copyOf(file.id).then((copy) => Boolean(copy.file ?? copy.ticket), () => false)));
  return all.every(Boolean);
}

/** On its way to the helper, or there already. Several who wait for it share one way. */
function arrive(file: GivenFile): Promise<void> {
  const going = running.get(file.id);
  if (going) return going;
  const way = send(file)
    .then(
      (answer) => put(file.id, { is: "arrived", id: answer.id, hidesValues: answer.hides_values ?? false }),
      (error: unknown) => {
        const problem = error instanceof GivenProblem ? error : new GivenProblem(passes(error) ? `Couldn’t send ${file.name}. Try sending again.` : wordsOf(error), !passes(error));
        put(file.id, problem.isForGood ? { is: "failed", why: problem.message } : null);
        throw problem;
      }
    )
    .finally(() => running.delete(file.id));
  running.set(file.id, way);
  return way;
}

async function send(file: GivenFile): Promise<Answer> {
  if (given.get().states[file.id]?.is !== "arrived") put(file.id, { is: "sending", part: 0 });
  let waits = PATIENCE;
  for (;;) {
    try {
      let answer = await opened(file);
      while (answer.has < answer.size) {
        put(file.id, { is: "sending", part: answer.has / answer.size });
        const source = await sourceOf(file);
        const part = await source.read(answer.has, Math.min(answer.size, answer.has + PART)).catch(() => null);
        if (!part?.byteLength) throw unreadable(file);
        answer = await api.addGivenPart(answer.id, answer.has, new Uint8Array(part));
        waits = PATIENCE;
      }
      return answer;
    } catch (error) {
      if (!passes(error) || !waits.length || dropped.has(file.id)) throw error;
      await new Promise((done) => window.setTimeout(done, waits[0] * 1000));
      waits = waits.slice(1);
    }
  }
}

/** Where it was before, or a new beginning. A part without anything in it only asks how much has arrived. */
async function opened(file: GivenFile): Promise<Answer> {
  const ticket = tickets.get(file.id) ?? (await copyOf(file.id).catch(() => null))?.ticket;
  if (ticket) {
    tickets.set(file.id, ticket);
    try {
      return await api.addGivenPart(ticket, 0, new Uint8Array());
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 404) throw error;
    }
  }
  const answer = await api.beginGivenFile(file.name, (await sourceOf(file)).size);
  keepTicket(file.id, answer.id);
  return answer;
}

function keepTicket(id: string, ticket: string): void {
  tickets.set(id, ticket);
  void putCopy(id, { ticket })
    .then(() => (dropped.has(id) ? dropCopy(id) : null))
    .catch(() => {});
}

async function sourceOf(file: GivenFile): Promise<Source> {
  const known = sources.get(file.id);
  if (known) return known;
  const copy = (await copyOf(file.id).catch(() => null))?.file;
  if (!copy) throw unreadable(file);
  const source = ofBlob(copy);
  sources.set(file.id, source);
  return source;
}

/** Waits until all of them are there and names them for the message, or says why one isn't. */
export async function takeGiven(files: GivenFile[]): Promise<Array<{ kind: "file"; id: string; title: string }>> {
  const named = [];
  for (const file of files) {
    await arrive(file);
    const state = given.get().states[file.id];
    if (state?.is !== "arrived") throw new GivenProblem(`Couldn’t send ${file.name}. Try sending again.`, false);
    named.push({ kind: "file" as const, id: state.id, title: file.name });
  }
  return named;
}

/** Of a message that was taken back. The helper still has it. */
export function giveAgain({ id, title, size }: MessageAttachment): GivenFile {
  const file = { id: newId(), name: title, size: size ?? 0 };
  if (id) keepTicket(file.id, id);
  return file;
}

export function letGiven(file: GivenFile, isSent = false): void {
  put(file.id, null);
  dropped.add(file.id);
  const ticket = tickets.get(file.id);
  [sources, copying, tickets].forEach((all) => all.delete(file.id));
  void dropCopy(file.id).catch(() => {});
  if (ticket && !isSent) void api.dropGivenFile(ticket).catch(() => {});
}
