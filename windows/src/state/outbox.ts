import { api } from "../api/client";
import type { SessionDeliveryState } from "../types/hypergravity";
import { app, useApp } from "./app";
import { accepts, documentsOf, inOrder, lookOf, requestOf, type DeliveryAddress, type WaitingMessage } from "./delivery";
import { GivenProblem, letGiven, takeGiven } from "./given";
import { Store } from "./store";

const KEY = "hypergravity.outbox.v1";
/** After an hour somebody has to look at it again. */
const FRESH = 3600;

function read(): WaitingMessage[] {
  try {
    return JSON.parse(window.localStorage.getItem(KEY) ?? "[]") as WaitingMessage[];
  } catch {
    return [];
  }
}

export const outbox = new Store<{ messages: WaitingMessage[]; editing: string[]; saveFailed: boolean }>({ messages: read(), editing: [], saveFailed: false });

window.addEventListener("storage", (event) => {
  if (event.key === KEY) outbox.set({ messages: read() });
});

/** Nothing leaves the message box before its copy is kept. */
function save(messages: WaitingMessage[]): boolean {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(messages));
    outbox.set({ messages, saveFailed: false });
    return true;
  } catch {
    outbox.set({ saveFailed: true });
    return false;
  }
}

const now = () => Date.now() / 1000;
const isHere = (row: WaitingMessage) => outbox.get().messages.some((one) => one.id === row.id);
const isAsItWas = (row: WaitingMessage) => outbox.get().messages.some((one) => one.id === row.id && one.text === row.text && one.state === row.state);
const isEdited = (row: WaitingMessage) => outbox.get().editing.includes(row.id);
const replace = (row: WaitingMessage) => isHere(row) && save(outbox.get().messages.map((one) => (one.id === row.id ? row : one)));

export const goesByItself = (row: WaitingMessage): boolean => row.state === "waiting" || row.state === "checking";

/** The helper that this window talks to, also while it is away. */
export const serverOf = (): string => app.get().status?.server_id ?? "";

export const waitingIn = (messages: WaitingMessage[], server: string, sessionId?: string): WaitingMessage[] =>
  messages.filter((one) => one.address.server_id === server && (sessionId === undefined || one.sessionId === sessionId));

/** What waits in a session, or everywhere on this helper. */
export function useWaiting(sessionId?: string): WaitingMessage[] {
  const messages = outbox.use((all) => all.messages);
  const server = useApp((all) => all.status?.server_id ?? "");
  return waitingIn(messages, server, sessionId);
}

export function enqueue(message: Pick<WaitingMessage, "sessionId" | "title" | "address" | "lastId" | "text" | "images" | "worker">): boolean {
  if (!message.address.server_id || !accepts(message.text, message.images)) return false;
  const { messages } = outbox.get();
  const before = waitingIn(messages, message.address.server_id, message.sessionId).at(-1);
  return save([...messages, { ...message, id: crypto.randomUUID(), afterId: before?.id ?? null, writtenAt: now(), state: "waiting" }]);
}

export function changeWaiting(row: WaitingMessage, text: string): boolean {
  return row.state !== "checking" && accepts(text, row.images) && replace({ ...row, text });
}

/** While somebody changes it, it stays here. */
export function holdWaiting(row: WaitingMessage, isHeld: boolean): void {
  outbox.set(({ editing }) => ({ editing: isHeld ? [...editing, row.id] : editing.filter((id) => id !== row.id) }));
  if (!isHeld) void deliver();
}

export function withdraw(row: WaitingMessage): void {
  if (row.state === "checking") return;
  const rest = outbox.get().messages.filter((one) => one.id !== row.id);
  if (save(rest.map((one) => (one.afterId === row.id ? { ...one, afterId: row.afterId } : one)))) documentsOf(row).forEach((file) => letGiven(file));
}

/** Somebody has looked at it, so it goes to the conversation as that is now. */
export function approveWaiting(row: WaitingMessage, address: DeliveryAddress, lastId: string | null): void {
  if (goesByItself(row) || address.server_id !== row.address.server_id) return;
  if (replace({ ...row, address, lastId, afterId: null, writtenAt: now(), state: "waiting" })) void deliver();
}

/** Asks first whether it has arrived before, since an answer can get lost. True once the next one may go. */
async function deliverOne(row: WaitingMessage): Promise<boolean> {
  const before = row.state;
  const documents = documentsOf(row);
  try {
    // They go first. Until all of them are there it can still be changed or taken back.
    const files = await takeGiven(documents);
    if (isEdited(row)) return false;
    if (!isAsItWas(row)) return true;
    let { state }: { state: SessionDeliveryState } = await api.deliverMessage(row.sessionId, lookOf(row));
    if (isEdited(row)) return false;
    if (!isAsItWas(row)) return true;
    if (state === "ready") {
      if (now() - row.writtenAt > FRESH) state = "old";
      else {
        if (!replace({ ...row, state: "checking" })) return false;
        ({ state } = await api.deliverMessage(row.sessionId, requestOf(row, files)));
        if (state === "ready" && (row.images.length || row.worker || files.length)) state = "blocked";
      }
    }
    if (!isHere(row)) return false;
    if (state === "sent") {
      if (!save(outbox.get().messages.filter((one) => one.id !== row.id))) return false;
      documents.forEach((file) => letGiven(file, true));
      return true;
    }
    replace({ ...row, state: state === "busy" || state === "ready" ? before : state === "wrong" ? "blocked" : state });
  } catch (error) {
    const { status } = error as { status?: number };
    const isForGood = error instanceof GivenProblem ? error.isForGood : status !== undefined && [401, 403, 404, 422].includes(status);
    // Anything else can be an answer that got lost, so it stays as it is and keeps its id.
    if (before === "waiting" && isForGood && isAsItWas(row)) replace({ ...row, state: "blocked" });
  }
  return false;
}

let isDelivering = false;
/** Only the first message of each conversation can go next. */
export async function deliver(): Promise<void> {
  const server = serverOf();
  if (isDelivering || !server || !outbox.get().messages.some(goesByItself)) return;
  isDelivering = true;
  try {
    for (const id of inOrder(waitingIn(outbox.get().messages, server))) {
      for (;;) {
        const [row] = waitingIn(outbox.get().messages, server, id);
        if (!row || !goesByItself(row) || isEdited(row) || !(await deliverOne(row))) break;
      }
    }
  } finally {
    isDelivering = false;
  }
}

let seen = app.get().sessions;
app.subscribe(() => {
  const { sessions, isConnected } = app.get();
  if (sessions === seen || !isConnected) return;
  seen = sessions;
  void deliver();
});
