import { useEffect } from "react";
import { api, ApiError } from "../api/client";
import { ensureServerStarted, getServerStatus, subscribeServerReady } from "../api/connection";
import { ManagedSocket } from "../api/ws";
import type { DeviceInfo } from "../components/settings/shared";
import { isOverviewOld, nextRead } from "../model/readings";
import type {
  AgentInfo,
  ModelsResponse,
  PendingWork,
  ProjectSummary,
  PublicServerStatus,
  ServerStatus,
  SessionDetail,
  SessionSummary,
} from "../types/hypergravity";
import { Store } from "./store";

/**
 * What the helper on this PC says, as `AppModel.swift` keeps it. Every window has its own copy and
 * keeps it current through the events of the helper.
 */
export interface AppState {
  connection: PublicServerStatus | null;
  isConnected: boolean;
  /** How often the helper stopped in a row, each time soon after its start. */
  stops: number;
  /** The first answer has come, so an empty list is really empty. */
  hasLoaded: boolean;
  status: ServerStatus | null;
  models: ModelsResponse | null;
  agents: AgentInfo[];
  projects: ProjectSummary[];
  /** Without archived ones. */
  sessions: SessionSummary[];
  archivedCount: number;
  /** The approvals and questions that wait, over all sessions. */
  pending: PendingWork;
  devices: DeviceInfo[];
  activeRules: number;
  /** Sessions as they were last opened, with their messages. */
  details: Record<string, SessionDetail>;
  undo: UndoEntry | null;
  /** Rises when somebody gives a project another picture. */
  iconChanges: number;
  /** A sentence about what went wrong, for the window that asked. */
  problem: string | null;
}

export interface UndoEntry {
  sessionId: string;
  title: string;
  /** What was done, such as "Deleted" or "Put aside". */
  verb: string;
  expiresAt: number;
  undo: () => Promise<void>;
}

export const app = new Store<AppState>({
  connection: null,
  isConnected: false,
  stops: 0,
  hasLoaded: false,
  status: null,
  models: null,
  agents: [],
  projects: [],
  sessions: [],
  archivedCount: 0,
  pending: { approvals: [], questions: [] },
  devices: [],
  activeRules: 0,
  details: {},
  iconChanges: 0,
  undo: null,
  problem: null,
});

export const useApp = app.use;

/** The words of an error, for a line on the screen. */
export function wordsOf(error: unknown): string {
  if (error instanceof ApiError && error.cancelled) return "";
  const text = error instanceof Error ? error.message : typeof error === "string" ? error : "";
  return text.trim() || "Something went wrong. Try again.";
}

// Keeping it current

let running: Promise<void> | null = null;
let isAskedAgain = false;
let overviewAt = Number.NEGATIVE_INFINITY;

async function readOverview(): Promise<Partial<AppState>> {
  const keep = app.get();
  const [status, models, agents, projects, devices, rules] = await Promise.all([
    api.getStatus(),
    api.getModels().catch(() => keep.models),
    api.getAgents().catch(() => keep.agents),
    api.getProjects().catch(() => keep.projects),
    api.getDevices().catch(() => keep.devices),
    api.getRules().catch(() => null),
  ]);
  const active = (rules?.rules ?? []).filter((one) => one.enabled && !one.paused && !rules?.paused_all).length;
  return { status, models, agents, projects, devices: devices as DeviceInfo[], ...(rules && { activeRules: active }) };
}

async function read(): Promise<void> {
  const isDue = isOverviewOld(app.get(), Date.now() - overviewAt);
  if (isDue) overviewAt = Date.now();
  try {
    const [overview, page, pending] = await Promise.all([
      isDue ? readOverview() : {},
      api.listSessionsPage({}).catch((error: unknown) => (isDue ? null : Promise.reject(error))),
      api.getPending().catch(() => app.get().pending),
    ]);
    app.set((now) => ({
      ...overview,
      isConnected: true,
      hasLoaded: true,
      pending,
      sessions: page?.sessions ?? now.sessions,
      archivedCount: page?.archived_count ?? now.archivedCount,
    }));
  } catch {
    if (!isDue) {
      // The status alone tells whether the helper still answers.
      isAskedAgain = true;
    } else {
      app.set({ isConnected: false });
      void revive();
    }
    overviewAt = Number.NEGATIVE_INFINITY;
  }
}

/** Reads everything again. Calls while one is under way share the next one. */
export function refresh(): Promise<void> {
  overviewAt = Number.NEGATIVE_INFINITY;
  return readAgain();
}

function readAgain(): Promise<void> {
  if (running) {
    isAskedAgain = true;
    return running;
  }
  running = (async () => {
    do {
      isAskedAgain = false;
      await read();
    } while (isAskedAgain);
  })().finally(() => {
    running = null;
  });
  return running;
}

const PAUSES = [1, 2, 4, 8, 16, 30];
const GOOD_RUN = 60_000;
let startedAt = 0;
let isReviving = false;

/** A helper that stopped is started again, each time after a longer pause. One that doesn’t start says why. */
async function revive(): Promise<void> {
  if (isReviving || !app.get().connection?.online) return;
  isReviving = true;
  try {
    if ((await getServerStatus()).online) return;
    const stops = Date.now() - startedAt > GOOD_RUN ? 1 : app.get().stops + 1;
    app.set({ stops });
    await new Promise((done) => window.setTimeout(done, PAUSES[Math.min(stops, PAUSES.length) - 1] * 1000));
    const connection = await ensureServerStarted();
    startedAt = Date.now();
    app.set({ connection });
    if (connection.online) refreshSoon();
  } finally {
    isReviving = false;
  }
}

let soon = 0;
/** After something small happened. Many at once lead to one reading. */
export function refreshSoon(): void {
  overviewAt = Number.NEGATIVE_INFINITY;
  readSoon();
}

function readSoon(): void {
  window.clearTimeout(soon);
  soon = window.setTimeout(() => void readAgain(), 120);
}

/** Connects this window to the helper. Returns what ends it. */
export function startApp(): () => void {
  let isOver = false;
  let socket: ManagedSocket | null = null;
  let stopReady: (() => void) | undefined;

  const listen = () => {
    if (socket || isOver) return;
    const events = new ManagedSocket(
      { kind: "events" },
      {
        onOpen: () => events.sendJson({ type: "ping", watch_sessions: true }),
        onMessage: (raw) => {
          let type = "";
          try {
            type = (JSON.parse(raw) as { type?: string }).type ?? "";
          } catch {
            return;
          }
          if (type && type !== "pong") {
            eventListeners.forEach((listener) => listener(type, raw));
            if (type === "sessions_changed") readSoon();
            else refreshSoon();
          }
        },
        onClose: refreshSoon,
      }
    );
    socket = events;
  };
  const connect = async (state: PublicServerStatus) => {
    if (isOver) return;
    startedAt = Date.now();
    app.set({ connection: state });
    if (!state.online) return app.set({ isConnected: false });
    await refresh();
  };
  const stopFollowing = app.subscribe(() => app.get().isConnected && listen());

  void getServerStatus().then(async (state) => connect(state.online ? state : await ensureServerStarted()));
  void subscribeServerReady((state) => void connect(state)).then((stop) => {
    if (isOver) stop();
    else stopReady = stop;
  });
  let timer = 0;
  const goOn = () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => void readAgain().finally(() => isOver || goOn()), nextRead(app.get(), !document.hidden));
  };
  const comesIntoView = () => {
    if (document.hidden) return;
    void readAgain();
    goOn();
  };
  goOn();
  document.addEventListener("visibilitychange", comesIntoView);
  return () => {
    isOver = true;
    window.clearTimeout(timer);
    document.removeEventListener("visibilitychange", comesIntoView);
    window.clearTimeout(soon);
    stopFollowing();
    socket?.close();
    stopReady?.();
  };
}

export async function retryConnection(): Promise<void> {
  app.set({ connection: null });
  const state = await ensureServerStarted();
  app.set({ connection: state });
  await refresh();
}

type EventListener = (type: string, raw: string) => void;
const eventListeners = new Set<EventListener>();

/** Hears every event of the helper, such as `session_updated`. */
export function onHelperEvent(listener: EventListener): () => void {
  eventListeners.add(listener);
  return () => eventListeners.delete(listener);
}

// Sessions

export function putSession(session: SessionSummary): void {
  app.set((now) => ({
    sessions: now.sessions.some((one) => one.id === session.id)
      ? now.sessions.map((one) => (one.id === session.id ? session : one))
      : [session, ...now.sessions],
  }));
}

export function putDetail(detail: SessionDetail): void {
  app.set((now) => ({ details: { ...now.details, [detail.session.id]: detail } }));
  // An archived session can be open without coming back into the list.
  if (!detail.session.archived_at) putSession(detail.session);
}

export async function loadSession(id: string): Promise<void> {
  try {
    putDetail(await api.getSession(id));
  } catch {
    // It may be gone, or the helper is starting again.
  }
}

/** A session with its messages. It is read when it is shown and again when something about it happens. */
export function useSession(id: string | null): SessionDetail | null {
  const detail = useApp((state) => (id ? state.details[id] : undefined));
  const isConnected = useApp((state) => state.isConnected);
  useEffect(() => {
    if (!id || !isConnected) return;
    void loadSession(id);
    return onHelperEvent((_, raw) => {
      if (raw.includes(id)) void loadSession(id);
    });
  }, [id, isConnected]);
  return detail ?? null;
}

const UNDO_TIME = 6000;
let undoTimer = 0;

export function offerUndo(entry: Omit<UndoEntry, "expiresAt">): void {
  window.clearTimeout(undoTimer);
  app.set({ undo: { ...entry, expiresAt: Date.now() + UNDO_TIME } });
  undoTimer = window.setTimeout(() => app.set({ undo: null }), UNDO_TIME);
}

export async function undoLast(): Promise<void> {
  const entry = app.get().undo;
  if (!entry) return;
  window.clearTimeout(undoTimer);
  app.set({ undo: null });
  try {
    await entry.undo();
  } catch (error) {
    app.set({ problem: wordsOf(error) });
  }
  await refresh();
}

/** Takes it from the list at once. The helper keeps it for as long as it can be undone. */
export async function deleteSession(session: SessionSummary): Promise<void> {
  app.set((now) => ({ sessions: now.sessions.filter((one) => one.id !== session.id) }));
  try {
    await api.deleteSession(session.id, true);
  } catch (error) {
    app.set({ problem: wordsOf(error) });
    return refresh();
  }
  offerUndo({
    sessionId: session.id,
    title: session.title || "New session",
    verb: "Deleted",
    undo: async () => putSession(await api.undoDeleteSession(session.id)),
  });
}

/** Runs a step that the helper offers, such as `merge` or `checks`. */
export async function runStep(sessionId: string, action: string): Promise<void> {
  try {
    await api.sessionDo(sessionId, { do: action }).catch(() => api.triggerNextStep(sessionId, action));
  } catch (error) {
    app.set({ problem: wordsOf(error) });
  } finally {
    void loadSession(sessionId);
    void refresh();
  }
}
